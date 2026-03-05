"""Rich terminal formatter for RCA results."""

from __future__ import annotations

from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.text import Text
from rich import box

from ..analyzer import RCAResult
from ..parser import FailureContext


_CONFIDENCE_COLORS = {"high": "green", "medium": "yellow", "low": "red"}
_CATEGORY_ICONS = {
    "compilation": "⚙",
    "sql_runtime": "🗄",
    "test_assertion": "✗",
    "dependency": "→",
    "config": "⚡",
    "unknown": "?",
}


def render(
    results: list[RCAResult],
    contexts: list[FailureContext],
    console: Console | None = None,
) -> None:
    """Print a structured failure report to the terminal."""
    console = console or Console()
    ctx_by_id = {c.failed_node.unique_id: c for c in contexts}

    root_causes = [r for r in results if r.is_root_cause]
    cascades = [r for r in results if not r.is_root_cause]

    console.rule("[bold red]dbt Failure Analysis[/bold red]")
    console.print(
        f"  [bold]{len(results)}[/bold] failed node(s) — "
        f"[bold red]{len(root_causes)}[/bold red] root cause(s), "
        f"[dim]{len(cascades)}[/dim] cascade(s)\n"
    )

    # Root causes first
    for result in root_causes:
        _render_result(result, ctx_by_id.get(result.node_id), console, is_root=True)

    if cascades:
        console.rule("[dim]Cascade Failures (caused by root causes above)[/dim]", style="dim")
        for result in cascades:
            _render_result(result, ctx_by_id.get(result.node_id), console, is_root=False)

    # Summary table
    if len(results) > 1:
        _render_summary_table(results, console)


def _render_result(
    result: RCAResult,
    ctx: FailureContext | None,
    console: Console,
    is_root: bool,
) -> None:
    icon = _CATEGORY_ICONS.get(result.error_category, "?")
    conf_color = _CONFIDENCE_COLORS.get(result.confidence, "white")
    border_color = "red" if is_root else "yellow"
    label = "[ROOT CAUSE]" if is_root else "[CASCADE]"

    title = Text()
    title.append(f"{icon} {label} ", style=f"bold {border_color}")
    title.append(result.node_id.split(".")[-1], style="bold white")
    title.append(f"  [{result.error_category}]", style="dim")

    body = Text()
    body.append("Summary: ", style="bold")
    body.append(result.root_cause_summary + "\n\n")
    body.append("Likely fix: ", style="bold green")
    body.append(result.likely_fix + "\n\n")
    body.append("Confidence: ", style="bold")
    body.append(result.confidence, style=f"bold {conf_color}")

    if ctx and ctx.upstream_skipped:
        body.append(f"\nSkipped downstream: ", style="bold")
        body.append(str(len(ctx.upstream_skipped)), style="yellow")

    console.print(Panel(body, title=title, border_style=border_color, padding=(1, 2)))


def _render_summary_table(results: list[RCAResult], console: Console) -> None:
    table = Table(
        title="Failure Summary",
        box=box.SIMPLE_HEAD,
        show_lines=False,
        header_style="bold",
    )
    table.add_column("Node", style="cyan", no_wrap=True)
    table.add_column("Category", style="white")
    table.add_column("Root?", justify="center")
    table.add_column("Confidence", justify="center")
    table.add_column("Downstream Impact", justify="right")

    for r in results:
        conf_color = _CONFIDENCE_COLORS.get(r.confidence, "white")
        table.add_row(
            r.node_id.split(".")[-1],
            r.error_category,
            "[red]✓[/red]" if r.is_root_cause else "[dim]—[/dim]",
            f"[{conf_color}]{r.confidence}[/{conf_color}]",
            str(r.affected_downstream_count),
        )

    console.print(table)
