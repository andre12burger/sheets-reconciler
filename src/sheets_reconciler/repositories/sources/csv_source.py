"""Generic CSV file source repository with schema-driven column mapping."""

from __future__ import annotations

import asyncio
import csv
from collections.abc import Mapping
from pathlib import Path

from sheets_reconciler.domain.exceptions import SourceConfigurationError
from sheets_reconciler.domain.models import ReconcilerSchema
from sheets_reconciler.domain.policies import RawCellScalar
from sheets_reconciler.repositories.sources.json_source import JsonSourceRepository


class CsvSourceRepository:
    """Reads records from a CSV file mapping header names (or column letters) via schema."""

    def __init__(
        self,
        csv_path: Path,
        schema: ReconcilerSchema,
        overrides_path: Path | None = None,
    ) -> None:
        self._path = csv_path
        self._schema = schema
        self._sidecar = JsonSourceRepository(
            csv_path,
            overrides_path=overrides_path or csv_path.with_suffix(".human_overrides.json"),
        )

    def _read_sync(self, tab_key: str) -> list[Mapping[str, RawCellScalar]]:
        if not self._path.is_file():
            raise SourceConfigurationError(f"CSV source file not found: {self._path}")
        tab = next((t for t in self._schema.tabs if t.key == tab_key), None)
        if tab is None:
            return []

        name_to_letter = {col.name.lower(): letter for letter, col in tab.columns.items()}
        pk_col = tab.primary_key.column if tab.primary_key and tab.primary_key.column else "A"

        records: list[Mapping[str, RawCellScalar]] = []
        with self._path.open("r", encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            for row in reader:
                mapped: dict[str, RawCellScalar] = {}
                for header, val in row.items():
                    if header is None:
                        continue
                    h_clean = header.strip()
                    if h_clean in tab.columns:
                        mapped[h_clean] = val
                    elif h_clean.lower() in name_to_letter:
                        mapped[name_to_letter[h_clean.lower()]] = val
                    elif h_clean == "_pk":
                        mapped["_pk"] = val
                if "_pk" not in mapped and pk_col in mapped:
                    mapped["_pk"] = mapped[pk_col]
                if mapped:
                    records.append(mapped)
        return records

    async def load_tab_records(self, tab_key: str) -> list[Mapping[str, RawCellScalar]]:
        """Load desired records from CSV asynchronously."""
        return await asyncio.to_thread(self._read_sync, tab_key)

    async def save_human_overrides(
        self,
        tab_key: str,
        overrides: Mapping[str, Mapping[str, RawCellScalar]],
    ) -> int:
        """Persist human overrides atomically to a JSON sidecar file."""
        return await self._sidecar.save_human_overrides(tab_key, overrides)
