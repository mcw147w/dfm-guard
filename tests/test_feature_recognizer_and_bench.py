"""五大 PCB 语义特征识别器与空间一对一匹配合成基准评测专项测试。

覆盖评审标准中的 5 组核心对抗陷阱 + ±ε 空间匹配基准：
  1. 孤立越界插件孔 vs 4 孔等距半孔排
  2. 带铺铜干扰的违规 Mark 点（先认出 Mark 点本体，再报 3mm 禁布区不足）
  3. 带防呆缺口（Key Notch）的分段金手指
  4. 普通信号盘中孔 vs QFN 散热焊盘同网热过孔阵
  5. 贴近异网信号线的邮票孔（簇内豁免，簇外 0.10mm 异网线照常检出）
  6. ±ε 边界扫描合成基准（P0 Recall == 1.0, forbidden_fp_hits == 0, Distance MAE <= 0.005mm）
"""

from __future__ import annotations

from dfm_agent.benchmark_eval import run_synth_evaluation
from dfm_agent.config import load_config
from dfm_agent.feature_recognizer import recognize_features
from dfm_agent.models import Board, Geometry, Pad, Point, Track, Via, Zone
from dfm_agent.scanner import scan
from dfm_agent.smt_audit import audit_smt_readiness


def test_adversarial_castellated_vs_isolated_edge_pth():
    """4 孔等距半孔排应识别为 CASTELLATED 并豁免 board_edge_margin；孤立单孔越界仍报 fatal。"""
    cfg = load_config()
    pads = [
        Pad(id=f"CAST_{i}", net=f"IO_{i}", x=10.0 + i * 2.0, y=40.0, w=1.1, h=1.1, layer="multi", is_smd=False, hole_diameter=0.60, plated=True)
        for i in range(4)
    ]
    pads.append(
        Pad(id="ISO_PTH", net="ERR_NET", x=50.0, y=0.0, w=1.1, h=1.1, layer="multi", is_smd=False, hole_diameter=0.60, plated=True)
    )
    geo = Geometry(board=Board(width=60.0, height=40.0), pads=pads)
    feats = recognize_features(geo)
    cast_tags = feats.by_kind("CASTELLATED", min_confidence=0.85)
    assert len(cast_tags) == 1
    assert cast_tags[0].object_ids == {"CAST_0", "CAST_1", "CAST_2", "CAST_3"}

    res = scan(geo, cfg=cfg)
    bem_objs = {obj for v in res.violations if v.rule_id == "board_edge_margin" for obj in v.objects}
    assert "ISO_PTH" in bem_objs
    assert not (bem_objs & {"CAST_0", "CAST_1", "CAST_2", "CAST_3"})


def test_adversarial_fiducial_with_copper_intrusion():
    """即便 0.6mm 处有铺铜侵入，仍须先认出 Mark 点本体，再由 SMT 审计报禁布区不足。"""
    geo = Geometry(
        board=Board(width=60.0, height=40.0),
        pads=[
            Pad(id="FID_1", net="", x=20.0, y=20.0, w=1.0, h=1.0, layer="top", is_smd=True, shape="circle", paste=False, paste_ratio=0.0),
            # 对比反例：连着走线的测试点，不应获得高置信度 Mark 点标签
            Pad(id="TP_1", net="SIG1", x=40.0, y=20.0, w=1.0, h=1.0, layer="top", is_smd=True, shape="circle", paste=False, paste_ratio=0.0),
        ],
        tracks=[
            Track(id="T_TP", net="SIG1", width=0.20, layer="top", pts=[Point(40.0, 20.0), Point(45.0, 20.0)]),
        ],
        zones=[
            Zone(id="Z_INTRUDE", net="GND", layer="top", pts=[Point(21.1, 18.5), Point(24.0, 18.5), Point(24.0, 21.5), Point(21.1, 21.5)]),
        ],
    )
    feats = recognize_features(geo)
    high_fids = feats.by_kind("FIDUCIAL", min_confidence=0.85)
    assert len(high_fids) == 1
    assert high_fids[0].object_ids == {"FID_1"}

    smt = audit_smt_readiness(geo)
    assert len(smt.fiducial_keepout_violations) == 1
    assert smt.fiducial_keepout_violations[0]["fiducial_id"] == "FID_1"
    assert any("Mark 点周围 3.0mm 禁布区" in w for w in smt.warnings)


