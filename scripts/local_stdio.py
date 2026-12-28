"""Local MCP transport shared by the public workbench and the trial scorer."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
CASES = ("case1_clearance", "case2_mask", "case3_baseline")
FIELDS = ("total", "fatal", "cost", "delay")
PUBLIC = {case: f"cases/{case}/extracted.json" for case in CASES}


def arguments(case):
    return dict(geometry_path=PUBLIC[case], profile="jlc_default", apply_fixes=True)


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("MCP 响应含重复字段")
    return result


def rpc(tool=None, arguments=None):
    """Start a fresh stdio process. No network endpoint or model is involved."""
    requests = [
        dict(id=1, method="initialize", params={"protocolVersion": "2024-11-05", "capabilities": {},
             "clientInfo": {"name": "dfm-guard-local-trial", "version": "1"}}),
        dict(method="notifications/initialized", params={}),
        dict(id=2, method="tools/list", params={}),
    ]
    if tool:
        requests.append(dict(id=3, method="tools/call", params={"name": tool, "arguments": arguments}))
    wire = "".join(json.dumps({"jsonrpc": "2.0", **r}, ensure_ascii=False) + "\n" for r in requests)
    p = subprocess.run([sys.executable, "-B", "-X", "utf8", "-m", "dfm_agent", "mcp"], cwd=ROOT,
                       env={**os.environ, "PYTHONPATH": str(ROOT / "src"), "PYTHONUTF8": "1"},
                       input=wire.encode(), capture_output=True, timeout=30)
    if p.returncode:
        raise ValueError("本地 MCP 进程未正常退出，请检查 Python 和依赖环境")
    replies = [json.loads(x, object_pairs_hook=_unique) for x in p.stdout.splitlines() if x]
    expected = [1, 2, 3] if tool else [1, 2]
    if (any(not isinstance(r, dict) or r.get("jsonrpc") != "2.0" or type(r.get("id")) is not int
            for r in replies) or [r["id"] for r in replies] != expected):
        raise ValueError("invalid MCP sequence")
    for r in replies:
        if "error" in r or not isinstance(r.get("result"), dict):
            error = r.get("error") or {}
            raise ValueError(error.get("message", "MCP 请求未成功") if isinstance(error, dict) else "MCP 请求未成功")
    specs = replies[1]["result"]["tools"]
    tools = {t["name"]: t for t in specs}
    if not tools or len(tools) != len(specs) or (tool and tool not in tools):
        raise ValueError("本地 MCP 工具列表与请求不匹配")
    if not tool:
        return tools
    result = replies[2]["result"]
    if result.get("isError"):
        raise ValueError(result["content"][0]["text"])
    return json.loads(result["content"][0]["text"], object_pairs_hook=_unique)
