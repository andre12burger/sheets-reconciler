"""Offline MCP stdio JSON-RPC smoke test verifying all 5 tools and zero stdout log leakage."""

from __future__ import annotations

import json
import os
import subprocess
import sys


def test_mcp_stdio_handshake_and_tools_list() -> None:
    """MCP server must respond cleanly over stdio JSON-RPC with all 5 declarative tools."""
    env = dict(os.environ)
    env["PYTHONPATH"] = str(os.path.abspath("src"))
    proc = subprocess.Popen(
        [sys.executable, "-m", "sheets_reconciler.api.mcp_server"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        env=env,
    )
    assert proc.stdin and proc.stdout and proc.stderr

    def send(msg: dict[str, object]) -> None:
        assert proc.stdin is not None
        proc.stdin.write(json.dumps(msg) + "\n")
        proc.stdin.flush()

    def recv() -> dict[str, object]:
        assert proc.stdout is not None
        line = proc.stdout.readline()
        assert line, (
            f"Empty stdout from MCP server. stderr={proc.stderr.read() if proc.stderr else ''}"
        )
        parsed = json.loads(line)
        assert isinstance(parsed, dict) and parsed.get("jsonrpc") == "2.0"
        return parsed

    try:
        send(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "clientInfo": {"name": "unit-test", "version": "0.1.0"},
                },
            }
        )
        init_res = recv()
        assert "result" in init_res

        send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        send({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        tools_res = recv()
        result = tools_res["result"]
        assert isinstance(result, dict)
        names = sorted(t["name"] for t in result["tools"])
        assert names == [
            "sheets_apply_sync",
            "sheets_bootstrap_tab",
            "sheets_inspect_drift",
            "sheets_plan_sync",
            "sheets_pull_human_edits",
        ]
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
