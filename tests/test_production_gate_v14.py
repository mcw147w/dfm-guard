"""v14 内部红队 17 项 P0 生产级门禁回归测试。

覆盖 4 个独立红队审计维度：
1. 自动修复与写回安全（MCP 仅写 run.applied、--only/--skip 全规则回滚守护、过孔外环 vs 走线短路守卫、DOCHEAD(PCB) 封装库隔离）
2. CAM 几何与 .epcb2 解析（长走线 vs 矩形焊盘解析解、非铜层 LINE 过滤、NPTH 空网与 Zone 钻孔距、通孔焊盘跨层阻焊桥、槽孔长轴焊环、精确 0.10mm 浮点容差、负宽高板框归一化）
3. CI / SARIF / 确定性 / pre-commit（SARIF URI 规范化/external 抑制/partialFingerprints/help、scan --apply 兼容 --sarif/--junit/--deterministic、pre-commit --baseline --fail-on new-fatal、基线严重度升级拦截）
4. SMT / 拼板 / CAD 导出 / 计价（L 形多边半孔分边聚类、STAMP 模式禁出 VCUT_LINES、GKO 禁闪焊孔、Mark 点分面校验与最长边共线、阴阳拼 0.6mm V-CUT 禁令、6L 不套 4L 特价与超大板附加费入总价）
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from dfm_agent.__main__ import main as cli_main
from dfm_agent.baseline import make_snapshot, save_baseline
from dfm_agent.cad_export import export_panel_dxf, export_panel_gerber_gko
from dfm_agent.config import load_config
from dfm_agent.cost import compare_fab_matrix, estimate
from dfm_agent.epcb2 import parse_epcb2, to_geometry_dict
from dfm_agent.extractor import from_dict
from dfm_agent.feature_recognizer import recognize_features
from dfm_agent.models import Board, Fix, FixAction, Geometry, Pad, Point, Track, Via, Zone
from dfm_agent.panelize import CutType, PanelSpec, solve_grid
from dfm_agent.pipeline import run_with_fixes, scan
from dfm_agent.precommit import main as precommit_main
from dfm_agent.project_writer import patch_epcb2_fixes
from dfm_agent.sarif import to_sarif
from dfm_agent.smt_audit import audit_smt_readiness
from dfm_agent.yinyang import solve_yin_yang


# ---------------------------------------------------------------------------
# 1. 自动修复与写回安全
# ---------------------------------------------------------------------------

def test_v14_via_pad_ring_to_track_clearance_blocks_short():
    """P0-3: 过孔外铜环 vs 异网走线必须报致命间距违例，防止 WIDEN_TRACE/RESIZE_VIA 物理短路。"""
    cfg = load_config("config/jlc_default.yaml")
    geo = Geometry(
        board=Board(width=40.0, height=40.0),
        vias=[Via(id="V1", net="GND", x=10.0, y=10.0, drill=0.30, pad=0.60)],
        tracks=[
            Track(id="T1", net="VCC", width=0.20, pts=[Point(5.0, 10.42), Point(15.0, 10.42)], layer="top")
        ],
    )
    # 过孔钻孔壁距走线 = 0.42 - 0.15 - 0.10 = 0.17 (或调整到钻孔合法 0.22 但外环短路)
    # 过孔外半径 0.30 + 走线半宽 0.10 = 0.40；中心距 0.42 -> 外环净距 0.02 mm < 0.10 mm
    res = scan(geo, cfg=cfg, only=["clearance_track"], with_fixes=False)
    assert any(v.rule_id == "clearance_track" and "V1" in v.objects for v in res.violations)


def test_v14_rollback_guard_ignores_only_filter():
    """P0-2: run_with_fixes 使用 --only 时，回滚重扫仍须跑全量规则，拦截跨规则新增 fatal。"""
    cfg = load_config("config/jlc_default.yaml")
    # T1 线宽 0.08mm (trace_width fatal) 紧邻异网过孔 V1 外环；加宽到 0.10mm 会撞破 clearance_track
    geo = Geometry(
        board=Board(width=40.0, height=40.0),
        vias=[Via(id="V1", net="GND", x=10.0, y=10.0, drill=0.30, pad=0.60)],
        tracks=[
            Track(id="T1", net="VCC", width=0.08, pts=[Point(5.0, 10.445), Point(15.0, 10.445)], layer="top")
        ],
    )
    # 加宽前：0.445 - 0.30 - 0.04 = 0.105 mm >= 0.10（clearance_track 合法）
    # 加宽到 0.10mm 后：0.445 - 0.30 - 0.05 = 0.095 mm < 0.10（clearance_track 致命）
    run = run_with_fixes(geo, cfg=cfg, only=["trace_width"])
    assert len(run.applied) == 0, "使用 --only 时不应放行会导致其他规则新增 fatal 的修复"
    assert any("已拦截回滚" in f.expect for f in run.skipped)


def test_v14_project_writer_skips_footprint_section(tmp_path: Path):
    """P0-4: project_writer 仅修改 DOCHEAD(PCB) 段，不篡改内嵌 FOOTPRINT 库的同名 ID。"""
    epcb = tmp_path / "test.epcb2"
    epcb.write_text(
        '\n'.join([
            '{"type":"DOCHEAD","id":"doc1"}||{"docType":"PCB"}|',
            '{"type":"LINE","id":"L1"}||{"layerId":1,"startX":0,"startY":0,"endX":100,"endY":0,"width":3,"netName":"A"}|',
            '{"type":"DOCHEAD","id":"fp1"}||{"docType":"FOOTPRINT"}|',
            '{"type":"LINE","id":"L1"}||{"layerId":1,"startX":0,"startY":0,"endX":50,"endY":0,"width":3,"netName":""}|',
        ]) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    fx = Fix(
        violation_id="v1",
        action=FixAction.WIDEN_TRACE,
        target="L1",
        params={"new_width": 0.25},
        confidence=0.95,
        expect="test",
    )
    written, _ = patch_epcb2_fixes(epcb, [fx])
    assert len(written) == 1
    lines = epcb.read_text(encoding="utf-8").splitlines()
    assert '"width":9.8425' in lines[1]   # PCB 段已修改
    assert '"width":3' in lines[3]        # FOOTPRINT 段原样保留


# ---------------------------------------------------------------------------
# 2. CAM 几何与 .epcb2 解析
# ---------------------------------------------------------------------------

def test_v14_long_track_to_rect_pad_exact_collision():
    """P0-13: 长走线物理短路小矩形焊盘不得因粗采样漏报。"""
    cfg = load_config("config/jlc_default.yaml")
    geo = Geometry(
        board=Board(width=60.0, height=30.0),
        pads=[Pad(id="P1", net="VCC", x=24.0, y=10.0, w=0.5, h=0.5, shape="rect", layer="top")],
        tracks=[Track(id="T1", net="GND", width=0.20, pts=[Point(0.0, 10.32), Point(50.0, 10.32)], layer="top")],
    )
    res = scan(geo, cfg=cfg, only=["clearance_track"], with_fixes=False)
    assert len(res.violations) == 1
    assert res.violations[0].measured < 0.0


def test_v14_exact_010mm_clearance_no_fp():
    """P1-1: 精确等于 0.10 mm 工艺下限时不得因 IEEE-754 浮点误差误报 FATAL。"""
    cfg = load_config("config/jlc_default.yaml")
    geo = Geometry(
        board=Board(width=40.0, height=40.0),
        tracks=[
            Track(id="T1", net="A", width=0.20, pts=[Point(2.0, 5.0), Point(20.0, 5.0)], layer="top"),
            Track(id="T2", net="B", width=0.20, pts=[Point(2.0, 5.3), Point(20.0, 5.3)], layer="top"),
        ],
    )
    res = scan(geo, cfg=cfg, only=["clearance_track"], with_fixes=False)
    assert len(res.violations) == 0


def test_v14_epcb2_filters_non_copper_line_and_normalizes_negative_outline(tmp_path: Path):
    """P0-14 + P1-5: 丝印层 LINE 不得解析为铜走线；负宽高矩形板框必须归一化。"""
    epcb = tmp_path / "non_copper.epcb2"
    epcb.write_text(
        '\n'.join([
            '{"type":"DOCHEAD","id":"doc1"}||{"docType":"PCB"}|',
            '{"type":"POLY","id":"OUT1"}||{"layerId":11,"path":["R",0,2000,2000,-2000]}|',
            '{"type":"LINE","id":"SILK_L1"}||{"layerId":3,"startX":100,"startY":100,"endX":500,"endY":100,"width":2,"netName":""}|',
        ]) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    sr = parse_epcb2(epcb)
    assert sr.width_mm > 50.0 and sr.height_mm > 50.0
    assert len(sr.tracks) == 0


def test_v14_drill_to_copper_npth_empty_net_and_zone():
    """P0-15: 空网 NPTH 无铜孔与异网铺铜 Zone 均须被 DrillToCopper 检出。"""
    cfg = load_config("config/jlc_default.yaml")
    geo = Geometry(
        board=Board(width=50.0, height=50.0),
        pads=[Pad(id="NPTH1", net="", x=10.0, y=10.0, w=3.2, h=3.2, shape="circle", layer="through", hole_diameter=3.2, plated=False)],
        tracks=[Track(id="T_SHORT", net="VCC", width=0.20, pts=[Point(5.0, 10.0), Point(15.0, 10.0)], layer="top")],
        vias=[Via(id="V1", net="GND", x=30.0, y=30.0, drill=0.30, pad=0.45)],
        zones=[Zone(id="Z1", net="VCC", layer="top", pts=[Point(30.34, 25.0), Point(40.0, 25.0), Point(40.0, 35.0), Point(30.34, 35.0)])],
    )
    res = scan(geo, cfg=cfg, only=["drill_to_copper"], with_fixes=False)
    objs = {tuple(v.objects) for v in res.violations}
    assert ("NPTH1", "T_SHORT") in objs
    assert ("V1", "Z1") in objs


def test_v14_soldermask_bridge_through_pad_cross_side():
    """P0-16: THT 通孔焊盘必须展开至顶/底层与 SMD 焊盘校核阻焊桥。"""
    cfg = load_config("config/jlc_default.yaml")
    geo = Geometry(
        board=Board(width=40.0, height=40.0),
        pads=[
            Pad(id="THT1", net="A", x=10.0, y=10.0, w=1.6, h=1.6, shape="circle", layer="through", hole_diameter=0.8),
            Pad(id="SMD_TOP", net="B", x=11.35, y=10.0, w=1.0, h=1.0, shape="rect", layer="top"),
        ],
    )
    res = scan(geo, cfg=cfg, only=["soldermask_bridge"], with_fixes=False)
    assert len(res.violations) == 1


def test_v14_slotted_pad_annular_ring_checks_hole_length():
    """P0-17: 槽孔长轴破环必须被 ViaAnnularRing 拦截。"""
    cfg = load_config("config/jlc_default.yaml")
    geo = Geometry(
        board=Board(width=40.0, height=40.0),
        pads=[
            Pad(id="SLOT1", net="GND", x=10.0, y=10.0, w=2.5, h=1.6, shape="obround",
                layer="through", hole_diameter=0.8, hole_length=2.8, plated=True)
        ],
    )
    res = scan(geo, cfg=cfg, only=["via_annular_ring"], with_fixes=False)
    assert any(v.measured < 0 for v in res.violations)


# ---------------------------------------------------------------------------
# 3. CI / SARIF / Determinism / Pre-Commit
# ---------------------------------------------------------------------------

def test_v14_sarif_uri_external_suppression_and_fingerprints():
    """P0-5: SARIF URI 规范化、external 抑制、partialFingerprints 与 rules[].help。"""
    cfg = load_config("config/jlc_default.yaml")
    geo = Geometry(
        board=Board(width=30.0, height=30.0),
        tracks=[Track(id="T1", net="A", width=0.05, pts=[Point(5.0, 5.0), Point(15.0, 5.0)], layer="top")],
    )
    res = scan(geo, cfg=cfg, only=["trace_width"], with_fixes=False)
    sarif = to_sarif(
        res,
        artifact_uri=r".\boards\my board.epcb2",
        suppressed_keys={("trace_width", ("T1",))},
    )
    run0 = sarif["runs"][0]
    assert all("help" in r for r in run0["tool"]["driver"]["rules"])
    r0 = run0["results"][0]
    uri = r0["locations"][0]["physicalLocation"]["artifactLocation"]["uri"]
    assert "\\" not in uri and "%20" in uri
    assert r0["suppressions"][0]["kind"] == "external"
    assert "primaryLocationLineHash" in r0["partialFingerprints"]


def test_v14_scan_apply_honors_sarif_junit_deterministic_and_precommit_baseline(tmp_path: Path, capsys):
    """P0-6 + P0-8: scan --apply 不再静默丢弃 --sarif/--junit/--deterministic；pre-commit 支持 --baseline。"""
    board_json = tmp_path / "board.json"
    board_json.write_text(
        json.dumps({
            "board": {"width": 30.0, "height": 30.0, "layers": 2},
            "tracks": [{"id": "T1", "net": "A", "width": 0.05, "pts": [[5.0, 5.0], [15.0, 5.0]], "layer": "top"}],
            "pads": [],
            "vias": [],
        }),
        encoding="utf-8",
        newline="\n",
    )
    sarif_p = tmp_path / "out.sarif"
    junit_p = tmp_path / "out.xml"
    rc = cli_main([
        "scan", "--geometry", str(board_json), "--out", str(tmp_path / "rep"),
        "--apply", "--json", "--deterministic",
        "--sarif", str(sarif_p), "--junit", str(junit_p),
    ])
    assert rc == 0
    assert sarif_p.exists() and junit_p.exists()
    out = json.loads(capsys.readouterr().out)
    assert "elapsed_ms" not in out["before"]
    assert "elapsed_ms" not in out["after"]

    # pre-commit --baseline --fail-on new-fatal 抑制存量 fatal 返回 0
    geo = from_dict(json.loads(board_json.read_text(encoding="utf-8")))
    res = scan(geo, cfg=load_config("config/jlc_default.yaml"), with_fixes=False)
    bl = tmp_path / ".dfm-baseline.json"
    save_baseline(make_snapshot(res), bl)
    assert precommit_main(["--baseline", str(bl), "--fail-on", "new-fatal", str(board_json)]) == 0


# ---------------------------------------------------------------------------
# 4. SMT / Panelize / CAD Export / Cost
# ---------------------------------------------------------------------------

def test_v14_l_shape_multi_edge_castellated_detected():
    """P0-9: L 形双边半孔模块按板边分桶聚类，不再因跨边合并失共线而漏检。"""
    pads = [
        # 左边 4 颗半孔（pitch 2.54mm）
        *[Pad(id=f"L{i}", net=f"N{i}", x=0.0, y=2.5 + i * 2.54, w=1.2, h=1.2, layer="through", hole_diameter=0.8, plated=True) for i in range(4)],
        # 底边 4 颗半孔（紧靠转角 < 4mm）
        *[Pad(id=f"B{i}", net=f"M{i}", x=2.5 + i * 2.54, y=0.0, w=1.2, h=1.2, layer="through", hole_diameter=0.8, plated=True) for i in range(4)],
    ]
    geo = Geometry(board=Board(width=20.0, height=20.0), pads=pads)
    rep = recognize_features(geo)
    cast = rep.by_kind("CASTELLATED", min_confidence=0.85)
    assert len(cast) == 2
    assert {c.edge for c in cast} == {"left", "bottom"}


def test_v14_stamp_panel_export_has_no_vcut_lines_and_no_gko_flash():
    """P0-10: STAMP 模式 DXF/GKO 不得输出贯通 VCUT_LINES，GKO 不得闪焊定位孔/Mark。"""
    spec = PanelSpec(max_w=100.0, max_h=100.0, rail=5.0, spacing=1.6, cut=CutType.STAMP)
    res = solve_grid(40.0, 40.0, spec)
    dxf = export_panel_dxf(res, spec)
    gko = export_panel_gerber_gko(res, spec)
    assert "\n8\nVCUT_LINES\n" not in dxf
    assert "D11*" not in gko
    assert "D03*" not in gko


def test_v14_smt_fiducials_checked_per_side():
    """P0-11: 顶面 2 颗 + 底面 2 颗 Mark 点不得混池绕过单面 >=3 检查。"""
    geo = Geometry(
        board=Board(width=60.0, height=50.0),
        pads=[
            Pad(id="U1.1", net="A", x=20.0, y=20.0, w=0.5, h=0.8, layer="top"),
            Pad(id="U2.1", net="B", x=25.0, y=20.0, w=0.5, h=0.8, layer="bottom"),
            # 顶面仅 2 个 Mark，底面仅 2 个 Mark
            Pad(id="FID_T1", net="", x=5.0, y=5.0, w=1.0, h=1.0, shape="circle", layer="top"),
            Pad(id="FID_T2", net="", x=55.0, y=5.0, w=1.0, h=1.0, shape="circle", layer="top"),
            Pad(id="FID_B1", net="", x=5.0, y=45.0, w=1.0, h=1.0, shape="circle", layer="bottom"),
            Pad(id="FID_B2", net="", x=55.0, y=45.0, w=1.0, h=1.0, shape="circle", layer="bottom"),
        ],
    )
    res = audit_smt_readiness(geo)
    insuff = [i for i in res.fiducial_layout_issues if i["kind"] == "insufficient_count"]
    assert {i["side"] for i in insuff} == {"top", "bottom"}


def test_v14_yinyang_thin_vcut_ban_and_cost_6l_oversize():
    """P0-12: 阴阳拼 <0.6mm V-CUT 告警；6L 100x100 不套 4L ¥20 特价；2L 沉金非 ¥0；超大板附加费入总价。"""
    yy = solve_yin_yang(30.0, 30.0, PanelSpec(max_w=100.0, max_h=100.0, rail=5.0, cut=CutType.VCUT), thickness_mm=0.4)
    assert any("0.6mm" in w for w in yy.warnings)

    q6 = compare_fab_matrix(80.0, 80.0, layers=6, quantities=(5,))
    hasl6 = next(f for f in q6["finishes"] if f["id"] == "hasl_leadfree")
    assert hasl6["tiers"][0]["total_cny"] > 20.0

    est2 = estimate(80.0, 80.0, layers=2, qty=5, finish="enig")
    assert est2.finish_cost_cny > 0.0

    q_big = compare_fab_matrix(300.0, 300.0, layers=2, quantities=(5,))
    q_mid = compare_fab_matrix(200.0, 200.0, layers=2, quantities=(5,))
    f_big = next(f for f in q_big["finishes"] if f["id"] == "hasl_leadfree")["tiers"][0]["total_cny"]
    f_mid = next(f for f in q_mid["finishes"] if f["id"] == "hasl_leadfree")["tiers"][0]["total_cny"]
    assert f_big - f_mid >= 350.0  # 包含 ¥400 超大板附加费
