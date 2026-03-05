"""Unit tests for parser.py and graph.py — no API key required."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def run_results():
    return json.loads((FIXTURES / "run_results.json").read_text())


@pytest.fixture
def manifest():
    return json.loads((FIXTURES / "manifest.json").read_text())


# ---------------------------------------------------------------------------
# parser.parse_failures
# ---------------------------------------------------------------------------

def test_parse_failures_finds_two_errors(run_results, manifest):
    from dbt_failure_explainer.parser import parse_failures

    failed = parse_failures(run_results, manifest)
    assert len(failed) == 2
    ids = {n.unique_id for n in failed}
    assert "model.jaffle_shop.stg_orders" in ids
    assert "model.jaffle_shop.orders" in ids


def test_parse_failures_status(run_results, manifest):
    from dbt_failure_explainer.parser import parse_failures

    failed = parse_failures(run_results, manifest)
    for node in failed:
        assert node.status == "error"


def test_parse_failures_skipped_excluded(run_results, manifest):
    from dbt_failure_explainer.parser import parse_failures

    failed = parse_failures(run_results, manifest)
    ids = {n.unique_id for n in failed}
    assert "test.jaffle_shop.not_null_orders_order_id.123" not in ids


def test_parse_failures_enriches_from_manifest(run_results, manifest):
    from dbt_failure_explainer.parser import parse_failures

    failed = parse_failures(run_results, manifest)
    stg = next(n for n in failed if n.name == "stg_orders")
    assert stg.file_path == "models/staging/stg_orders.sql"
    assert stg.resource_type == "model"
    assert stg.compiled_sql is not None  # compiled_code from run_results


def test_parse_failures_message_captured(run_results, manifest):
    from dbt_failure_explainer.parser import parse_failures

    failed = parse_failures(run_results, manifest)
    stg = next(n for n in failed if n.name == "stg_orders")
    assert "RAW.JAFFLE_SHOP.ORDERS" in stg.message


# ---------------------------------------------------------------------------
# parser.build_failure_contexts
# ---------------------------------------------------------------------------

def test_build_failure_contexts_direct_parents(run_results, manifest):
    from dbt_failure_explainer.parser import parse_failures, build_failure_contexts

    failed = parse_failures(run_results, manifest)
    contexts = build_failure_contexts(failed, manifest)

    orders_ctx = next(c for c in contexts if c.failed_node.name == "orders")
    assert "model.jaffle_shop.stg_orders" in orders_ctx.direct_parents


def test_build_failure_contexts_upstream_failures(run_results, manifest):
    from dbt_failure_explainer.parser import parse_failures, build_failure_contexts

    failed = parse_failures(run_results, manifest)
    contexts = build_failure_contexts(failed, manifest)

    # orders depends on stg_orders which also failed
    orders_ctx = next(c for c in contexts if c.failed_node.name == "orders")
    upstream_ids = {u.unique_id for u in orders_ctx.upstream_failures}
    assert "model.jaffle_shop.stg_orders" in upstream_ids


def test_build_failure_contexts_stg_has_no_upstream_failures(run_results, manifest):
    from dbt_failure_explainer.parser import parse_failures, build_failure_contexts

    failed = parse_failures(run_results, manifest)
    contexts = build_failure_contexts(failed, manifest)

    stg_ctx = next(c for c in contexts if c.failed_node.name == "stg_orders")
    # stg_orders depends on a source (not a failed model)
    assert stg_ctx.upstream_failures == []


# ---------------------------------------------------------------------------
# graph.get_likely_root_causes
# ---------------------------------------------------------------------------

def test_get_likely_root_causes_identifies_stg_orders(run_results, manifest):
    from dbt_failure_explainer.parser import parse_failures, build_failure_contexts
    from dbt_failure_explainer.graph import get_likely_root_causes

    failed = parse_failures(run_results, manifest)
    contexts = build_failure_contexts(failed, manifest)
    roots = get_likely_root_causes(contexts)

    assert len(roots) == 1
    assert roots[0].failed_node.name == "stg_orders"


def test_get_likely_root_causes_orders_is_not_root(run_results, manifest):
    from dbt_failure_explainer.parser import parse_failures, build_failure_contexts
    from dbt_failure_explainer.graph import get_likely_root_causes

    failed = parse_failures(run_results, manifest)
    contexts = build_failure_contexts(failed, manifest)
    roots = get_likely_root_causes(contexts)

    root_ids = {c.failed_node.unique_id for c in roots}
    assert "model.jaffle_shop.orders" not in root_ids


# ---------------------------------------------------------------------------
# graph.build_graph
# ---------------------------------------------------------------------------

def test_build_graph_structure(manifest):
    from dbt_failure_explainer.graph import build_graph

    graph = build_graph(manifest)
    assert "model.jaffle_shop.stg_orders" in graph
    assert "source.jaffle_shop.jaffle_shop.orders" in graph[
        "model.jaffle_shop.stg_orders"
    ]


def test_build_graph_orders_has_two_parents(manifest):
    from dbt_failure_explainer.graph import build_graph

    graph = build_graph(manifest)
    parents = graph.get("model.jaffle_shop.orders", [])
    assert len(parents) == 2


# ---------------------------------------------------------------------------
# graph.get_skipped_nodes
# ---------------------------------------------------------------------------

def test_get_skipped_nodes(run_results):
    from dbt_failure_explainer.graph import get_skipped_nodes

    failed_ids = {
        "model.jaffle_shop.stg_orders",
        "model.jaffle_shop.orders",
    }
    skipped = get_skipped_nodes(run_results, failed_ids)
    assert "test.jaffle_shop.not_null_orders_order_id.123" in skipped
