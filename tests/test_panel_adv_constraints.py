"""锁定拼板 DFM 与嘉立创约束对齐：薄板 V-CUT、15mm 小板加价、100×100 特价、阴阳拼提示。"""

from __future__ import annotations

from dfm_agent.extractor import from_dict
from dfm_agent.multi_panel import thickness_max_panel_mm, thickness_panel_limit_warnings
from dfm_agent.panelize import CutType, PanelSpec, check_panel_dfm, recommend_panel_plans, solve_grid


def _geo(width: float, height: float, pad_layers: tuple[str, ...] = ("top",)) -> object:
    pads = [
        {
            "id": f"P{i}", "net": "N", "x": width / 2, "y": height / 2,
            "w": 0.5, "h": 0.5, "shape": "rect", "rot": 0, "layer": layer,
            "is_smd": True, "paste": True,
        }
        for i, layer in enumerate(pad_layers)
    ]
    return from_dict({
        "board": {"width": width, "height": height, "layer_stack": ["L1", "L2"]},
        "pads": pads, "vias": [], "tracks": [], "zones": [], "silks": [], "nets": {},
    })


def _spec(cut: CutType = CutType.VCUT) -> PanelSpec:
    return PanelSpec(max_w=250.0, max_h=250.0, rail=5.0, spacing=0.0, cut=cut)


def test_thin_board_disables_vcut_and_recommends_stamp():
    chk = check_panel_dfm(
        38.0, 24.0, _spec(), geo=_geo(38.0, 24.0), thickness_mm=0.4,
    )
    assert chk.thickness_mm == 0.4
    assert chk.vcut_safe is False
    assert chk.stamp_safe is True
    assert chk.recommended_cut == "stamp"
    assert any("0.60mm" in n and "STAMP" in n for n in chk.notes)


def test_tiny_subboard_vcut_surcharge_warning():
    chk = check_panel_dfm(
        14.0, 25.0, _spec(), geo=_geo(14.0, 25.0), thickness_mm=1.6,
    )
    assert chk.vcut_safe is True
    assert any("15mm" in n and "加收" in n for n in chk.notes)


def test_board_just_over_100mm_gets_special_tier_hint():
    chk = check_panel_dfm(
        100.1, 95.0, _spec(), geo=_geo(100.1, 95.0), thickness_mm=1.6,
    )
    assert any("100×100mm 特价" in n for n in chk.notes)


def test_double_sided_pads_hint_yin_yang():
    chk = check_panel_dfm(
        45.0, 35.0, _spec(), geo=_geo(45.0, 35.0, ("top", "bottom")), thickness_mm=1.6,
    )
    assert any("阴阳拼板" in n and "--yin-yang" in n for n in chk.notes)


def test_thin_board_plans_avoid_vcut():
    plans = recommend_panel_plans(
        38.0, 24.0, _spec(), need_qty=30, geo=_geo(38.0, 24.0),
        thickness_mm=0.4,
    )
    assert plans
    assert plans[0].cut == CutType.STAMP.value
    assert plans[0].dfm_safe is True


def test_1_6mm_explicit_300x300_panel_has_no_oversize_warning():
    assert thickness_max_panel_mm(1.6) == 300.0
    spec = PanelSpec(max_w=300.0, max_h=300.0, rail=5.0, spacing=0.0, cut=CutType.VCUT)
    assert not any("上限" in p for p in spec.validate())
    assert thickness_panel_limit_warnings(300.0, 300.0, 1.6) == []
    res = solve_grid(200.0, 200.0, spec)
    assert res.ok and res.panel_w <= 300.0 and res.panel_h <= 300.0
    assert thickness_panel_limit_warnings(res.panel_w, res.panel_h, 1.6) == []
