"""第三轮第三方严格审计（P0/P1/P2 共 11 项）定向回归测试。"""

from __future__ import annotations

from dfm_agent.config import load_config
from dfm_agent.connectivity import find_broken_nets
from dfm_agent.extractor import from_lceda_payload
from dfm_agent.fixer import apply_fixes, generate_fixes
from dfm_agent.models import (
    Board,
    FixAction,
    Geometry,
    Pad,
    Point,
    Silkscreen,
    Track,
    Via,
    is_copper_layer,
)
from dfm_agent.pipeline import run_with_fixes
from dfm_agent.scanner import scan


# ---------------------------------------------------------------------------
# P0-1: 网络连通性硬门禁（防自动修复把已连接网络拉断 / 制造开路）
# ---------------------------------------------------------------------------
def test_p0_1_move_component_open_circuit_is_rolled_back():
    """U1/U2 各自有连接走线：向右平移 U2 会拉断 U2 左侧焊盘的走线，向左平移 U1 会拉断 U1 右侧焊盘的走线 -> 必须拦截回滚。"""
    cfg = load_config()
    geo = Geometry(
        board=Board(width=30.0, height=30.0),
        pads=[
            # U1: P1 与 U2.P2 距离仅 0.05mm (< 0.10mm)；P1B 在左侧
            Pad(id="P1", x=10.0, y=10.0, w=1.0, h=1.0, layer="top", net="NET1", component="U1"),
            Pad(id="P1B", x=6.0, y=10.0, w=1.0, h=1.0, layer="top", net="NET1B", component="U1"),
            # U2: P2 与 U1.P1 距离仅 0.05mm；P2B 在右侧
            Pad(id="P2", x=11.05, y=10.0, w=1.0, h=1.0, layer="top", net="NET2", component="U2"),
            Pad(id="P2B", x=15.0, y=10.0, w=1.0, h=1.0, layer="top", net="NET2B", component="U2"),
        ],
        tracks=[
            # T1B 刚好触及 P1B 右边缘 (x=6.50)，向左移 U1 (dx<0) 会把 NET1B 拉断
            Track(id="T1B", pts=[Point(6.55, 10.0), Point(8.5, 10.0)], width=0.10, layer="top", net="NET1B"),
            # T2B 刚好触及 P2B 左边缘 (x=14.50)，向右移 U2 (dx>0) 会把 NET2B 拉断
            Track(id="T2B", pts=[Point(12.5, 10.0), Point(14.45, 10.0)], width=0.10, layer="top", net="NET2B"),
        ],
    )
    run = run_with_fixes(geo, cfg)
    assert run.applied == [], f"拉断网络的 MOVE_COMPONENT 不应被自动应用，实际 applied={run.applied}"
    assert any("网络断线" in f.expect or "断线" in f.expect for f in run.skipped)
    assert run.broken_nets == []


def test_p0_1_connectivity_detector_unit():
    """独立单测 find_broken_nets：相连变断开时能准确报出网络名。"""
    before = Geometry(
        board=Board(width=20.0, height=20.0),
        pads=[Pad(id="P1", x=5.0, y=5.0, w=1.0, h=1.0, layer="top", net="VCC")],
        tracks=[Track(id="T1", pts=[Point(5.0, 5.0), Point(10.0, 5.0)], width=0.2, layer="top", net="VCC")],
    )
    after = Geometry(
        board=Board(width=20.0, height=20.0),
        pads=[Pad(id="P1", x=2.0, y=5.0, w=1.0, h=1.0, layer="top", net="VCC")],
        tracks=[Track(id="T1", pts=[Point(5.0, 5.0), Point(10.0, 5.0)], width=0.2, layer="top", net="VCC")],
    )
    assert find_broken_nets(before, after, affected_nets={"VCC"}) == ["VCC"]


# ---------------------------------------------------------------------------
# P0-2: 修复后目标违例未消除时必须回滚，不得计为 applied
# ---------------------------------------------------------------------------
def test_p0_2_ineffective_fix_rolled_back():
    """当走线间距离太近、窄线降到极限仍无法消除 clearance_track 违例时，必须回滚而非计入 applied。"""
    cfg = load_config()
    geo = Geometry(
        board=Board(width=30.0, height=30.0),
        tracks=[
            Track(id="T1", pts=[Point(5.0, 10.0), Point(15.0, 10.0)], width=0.25, layer="top", net="A"),
            Track(id="T2", pts=[Point(5.0, 10.20), Point(15.0, 10.20)], width=0.25, layer="top", net="B"),
        ],
    )
    run = run_with_fixes(geo, cfg)
    assert run.applied == [], f"未消除目标违例的修复不应计入 applied: {run.applied}"
    assert run.skipped


