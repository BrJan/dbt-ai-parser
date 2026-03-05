"""Load dbt artifacts from a local target/ directory."""

from __future__ import annotations

import json
from pathlib import Path


def load(target_dir: str = "target") -> tuple[dict, dict]:
    """Read run_results.json and manifest.json from *target_dir*.

    Returns:
        (run_results, manifest) as parsed dicts.

    Raises:
        FileNotFoundError: if either artifact is missing.
    """
    base = Path(target_dir)

    run_results_path = base / "run_results.json"
    manifest_path = base / "manifest.json"

    if not run_results_path.exists():
        raise FileNotFoundError(f"run_results.json not found in {base.resolve()}")
    if not manifest_path.exists():
        raise FileNotFoundError(f"manifest.json not found in {base.resolve()}")

    run_results = json.loads(run_results_path.read_text())
    manifest = json.loads(manifest_path.read_text())
    return run_results, manifest
