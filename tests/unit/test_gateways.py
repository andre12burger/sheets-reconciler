"""Offline unit tests for GoogleApiGateway (httpx MockTransport) and AntigravityCliGateway."""

from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest

from sheets_reconciler.domain.exceptions import DestructiveOpBlockedError, GatewayExecutionError
from sheets_reconciler.repositories.gateways.antigravity_cli import AntigravityCliGateway
from sheets_reconciler.repositories.gateways.google_api import GoogleApiGateway


def test_google_api_gateway_reads_and_applies_atomic_batch_with_mock_transport() -> None:
    """GoogleApiGateway sends Bearer auth, normalizes numbers, and blocks updateTable."""
    seen_requests: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_requests.append((request.method, str(request.url)))
        assert request.headers["Authorization"] == "Bearer fake-token"
        if ":batchUpdate" in str(request.url):
            return httpx.Response(200, json={"spreadsheetId": "sid_1", "replies": []})
        return httpx.Response(200, json={"values": [["SKU", "Price"], ["A1", 10.0]]})

    transport = httpx.MockTransport(handler)

    async def _run() -> None:
        async with httpx.AsyncClient(transport=transport) as client:
            gw = GoogleApiGateway(http_client=client)
            with patch.object(gw, "_load_or_refresh_token_sync", return_value="fake-token"):
                vals = await gw.read_tab_values("sid_1", "Inventory")
                assert vals == [["SKU", "Price"], ["A1", 10]]

                await gw.apply_atomic_batch("sid_1", [{"insertDimension": {}}])
                with pytest.raises(DestructiveOpBlockedError):
                    await gw.apply_atomic_batch("sid_1", [{"updateTable": {}}])

    asyncio.run(_run())
    assert len(seen_requests) == 2


def test_google_api_gateway_raises_on_http_error() -> None:
    """HTTP 403/500 responses must raise GatewayExecutionError."""
    transport = httpx.MockTransport(lambda _req: httpx.Response(403, text="Forbidden"))

    async def _run() -> None:
        async with httpx.AsyncClient(transport=transport) as client:
            gw = GoogleApiGateway(http_client=client)
            with (
                patch.object(gw, "_load_or_refresh_token_sync", return_value="tok"),
                pytest.raises(GatewayExecutionError, match="HTTP 403"),
            ):
                await gw.read_spreadsheet_info("sid_1")

    asyncio.run(_run())


def test_antigravity_cli_gateway_temp_file_cleanup_and_update_table_guard() -> None:
    """AntigravityCliGateway uses -f <tmp.json>, cleans up on error, and blocks updateTable."""
    gw = AntigravityCliGateway(gsheets_bin="gsheets", timeout_seconds=5.0)
    captured: list[Path] = []

    class _FakeProc:
        returncode = 1

        async def communicate(self) -> tuple[bytes, bytes]:
            return b"", b"cli failed"

    async def _fake_exec(*args: object, **kwargs: object) -> _FakeProc:
        s_args = [str(a) for a in args]
        p = Path(s_args[s_args.index("-f") + 1])
        assert p.is_file()
        captured.append(p)
        return _FakeProc()

    with (
        patch("asyncio.create_subprocess_exec", side_effect=_fake_exec),
        pytest.raises(GatewayExecutionError),
    ):
        asyncio.run(gw.apply_atomic_batch("sid_1", [{"insertDimension": {}}]))

    assert len(captured) == 1
    assert not captured[0].exists()

    with pytest.raises(DestructiveOpBlockedError):
        asyncio.run(gw.apply_atomic_batch("sid_1", [{"updateTable": {}}]))
