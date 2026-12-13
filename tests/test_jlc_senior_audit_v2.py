"""v0.2.0 严格审计修复方案（WP1–WP6）12 项核心回归探针。"""

from __future__ import annotations

import pytest

from dfm_agent.config import REQUIRED_KEYS, available_profiles, load_config
from dfm_agent.connectivity import _pad_partitions, find_broken_nets, net_components
from dfm_agent.extractor import from_lceda_payload
from dfm_agent.models import (
    Board,
    Geometry,
    Pad,
    Point,
    Severity,
    Track,
    Via,
    Zone,
    copper_relation,
    net_relation,
)
from dfm_agent.scanner import available_rules, scan


# ---------------------------------------------------------------------------
# 红线锁死：注册规则总数严格保持 13 条
# ---------------------------------------------------------------------------
def test_probe_00_rule_count_strictly_13():
    assert len(available_rules()) == 13


# ---------------------------------------------------------------------------
# WP1（P0）：空网铜按异网检查
# ---------------------------------------------------------------------------
def test_probe_01_wp1_unassigned_npth_copper_ring_near_vcc_is_fatal():
    assert net_relation("", "VCC") == "unknown"
    assert copper_relation("", "VCC") == "diff"
    assert copper_relation("", "") == "unknown"

    geo = Geometry(
        board=Board(width=30.0, height=30.0),
        pads=[
            Pad(
                "NPTH1", "", x=10.0, y=10.0, w=4.0, h=4.0,
                shape="circle", layer="multi", is_smd=False, hole_diameter=3.0, plated=False,
            ),
            Pad("P_VCC", "VCC", x=12.55, y=10.0, w=1.0, h=1.0, shape="rect", layer="top", is_smd=True),
        ],
    )
    res = scan(geo, load_config())
    assert res.fatal_count >= 1
    assert any(
        v.rule_id in ("clearance_pad_pad", "soldermask_bridge") and "网络未分配，按异网检查" in v.message
        for v in res.violations
    )
    assert res.geometry_stats.get("unassigned_net_copper_checked", 0) >= 1


def test_probe_02_wp1_two_unassigned_npth_not_false_positive():
    geo = Geometry(
        board=Board(width=30.0, height=30.0),
        pads=[
            Pad(
                "M1", "", x=10.0, y=10.0, w=3.0, h=3.0,
                shape="circle", layer="multi", is_smd=False, hole_diameter=3.0, plated=False,
            ),
            Pad(
                "M2", "", x=13.05, y=10.0, w=3.0, h=3.0,
                shape="circle", layer="multi", is_smd=False, hole_diameter=3.0, plated=False,
            ),
        ],
    )
    res = scan(geo, load_config(), only=["clearance_pad_pad", "soldermask_bridge"])
    assert res.violations == []


def test_probe_03_wp1_unassigned_pth_drill_to_vcc_copper_is_fatal():
    geo = Geometry(
        board=Board(width=30.0, height=30.0),
        pads=[
            Pad(
                "PTH_NONET", "", x=10.0, y=10.0, w=1.4, h=1.4,
                shape="circle", layer="multi", is_smd=False, hole_diameter=1.0, plated=True,
            ),
            Pad("P_VCC", "VCC", x=11.10, y=10.0, w=1.0, h=1.0, shape="rect", layer="top", is_smd=True),
        ],
    )
    res = scan(geo, load_config(), only=["drill_to_copper"])
    assert res.fatal_count >= 1
    assert any("网络未分配，按异网检查" in v.message for v in res.violations)


# ---------------------------------------------------------------------------
# WP2（P0）：NPTH 镀层状态三态化
# ---------------------------------------------------------------------------
def test_probe_04_wp2_unknown_plating_zero_ring_downgrades_to_delay():
    payload = {
        "board": {"width": 1000, "height": 1000},
        "pads": [
            {
                "id": "H_UNK", "net": "", "x": 500, "y": 500,
                "pad": ["ELLIPSE", 100, 100], "hole": ["ROUND", 100], "layer": 12,
            },
        ],
    }
    geo = from_lceda_payload(payload)
    assert geo.pads[0].plated is True
    assert geo.pads[0].plating_unknown is True

    res = scan(geo, load_config(), only=["via_annular_ring"])
    assert res.fatal_count == 0
    assert len(res.violations) == 1
    assert res.violations[0].severity == Severity.DELAY
    assert "镀层未知" in res.violations[0].message


