"""AI-powered root cause analysis using the Anthropic Claude API."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

import anthropic

from .parser import FailureContext


_SYSTEM_PROMPT = """\
You are an expert dbt analytics engineer specializing in diagnosing pipeline failures.

When given a failing dbt node and its dependency context, you will:
1. Identify the precise error category from the raw message and SQL
2. Trace whether this is a true root cause or a cascade from an upstream failure
3. Summarize the root cause in plain language a data engineer can act on immediately
4. Suggest the single most likely fix
5. Assess confidence based on evidence quality

Error categories:
- compilation: Jinja/SQL template rendering errors, undefined refs, missing macros
- sql_runtime: Database-level errors (syntax, missing columns/tables, type mismatches)
- test_assertion: dbt test failures (uniqueness, not-null, accepted values, referential integrity)
- dependency: Upstream model failure cascaded; this node never ran
- config: Bad dbt config (materialization, schema, hooks)
- unknown: Insufficient information to classify

Be concise and evidence-based. Quote the relevant error fragment when useful.
"""

_RCA_TOOL: dict[str, Any] = {
    "name": "report_root_cause",
    "description": "Structured root cause analysis result for a failing dbt node.",
    "input_schema": {
        "type": "object",
        "properties": {
            "node_id": {
                "type": "string",
                "description": "The unique_id of the failing node being analyzed.",
            },
            "error_category": {
                "type": "string",
                "enum": ["compilation", "sql_runtime", "test_assertion", "dependency", "config", "unknown"],
                "description": "Classification of the failure type.",
            },
            "is_root_cause": {
                "type": "boolean",
                "description": "True if this node is the originating failure (no upstream failures caused it).",
            },
            "root_cause_summary": {
                "type": "string",
                "description": "1-3 sentence plain-language summary of why this failed.",
            },
            "likely_fix": {
                "type": "string",
                "description": "The single most actionable fix for the engineer to try first.",
            },
            "confidence": {
                "type": "string",
                "enum": ["high", "medium", "low"],
                "description": "Confidence level based on evidence quality.",
            },
            "affected_downstream_count": {
                "type": "integer",
                "description": "Number of downstream nodes likely impacted by this failure.",
            },
        },
        "required": [
            "node_id",
            "error_category",
            "is_root_cause",
            "root_cause_summary",
            "likely_fix",
            "confidence",
            "affected_downstream_count",
        ],
    },
}


@dataclass
class RCAResult:
    node_id: str
    error_category: str
    is_root_cause: bool
    root_cause_summary: str
    likely_fix: str
    confidence: str
    affected_downstream_count: int
    narrative: str  # full streaming text from Claude


def _build_user_message(ctx: FailureContext, mcp_metadata: dict | None = None) -> str:
    node = ctx.failed_node
    parts: list[str] = []

    parts.append(f"<failing_node>")
    parts.append(f"  unique_id: {node.unique_id}")
    parts.append(f"  name: {node.name}")
    parts.append(f"  resource_type: {node.resource_type}")
    parts.append(f"  file_path: {node.file_path}")
    parts.append(f"  status: {node.status}")
    parts.append(f"  execution_time_seconds: {node.execution_time:.2f}")
    parts.append(f"</failing_node>")

    parts.append(f"\n<error_message>\n{node.message or '(no message)'}\n</error_message>")

    if node.compiled_sql:
        # Truncate very long SQL to avoid filling the context window
        sql = node.compiled_sql[:4000] + "\n... [truncated]" if len(node.compiled_sql) > 4000 else node.compiled_sql
        parts.append(f"\n<compiled_sql>\n{sql}\n</compiled_sql>")
    else:
        parts.append("\n<compiled_sql>(not available)</compiled_sql>")

    if ctx.upstream_failures:
        parts.append("\n<upstream_failures>")
        for up in ctx.upstream_failures:
            parts.append(f"  - {up.unique_id} | status={up.status} | {up.message[:200]}")
        parts.append("</upstream_failures>")
    else:
        parts.append("\n<upstream_failures>none — this appears to be a root cause node</upstream_failures>")

    if ctx.direct_parents:
        parts.append(f"\n<direct_dependencies>{', '.join(ctx.direct_parents)}</direct_dependencies>")

    if ctx.upstream_skipped:
        parts.append(f"\n<skipped_downstream_count>{len(ctx.upstream_skipped)}</skipped_downstream_count>")

    if mcp_metadata:
        parts.append(f"\n<dbt_mcp_metadata>")
        if mcp_metadata.get("description"):
            parts.append(f"  description: {mcp_metadata['description']}")
        if mcp_metadata.get("owner"):
            parts.append(f"  owner: {mcp_metadata['owner']}")
        if mcp_metadata.get("tags"):
            parts.append(f"  tags: {', '.join(mcp_metadata['tags'])}")
        if mcp_metadata.get("compiled_sql_fresh"):
            fresh = mcp_metadata["compiled_sql_fresh"][:2000]
            parts.append(f"  fresh_compiled_sql_snippet: {fresh}")
        parts.append("</dbt_mcp_metadata>")

    parts.append("\nAnalyze this dbt failure. First explain your reasoning, then call report_root_cause with your structured findings.")

    return "\n".join(parts)


def analyze(
    ctx: FailureContext,
    client: anthropic.Anthropic,
    model: str = "claude-sonnet-4-6",
    stream_to: Any = None,  # file-like object (e.g. sys.stdout) for streaming narrative
    mcp_metadata: dict | None = None,
) -> RCAResult:
    """Run Claude RCA on a single FailureContext.

    Args:
        ctx:          The failure context to analyze.
        client:       An initialized anthropic.Anthropic client.
        model:        Claude model ID.
        stream_to:    If provided, stream narrative text to this file-like object.
        mcp_metadata: Optional extra metadata fetched via dbt MCP server.

    Returns:
        RCAResult with both structured fields and full narrative.
    """
    user_message = _build_user_message(ctx, mcp_metadata)

    narrative_parts: list[str] = []
    rca_input: dict | None = None

    with client.messages.stream(
        model=model,
        max_tokens=1024,
        system=_SYSTEM_PROMPT,
        tools=[_RCA_TOOL],
        messages=[{"role": "user", "content": user_message}],
    ) as stream:
        for event in stream:
            # Stream text blocks to the output sink
            if hasattr(event, "type"):
                if event.type == "content_block_delta":
                    delta = event.delta
                    if hasattr(delta, "text"):
                        narrative_parts.append(delta.text)
                        if stream_to is not None:
                            stream_to.write(delta.text)
                            stream_to.flush()

        final_message = stream.get_final_message()

    # Extract structured tool_use block
    for block in final_message.content:
        if block.type == "tool_use" and block.name == "report_root_cause":
            rca_input = block.input
            break

    narrative = "".join(narrative_parts)

    if rca_input is None:
        # Fallback if Claude didn't call the tool (shouldn't happen in practice)
        return RCAResult(
            node_id=ctx.failed_node.unique_id,
            error_category="unknown",
            is_root_cause=not bool(ctx.upstream_failures),
            root_cause_summary=narrative[:500] if narrative else "Analysis unavailable.",
            likely_fix="Review the error message and compiled SQL manually.",
            confidence="low",
            affected_downstream_count=len(ctx.upstream_skipped),
            narrative=narrative,
        )

    return RCAResult(
        node_id=rca_input["node_id"],
        error_category=rca_input["error_category"],
        is_root_cause=rca_input["is_root_cause"],
        root_cause_summary=rca_input["root_cause_summary"],
        likely_fix=rca_input["likely_fix"],
        confidence=rca_input["confidence"],
        affected_downstream_count=rca_input["affected_downstream_count"],
        narrative=narrative,
    )


def analyze_all(
    contexts: list[FailureContext],
    client: anthropic.Anthropic,
    model: str = "claude-sonnet-4-6",
    stream_to: Any = None,
    mcp_metadata_map: dict[str, dict] | None = None,
) -> list[RCAResult]:
    """Analyze a list of FailureContexts, returning one RCAResult per context."""
    results: list[RCAResult] = []
    for ctx in contexts:
        mcp_meta = (mcp_metadata_map or {}).get(ctx.failed_node.unique_id)
        result = analyze(ctx, client, model=model, stream_to=stream_to, mcp_metadata=mcp_meta)
        results.append(result)
    return results
