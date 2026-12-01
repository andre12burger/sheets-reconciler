"""CLI for sheets-reconciler (init, drift, pull, plan, apply, bootstrap, mcp)."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

from sheets_reconciler.api import mcp_server
from sheets_reconciler.config.settings import ReconcilerSettings
from sheets_reconciler.main import build_gateway, build_reconciler, configure_logging
from sheets_reconciler.services.schema_introspector import render_schema_yaml


def _emit_json(payload: object) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")


async def _cmd_init(spreadsheet_id: str, output_path: Path) -> None:
    cfg = ReconcilerSettings()
    configure_logging(cfg.log_level)
    sid = spreadsheet_id or cfg.spreadsheet_id
    gateway = build_gateway(cfg)
    info = await gateway.read_spreadsheet_info(sid)
    yaml_text = render_schema_yaml(info)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(yaml_text, encoding="utf-8")
    _emit_json({"status": "ok", "output": str(output_path), "spreadsheet_id": sid})


async def _cmd_drift(tab: str | None) -> None:
    svc = build_reconciler()
    drifts = await svc.inspect_drift(tab)
    _emit_json([d.model_dump() for d in drifts])


async def _cmd_pull(tab: str) -> None:
    svc = build_reconciler()
    summaries = await svc.pull_human_edits(tab)
    _emit_json([s.model_dump() for s in summaries])


async def _cmd_plan(tab: str, force_shrink: bool, apply: bool) -> None:
    svc = build_reconciler()
    plans = await svc.plan_sync(tab, force_shrink=force_shrink)
    out: dict[str, object] = {
        "plans": [
            {
                "plan_id": p.plan_id,
                "tab_title": p.tab_title,
                "is_noop": p.is_noop,
                "rows_to_insert": p.rows_to_insert,
                "rows_to_update": p.rows_to_update,
                "rows_to_delete": p.rows_to_delete,
                "preserved_human_cells": p.preserved_human_cells,
            }
            for p in plans
        ]
    }
    if apply:
        applied = []
        for p in plans:
            if not p.is_noop:
                applied.append((await svc.apply_sync(p.plan_id)).model_dump())
        out["applied"] = applied
    _emit_json(out)


async def _cmd_bootstrap(template_key: str, target_title: str) -> None:
    svc = build_reconciler()
    summary = await svc.bootstrap_tab(template_key, target_title)
    _emit_json(summary.model_dump())


def build_parser() -> argparse.ArgumentParser:
    """Create the top-level CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="sheets-reconciler",
        description="Declarative Google Sheets API v4 reconciler and MCP server.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser(
        "init", help="Introspect a spreadsheet and generate starter schema.yaml."
    )
    p_init.add_argument("--spreadsheet-id", default="", help="Target Google Sheets ID.")
    p_init.add_argument("--output", default="schema.yaml", help="Output YAML path.")

    p_drift = sub.add_parser("drift", help="Inspect structural and formula drifts.")
    p_drift.add_argument("--tab", default=None, help="Optional tab key or title.")

    p_pull = sub.add_parser("pull", help="Pull human-owned columns back to local storage.")
    p_pull.add_argument("--tab", required=True, help="Tab key or title.")

    p_plan = sub.add_parser("plan", help="Compute a SyncPlan without mutating Sheets.")
    p_plan.add_argument("--tab", required=True, help="Tab key or title.")
    p_plan.add_argument("--force-shrink", action="store_true", help="Override max_shrink_ratio.")

    p_apply = sub.add_parser("apply", help="Plan and atomically apply mutations to a tab.")
    p_apply.add_argument("--tab", required=True, help="Tab key or title.")
    p_apply.add_argument("--force-shrink", action="store_true", help="Override max_shrink_ratio.")

    p_boot = sub.add_parser("bootstrap", help="Duplicate a hidden _Template_* tab via API v4.")
    p_boot.add_argument("--template-key", required=True, help="Tab key in schema.yaml.")
    p_boot.add_argument("--target-title", required=True, help="New tab title.")

    sub.add_parser("mcp", help="Run the MCP stdio server.")
    return parser


def main(argv: list[str] | None = None) -> None:
    """CLI entrypoint."""
    args = build_parser().parse_args(argv)
    if args.command == "init":
        asyncio.run(_cmd_init(args.spreadsheet_id, Path(args.output)))
    elif args.command == "drift":
        asyncio.run(_cmd_drift(args.tab))
    elif args.command == "pull":
        asyncio.run(_cmd_pull(args.tab))
    elif args.command == "plan":
        asyncio.run(_cmd_plan(args.tab, args.force_shrink, apply=False))
    elif args.command == "apply":
        asyncio.run(_cmd_plan(args.tab, args.force_shrink, apply=True))
    elif args.command == "bootstrap":
        asyncio.run(_cmd_bootstrap(args.template_key, args.target_title))
    elif args.command == "mcp":
        mcp_server.main()


if __name__ == "__main__":
    main()
