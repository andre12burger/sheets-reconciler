"""Offline unit tests for core reconciliation, policies, and batch serialization."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest

from sheets_reconciler.domain.exceptions import (
    ChipVocabularyError,
    DestructiveOpBlockedError,
    ShrinkGuardError,
    StalePlanError,
)
from sheets_reconciler.domain.models import (
    ReconcilerSchema,
    SpreadsheetConfig,
    SyncActionKind,
)
from sheets_reconciler.domain.policies import RawCellScalar
from sheets_reconciler.repositories.plan_store import InMemoryPlanStore
from sheets_reconciler.services.batch_serializer import assert_no_forbidden_ops, serialize_sync_plan
from sheets_reconciler.services.diff_engine import compute_sync_plan
from sheets_reconciler.services.formula_builder import (
    FormulaBuilder,
    extract_drive_file_id_from_hyperlink,
)
from sheets_reconciler.services.reconciler import ReconcilerService
from sheets_reconciler.services.template_guard import TemplateGuard

EXAMPLES_DIR = Path(__file__).resolve().parents[2] / "examples"


def test_formula_builder_generic_templates_and_locale() -> None:
    """FormulaBuilder substitutes {row}, {sep}, and {dec} cleanly for any locale."""
    fb_en = FormulaBuilder(
        SpreadsheetConfig(locale="en_US", arg_separator=",", decimal_separator="."),
        templates={"total": '=IF(ISNUMBER(D{row}){sep} D{row}*E{row}{sep} "")'},
    )
    assert fb_en.render_template("total", row=3) == '=IF(ISNUMBER(D3), D3*E3, "")'

    fb_pt = FormulaBuilder(
        SpreadsheetConfig(locale="pt_BR", arg_separator=";", decimal_separator=","),
        templates={"check": '=IF(S{row}<0{dec}9{sep} "Low"{sep} "OK")'},
    )
    assert fb_pt.render_template("check", row=2) == '=IF(S2<0,9; "Low"; "OK")'
    assert (
        extract_drive_file_id_from_hyperlink(
            '=HYPERLINK("https://drive.google.com/file/d/doc_001/view", "Doc")'
        )
        == "doc_001"
    )


def test_inventory_example_auto_renders_formulas_and_is_idempotent() -> None:
    """diff_engine auto-renders declarative formula_templates and produces no-op when synced."""
    schema = ReconcilerSchema.from_yaml(EXAMPLES_DIR / "inventory_catalog.schema.yaml")
    header = [
        "SKU",
        "Product Name",
        "Category",
        "Quantity",
        "Unit Price",
        "Total Value",
        "Stock Status",
        "Warehouse Notes",
    ]
    remote = [
        header,
        [
            "SKU-1001",
            "Mechanical Keyboard",
            "Hardware",
            42,
            129.99,
            '=IF(AND(ISNUMBER(D2), ISNUMBER(E2)), D2*E2, "")',
            "In Stock",
            "Aisle 4",
        ],
    ]
    local = [
        {
            "_pk": "SKU-1001",
            "A": "SKU-1001",
            "B": "Mechanical Keyboard",
            "C": "Hardware",
            "D": 42,
            "E": 129.99,
            "G": "In Stock",
        },
    ]

    plan = compute_sync_plan(
        tab_title="Inventory", schema=schema, remote_rows=remote, local_records=local
    )
    assert plan.is_noop is True
    assert plan.preserved_human_cells == 1


def test_qa_pipeline_example_guards_chips_shrink_and_human_notes() -> None:
    """Validate ChipVocabularyError, ShrinkGuardError, [HUMAN] notes, and updateTable guard."""
    schema = ReconcilerSchema.from_yaml(EXAMPLES_DIR / "qa_audit_pipeline.schema.yaml")
    header = [
        "Code",
        "Document Link",
        "Actual Pages",
        "Expected Pages",
        "Diff",
        "Quality Score",
        "Notes",
        "Human Review",
    ]
    remote = [
        header,
        [
            "DOC-01",
            '=HYPERLINK("https://drive.google.com/file/d/doc_1/view", "Handbook")',
            120,
            120,
            '=IF(AND(ISNUMBER(C2), ISNUMBER(D2)), C2-D2, "")',
            0.985,
            "[HUMAN] Verified",
            "Approved",
        ],
        [
            "DOC-02",
            '=HYPERLINK("https://drive.google.com/file/d/doc_2/view", "Manual")',
            64,
            64,
            '=IF(AND(ISNUMBER(C3), ISNUMBER(D3)), C3-D3, "")',
            0.84,
            "Auto",
            "Pending",
        ],
        [
            "DOC-03",
            '=HYPERLINK("https://drive.google.com/file/d/doc_3/view", "Guide")',
            50,
            50,
            '=IF(AND(ISNUMBER(C4), ISNUMBER(D4)), C4-D4, "")',
            0.99,
            "Auto",
            "Pending",
        ],
    ]

    # Excessive shrink (>60%) must raise ShrinkGuardError
    one_rec = [
        {
            "_pk": "doc_1",
            "A": "DOC-01",
            "B": '=HYPERLINK("https://drive.google.com/file/d/doc_1/view", "Handbook")',
            "C": 120,
            "F": 0.985,
            "G": "Overwritten",
        },
    ]
    with pytest.raises(ShrinkGuardError):
        compute_sync_plan(
            tab_title="Audit", schema=schema, remote_rows=remote, local_records=one_rec
        )

    # Forced shrink succeeds and serializes bottom-up deleteDimension before updateCells
    plan = compute_sync_plan(
        tab_title="Audit",
        schema=schema,
        remote_rows=remote,
        local_records=one_rec,
        force_shrink=True,
    )
    assert plan.rows_to_delete == 2
    assert plan.dimension_mutations[0].action == SyncActionKind.DELETE_ROWS
    reqs = serialize_sync_plan(plan, sheet_id=10)
    assert "deleteDimension" in reqs[0]

    with pytest.raises(DestructiveOpBlockedError):
        assert_no_forbidden_ops([{"updateTable": {}}])

    # Invalid chip on an agent-owned chip column fails fast
    inv_schema = ReconcilerSchema.from_yaml(EXAMPLES_DIR / "inventory_catalog.schema.yaml")
    inv_header = [
        "SKU",
        "Product Name",
        "Category",
        "Quantity",
        "Unit Price",
        "Total Value",
        "Stock Status",
        "Warehouse Notes",
    ]
    with pytest.raises(ChipVocabularyError):
        compute_sync_plan(
            tab_title="Inventory",
            schema=inv_schema,
            remote_rows=[inv_header, ["SKU-1", "Item", "Hardware", 1, 10.0, "", "In Stock", ""]],
            local_records=[
                {
                    "_pk": "SKU-1",
                    "A": "SKU-1",
                    "B": "Item",
                    "C": "InvalidCategory",
                    "D": 1,
                    "E": 10.0,
                    "G": "In Stock",
                }
            ],
        )

    # Also verify Catalog promotes No -> Yes cleanly
    cat_header = ["Code", "Title", "Available", "QA Flags"]
    cat_remote = [cat_header, ["DOC-01", "Handbook", "No", "OK"]]
    cat_plan = compute_sync_plan(
        tab_title="Catalog",
        schema=schema,
        remote_rows=cat_remote,
        local_records=[{"_pk": "DOC-01", "C": "Yes"}],
    )
    assert cat_plan.rows_to_update == 1


def test_reconciler_inline_records_stale_lock_and_template_guard() -> None:
    """ReconcilerService supports inline records, detects StalePlanError, and runs TemplateGuard."""
    schema = ReconcilerSchema.from_yaml(EXAMPLES_DIR / "inventory_catalog.schema.yaml")

    class _FakeGw:
        def __init__(self) -> None:
            self.rows: list[list[RawCellScalar]] = [
                [
                    "SKU",
                    "Product Name",
                    "Category",
                    "Quantity",
                    "Unit Price",
                    "Total Value",
                    "Stock Status",
                    "Warehouse Notes",
                ],
                [
                    "SKU-1",
                    "Mouse",
                    "Hardware",
                    10,
                    25.0,
                    '=IF(AND(ISNUMBER(D2), ISNUMBER(E2)), D2*E2, "")',
                    "In Stock",
                    "Bin A",
                ],
            ]

        async def read_spreadsheet_info(self, spreadsheet_id: str) -> dict[str, Any]:
            return {"sheets": []}

        async def read_tab_values(
            self, spreadsheet_id: str, tab_title: str, render_option: str = "FORMULA"
        ) -> list[list[RawCellScalar]]:
            return [list(r) for r in self.rows]

        async def read_tab_structure(self, spreadsheet_id: str, tab_title: str) -> dict[str, Any]:
            return {
                "properties": {
                    "sheetId": 1,
                    "title": tab_title,
                    "gridProperties": {"frozenRowCount": 0},
                },
                "bandedRanges": [{}, {}],
                "conditionalFormats": [],
                "tables": [
                    {"range": {"endColumnIndex": 7, "endRowIndex": 2}, "columnProperties": []}
                ],
            }

        async def duplicate_sheet(
            self, spreadsheet_id: str, source_tab: str, target_title: str
        ) -> int:
            return 2

        async def apply_atomic_batch(
            self, spreadsheet_id: str, requests: Sequence[dict[str, object]]
        ) -> None:
            return None

    gw = _FakeGw()
    svc = ReconcilerService(
        spreadsheet_id="test_sheet",
        schema=schema,
        gateway=gw,
        source_repo=None,
        plan_store=InMemoryPlanStore(),
    )

    drifts = asyncio.run(svc.inspect_drift("inventory"))
    codes = {d.code for d in drifts}
    assert "ORPHAN_BANDED_RANGES" in codes
    assert "MISSING_OPTIONAL_HUMAN_COLUMN" in codes

    # Inline records without any file repository
    inline: list[Mapping[str, RawCellScalar]] = [
        {
            "_pk": "SKU-1",
            "A": "SKU-1",
            "B": "Mouse Pro",
            "C": "Hardware",
            "D": 15,
            "E": 29.0,
            "G": "In Stock",
        }
    ]
    plans = asyncio.run(svc.plan_sync("inventory", records=inline))
    assert not plans[0].is_noop

    # Mutate remote state -> StalePlanError
    gw.rows[1][3] = 99
    with pytest.raises(StalePlanError):
        asyncio.run(svc.apply_sync(plans[0].plan_id))

    # TemplateGuard direct check
    guard = TemplateGuard(schema)
    assert guard.inspect_tab("Inventory", asyncio.run(gw.read_tab_structure("x", "Inventory")))
