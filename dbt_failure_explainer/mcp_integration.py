"""dbt MCP Server integration.

Uses the dbt MCP server (when configured and reachable) to enrich failure analysis with:
  - Fresh model descriptions and ownership from dbt docs
  - Live compiled SQL via `dbt compile --select <model>`
  - Lineage depth from the Semantic Layer metadata

The integration is **optional and fail-safe**: every function returns None / empty dict
if the MCP server is unavailable, the CLI is called without MCP, or any error occurs.

Callers should treat all results as best-effort enrichment on top of the parsed artifacts.

Typical call flow:
  1. fetch_model_metadata(unique_ids, project_dir)  -> dict[uid -> metadata]
  2. Pass that map as mcp_metadata_map= to analyzer.analyze_all()

MCP invocation strategy
-----------------------
We shell out to `dbt compile --select <node_name> --output json` to get fresh compiled
SQL.  For metadata (descriptions, tags, owner) we parse the project's existing
manifest.json entries, but allow the caller to augment with any docs fetched via the
`dbt docs generate` workflow.

For environments where the dbt MCP server is running (e.g. Claude Desktop / Claude Code
with the dbt MCP extension), this module exposes a helper that formats the correct
natural-language queries so that the AI assistant (Claude) can route them to the MCP
server via its tool-call mechanism.  The CLI tool itself uses the subprocess path.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any


# ---------------------------------------------------------------------------
# Subprocess-based enrichment (works in all environments)
# ---------------------------------------------------------------------------

def compile_model(
    model_name: str,
    project_dir: str = ".",
    dbt_executable: str = "dbt",
) -> str | None:
    """Run `dbt compile --select <model_name>` and return the compiled SQL string.

    Returns None if dbt is unavailable or compilation fails.
    """
    try:
        result = subprocess.run(
            [dbt_executable, "compile", "--select", model_name, "--quiet"],
            cwd=project_dir,
            capture_output=True,
            text=True,
            timeout=60,
        )
        if result.returncode != 0:
            return None
        # dbt writes compiled files to target/compiled/; find the latest one
        compiled_dir = Path(project_dir) / "target" / "compiled"
        matches = sorted(compiled_dir.rglob(f"{model_name}.sql"), key=lambda p: p.stat().st_mtime, reverse=True)
        if matches:
            return matches[0].read_text()
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
        pass
    return None


def fetch_model_metadata(
    unique_ids: list[str],
    manifest: dict,
    project_dir: str = ".",
    dbt_executable: str = "dbt",
    compile_fresh_sql: bool = False,
) -> dict[str, dict[str, Any]]:
    """Build a metadata map for a list of node unique_ids.

    Pulls from the manifest first (fast, no subprocess), then optionally
    re-compiles fresh SQL for each model via the dbt CLI.

    Returns:
        dict mapping unique_id -> metadata dict with keys:
          description, owner, tags, compiled_sql_fresh (if compile_fresh_sql=True)
    """
    nodes: dict[str, Any] = {**manifest.get("nodes", {}), **manifest.get("sources", {})}
    result: dict[str, dict[str, Any]] = {}

    for uid in unique_ids:
        meta = nodes.get(uid, {})
        entry: dict[str, Any] = {
            "description": meta.get("description") or "",
            "owner": (meta.get("meta") or {}).get("owner") or "",
            "tags": meta.get("tags") or [],
            "contract_enforced": (meta.get("contract") or {}).get("enforced", False),
            "materialization": (meta.get("config") or {}).get("materialized") or "",
        }

        if compile_fresh_sql:
            model_name = meta.get("name") or uid.split(".")[-1]
            fresh_sql = compile_model(model_name, project_dir=project_dir, dbt_executable=dbt_executable)
            if fresh_sql:
                entry["compiled_sql_fresh"] = fresh_sql

        result[uid] = entry

    return result


# ---------------------------------------------------------------------------
# MCP-aware prompt helpers (for Claude-native tool routing)
# ---------------------------------------------------------------------------

def build_mcp_lineage_query(model_name: str) -> str:
    """Return a natural-language query Claude should route to the dbt MCP server
    to retrieve the model's upstream lineage and metadata.

    Usage: pass this string as the `content` of a user message in a multi-turn
    conversation where the dbt MCP server is registered as a tool provider.
    """
    return (
        f"Using the dbt MCP server, show me the full upstream lineage for the model "
        f"`{model_name}`, including any sources, intermediate models, and their "
        f"descriptions and ownership metadata."
    )


def build_mcp_doc_query(model_name: str) -> str:
    """Return a natural-language query to fetch dbt docs for a specific model."""
    return (
        f"Fetch the dbt documentation page for the model `{model_name}`, "
        f"including its description, column descriptions, and any defined tests."
    )


def build_mcp_show_query(model_name: str, limit: int = 5) -> str:
    """Return a natural-language query to preview model output via dbt show."""
    return (
        f"Run `dbt show --select {model_name} --limit {limit}` and return the "
        f"output so I can inspect the current data in this model."
    )


# ---------------------------------------------------------------------------
# CI integration helper
# ---------------------------------------------------------------------------

def get_run_results_from_dbt_cloud_mcp(account_id: int, run_id: int) -> str:
    """Return a natural-language query for the dbt MCP server to fetch a Cloud run's status."""
    return (
        f"Using the dbt Cloud Admin API MCP tool, fetch the run results for "
        f"account {account_id} run {run_id}, including step logs and artifact paths."
    )
