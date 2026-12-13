"""参数化场景构建器注册表（同步产出 BoardIR 物理图元与精确 GroundTruth）。"""

from __future__ import annotations

import math
from typing import Callable, Dict, Tuple

from shapely.geometry import LineString, Point, Polygon, box
from shapely.ops import nearest_points

from core.ir import (
    BoardIR,
    PadPrimitive,
    PourPrimitive,
    TrackPrimitive,
    ViaPrimitive,
    exact_via_to_pour_distance,
    make_rounded_rect,
    place_at_exact_clearance,
)

BUILDER_REGISTRY: Dict[str, Callable[[BoardIR, Tuple[float, float], dict], None]] = {}


def register_builder(name: str):
    def decorator(fn):
        BUILDER_REGISTRY[name] = fn
        return fn
    return decorator


@register_builder("rotated_pad_pair")
def build_rotated_pad_pair(board: BoardIR, origin: Tuple[float, float], p: dict) -> None:
    """生成精确控制真实间距的旋转焊盘对，并验证 AABB 与真实距离的差异。"""
    ox, oy = origin
    w, h = float(p["pad_size_mm"][0]), float(p["pad_size_mm"][1])
    r = float(p.get("corner_radius_mm", 0.0))
    layer = p.get("layer", "TOP")
    target_gap = float(p["target_gap_mm"])
    threshold = float(p["threshold_mm"])
    ang_a = float(p.get("angle_a_deg", 45.0))
    ang_b = float(p.get("angle_b_deg", 45.0))

    poly_a = make_rounded_rect(ox, oy, w, h, r, ang_a, quad_segs=64)
    poly_b_init = make_rounded_rect(ox, oy, w, h, r, ang_b, quad_segs=64)
    poly_b, (dx, dy) = place_at_exact_clearance(
        poly_a, poly_b_init, direction_deg=float(p.get("layout_dir_deg", 0.0)), target_gap_mm=target_gap
    )

    net_a = board.next_id("NET")
    net_b = net_a if p.get("same_net", False) else board.next_id("NET")
    mask_exp = float(p.get("mask_expansion_mm", 0.05))
    pad_shape_name = "polygon" if r > 1e-6 else "rect"

    for poly, ang, net, ctr in [
        (poly_a, ang_a, net_a, (ox, oy)),
        (poly_b, ang_b, net_b, (ox + dx, oy + dy)),
    ]:
        board.pads.append(
            PadPrimitive(
                id=board.next_id("PAD"),
                layer=layer,
                net_id=net,
                poly=poly,
                center=ctr,
                w_mm=w,
                h_mm=h,
                shape=pad_shape_name,
                corner_radius_mm=r,
                angle_deg=ang,
                mask_poly=poly.buffer(mask_exp, quad_segs=16),
                paste_polys=[poly],
            )
        )

    actual_gap = poly_a.distance(poly_b)
    pt_a, pt_b = nearest_points(poly_a, poly_b)
    mid_xy = [round((pt_a.x + pt_b.x) / 2.0, 4), round((pt_a.y + pt_b.y) / 2.0, 4)]

    if (not p.get("same_net", False)) and actual_gap < threshold - 1e-4:
        board.gt.expected_violations.append({
            "gt_id": board.next_id("GT"),
            "rule_id": p["rule_id"],
            "dfm_rule_id": p.get("dfm_rule_id", "clearance_pad_pad"),
            "severity": p.get("severity", "ERROR"),
            "layer": layer,
            "location_mm": mid_xy,
            "match_radius_mm": 0.80,
            "measured_mm": round(actual_gap, 5),
            "measured_tol_mm": 0.015,
            "tags": ["rotated_pad", "exact_geometry"],
        })
    else:
        minx, miny, maxx, maxy = poly_a.union(poly_b).bounds
        board.gt.forbidden_false_positives.append({
            "rule_id": p["rule_id"],
            "dfm_rule_id": p.get("dfm_rule_id", "clearance_pad_pad"),
            "layer": layer,
            "region_bbox_mm": [
                round(minx - 0.5, 3), round(miny - 0.5, 3),
                round(maxx + 0.5, 3), round(maxy + 0.5, 3),
            ],
            "reason": f"合规或同网旋转焊盘，真实间距 {actual_gap:.4f} mm",
        })


