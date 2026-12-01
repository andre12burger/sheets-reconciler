# MCP Server Setup Guide

`sheets-reconciler` ships with an official MCP (`stdio`) server entrypoint: `sheets-reconciler-mcp`.
All structured JSON logs are emitted strictly to `stderr` so the JSON-RPC `stdout` stream is never corrupted.

## Claude Desktop / Cursor / Antigravity Configuration

```json
{
  "mcpServers": {
    "sheets-reconciler": {
      "command": "sheets-reconciler-mcp",
      "env": {
        "SHEETS_SPREADSHEET_ID": "your_spreadsheet_id",
        "SHEETS_GATEWAY_BACKEND": "google_api",
        "GOOGLE_CREDENTIALS_PATH": "/path/to/service-account.json",
        "SHEETS_SCHEMA_PATH": "/path/to/schema.yaml",
        "SHEETS_SOURCE_PATH": "/path/to/records.json",
        "SHEETS_SOURCE_TYPE": "json",
        "LOG_LEVEL": "INFO"
      }
    }
  }
}
```

## Using with `uvx` (Zero Global Install)

```json
{
  "mcpServers": {
    "sheets-reconciler": {
      "command": "uvx",
      "args": ["--from", "sheets-reconciler", "sheets-reconciler-mcp"],
      "env": {
        "SHEETS_SPREADSHEET_ID": "your_spreadsheet_id",
        "GOOGLE_CREDENTIALS_PATH": "/path/to/service-account.json",
        "SHEETS_SCHEMA_PATH": "/path/to/schema.yaml"
      }
    }
  }
}
```

## Exposed Tools

1. **`sheets_inspect_drift(tab_key?)`** — Inspects structural health (`bandedRanges`, `conditionalFormats`, frozen headers, hardcoded formula ranges, Chip vocabulary drift).
2. **`sheets_pull_human_edits(tab_key)`** — Pulls `owner: human` and `[HUMAN]`-prefixed notes back to local storage atomically.
3. **`sheets_plan_sync(tab_key, force_shrink?, records?)`** — Computes a deterministic `SyncPlan` from configured source OR inline `records` passed directly by the AI agent.
4. **`sheets_apply_sync(plan_id)`** — Verifies optimistic lock (`remote_state_hash`) and applies the plan in one atomic `spreadsheets.batchUpdate`.
5. **`sheets_bootstrap_tab(template_key, target_title)`** — Duplicates a hidden `_Template_*` tab preserving all Dropdown Chip colors and multi-select rules.
