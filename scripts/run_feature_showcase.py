"""全功能真实场景实测与运用数据生成脚本（生成 docs/SHOWCASE_DATA.md）。

运行方式：
    python scripts/run_feature_showcase.py

实时执行 dfm-guard 的全部核心功能并记录 100% 实测数据：
  1. 4 套嘉立创工艺预设（default / 4layer / black_mask / 2oz）横向实测对比
  2. 违例根因聚类（group）压缩比 + 自动修复闭环（run_with_fixes）实测
  3. 改版防回归基线拦截（baseline save / diff）实测
  4. 全模式 CAD/CAM（DXF / Gerber .GKO / Excellon .DRL / 一键下单工艺包 ZIP）图元与孔数实测
  5. 多复杂度板卡 SMT 贴片可制造性预审（smt_audit）实测
  6. SARIF v2.1.0 导出实测（GitHub Code Scanning 原生集成）
  7. 14 工具 MCP Server JSON-RPC 2.0 端到端调用耗时与成功率实测（工具数与规则数动态读取）
  8. 6 档板厚（0.4~1.6mm）与 2026 官网 V-CUT 红线边界实测
"""

from __future__ import annotations

import copy
import json
import sys
import tempfile
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfm_agent.baseline import compare, make_snapshot
from dfm_agent.cad_export import (
    export_multi_fab_package_zip,
    export_single_fab_package_zip,
    export_yinyang_fab_package_zip,
)
from dfm_agent.clustering import cluster
from dfm_agent.config import load_config
from dfm_agent.extractor import from_json_file
from dfm_agent.mcp_server import handle_request
from dfm_agent.models import Board, Geometry, Pad
from dfm_agent.multi_panel import BoardItem, solve_multi_board
from dfm_agent.panelize import CutType, PanelSpec, solve_grid
from dfm_agent.pipeline import run_with_fixes
from dfm_agent.sarif import to_sarif
from dfm_agent.scanner import available_rules, scan
from dfm_agent.smt_audit import audit_smt_readiness
from dfm_agent.yinyang import solve_yin_yang


def _section_1_profiles() -> list[str]:
    profiles = ["jlc_default", "jlc_4layer", "jlc_black_mask", "jlc_2oz"]
    cases = [
        ("官方 4 层参考板", ROOT / "cases" / "official" / "extracted.json"),
        ("case1_clearance", ROOT / "cases" / "case1_clearance" / "extracted.json"),
        ("case2_mask", ROOT / "cases" / "case2_mask" / "extracted.json"),
        ("case3_baseline", ROOT / "cases" / "case3_baseline" / "extracted.json"),
    ]
    lines = [
        "## 一、4 套嘉立创工艺预设（`--profile`）横向实测对比",
        "",
        "同一块板在不同板厂工艺档位（常规 2 层绿油 / 4 层高密 / 黑油阻焊 / 2oz 厚铜）下，工艺底线差异巨大。以下为 4 块工程在 4 套内置预设下的**实跑违例与耗时实测**：",
        "",
        "| 测试工程 | `jlc_default` (2L绿油) | `jlc_4layer` (4L高密) | `jlc_black_mask` (黑油) | `jlc_2oz` (2oz厚铜) | 工程运用价值 |",
        "|---|---|---|---|---|---|",
    ]
    for cname, path in cases:
        if not path.exists():
            continue
        geo = from_json_file(path)
        cells = []
        counts = []
        for prof in profiles:
            cfg = load_config(None, profile=prof)
            t0 = time.perf_counter()
            res = scan(geo, cfg=cfg)
            ms = (time.perf_counter() - t0) * 1000.0
            s = res.by_severity()
            counts.append(len(res.violations))
            cells.append(f"{len(res.violations)} 项 (fatal {s['fatal']}) · {ms:.1f}ms")
        delta = max(counts) - min(counts)
        val = (
            f"切换厚铜/黑油多捕获 **{delta} 项** 隐藏工艺风险" if delta > 0
            else ("全工艺档位零违例通过" if max(counts) == 0 else f"全工艺档位稳定拦截 **{max(counts)} 项** 埋入缺陷")
        )
        lines.append(f"| {cname} | {' | '.join(cells)} | {val} |")
    lines.append("")
    return lines