@register_builder("copper_pour_via")
def build_copper_pour_via(board: BoardIR, origin: Tuple[float, float], p: dict) -> None:
    """生成带环形挖空（Hole）的大面积铺铜及位于挖空内的异网过孔（解析精确测距）。"""
    ox, oy = origin
    pw, ph = float(p["pour_size_mm"][0]), float(p["pour_size_mm"][1])
    cutout_r = float(p["cutout_radius_mm"])
    layer = p.get("layer", "TOP")

    outer = box(ox - pw / 2, oy - ph / 2, ox + pw / 2, oy + ph / 2)
    hole = Point(ox, oy).buffer(cutout_r, resolution=64)
    pour_poly = outer.difference(hole)

    pour_net = board.next_id("NET_GND")
    via_net = pour_net if p.get("same_net", False) else board.next_id("NET_SIG")
    board.pours.append(PourPrimitive(id=board.next_id("POUR"), layer=layer, net_id=pour_net, poly=pour_poly))
    via = ViaPrimitive(
        id=board.next_id("VIA"),
        net_id=via_net,
        center=(ox, oy),
        drill_mm=float(p["via_drill_mm"]),
        pad_mm=float(p["via_pad_mm"]),
    )
    board.vias.append(via)

    actual_gap = exact_via_to_pour_distance(via, pour_poly)
    threshold = float(p["threshold_mm"])

    if (not p.get("same_net", False)) and actual_gap < threshold - 1e-4:
        board.gt.expected_violations.append({
            "gt_id": board.next_id("GT"),
            "rule_id": p["rule_id"],
            "dfm_rule_id": p.get("dfm_rule_id", "clearance_pad_pad"),
            "severity": "ERROR",
            "layer": layer,
            "location_mm": [ox, oy],
            "match_radius_mm": 0.60,
            "measured_mm": round(actual_gap, 5),
            "measured_tol_mm": 0.015,
            "tags": ["copper_pour_cutout", "via_in_cutout"],
        })
    else:
        board.gt.forbidden_false_positives.append({
            "rule_id": p["rule_id"],
            "dfm_rule_id": p.get("dfm_rule_id", "clearance_pad_pad"),
            "layer": layer,
            "region_bbox_mm": [ox - 1.5, oy - 1.5, ox + 1.5, oy + 1.5],
            "reason": f"挖空铺铜与异网过孔间距 {actual_gap:.4f} mm 合规",
        })


@register_builder("copper_pour_pad")
def build_copper_pour_pad(board: BoardIR, origin: Tuple[float, float], p: dict) -> None:
    """生成带矩形挖空的大面积铺铜及位于挖空内的异网贴片焊盘（测试挖空壁到焊盘的间距）。"""
    ox, oy = origin
    pw, ph = float(p["pour_size_mm"][0]), float(p["pour_size_mm"][1])
    pad_w, pad_h = float(p["pad_size_mm"][0]), float(p["pad_size_mm"][1])
    cutout_gap = float(p["cutout_gap_mm"])
    layer = p.get("layer", "TOP")

    outer = box(ox - pw / 2, oy - ph / 2, ox + pw / 2, oy + ph / 2)
    hole = box(
        ox - pad_w / 2 - cutout_gap, oy - pad_h / 2 - cutout_gap,
        ox + pad_w / 2 + cutout_gap, oy + pad_h / 2 + cutout_gap,
    )
    pour_poly = outer.difference(hole)
    pad_poly = make_rounded_rect(ox, oy, pad_w, pad_h, 0.0, 0.0)

    pour_net = board.next_id("NET_GND")
    pad_net = board.next_id("NET_SIG")
    board.pours.append(PourPrimitive(id=board.next_id("POUR"), layer=layer, net_id=pour_net, poly=pour_poly))
    board.pads.append(
        PadPrimitive(
            id=board.next_id("PAD"),
            layer=layer,
            net_id=pad_net,
            poly=pad_poly,
            center=(ox, oy),
            w_mm=pad_w,
            h_mm=pad_h,
            shape="rect",
            mask_poly=pad_poly.buffer(0.05, quad_segs=16),
            paste_polys=[pad_poly],
        )
    )

    actual_gap = pour_poly.distance(pad_poly)
    threshold = float(p["threshold_mm"])
    if actual_gap < threshold - 1e-4:
        board.gt.expected_violations.append({
            "gt_id": board.next_id("GT"),
            "rule_id": p["rule_id"],
            "dfm_rule_id": p.get("dfm_rule_id", "clearance_pad_pad"),
            "severity": "ERROR",
            "layer": layer,
            "location_mm": [ox, oy],
            "match_radius_mm": 0.60,
            "measured_mm": round(actual_gap, 5),
            "measured_tol_mm": 0.015,
            "tags": ["copper_pour_cutout", "pad_in_cutout"],
        })
    else:
        board.gt.forbidden_false_positives.append({
            "rule_id": p["rule_id"],
            "dfm_rule_id": p.get("dfm_rule_id", "clearance_pad_pad"),
            "layer": layer,
            "region_bbox_mm": [ox - 2.0, oy - 2.0, ox + 2.0, oy + 2.0],
            "reason": f"挖空铺铜与异网焊盘间距 {actual_gap:.4f} mm 合规",
        })


