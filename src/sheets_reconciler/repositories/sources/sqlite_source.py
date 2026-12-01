"""Read-only parameterized SQLite source repository (safe SELECT-only execution)."""

from __future__ import annotations

import asyncio
import re
import sqlite3
from collections.abc import Mapping, Sequence
from pathlib import Path

from sheets_reconciler.domain.exceptions import SourceConfigurationError
from sheets_reconciler.domain.models import ReconcilerSchema
from sheets_reconciler.domain.policies import RawCellScalar
from sheets_reconciler.repositories.sources.json_source import JsonSourceRepository

_FORBIDDEN_SQL_RE = re.compile(
    r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|REPLACE|ATTACH|DETACH|PRAGMA|VACUUM)\b",
    flags=re.IGNORECASE,
)


def _validate_readonly_select(query: str) -> str:
    cleaned = query.strip()
    if not cleaned:
        raise SourceConfigurationError("SQLite source requires a non-empty SELECT query.")
    if ";" in cleaned.rstrip(";"):
        raise SourceConfigurationError("Multi-statement SQL queries are forbidden.")
    if not cleaned.upper().startswith("SELECT "):
        raise SourceConfigurationError("SQLite source only allows read-only SELECT queries.")
    if _FORBIDDEN_SQL_RE.search(cleaned):
        raise SourceConfigurationError(
            "Mutating or DDL SQL keywords are forbidden in SELECT query."
        )
    return cleaned.rstrip(";")


class SqliteSourceRepository:
    """Reads records from a SQLite database in strict read-only URI mode."""

    def __init__(
        self,
        db_path: Path,
        query: str,
        schema: ReconcilerSchema,
        params: Sequence[RawCellScalar] = (),
        overrides_path: Path | None = None,
    ) -> None:
        self._db_path = db_path
        self._query = _validate_readonly_select(query)
        self._params = tuple(params)
        self._schema = schema
        self._sidecar = JsonSourceRepository(
            db_path,
            overrides_path=overrides_path or db_path.with_suffix(".human_overrides.json"),
        )

    def _read_sync(self, tab_key: str) -> list[Mapping[str, RawCellScalar]]:
        if not self._db_path.is_file():
            raise SourceConfigurationError(f"SQLite database not found: {self._db_path}")
        tab = next((t for t in self._schema.tabs if t.key == tab_key), None)
        if tab is None:
            return []

        name_to_letter = {col.name.lower(): letter for letter, col in tab.columns.items()}
        pk_col = tab.primary_key.column if tab.primary_key and tab.primary_key.column else "A"

        uri = f"file:{self._db_path.resolve().as_posix()}?mode=ro"
        conn = sqlite3.connect(uri, uri=True)
        conn.row_factory = sqlite3.Row
        try:
            cur = conn.execute(self._query, self._params)
            records: list[Mapping[str, RawCellScalar]] = []
            for row in cur.fetchall():
                mapped: dict[str, RawCellScalar] = {}
                for col_name in row.keys():  # noqa: SIM118
                    val = row[col_name]
                    if col_name in tab.columns:
                        mapped[col_name] = val
                    elif col_name.lower() in name_to_letter:
                        mapped[name_to_letter[col_name.lower()]] = val
                    elif col_name == "_pk":
                        mapped["_pk"] = val
                if "_pk" not in mapped and pk_col in mapped:
                    mapped["_pk"] = mapped[pk_col]
                if mapped:
                    records.append(mapped)
            return records
        finally:
            conn.close()

    async def load_tab_records(self, tab_key: str) -> list[Mapping[str, RawCellScalar]]:
        """Execute parameterized read-only SELECT query asynchronously."""
        return await asyncio.to_thread(self._read_sync, tab_key)

    async def save_human_overrides(
        self,
        tab_key: str,
        overrides: Mapping[str, Mapping[str, RawCellScalar]],
    ) -> int:
        """Persist human overrides atomically to a JSON sidecar file."""
        return await self._sidecar.save_human_overrides(tab_key, overrides)