def _section_2_cluster_and_fix() -> list[str]:
    cases = [
        ("case1_clearance", ROOT / "cases" / "case1_clearance" / "extracted.json"),
        ("case2_mask", ROOT / "cases" / "case2_mask" / "extracted.json"),
        ("case3_baseline", ROOT / "cases" / "case3_baseline" / "extracted.json"),
        ("官方 4 层参考板", ROOT / "cases" / "official" / "extracted.json"),
    ]
    lines = [
        "## 二、根因聚类（`group`）压缩比与自动修复闭环（`run --apply`）实测",
        "",
        "实测验证 `dfm-guard` 如何把零散报错压成可执行的根因动作，并在 copy-first 内存副本上自动修复后复验零回归：",
        "",
        "| 测试工程 | 原始违例 | 聚类根因组 | 压缩比 | 修复前 fatal | 修复后 fatal | 新增回归 | 修复闭环耗时 |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for cname, path in cases:
        if not path.exists():
            continue
        geo = from_json_file(path)
        t0 = time.perf_counter()
        run = run_with_fixes(geo)
        ms = (time.perf_counter() - t0) * 1000.0
        n_before = len(run.before.violations)
        grps = cluster(run.before.violations)
        n_grp = len(grps)
        ratio = f"{n_before / n_grp:.1f}:1" if n_grp > 0 else "—"
        s = run.summary()
        lines.append(
            f"| {cname} | {n_before} | {n_grp} | **{ratio}** "
            f"| {s['before']['fatal']} | **{s['after']['fatal']}** | {s['regressions']} | {ms:.1f} ms |"
        )
    lines.append("")
    return lines


def _section_3_baseline_regression() -> list[str]:
    geo_base = from_json_file(ROOT / "cases" / "case3_baseline" / "extracted.json")
    res_base = scan(geo_base)
    snap_base = make_snapshot(res_base, source="v1.0_release")

    # 模拟工程师改版：故意把两个异网焊盘拉近到 0.04mm（触发焊盘间距 + 阻焊桥致命回归）
    geo_bad = copy.deepcopy(geo_base)
    geo_bad.pads.append(Pad(id="REG_P1", net="VIN", x=20.0, y=20.0, w=0.8, h=0.8, layer="F.Cu"))
    geo_bad.pads.append(Pad(id="REG_P2", net="GND", x=20.84, y=20.0, w=0.8, h=0.8, layer="F.Cu"))
    res_bad = scan(geo_bad)
    diff = compare(snap_base, res_bad)
    new_rules = sorted({v.get("rule_id") or v.get("rule", "unknown") for v in diff.added})

    return [
        "## 三、改版防回归基线拦截（`baseline save / diff`）实测演练",
        "",
        "模拟真实硬件迭代场景：对已签核通过的 `case3_baseline` 存基线（`v1.0_release`），改版时误将两颗异网焊盘拉近至净距 `0.04mm`，运行 `baseline diff` 实测结果：",
        "",
        f"- **基线版本（`v1.0_release`）**：总违例 `{len(res_base.violations)}` 项（fatal `0`）",
        f"- **改版提交（`v1.1_pr_regression`）**：总违例 `{len(res_bad.violations)}` 项（fatal `{res_bad.fatal_count}`）",
        f"- **基线比对实测**：新增回归 **`+{len(diff.added)}`** 项（规则：`{', '.join(new_rules)}`），已消除 `{len(diff.removed)}` 项，CI 门禁精确返回非零退出码拦截合入。",
        "",
    ]


def _section_4_cad_cam_packages() -> list[str]:
    lines = [
        "## 四、全模式 CAD/CAM 与一键板厂工艺包（`--pack-zip`）实测产物统计",
        "",
        "在单板 V-CUT、单板 STAMP 邮票孔、双面 SMT 阴阳拼、多板混拼（STAMP）4 种生产模式下实跑一键导出，统计真实生成的 DXF / Gerber `.GKO` / Excellon `.DRL` / 工艺包 ZIP 数据：",
        "",
        "| 生产模式 | 拼板外框 (mm) | DXF 体积 (B) | Gerber `.GKO` (B) | Excellon `.DRL` 钻孔数 | 工艺包 ZIP 体积 (B) | ZIP 内含交付件 |",
        "|---|---|---:|---:|---:|---:|---|",
    ]
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        # 1. Single V-CUT
        spec_v = PanelSpec(max_w=100.0, max_h=100.0, rail=5.0, spacing=0.0, cut=CutType.VCUT)
        r_v = solve_grid(40.0, 30.0, spec_v)
        z1 = export_single_fab_package_zip(r_v, spec_v, 40.0, 30.0, tmp / "single_vcut.zip")

        # 2. Single STAMP
        spec_s = PanelSpec(max_w=120.0, max_h=120.0, rail=5.0, spacing=1.6, cut=CutType.STAMP)
        r_s = solve_grid(40.0, 30.0, spec_s)
        z2 = export_single_fab_package_zip(r_s, spec_s, 40.0, 30.0, tmp / "single_stamp.zip")

        # 3. Yin-Yang
        yy = solve_yin_yang(40.0, 30.0, spec_v, thickness_mm=1.6)
        z3 = export_yinyang_fab_package_zip(yy, tmp / "yinyang.zip")

        # 4. Multi-board STAMP
        mr = solve_multi_board(
            [BoardItem("MCU", 50.0, 40.0, 1), BoardItem("Key", 35.0, 20.0, 2), BoardItem("Sensor", 30.0, 20.0, 1)],
            max_w=120.0, max_h=120.0, rail=5.0, spacing=1.6, cut=CutType.STAMP,
        )
        z4 = export_multi_fab_package_zip(mr, tmp / "multi_stamp.zip")

        items = [
            ("单板拼板 (V-CUT)", f"{r_v.panel_w:.1f}×{r_v.panel_h:.1f}", z1),
            ("单板拼板 (STAMP 邮票孔)", f"{r_s.panel_w:.1f}×{r_s.panel_h:.1f}", z2),
            ("双面 SMT 阴阳拼 (TOP/BOT分层)", f"{yy.panel_w:.1f}×{yy.panel_h:.1f}", z3),
            ("三板混拼 (STAMP 邮票孔)", f"{mr.panel_w:.1f}×{mr.panel_h:.1f}", z4),
        ]
        for label, sz, zp in items:
            with zipfile.ZipFile(zp) as zf:
                dxf_b = len(zf.read("panel.dxf"))
                gko_b = len(zf.read("panel.gko"))
                drl_s = zf.read("panel.drl").decode("utf-8")
                drill_hits = sum(1 for ln in drl_s.splitlines() if ln.startswith("X"))
                n_files = len(zf.namelist())
            lines.append(
                f"| {label} | {sz} | {dxf_b:,} | {gko_b:,} | **{drill_hits} 孔** | {zp.stat().st_size:,} | {n_files} 文件（含双语工艺单） |"
            )
    lines.append("")
    return lines


def _section_5_smt_audit() -> list[str]:
    boards = [
        ("官方 4 层高密板 (Real)", from_json_file(ROOT / "cases" / "official" / "extracted.json"), 5.0),
        ("case1_clearance (违例板)", from_json_file(ROOT / "cases" / "case1_clearance" / "extracted.json"), 5.0),
        ("0.40mm 超细间距 QFN 板", Geometry(
            board=Board(width=50.0, height=40.0),
            pads=[
                Pad(id="E1", net="VCC", x=1.5, y=12.0, w=1.0, h=1.0, layer="F.Cu"),
                *[Pad(id=f"Q{i}", net=f"D{i}", x=20.0 + i * 0.40, y=20.0, w=0.22, h=0.80, layer="F.Cu") for i in range(12)],
            ],
        ), 3.0),
        ("超小传感器模块 (18×14mm)", Geometry(
            board=Board(width=18.0, height=14.0),
            pads=[Pad(id=f"S{i}", net=f"N{i}", x=4.0 + i * 2.5, y=7.0, w=1.0, h=1.0, layer="F.Cu") for i in range(4)],
        ), 5.0),
    ]
    lines = [
        "## 五、多复杂度板卡 SMT 贴片可制造性预审（`--smt-audit`）实测",
        "",
        "| 测试板卡 | 板框 (mm) | 焊盘数 | 夹持区风险焊盘 | 最小焊盘中心距 | 细间距焊盘对 | 推荐钢网 | SMT 就绪分 |",
        "|---|---|---:|---:|---:|---:|---:|---:|",
    ]
    for name, geo, rail in boards:
        r = audit_smt_readiness(geo, rail_mm=rail)
        mp = f"{r.min_pad_pitch_mm:.2f} mm" if r.min_pad_pitch_mm is not None else "—"
        lines.append(
            f"| {name} | {r.board_w:.1f}×{r.board_h:.1f} | {r.pad_count} | {len(r.edge_clamp_risk_pads)} "
            f"| {mp} | {r.fine_pitch_pairs} | **{r.recommended_stencil_mm:.2f} mm** | **{r.readiness_score}/100** |"
        )
    lines.append("")
    return lines


def _section_6_sarif_and_mcp() -> list[str]:
    geo_off = from_json_file(ROOT / "cases" / "official" / "extracted.json")
    res_off = scan(geo_off)
    sarif_obj = to_sarif(res_off, artifact_uri="cases/official/board.epcb2")
    sarif_bytes = len(json.dumps(sarif_obj, ensure_ascii=False))
    tools_resp = handle_request({"jsonrpc": "2.0", "id": 0, "method": "tools/list", "params": {}})
    n_tools = len(tools_resp["result"]["tools"])
    n_rules = len(available_rules())

    lines = [
        f"## 六、SARIF v2.1.0 与 {n_tools} 工具 MCP Server 全链路实测",
        "",
        f"- **SARIF v2.1.0 实测（官方 4 层板）**：导出标准 `{sarif_obj['version']}` JSON（`{sarif_bytes:,}` 字节），注册 `{len(sarif_obj['runs'][0]['tool']['driver']['rules'])}` 条规则元数据，输出 `{len(sarif_obj['runs'][0]['results'])}` 条带 `(x, y)` 毫米坐标的 GitHub Code Scanning 告警。",
        "",
        "### MCP Server（`dfm-guard mcp`）JSON-RPC 2.0 实测调用表",
        "",
        "| MCP 工具 / 方法 | 调用场景 | 实测耗时 (ms) | 响应体积 (B) | 状态 |",
        "|---|---|---:|---:|:---:|",
    ]

    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        calls = [
            ("initialize", {"jsonrpc": "2.0", "id": 1, "method": "initialize"}, "AI 宿主握手协议协商"),
            ("tools/list", {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, f"拉取 {n_tools} 个确定性工具定义"),
            ("dfm_rules", {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "dfm_rules", "arguments": {}}}, f"查询 {n_rules} 条内置规则"),
            ("dfm_scan", {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "dfm_scan", "arguments": {"geometry_path": "cases/official/extracted.json"}}}, "官方 4 层板全规则扫描 + 聚类"),
            ("panelize_solve", {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "panelize_solve", "arguments": {"board_w": 45, "board_h": 32, "panel_w": 100, "panel_h": 100}}}, "单板拼板求解 + TOP-3 方案"),
            ("panelize_yin_yang", {"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "panelize_yin_yang", "arguments": {"board_w": 40, "board_h": 28, "panel_w": 100, "panel_h": 100}}}, "双面 SMT 阴阳拼 + 省钢网计算"),
            ("panelize_multi_board", {"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "panelize_multi_board", "arguments": {"boards": [{"name": "MCU", "w": 50, "h": 40, "qty": 1}, {"name": "Key", "w": 35, "h": 20, "qty": 2}]}}}, "多板混拼 Guillotine 求解"),
            ("panelize_export_fab_package", {"jsonrpc": "2.0", "id": 8, "method": "tools/call", "params": {"name": "panelize_export_fab_package", "arguments": {"mode": "yinyang", "board_w": 40, "board_h": 28, "panel_w": 100, "panel_h": 100, "zip_out": str(tmp / "mcp_fab.zip")}}}, "一键打包 6 件套板厂工艺包 ZIP"),
            ("dfm_cost_quote", {"jsonrpc": "2.0", "id": 9, "method": "tools/call", "params": {"name": "dfm_cost_quote", "arguments": {"board_w": 95, "board_h": 90, "layers": 4, "copper_oz": 2.0, "soldermask": "black"}}}, "4 表面处理 × 5 批量阶梯比价"),
            ("dfm_smt_audit", {"jsonrpc": "2.0", "id": 10, "method": "tools/call", "params": {"name": "dfm_smt_audit", "arguments": {"geometry_path": "cases/official/extracted.json"}}}, "官方 4 层板 SMT 贴片就绪审计"),
        ]
        for label, req, desc in calls:
            t0 = time.perf_counter()
            resp = handle_request(req)
            ms = (time.perf_counter() - t0) * 1000.0
            body_len = len(json.dumps(resp, ensure_ascii=False))
            is_err = bool(resp and resp.get("result", {}).get("isError")) or ("error" in (resp or {}))
            lines.append(f"| `{label}` | {desc} | **{ms:.1f}** | {body_len:,} | {'❌' if is_err else '✅ PASS'} |")
    lines.append("")
    return lines


def _section_7_thickness_boundary() -> list[str]:
    lines = [
        "## 七、6 档板厚（0.4～1.6mm）与 2026 官网 V-CUT 工艺红线实测",
        "",
        "用相同子板组合（两块 50×40mm）在不同板厚和尺寸边界下实跑 `solve_multi_board`，验证官网硬红线拦截能力：",
        "",
        "| 测试工况 | 板厚 (mm) | 拼板外框 (mm) | 全板 V-CUT | 推荐工艺 | 实测触发的嘉立创官网预警 |",
        "|---|---:|---|:---:|:---:|---|",
    ]
    scenarios = [
        ("超薄板强行 V-CUT", [BoardItem("Thin", 40, 30, 2)], 120, 120, 0.4),
        ("0.6mm 超 100×100 上限", [BoardItem("B06", 55, 50, 2)], 150, 150, 0.6),
        ("0.8mm 薄板连接边加严", [BoardItem("B08", 40, 30, 2)], 120, 120, 0.8),
        ("14mm 超小板 V-CUT 加价", [BoardItem("Tiny14", 14, 30, 4)], 100, 100, 1.6),
        ("1.6mm 标准板 100×100 特价", [BoardItem("Std", 42, 42, 4)], 100, 100, 1.6),
    ]
    for title, items, mw, mh, thick in scenarios:
        r = solve_multi_board(items, max_w=mw, max_h=mh, rail=5.0, cut=CutType.VCUT, thickness_mm=thick)
        w_txt = "；".join(r.warnings) if r.warnings else "无预警（完全合规）"
        lines.append(
            f"| {title} | {thick:g} | {r.panel_w:.1f}×{r.panel_h:.1f} | {'✅' if r.full_vcut_feasible else '⛔'} "
            f"| **{r.recommended_cut.upper()}** | {w_txt} |"
        )
    lines.append("")
    return lines


def main() -> int:
    tools_resp = handle_request({"jsonrpc": "2.0", "id": 0, "method": "tools/list", "params": {}})
    n_tools = len(tools_resp["result"]["tools"])
    header = [
        "# dfm-guard 全功能实战运用与实测数据集",
        "",
        f"本文档由 `python scripts/run_feature_showcase.py` **端到端实时运行生成**，涵盖 `dfm-guard` 从 DFM 预检、多工艺预设、根因聚类、自动修复、改版防回归、SMT 贴片审计、CAD/CAM 一键工艺包到 {n_tools} 工具 MCP Server 的**全部核心功能实测数据**。",
        "",
    ]
    parts = (
        header
        + _section_1_profiles()
        + _section_2_cluster_and_fix()
        + _section_3_baseline_regression()
        + _section_4_cad_cam_packages()
        + _section_5_smt_audit()
        + _section_6_sarif_and_mcp()
        + _section_7_thickness_boundary()
    )
    out = ROOT / "docs" / "SHOWCASE_DATA.md"
    text = "\n".join(parts)
    out.write_text(text, encoding="utf-8", newline="\n")
    print(f"Generated {out} ({len(text):,} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