def test_adversarial_key_notch_gold_fingers():
    """带 3mm 防呆缺口的分段金手指（6 + 6 根）应整体识别为 GOLD_FINGER 并豁免 board_edge_margin。"""
    cfg = load_config()
    pads = []
    # 左侧 6 根（pitch 1.0mm）
    for i in range(6):
        pads.append(Pad(id=f"GF_L{i}", net=f"G_{i}", x=10.0 + i * 1.0, y=2.2, w=0.6, h=4.0, layer="top", is_smd=True))
    # 中间留 3.5mm 防呆缺口，右侧 6 根
    for i in range(6):
        pads.append(Pad(id=f"GF_R{i}", net=f"G_{i+6}", x=19.5 + i * 1.0, y=2.2, w=0.6, h=4.0, layer="top", is_smd=True))
    geo = Geometry(board=Board(width=40.0, height=30.0), pads=pads)
    feats = recognize_features(geo)
    gf = feats.by_kind("GOLD_FINGER", min_confidence=0.85)
    assert len(gf) == 1
    assert len(gf[0].object_ids) == 12

    res = scan(geo, cfg=cfg)
    bem = [v for v in res.violations if v.rule_id == "board_edge_margin"]
    assert not bem


def test_adversarial_signal_via_in_pad_vs_qfn_thermal_pad():
    """QFN 散热焊盘内同网热过孔应分流为热过孔提示；独立信号焊盘盘中孔照常触发高价提醒。"""
    pads = [
        # QFN 中心 4×4mm 散热焊盘
        Pad(id="U1_EP", net="GND", x=20.0, y=20.0, w=4.0, h=4.0, layer="top", is_smd=True, component="U1"),
    ]
    # QFN 四周 12 颗细小引脚（0.3×0.8mm）
    for i in range(6):
        pads.append(Pad(id=f"U1_P{i}", net=f"N{i}", x=17.5 + i * 1.0, y=17.0, w=0.3, h=0.8, layer="top", is_smd=True, component="U1"))
        pads.append(Pad(id=f"U1_P{i+6}", net=f"N{i+6}", x=17.5 + i * 1.0, y=23.0, w=0.3, h=0.8, layer="top", is_smd=True, component="U1"))
    # 独立信号 BGA 焊盘（非散热焊盘）
    pads.append(Pad(id="BGA_A1", net="SIG_CLK", x=40.0, y=20.0, w=0.6, h=0.6, layer="top", is_smd=True, component="U2"))

    vias = [
        # QFN 散热盘内 4 颗同网热过孔
        Via(id="TH_V1", net="GND", x=19.2, y=19.2, drill=0.30, pad=0.50),
        Via(id="TH_V2", net="GND", x=20.8, y=19.2, drill=0.30, pad=0.50),
        Via(id="TH_V3", net="GND", x=19.2, y=20.8, drill=0.30, pad=0.50),
        Via(id="TH_V4", net="GND", x=20.8, y=20.8, drill=0.30, pad=0.50),
        # 信号盘中孔
        Via(id="SIG_VIP", net="SIG_CLK", x=40.0, y=20.0, drill=0.20, pad=0.40),
    ]
    geo = Geometry(board=Board(width=60.0, height=40.0), pads=pads, vias=vias)
    smt = audit_smt_readiness(geo)
    assert smt.thermal_pad_via_count == 4
    assert len(smt.via_in_pad_hits) == 1
    assert smt.via_in_pad_hits[0]["via_id"] == "SIG_VIP"
    assert any("已与高价信号盘中孔分流" in w for w in smt.warnings)


