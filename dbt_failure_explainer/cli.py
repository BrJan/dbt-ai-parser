"""CLI entry point for dbt-explain."""

from __future__ import annotations

import json
import os
import sys

import click
from dotenv import load_dotenv
from rich.console import Console

load_dotenv()


@click.command()
@click.option(
    "--target-dir",
    default="target",
    show_default=True,
    help="Local dbt target/ directory containing run_results.json and manifest.json.",
)
@click.option(
    "--dbt-cloud-run-id",
    type=int,
    default=None,
    help="dbt Cloud run ID. When provided, artifacts are fetched from dbt Cloud instead of local files.",
)
@click.option(
    "--dbt-cloud-account-id",
    type=int,
    default=None,
    envvar="DBT_CLOUD_ACCOUNT_ID",
    help="dbt Cloud account ID (also reads DBT_CLOUD_ACCOUNT_ID env var).",
)
@click.option(
    "--dbt-cloud-host",
    default=None,
    envvar="DBT_CLOUD_HOST",
    help="Override dbt Cloud host URL (for single-tenant deployments).",
)
@click.option(
    "--github-pr",
    default=None,
    metavar="OWNER/REPO#NUM",
    help='Post analysis as a PR comment. Format: "owner/repo#123". Requires GITHUB_TOKEN env var.',
)
@click.option(
    "--slack",
    is_flag=True,
    default=False,
    help="Send analysis to Slack. Requires SLACK_WEBHOOK_URL env var.",
)
@click.option(
    "--model",
    default=None,
    help="Explain only a specific model (by name or unique_id).",
)
@click.option(
    "--output",
    type=click.Choice(["text", "json"]),
    default="text",
    show_default=True,
    help="Output format.",
)
@click.option(
    "--project-dir",
    default=".",
    show_default=True,
    help="dbt project root (used for dbt MCP/compile enrichment).",
)
@click.option(
    "--enrich-mcp/--no-enrich-mcp",
    default=True,
    show_default=True,
    help="Enrich analysis with dbt MCP metadata (descriptions, tags, owner).",
)
@click.option(
    "--compile-fresh-sql/--no-compile-fresh-sql",
    default=False,
    show_default=True,
    help="Re-run `dbt compile` to get the latest compiled SQL before analyzing.",
)
@click.option(
    "--run-url",
    default=None,
    help="URL of the CI run (included in GitHub/Slack output).",
)
def main(
    target_dir: str,
    dbt_cloud_run_id: int | None,
    dbt_cloud_account_id: int | None,
    dbt_cloud_host: str | None,
    github_pr: str | None,
    slack: bool,
    model: str | None,
    output: str,
    project_dir: str,
    enrich_mcp: bool,
    compile_fresh_sql: bool,
    run_url: str | None,
) -> None:
    """Explain dbt run failures using AI — trace root causes through the dependency graph."""
    console = Console(stderr=True)

    # ------------------------------------------------------------------
    # 1. Load artifacts
    # ------------------------------------------------------------------
    if dbt_cloud_run_id is not None:
        from .artifacts import dbt_cloud

        api_key = os.environ.get("DBT_CLOUD_API_KEY")
        if not api_key:
            console.print("[red]Error:[/red] DBT_CLOUD_API_KEY env var is required for dbt Cloud mode.")
            sys.exit(1)
        if not dbt_cloud_account_id:
            console.print("[red]Error:[/red] --dbt-cloud-account-id is required for dbt Cloud mode.")
            sys.exit(1)

        console.print(f"[dim]Fetching artifacts from dbt Cloud run {dbt_cloud_run_id}...[/dim]")
        kwargs = {}
        if dbt_cloud_host:
            kwargs["host"] = dbt_cloud_host
        run_results, manifest = dbt_cloud.load(
            account_id=dbt_cloud_account_id,
            run_id=dbt_cloud_run_id,
            api_key=api_key,
            **kwargs,
        )
    else:
        from .artifacts import local

        console.print(f"[dim]Loading artifacts from {target_dir}/...[/dim]")
        run_results, manifest = local.load(target_dir)

    # ------------------------------------------------------------------
    # 2. Parse failures
    # ------------------------------------------------------------------
    from .parser import parse_failures, build_failure_contexts
    from .graph import build_graph, get_skipped_nodes, enrich_with_full_upstream, get_likely_root_causes

    failed_nodes = parse_failures(run_results, manifest)

    if not failed_nodes:
        console.print("[green]No failures found in run results.[/green]")
        sys.exit(0)

    # Optional: filter to a single model
    if model:
        failed_nodes = [
            n for n in failed_nodes
            if n.name == model or n.unique_id == model
        ]
        if not failed_nodes:
            console.print(f"[yellow]No failures found for model '{model}'.[/yellow]")
            sys.exit(0)

    graph = build_graph(manifest)
    skipped_ids = get_skipped_nodes(run_results, {n.unique_id for n in failed_nodes})
    contexts = build_failure_contexts(failed_nodes, manifest)
    contexts = enrich_with_full_upstream(contexts, graph, {n.unique_id for n in failed_nodes}, skipped_ids)

    root_cause_contexts = get_likely_root_causes(contexts)
    console.print(
        f"[bold]{len(failed_nodes)}[/bold] failed node(s) — "
        f"[red]{len(root_cause_contexts)}[/red] root cause(s) identified.\n"
    )

    # ------------------------------------------------------------------
    # 3. Enrich with dbt MCP metadata
    # ------------------------------------------------------------------
    mcp_metadata_map: dict | None = None
    if enrich_mcp:
        from .mcp_integration import fetch_model_metadata

        console.print("[dim]Enriching with dbt metadata...[/dim]")
        uid_list = [c.failed_node.unique_id for c in contexts]
        try:
            mcp_metadata_map = fetch_model_metadata(
                uid_list,
                manifest,
                project_dir=project_dir,
                compile_fresh_sql=compile_fresh_sql,
            )
        except Exception as exc:
            console.print(f"[dim]MCP enrichment skipped: {exc}[/dim]")

    # ------------------------------------------------------------------
    # 4. AI analysis
    # ------------------------------------------------------------------
    anthropic_key = os.environ.get("ANTHROPIC_API_KEY")
    if not anthropic_key:
        console.print(
            "[yellow]Warning:[/yellow] ANTHROPIC_API_KEY not set. Skipping AI analysis.\n"
            "Set the env var to enable root-cause explanations."
        )
        # Still render what we know from graph analysis
        from .formatters.cli import render as cli_render
        cli_render(
            [_stub_result(ctx, is_root=ctx in root_cause_contexts) for ctx in contexts],
            contexts,
            console=Console(),
        )
        sys.exit(0)

    import anthropic as anthropic_sdk
    from .analyzer import analyze_all

    client = anthropic_sdk.Anthropic(api_key=anthropic_key)

    console.print("[bold]Analyzing failures with Claude...[/bold]\n")
    # Only analyze root causes to save tokens — cascades are explained by their parents
    analysis_contexts = root_cause_contexts if root_cause_contexts else contexts

    stream_sink = sys.stdout if output == "text" else None
    results = analyze_all(
        analysis_contexts,
        client,
        stream_to=stream_sink,
        mcp_metadata_map=mcp_metadata_map,
    )

    # Add stub results for cascades (not analyzed separately)
    cascade_results = [_stub_result(ctx, is_root=False) for ctx in contexts if not _is_root(ctx, root_cause_contexts)]
    all_results = results + cascade_results

    # ------------------------------------------------------------------
    # 5. Output
    # ------------------------------------------------------------------
    if output == "text":
        from .formatters.cli import render as cli_render
        cli_render(all_results, contexts, console=Console())

    elif output == "json":
        import dataclasses
        click.echo(json.dumps([dataclasses.asdict(r) for r in all_results], indent=2))

    # ------------------------------------------------------------------
    # 6. Integrations
    # ------------------------------------------------------------------
    if github_pr:
        from .formatters.github import build_comment_body, post_pr_comment, parse_pr_ref

        gh_token = os.environ.get("GITHUB_TOKEN")
        if not gh_token:
            console.print("[yellow]Warning:[/yellow] GITHUB_TOKEN not set; skipping GitHub comment.")
        else:
            try:
                owner, repo, pr_num = parse_pr_ref(github_pr)
                body = build_comment_body(all_results, contexts, run_url=run_url)
                comment_url = post_pr_comment(owner, repo, pr_num, body, gh_token)
                console.print(f"[green]✓[/green] GitHub comment posted: {comment_url}")
            except Exception as exc:
                console.print(f"[red]GitHub post failed:[/red] {exc}")

    if slack:
        from .formatters.slack import send as slack_send

        webhook_url = os.environ.get("SLACK_WEBHOOK_URL")
        if not webhook_url:
            console.print("[yellow]Warning:[/yellow] SLACK_WEBHOOK_URL not set; skipping Slack message.")
        else:
            try:
                slack_send(all_results, contexts, webhook_url=webhook_url, run_url=run_url)
                console.print("[green]✓[/green] Slack message sent.")
            except Exception as exc:
                console.print(f"[red]Slack post failed:[/red] {exc}")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _is_root(ctx, root_cause_contexts) -> bool:
    return ctx in root_cause_contexts


def _stub_result(ctx, is_root: bool = False):
    """Create a minimal RCAResult using graph analysis only (no AI call)."""
    from .analyzer import RCAResult

    node = ctx.failed_node
    upstream_names = [u.name for u in ctx.upstream_failures]

    if is_root:
        summary = "This node is the likely root cause. Review the error message and compiled SQL above."
        fix = "Inspect the error message and compiled SQL; fix the underlying issue in this model or its source."
        category = "unknown"
    else:
        summary = (
            f"This node failed because upstream node(s) failed: {', '.join(upstream_names)}."
            if upstream_names
            else "This node failed due to an upstream dependency failure."
        )
        fix = "Fix the root cause node(s) listed above; this failure should resolve automatically."
        category = "dependency"

    return RCAResult(
        node_id=node.unique_id,
        error_category=category,
        is_root_cause=is_root,
        root_cause_summary=summary,
        likely_fix=fix,
        confidence="high" if not is_root else "low",
        affected_downstream_count=len(ctx.upstream_skipped),
        narrative="",
    )


if __name__ == "__main__":
    main()
