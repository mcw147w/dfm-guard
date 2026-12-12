"""测试 .epcb2 内嵌封装库离线焊盘展开、多层铜层隔离与 45° 旋转焊盘 OBB 间距求解。"""

from __future__ import annotations

import json
import math
from pathlib import Path

from dfm_agent.config import load_config
from dfm_agent.epcb2 import parse_epcb2, to_geometry_dict
from dfm_agent.extractor import from_dict
from dfm_agent.rules import registry


def _rec(head: dict, body: dict) -> str:
    return (
        json.dumps(head, ensure_ascii=False, separators=(",", ":"))
        + "||"
        + json.dumps(body, ensure_ascii=False, separators=(",", ":"))
        + "|"
    )


def _build_embedded_epcb2(tmp_path: Path) -> Path:
    """构造含内嵌 FOOTPRINT/DEVICE、顶层/底层器件、45° 旋转器件、内电层走线与 Y 向上板框的 .epcb2。"""
    fp_uuid = "fp-0001"
    dev_uuid = "dev-0001"
    lines = [
        # ---- 内嵌 FOOTPRINT：原点 (10, 0)，2 个非对称焊盘 (0, 0) 与 (20, 10) ----
        _rec({"type": "DOCHEAD", "ticket": 1}, {"docType": "FOOTPRINT", "uuid": fp_uuid}),
        _rec({"type": "CANVAS", "ticket": 2, "id": "CANVAS"}, {"originX": 10, "originY": 0}),
        _rec(
            {"type": "PAD", "ticket": 3, "id": "p1"},
            {
                "layerId": 1,
                "num": "1",
                "centerX": 0,
                "centerY": 0,
                "padAngle": 0,
                "hole": None,
                "defaultPad": {"padType": "RECT", "width": 20, "height": 10, "radius": 0},
            },
        ),
        _rec(
            {"type": "PAD", "ticket": 4, "id": "p2"},
            {
                "layerId": 1,
                "num": "2",
                "centerX": 20,
                "centerY": 10,
                "padAngle": 0,
                "hole": None,
                "defaultPad": {"padType": "ELLIPSE", "width": 12, "height": 12, "radius": 0},
            },
        ),
        # ---- 内嵌 DEVICE：通过 META.attributes.Footprint 间接指向 fp_uuid ----
        _rec({"type": "DOCHEAD", "ticket": 5}, {"docType": "DEVICE", "uuid": dev_uuid}),
        _rec(
            {"type": "META", "ticket": 6, "id": "META"},
            {"title": "TestDev", "attributes": {"Footprint": fp_uuid}},
        ),
        # ---- 主 PCB 区段 ----
        _rec({"type": "DOCHEAD", "ticket": 7}, {"docType": "PCB", "uuid": "pcb-main"}),
        # 省略 layerId 的 LAYER 记录（测试回退 + id 数组解析）
        _rec({"type": "LAYER", "ticket": 8, "id": '["LAYER",1]'}, {"layerType": "TOP"}),
        _rec({"type": "LAYER", "ticket": 9, "id": '["LAYER",2]'}, {"layerType": "BOTTOM"}),
        _rec({"type": "LAYER", "ticket": 10, "id": '["LAYER",11]'}, {"layerType": "OUTLINE"}),
        _rec({"type": "LAYER", "ticket": 11, "id": '["LAYER",15]'}, {"layerType": "SIGNAL", "layerName": "IN1"}),
        # Y 向上板框：左上角 (1000, -1000)，宽 1000 mil (25.4mm)，高 500 mil (12.7mm) -> Y 实际在 [-1500, -1000]
        _rec(
            {"type": "POLY", "ticket": 12, "id": "outline1"},
            {"layerId": 11, "path": ["R", 1000, -1000, 1000, 500]},
        ),
        # 器件 1：顶层，直接 Footprint ATTR，90° 逆时针旋转，位置 (1200, -1200)
        _rec(
            {"type": "COMPONENT", "ticket": 13, "id": "c1"},
            {"layerId": 1, "x": 1200, "y": -1200, "angle": 90},
        ),
        _rec({"type": "ATTR", "ticket": 14, "id": "a1"}, {"parentId": "c1", "key": "Footprint", "value": fp_uuid}),
        _rec({"type": "ATTR", "ticket": 15, "id": "a2"}, {"parentId": "c1", "key": "Designator", "value": "U1"}),
        _rec({"type": "PAD_NET", "ticket": 16, "id": '["PAD_NET","c1","1","p1"]'}, {"padNet": "VCC"}),
        _rec({"type": "PAD_NET", "ticket": 17, "id": '["PAD_NET","c1","2","p2"]'}, {"padNet": "GND"}),
        # 器件 2：底层，通过 Device ATTR 间接映射，180° 旋转，位置 (1500, -1300)
        _rec(
            {"type": "COMPONENT", "ticket": 18, "id": "c2"},
            {"layerId": 2, "x": 1500, "y": -1300, "angle": 180},
        ),
        _rec({"type": "ATTR", "ticket": 19, "id": "a3"}, {"parentId": "c2", "key": "Device", "value": dev_uuid}),
        _rec({"type": "ATTR", "ticket": 20, "id": "a4"}, {"parentId": "c2", "key": "Designator", "value": "R1"}),
        _rec({"type": "PAD_NET", "ticket": 21, "id": '["PAD_NET","c2","1","p1"]'}, {"padNet": "SIG_A"}),
        # 内电层走线直接穿过底层器件 R1 焊盘正上方（layerId=15 != bottom），绝不能误报铜间距冲突
        _rec(
            {"type": "LINE", "ticket": 22, "id": "t_inner"},
            {
                "netName": "GND",
                "layerId": 15,
                "startX": 1450,
                "startY": -1300,
                "endX": 1550,
                "endY": -1300,
                "width": 10,
            },
        ),
    ]
    p = tmp_path / "embedded.epcb2"
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return p