# ---------------------------------------------------------------------------
# P0-3: jlc_4layer 线到焊盘 0.10mm & jlc_black_mask 铜距 0.10 / 阻焊桥 0.13 分离
# ---------------------------------------------------------------------------
def test_p0_3_jlc_4layer_track_to_pad_is_010():
    cfg = load_config(profile="jlc_4layer")
    assert cfg["min_track_to_pad_mm"] == 0.10
    geo = Geometry(
        board=Board(width=30.0, height=30.0),
        pads=[Pad(id="P1", x=10.0, y=10.0, w=1.0, h=1.0, layer="top", net="A")],
        tracks=[
            Track(id="T1", pts=[Point(10.645, 8.0), Point(10.645, 12.0)], width=0.10, layer="top", net="B"),
        ],
    )
    res = scan(geo, cfg)
    hits = [v for v in res.violations if v.rule_id == "clearance_track"]
    assert len(hits) == 1
    assert hits[0].limit == 0.10


def test_p0_3_black_mask_copper_vs_bridge_separated():
    cfg = load_config(profile="jlc_black_mask")
    assert cfg["min_pad_to_pad_mm"] == 0.10
    assert cfg["min_soldermask_bridge_mm"] == 0.13
    geo = Geometry(
        board=Board(width=30.0, height=30.0),
        pads=[
            Pad(id="P1", x=10.0, y=10.0, w=1.0, h=1.0, layer="top", net="A"),
            Pad(id="P2", x=11.11, y=10.0, w=1.0, h=1.0, layer="top", net="B"),
        ],
    )
    res = scan(geo, cfg)
    ids = {v.rule_id for v in res.violations}
    assert "soldermask_bridge" in ids
    assert "clearance_pad_pad" not in ids


# ---------------------------------------------------------------------------
# P0-4: fixer.py 使用真实配置键 min_track_to_track_mm / min_track_to_pad_mm
# ---------------------------------------------------------------------------
def test_p0_4_fixer_uses_real_track_spacing_keys():
    cfg_4l = load_config(profile="jlc_4layer")
    geo = Geometry(
        board=Board(width=30.0, height=30.0),
        tracks=[
            Track(id="T1", pts=[Point(5.0, 10.0), Point(15.0, 10.0)], width=0.14, layer="top", net="A"),
            Track(id="T2", pts=[Point(5.0, 10.22), Point(15.0, 10.22)], width=0.14, layer="top", net="B"),
        ],
    )
    res = scan(geo, cfg_4l)
    fixes = generate_fixes(res.violations, geo, cfg_4l)
    ct_vs = {v.vid for v in res.violations if v.rule_id == "clearance_track"}
    ct_fixes = [f for f in fixes if f.violation_id in ct_vs]
    assert ct_fixes
    assert ct_fixes[0].action == FixAction.NARROW_TRACE
    assert ct_fixes[0].params["new_width"] >= 0.09


# ---------------------------------------------------------------------------
# P1-5: 6 层板即使使用默认配置也自动按多层板 PTH 环宽 0.15mm 判定
# ---------------------------------------------------------------------------
def test_p1_5_multilayer_board_auto_uses_015_pth_ring():
    cfg = load_config()
    geo = Geometry(
        board=Board(
            width=30.0,
            height=30.0,
            layer_stack=["top", "inner1", "inner2", "inner3", "inner4", "bottom"],
        ),
        pads=[
            Pad(
                id="P1",
                x=10.0,
                y=10.0,
                w=1.32,
                h=1.32,
                hole_diameter=1.0,
                is_smd=False,
                plated=True,
                layer="through",
                net="GND",
            ),
        ],
    )
    res = scan(geo, cfg)
    assert not any(v.rule_id == "via_annular_ring" for v in res.violations)