@register_builder("castellated_array")
def build_castellated_array(board: BoardIR, origin: Tuple[float, float], p: dict) -> None:
    """生成半孔阵列，或通过 isolated_trap=True 切换为“孤立越界孔”对抗用例。"""
    ox, oy = origin
    is_trap = bool(p.get("isolated_trap", False))
    count = 1 if is_trap else int(p.get("count", 5))
    pitch = float(p.get("pitch_mm", 2.0))
    drill_mm = float(p["drill_mm"])
    pad_mm = float(p["pad_mm"])
    axis = p.get("edge_axis", "X")

    pad_ids = []
    for i in range(count):
        cx = ox + (i * pitch if axis == "X" else 0.0)
        cy = oy + (i * pitch if axis == "Y" else 0.0)
        poly = Point(cx, cy).buffer(pad_mm / 2.0, resolution=32)
        pid = board.next_id("CAST")
        pad_ids.append(pid)
        board.pads.append(
            PadPrimitive(
                id=pid,
                layer="MULTI",
                net_id=board.next_id("NET_IO"),
                poly=poly,
                center=(cx, cy),
                w_mm=pad_mm,
                h_mm=pad_mm,
                shape="circle",
                drill_mm=drill_mm,
                is_plated=True,
                has_paste=False,
                mask_poly=poly.buffer(0.05, quad_segs=16),
            )
        )

    if is_trap:
        board.gt.expected_violations.append({
            "gt_id": board.next_id("GT"),
            "rule_id": "JLC-EDG-001",
            "dfm_rule_id": "board_edge_margin",
            "severity": "ERROR",
            "layer": "MULTI",
            "location_mm": [ox, oy],
            "match_radius_mm": 0.60,
            "measured_mm": 0.0,
            "tags": ["adversarial", "isolated_edge_pth"],
        })
    else:
        board.gt.expected_features.append({
            "feature_id": board.next_id("FEAT"),
            "kind": "CASTELLATED",
            "object_ids": pad_ids,
            "min_confidence": 0.85,
        })
        x1 = ox + ((count - 1) * pitch if axis == "X" else 0.0)
        y1 = oy + ((count - 1) * pitch if axis == "Y" else 0.0)
        board.gt.forbidden_false_positives.append({
            "rule_id": "JLC-EDG-001",
            "dfm_rule_id": "board_edge_margin",
            "layer": "MULTI",
            "region_bbox_mm": [min(ox, x1) - 1.0, min(oy, y1) - 1.0, max(ox, x1) + 1.0, max(oy, y1) + 1.0],
            "reason": "高置信度半孔阵列应豁免 board_edge_margin",
        })


@register_builder("fiducial_mark")
def build_fiducial_mark(board: BoardIR, origin: Tuple[float, float], p: dict) -> None:
    """生成 Mark 点，并可选择性地在禁布区内注入干扰铜皮作为对抗样例。"""
    ox, oy = origin
    layer = p.get("layer", "TOP")
    cu_d = float(p["copper_d_mm"])
    cu_r = cu_d / 2.0
    mask_r = float(p["mask_d_mm"]) / 2.0

    cu_poly = Point(ox, oy).buffer(cu_r, resolution=64)
    mask_poly = Point(ox, oy).buffer(mask_r, resolution=64)
    fid_id = board.next_id("FID")

    board.pads.append(
        PadPrimitive(
            id=fid_id,
            layer=layer,
            net_id=None,
            poly=cu_poly,
            center=(ox, oy),
            w_mm=cu_d,
            h_mm=cu_d,
            shape="circle",
            has_paste=False,
            mask_poly=mask_poly,
            paste_polys=[],
        )
    )
    board.gt.expected_features.append({
        "feature_id": board.next_id("FEAT"),
        "kind": "FIDUCIAL",
        "object_ids": [fid_id],
        "layer": layer,
        "center_mm": [ox, oy],
        "center_tol_mm": 0.10,
        "min_confidence": 0.85,
    })

    intruder_gap = p.get("intruder_clearance_mm")
    keepout_req = float(p.get("keepout_req_mm", 3.0))
    if intruder_gap is not None:
        x_start = ox + cu_r + float(intruder_gap)
        intruder = box(x_start, oy - 1.5, x_start + 3.0, oy + 1.5)
        board.pours.append(PourPrimitive(id=board.next_id("POUR_INTRUDE"), layer=layer, net_id="GND", poly=intruder))
        if float(intruder_gap) < keepout_req:
            board.gt.expected_violations.append({
                "gt_id": board.next_id("GT"),
                "rule_id": "JLC-SMT-002",
                "dfm_rule_id": "smt_fiducial_keepout",
                "severity": "ERROR",
                "layer": layer,
                "location_mm": [ox, oy],
                "match_radius_mm": 0.60,
                "measured_mm": round(float(intruder_gap), 4),
                "measured_tol_mm": 0.05,
                "tags": ["adversarial", "fiducial_keepout_violation"],
            })


