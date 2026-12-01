"""Async repository Protocols decoupling domain logic from transport and storage."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Protocol

from sheets_reconciler.domain.policies import RawCellScalar


class SheetsGateway(Protocol):
    """Abstract gateway executing atomic Google Sheets API v4 operations."""

    async def read_spreadsheet_info(self, spreadsheet_id: str) -> dict[str, Any]:
        """Read full spreadsheet metadata including all sheets and tables."""
        ...

    async def read_tab_values(
        self,
        spreadsheet_id: str,
        tab_title: str,
        render_option: str = "FORMULA",
    ) -> list[list[RawCellScalar]]:
        """Read all grid values from a sheet tab using FORMULA or UNFORMATTED_VALUE."""
        ...

    async def read_tab_structure(
        self,
        spreadsheet_id: str,
        tab_title: str,
    ) -> dict[str, Any]:
        """Read table range, dropdown rules, bandedRanges, conditionalFormats, and freeze state."""
        ...

    async def duplicate_sheet(
        self,
        spreadsheet_id: str,
        source_tab: str,
        target_title: str,
    ) -> int:
        """Duplicate a _Template tab preserving Dropdown Chip colors and multi-select flags."""
        ...

    async def apply_atomic_batch(
        self,
        spreadsheet_id: str,
        requests: Sequence[dict[str, object]],
    ) -> None:
        """Apply dimension mutations and typed updateCells in one atomic batchUpdate call."""
        ...


class LocalSourceRepository(Protocol):
    """Abstract repository reading desired records and persisting human overrides locally."""

    async def load_tab_records(self, tab_key: str) -> list[Mapping[str, RawCellScalar]]:
        """Load desired local records mapped by column letter plus '_pk'."""
        ...

    async def save_human_overrides(
        self,
        tab_key: str,
        overrides: Mapping[str, Mapping[str, RawCellScalar]],
    ) -> int:
        """Persist human-edited columns pulled back from Sheets atomically."""
        ...
