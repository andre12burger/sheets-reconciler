"""MCP server exposing 5 high-level declarative Google Sheets reconciliation tools.

Supports both mcp 2.x (MCPServer) and mcp 1.x (FastMCP). All structured logs are routed
strictly to stderr so the stdio JSON-RPC stream stays clean.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from sheets_reconciler.domain.policies import RawCellScalar
from sheets_reconciler.main import build_reconciler
from sheets_reconciler.services.reconciler import ReconcilerService

try:
    from mcp.server.mcpserver import MCPServer as _ServerCls
except ImportError:
    from mcp.server.fastmcp import FastMCP as _ServerCls  # type: ignore[attr-defined,no-redef]

mcp = _ServerCls("sheets-reconciler")
_service_instance: ReconcilerService | None = None


def _get_service() -> ReconcilerService:
    global _service_instance
    if _service_instance is None:
        _service_instance = build_reconciler()
    return _service_instance


@mcp.tool()
async def sheets_inspect_drift(tab_key: str | None = None) -> list[dict[str, Any]]:
    """Inspect one or all schema tabs for structural, Chip vocabulary, or formula drifts."""
    drifts = await _get_service().inspect_drift(tab_key)
    return [d.model_dump() for d in drifts]


@mcp.tool()
async def sheets_pull_human_edits(tab_key: str) -> list[dict[str, Any]]:
    """Pull human-owned columns and [HUMAN]-prefixed notes back into local storage."""
    summaries = await _get_service().pull_human_edits(tab_key)
    return [s.model_dump() for s in summaries]


@mcp.tool()
async def sheets_plan_sync(
    tab_key: str,
    force_shrink: bool = False,
    records: list[dict[str, RawCellScalar]] | None = None,
) -> list[dict[str, Any]]:
    """Compute a deterministic SyncPlan from configured source or inline records."""
    typed_records: list[Mapping[str, RawCellScalar]] | None = list(records) if records else None
    plans = await _get_service().plan_sync(
        tab_key,
        force_shrink=force_shrink,
        records=typed_records,
    )
    return [
        {
            "plan_id": p.plan_id,
            "tab_title": p.tab_title,
            "is_noop": p.is_noop,
            "rows_to_insert": p.rows_to_insert,
            "rows_to_update": p.rows_to_update,
            "rows_to_delete": p.rows_to_delete,
            "preserved_human_cells": p.preserved_human_cells,
            "dimension_mutations_count": len(p.dimension_mutations),
            "cell_patches_count": len(p.cell_patches),
        }
        for p in plans
    ]


@mcp.tool()
async def sheets_apply_sync(plan_id: str) -> dict[str, Any]:
    """Atomically apply a previously planned SyncPlan after verifying optimistic lock."""
    summary = await _get_service().apply_sync(plan_id)
    return summary.model_dump()


@mcp.tool()
async def sheets_bootstrap_tab(template_key: str, target_title: str) -> dict[str, Any]:
    """Duplicate a hidden _Template_* tab via API v4 preserving all Chip colors and rules."""
    summary = await _get_service().bootstrap_tab(template_key, target_title)
    return summary.model_dump()


def main() -> None:
    """Entry point running the MCP stdio server."""
    mcp.run()


if __name__ == "__main__":
    main()
