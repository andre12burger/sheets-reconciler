# sheets-reconciler

[![CI](https://github.com/andre12burger/sheets-reconciler/actions/workflows/ci.yml/badge.svg)](https://github.com/andre12burger/sheets-reconciler/actions/workflows/ci.yml)
[![Python 3.12+](https://img.shields.io/badge/python-3.12+-blue.svg)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

**Terraform-style declarative reconciliation and MCP server for Google Sheets Structured Tables with colored Dropdown Chips — 100% Google Sheets API v4, zero browser automation.**

---

## Why `sheets-reconciler`?

Automating modern Google Sheets (Structured Tables + colored single/multi-select Dropdown Chips) via raw API v4 calls routinely breaks formatting due to 4 undocumented API v4 limitations:

1. **No Chip Color API:** API v4 (and Apps Script) cannot set or read Dropdown Chip pill colors.
2. **No Multi-Select Flag API:** API v4 cannot toggle *"Allow multiple selections"* on dropdown rules.
3. **`updateTable` Wipes Chip Colors:** Resizing or updating a Structured Table via `updateTable` resets every custom Chip color on that table back to gray.
4. **`PASTE_DATA_VALIDATION` Fails Across Tables:** Copying data validation between Structured Tables does not transfer Table column Chip rules.

### The Solution: Template-First + Atomic `insertDimension` + Typed `updateCells`

`sheets-reconciler` eliminates browser hacks and destructive table mutations using three proven API v4 invariants:

- **Hidden `_Template_*` tabs + `duplicateSheet`:** Style your Dropdown Chip colors and multi-select rules **once** in a hidden template tab; `duplicateSheet` clones all colors and multi-select flags intact.
- **Safe Table Resizing (`insertDimension` / `deleteDimension`):** Inserting or deleting rows inside a Structured Table automatically expands/shrinks the table range with **zero orphan `bandedRanges`** and **zero Chip color resets**.
- **Single Atomic `spreadsheets.batchUpdate` with Typed `updateCells`:** Combines bottom-up `deleteDimension`, `insertDimension`, and strongly-typed `userEnteredValue` (`numberValue`, `stringValue`, `boolValue`, `formulaValue`) with `fields: "userEnteredValue"` — atomic rollback on error, immune to locale decimal bugs (`pt_BR` vs `en_US`), and guaranteed to leave every Chip color untouched.
- **Hard Guardrails:** Blocks `updateTable` at serialization time (`DestructiveOpBlockedError`), validates every Chip against fixed Pydantic vocabularies (`ChipVocabularyError`), enforces optimistic locking between `plan` and `apply` (`StalePlanError`), and protects human-edited columns (`human`, `agent_promote_only`, `human_preserve_if_prefixed`).

---

## Quick Start

```bash
pip install sheets-reconciler
# or for local development:
pip install -e ".[dev]"
```

Configure `.env` from `.env.example`:

```env
SHEETS_SPREADSHEET_ID=your_spreadsheet_id
SHEETS_GATEWAY_BACKEND=google_api
GOOGLE_CREDENTIALS_PATH=/path/to/service-account.json
```

### Generate a starter schema from an existing spreadsheet

```bash
sheets-reconciler init --spreadsheet-id "$SHEETS_SPREADSHEET_ID" --output schema.yaml
```

### Plan & Apply declaratively (CLI)

```bash
sheets-reconciler drift
sheets-reconciler pull --tab inventory
sheets-reconciler plan --tab inventory --source examples/inventory_sample.json
sheets-reconciler apply --plan-id plan_xxxxxxxxxxxx
```

### Run as an MCP Server (Claude Desktop, Cursor, Cline, Antigravity)

```json
{
  "mcpServers": {
    "sheets-reconciler": {
      "command": "sheets-reconciler-mcp",
      "env": {
        "SHEETS_SPREADSHEET_ID": "your_spreadsheet_id",
        "SHEETS_SCHEMA_PATH": "/abs/path/to/schema.yaml",
        "GOOGLE_CREDENTIALS_PATH": "/abs/path/to/service-account.json"
      }
    }
  }
}
```

Exposes 5 strongly-typed declarative tools:
- `sheets_inspect_drift`
- `sheets_pull_human_edits`
- `sheets_plan_sync` (supports both file sources and inline `records`)
- `sheets_apply_sync`
- `sheets_bootstrap_tab`

---

## Documentation

- [Architecture & API v4 Invariants](docs/architecture.md)
- [Declarative Schema Reference](docs/schema-reference.md)
- [MCP Client Setup Guide](docs/mcp-setup.md)
- [Contributing Guide](CONTRIBUTING.md)

## License

MIT — see [LICENSE](LICENSE).
