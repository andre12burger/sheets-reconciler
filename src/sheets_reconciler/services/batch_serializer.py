"""Atomic Google Sheets API v4 spreadsheets.batchUpdate serializer with safety guards."""

from __future__ import annotations

from collections.abc import Sequence

from sheets_reconciler.domain.exceptions import DestructiveOpBlockedError
from sheets_reconciler.domain.models import (
    BoolCell,
    EmptyCell,
    FormulaCell,
    GridCellPatch,
    NumberCell,
    RowDimensionMutation,
    StringCell,
    SyncActionKind,
    SyncPlan,
    TypedCellValue,
)


def serialize_cell_value(cell: TypedCellValue) -> dict[str, object]:
    """Serialize a TypedCellValue into a Sheets CellData dict (userEnteredValue only)."""
    if isinstance(cell, EmptyCell):
        return {"userEnteredValue": {}}
    if isinstance(cell, NumberCell):
        return {"userEnteredValue": {"numberValue": cell.value}}
    if isinstance(cell, StringCell):
        return {"userEnteredValue": {"stringValue": cell.value}}
    if isinstance(cell, BoolCell):
        return {"userEnteredValue": {"boolValue": cell.value}}
    if isinstance(cell, FormulaCell):
        return {"userEnteredValue": {"formulaValue": cell.value}}
    raise TypeError(f"Unsupported TypedCellValue: {type(cell)!r}")


def assert_no_forbidden_ops(
    requests: Sequence[dict[str, object]],
    forbidden_ops: Sequence[str] = ("updateTable", "uploadXlsxOverwrite"),
) -> None:
    """Fail fast if any request in a batch attempts a forbidden destructive operation."""
    forbidden_set = set(forbidden_ops)
    for idx, req in enumerate(requests):
        bad_keys = forbidden_set.intersection(req.keys())
        if bad_keys:
            raise DestructiveOpBlockedError(
                f"Forbidden operation(s) {sorted(bad_keys)} detected at requests[{idx}]. "
                "updateTable resets Dropdown Chip colors and is permanently blocked."
            )


def _serialize_dimension_mutation(
    mutation: RowDimensionMutation,
    sheet_id: int,
) -> dict[str, object]:
    if mutation.action == SyncActionKind.INSERT_ROWS:
        return {
            "insertDimension": {
                "range": {
                    "sheetId": sheet_id,
                    "dimension": "ROWS",
                    "startIndex": mutation.start_index,
                    "endIndex": mutation.end_index,
                },
                "inheritFromBefore": mutation.inherit_from_before,
            }
        }
    return {
        "deleteDimension": {
            "range": {
                "sheetId": sheet_id,
                "dimension": "ROWS",
                "startIndex": mutation.start_index,
                "endIndex": mutation.end_index,
            }
        }
    }


def _serialize_cell_patch(patch: GridCellPatch, sheet_id: int) -> dict[str, object]:
    num_rows = len(patch.rows)
    num_cols = max((len(r) for r in patch.rows), default=0)
    return {
        "updateCells": {
            "range": {
                "sheetId": sheet_id,
                "startRowIndex": patch.start_row_index,
                "endRowIndex": patch.start_row_index + num_rows,
                "startColumnIndex": patch.start_col_index,
                "endColumnIndex": patch.start_col_index + num_cols,
            },
            "rows": [
                {"values": [serialize_cell_value(cell) for cell in row]} for row in patch.rows
            ],
            "fields": "userEnteredValue",
        }
    }


def serialize_sync_plan(
    plan: SyncPlan,
    sheet_id: int,
    forbidden_ops: Sequence[str] = ("updateTable", "uploadXlsxOverwrite"),
) -> list[dict[str, object]]:
    """Convert a SyncPlan into a single atomic spreadsheets.batchUpdate request list."""
    deletes = sorted(
        (m for m in plan.dimension_mutations if m.action == SyncActionKind.DELETE_ROWS),
        key=lambda m: m.start_index,
        reverse=True,
    )
    inserts = sorted(
        (m for m in plan.dimension_mutations if m.action == SyncActionKind.INSERT_ROWS),
        key=lambda m: m.start_index,
    )

    requests: list[dict[str, object]] = []
    for mut in deletes:
        requests.append(_serialize_dimension_mutation(mut, sheet_id))
    for mut in inserts:
        requests.append(_serialize_dimension_mutation(mut, sheet_id))
    for patch in plan.cell_patches:
        requests.append(_serialize_cell_patch(patch, sheet_id))

    assert_no_forbidden_ops(requests, forbidden_ops)
    return requests
