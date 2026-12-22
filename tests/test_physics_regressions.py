"""物理规则回归。坐标、线宽及间距均为 mm。"""

from dfm_agent.config import load_config
from dfm_agent.models import Board, Geometry, Pad, Point, Track, Zone
from dfm_agent.pipeline import run_with_fixes
from dfm_agent.scanner import scan


def test_through_pad_to_inner_pad_uses_shared_layer_in_either_order() -> None:
    cfg = {"net_voltages": {"HV": 48, "GND": 0}, "voltage_surface_class": "B2"}
    pth = Pad("P", "HV", 5, 5, 1, 1, layer="multi", hole_diameter=0.5)
    inner = Pad("I", "GND", 6.25, 5, 1, 1, layer="inner1")
    geo = Geometry(Board(20, 20), pads=[pth, inner])
    # 通孔与内层焊盘只在内层相遇。0.25 mm 满足 B1 的 0.10 mm，与 B2 的 0.60 mm 无关。
    for pads in ([pth, inner], [inner, pth]):
        geo.pads = pads
        inner.x = 6.25
        assert not scan(geo, cfg, only=["creepage_clearance"]).violations
        inner.x = 6.05
        hit, = scan(geo, cfg, only=["creepage_clearance"]).violations
        assert hit.limit == 0.10 and "B1" in hit.basis


def test_concave_pad_notch_can_surround_zone_without_copper_contact() -> None:
    # C 形焊盘的包围盒中心在铺铜内，实际铜边相距 1.5 mm。
    pad = Pad("P", "HV", 5, 5, 6, 6, shape="polygon", points=[
        Point(2, 2), Point(8, 2), Point(8, 3), Point(3, 3),
        Point(3, 7), Point(8, 7), Point(8, 8), Point(2, 8),
    ])
    zone = Zone("Z", "GND", "top", [
        Point(4.5, 4.5), Point(5.5, 4.5), Point(5.5, 5.5), Point(4.5, 5.5),
    ])
    geo = Geometry(Board(20, 20), pads=[pad], zones=[zone])
    assert not scan(geo, only=["clearance_pad_pad"]).violations
    cfg = {"voltage_clearance_pairs": {"HV|GND": 1.5}}
    assert not scan(geo, cfg, only=["creepage_clearance"]).violations
    cfg["voltage_clearance_pairs"]["HV|GND"] = 1.6
    hit, = scan(geo, cfg, only=["creepage_clearance"]).violations
    assert hit.measured == 1.5 and hit.limit == 1.6


def test_physics_report_matches_effective_copper_and_recheck_width() -> None:
    cfg = {"net_currents": {"VBAT": 1}, "current_temp_rise_c": 10, "current_inner_copper_oz": 0.5}
    geo = Geometry(Board(20, 20), tracks=[
        Track("I", "VBAT", 1.2, [Point(3, 5), Point(11, 5)], layer="inner1"),
        Track("T", "VBAT", 0.3, [Point(3, 8), Point(11, 8)]),
    ])
    hits = scan(geo, cfg, only=["trace_current"]).violations
    by_id = {v.objects[0]: v for v in hits}
    assert "0.5oz" in by_id["I"].basis and "0.5oz" in by_id["I"].message
    # 1 A / 10 ℃ 外层需约 0.3021 mm，提示若舍入到 0.30 mm，按提示修复仍报错。
    for track in geo.tracks:
        hit = by_id[track.id]
        assert f"≥{hit.limit:.4f} mm" in hit.fix_hint
        track.width = hit.limit
    assert not scan(geo, cfg, only=["trace_current"]).violations


def test_voltage_hint_preserves_above_500v_fractional_threshold() -> None:
    cfg = {"net_voltages": {"HV": 501, "GND": 0}, "voltage_surface_class": "B4"}
    geo = Geometry(Board(20, 20), pads=[
        Pad("P", "HV", 5, 5, 1, 1), Pad("Q", "GND", 6.8, 5, 1, 1),
    ])
    hit, = scan(geo, cfg, only=["creepage_clearance"]).violations
    assert hit.measured == 0.8 and hit.limit > 0.8
    assert f"≥{hit.limit:.4f} mm" in hit.fix_hint
    geo.pads[1].x = 6 + hit.limit
    assert not scan(geo, cfg, only=["creepage_clearance"]).violations


def test_copper_aliases_check_current_and_roll_back_unsafe_widening() -> None:
    cfg = {**load_config(), "net_currents": {"HV": 2}}
    for layer, alias in [("mid1", "inner1"), ("F.Cu", "top"), ("B.Cu", "bottom")]:
        geo = Geometry(Board(20, 20), tracks=[
            Track("T", "HV", 0.15, [Point(3, 5), Point(11, 5)], layer=layer),
            Track("S", "GND", 0.15, [Point(3, 5.3), Point(11, 5.3)], layer=alias),
        ])
        run = run_with_fixes(geo, cfg, only=["trace_current"])
        hit, = run.before.violations
        assert hit.objects == ["T"] and (hit.limit > 1) == (layer == "mid1")
        assert not run.applied and "clearance_track" in run.skipped[0].expect


def test_copper_aliases_match_pads_tracks_and_zones_on_same_layer_only() -> None:
    cfg = {**load_config(), "net_voltages": {"HV": 48, "GND": 0}}
    geo = Geometry(Board(20, 20), tracks=[
        Track("T", "HV", 0.1, [Point(3, 5), Point(11, 5)], layer="F.Cu"),
    ], pads=[
        Pad("P", "GND", 4, 5, 1, 1, layer="top"),
        Pad("Q", "HV", 4, 5, 1, 1, layer="F.Cu"),
        Pad("B", "GND", 4, 5, 1, 1, layer="B.Cu"),
        Pad("L", "GND", 4, 5, 1, 1, layer="L2"),
    ], zones=[Zone("Z", "GND", "Top Layer", [
        Point(3, 4), Point(6, 4), Point(6, 6), Point(3, 6),
    ])])
    rules = ["creepage_clearance", "clearance_track", "clearance_pad_pad"]
    hits = scan(geo, cfg, only=rules).violations
    expect = {("P", "Q"), ("P", "T"), ("Q", "Z"), ("T", "Z")}
    for physics in (True, False):
        pairs = {tuple(sorted(v.objects)) for v in hits if (v.rule_id == "creepage_clearance") == physics}
        assert pairs == expect