@register_builder("gold_finger_array")
def build_gold_finger_array(board: BoardIR, origin: Tuple[float, float], p: dict) -> None:
    """生成带防呆缺口的分段金手指阵列（应识别 GOLD_FINGER 并豁免 board_edge_margin）。"""
    ox, oy = origin
    layer = p.get("layer", "TOP")
    left_n = int(p.get("left_count", 6))
    right_n = int(p.get("right_count", 6))
    pitch = float(p.get("pitch_mm", 1.0))
    notch_gap = float(p.get("notch_gap_mm", 3.5))
    fw = float(p.get("finger_w_mm", 0.6))
    fh = float(p.get("finger_h_mm", 4.0))

    ids = []
    for i in range(left_n):
        cx = ox + i * pitch
        poly = make_rounded_rect(cx, oy, fw, fh)
        pid = board.next_id("GF")
        ids.append(pid)
        board.pads.append(PadPrimitive(
            id=pid, layer=layer, net_id=board.next_id("NET_GF"), poly=poly,
            center=(cx, oy), w_mm=fw, h_mm=fh, shape="rect",
            mask_poly=poly.buffer(0.05, quad_segs=12), paste_polys=[],
        ))

    right_start = ox + (left_n - 1) * pitch + notch_gap
    for i in range(right_n):
        cx = right_start + i * pitch
        poly = make_rounded_rect(cx, oy, fw, fh)
        pid = board.next_id("GF")
        ids.append(pid)
        board.pads.append(PadPrimitive(
            id=pid, layer=layer, net_id=board.next_id("NET_GF"), poly=poly,
            center=(cx, oy), w_mm=fw, h_mm=fh, shape="rect",
            mask_poly=poly.buffer(0.05, quad_segs=12), paste_polys=[],
        ))

    board.gt.expected_features.append({
        "feature_id": board.next_id("FEAT"),
        "kind": "GOLD_FINGER",
        "object_ids": ids,
        "min_confidence": 0.85,
    })
    end_x = right_start + (right_n - 1) * pitch
    board.gt.forbidden_false_positives.append({
        "rule_id": "JLC-EDG-001",
        "dfm_rule_id": "board_edge_margin",
        "layer": layer,
        "region_bbox_mm": [ox - 1.0, oy - fh / 2 - 1.0, end_x + 1.0, oy + fh / 2 + 1.0],
        "reason": "带防呆缺口金手指应整体识别并豁免 board_edge_margin",
    })


@register_builder("diagonal_track_pair")
def build_diagonal_track_pair(board: BoardIR, origin: Tuple[float, float], p: dict) -> None:
    """生成 45° 平行异网走线对，精确控制真实胶囊边到边间距。"""
    ox, oy = origin
    layer = p.get("layer", "TOP")
    length = float(p.get("length_mm", 8.0))
    width = float(p.get("width_mm", 0.15))
    gap = float(p["target_gap_mm"])
    threshold = float(p["threshold_mm"])
    ang = math.radians(float(p.get("angle_deg", 45.0)))

    dx, dy = math.cos(ang) * length, math.sin(ang) * length
    nx, ny = -math.sin(ang), math.cos(ang)
    offset = width + gap

    pts_a = [(ox, oy), (ox + dx, oy + dy)]
    pts_b = [(ox + nx * offset, oy + ny * offset), (ox + dx + nx * offset, oy + dy + ny * offset)]

    net_a = board.next_id("NET_TRK")
    net_b = net_a if p.get("same_net", False) else board.next_id("NET_TRK")
    board.tracks.append(TrackPrimitive(id=board.next_id("TRK"), layer=layer, net_id=net_a, points=pts_a, width_mm=width))
    board.tracks.append(TrackPrimitive(id=board.next_id("TRK"), layer=layer, net_id=net_b, points=pts_b, width_mm=width))

    cap_a = LineString(pts_a).buffer(width / 2.0, resolution=32)
    cap_b = LineString(pts_b).buffer(width / 2.0, resolution=32)
    actual_gap = cap_a.distance(cap_b)
    mid_x = ox + dx * 0.5 + nx * offset * 0.5
    mid_y = oy + dy * 0.5 + ny * offset * 0.5

    if (not p.get("same_net", False)) and actual_gap < threshold - 1e-4:
        board.gt.expected_violations.append({
            "gt_id": board.next_id("GT"),
            "rule_id": p.get("rule_id", "JLC-CU-001"),
            "dfm_rule_id": "clearance_track",
            "severity": "ERROR",
            "layer": layer,
            "location_mm": [round(mid_x, 4), round(mid_y, 4)],
            "match_radius_mm": max(length * 0.6, 1.0),
            "measured_mm": round(actual_gap, 5),
            "measured_tol_mm": 0.015,
            "tags": ["diagonal_track", "exact_geometry"],
        })
    else:
        minx, miny, maxx, maxy = cap_a.union(cap_b).bounds
        board.gt.forbidden_false_positives.append({
            "rule_id": p.get("rule_id", "JLC-CU-001"),
            "dfm_rule_id": "clearance_track",
            "layer": layer,
            "region_bbox_mm": [round(minx - 0.5, 3), round(miny - 0.5, 3), round(maxx + 0.5, 3), round(maxy + 0.5, 3)],
            "reason": f"45° 走线真实间距 {actual_gap:.4f} mm 合规",
        })


