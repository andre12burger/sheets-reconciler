"""High-level ReconcilerService orchestrating drift inspection, pull, plan, apply, and bootstrap."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence

import structlog

from sheets_reconciler.domain.exceptions import StalePlanError
from sheets_reconciler.domain.models import (
    ApplySummary,
    BootstrapSummary,
    ColumnOwner,
    DriftItem,
    PullSummary,
    ReconcilerSchema,
    SyncPlan,
    TabSchema,
)
from sheets_reconciler.domain.policies import RawCellScalar, col_letter_to_index, should_skip_row
from sheets_reconciler.repositories.interfaces import LocalSourceRepository, SheetsGateway
from sheets_reconciler.repositories.plan_store import InMemoryPlanStore
from sheets_reconciler.services.batch_serializer import serialize_sync_plan
from sheets_reconciler.services.diff_engine import compute_sync_plan, extract_primary_key_from_row
from sheets_reconciler.services.template_guard import TemplateGuard

logger = structlog.get_logger(__name__)


def compute_remote_state_hash(rows: Sequence[Sequence[RawCellScalar]]) -> str:
    """Compute a deterministic SHA-256 hash of remote tab values for optimistic locking."""
    encoded = json.dumps(rows, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


class ReconcilerService:
    """Declarative Google Sheets reconciler with optimistic locking and human-edit protection."""

    def __init__(
        self,
        *,
        spreadsheet_id: str,
        schema: ReconcilerSchema,
        gateway: SheetsGateway,
        source_repo: LocalSourceRepository | None,
        plan_store: InMemoryPlanStore,
    ) -> None:
        self._spreadsheet_id = spreadsheet_id
        self._schema = schema
        self._gateway = gateway
        self._source_repo = source_repo
        self._plan_store = plan_store
        self._guard = TemplateGuard(schema)

    def _resolve_titles(self, tab_key_or_title: str | None) -> list[tuple[TabSchema, str]]:
        pairs: list[tuple[TabSchema, str]] = []
        if tab_key_or_title is None:
            for tab in self._schema.tabs:
                for t in tab.resolved_titles():
                    pairs.append((tab, t))
            return pairs

        for tab in self._schema.tabs:
            if tab.key == tab_key_or_title:
                for t in tab.resolved_titles():
                    pairs.append((tab, t))
                return pairs
            if tab_key_or_title in tab.resolved_titles():
                return [(tab, tab_key_or_title)]
        raise KeyError(f"Unknown tab key or title: '{tab_key_or_title}'.")

    async def inspect_drift(self, tab_key_or_title: str | None = None) -> list[DriftItem]:
        """Inspect one or all schema tabs for structural and formula drifts."""
        all_drifts: list[DriftItem] = []
        for _tab, title in self._resolve_titles(tab_key_or_title):
            structure = await self._gateway.read_tab_structure(self._spreadsheet_id, title)
            rows = await self._gateway.read_tab_values(
                self._spreadsheet_id, title, render_option="FORMULA"
            )
            all_drifts.extend(self._guard.inspect_tab(title, structure, rows))
        return all_drifts

    async def pull_human_edits(self, tab_key_or_title: str) -> list[PullSummary]:
        """Pull human-owned columns from Sheets and persist them atomically to local storage."""
        summaries: list[PullSummary] = []
        for tab, title in self._resolve_titles(tab_key_or_title):
            if tab.primary_key is None:
                continue
            human_cols = [
                (col_letter, col_schema)
                for col_letter, col_schema in tab.columns.items()
                if col_schema.pull_back
                or col_schema.owner == ColumnOwner.HUMAN_PRESERVE_IF_PREFIXED
            ]
            if not human_cols:
                continue

            remote_rows = await self._gateway.read_tab_values(
                self._spreadsheet_id, title, render_option="FORMULA"
            )
            overrides: dict[str, dict[str, RawCellScalar]] = {}
            matched = 0

            for offset, row in enumerate(remote_rows[1:], start=2):
                row_list = list(row)
                if should_skip_row(row_list, tab.skip_rows_when):
                    continue
                try:
                    pk = extract_primary_key_from_row(row_list, tab.primary_key, offset)
                except Exception:
                    continue
                matched += 1
                row_overrides: dict[str, RawCellScalar] = {}
                for col_letter, col_schema in human_cols:
                    c_idx = col_letter_to_index(col_letter)
                    if c_idx >= len(row_list):
                        continue
                    val = row_list[c_idx]
                    if val is None or str(val).strip() == "":
                        continue
                    if col_schema.owner == ColumnOwner.HUMAN_PRESERVE_IF_PREFIXED:
                        prefix = col_schema.prefix or "[HUMAN]"
                        if not str(val).startswith(prefix):
                            continue
                    row_overrides[col_letter] = val
                if row_overrides:
                    overrides[pk] = row_overrides

            saved = 0
            if self._source_repo is not None:
                saved = await self._source_repo.save_human_overrides(tab.key, overrides)
            logger.info(
                "pull_human_edits_done",
                tab_title=title,
                records_matched=matched,
                overrides_saved=saved,
            )
            summaries.append(
                PullSummary(tab_title=title, records_matched=matched, overrides_saved=saved)
            )
        return summaries

    async def plan_sync(
        self,
        tab_key_or_title: str,
        *,
        force_shrink: bool = False,
        records: Sequence[Mapping[str, RawCellScalar]] | None = None,
    ) -> list[SyncPlan]:
        """Compute and store deterministic SyncPlan(s) from configured source or inline records."""
        plans: list[SyncPlan] = []
        for tab, title in self._resolve_titles(tab_key_or_title):
            remote_rows = await self._gateway.read_tab_values(
                self._spreadsheet_id, title, render_option="FORMULA"
            )
            remote_hash = compute_remote_state_hash(remote_rows)

            if records is not None:
                local_records = list(records)
            elif self._source_repo is not None:
                local_records = await self._source_repo.load_tab_records(tab.key)
            else:
                local_records = []

            plan = compute_sync_plan(
                tab_title=title,
                schema=self._schema,
                remote_rows=remote_rows,
                local_records=local_records,
                force_shrink=force_shrink,
            )
            self._plan_store.put(plan, remote_hash)
            logger.info(
                "plan_sync_created",
                plan_id=plan.plan_id,
                tab_title=title,
                rows_to_insert=plan.rows_to_insert,
                rows_to_update=plan.rows_to_update,
                rows_to_delete=plan.rows_to_delete,
                preserved_human_cells=plan.preserved_human_cells,
            )
            plans.append(plan)
        return plans

    async def apply_sync(self, plan_id: str) -> ApplySummary:
        """Atomically apply a previously generated SyncPlan after verifying optimistic lock."""
        stored = self._plan_store.get(plan_id)
        plan = stored.plan

        if plan.is_noop:
            self._plan_store.pop(plan_id)
            return ApplySummary(
                plan_id=plan.plan_id,
                tab_title=plan.tab_title,
                applied=False,
                requests_sent=0,
                rows_inserted=0,
                rows_updated=0,
                rows_deleted=0,
            )

        current_rows = await self._gateway.read_tab_values(
            self._spreadsheet_id, plan.tab_title, render_option="FORMULA"
        )
        if compute_remote_state_hash(current_rows) != stored.remote_state_hash:
            raise StalePlanError(
                f"Tab '{plan.tab_title}' changed remotely since plan '{plan_id}' was created. "
                "Re-run plan_sync before applying."
            )

        structure = await self._gateway.read_tab_structure(self._spreadsheet_id, plan.tab_title)
        props = structure.get("properties", {})
        sheet_id = int(props["sheetId"]) if isinstance(props, dict) else 0

        requests = serialize_sync_plan(
            plan,
            sheet_id=sheet_id,
            forbidden_ops=self._schema.safety_guards.forbid_operations,
        )
        await self._gateway.apply_atomic_batch(self._spreadsheet_id, requests)
        self._plan_store.pop(plan_id)

        logger.info(
            "apply_sync_done",
            plan_id=plan.plan_id,
            tab_title=plan.tab_title,
            requests_sent=len(requests),
        )
        return ApplySummary(
            plan_id=plan.plan_id,
            tab_title=plan.tab_title,
            applied=True,
            requests_sent=len(requests),
            rows_inserted=plan.rows_to_insert,
            rows_updated=plan.rows_to_update,
            rows_deleted=plan.rows_to_delete,
        )

    async def bootstrap_tab(self, template_key: str, target_title: str) -> BootstrapSummary:
        """Duplicate a hidden _Template_* tab via API v4 and verify its Dropdown columns."""
        matched_tab = next((t for t in self._schema.tabs if t.key == template_key), None)
        if matched_tab is None or not matched_tab.template_tab:
            raise KeyError(f"No template_tab declared for key '{template_key}'.")

        new_sheet_id = await self._gateway.duplicate_sheet(
            self._spreadsheet_id,
            matched_tab.template_tab,
            target_title,
        )
        await self._gateway.apply_atomic_batch(
            self._spreadsheet_id,
            [
                {
                    "updateSheetProperties": {
                        "properties": {"sheetId": new_sheet_id, "hidden": False},
                        "fields": "hidden",
                    }
                }
            ],
        )
        structure = await self._gateway.read_tab_structure(self._spreadsheet_id, target_title)
        tables = structure.get("tables", [])
        dd_count = 0
        if isinstance(tables, list) and tables:
            dd_count = sum(
                1
                for c in tables[0].get("columnProperties", [])
                if isinstance(c, dict) and c.get("columnType") == "DROPDOWN"
            )
        return BootstrapSummary(
            template_tab=matched_tab.template_tab,
            target_title=target_title,
            new_sheet_id=new_sheet_id,
            dropdown_columns_verified=dd_count,
        )
