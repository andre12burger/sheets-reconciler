"""Pure diff engine computing minimal, safe, idempotent SyncPlans without I/O."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence

from sheets_reconciler.domain.exceptions import PrimaryKeyError, ShrinkGuardError
from sheets_reconciler.domain.models import (
    BoolCell,
    ColumnOwner,
    EmptyCell,
    FormulaCell,
    GridCellPatch,
    NumberCell,
    PrimaryKeySpec,
    ReconcilerSchema,
    RowDimensionMutation,
    RowSyncMode,
    StringCell,
    SyncActionKind,
    SyncPlan,
    TabSchema,
    TypedCellValue,
)
from sheets_reconciler.domain.policies import (
    RawCellScalar,
    col_letter_to_index,
    resolve_cell_ownership,
    should_skip_row,
    to_typed_cell,
)
from sheets_reconciler.services.formula_builder import (
    FormulaBuilder,
    extract_drive_file_id_from_hyperlink,
)

LocalRowDict = Mapping[str, RawCellScalar]


def extract_primary_key_from_row(
    row: Sequence[RawCellScalar],
    pk_spec: PrimaryKeySpec,
    row_num_1based: int,
) -> str:
    """Extract a stable string primary key from a remote sheet row (read with FORMULA)."""
    if pk_spec.source == "composite":
        parts_out: list[str] = []
        for part in pk_spec.parts:
            col_idx = col_letter_to_index(part.column)
            raw = row[col_idx] if col_idx < len(row) else None
            if part.source == "hyperlink_drive_key":
                fid = extract_drive_file_id_from_hyperlink(str(raw or ""))
                if not fid:
                    raise PrimaryKeyError(
                        f"Row {row_num_1based}: cannot extract Drive ID from column {part.column}."
                    )
                parts_out.append(fid)
            elif part.source == "cell_int":
                if raw is None or str(raw).strip() == "":
                    raise PrimaryKeyError(
                        f"Row {row_num_1based}: empty integer key in column {part.column}."
                    )
                parts_out.append(str(int(float(str(raw)))))
            else:
                val = str(raw or "").strip()
                if not val:
                    raise PrimaryKeyError(
                        f"Row {row_num_1based}: empty string key in column {part.column}."
                    )
                parts_out.append(val)
        return "::".join(parts_out)

    assert pk_spec.column is not None
    col_idx = col_letter_to_index(pk_spec.column)
    raw = row[col_idx] if col_idx < len(row) else None

    if pk_spec.source == "hyperlink_drive_key":
        fid = extract_drive_file_id_from_hyperlink(str(raw or ""))
        if not fid:
            raise PrimaryKeyError(
                f"Row {row_num_1based}: cannot extract Drive ID from column {pk_spec.column}."
            )
        return fid

    if pk_spec.source == "cell_int":
        if raw is None or str(raw).strip() == "":
            raise PrimaryKeyError(
                f"Row {row_num_1based}: empty integer key in column {pk_spec.column}."
            )
        return str(int(float(str(raw))))

    val = str(raw or "").strip()
    if not val:
        raise PrimaryKeyError(f"Row {row_num_1based}: empty string key in column {pk_spec.column}.")
    return val


def _cells_equal(desired: TypedCellValue, remote_raw: RawCellScalar) -> bool:
    if isinstance(desired, EmptyCell):
        return remote_raw is None or str(remote_raw).strip() == ""

    if isinstance(desired, NumberCell):
        if isinstance(remote_raw, bool):
            return False
        if isinstance(remote_raw, (int, float)):
            return abs(float(remote_raw) - float(desired.value)) < 1e-6
        if isinstance(remote_raw, str):
            cleaned = remote_raw.strip().replace("%", "").replace(",", ".")
            try:
                num = float(cleaned)
                if "%" in remote_raw:
                    num /= 100.0
                return abs(num - float(desired.value)) < 1e-6
            except ValueError:
                return False
        return False

    if isinstance(desired, BoolCell):
        if isinstance(remote_raw, bool):
            return remote_raw is desired.value
        return str(remote_raw).strip().upper() == str(desired.value).upper()

    if isinstance(desired, (StringCell, FormulaCell)):
        return str(remote_raw or "") == desired.value

    return False


def _group_cell_patches(
    sheet_title: str,
    pending_cells: dict[tuple[int, int], TypedCellValue],
) -> tuple[GridCellPatch, ...]:
    if not pending_cells:
        return ()

    by_row: dict[int, list[tuple[int, TypedCellValue]]] = {}
    for (r_idx, c_idx), cell in sorted(pending_cells.items()):
        by_row.setdefault(r_idx, []).append((c_idx, cell))

    row_spans: list[tuple[int, int, tuple[TypedCellValue, ...]]] = []
    for r_idx in sorted(by_row):
        cols = by_row[r_idx]
        span_start = cols[0][0]
        span_vals: list[TypedCellValue] = [cols[0][1]]
        prev_c = span_start
        for c_idx, cell in cols[1:]:
            if c_idx == prev_c + 1:
                span_vals.append(cell)
            else:
                row_spans.append((r_idx, span_start, tuple(span_vals)))
                span_start = c_idx
                span_vals = [cell]
            prev_c = c_idx
        row_spans.append((r_idx, span_start, tuple(span_vals)))

    patches: list[GridCellPatch] = []
    used = [False] * len(row_spans)
    for i, (r0, c0, vals0) in enumerate(row_spans):
        if used[i]:
            continue
        used[i] = True
        block_rows: list[tuple[TypedCellValue, ...]] = [vals0]
        cur_r = r0
        width = len(vals0)
        for j in range(i + 1, len(row_spans)):
            if used[j]:
                continue
            rj, cj, valsj = row_spans[j]
            if rj == cur_r + 1 and cj == c0 and len(valsj) == width:
                used[j] = True
                block_rows.append(valsj)
                cur_r = rj
        patches.append(
            GridCellPatch(
                sheet_title=sheet_title,
                start_row_index=r0,
                start_col_index=c0,
                rows=tuple(block_rows),
            )
        )

    patches.sort(key=lambda p: (p.start_row_index, p.start_col_index))
    return tuple(patches)


def compute_sync_plan(
    *,
    tab_title: str,
    schema: ReconcilerSchema,
    remote_rows: Sequence[Sequence[RawCellScalar]],
    local_records: Sequence[LocalRowDict],
    force_shrink: bool = False,
) -> SyncPlan:
    """Compute a deterministic, non-destructive SyncPlan for a single sheet tab."""
    tab: TabSchema = schema.get_tab_by_title(tab_title)
    fb = FormulaBuilder(schema.spreadsheet, schema.formula_templates)
    remote_data_rows = list(remote_rows[1:]) if len(remote_rows) > 1 else []
    pending_cells: dict[tuple[int, int], TypedCellValue] = {}
    dim_mutations: list[RowDimensionMutation] = []

    rows_to_insert = 0
    rows_to_update = 0
    rows_to_delete = 0
    preserved_human_cells = 0

    if tab.row_sync_mode == RowSyncMode.FORMULA_AUDIT_ONLY:
        return SyncPlan(
            plan_id=_hash_plan(tab_title, (), ()),
            tab_title=tab_title,
            rows_to_insert=0,
            rows_to_update=0,
            rows_to_delete=0,
            preserved_human_cells=0,
        )

    if tab.row_sync_mode == RowSyncMode.UPDATE_ONLY_MATCHED:
        assert tab.primary_key is not None
        local_by_pk: dict[str, LocalRowDict] = {}
        for rec in local_records:
            pk = str(rec.get("_pk", "")).strip()
            if not pk:
                raise PrimaryKeyError(f"Local record missing '_pk' for tab '{tab_title}'.")
            if pk in local_by_pk:
                raise PrimaryKeyError(f"Duplicate local '_pk' '{pk}' for tab '{tab_title}'.")
            local_by_pk[pk] = rec

        for offset, r_row in enumerate(remote_data_rows):
            row_idx_0 = offset + 1
            row_list = list(r_row)
            if should_skip_row(row_list, tab.skip_rows_when):
                continue
            try:
                pk = extract_primary_key_from_row(row_list, tab.primary_key, row_idx_0 + 1)
            except PrimaryKeyError:
                continue
            desired_rec = local_by_pk.get(pk)
            if desired_rec is None:
                continue

            row_changed = False
            for col_letter, col_schema in tab.columns.items():
                col_idx = col_letter_to_index(col_letter)
                remote_val = row_list[col_idx] if col_idx < len(row_list) else None
                if col_letter not in desired_rec:
                    if col_schema.owner == ColumnOwner.HUMAN and remote_val not in (None, ""):
                        preserved_human_cells += 1
                    continue
                desired_val = desired_rec[col_letter]
                resolved, preserved = resolve_cell_ownership(
                    col_schema, desired_val, remote_val, schema.chip_vocabularies
                )
                if preserved:
                    preserved_human_cells += 1
                if resolved is not None and not _cells_equal(resolved, remote_val):
                    pending_cells[(row_idx_0, col_idx)] = resolved
                    row_changed = True
            if row_changed:
                rows_to_update += 1

    elif tab.row_sync_mode == RowSyncMode.UPSERT_AND_SHRINK:
        assert tab.primary_key is not None
        remote_count = len(remote_data_rows)
        desired_count = len(local_records)

        if desired_count < schema.safety_guards.require_min_data_rows:
            raise ShrinkGuardError(
                f"Tab '{tab_title}': desired row count ({desired_count}) violates "
                f"require_min_data_rows={schema.safety_guards.require_min_data_rows}."
            )

        if remote_count > desired_count:
            to_delete = remote_count - desired_count
            shrink_ratio = to_delete / float(max(1, remote_count))
            if shrink_ratio > schema.safety_guards.max_shrink_ratio and not force_shrink:
                raise ShrinkGuardError(
                    f"Tab '{tab_title}': shrink ratio {shrink_ratio:.2%} "
                    f"({to_delete}/{remote_count} rows) exceeds "
                    f"max_shrink_ratio={schema.safety_guards.max_shrink_ratio:.0%}. "
                    "Pass force=True to override."
                )
            rows_to_delete = to_delete
            dim_mutations.append(
                RowDimensionMutation(
                    sheet_title=tab_title,
                    action=SyncActionKind.DELETE_ROWS,
                    start_index=1 + desired_count,
                    end_index=1 + remote_count,
                )
            )
        elif desired_count > remote_count:
            to_insert = desired_count - remote_count
            rows_to_insert = to_insert
            insert_at = max(1, 1 + remote_count)
            dim_mutations.append(
                RowDimensionMutation(
                    sheet_title=tab_title,
                    action=SyncActionKind.INSERT_ROWS,
                    start_index=insert_at,
                    end_index=insert_at + to_insert,
                    inherit_from_before=True,
                )
            )

        remote_by_pk: dict[str, list[RawCellScalar]] = {}
        for offset, r_row in enumerate(remote_data_rows):
            row_list = list(r_row)
            try:
                pk = extract_primary_key_from_row(row_list, tab.primary_key, offset + 2)
                remote_by_pk[pk] = row_list
            except PrimaryKeyError:
                continue

        for target_offset, desired_rec in enumerate(local_records):
            row_idx_0 = target_offset + 1
            pk = str(desired_rec.get("_pk", "")).strip()
            current_positional = (
                list(remote_data_rows[target_offset]) if target_offset < remote_count else []
            )
            historical_remote = remote_by_pk.get(pk, current_positional)
            row_changed = False

            for col_letter, col_schema in tab.columns.items():
                col_idx = col_letter_to_index(col_letter)
                pos_val = current_positional[col_idx] if col_idx < len(current_positional) else None
                hist_val = historical_remote[col_idx] if col_idx < len(historical_remote) else None
                desired_val = desired_rec.get(col_letter)

                # Auto-render declarative formula template if not explicitly supplied by source
                if (
                    desired_val is None
                    and col_schema.owner == ColumnOwner.FORMULA
                    and col_schema.template
                    and col_schema.template in schema.formula_templates
                ):
                    desired_val = fb.render_template(
                        col_schema.template, row=row_idx_0 + 1, col=col_letter
                    )

                resolved, preserved = resolve_cell_ownership(
                    col_schema, desired_val, hist_val, schema.chip_vocabularies
                )
                if preserved:
                    preserved_human_cells += 1
                    if hist_val is not None and hist_val != pos_val:
                        pending_cells[(row_idx_0, col_idx)] = to_typed_cell(
                            hist_val, col_schema, schema.chip_vocabularies
                        )
                        row_changed = True
                elif resolved is not None and not _cells_equal(resolved, pos_val):
                    pending_cells[(row_idx_0, col_idx)] = resolved
                    row_changed = True

            if row_changed and target_offset < remote_count:
                rows_to_update += 1

    patches = _group_cell_patches(tab_title, pending_cells)
    mutations_tuple = tuple(dim_mutations)

    return SyncPlan(
        plan_id=_hash_plan(tab_title, mutations_tuple, patches),
        tab_title=tab_title,
        rows_to_insert=rows_to_insert,
        rows_to_update=rows_to_update,
        rows_to_delete=rows_to_delete,
        preserved_human_cells=preserved_human_cells,
        dimension_mutations=mutations_tuple,
        cell_patches=patches,
    )


def _hash_plan(
    tab_title: str,
    mutations: tuple[RowDimensionMutation, ...],
    patches: tuple[GridCellPatch, ...],
) -> str:
    payload = {
        "tab_title": tab_title,
        "mutations": [m.model_dump() for m in mutations],
        "patches": [p.model_dump() for p in patches],
    }
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()
    return f"plan_{digest[:12]}"