@register_builder("rotated_pad_to_via")
def build_rotated_pad_to_via(board: BoardIR, origin: Tuple[float, float], p: dict) -> None:
    """生成 45° 旋转焊盘与异网过孔，精确控制焊盘边到过孔外径距离。"""
    ox, oy = origin
    layer = p.get("layer", "TOP")
    w, h = float(p["pad_size_mm"][0]), float(p["pad_size_mm"][1])
    ang = float(p.get("angle_deg", 45.0))
    via_drill = float(p.get("via_drill_mm", 0.30))
    via_pad = float(p.get("via_pad_mm", 0.50))
    target_gap = float(p["target_gap_mm"])
    threshold = float(p["threshold_mm"])

    pad_poly = make_rounded_rect(ox, oy, w, h, 0.0, ang, quad_segs=64)
    via_poly_init = Point(ox, oy).buffer(via_pad / 2.0, resolution=64)
    via_poly, (dx, dy) = place_at_exact_clearance(pad_poly, via_poly_init, direction_deg=0.0, target_gap_mm=target_gap)

    board.pads.append(PadPrimitive(
        id=board.next_id("PAD"), layer=layer, net_id=board.next_id("NET_P"),
        poly=pad_poly, center=(ox, oy), w_mm=w, h_mm=h, shape="rect", angle_deg=ang,
        mask_poly=pad_poly.buffer(0.05, quad_segs=16), paste_polys=[pad_poly],
    ))
    board.vias.append(ViaPrimitive(
        id=board.next_id("VIA"), net_id=board.next_id("NET_V"),
        center=(ox + dx, oy + dy), drill_mm=via_drill, pad_mm=via_pad,
    ))

    actual_gap = max(0.0, pad_poly.distance(Point(ox + dx, oy + dy)) - via_pad / 2.0)
    if actual_gap < threshold - 1e-4:
        board.gt.expected_violations.append({
            "gt_id": board.next_id("GT"),
            "rule_id": p.get("rule_id", "JLC-CU-003"),
            "dfm_rule_id": "via_to_pad",
            "severity": "ERROR",
            "layer": layer,
            "location_mm": [round(ox + dx * 0.5, 4), round(oy + dy * 0.5, 4)],
            "match_radius_mm": 1.2,
            "measured_mm": round(actual_gap, 5),
            "measured_tol_mm": 0.015,
            "tags": ["rotated_pad_to_via"],
        })
    else:
        minx, miny, maxx, maxy = pad_poly.union(via_poly).bounds
        board.gt.forbidden_false_positives.append({
            "rule_id": p.get("rule_id", "JLC-CU-003"),
            "dfm_rule_id": "via_to_pad",
            "layer": layer,
            "region_bbox_mm": [round(minx - 0.5, 3), round(miny - 0.5, 3), round(maxx + 0.5, 3), round(maxy + 0.5, 3)],
            "reason": f"旋转焊盘与异网过孔间距 {actual_gap:.4f} mm 合规",
        })


