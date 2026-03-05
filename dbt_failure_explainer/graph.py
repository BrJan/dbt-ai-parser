"""Dependency graph utilities — trace upstream failures and identify root causes."""

from __future__ import annotations

from collections import deque
from typing import Any

from .parser import FailedNode, FailureContext


def build_graph(manifest: dict) -> dict[str, list[str]]:
    """Build a parent-adjacency map: node_id -> list of direct parent node_ids."""
    graph: dict[str, list[str]] = {}
    all_nodes: dict[str, Any] = {
        **manifest.get("nodes", {}),
        **manifest.get("sources", {}),
    }
    for uid, meta in all_nodes.items():
        parents = (meta.get("depends_on") or {}).get("nodes", [])
        graph[uid] = parents
    return graph


def get_all_upstream_failures(
    node_id: str,
    graph: dict[str, list[str]],
    failed_ids: set[str],
) -> list[str]:
    """BFS from *node_id* following parent edges; return all ancestors that failed."""
    visited: set[str] = set()
    queue: deque[str] = deque(graph.get(node_id, []))
    upstream: list[str] = []

    while queue:
        current = queue.popleft()
        if current in visited:
            continue
        visited.add(current)
        if current in failed_ids:
            upstream.append(current)
        queue.extend(graph.get(current, []))

    return upstream


def get_skipped_nodes(run_results: dict, failed_ids: set[str]) -> set[str]:
    """Return unique_ids of nodes skipped (likely due to upstream failures)."""
    skipped: set[str] = set()
    for result in run_results.get("results", []):
        if result.get("status") == "skipped":
            skipped.add(result.get("unique_id", ""))
    return skipped


def enrich_with_full_upstream(
    contexts: list[FailureContext],
    graph: dict[str, list[str]],
    failed_ids: set[str],
    skipped_ids: set[str],
) -> list[FailureContext]:
    """Attach all transitive upstream failures and relevant skipped nodes to each context."""
    failed_by_id: dict[str, FailedNode] = {c.failed_node.unique_id: c.failed_node for c in contexts}

    for ctx in contexts:
        all_upstream_ids = get_all_upstream_failures(
            ctx.failed_node.unique_id, graph, failed_ids
        )
        ctx.upstream_failures = [
            failed_by_id[uid] for uid in all_upstream_ids if uid in failed_by_id
        ]

        # Find skipped nodes that are direct children of this failed node
        ctx.upstream_skipped = [
            uid for uid in skipped_ids
            if ctx.failed_node.unique_id in graph.get(uid, [])
        ]

    return contexts


def get_likely_root_causes(contexts: list[FailureContext]) -> list[FailureContext]:
    """Return contexts for nodes that have NO failed ancestors — they are the root causes."""
    return [ctx for ctx in contexts if not ctx.upstream_failures]
