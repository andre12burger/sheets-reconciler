"""Structural drift detector inspecting live Google Sheets metadata against schema."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any, Literal

from sheets_reconciler.domain.models import (
    ColumnOwner,
    ColumnType,
    DriftItem,
    ReconcilerSchema,
    TabSchema,
)
from sheets_reconciler.domain.policies import RawCellScalar, col_letter_to_index

_HARDCODED_RANGE_RE = re.compile(r"\$[A-Z]+\$2:\$[A-Z]+\$\d+|[A-Z]+2:[A-Z]+\d{2,}")


class TemplateGuard:
    """Inspects sheet structure and formulas to surface structural drifts before mutation."""

    def __init__(self, schema: ReconcilerSchema) -> None:
        self._schema = schema

    def inspect_tab(
        self,
        tab_title: str,
        structure: Mapping[str, Any],
        formula_rows: Sequence[Sequence[RawCellScalar]] | None = None,
    ) -> list[DriftItem]:
        """Inspect one tab's live structure and sample formulas for drifts."""
        tab: TabSchema = self._schema.get_tab_by_title(tab_title)
        drifts: list[DriftItem] = []

        props = structure.get("properties", {})
        grid = props.get("gridProperties", {}) if isinstance(props, dict) else {}
        frozen_rows = int(grid.get("frozenRowCount", 0) or 0)
        if frozen_rows < tab.frozen_rows:
            drifts.append(
                DriftItem(
                    tab_title=tab_title,
                    severity="warning",
                    code="MISSING_FROZEN_HEADER",
                    message=f"Expected frozenRowCount >= {tab.frozen_rows}, found {frozen_rows}.",
                )
            )

        banded = structure.get("bandedRanges", [])
        if tab.structured_table and isinstance(banded, list) and len(banded) > 1:
            drifts.append(
                DriftItem(
                    tab_title=tab_title,
                    severity="error",
                    code="ORPHAN_BANDED_RANGES",
                    message=(
                        f"Detected {len(banded)} bandedRanges (expected 1 for single-table tab)."
                    ),
                )
            )

        cfs = structure.get("conditionalFormats", [])
        if isinstance(cfs, list) and len(cfs) > 0:
            drifts.append(
                DriftItem(
                    tab_title=tab_title,
                    severity="warning",
                    code="RESIDUAL_CONDITIONAL_FORMATS",
                    message=(
                        f"Detected {len(cfs)} conditionalFormats "
                        "(may paint cell backgrounds behind Chips)."
                    ),
                )
            )

        tables = structure.get("tables", [])
        if tab.structured_table and isinstance(tables, list) and tables:
            tbl = tables[0]
            tbl_end_col = int(tbl.get("range", {}).get("endColumnIndex", 0) or 0)
            col_props = {
                int(c.get("columnIndex", 0)): c
                for c in tbl.get("columnProperties", [])
                if isinstance(c, dict)
            }

            for col_letter, col_schema in tab.columns.items():
                c_idx = col_letter_to_index(col_letter)
                if c_idx >= tbl_end_col:
                    sev: Literal["info", "warning", "error"] = (
                        "info" if col_schema.owner == ColumnOwner.HUMAN else "warning"
                    )
                    drifts.append(
                        DriftItem(
                            tab_title=tab_title,
                            severity=sev,
                            code="MISSING_OPTIONAL_HUMAN_COLUMN"
                            if col_schema.owner == ColumnOwner.HUMAN
                            else "MISSING_SCHEMA_COLUMN",
                            message=(
                                f"Column {col_letter} ('{col_schema.name}', "
                                f"owner={col_schema.owner}) is declared in schema "
                                f"but not present in table range (endCol={tbl_end_col})."
                            ),
                        )
                    )
                    continue

                if col_schema.type == ColumnType.CHIP and col_schema.vocab:
                    expected_vocab = self._schema.chip_vocabularies.get(col_schema.vocab)
                    remote_col = col_props.get(c_idx, {})
                    remote_vals = [
                        v.get("userEnteredValue")
                        for v in remote_col.get("dataValidationRule", {})
                        .get("condition", {})
                        .get("values", [])
                        if isinstance(v, dict)
                    ]
                    if expected_vocab and set(expected_vocab.values) - set(remote_vals):
                        missing = sorted(set(expected_vocab.values) - set(remote_vals))
                        drifts.append(
                            DriftItem(
                                tab_title=tab_title,
                                severity="warning",
                                code="CHIP_VOCAB_DRIFT",
                                message=(
                                    f"Column {col_letter} ('{col_schema.name}') missing Chip "
                                    f"option(s) in remote dropdown: {missing}."
                                ),
                            )
                        )

        if formula_rows:
            hardcoded_hits: list[str] = []
            for r_offset, row in enumerate(formula_rows[1:5], start=2):
                for c_idx, cell in enumerate(row):
                    if isinstance(cell, str) and cell.startswith("="):
                        if tab.row_sync_mode.value == "formula_audit_only" and r_offset >= 10:
                            continue
                        if _HARDCODED_RANGE_RE.search(cell):
                            hardcoded_hits.append(f"R{r_offset}C{c_idx + 1}")
            if hardcoded_hits:
                drifts.append(
                    DriftItem(
                        tab_title=tab_title,
                        severity="warning",
                        code="HARDCODED_FORMULA_RANGE",
                        message=(
                            f"Found hardcoded row limit in formula(s) at "
                            f"{', '.join(hardcoded_hits[:5])}. Prefer open ranges (e.g. $B$2:$B)."
                        ),
                    )
                )

        return drifts