@register_builder("mouse_bite_with_alien_trace")
def build_mouse_bite_with_alien_trace(board: BoardIR, origin: Tuple[float, float], p: dict) -> None:
    """生成板边邮票孔簇 + 紧贴板边的异网走线（簇内豁免，簇外异网线必须检出）。"""
    ox, oy = origin
    count = int(p.get("count", 5))
    pitch = float(p.get("pitch_mm", 0.80))
    drill = float(p.get("drill_mm", 0.50))
    mb_ids = []
    for i in range(count):
        cx = ox + i * pitch
        poly = Point(cx, oy).buffer(drill / 2.0, resolution=32)
        pid = board.next_id("MB")
        mb_ids.append(pid)
        board.pads.append(PadPrimitive(
            id=pid, layer="MULTI", net_id=None, poly=poly, center=(cx, oy),
            w_mm=drill, h_mm=drill, shape="circle", drill_mm=drill,
            is_plated=False, has_paste=False,
        ))
    board.gt.expected_features.append({
        "feature_id": board.next_id("FEAT"),
        "kind": "MOUSE_BITE",
        "object_ids": mb_ids,
        "min_confidence": 0.85,
    })
    alien_y = float(p.get("alien_trace_y_mm", 0.12))
    alien_w = float(p.get("alien_trace_w_mm", 0.15))
    board.tracks.append(TrackPrimitive(
        id=board.next_id("ALIEN_TRK"), layer="TOP", net_id="NET_ALIEN",
        points=[(ox, alien_y), (ox + (count - 1) * pitch, alien_y)],
        width_mm=alien_w,
    ))
    board.gt.expected_violations.append({
        "gt_id": board.next_id("GT"),
        "rule_id": "JLC-EDG-001",
        "dfm_rule_id": "board_edge_margin",
        "severity": "ERROR",
        "layer": "TOP",
        "location_mm": [ox, alien_y],
        "match_radius_mm": 1.0,
        "measured_mm": round(max(0.0, alien_y - alien_w / 2.0), 4),
        "tags": ["adversarial", "mouse_bite_alien_trace"],
    })


@register_builder("drill_to_copper_layer_pair")
def build_drill_to_copper_layer_pair(board: BoardIR, origin: Tuple[float, float], p: dict) -> None:
    """生成过孔与指定图层（TOP 外层 / INNER1 内层）异网走线，精确控制钻孔壁到走线边缘净距。"""
    ox, oy = origin
    layer = str(p.get("layer", "INNER1"))
    via_drill = float(p.get("via_drill_mm", 0.30))
    via_pad = float(p.get("via_pad_mm", 0.50))
    track_w = float(p.get("track_width_mm", 0.20))
    track_len = float(p.get("track_length_mm", 4.0))
    target_gap = float(p["target_gap_mm"])
    threshold = float(p["threshold_mm"])

    via_net = board.next_id("NET_GND")
    tr_net = board.next_id("NET_SIG")
    via = ViaPrimitive(
        id=board.next_id("VIA"),
        net_id=via_net,
        center=(ox, oy),
        drill_mm=via_drill,
        pad_mm=via_pad,
    )
    board.vias.append(via)

    tx = ox + via_drill * 0.5 + track_w * 0.5 + target_gap
    tr = TrackPrimitive(
        id=board.next_id("TRK"),
        layer=layer,
        net_id=tr_net,
        points=[(round(tx, 6), round(oy - track_len * 0.5, 6)), (round(tx, 6), round(oy + track_len * 0.5, 6))],
        width_mm=track_w,
    )
    board.tracks.append(tr)

    if target_gap < threshold - 1e-4:
        board.gt.expected_violations.append({
            "gt_id": board.next_id("GT"),
            "rule_id": p.get("rule_id", "JLC-DRL-001"),
            "dfm_rule_id": "drill_to_copper",
            "severity": "ERROR",
            "layer": layer,
            "location_mm": [round(ox, 4), round(oy, 4)],
            "match_radius_mm": 0.60,
            "measured_mm": round(target_gap, 5),
            "measured_tol_mm": 0.015,
            "tags": ["drill_to_copper", layer.lower()],
        })
    else:
        board.gt.forbidden_false_positives.append({
            "rule_id": p.get("rule_id", "JLC-DRL-001"),
            "dfm_rule_id": "drill_to_copper",
            "layer": layer,
            "region_bbox_mm": [round(ox - 1.5, 3), round(oy - 2.5, 3), round(tx + 1.5, 3), round(oy + 2.5, 3)],
            "reason": f"{layer} 层钻孔壁到走线净距 {target_gap:.4f} mm >= 阈值 {threshold:.3f} mm",
        })


