"""Agent 端到端 MCP 闭环演示脚本（WP2）。

通过真实 stdio JSON-RPC 2.0 启动 `python -m dfm_agent mcp`，按固定 4 步执行：
  1. dfm_scan(case1_clearance, apply_fixes=False)  -> 检出 3 条 fatal
  2. dfm_scan(case1_clearance, apply_fixes=True)   -> 自动修复 3/3 项并复验
  3. 校验修复后状态（after.summary.fatal == 0）
  4. panelize_solve(40×30 mm, qty=30)              -> 输出 TOP-3 拼板推荐

可输出真实执行 JSON 摘要与 Markdown 兼容记录（零编造、100% 实测）。
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]


def _rpc_call(proc: subprocess.Popen[str], req_id: int, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    msg: dict[str, Any] = {"jsonrpc": "2.0", "id": req_id, "method": method}
    if params is not None:
        msg["params"] = params
    assert proc.stdin is not None and proc.stdout is not None
    proc.stdin.write(json.dumps(msg, ensure_ascii=False) + "\n")
    proc.stdin.flush()
    line = proc.stdout.readline()
    if not line:
        err = proc.stderr.read() if proc.stderr else ""
        raise RuntimeError(f"MCP server closed unexpectedly on {method}: {err}")
    resp = json.loads(line)
    if "error" in resp:
        raise RuntimeError(f"MCP error on {method}: {resp['error']}")
    return resp


def _rpc_notify(proc: subprocess.Popen[str], method: str, params: dict[str, Any] | None = None) -> None:
    msg: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
    if params is not None:
        msg["params"] = params
    assert proc.stdin is not None
    proc.stdin.write(json.dumps(msg, ensure_ascii=False) + "\n")
    proc.stdin.flush()


def _parse_tool_text(resp: dict[str, Any]) -> dict[str, Any]:
    content = resp["result"]["content"]
    return json.loads(content[0]["text"])


def run_agent_demo(case1_path: Path | None = None) -> dict[str, Any]:
    geo_path = case1_path or (ROOT / "cases" / "case1_clearance" / "extracted.json")
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src"), "PYTHONUTF8": "1"}
    proc = subprocess.Popen(
        [sys.executable, "-m", "dfm_agent", "mcp"],
        cwd=ROOT,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        env=env,
    )
    try:
        init_resp = _rpc_call(
            proc,
            1,
            "initialize",
            {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "dfm-guard-agent-demo", "version": "0.3.0"},
            },
        )
        _rpc_notify(proc, "notifications/initialized")
        tools_resp = _rpc_call(proc, 2, "tools/list", {})
        tool_names = [t["name"] for t in tools_resp["result"]["tools"]]

        # Step 1: 扫描 case1（修复前）
        s1_resp = _rpc_call(
            proc,
            3,
            "tools/call",
            {
                "name": "dfm_scan",
                "arguments": {
                    "geometry_path": str(geo_path),
                    "apply_fixes": False,
                    "deterministic": True,
                },
            },
        )
        s1 = _parse_tool_text(s1_resp)

        # Step 2 & 3: 执行自动修复并复验（before -> applied -> after）
        s2_resp = _rpc_call(
            proc,
            4,
            "tools/call",
            {
                "name": "dfm_scan",
                "arguments": {
                    "geometry_path": str(geo_path),
                    "apply_fixes": True,
                    "deterministic": True,
                },
            },
        )
        s2 = _parse_tool_text(s2_resp)

        # Step 4: 拼板求解（40x30 mm, qty=30）
        s4_resp = _rpc_call(
            proc,
            5,
            "tools/call",
            {
                "name": "panelize_solve",
                "arguments": {
                    "board_w": 40.0,
                    "board_h": 30.0,
                    "qty": 30,
                    "cut": "vcut",
                    "layers": 2,
                },
            },
        )
        s4 = _parse_tool_text(s4_resp)
    finally:
        if proc.stdin:
            proc.stdin.close()
        proc.wait(timeout=10)

    before_fatal = int(s1["summary"]["fatal"])
    before_total = int(s1["summary"]["total"])
    s2_sum = s2.get("summary") or {}
    applied_cnt = int(s2_sum.get("applied", 0))
    after_sum = (s2.get("after") or {}).get("summary") or {}
    after_fatal = int(after_sum.get("fatal", -1))
    after_total = int(after_sum.get("total", -1))
    top_plans = s4.get("recommendations") or s4.get("top_plans") or s4.get("plans") or []

    return {
        "timestamp_utc": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
        "server_info": init_resp["result"].get("serverInfo", {}),
        "protocol_version": init_resp["result"].get("protocolVersion", ""),
        "tool_count": len(tool_names),
        "tool_names": tool_names,
        "steps": [
            {
                "step": 1,
                "tool": "dfm_scan",
                "args": {"geometry_path": "cases/case1_clearance/extracted.json", "apply_fixes": False},
                "result_summary": f"total={before_total}, fatal={before_fatal}",
                "passed": before_fatal == 3,
            },
            {
                "step": 2,
                "tool": "dfm_scan (apply_fixes=True)",
                "args": {"geometry_path": "cases/case1_clearance/extracted.json", "apply_fixes": True},
                "result_summary": f"applied={applied_cnt}/3",
                "passed": applied_cnt == 3,
            },
            {
                "step": 3,
                "tool": "post-fix verification",
                "args": {"check": "after_summary.fatal == 0"},
                "result_summary": f"after_total={after_total}, after_fatal={after_fatal}",
                "passed": after_fatal == 0,
            },
            {
                "step": 4,
                "tool": "panelize_solve",
                "args": {"board_w": 40.0, "board_h": 30.0, "qty": 30, "cut": "vcut"},
                "result_summary": f"TOP-{len(top_plans)} plans generated",
                "passed": len(top_plans) >= 1,
                "top_plans": top_plans[:3],
            },
        ],
        "all_passed": (before_fatal == 3 and applied_cnt == 3 and after_fatal == 0 and len(top_plans) >= 1),
    }


def render_transcript_md(res: dict[str, Any], host_label: str = "Gemini / Antigravity MCP Stdio") -> str:
    lines = [
        f"# MCP 兼容实测记录：{host_label}",
        "",
        f"> 本记录由 `python scripts/agent_demo.py --write-md ...` **真实执行** `dfm-guard mcp`（stdio JSON-RPC 2.0）自动生成。",
        f"> 执行时间：`{res['timestamp_utc']}` · 协议版本：`{res['protocol_version']}` · 暴露工具数：`{res['tool_count']}` · 整链验收：**{'PASS' if res['all_passed'] else 'FAIL'}**。",
        "",
        "## 四步固定闭环实测结果",
        "",
        "| 步骤 | MCP 工具 | 关键入参 | 实测输出摘要 | 状态 |",
        "|---:|---|---|---|---|",
    ]
    for st in res["steps"]:
        lines.append(
            f"| {st['step']} | `{st['tool']}` | `{json.dumps(st['args'], ensure_ascii=False)}` | `{st['result_summary']}` | **{'PASS' if st['passed'] else 'FAIL'}** |"
        )
    lines.extend([
        "",
        "## 第 4 步拼板推荐 TOP-3（40×30 mm，目标 30 片）",
        "",
        "```json",
        json.dumps(res["steps"][3].get("top_plans", []), ensure_ascii=False, indent=2),
        "```",
        "",
        "## 复现命令",
        "",
        "```bash",
        "python scripts/agent_demo.py",
        "```",
        "",
    ])
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="运行 dfm-guard 4 步 MCP Agent 端到端闭环演示")
    parser.add_argument("--json-out", default=None, help="可选：写出实测结果 JSON")
    parser.add_argument("--write-md", default=None, help="可选：写出实测 Markdown 记录")
    parser.add_argument("--host-label", default="Gemini / Antigravity MCP Stdio", help="宿主名称标签")
    args = parser.parse_args(argv)

    res = run_agent_demo()
    if args.json_out:
        jp = Path(args.json_out)
        jp.parent.mkdir(parents=True, exist_ok=True)
        jp.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8", newline="\n")
    if args.write_md:
        mp = Path(args.write_md)
        mp.parent.mkdir(parents=True, exist_ok=True)
        mp.write_text(render_transcript_md(res, host_label=args.host_label), encoding="utf-8", newline="\n")

    for st in res["steps"]:
        print(f"[Step {st['step']}] {st['tool']}: {st['result_summary']} -> {'PASS' if st['passed'] else 'FAIL'}")
    print(f"Agent MCP 4-step closed loop: {'PASS' if res['all_passed'] else 'FAIL'}")
    return 0 if res["all_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
