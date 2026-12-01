"""Offline unit tests for JSON, CSV, SQLite sources and schema introspector (`init`)."""

from __future__ import annotations

import asyncio
import json
import sqlite3
from pathlib import Path

import pytest

from sheets_reconciler.domain.exceptions import SourceConfigurationError
from sheets_reconciler.domain.models import ReconcilerSchema
from sheets_reconciler.repositories.sources.csv_source import CsvSourceRepository
from sheets_reconciler.repositories.sources.json_source import JsonSourceRepository
from sheets_reconciler.repositories.sources.sqlite_source import SqliteSourceRepository
from sheets_reconciler.services.schema_introspector import render_schema_yaml

EXAMPLES_DIR = Path(__file__).resolve().parents[2] / "examples"


def test_json_source_loads_and_saves_atomic_sidecar_overrides(tmp_path: Path) -> None:
    """JsonSourceRepository loads records and persists overrides to a sidecar JSON file."""
    src = tmp_path / "items.json"
    src.write_text(json.dumps([{"_pk": "K1", "A": "K1", "B": "Item 1"}]), encoding="utf-8")
    repo = JsonSourceRepository(src)

    rows = asyncio.run(repo.load_tab_records("inventory"))
    assert len(rows) == 1
    assert rows[0]["_pk"] == "K1"

    saved = asyncio.run(repo.save_human_overrides("inventory", {"K1": {"H": "Checked"}}))
    assert saved == 1
    sidecar = json.loads(src.with_suffix(".human_overrides.json").read_text(encoding="utf-8"))
    assert sidecar["inventory"]["K1"]["H"] == "Checked"


def test_csv_source_maps_column_names_via_schema(tmp_path: Path) -> None:
    """CsvSourceRepository maps CSV headers to schema column letters automatically."""
    schema = ReconcilerSchema.from_yaml(EXAMPLES_DIR / "inventory_catalog.schema.yaml")
    csv_file = tmp_path / "inv.csv"
    csv_file.write_text(
        "SKU,Product Name,Category,Quantity,Unit Price,Stock Status\n"
        "SKU-9,Webcam,Hardware,12,89.5,In Stock\n",
        encoding="utf-8",
    )
    repo = CsvSourceRepository(csv_file, schema)
    rows = asyncio.run(repo.load_tab_records("inventory"))
    assert len(rows) == 1
    assert rows[0]["_pk"] == "SKU-9"
    assert rows[0]["B"] == "Webcam"
    assert rows[0]["G"] == "In Stock"


def test_sqlite_source_executes_readonly_select_and_blocks_mutations(tmp_path: Path) -> None:
    """SqliteSourceRepository allows safe SELECT queries and rejects mutating/DDL SQL."""
    schema = ReconcilerSchema.from_yaml(EXAMPLES_DIR / "inventory_catalog.schema.yaml")
    db_file = tmp_path / "inv.db"
    conn = sqlite3.connect(db_file)
    conn.execute("CREATE TABLE items (sku TEXT, name TEXT, cat TEXT, qty INT)")
    conn.execute("INSERT INTO items VALUES ('SKU-1', 'Monitor', 'Hardware', 7)")
    conn.commit()
    conn.close()

    with pytest.raises(SourceConfigurationError):
        SqliteSourceRepository(db_file, "DELETE FROM items", schema)
    with pytest.raises(SourceConfigurationError):
        SqliteSourceRepository(db_file, "SELECT * FROM items; DROP TABLE items", schema)

    repo = SqliteSourceRepository(
        db_file,
        "SELECT sku AS A, name AS B, cat AS C, qty AS D FROM items WHERE qty > ?",
        schema,
        params=(0,),
    )
    rows = asyncio.run(repo.load_tab_records("inventory"))
    assert len(rows) == 1
    assert rows[0]["_pk"] == "SKU-1"
    assert rows[0]["B"] == "Monitor"


def test_schema_introspector_generates_valid_reconciler_schema() -> None:
    """render_schema_yaml produces a valid ReconcilerSchema YAML from Sheets metadata."""
    fake_info = {
        "properties": {"locale": "pt_BR"},
        "sheets": [
            {
                "properties": {
                    "sheetId": 1,
                    "title": "Products",
                    "gridProperties": {"frozenRowCount": 1},
                },
                "tables": [
                    {
                        "columnProperties": [
                            {"columnIndex": 0, "columnName": "SKU"},
                            {
                                "columnIndex": 1,
                                "columnName": "Status",
                                "columnType": "DROPDOWN",
                                "dataValidationRule": {
                                    "condition": {
                                        "values": [
                                            {"userEnteredValue": "Active"},
                                            {"userEnteredValue": "Archived"},
                                        ]
                                    }
                                },
                            },
                        ]
                    }
                ],
            },
            {"properties": {"sheetId": 2, "title": "_Template_Products", "hidden": True}},
        ],
    }
    yaml_str = render_schema_yaml(fake_info)
    parsed = ReconcilerSchema.model_validate(__import__("yaml").safe_load(yaml_str))
    assert parsed.spreadsheet.arg_separator == ";"
    assert len(parsed.tabs) == 1
    assert parsed.tabs[0].title == "Products"
    assert "status" in parsed.chip_vocabularies
