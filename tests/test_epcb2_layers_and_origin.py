"""锁定 .epcb2 两个上游回归：未启用内层误计层数、板框原点/ Y 方向错位。"""

from __future__ import annotations

import json

from dfm_agent.epcb2 import parse_epcb2, to_geometry_dict
from dfm_agent.extractor import from_dict
from dfm_agent.scanner import scan

MM = 39.3700787


def _line(rec_type: str, rec_id: str, body: dict) -> str:
    return (
        json.dumps({"type": rec_type, "id": rec_id}, separators=(",", ":"))
        + "||"
        + json.dumps(body, separators=(",", ":"))
        + "|"
    )


def _layers(inner_used: int, disabled: int) -> list[str]:
    out = [
        _line("LAYER", "L1", {"layerId": 1, "layerType": "TOP"}),
        _line("LAYER", "L2", {"layerId": 2, "layerType": "BOTTOM"}),
        _line("LAYER", "L11", {"layerId": 11, "layerType": "OUTLINE"}),
    ]
    for i in range(inner_used):
        out.append(_line(
            "LAYER",
            f"IN{i + 1}",
            {"layerId": 15 + i, "layerType": "SIGNAL" if i % 2 == 0 else "PLANE", "use": True},
        ))
    for i in range(disabled):
        out.append(_line(
            "LAYER",
            f"OFF{i + 1}",
            {"layerId": 40 + i, "layerType": "SIGNAL", "use": False},
        ))
    return out


def _pad(center_x: float, center_y: float, size_mil: float = 40.0) -> str:
    return _line("PAD", "PAD1", {
        "layerId": 1,
        "netName": "NET1",
        "centerX": center_x,
        "centerY": center_y,
        "defaultPad": {"width": size_mil, "height": size_mil},
    })


def test_disabled_inner_layers_do_not_inflate_layer_stack(tmp_path):
    """双面板的 Inner1..Inner20 均为 use=false，叠层必须是 2 层而不是 22/34 层。"""
    ep = tmp_path / "two_layer_with_disabled_inners.epcb2"
    body = [
        *_layers(inner_used=0, disabled=20),
        _line("POLY", "OUT", {"layerId": 11, "path": ["R", 0, 0, 50 * MM, 40 * MM]}),
        _pad(25 * MM, 20 * MM),
    ]
    ep.write_text("\n".join(body) + "\n", encoding="utf-8", newline="\n")

    st = parse_epcb2(ep)
    assert st.layer_stack == ["L1", "L2"]
    assert to_geometry_dict(st)["board"]["layer_stack"] == ["L1", "L2"]


def test_enabled_inner_layers_still_count_4(tmp_path):
    """use=true 的内层仍要计入叠层，防止把真 4 层板压成 2 层。"""
    ep = tmp_path / "four_layer.epcb2"
    body = [
        *_layers(inner_used=2, disabled=18),
        _line("POLY", "OUT", {"layerId": 11, "path": ["R", 0, 0, 50 * MM, 40 * MM]}),
        _pad(25 * MM, 20 * MM),
    ]
    ep.write_text("\n".join(body) + "\n", encoding="utf-8", newline="\n")

    assert parse_epcb2(ep).layer_stack == ["L1", "L2", "L3", "L4"]


def test_polyline_outline_origin_is_normalized_by_copper_bbox(tmp_path):
    """折线板框 + Y 向下原点：铜几何整体在板框上方时，按 bbox 平移回板内且不产生假报错。"""
    ep = tmp_path / "polyline_y_down.epcb2"
    outline = [0, 0, "L", 50 * MM, 0, 50 * MM, 40 * MM, 0, 40 * MM, 0, 0]
    body = [
        *_layers(inner_used=0, disabled=20),
        _line("POLY", "OUT", {"layerId": 11, "path": outline}),
        _pad(25 * MM, -500.0),
    ]
    ep.write_text("\n".join(body) + "\n", encoding="utf-8", newline="\n")

    st = parse_epcb2(ep)
    assert st.board_ok is True
    assert st.origin_shift_mm is not None
    assert abs(st.origin_shift_mm[0]) < 1e-6
    assert abs(st.origin_shift_mm[1] - 40.0) < 1e-3
    assert 0.0 <= st.pads[0]["y"] <= st.height_mm

    gd = to_geometry_dict(st)
    assert gd["_origin_normalized"] is True
    assert gd["_origin_shift_mm"] == st.origin_shift_mm

    res = scan(from_dict(gd), with_fixes=False)
    assert [v for v in res.violations if v.rule_id == "board_edge_margin"] == []


def test_empty_poured_does_not_emit_stale_pour_outline(tmp_path):
    """POURED 存在但 pourFill 为空表示尚未重铺，不能回退用 POUR 轮廓制造铜。"""
    ep = tmp_path / "empty_poured.epcb2"
    body = [
        *_layers(inner_used=0, disabled=20),
        _line("POLY", "OUT", {"layerId": 11, "path": ["R", 0, 0, 1000, 800]}),
        _pad(500.0, 400.0),
        _line("POUR", "P1", {
            "layerId": 1, "netName": "GND",
            "path": [["R", -50, 50, 1100, 800, 0, 0]],
        }),
        _line("POURED", '["POURED","P1"]', {"pourFill": []}),
    ]
    ep.write_text("\n".join(body) + "\n", encoding="utf-8", newline="\n")

    gd = to_geometry_dict(parse_epcb2(ep))
    assert gd["zones"] == []


def test_poured_fill_path_uses_canvas_pixels_not_mils(tmp_path):
    """POURED.pourFill.path 是 10mil 像素坐标；按 mil 读会把铺铜甩到板外。"""
    ep = tmp_path / "poured_pixels.epcb2"
    body = [
        *_layers(inner_used=0, disabled=20),
        _line("POLY", "OUT", {"layerId": 11, "path": ["R", 0, 0, 1000, 800]}),
        _pad(500.0, 400.0),
        _line("POUR", "P1", {
            "layerId": 1, "netName": "GND",
            "path": [[0, 0, "L", 1000, 0, 1000, 800, 0, 800, 0, 0]],
        }),
        _line("POURED", '["POURED","P1"]', {
            "pourFill": [{
                "path": [
                    [10, 10, "L", 90, 10, 90, 70, 10, 70, 10, 10],
                    [30, 30, "L", 40, 30, 40, 40, 30, 40, 30, 30],
                ],
            }],
        }),
    ]
    ep.write_text("\n".join(body) + "\n", encoding="utf-8", newline="\n")

    gd = to_geometry_dict(parse_epcb2(ep))
    zone = next(z for z in gd["zones"] if z["id"] == "P1_fill0")
    xs = [p[0] for p in zone["pts"]]
    ys = [p[1] for p in zone["pts"]]
    assert min(xs) == 2.54 and max(xs) == 22.86
    assert min(ys) == 2.54 and max(ys) == 17.78
    assert len(zone["holes"]) == 1
    hx = [p[0] for p in zone["holes"][0]]
    hy = [p[1] for p in zone["holes"][0]]
    assert min(hx) == 7.62 and max(hx) == 10.16
    assert min(hy) == 7.62 and max(hy) == 10.16

    res = scan(from_dict(gd), with_fixes=False)
    assert [v for v in res.violations if v.rule_id == "board_edge_margin"] == []
