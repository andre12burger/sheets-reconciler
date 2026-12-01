"""Optional async Google Sheets gateway backed by the Antigravity `gsheets` CLI."""

from __future__ import annotations

import asyncio
import json
import shutil
import tempfile
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import structlog

from sheets_reconciler.domain.exceptions import GatewayExecutionError
from sheets_reconciler.domain.policies import RawCellScalar
from sheets_reconciler.services.batch_serializer import assert_no_forbidden_ops

logger = structlog.get_logger(__name__)


def _normalize_cell(val: Any) -> RawCellScalar:
    if val is None or isinstance(val, bool):
        return val
    if isinstance(val, float):
        return int(val) if val.is_integer() else round(val, 6)
    if isinstance(val, int):
        return val
    return str(val)


class AntigravityCliGateway:
    """SheetsGateway executing async `gsheets` CLI subprocesses with temp-file JSON payloads."""

    def __init__(
        self,
        gsheets_bin: str = "gsheets",
        timeout_seconds: float = 60.0,
        forbidden_ops: Sequence[str] = ("updateTable", "uploadXlsxOverwrite"),
    ) -> None:
        self._bin = shutil.which(gsheets_bin) or gsheets_bin
        self._timeout = timeout_seconds
        self._forbidden_ops = tuple(forbidden_ops)

    async def _run_cli(self, args: list[str], *, operation: str, tab_title: str = "") -> str:
        t0 = time.perf_counter()
        try:
            proc = await asyncio.create_subprocess_exec(
                self._bin,
                *args,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=self._timeout)
        except TimeoutError as exc:
            raise GatewayExecutionError(
                f"gsheets CLI timed out after {self._timeout}s during '{operation}'."
            ) from exc
        except OSError as exc:
            raise GatewayExecutionError(
                f"Failed to invoke gsheets CLI '{self._bin}' during '{operation}': {exc}"
            ) from exc

        duration_ms = round((time.perf_counter() - t0) * 1000.0, 1)
        stdout = stdout_b.decode("utf-8", errors="replace")
        stderr = stderr_b.decode("utf-8", errors="replace")

        if proc.returncode != 0:
            logger.error(
                "sheets_cli_error",
                operation=operation,
                tab_title=tab_title,
                duration_ms=duration_ms,
                returncode=proc.returncode,
                stderr=stderr[:400],
            )
            raise GatewayExecutionError(
                f"gsheets '{operation}' exited with code {proc.returncode}: {stderr or stdout}"
            )

        logger.info(
            "sheets_cli_ok", operation=operation, tab_title=tab_title, duration_ms=duration_ms
        )
        return stdout

    async def read_spreadsheet_info(self, spreadsheet_id: str) -> dict[str, Any]:
        """Read full spreadsheet metadata via `gsheets readonly info --json`."""
        raw_out = await self._run_cli(
            ["readonly", "info", spreadsheet_id, "--json"],
            operation="read_spreadsheet_info",
        )
        try:
            parsed = json.loads(raw_out)
        except json.JSONDecodeError as exc:
            raise GatewayExecutionError(f"Invalid JSON from readonly info: {exc}") from exc
        return dict(parsed) if isinstance(parsed, dict) else {}

    async def read_tab_values(
        self,
        spreadsheet_id: str,
        tab_title: str,
        render_option: str = "FORMULA",
    ) -> list[list[RawCellScalar]]:
        """Read all values from a sheet tab using FORMULA or UNFORMATTED_VALUE."""
        raw_out = await self._run_cli(
            [
                "readonly",
                "read",
                spreadsheet_id,
                f"'{tab_title}'!A1:ZZ2000",
                "--value-render-option",
                render_option,
                "--json",
            ],
            operation="read_tab_values",
            tab_title=tab_title,
        )
        try:
            parsed = json.loads(raw_out)
        except json.JSONDecodeError as exc:
            raise GatewayExecutionError(
                f"Invalid JSON from read_tab_values for '{tab_title}': {exc}"
            ) from exc
        if not isinstance(parsed, list):
            raise GatewayExecutionError(f"Expected JSON list for '{tab_title}'.")
        return [[_normalize_cell(c) for c in row] for row in parsed]

    async def read_tab_structure(self, spreadsheet_id: str, tab_title: str) -> dict[str, Any]:
        """Read metadata for a single tab."""
        info = await self.read_spreadsheet_info(spreadsheet_id)
        for sheet in info.get("sheets", []):
            if sheet.get("properties", {}).get("title") == tab_title:
                return dict(sheet)
        raise GatewayExecutionError(f"Sheet tab '{tab_title}' not found in spreadsheet.")

    async def duplicate_sheet(
        self,
        spreadsheet_id: str,
        source_tab: str,
        target_title: str,
    ) -> int:
        """Duplicate a hidden _Template tab via `raw-batch`."""
        src_meta = await self.read_tab_structure(spreadsheet_id, source_tab)
        src_sid = int(src_meta["properties"]["sheetId"])
        await self.apply_atomic_batch(
            spreadsheet_id,
            [{"duplicateSheet": {"sourceSheetId": src_sid, "newSheetName": target_title}}],
        )
        new_meta = await self.read_tab_structure(spreadsheet_id, target_title)
        return int(new_meta["properties"]["sheetId"])

    async def apply_atomic_batch(
        self,
        spreadsheet_id: str,
        requests: Sequence[dict[str, object]],
    ) -> None:
        """Execute atomic `raw-batch` via temp JSON file (`-f`) immune to Windows `.CMD` limits."""
        if not requests:
            return
        assert_no_forbidden_ops(requests, self._forbidden_ops)

        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            suffix=".json",
            delete=False,
        ) as tf:
            json.dump({"requests": list(requests)}, tf, ensure_ascii=False)
            tmp_path = Path(tf.name)

        try:
            await self._run_cli(
                ["mutate", "raw-batch", spreadsheet_id, "-f", str(tmp_path)],
                operation="apply_atomic_batch",
                tab_title=f"batch({len(requests)} reqs)",
            )
        finally:
            tmp_path.unlink(missing_ok=True)
