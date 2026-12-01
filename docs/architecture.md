# Architecture & Google Sheets API v4 Invariants

## 1. The 4 Google Sheets API v4 Limitations

When building AI agents or pipelines that manage modern Google Sheets (Structured Tables + Dropdown Chips), four undocumented API v4 behaviors cause silent data or styling corruption:

1. **Chip Pill Colors Are UI-Only:** `TableColumnProperties` and `DataValidationRule` do not expose pill background/foreground colors in API v4 or Apps Script.
2. **Multi-Select Dropdowns Are UI-Only:** `BooleanCondition(type="ONE_OF_LIST")` has no `allowMultipleSelections` flag, even though comma-separated formula outputs (`TEXTJOIN(", ", TRUE, ...)`) render natively as individual colored pills once enabled in the UI.
3. **`updateTable` Destroys Chip Colors:** Issuing `updateTable` to expand/shrink a Structured Table overwrites `columnProperties` without color metadata, resetting every Chip pill in that table to gray.
4. **`copyPaste(PASTE_DATA_VALIDATION)` Skips Table Columns:** Cell-level validation copy does not transfer Structured Table column rules across tabs.

## 2. The Template-First Declarative Pattern

`sheets-reconciler` solves all four limitations using pure API v4 primitives:

```text
[Local Source (JSON / CSV / SQLite / Inline)]
                      │
                      ▼
        ┌──────────────────────────┐
        │  Pure Diff Engine (No IO)│  ◄── Declarative schema.yaml
        │  - Ownership policies    │  ◄── Remote FORMULA snapshot
        │  - Chip vocab validation │
        │  - Shrink guardrail      │
        └─────────────┬────────────┘
                      │ SyncPlan + remote_state_hash (Optimistic Lock)
                      ▼
        ┌──────────────────────────┐
        │ Atomic Batch Serializer  │  ──► Blocks `updateTable` (Fail Fast)
        │  1. deleteDimension (↓)  │
        │  2. insertDimension (↑)  │
        │  3. updateCells (typed)  │  ──► fields="userEnteredValue"
        └─────────────┬────────────┘
                      ▼
        ┌──────────────────────────┐
        │  SheetsGateway Protocol  │
        │  - GoogleApiGateway (v4) │
        │  - AntigravityCliGateway │
        └──────────────────────────┘
```

### Key Guarantees
- **Atomicity:** Dimension resizing and typed `updateCells` execute in a **single** `spreadsheets.batchUpdate` call. If any cell fails validation, Google Sheets rolls back the entire transaction.
- **Locale Safety:** Numbers (`numberValue`) and Chip strings (`stringValue`) bypass locale parsing completely, while `formulaValue` uses the declared `arg_separator` (`;` or `,`).
- **Human-in-the-Loop Safety:** Human-owned columns (`owner: human`, `agent_promote_only`, `human_preserve_if_prefixed`) are preserved across row shifts and can be pulled back atomically via `pull_human_edits`.
- **Optimistic Locking:** `plan_sync` hashes the remote grid state; `apply_sync` verifies the hash before mutating and raises `StalePlanError` if a human edited the sheet concurrently.