# ---------------------------------------------------------------------------
# P1-6: EasyEDA Pro 官方图层别名（0/50/Top Layer/Bottom Layer/Multi-Layer）+ 规则层过滤
# ---------------------------------------------------------------------------
def test_p1_6_layer_aliases_and_non_copper_filtering():
    assert is_copper_layer("0") is True
    assert is_copper_layer("Top Layer") is True
    assert is_copper_layer("Bottom Layer") is True
    assert is_copper_layer("Multi-Layer") is True
    assert is_copper_layer("50") is False
    assert is_copper_layer("substrate") is False

    payload = {
        "board": {"width": 30.0, "height": 30.0},
        "layers": {"1": "Top Layer", "2": "Bottom Layer", "50": "Substrate"},
        "pads": [
            {"id": "P_TOP", "x": 10.0, "y": 10.0, "w": 1.0, "h": 1.0, "layer": "0", "net": "A"},
            {"id": "P_TH", "x": 15.0, "y": 10.0, "w": 1.6, "h": 1.6, "hole_diameter": 0.8, "layer": "Multi-Layer", "net": "B"},
        ],
        "tracks": [
            {"id": "T_SUB", "pts": [[10.0, 10.0], [15.0, 10.0]], "width": 0.2, "layer": "50", "net": "C"},
        ],
    }
    geo = from_lceda_payload(payload)
    assert geo.pads[0].layer == "top"
    assert geo.pads[1].layer == "through"
    assert geo.tracks == []

    bad_geo = Geometry(
        board=Board(width=30.0, height=30.0),
        pads=[Pad(id="P1", x=10.0, y=10.0, w=1.6, h=1.6, hole_diameter=0.8, is_smd=False, layer="through", net="A")],
        tracks=[Track(id="T_DOC", pts=[Point(10.0, 10.0), Point(12.0, 10.0)], width=0.2, layer="substrate", net="B")],
    )
    res = scan(bad_geo, load_config())
    assert not any(v.rule_id in ("clearance_track", "drill_to_copper") for v in res.violations)


# ---------------------------------------------------------------------------
# P1-7: Via 最小孔径(0.15)/外径(0.25) + NPTH 附铜环(0.45) + 槽孔最小尺寸
# ---------------------------------------------------------------------------
def test_p1_7_via_min_drill_pad_npth_ring_and_slots():
    cfg_2l = load_config()
    cfg_4l = load_config(profile="jlc_4layer")

    # 1) Via 孔径 0.10 < 0.15 且外径 0.24 < 0.25
    geo_via = Geometry(
        board=Board(width=20.0, height=20.0),
        vias=[
            Via(id="V_SMALL_DRILL", x=5.0, y=5.0, drill=0.10, pad=0.35, net="A"),
            Via(id="V_SMALL_PAD", x=10.0, y=5.0, drill=0.15, pad=0.24, net="A"),
        ],
    )
    res_via = scan(geo_via, cfg_2l)
    msgs = [v.message for v in res_via.violations if v.rule_id == "via_annular_ring"]
    assert any("V_SMALL_DRILL" in m and "孔径" in m for m in msgs)
    assert any("V_SMALL_PAD" in m and "外径" in m for m in msgs)

    # 2) NPTH 带铜环 0.20mm < 0.45mm 必须报，纯 M3 安装孔（无铜环）不报
    geo_npth = Geometry(
        board=Board(width=30.0, height=30.0),
        pads=[
            Pad(id="H_PURE", x=5.0, y=5.0, w=3.2, h=3.2, hole_diameter=3.2, is_smd=False, plated=False, layer="through", net=""),
            Pad(id="H_RING", x=15.0, y=5.0, w=3.4, h=3.4, hole_diameter=3.0, is_smd=False, plated=False, layer="through", net=""),
        ],
    )
    res_npth = scan(geo_npth, cfg_2l)
    npth_hits = [v for v in res_npth.violations if v.rule_id == "via_annular_ring"]
    assert len(npth_hits) == 1
    assert npth_hits[0].objects == ["H_RING"]
    assert npth_hits[0].limit == 0.45

    # 3) 槽孔：NPTH 槽宽 < 1.00，PTH 2L 槽宽 < 0.50，PTH 4L 槽宽 0.30 < 0.35
    geo_slot_2l = Geometry(
        board=Board(width=30.0, height=30.0),
        pads=[
            Pad(
                id="S_NPTH",
                x=5.0,
                y=10.0,
                w=0.8,
                h=2.0,
                hole_diameter=0.8,
                hole_length=2.0,
                shape="oval",
                is_smd=False,
                plated=False,
                layer="through",
                net="",
            ),
            Pad(
                id="S_PTH_2L",
                x=15.0,
                y=10.0,
                w=0.8,
                h=1.6,
                hole_diameter=0.4,
                hole_length=1.2,
                shape="oval",
                is_smd=False,
                plated=True,
                layer="through",
                net="GND",
            ),
        ],
    )
    res_slot_2l = scan(geo_slot_2l, cfg_2l)
    slot_objs = {v.objects[0] for v in res_slot_2l.violations if v.rule_id == "via_annular_ring"}
    assert "S_NPTH" in slot_objs
    assert "S_PTH_2L" in slot_objs

    geo_slot_4l = Geometry(
        board=Board(width=30.0, height=30.0, layer_stack=["L1", "L2", "L3", "L4"]),
        pads=[
            Pad(
                id="S_PTH_4L_BAD",
                x=10.0,
                y=10.0,
                w=0.70,
                h=1.00,
                hole_diameter=0.30,
                hole_length=0.60,
                shape="oval",
                is_smd=False,
                plated=True,
                layer="through",
                net="GND",
            ),
        ],
    )
    res_slot_4l = scan(geo_slot_4l, cfg_4l)
    assert any(v.objects == ["S_PTH_4L_BAD"] for v in res_slot_4l.violations)


