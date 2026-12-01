# Declarative Schema Reference (`schema.yaml`)

## Top-Level Structure

```yaml
schema_version: 1
spreadsheet:
  id_env: "SHEETS_SPREADSHEET_ID"
  locale: "en_US"        # or "pt_BR"
  arg_separator: ","     # "," for en_US, ";" for pt_BR
  decimal_separator: "." # "." for en_US, "," for pt_BR

safety_guards:
  forbid_operations: ["updateTable", "uploadXlsxOverwrite"]
  require_min_data_rows: 1
  max_shrink_ratio: 0.60

chip_vocabularies:
  status:
    mode: "single"       # "single" or "multi"
    values: ["Active", "Pending", "Archived"]

formula_templates:
  total_price: '=IF(AND(ISNUMBER(D{row}){sep} ISNUMBER(E{row})){sep} D{row}*E{row}{sep} "")'

tabs:
  - key: "inventory"
    title: "Inventory"
    template_tab: "_Template_Inventory"
    structured_table: true
    frozen_rows: 1
    primary_key:
      source: "cell_str" # "cell_str" | "cell_int" | "hyperlink_drive_key" | "composite"
      column: "A"
    row_sync_mode: "upsert_and_shrink" # "upsert_and_shrink" | "update_only_matched" | "formula_audit_only"
    columns:
      A: { name: "SKU", owner: "agent", type: "str" }
      B: { name: "Status", owner: "agent", type: "chip", vocab: "status" }
      C: { name: "Reviewer Notes", owner: "human", type: "str", pull_back: true }
```

## Column Ownership Modes

| Owner | Behavior during `plan_sync` |
| :--- | :--- |
| `agent` | Always reconciled to desired local value. |
| `human` | Never overwritten; preserved across row shifts; optionally pulled back when `pull_back: true`. |
| `formula` | Reconciled using `formula_templates` or explicit `=HYPERLINK(...)` / formula strings. |
| `agent_promote_only` | Promotes `"No"` / empty to `"Yes"` while protecting values listed in `preserve_values` (e.g. `["Partial"]`). |
| `human_preserve_if_prefixed` | Overwritten by agent unless current cell starts with `prefix` (e.g. `"[HUMAN]"`). |

## Column Types (`TypedCellValue` Mapping)

- `int`, `float`, `percent_ratio` → `NumberCell` (`numberValue`)
- `str`, `iso_date`, `chip` → `StringCell` (`stringValue`; `chip` validated against `chip_vocabularies`)
- `bool` → `BoolCell` (`boolValue`)
- `formula`, `hyperlink` → `FormulaCell` (`formulaValue`)
