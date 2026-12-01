"""Native async Google Sheets API v4 gateway using httpx and google-auth."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx
import structlog
from google.auth.transport.requests import Request as GoogleAuthRequest
from google.oauth2.credentials import Credentials as OAuthCredentials
from google.oauth2.service_account import Credentials as ServiceAccountCredentials

from sheets_reconciler.domain.exceptions import GatewayExecutionError
from sheets_reconciler.domain.policies import RawCellScalar
from sheets_reconciler.services.batch_serializer import assert_no_forbidden_ops

logger = structlog.get_logger(__name__)

_SHEETS_BASE_URL = "https://sheets.googleapis.com/v4/spreadsheets"
_SCOPES = ("https://www.googleapis.com/auth/spreadsheets",)


def _normalize_cell(val: Any) -> RawCellScalar:
    if val is None or isinstance(val, bool):
        return val
    if isinstance(val, float):
        return int(val) if val.is_integer() else round(val, 6)
    if isinstance(val, int):
        return val
    return str(val)


class GoogleApiGateway:
    """Async Google Sheets API v4 gateway supporting Service Account and OAuth2 Desktop tokens."""

    def __init__(
        self,
        *,
        credentials_path: Path | None = None,
        token_path: Path | None = None,
        timeout_seconds: float = 60.0,
        forbidden_ops: Sequence[str] = ("updateTable", "uploadXlsxOverwrite"),
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._credentials_path = credentials_path
        self._token_path = token_path
        self._timeout = timeout_seconds
        self._forbidden_ops = tuple(forbidden_ops)
        self._external_client = http_client
        self._creds: ServiceAccountCredentials | OAuthCredentials | None = None

    def _load_or_refresh_token_sync(self) -> str:
        if self._creds is None:
            if self._credentials_path is not None:
                self._creds = ServiceAccountCredentials.from_service_account_file(  # type: ignore[no-untyped-call]
                    str(self._credentials_path),
                    scopes=list(_SCOPES),
                )
            elif self._token_path is not None:
                self._creds = OAuthCredentials.from_authorized_user_file(  # type: ignore[no-untyped-call]
                    str(self._token_path),
                    scopes=list(_SCOPES),
                )
            else:
                raise GatewayExecutionError(
                    "GoogleApiGateway requires either GOOGLE_CREDENTIALS_PATH or GOOGLE_TOKEN_PATH."
                )

        if not self._creds.valid or not self._creds.token:
            self._creds.refresh(GoogleAuthRequest())
        token = self._creds.token
        if not token:
            raise GatewayExecutionError("Failed to acquire OAuth2 access token from google-auth.")
        return str(token)

    async def _request(
        self,
        method: str,
        url: str,
        *,
        operation: str,
        tab_title: str = "",
        params: dict[str, str] | None = None,
        json_body: dict[str, object] | None = None,
    ) -> dict[str, Any]:
        token = await asyncio.to_thread(self._load_or_refresh_token_sync)
        headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
        t0 = time.perf_counter()

        async def _send(client: httpx.AsyncClient) -> httpx.Response:
            return await client.request(
                method,
                url,
                headers=headers,
                params=params,
                json=json_body,
                timeout=self._timeout,
            )

        try:
            if self._external_client is not None:
                resp = await _send(self._external_client)
            else:
                async with httpx.AsyncClient(timeout=self._timeout) as client:
                    resp = await _send(client)
        except httpx.HTTPError as exc:
            raise GatewayExecutionError(
                f"HTTP error during '{operation}' on '{tab_title}': {exc}"
            ) from exc

        duration_ms = round((time.perf_counter() - t0) * 1000.0, 1)
        if resp.status_code >= 400:
            logger.error(
                "google_api_error",
                operation=operation,
                tab_title=tab_title,
                status_code=resp.status_code,
                duration_ms=duration_ms,
                body=resp.text[:400],
            )
            raise GatewayExecutionError(
                f"Google Sheets API '{operation}' failed with HTTP {resp.status_code}: {resp.text}"
            )

        logger.info(
            "google_api_ok",
            operation=operation,
            tab_title=tab_title,
            status_code=resp.status_code,
            duration_ms=duration_ms,
        )
        data = resp.json()
        return dict(data) if isinstance(data, dict) else {}

    async def read_spreadsheet_info(self, spreadsheet_id: str) -> dict[str, Any]:
        """Read full spreadsheet metadata including properties, sheets, and tables."""
        url = f"{_SHEETS_BASE_URL}/{spreadsheet_id}"
        return await self._request("GET", url, operation="read_spreadsheet_info")

    async def read_tab_values(
        self,
        spreadsheet_id: str,
        tab_title: str,
        render_option: str = "FORMULA",
    ) -> list[list[RawCellScalar]]:
        """Read all values from a sheet tab using FORMULA or UNFORMATTED_VALUE."""
        encoded_range = quote(f"'{tab_title}'!A1:ZZ2000", safe="")
        url = f"{_SHEETS_BASE_URL}/{spreadsheet_id}/values/{encoded_range}"
        data = await self._request(
            "GET",
            url,
            operation="read_tab_values",
            tab_title=tab_title,
            params={"valueRenderOption": render_option},
        )
        raw_values = data.get("values", [])
        if not isinstance(raw_values, list):
            return []
        return [[_normalize_cell(c) for c in row] for row in raw_values]

    async def read_tab_structure(
        self,
        spreadsheet_id: str,
        tab_title: str,
    ) -> dict[str, Any]:
        """Read single tab metadata (tables, bandedRanges, conditionalFormats, freeze state)."""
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
        """Duplicate a hidden _Template tab preserving Dropdown Chip colors and multi-select."""
        src_meta = await self.read_tab_structure(spreadsheet_id, source_tab)
        src_props = src_meta.get("properties")
        if not isinstance(src_props, dict) or "sheetId" not in src_props:
            raise GatewayExecutionError(f"Missing sheetId on source tab '{source_tab}'.")
        src_sid = int(src_props["sheetId"])

        url = f"{_SHEETS_BASE_URL}/{spreadsheet_id}:batchUpdate"
        resp = await self._request(
            "POST",
            url,
            operation="duplicate_sheet",
            tab_title=target_title,
            json_body={
                "requests": [
                    {"duplicateSheet": {"sourceSheetId": src_sid, "newSheetName": target_title}}
                ]
            },
        )
        replies = resp.get("replies", [])
        if isinstance(replies, list) and replies:
            dup_props = replies[0].get("duplicateSheet", {}).get("properties", {})
            if "sheetId" in dup_props:
                return int(dup_props["sheetId"])
        new_meta = await self.read_tab_structure(spreadsheet_id, target_title)
        return int(new_meta["properties"]["sheetId"])

    async def apply_atomic_batch(
        self,
        spreadsheet_id: str,
        requests: Sequence[dict[str, object]],
    ) -> None:
        """Execute an atomic spreadsheets.batchUpdate after checking forbidden operations."""
        if not requests:
            return
        assert_no_forbidden_ops(requests, self._forbidden_ops)
        url = f"{_SHEETS_BASE_URL}/{spreadsheet_id}:batchUpdate"
        await self._request(
            "POST",
            url,
            operation="apply_atomic_batch",
            tab_title=f"batch({len(requests)} reqs)",
            json_body={"requests": list(requests)},
        )