# ---------------------------------------------------------------------------
# P1-8: 真实丝印文字（is_text=True）默认启用字符高度 >= 1.0mm 检查
# ---------------------------------------------------------------------------
def test_p1_8_silk_text_height_checked_by_default():
    cfg = load_config()
    geo = Geometry(
        board=Board(width=30.0, height=30.0),
        silks=[
            Silkscreen(id="TXT_SMALL", x=10.0, y=10.0, w=1.2, h=0.5, layer="top_silk", is_text=True),
            Silkscreen(id="BAR_GRAPHIC", x=15.0, y=10.0, w=1.2, h=0.25, layer="top_silk", is_text=False),
        ],
    )
    res = scan(geo, cfg)
    hits = [v for v in res.violations if v.rule_id == "silk_on_pad"]
    assert len(hits) == 1
    assert hits[0].objects == ["TXT_SMALL"]
    assert hits[0].limit == 1.0


# ---------------------------------------------------------------------------
# P2-9/10/11: 0.05mm 网格对齐 + fatal_clean/fully_clean + 折线丝印平移
# ---------------------------------------------------------------------------
def test_p2_9_grid_alignment_and_orthogonal_preference():
    cfg = load_config()
    geo = Geometry(
        board=Board(width=30.0, height=30.0),
        pads=[
            Pad(id="P1", x=10.0, y=10.0, w=1.0, h=1.0, layer="top", net="A", component="U1"),
            Pad(id="P2", x=11.05, y=10.0, w=1.0, h=1.0, layer="top", net="B", component="U2"),
        ],
    )
    res = scan(geo, cfg)
    fixes = generate_fixes(res.violations, geo, cfg)
    pad_vs = {v.vid for v in res.violations if v.rule_id == "clearance_pad_pad"}
    move = next(f for f in fixes if f.violation_id in pad_vs)
    dx = move.params["dx"]
    dy = move.params["dy"]
    assert abs(round(dx / 0.05) * 0.05 - dx) < 1e-6
    assert abs(round(dy / 0.05) * 0.05 - dy) < 1e-6
    assert abs(dy) < 1e-6


def test_p2_10_fatal_clean_vs_fully_clean():
    cfg = load_config()
    geo_cost_only = Geometry(
        board=Board(width=30.0, height=30.0),
        silks=[
            Silkscreen(id="TXT_SMALL", x=10.0, y=10.0, w=1.2, h=0.5, layer="top_silk", is_text=True),
        ],
    )
    run = run_with_fixes(geo_cost_only, cfg)
    assert run.fatal_clean is True
    assert run.fully_clean is False
    s = run.summary()
    assert s["fatal_clean"] is True
    assert s["fully_clean"] is False


def test_p2_11_shift_silk_translates_polyline_pts():
    cfg = load_config()
    geo = Geometry(
        board=Board(width=30.0, height=30.0),
        pads=[Pad(id="P1", x=10.0, y=10.0, w=1.0, h=1.0, layer="top", net="A")],
        silks=[
            Silkscreen(
                id="SK_POLY",
                x=10.0,
                y=10.0,
                w=0.0,
                h=0.0,
                layer="top_silk",
                pts=[Point(10.55, 9.5), Point(10.55, 10.5)],
                stroke=0.15,
            )
        ],
    )
    run = run_with_fixes(geo, cfg)
    assert len(run.applied) == 1
    assert run.fully_clean is True
    moved_geo, _, _ = apply_fixes(geo, run.applied)
    assert moved_geo.silks[0].pts[0].x != 10.55 or moved_geo.silks[0].pts[0].y != 9.5
