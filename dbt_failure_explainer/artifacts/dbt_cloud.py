"""Fetch dbt artifacts from the dbt Cloud Admin API."""

from __future__ import annotations

import httpx


_DEFAULT_HOST = "https://cloud.getdbt.com"


def load(
    account_id: int,
    run_id: int,
    api_key: str,
    host: str = _DEFAULT_HOST,
    step: int | None = None,
) -> tuple[dict, dict]:
    """Download run_results.json and manifest.json from a dbt Cloud job run.

    Args:
        account_id: dbt Cloud account ID.
        run_id:     Job run ID.
        api_key:    dbt Cloud API key (requires Job Admin permission).
        host:       dbt Cloud base URL (override for single-tenant deployments).
        step:       1-based step index within the run; defaults to the last step.

    Returns:
        (run_results, manifest) as parsed dicts.

    Raises:
        httpx.HTTPStatusError: on non-2xx responses.
    """
    headers = {"Authorization": f"Token {api_key}", "Accept": "application/json"}
    params = {"step": step} if step is not None else {}

    def fetch(artifact: str) -> dict:
        url = f"{host}/api/v2/accounts/{account_id}/runs/{run_id}/artifacts/{artifact}"
        response = httpx.get(url, headers=headers, params=params, timeout=30)
        response.raise_for_status()
        return response.json()

    run_results = fetch("run_results.json")
    manifest = fetch("manifest.json")
    return run_results, manifest