@register_builder("pofv_pth_pair")
def build_pofv_pth_pair(board: BoardIR, origin: Tuple[float, float], p: dict) -> None:
    """生成 SMD 盘中孔（POFV）与邻近插件孔/安装孔，精确控制孔边净距（嘉立创 > 1.0 mm 规范）。"""
    ox, oy = origin
    via_drill = float(p.get("via_drill_mm", 0.30))
    via_pad = float(p.get("via_pad_mm", 0.50))
    smd_w = float(p.get("smd_size_mm", 1.0))
    pth_drill = float(p.get("pth_drill_mm", 1.0))
    pth_pad = float(p.get("pth_pad_mm", 1.6))
    target_gap = float(p["target_gap_mm"])
    threshold = float(p.get("threshold_mm", 1.0))

    sig_net = board.next_id("NET_POFV")
    pth_net = board.next_id("NET_PTH")
    smd_poly = make_rounded_rect(ox, oy, smd_w, smd_w, 0.0, 0.0)
    board.pads.append(PadPrimitive(
        id=board.next_id("PAD_POFV"),
        layer="TOP",
        net_id=sig_net,
        poly=smd_poly,
        center=(ox, oy),
        w_mm=smd_w,
        h_mm=smd_w,
        shape="rect",
        has_paste=True,
        mask_poly=smd_poly.buffer(0.05, quad_segs=16),
        paste_polys=[smd_poly],
    ))
    board.vias.append(ViaPrimitive(
        id=board.next_id("VIA_POFV"),
        net_id=sig_net,
        center=(ox, oy),
        drill_mm=via_drill,
        pad_mm=via_pad,
    ))

    px = ox + via_drill * 0.5 + pth_drill * 0.5 + target_gap
    pth_poly = Point(px, oy).buffer(pth_pad * 0.5, resolution=32)
    board.pads.append(PadPrimitive(
        id=board.next_id("PTH_MNT"),
        layer="MULTI",
        net_id=pth_net,
        poly=pth_poly,
        center=(round(px, 6), oy),
        w_mm=pth_pad,
        h_mm=pth_pad,
        shape="circle",
        drill_mm=pth_drill,
        is_plated=True,
        has_paste=False,
        mask_poly=pth_poly.buffer(0.05, quad_segs=16),
    ))

    if target_gap <= threshold + 1e-4:
        board.gt.expected_violations.append({
            "gt_id": board.next_id("GT"),
            "rule_id": "JLC-POFV-002",
            "dfm_rule_id": "smt_pofv_to_pth",
            "severity": "ERROR",
            "layer": "TOP",
            "location_mm": [round(ox, 4), round(oy, 4)],
            "match_radius_mm": 0.60,
            "measured_mm": round(target_gap, 5),
            "measured_tol_mm": 0.02,
            "tags": ["pofv_to_pth"],
        })
    else:
        board.gt.forbidden_false_positives.append({
            "rule_id": "JLC-POFV-002",
            "dfm_rule_id": "smt_pofv_to_pth",
            "layer": "TOP",
            "region_bbox_mm": [round(ox - 1.5, 3), round(oy - 1.5, 3), round(px + 1.5, 3), round(oy + 1.5, 3)],
            "reason": f"盘中孔距插件孔 {target_gap:.3f} mm > {threshold:.2f} mm 合规",
        })


@register_builder("fiducial_edge_trap")
def build_fiducial_edge_trap(board: BoardIR, origin: Tuple[float, float], p: dict) -> None:
    """生成距板边 < 3.85mm 或合规的 Mark 点（验证 SMT 整板 Mark 距板边门禁）。"""
    ox, oy = origin
    copper_d = float(p.get("copper_d_mm", 1.0))
    layer = str(p.get("layer", "TOP"))
    req_edge = float(p.get("edge_req_mm", 3.85))
    poly = Point(ox, oy).buffer(copper_d * 0.5, resolution=32)
    fid_id = board.next_id("FID")
    board.pads.append(PadPrimitive(
        id=fid_id,
        layer=layer,
        net_id=None,
        poly=poly,
        center=(ox, oy),
        w_mm=copper_d,
        h_mm=copper_d,
        shape="circle",
        has_paste=False,
        mask_poly=Point(ox, oy).buffer(copper_d, resolution=32),
    ))
    board.gt.expected_features.append({
        "kind": "FIDUCIAL",
        "object_ids": [fid_id],
        "center_mm": [round(ox, 4), round(oy, 4)],
        "min_confidence": 0.85,
    })
    edge_d = min(ox, board.width_mm - ox, oy, board.height_mm - oy)
    if edge_d < req_edge - 1e-4:
        board.gt.expected_violations.append({
            "gt_id": board.next_id("GT"),
            "rule_id": "JLC-SMT-003",
            "dfm_rule_id": "smt_fiducial_edge",
            "severity": "ERROR",
            "layer": layer,
            "location_mm": [round(ox, 4), round(oy, 4)],
            "match_radius_mm": 0.60,
            "measured_mm": round(edge_d, 5),
            "measured_tol_mm": 0.02,
            "tags": ["fiducial_edge"],
        })
    else:
        board.gt.forbidden_false_positives.append({
            "rule_id": "JLC-SMT-003",
            "dfm_rule_id": "smt_fiducial_edge",
            "layer": layer,
            "region_bbox_mm": [round(ox - 1.5, 3), round(oy - 1.5, 3), round(ox + 1.5, 3), round(oy + 1.5, 3)],
            "reason": f"Mark 点距板边 {edge_d:.2f} mm >= {req_edge:.2f} mm 合规",
        })


