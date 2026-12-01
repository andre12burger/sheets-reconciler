"""Live E2E tests (skipped automatically in offline CI when credentials are absent)."""

from __future__ import annotations

import os

import pytest


@pytest.mark.e2e
def test_live_e2e_skipped_without_credentials() -> None:
    """Placeholder E2E gate skipped when SHEETS_SPREADSHEET_ID is not configured."""
    if not os.environ.get("SHEETS_SPREADSHEET_ID"):
        pytest.skip("Set SHEETS_SPREADSHEET_ID and credentials to run live E2E tests.")
