"""Parse dbt run_results.json + manifest.json into structured failure objects."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


_FAILED_STATUSES = {"error", "fail"}
_SKIPPED_STATUSES = {"skipped"}


@dataclass
class FailedNode:
    unique_id: str
    name: str
    status: str               # "error" | "fail"
    message: str
    compiled_sql: str | None
    file_path: str
    resource_type: str        # "model" | "test" | "snapshot" | ...
    execution_time: float


@dataclass
class FailureContext:
    failed_node: FailedNode
    upstream_failures: list[FailedNode] = field(default_factory=list)
    upstream_skipped: list[str] = field(default_factory=list)   # unique_ids
    direct_parents: list[str] = field(default_factory=list)     # unique_ids


def parse_failures(run_results: dict, manifest: dict) -> list[FailedNode]:
    """Extract failed/errored nodes from run_results, enriched with manifest metadata."""
    nodes_meta: dict[str, Any] = manifest.get("nodes", {})
    sources_meta: dict[str, Any] = manifest.get("sources", {})

    failed: list[FailedNode] = []
    for result in run_results.get("results", []):
        status = result.get("status", "")
        if status not in _FAILED_STATUSES:
            continue

        unique_id: str = result.get("unique_id", "")
        meta = nodes_meta.get(unique_id) or sources_meta.get(unique_id) or {}

        failed.append(
            FailedNode(
                unique_id=unique_id,
                name=meta.get("name") or unique_id.split(".")[-1],
                status=status,
                message=result.get("message") or "",
                compiled_sql=result.get("compiled_code") or meta.get("compiled_code"),
                file_path=meta.get("original_file_path") or "",
                resource_type=meta.get("resource_type") or unique_id.split(".")[0],
                execution_time=result.get("execution_time") or 0.0,
            )
        )
    return failed


def build_failure_contexts(
    failed_nodes: list[FailedNode],
    manifest: dict,
) -> list[FailureContext]:
    """Enrich each failed node with upstream failure info and skipped siblings."""
    nodes_meta: dict[str, Any] = manifest.get("nodes", {})
    sources_meta: dict[str, Any] = manifest.get("sources", {})
    failed_ids = {n.unique_id for n in failed_nodes}
    failed_by_id = {n.unique_id: n for n in failed_nodes}

    # Build skipped set from run_results if available (not passed here — done in graph layer)
    contexts: list[FailureContext] = []
    for node in failed_nodes:
        meta = nodes_meta.get(node.unique_id) or sources_meta.get(node.unique_id) or {}
        direct_parents: list[str] = (meta.get("depends_on") or {}).get("nodes", [])
        upstream_failed = [
            failed_by_id[uid]
            for uid in direct_parents
            if uid in failed_ids
        ]
        contexts.append(
            FailureContext(
                failed_node=node,
                upstream_failures=upstream_failed,
                direct_parents=direct_parents,
            )
        )
    return contexts