@register_builder("castellated_spec_case")
def build_castellated_spec_case(board: BoardIR, origin: Tuple[float, float], p: dict) -> None:
    """生成半孔专项测试：支持 <0.50mm 小孔径陷阱、距非半孔异网铜 <1.0mm 陷阱与合规半孔。"""
    ox, oy = origin
    count = int(p.get("count", 4))
    pitch = float(p.get("pitch_mm", 2.0))
    drill_mm = float(p.get("drill_mm", 0.60))
    pad_mm = float(p.get("pad_mm", 1.10))
    axis = str(p.get("edge_axis", "X"))
    near_gap = p.get("near_copper_gap_mm")

    pad_ids = []
    centers = []
    for i in range(count):
        cx = ox + (i * pitch if axis == "X" else 0.0)
        cy = oy + (i * pitch if axis == "Y" else 0.0)
        centers.append((cx, cy))
        poly = Point(cx, cy).buffer(pad_mm * 0.5, resolution=32)
        pid = board.next_id("CAST")
        pad_ids.append(pid)
        board.pads.append(PadPrimitive(
            id=pid,
            layer="MULTI",
            net_id=board.next_id("NET_IO"),
            poly=poly,
            center=(cx, cy),
            w_mm=pad_mm,
            h_mm=pad_mm,
            shape="circle",
            drill_mm=drill_mm,
            is_plated=True,
            has_paste=False,
            mask_poly=poly.buffer(0.05, quad_segs=16),
        ))
        if drill_mm < 0.50 - 1e-4:
            board.gt.expected_violations.append({
                "gt_id": board.next_id("GT"),
                "rule_id": "JLC-CAST-001",
                "dfm_rule_id": "board_edge_margin",
                "severity": "ERROR",
                "layer": "MULTI",
                "location_mm": [round(cx, 4), round(cy, 4)],
                "match_radius_mm": 0.60,
                "measured_mm": round(drill_mm, 5),
                "measured_tol_mm": 0.015,
                "tags": ["castellated_drill"],
            })

    board.gt.expected_features.append({
        "kind": "CASTELLATED",
        "object_ids": pad_ids,
        "center_mm": [round(sum(c[0] for c in centers) / count, 4), round(sum(c[1] for c in centers) / count, 4)],
        "min_confidence": 0.85,
    })

    if near_gap is not None:
        ng = float(near_gap)
        intr_w = 0.8
        # 向板内侧放置邻近异网焊盘
        inward_y = oy - (pad_mm * 0.5 + intr_w * 0.5 + ng) if oy > board.height_mm * 0.5 else oy + (pad_mm * 0.5 + intr_w * 0.5 + ng)
        ipoly = make_rounded_rect(ox, inward_y, intr_w, intr_w, 0.0, 0.0)
        board.pads.append(PadPrimitive(
            id=board.next_id("PAD_NEAR"),
            layer="TOP",
            net_id=board.next_id("NET_OTHER"),
            poly=ipoly,
            center=(ox, round(inward_y, 6)),
            w_mm=intr_w,
            h_mm=intr_w,
            shape="rect",
            has_paste=True,
            mask_poly=ipoly.buffer(0.05, quad_segs=16),
            paste_polys=[ipoly],
        ))
        if ng < 1.0 - 1e-4:
            board.gt.expected_violations.append({
                "gt_id": board.next_id("GT"),
                "rule_id": "JLC-CAST-002",
                "dfm_rule_id": "board_edge_margin",
                "severity": "ERROR",
                "layer": "MULTI",
                "location_mm": [round(ox, 4), round(oy, 4)],
                "match_radius_mm": 0.60,
                "measured_mm": round(ng, 5),
                "measured_tol_mm": 0.02,
                "tags": ["castellated_copper_clearance"],
            })