def test_probe_05_wp2_unknown_thin_ring_and_explicit_pth_zero_ring_stay_fatal():
    # 未知镀层但存在过窄焊环（0 < ring < pth_lim）仍判 fatal
    geo_thin = Geometry(
        board=Board(width=20.0, height=20.0),
        pads=[
            Pad(
                "H_THIN", "GND", x=10.0, y=10.0, w=1.20, h=1.20,
                shape="circle", layer="multi", is_smd=False, hole_diameter=1.00,
                plated=True, plating_unknown=True,
            ),
        ],
    )
    assert scan(geo_thin, load_config(), only=["via_annular_ring"]).fatal_count == 1

    # 显式 plated=True 且环宽为 0 仍判 fatal
    geo_exp = Geometry(
        board=Board(width=20.0, height=20.0),
        pads=[
            Pad(
                "H_PTH0", "GND", x=10.0, y=10.0, w=1.00, h=1.00,
                shape="circle", layer="multi", is_smd=False, hole_diameter=1.00,
                plated=True, plating_unknown=False,
            ),
        ],
    )
    assert scan(geo_exp, load_config(), only=["via_annular_ring"]).fatal_count == 1


# ---------------------------------------------------------------------------
# WP3（P1）：4L / 6L 焊盘与过孔间距口径回到 0.10 mm
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("prof", ["jlc_4layer", "jlc_6layer"])
def test_probe_06_wp3_multilayer_pad_via_clearance_010_track_009(prof: str):
    cfg = load_config(profile=prof)
    assert cfg["min_pad_to_pad_mm"] == pytest.approx(0.10)
    assert cfg["min_via_to_pad_mm"] == pytest.approx(0.10)
    assert cfg["min_via_to_via_mm"] == pytest.approx(0.10)
    assert cfg["min_track_to_track_mm"] == pytest.approx(0.09)
    assert cfg["min_trace_width_mm"] == pytest.approx(0.09)

    # 0.095 mm 焊盘间距在 4L/6L 下必须拦截为 fatal
    geo = Geometry(
        board=Board(width=20.0, height=20.0),
        pads=[
            Pad("P1", "A", x=5.0, y=5.0, w=1.0, h=1.0, layer="top"),
            Pad("P2", "B", x=6.095, y=5.0, w=1.0, h=1.0, layer="top"),
        ],
    )
    res = scan(geo, cfg, only=["clearance_pad_pad"])
    assert res.fatal_count == 1


# ---------------------------------------------------------------------------
# WP4（P1）：feature 豁免真正生效 + NPTH-NPTH 不套 0.45 mm PTH 规则
# ---------------------------------------------------------------------------
def test_probe_07_wp4_castellated_exempts_ring_and_edge_but_keeps_drill_gate():
    geo_ok = Geometry(
        board=Board(width=20.0, height=20.0),
        pads=[
            Pad(
                f"C{i}", f"IO{i}", x=0.0, y=5.0 + i * 2.54, w=0.80, h=0.80,
                shape="circle", layer="multi", is_smd=False, hole_diameter=0.60, plated=True,
            )
            for i in range(3)
        ],
    )
    assert scan(geo_ok, load_config()).fatal_count == 0

    # 半孔钻孔径 0.40 mm < 0.50 mm 专项红线不得被豁免吞掉
    geo_small_drill = Geometry(
        board=Board(width=20.0, height=20.0),
        pads=[
            Pad(
                f"C{i}", f"IO{i}", x=0.0, y=5.0 + i * 2.54, w=0.80, h=0.80,
                shape="circle", layer="multi", is_smd=False, hole_diameter=0.40, plated=True,
            )
            for i in range(3)
        ],
    )
    res_sd = scan(geo_small_drill, load_config(), only=["board_edge_margin"])
    assert res_sd.fatal_count >= 3
    assert all("半孔" in v.message for v in res_sd.violations)