def test_embedded_footprint_instantiation_and_multilayer(tmp_path: Path) -> None:
    ep = _build_embedded_epcb2(tmp_path)
    st = parse_epcb2(ep)

    assert st.board_ok is True
    assert abs(st.width_mm - 25.4) < 1e-3
    assert abs(st.height_mm - 12.7) < 1e-3
    # 2 个器件 × 2 焊盘 = 4 个离线展开焊盘，无未解析焊盘
    assert st.instantiated_pad_count == 4
    assert st.resolved_pad_count == 4
    assert st.unresolved_pad_count == 0

    pads = {p["id"]: p for p in st.pads}
    assert set(pads.keys()) == {"U1.1", "U1.2", "R1.1", "R1.2"}

    # U1.1: local (-10, 0), rot +90° -> (0, -10) mil -> world (1200, -1210) -> norm (200, 290) mil
    u1_1 = pads["U1.1"]
    assert u1_1["net"] == "VCC"
    assert u1_1["layer"] == "top"
    assert u1_1["shape"] == "rect"
    assert abs(u1_1["x"] - 200 * 0.0254) < 1e-3
    assert abs(u1_1["y"] - 290 * 0.0254) < 1e-3

    # U1.2: local (+10, +10), rot +90° -> (-10, +10) mil -> world (1190, -1190) -> norm (190, 310) mil
    u1_2 = pads["U1.2"]
    assert u1_2["net"] == "GND"
    assert u1_2["shape"] == "circle"
    assert abs(u1_2["x"] - 190 * 0.0254) < 1e-3
    assert abs(u1_2["y"] - 310 * 0.0254) < 1e-3

    # R1.2: 底层器件（Y 镜像后再 rot 180°）: local (+10, +10) -> mirrorY (+10, -10) -> rot 180° (-10, +10)
    # world = (1490, -1290) -> norm (490, 210) mil
    r1_2 = pads["R1.2"]
    assert r1_2["layer"] == "bottom"
    assert abs(r1_2["x"] - 490 * 0.0254) < 1e-3
    assert abs(r1_2["y"] - 210 * 0.0254) < 1e-3

    # 内电层走线必须隔离在 inner_15，不与底层 R1 焊盘冲突
    assert len(st.tracks) == 1
    assert st.tracks[0]["layer"] == "inner_15"

    geo = from_dict(to_geometry_dict(st))
    findings = registry.run(geo, load_config())
    track_findings = [f for f in findings if f.rule_id == "clearance_track"]
    assert track_findings == []


def test_rotated_45deg_pad_obb_no_false_positive() -> None:
    """45° 旋转窄长焊盘（如 LQFP-48）：走线落在 AABB 角内但真实 OBB 间距 > 0.25mm，不应误报。"""
    # 焊盘中心 (10, 10)，长 1.6mm × 宽 0.3mm，旋转 45°
    # 沿 45° 法向偏移 0.45mm（即 (-0.45/sqrt2, +0.45/sqrt2)）：真实边到边间距 = 0.45 - 0.15 - 0.075 = 0.225mm > 0.10mm
    # 若用 AABB（1.34×1.34mm），该点在 AABB 内部会误报负间距！
    offset = 0.45 / math.sqrt(2.0)
    data = {
        "board": {"width": 30.0, "height": 30.0, "layer_stack": ["L1", "L2"]},
        "pads": [
            {
                "id": "U1.1",
                "net": "NET_A",
                "x": 10.0,
                "y": 10.0,
                "w": 1.6,
                "h": 0.3,
                "shape": "rect",
                "rot": 45.0,
                "layer": "top",
                "is_smd": True,
                "paste": True,
            }
        ],
        "vias": [],
        "tracks": [
            {
                "id": "T1",
                "net": "NET_B",
                "width": 0.15,
                "pts": [[10.0 - offset, 10.0 + offset], [10.0 - offset - 1.0, 10.0 + offset - 1.0]],
                "layer": "top",
            }
        ],
        "silks": [],
        "nets": {"NET_A": 1, "NET_B": 1},
    }
    geo = from_dict(data)
    findings = [f for f in registry.run(geo, load_config()) if f.rule_id == "clearance_track"]
    assert findings == []


def test_rotated_45deg_pad_obb_catches_real_violation() -> None:
    """45° 旋转焊盘真实违规（法向净距 0.025mm < 0.10mm）仍必须精确检出。"""
    # 法向偏移 0.25mm -> 真实净距 = 0.25 - 0.15 - 0.075 = 0.025mm < 0.10mm
    offset = 0.25 / math.sqrt(2.0)
    data = {
        "board": {"width": 30.0, "height": 30.0, "layer_stack": ["L1", "L2"]},
        "pads": [
            {
                "id": "U1.1",
                "net": "NET_A",
                "x": 10.0,
                "y": 10.0,
                "w": 1.6,
                "h": 0.3,
                "shape": "rect",
                "rot": 45.0,
                "layer": "top",
                "is_smd": True,
                "paste": True,
            }
        ],
        "vias": [],
        "tracks": [
            {
                "id": "T1",
                "net": "NET_B",
                "width": 0.15,
                "pts": [[10.0 - offset, 10.0 + offset], [10.0 - offset + 0.5, 10.0 + offset + 0.5]],
                "layer": "top",
            }
        ],
        "silks": [],
        "nets": {"NET_A": 1, "NET_B": 1},
    }
    geo = from_dict(data)
    findings = [f for f in registry.run(geo, load_config()) if f.rule_id == "clearance_track"]
    assert len(findings) == 1
    assert abs(findings[0].measured - 0.025) < 0.01
