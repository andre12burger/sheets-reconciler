"""Introspects a live Google Spreadsheet to scaffold a starter schema.yaml (`init`)."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

import yaml

from sheets_reconciler.domain.policies import index_to_col_letter


def _slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")
    return slug or "tab"


def build_schema_draft_from_spreadsheet(spreadsheet_info: Mapping[str, Any]) -> dict[str, Any]:
    """Generate a valid ReconcilerSchema dictionary from Google Sheets API v4 metadata."""
    props = spreadsheet_info.get("properties", {})
    locale = str(props.get("locale", "en_US") if isinstance(props, dict) else "en_US")
    uses_semicolon = locale.lower().startswith(("pt", "de", "fr", "es", "it"))

    vocabularies: dict[str, dict[str, Any]] = {}
    tabs_out: list[dict[str, Any]] = []
    seen_keys: set[str] = set()

    for sheet in spreadsheet_info.get("sheets", []):
        s_props = sheet.get("properties", {})
        if s_props.get("hidden"):
            continue
        title = str(s_props.get("title", "Sheet1"))
        if title.startswith("_Template"):
            continue

        key = _slugify(title)
        if key in seen_keys:
            key = f"{key}_{s_props.get('sheetId', 0)}"
        seen_keys.add(key)

        grid = s_props.get("gridProperties", {})
        frozen_rows = int(grid.get("frozenRowCount", 1) or 0)
        tables = sheet.get("tables", [])
        columns_out: dict[str, dict[str, Any]] = {}

        if isinstance(tables, list) and tables:
            tbl = tables[0]
            for col in tbl.get("columnProperties", []):
                c_idx = int(col.get("columnIndex", 0))
                col_letter = index_to_col_letter(c_idx)
                col_name = str(col.get("columnName", f"Col {col_letter}"))
                col_def: dict[str, Any] = {
                    "name": col_name,
                    "owner": "agent",
                    "type": "str",
                }
                if col.get("columnType") == "DROPDOWN":
                    vals = [
                        str(v.get("userEnteredValue"))
                        for v in col.get("dataValidationRule", {})
                        .get("condition", {})
                        .get("values", [])
                        if isinstance(v, dict) and v.get("userEnteredValue") is not None
                    ]
                    if vals:
                        v_key = _slugify(col_name)
                        if v_key in vocabularies and vocabularies[v_key]["values"] != vals:
                            v_key = f"{key}_{v_key}"
                        vocabularies[v_key] = {"mode": "single", "values": vals}
                        col_def["type"] = "chip"
                        col_def["vocab"] = v_key
                columns_out[col_letter] = col_def

        tab_entry: dict[str, Any] = {
            "key": key,
            "title": title,
            "template_tab": f"_Template_{key}",
            "structured_table": bool(tables),
            "frozen_rows": frozen_rows,
            "primary_key": {"source": "cell_str", "column": "A"},
            "row_sync_mode": "upsert_and_shrink",
            "columns": columns_out,
        }
        tabs_out.append(tab_entry)

    return {
        "schema_version": 1,
        "spreadsheet": {
            "id_env": "SHEETS_SPREADSHEET_ID",
            "locale": locale,
            "arg_separator": ";" if uses_semicolon else ",",
            "decimal_separator": "," if uses_semicolon else ".",
        },
        "safety_guards": {
            "forbid_operations": ["updateTable", "uploadXlsxOverwrite"],
            "require_min_data_rows": 1,
            "max_shrink_ratio": 0.60,
        },
        "chip_vocabularies": vocabularies,
        "formula_templates": {},
        "tabs": tabs_out,
    }


def render_schema_yaml(spreadsheet_info: Mapping[str, Any]) -> str:
    """Serialize an introspected spreadsheet schema draft to clean YAML."""
    draft = build_schema_draft_from_spreadsheet(spreadsheet_info)
    return yaml.safe_dump(draft, sort_keys=False, allow_unicode=True)