def test_adversarial_mouse_bite_exempts_edge_but_catches_alien_trace():
    """邮票孔簇豁免 board_edge_margin，但紧贴其 0.10mm 的异网走线仍会被规则检出。"""
    cfg = load_config()
    pads = [
        Pad(id=f"MB_{i}", net="", x=10.0 + i * 0.80, y=0.30, w=0.50, h=0.50, layer="multi", is_smd=False, hole_diameter=0.50, plated=False)
        for i in range(5)
    ]
    # 紧贴邮票孔下方板边的异网走线（距板边 0.10mm）
    tracks = [
        Track(id="ALIEN_TRK", net="SIG_ERR", width=0.15, layer="top", pts=[Point(10.0, 0.12), Point(13.2, 0.12)]),
    ]
    geo = Geometry(board=Board(width=30.0, height=20.0), pads=pads, tracks=tracks)
    feats = recognize_features(geo)
    mb = feats.by_kind("MOUSE_BITE", min_confidence=0.85)
    assert len(mb) == 1
    assert len(mb[0].object_ids) == 5

    res = scan(geo, cfg=cfg)
    bem_objs = {obj for v in res.violations if v.rule_id == "board_edge_margin" for obj in v.objects}
    assert not (bem_objs & {f"MB_{i}" for i in range(5)})
    assert "ALIEN_TRK" in bem_objs


def test_synth_sweep_spatial_matching_benchmark():
    """运行 ±ε 边界扫描合成基准集：P0 Recall 100%，零禁止误报，测距误差 <= 0.005mm，特征召回 100%。"""
    report = run_synth_evaluation(sweep_gaps=(0.085, 0.095, 0.105, 0.127))
    p0 = report["p0_summary"]
    assert p0["recall"] == 1.0
    assert p0["forbidden_fp_hits"] == 0
    assert p0["distance_mae_mm"] <= 0.005
    assert report["feature_recall"] == 1.0



def test_coincident_stacked_pads_not_tagged_castellated():
    """同坐标重叠焊盘（pitch=0）不得误识别为半孔或邮票孔阵列。"""
    board = Board(width=50.0, height=50.0, layer_stack=2)
    pads = [
        Pad(id=f"P{i}", net=f"N{i}", x=10.0, y=50.0, w=1.0, h=1.0,
            layer="Multi", is_smd=False, hole_diameter=0.6, plated=True)
        for i in range(4)
    ]
    geo = Geometry(board=board, pads=pads)
    fr = recognize_features(geo)
    assert len(fr.to_dict()["features"]) == 0


def test_epcb2_attr_silk_writeback_closed_loop(tmp_path):
    """立创 EDA Pro 顶层 ATTR 位号丝印写回落盘后，磁盘复扫应真实消除丝印压焊盘违例。"""
    from pathlib import Path
    from dfm_agent.extractor import load_geometry
    from dfm_agent.project_writer import write_fixes_to_project
    from dfm_agent.fixer import generate_fixes
    from dfm_agent.config import load_config
    from dfm_agent.scanner import scan

    blink = Path("third_party/aidileide/case1-blink-baseline/blink.eprj3")
    if not blink.exists():
        return
    before_geo = load_geometry(project=blink)
    before_res = scan(before_geo)
    fixes = generate_fixes(before_res.violations, before_geo, load_config())
    assert len(fixes) >= 1

    wb = write_fixes_to_project(blink, tmp_path / "fixed", fixes, overwrite=True)
    assert len(wb.written) >= 1
    assert len(wb.deferred) == 0

    after_geo = load_geometry(project=tmp_path / "fixed" / "blink.eprj3")
    after_res = scan(after_geo)
    assert len(after_res.violations) < len(before_res.violations)


def test_panel_cost_rejects_non_positive_qty():
    """panel_cost 收到 need_qty <= 0 时返回 ok=False，避免算出虚构余料。"""
    from dfm_agent.panelize import PanelSpec, panel_cost, solve_grid

    spec = PanelSpec()
    pk = solve_grid(50.0, 40.0, spec)
    assert pk.ok
    assert panel_cost(pk, 50.0, 40.0, 0, spec)["ok"] is False
    assert panel_cost(pk, 50.0, 40.0, -5, spec)["ok"] is False