def test_probe_08_wp4_mouse_bite_exempt_but_mixed_violation_preserved():
    mb_pads = [
        Pad(
            f"MB{i}", "", x=0.5, y=5.0 + i * 0.65, w=0.50, h=0.50,
            shape="circle", layer="multi", is_smd=False, hole_diameter=0.50, plated=False,
        )
        for i in range(5)
    ]
    assert scan(Geometry(board=Board(width=20.0, height=20.0), pads=mb_pads), load_config()).fatal_count == 0

    # 混合违例（邮票孔 + 普通过孔仅 0.10 mm 孔壁距）不得被豁免
    geo_mix = Geometry(
        board=Board(width=20.0, height=20.0),
        pads=mb_pads,
        vias=[Via("V_NORM", "GND", x=1.0, y=5.0, drill=0.30, pad=0.50)],
    )
    res_mix = scan(geo_mix, load_config(), only=["clearance_via_via"])
    assert res_mix.fatal_count >= 1


def test_probe_09_wp4_npth_npth_does_not_apply_pth_045_limit():
    geo_npth = Geometry(
        board=Board(width=20.0, height=20.0),
        pads=[
            Pad("N1", "", x=10.0, y=10.0, w=2.0, h=2.0, shape="circle", layer="multi", is_smd=False, hole_diameter=2.0, plated=False),
            Pad("N2", "", x=12.30, y=10.0, w=2.0, h=2.0, shape="circle", layer="multi", is_smd=False, hole_diameter=2.0, plated=False),
        ],
    )
    assert scan(geo_npth, load_config(), only=["clearance_via_via"]).violations == []

    geo_pth = Geometry(
        board=Board(width=20.0, height=20.0),
        pads=[
            Pad("T1", "A", x=10.0, y=10.0, w=2.4, h=2.4, shape="circle", layer="multi", is_smd=False, hole_diameter=2.0, plated=True),
            Pad("T2", "B", x=12.30, y=10.0, w=2.4, h=2.4, shape="circle", layer="multi", is_smd=False, hole_diameter=2.0, plated=True),
        ],
    )
    assert scan(geo_pth, load_config(), only=["clearance_via_via"]).fatal_count >= 1


# ---------------------------------------------------------------------------
# WP5（P1）：连通性门禁按焊盘分区校验
# ---------------------------------------------------------------------------
def test_probe_10_wp5_pad_partition_catches_2_to_2_split():
    before = Geometry(
        board=Board(width=30.0, height=30.0),
        pads=[
            Pad("P1", "NET1", x=5.0, y=5.0, w=1.0, h=1.0, layer="top"),
            Pad("P2", "NET1", x=10.0, y=5.0, w=1.0, h=1.0, layer="top"),
            Pad("P3", "NET1", x=12.0, y=5.0, w=1.0, h=1.0, layer="top"),
        ],
        tracks=[Track("T1", "NET1", width=0.3, pts=[Point(5.0, 5.0), Point(10.0, 5.0)], layer="top")],
    )
    after = Geometry(
        board=Board(width=30.0, height=30.0),
        pads=[
            Pad("P1", "NET1", x=5.0, y=5.0, w=1.0, h=1.0, layer="top"),
            Pad("P2", "NET1", x=11.5, y=5.0, w=1.0, h=1.0, layer="top"),
            Pad("P3", "NET1", x=12.0, y=5.0, w=1.0, h=1.0, layer="top"),
        ],
        tracks=[Track("T1", "NET1", width=0.3, pts=[Point(5.0, 5.0), Point(10.0, 5.0)], layer="top")],
    )
    assert net_components(before, ["NET1"])["NET1"] == 2
    assert net_components(after, ["NET1"])["NET1"] == 2
    assert {"P1", "P2"} in _pad_partitions(before, "NET1")
    assert find_broken_nets(before, after, ["NET1"]) == ["NET1"]


