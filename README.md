# dbt-failure-explainer

AI-assisted dbt failure explainer. Parses `run_results.json` + `manifest.json`, traces failures through the upstream dependency graph, and uses Claude to summarize root causes with actionable fixes.

Outputs to CLI (Rich terminal), GitHub PR comments, and Slack.

## How it works

1. **Parse** — reads dbt run artifacts (local `target/` directory or fetched from dbt Cloud)
2. **Graph** — builds the dependency graph and identifies root-cause nodes (failed nodes with no failed ancestors)
3. **Enrich** — optionally pulls model metadata via the dbt MCP server
4. **Analyze** — sends root-cause contexts to Claude; cascading failures get stubs referencing their root cause
5. **Output** — renders results to the terminal, and optionally posts to GitHub PR comments or Slack

Only root-cause nodes are sent to Claude, minimizing API token usage. Cascade failures are explained automatically as downstream effects of their root cause.

## Installation

Requires Python 3.10+.

```bash
git clone https://github.com/your-org/dbt-ai-parser.git
cd dbt-ai-parser
pip install -e ".[dev]"
```

Copy `.env.example` to `.env` and fill in the required values:

```bash
cp .env.example .env
```

## Configuration

| Variable | Required | Description |
|---|---|---|
| `ANTHROPIC_API_KEY` | Yes (for AI analysis) | Anthropic API key |
| `DBT_CLOUD_API_KEY` | dbt Cloud mode only | dbt Cloud API key (Job Admin permission) |
| `DBT_CLOUD_ACCOUNT_ID` | dbt Cloud mode only | dbt Cloud account ID |
| `DBT_CLOUD_HOST` | No | Override dbt Cloud host (single-tenant deployments) |
| `GITHUB_TOKEN` | No | GitHub token for posting PR comments |
| `SLACK_WEBHOOK_URL` | No | Slack incoming webhook URL |

Without `ANTHROPIC_API_KEY`, the tool still runs graph analysis and identifies root causes — it just skips the AI narrative.

## Usage

### Local artifacts

Point the tool at your dbt `target/` directory after a failed run:

```bash
dbt-explain --target-dir target/
```

### dbt Cloud

Fetch artifacts directly from a dbt Cloud job run:

```bash
dbt-explain --dbt-cloud-run-id 12345678 --dbt-cloud-account-id 9999
```

### Filter to a specific model

```bash
dbt-explain --target-dir target/ --model my_model_name
```

### JSON output

```bash
dbt-explain --target-dir target/ --output json
```

### Post to GitHub PR

```bash
dbt-explain --target-dir target/ --github-pr owner/repo#123
```

### Send to Slack

```bash
dbt-explain --target-dir target/ --slack
```

### Include a CI run URL in notifications

```bash
dbt-explain --target-dir target/ --github-pr owner/repo#123 --run-url https://ci.example.com/runs/456
```

### dbt MCP enrichment

By default the tool enriches analysis with model metadata (description, owner, tags) from the dbt MCP server. To disable:

```bash
dbt-explain --target-dir target/ --no-enrich-mcp
```

To re-compile SQL fresh before analyzing (ensures compiled SQL reflects current code):

```bash
dbt-explain --target-dir target/ --compile-fresh-sql
```

### All options

```
Options:
  --target-dir TEXT              Local dbt target/ directory  [default: target]
  --dbt-cloud-run-id INTEGER     dbt Cloud run ID
  --dbt-cloud-account-id INT     dbt Cloud account ID
  --dbt-cloud-host TEXT          Override dbt Cloud host URL
  --github-pr OWNER/REPO#NUM     Post analysis as a PR comment
  --slack                        Send analysis to Slack
  --model TEXT                   Explain only a specific model
  --output [text|json]           Output format  [default: text]
  --project-dir TEXT             dbt project root for MCP enrichment  [default: .]
  --enrich-mcp / --no-enrich-mcp  Enrich with dbt MCP metadata  [default: enrich-mcp]
  --compile-fresh-sql / --no-compile-fresh-sql  Re-run dbt compile before analyzing
  --run-url TEXT                 CI run URL (included in GitHub/Slack output)
```

## Error categories

Claude classifies each failure into one of these categories:

| Category | Description |
|---|---|
| `compilation` | Jinja/SQL template errors, undefined refs, missing macros |
| `sql_runtime` | Database errors (syntax, missing columns/tables, type mismatches) |
| `test_assertion` | dbt test failures (uniqueness, not-null, accepted values, referential integrity) |
| `dependency` | Upstream model failure cascaded; this node never ran |
| `config` | Bad dbt config (materialization, schema, hooks) |
| `unknown` | Insufficient information to classify |

## Project structure

```
dbt_failure_explainer/
  parser.py          # FailedNode, FailureContext dataclasses; artifact parsing
  graph.py           # Dependency graph; root cause identification
  analyzer.py        # Claude integration (streaming + tool_use RCA)
  mcp_integration.py # dbt MCP server metadata enrichment
  cli.py             # Click CLI entry point
  artifacts/
    local.py         # Load artifacts from local target/ directory
    dbt_cloud.py     # Fetch artifacts from dbt Cloud Admin API
  formatters/
    cli.py           # Rich terminal output
    github.py        # GitHub PR comment upsert
    slack.py         # Slack Block Kit webhook
tests/
  fixtures/          # Realistic run_results.json + manifest.json for testing
  test_parser.py     # Unit tests (no API key required)
```

## Running tests

```bash
pytest
```

Tests use fixture artifacts and do not require an Anthropic API key.

## Dependencies

- [anthropic](https://github.com/anthropics/anthropic-sdk-python) — Claude API
- [click](https://click.palletsprojects.com/) — CLI
- [rich](https://github.com/Textualize/rich) — terminal output
- [httpx](https://www.python-httpx.org/) — dbt Cloud API requests
- [python-dotenv](https://github.com/theskumar/python-dotenv) — `.env` file loading
