"""真实开源板 MCP 端到端实战演示（可直接作为 3 分钟演示视频核心录屏脚本）。

通过标准 stdio JSON-RPC 2.0 协议拉起 `python -m dfm_agent mcp`，顺序执行 4 步真实硬件闭环：
  1. 直读真实开源 `.epcb2`（RA6E2 改版 PCB1_1.epcb2）→ 毫秒级拦截 18 处 0.051 mm 异网短路风险（fatal）；
  2. 调用 `dfm_local_context` 提取 3 mm 局部物理拓扑（位号 / 敏感网络 / ±X±Y 净空余量 / 改板建议）；
  3. 演示 v0.6/v0.7 物理查表（IPC-2221 2A 载流线宽 + IPC-2221B 48V 压差间距）；
  4. 调用 `panelize_solve` 直读真实开源板 `breath555` `.epcb2`（开启板边 DFM 联动），求解 ≤100×100mm 特价框拼板方案。

运行方式：
    python scripts/demo_real_board_mcp.py
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
RA6E2_BAD = ROOT / "third_party/aidileide/case1-ra6e2-mcu-devboard/board/pcb/PCB1_1.epcb2"
BREATH555 = ROOT / "third_party/aidileide/_fixtures/breath555-clean/pcb/pcb1.epcb2"
CASE4_CUR = ROOT / "cases/case4_physics_current/extracted.json"
CASE5_HV = ROOT / "cases/case5_physics_creepage/extracted.json"


class McpClient:
    def __init__(self) -> None:
        env = {**os.environ, "PYTHONPATH": str(ROOT / "src"), "PYTHONUTF8": "1"}
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "dfm_agent", "mcp"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            cwd=str(ROOT),
            env=env,
        )
        self._id = 0

    def _rpc(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        self._id += 1
        req = {"jsonrpc": "2.0", "id": self._id, "method": method, "params": params or {}}
        assert self.proc.stdin and self.proc.stdout
        self.proc.stdin.write(json.dumps(req, ensure_ascii=False) + "\n")
        self.proc.stdin.flush()
        line = self.proc.stdout.readline()
        if not line:
            err = self.proc.stderr.read() if self.proc.stderr else ""
            raise RuntimeError(f"MCP 服务提前退出: {err}")
        return json.loads(line)

    def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        resp = self._rpc("tools/call", {"name": name, "arguments": arguments})
        res = resp.get("result") or {}
        text = (res.get("content") or [{}])[0].get("text", "")
        if res.get("isError"):
            raise RuntimeError(f"MCP 工具 {name} 返回错误: {text}")
        return json.loads(text)

    def close(self) -> None:
        if self.proc.stdin:
            self.proc.stdin.close()
        self.proc.wait(timeout=10)


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    print("=" * 70)
    print("  dfm-guard · 真实开源板 MCP 端到端实战闭环（零客户端离线直读）")
    print("=" * 70)

    cli = McpClient()
    try:
        init = cli._rpc("initialize", {"protocolVersion": "2024-11-05", "clientInfo": {"name": "demo", "version": "1.0"}})
        tools_list = cli._rpc("tools/list")["result"]["tools"]
        srv_info = init["result"]["serverInfo"]
        print(f"[Init] MCP Server {srv_info['name']} v{srv_info['version']} · 已注册 {len(tools_list)} 个确定性工具\n")

        # Step 1: 真板 RA6E2 改版扫描（拦截 18 处 0.051 mm 致命短路）
        t0 = time.perf_counter()
        scan_ra = cli.call_tool("dfm_scan", {"geometry_path": str(RA6E2_BAD), "profile": "jlc_default"})
        dt_ms = (time.perf_counter() - t0) * 1000.0
        s1 = scan_ra["summary"]
        print(f"[Step 1] RA6E2 真板改版 (PCB1_1.epcb2) 离线直读扫描耗时: {dt_ms:.0f} ms")
        print(f"         检出 total={s1['total']} | fatal={s1['fatal']} (短路风险拦截) | cost={s1['cost']}")
        assert s1["fatal"] >= 18, f"预期 RA6E2 改版拦截 >=18 fatal，实得 {s1['fatal']}"

        # Step 2: 3mm 局部物理拓扑上下文（喂给 AI 改板的关键结构化依据）
        ctx = cli.call_tool(
            "dfm_local_context",
            {"geometry_path": str(RA6E2_BAD), "profile": "jlc_default", "radius_mm": 3.0, "max_items": 3},
        )
        print(f"\n[Step 2] 局部物理拓扑上下文 (dfm_local_context, r=3.0mm): 提取 {ctx['context_count']} 条核心违例")
        if ctx["contexts"]:
            c0 = ctx["contexts"][0]
            raw_dirs = c0.get("directions") or []
            dirs = (
                {d.get("direction", d.get("key", "?")): d.get("clearance_mm") for d in raw_dirs if isinstance(d, dict)}
                if isinstance(raw_dirs, list)
                else raw_dirs
            )
            print(f"         首个违例对象: {c0.get('objects')} | 四向净空(mm): {dirs}")
            print(f"         Agent 改板指引: {c0.get('agent_guidance_summary')}")
        assert ctx["context_count"] >= 1

        # Step 3: 物理查表（IPC-2221 载流 + IPC-2221B 电压间距）
        phys_cur = cli.call_tool(
            "dfm_scan",
            {"geometry_path": str(CASE4_CUR), "net_currents": {"VBAT": 2.0}, "current_temp_rise_c": 20.0},
        )
        phys_hv = cli.call_tool(
            "dfm_scan",
            {
                "geometry_path": str(CASE5_HV),
                "net_voltages": {"HV_48V": 48.0, "GND": 0.0},
                "voltage_surface_class": "B2",
            },
        )
        print(
            f"\n[Step 3] 物理查表（不做仿真，做双源核验查表）："
            f"IPC-2221 载流检出 {phys_cur['summary']['by_rule'].get('trace_current', 0)} 条 | "
            f"IPC-2221B 48V B2 间距检出 {phys_hv['summary']['by_rule'].get('creepage_clearance', 0)} 条"
        )
        assert phys_cur["summary"]["by_rule"].get("trace_current") == 2
        assert phys_hv["summary"]["by_rule"].get("creepage_clearance") == 1

        # Step 4: 真实开源板 breath555 直读拼板求解（开启板边 DFM 联动，卡进 ≤100×100mm 特价框）
        pz = cli.call_tool(
            "panelize_solve",
            {"geometry_path": str(BREATH555), "qty": 30, "layers": 2, "cut": "vcut", "rail": 5.0},
        )
        dfm_chk = pz.get("dfm_check") or {}
        top1 = pz["top_plans"][0]
        util_pct = round(float(top1["utilization"]) * 100.0, 1)
        print(
            f"\n[Step 4] 真实开源板 breath555 (pcb1.epcb2) 拼板降本 TOP-1: {top1['title']} | "
            f"{top1['cols']}×{top1['rows']} ({top1['per_panel']} 片/拼) | "
            f"{top1['panel_w']}×{top1['panel_h']} mm | 利用率 {util_pct}% | "
            f"约 ¥{top1['unit_cost_cny']:.2f}/片 | 100×100 特价框={top1['within_100x100']}"
        )
        print(
            f"         板边 DFM 联动: geometry_checked={dfm_chk.get('geometry_checked')} | "
            f"vcut_safe={dfm_chk.get('vcut_safe')} | 推荐工艺={dfm_chk.get('recommended_cut')} | "
            f"冲突 {dfm_chk.get('conflict_count')} 处"
        )
        assert pz["dfm_check"]["geometry_checked"] is True
        assert len(pz["top_plans"]) >= 1
        assert top1["within_100x100"] is True
        assert top1["dfm_safe"] is True

        print("\n✅ 真实开源板 MCP 4 步实战闭环全部通过！")
        return 0
    finally:
        cli.close()


if __name__ == "__main__":
    raise SystemExit(main())