# ---------------------------------------------------------------------------
# WP6（P2）：阈值外置、HDI 预设、6L 内层口径拆细、半孔铺铜检查
# ---------------------------------------------------------------------------
def test_probe_11_wp6_hdi_profile_and_externalized_required_keys():
    new_keys = {
        "min_via_drill_mm",
        "min_via_pad_mm",
        "min_npth_annular_ring_mm",
        "castellated_min_board_mm",
        "castellated_min_drill_mm",
        "castellated_copper_clearance_mm",
        "min_silk_text_height_mm",
    }
    assert new_keys <= set(REQUIRED_KEYS)
    profs = available_profiles()
    assert "jlc_hdi" in profs
    for name in profs:
        cfg = load_config(profile=name)
        assert new_keys <= set(cfg.keys())

    # 0.10/0.20 mm 激光微孔：常规预设报 fatal，jlc_hdi 放行
    geo_hdi = Geometry(
        board=Board(width=20.0, height=20.0, layer_stack=["L1", "L2", "L3", "L4", "L5", "L6"]),
        vias=[Via("V_LASER", "GND", x=10.0, y=10.0, drill=0.10, pad=0.20)],
    )
    assert scan(geo_hdi, load_config(), only=["via_annular_ring"]).fatal_count == 1
    assert scan(geo_hdi, load_config(profile="jlc_hdi"), only=["via_annular_ring"]).fatal_count == 0


def test_probe_12_wp6_6l_inner_track_017_vs_pad_zone_020_and_castellated_zone():
    cfg6 = load_config(profile="jlc_6layer")
    # 过孔中心 (10, 10)，drill=0.20 -> 孔壁半径 0.10 mm
    # 1) 内层走线距孔壁 0.18 mm（>=0.17）-> 放行
    geo_tr = Geometry(
        board=Board(width=20.0, height=20.0, layer_stack=["L1", "L2", "L3", "L4", "L5", "L6"]),
        vias=[Via("V1", "GND", x=10.0, y=10.0, drill=0.20, pad=0.35)],
        tracks=[Track("T_IN", "SIG", width=0.10, pts=[Point(10.33, 8.0), Point(10.33, 12.0)], layer="inner1")],
    )
    assert scan(geo_tr, cfg6, only=["drill_to_copper"]).fatal_count == 0

    # 2) 内层焊盘距孔壁 0.18 mm（<0.20）-> 必须拦截
    geo_pad = Geometry(
        board=Board(width=20.0, height=20.0, layer_stack=["L1", "L2", "L3", "L4", "L5", "L6"]),
        vias=[Via("V1", "GND", x=10.0, y=10.0, drill=0.20, pad=0.35)],
        pads=[Pad("P_IN", "SIG", x=10.58, y=10.0, w=0.60, h=0.60, layer="inner1")],
    )
    assert scan(geo_pad, cfg6, only=["drill_to_copper"]).fatal_count == 1

    # 3) 内层铺铜距孔壁 0.18 mm（<0.20）-> 必须拦截
    geo_zone = Geometry(
        board=Board(width=20.0, height=20.0, layer_stack=["L1", "L2", "L3", "L4", "L5", "L6"]),
        vias=[Via("V1", "GND", x=10.0, y=10.0, drill=0.20, pad=0.35)],
        zones=[Zone("Z_IN", "SIG", layer="inner1", pts=[Point(10.28, 8.0), Point(14.0, 8.0), Point(14.0, 12.0), Point(10.28, 12.0)])],
    )
    assert scan(geo_zone, cfg6, only=["drill_to_copper"]).fatal_count == 1

    # 4) 半孔 1.0 mm 非半孔铜距门禁必须覆盖铺铜 Zone
    geo_cz = Geometry(
        board=Board(width=20.0, height=20.0),
        pads=[
            Pad(f"C{i}", f"IO{i}", x=0.0, y=5.0 + i * 2.54, w=0.80, h=0.80, shape="circle", layer="multi", is_smd=False, hole_diameter=0.60, plated=True)
            for i in range(3)
        ],
        zones=[Zone("Z_CLOSE", "GND", layer="top", pts=[Point(0.90, 4.0), Point(5.0, 4.0), Point(5.0, 12.0), Point(0.90, 12.0)])],
    )
    res_cz = scan(geo_cz, load_config(), only=["board_edge_margin"])
    assert res_cz.fatal_count >= 1
    assert any("Z_CLOSE" in v.objects for v in res_cz.violations)
