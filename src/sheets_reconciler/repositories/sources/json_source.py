"""Generic JSON file source repository with atomic sidecar human-override persistence."""

from __future__ import annotations

import asyncio
import json
import os
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from sheets_reconciler.domain.exceptions import SourceConfigurationError
from sheets_reconciler.domain.policies import RawCellScalar


def _write_json_atomic(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        dir=str(path.parent),
        prefix=f".{path.stem}_",
        suffix=".tmp",
        delete=False,
    ) as tf:
        json.dump(payload, tf, ensure_ascii=False, indent=2)
        tf.flush()
        os.fsync(tf.fileno())
        tmp_path = Path(tf.name)
    os.replace(tmp_path, path)


class JsonSourceRepository:
    """Reads records from a JSON list (or tab-keyed dict) and persists overrides to a sidecar."""

    def __init__(self, json_path: Path, overrides_path: Path | None = None) -> None:
        self._path = json_path
        self._overrides_path = overrides_path or json_path.with_suffix(".human_overrides.json")

    def _read_sync(self, tab_key: str) -> list[Mapping[str, RawCellScalar]]:
        if not self._path.is_file():
            raise SourceConfigurationError(f"JSON source file not found: {self._path}")
        raw = json.loads(self._path.read_text(encoding="utf-8"))
        if isinstance(raw, list):
            return [dict(item) for item in raw if isinstance(item, dict)]
        if isinstance(raw, dict):
            tab_rows = raw.get(tab_key, [])
            if isinstance(tab_rows, list):
                return [dict(item) for item in tab_rows if isinstance(item, dict)]
            return []
        raise SourceConfigurationError(
            f"Unsupported JSON root type '{type(raw).__name__}' in {self._path}."
        )

    async def load_tab_records(self, tab_key: str) -> list[Mapping[str, RawCellScalar]]:
        """Load desired records for ``tab_key`` asynchronously via thread pool."""
        return await asyncio.to_thread(self._read_sync, tab_key)

    async def save_human_overrides(
        self,
        tab_key: str,
        overrides: Mapping[str, Mapping[str, RawCellScalar]],
    ) -> int:
        """Atomically persist pulled human overrides to the sidecar JSON file."""
        if not overrides:
            return 0

        def _save() -> int:
            existing: dict[str, dict[str, dict[str, RawCellScalar]]] = {}
            if self._overrides_path.is_file():
                existing = json.loads(self._overrides_path.read_text(encoding="utf-8"))
            tab_bucket = existing.setdefault(tab_key, {})
            saved = 0
            for pk, cols in overrides.items():
                cur = dict(tab_bucket.get(pk, {}))
                merged = {**cur, **dict(cols)}
                if merged != cur:
                    tab_bucket[pk] = merged
                    saved += 1
            if saved > 0:
                _write_json_atomic(self._overrides_path, existing)
            return saved

        return await asyncio.to_thread(_save)
