"""Standalone smoke tests of the free edition: CLI, MCP server handshake, free tool list."""

import json
import os
import subprocess
import sys

from conftest import FIXTURES, ROOT


def rpc(*msgs):
    data = "".join(json.dumps(m) + "\n" for m in msgs)
    r = subprocess.run([sys.executable, os.path.join(ROOT, "mcp", "server.py"), "--root", ROOT], input=data,
                       capture_output=True, text=True, timeout=120)
    return [json.loads(line) for line in r.stdout.splitlines() if line.strip()]


INIT = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                   "clientInfo": {"name": "t", "version": "1"}}}
READY = {"jsonrpc": "2.0", "method": "notifications/initialized"}


def test_version_and_list():
    r = subprocess.run([sys.executable, os.path.join(ROOT, "lib", "rpf.py"), "--version"],
                       capture_output=True, text=True)
    assert r.stdout.strip() == "robopreflight 1.0.2"


def test_mcp_lists_exactly_the_free_tools():
    out = rpc(INIT, READY, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    tools = sorted(t["name"] for t in out[-1]["result"]["tools"])
    assert tools == ['rpf_pkg', 'rpf_s2r', 'rpf_urdf']


def test_mcp_urdf_call_and_pro_tool_absent():
    bad = os.path.join(FIXTURES, "urdf", "bad", "URDF010.urdf")
    out = rpc(INIT, READY,
              {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                "params": {"name": "rpf_urdf", "arguments": {"file": bad}}},
              {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "rpf_bag", "arguments": {}}})
    by_id = {m.get("id"): m for m in out}
    assert "URDF010" in json.dumps(by_id[2]["result"])
    # a Pro tool is refused as a tool result with an upgrade hint, not a bare "unknown tool"
    assert by_id[3]["result"].get("isError"), by_id[3]
    assert "Pro check" in by_id[3]["result"]["content"][0]["text"]


def test_no_pro_code_here():
    checks = os.listdir(os.path.join(ROOT, "lib", "robopreflight", "checks"))
    assert sorted(c[:-3] for c in checks if c.endswith(".py") and c != "__init__.py") == ['pkg', 's2r', 'urdf']
