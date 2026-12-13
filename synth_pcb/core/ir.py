"""统一板级 IR 与精确几何求解算子（Single Source of Truth）。"""

from __future__ import annotations

from dataclasses import dataclass, field
import math
from typing import Any, Dict, List, Optional, Tuple

from shapely.affinity import rotate, translate
from shapely.geometry import LineString, Point, Polygon, box


@dataclass
class PadPrimitive:
    id: str
    layer: str                      # TOP | BOTTOM | MULTI
    net_id: Optional[str]
    poly: Polygon
    center: Tuple[float, float]
    w_mm: float = 0.0
    h_mm: float = 0.0
    shape: str = "rect"             # rect | circle | obround | polygon
    corner_radius_mm: float = 0.0
    angle_deg: float = 0.0
    drill_mm: float = 0.0
    is_plated: bool = True
    component_ref: Optional[str] = None
    has_paste: bool = True
    mask_poly: Optional[Polygon] = None
    paste_polys: List[Polygon] = field(default_factory=list)


@dataclass
class ViaPrimitive:
    id: str
    net_id: Optional[str]
    center: Tuple[float, float]
    drill_mm: float
    pad_mm: float


@dataclass
class PourPrimitive:
    id: str
    layer: str
    net_id: Optional[str]
    poly: Polygon                   # 支持带内孔洞（interiors）的复杂多边形


@dataclass
class TrackPrimitive:
    id: str
    layer: str
    net_id: Optional[str]
    points: List[Tuple[float, float]]
    width_mm: float


@dataclass
class GroundTruth:
    expected_features: List[Dict[str, Any]] = field(default_factory=list)
    expected_violations: List[Dict[str, Any]] = field(default_factory=list)
    forbidden_false_positives: List[Dict[str, Any]] = field(default_factory=list)


@dataclass
class BoardIR:
    case_id: str
    profile: str
    width_mm: float
    height_mm: float
    layers: int
    outline: Polygon
    cutouts: List[Polygon] = field(default_factory=list)
    pads: List[PadPrimitive] = field(default_factory=list)
    vias: List[ViaPrimitive] = field(default_factory=list)
    pours: List[PourPrimitive] = field(default_factory=list)
    tracks: List[TrackPrimitive] = field(default_factory=list)
    is_panel: bool = False
    vcut_enabled: bool = False
    vcut_lines: List[List[Any]] = field(default_factory=list)
    gt: GroundTruth = field(default_factory=GroundTruth)
    _uid_counter: int = 0

    def next_id(self, prefix: str) -> str:
        self._uid_counter += 1
        return f"{prefix}_{self._uid_counter:04d}"


def make_rounded_rect(
    cx: float,
    cy: float,
    w: float,
    h: float,
    radius: float = 0.0,
    angle_deg: float = 0.0,
    quad_segs: int = 64,
) -> Polygon:
    """构造精确的旋转矩形或圆角矩形焊盘多边形（默认 quad_segs=64 对齐 ±0.005mm 边界扫描）。"""
    r = min(max(radius, 0.0), min(w, h) / 2.0 - 1e-6)
    if r > 0:
        inner = box(cx - w / 2 + r, cy - h / 2 + r, cx + w / 2 - r, cy + h / 2 - r)
        poly = inner.buffer(r, quad_segs=quad_segs)
    else:
        poly = box(cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2)
    if abs(angle_deg) > 1e-9:
        poly = rotate(poly, angle_deg, origin=(cx, cy))
    return poly


def place_at_exact_clearance(
    fixed_poly: Polygon,
    moving_poly: Polygon,
    direction_deg: float,
    target_gap_mm: float,
    tol_mm: float = 1e-6,
) -> Tuple[Polygon, Tuple[float, float]]:
    """沿指定方向平移 moving_poly，使其与 fixed_poly 的精确欧氏距离等于 target_gap_mm。"""
    rad = math.radians(direction_deg)
    ux, uy = math.cos(rad), math.sin(rad)

    lo, hi = 0.0, 1.0
    while fixed_poly.distance(translate(moving_poly, hi * ux, hi * uy)) < target_gap_mm:
        hi *= 2.0

    for _ in range(56):
        mid = (lo + hi) / 2.0
        cand = translate(moving_poly, mid * ux, mid * uy)
        dist = fixed_poly.distance(cand)
        if abs(dist - target_gap_mm) <= tol_mm:
            return cand, (mid * ux, mid * uy)
        if dist < target_gap_mm:
            lo = mid
        else:
            hi = mid

    final_shift = (lo + hi) / 2.0
    dx, dy = final_shift * ux, final_shift * uy
    return translate(moving_poly, dx, dy), (dx, dy)


def exact_via_to_pour_distance(via: ViaPrimitive, pour_poly: Polygon) -> float:
    """用圆心到铺铜多边形（含内孔边界）解析距离减去过孔焊盘半径，消除圆离散弦高误差。"""
    center_pt = Point(*via.center)
    if pour_poly.contains(center_pt):
        return 0.0
    return max(0.0, pour_poly.distance(center_pt) - via.pad_mm / 2.0)


def zone_primitives_envelope(
    board: BoardIR,
    pad_start: int,
    via_start: int,
    pour_start: int,
    track_start: int,
) -> Optional[Polygon]:
    """返回本次 zone 新增图元的联合几何包络（用于 Zone Guard 防串扰自检）。"""
    from shapely.ops import unary_union

    geoms = []
    for p in board.pads[pad_start:]:
        geoms.append(p.poly)
    for v in board.vias[via_start:]:
        geoms.append(Point(*v.center).buffer(v.pad_mm / 2.0, resolution=32))
    for pr in board.pours[pour_start:]:
        geoms.append(pr.poly)
    for tr in board.tracks[track_start:]:
        if len(tr.points) >= 2:
            geoms.append(LineString(tr.points).buffer(tr.width_mm / 2.0, resolution=16))
    if not geoms:
        return None
    return unary_union(geoms)
