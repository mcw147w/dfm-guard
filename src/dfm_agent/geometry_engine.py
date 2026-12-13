"""精确几何引擎：矩形（可旋转）/ 圆 / 胶囊（obround、走线）/ 多边形。

规则层不再用 AABB 近似；AABB 只用于候选对剪枝。所有距离单位 mm。
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Iterable, Sequence, TypeAlias

from .models import Board, Pad, Point, Silkscreen, Track, Via

EPS = 1e-9


# ---------------------------------------------------------------------------
# 基元
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Rect:
    """中心 + 宽高 + 旋转角（度，逆时针）。"""

    cx: float
    cy: float
    w: float
    h: float
    rot: float = 0.0

    def corners(self) -> list[Point]:
        hw, hh = self.w / 2.0, self.h / 2.0
        local = [Point(-hw, -hh), Point(hw, -hh), Point(hw, hh), Point(-hw, hh)]
        return [self.to_world(p) for p in local]

    def to_local(self, p: Point) -> Point:
        dx, dy = p.x - self.cx, p.y - self.cy
        if not self.rot:
            return Point(dx, dy)
        a = math.radians(-self.rot)
        c, s = math.cos(a), math.sin(a)
        return Point(dx * c - dy * s, dx * s + dy * c)

    def to_world(self, p: Point) -> Point:
        if not self.rot:
            return Point(self.cx + p.x, self.cy + p.y)
        a = math.radians(self.rot)
        c, s = math.cos(a), math.sin(a)
        return Point(self.cx + p.x * c - p.y * s, self.cy + p.x * s + p.y * c)

    def contains(self, p: Point) -> bool:
        lp = self.to_local(p)
        return abs(lp.x) <= self.w / 2.0 + EPS and abs(lp.y) <= self.h / 2.0 + EPS

    def aabb(self) -> tuple[float, float, float, float]:
        if not self.rot:
            return (self.cx - self.w / 2, self.cy - self.h / 2,
                    self.cx + self.w / 2, self.cy + self.h / 2)
        xs = [p.x for p in self.corners()]
        ys = [p.y for p in self.corners()]
        return min(xs), min(ys), max(xs), max(ys)


@dataclass(frozen=True)
class Circle:
    cx: float
    cy: float
    r: float

    def aabb(self) -> tuple[float, float, float, float]:
        return self.cx - self.r, self.cy - self.r, self.cx + self.r, self.cy + self.r


@dataclass(frozen=True)
class Capsule:
    """线段 + 半径；obround 和走线都用它。"""

    p1: Point
    p2: Point
    r: float

    def aabb(self) -> tuple[float, float, float, float]:
        return (min(self.p1.x, self.p2.x) - self.r,
                min(self.p1.y, self.p2.y) - self.r,
                max(self.p1.x, self.p2.x) + self.r,
                max(self.p1.y, self.p2.y) + self.r)


@dataclass(frozen=True)
class Polygon:
    pts: tuple[Point, ...]

    def edges(self) -> list[tuple[Point, Point]]:
        n = len(self.pts)
        return [(self.pts[i], self.pts[(i + 1) % n]) for i in range(n)]

    def aabb(self) -> tuple[float, float, float, float]:
        xs = [p.x for p in self.pts]
        ys = [p.y for p in self.pts]
        return min(xs), min(ys), max(xs), max(ys)


Shape: TypeAlias = Rect | Circle | Capsule | Polygon


# ---------------------------------------------------------------------------
# 基础距离
# ---------------------------------------------------------------------------
def point_segment(p: Point, a: Point, b: Point) -> float:
    ax, ay = a.x, a.y
    bx, by = b.x, b.y
    dx, dy = bx - ax, by - ay
    if abs(dx) < EPS and abs(dy) < EPS:
        return p.dist(a)
    t = ((p.x - ax) * dx + (p.y - ay) * dy) / (dx * dx + dy * dy)
    t = max(0.0, min(1.0, t))
    return math.hypot(p.x - (ax + t * dx), p.y - (ay + t * dy))


def segment_segment(a: Point, b: Point, c: Point, d: Point) -> float:
    if _segments_intersect(a, b, c, d):
        return 0.0
    return min(
        point_segment(a, c, d),
        point_segment(b, c, d),
        point_segment(c, a, b),
        point_segment(d, a, b),
    )


def _cross(o: Point, a: Point, b: Point) -> float:
    return (a.x - o.x) * (b.y - o.y) - (a.y - o.y) * (b.x - o.x)


def _segments_intersect(a: Point, b: Point, c: Point, d: Point) -> bool:
    d1 = _cross(c, d, a)
    d2 = _cross(c, d, b)
    d3 = _cross(a, b, c)
    d4 = _cross(a, b, d)
    if ((d1 > EPS and d2 < -EPS) or (d1 < -EPS and d2 > EPS)) and \
       ((d3 > EPS and d4 < -EPS) or (d3 < -EPS and d4 > EPS)):
        return True
    # 共线/端点接触
    return (
        (abs(d1) <= EPS and _on_segment(c, d, a))
        or (abs(d2) <= EPS and _on_segment(c, d, b))
        or (abs(d3) <= EPS and _on_segment(a, b, c))
        or (abs(d4) <= EPS and _on_segment(a, b, d))
    )


def _on_segment(a: Point, b: Point, p: Point) -> bool:
    return (min(a.x, b.x) - EPS <= p.x <= max(a.x, b.x) + EPS
            and min(a.y, b.y) - EPS <= p.y <= max(a.y, b.y) + EPS)


def point_rect(p: Point, rect: Rect) -> float:
    lp = rect.to_local(p)
    dx = max(abs(lp.x) - rect.w / 2.0, 0.0)
    dy = max(abs(lp.y) - rect.h / 2.0, 0.0)
    return math.hypot(dx, dy)


def point_polygon(p: Point, poly: Polygon) -> float:
    if _point_in_polygon(p, poly):
        return 0.0
    return min(point_segment(p, a, b) for a, b in poly.edges())


def _point_in_polygon(p: Point, poly: Polygon) -> bool:
    inside = False
    pts = poly.pts
    n = len(pts)
    for i in range(n):
        a, b = pts[i], pts[(i + 1) % n]
        if point_segment(p, a, b) <= EPS:
            return True
        if (a.y > p.y) != (b.y > p.y):
            x = (b.x - a.x) * (p.y - a.y) / (b.y - a.y) + a.x
            if x > p.x:
                inside = not inside
    return inside


def segment_rect(a: Point, b: Point, rect: Rect) -> float:
    la, lb = rect.to_local(a), rect.to_local(b)
    hw, hh = rect.w / 2.0, rect.h / 2.0
    # 端点/线段在矩形内或与矩形相交
    for p in (la, lb):
        if abs(p.x) <= hw + EPS and abs(p.y) <= hh + EPS:
            return 0.0
    corners = [Point(-hw, -hh), Point(hw, -hh), Point(hw, hh), Point(-hw, hh)]
    edges = [(corners[i], corners[(i + 1) % 4]) for i in range(4)]
    if any(_segments_intersect(la, lb, c, d) for c, d in edges):
        return 0.0
    return min(segment_segment(la, lb, c, d) for c, d in edges)


def segment_polygon(a: Point, b: Point, poly: Polygon) -> float:
    if _point_in_polygon(a, poly) or _point_in_polygon(b, poly):
        return 0.0
    edges = poly.edges()
    if any(_segments_intersect(a, b, c, d) for c, d in edges):
        return 0.0
    return min(segment_segment(a, b, c, d) for c, d in edges)


def rect_rect(a: Rect, b: Rect) -> float:
    # 95%+ PCB 焊盘为 0°/90°/180°/270° 轴对齐矩形：解析 O(1) 精确欧氏距离，免去 64 次 point_segment
    ra = abs(a.rot) % 90.0
    rb = abs(b.rot) % 90.0
    if (ra < 1e-6 or abs(ra - 90.0) < 1e-6) and (rb < 1e-6 or abs(rb - 90.0) < 1e-6):
        aw, ah = (a.h, a.w) if (round(abs(a.rot) / 90.0) % 2 == 1) else (a.w, a.h)
        bw, bh = (b.h, b.w) if (round(abs(b.rot) / 90.0) % 2 == 1) else (b.w, b.h)
        dx = max(0.0, abs(a.cx - b.cx) - (aw + bw) * 0.5)
        dy = max(0.0, abs(a.cy - b.cy) - (ah + bh) * 0.5)
        return math.hypot(dx, dy)
    if _rect_overlap_sat(a, b):
        return 0.0
    ca, cb = a.corners(), b.corners()
    ea = [(ca[i], ca[(i + 1) % 4]) for i in range(4)]
    eb = [(cb[i], cb[(i + 1) % 4]) for i in range(4)]
    return min(segment_segment(p1, p2, q1, q2) for p1, p2 in ea for q1, q2 in eb)


def _rect_overlap_sat(a: Rect, b: Rect) -> bool:
    """分离轴定理：两个旋转矩形是否相交。"""
    axes: list[tuple[float, float]] = []
    for rect in (a, b):
        r = math.radians(rect.rot)
        c, s = math.cos(r), math.sin(r)
        axes.append((c, s))
        axes.append((-s, c))
    ca, cb = a.corners(), b.corners()
    for ax, ay in axes:
        pa = [p.x * ax + p.y * ay for p in ca]
        pb = [p.x * ax + p.y * ay for p in cb]
        if max(pa) < min(pb) - EPS or max(pb) < min(pa) - EPS:
            return False
    return True


def circle_rect(c: Circle, rect: Rect) -> float:
    return max(0.0, point_rect(Point(c.cx, c.cy), rect) - c.r)


def circle_polygon(c: Circle, poly: Polygon) -> float:
    if _point_in_polygon(Point(c.cx, c.cy), poly):
        return 0.0
    d = min(point_segment(Point(c.cx, c.cy), a, b) for a, b in poly.edges())
    return max(0.0, d - c.r)


def circle_segment(c: Circle, a: Point, b: Point) -> float:
    return max(0.0, point_segment(Point(c.cx, c.cy), a, b) - c.r)


def circle_circle(a: Circle, b: Circle) -> float:
    return max(0.0, math.hypot(a.cx - b.cx, a.cy - b.cy) - a.r - b.r)


def capsule_rect(cap: Capsule, rect: Rect) -> float:
    return max(0.0, segment_rect(cap.p1, cap.p2, rect) - cap.r)


def capsule_polygon(cap: Capsule, poly: Polygon) -> float:
    return max(0.0, segment_polygon(cap.p1, cap.p2, poly) - cap.r)


def capsule_capsule(a: Capsule, b: Capsule) -> float:
    return max(0.0, segment_segment(a.p1, a.p2, b.p1, b.p2) - a.r - b.r)


def capsule_circle(cap: Capsule, c: Circle) -> float:
    return max(0.0, point_segment(Point(c.cx, c.cy), cap.p1, cap.p2) - cap.r - c.r)


def polygon_polygon(a: Polygon, b: Polygon) -> float:
    if any(_point_in_polygon(p, b) for p in a.pts):
        return 0.0
    if any(_point_in_polygon(p, a) for p in b.pts):
        return 0.0
    ea, eb = a.edges(), b.edges()
    if any(_segments_intersect(p1, p2, q1, q2) for p1, p2 in ea for q1, q2 in eb):
        return 0.0
    return min(segment_segment(p1, p2, q1, q2) for p1, p2 in ea for q1, q2 in eb)


# ---------------------------------------------------------------------------
# 统一分发
# ---------------------------------------------------------------------------
def shape_distance(a: Shape, b: Shape) -> float:
    if isinstance(a, Rect) and isinstance(b, Rect):
        return rect_rect(a, b)
    if isinstance(a, Circle) and isinstance(b, Circle):
        return circle_circle(a, b)
    if isinstance(a, Capsule) and isinstance(b, Capsule):
        return capsule_capsule(a, b)
    if isinstance(a, Polygon) and isinstance(b, Polygon):
        return polygon_polygon(a, b)

    if isinstance(a, Rect) and isinstance(b, Circle):
        return circle_rect(b, a)
    if isinstance(a, Circle) and isinstance(b, Rect):
        return circle_rect(a, b)
    if isinstance(a, Rect) and isinstance(b, Capsule):
        return capsule_rect(b, a)
    if isinstance(a, Capsule) and isinstance(b, Rect):
        return capsule_rect(a, b)
    if isinstance(a, Circle) and isinstance(b, Capsule):
        return capsule_circle(b, a)
    if isinstance(a, Capsule) and isinstance(b, Circle):
        return capsule_circle(a, b)

    if isinstance(a, Polygon) and isinstance(b, Rect):
        return polygon_polygon(a, _rect_polygon(b))
    if isinstance(a, Rect) and isinstance(b, Polygon):
        return polygon_polygon(_rect_polygon(a), b)
    if isinstance(a, Polygon) and isinstance(b, Circle):
        return circle_polygon(b, a)
    if isinstance(a, Circle) and isinstance(b, Polygon):
        return circle_polygon(a, b)
    if isinstance(a, Polygon) and isinstance(b, Capsule):
        return capsule_polygon(b, a)
    if isinstance(a, Capsule) and isinstance(b, Polygon):
        return capsule_polygon(a, b)

    raise TypeError(f"未知形状组合: {type(a).__name__} / {type(b).__name__}")


def _rect_polygon(r: Rect) -> Polygon:
    return Polygon(tuple(r.corners()))


def shape_intersects(a: Shape, b: Shape) -> bool:
    return shape_distance(a, b) <= EPS


def shape_to_segment(shape: Shape, a: Point, b: Point) -> float:
    if isinstance(shape, Circle):
        return circle_segment(shape, a, b)
    if isinstance(shape, Rect):
        return segment_rect(a, b, shape)
    if isinstance(shape, Capsule):
        return max(0.0, segment_segment(shape.p1, shape.p2, a, b) - shape.r)
    if isinstance(shape, Polygon):
        return segment_polygon(a, b, shape)
    raise TypeError(type(shape))


def shape_aabb(shape: Shape) -> tuple[float, float, float, float]:
    return shape.aabb()


def aabb_distance(a: tuple[float, float, float, float],
                  b: tuple[float, float, float, float]) -> float:
    ax0, ay0, ax1, ay1 = a
    bx0, by0, bx1, by1 = b
    dx = max(0.0, max(bx0 - ax1, ax0 - bx1))
    dy = max(0.0, max(by0 - ay1, ay0 - by1))
    return math.hypot(dx, dy)


# ---------------------------------------------------------------------------
# 从模型构造形状
# ---------------------------------------------------------------------------
def pad_shape(pad: Pad) -> Shape:
    """按焊盘 shape 字段构造精确形状。"""
    shape = (pad.shape or "rect").lower()
    if shape == "circle":
        return Circle(pad.x, pad.y, pad.w / 2.0)
    if shape in ("obround", "oval", "capsule"):
        if pad.w >= pad.h:
            half = (pad.w - pad.h) / 2.0
            p1, p2 = Point(pad.x - half, pad.y), Point(pad.x + half, pad.y)
        else:
            half = (pad.h - pad.w) / 2.0
            p1, p2 = Point(pad.x, pad.y - half), Point(pad.x, pad.y + half)
        if pad.rot:
            a = math.radians(pad.rot)
            c, s = math.cos(a), math.sin(a)

            def rot(p: Point) -> Point:
                dx, dy = p.x - pad.x, p.y - pad.y
                return Point(pad.x + dx * c - dy * s, pad.y + dx * s + dy * c)

            p1, p2 = rot(p1), rot(p2)
        return Capsule(p1, p2, min(pad.w, pad.h) / 2.0)
    if shape == "polygon":
        pts = getattr(pad, "points", None)
        if pts and len(pts) >= 3:
            return Polygon(tuple(pts))
        # 没有顶点时退回矩形，不静默丢检查
        return Rect(pad.x, pad.y, pad.w, pad.h, pad.rot)
    return Rect(pad.x, pad.y, pad.w, pad.h, pad.rot)


def pad_mask_shape(pad: Pad, expansion: float) -> Shape:
    """阻焊开窗形状：按单边 expansion 外扩。"""
    base = pad_shape(pad)
    if isinstance(base, Rect):
        return Rect(base.cx, base.cy, base.w + 2 * expansion, base.h + 2 * expansion, base.rot)
    if isinstance(base, Circle):
        return Circle(base.cx, base.cy, base.r + expansion)
    if isinstance(base, Capsule):
        return Capsule(base.p1, base.p2, base.r + expansion)
    # 多边形：1:1 开窗（expansion==0）直接保留精确多边形，避免凹口误报连锡
    if abs(expansion) <= 1e-12:
        return base
    x0, y0, x1, y1 = base.aabb()
    return Rect((x0 + x1) / 2, (y0 + y1) / 2,
                (x1 - x0) + 2 * expansion, (y1 - y0) + 2 * expansion)


def via_pad_shape(via: Via) -> Circle:
    return Circle(via.x, via.y, via.pad / 2.0)


def pad_hole_shape(pad: Pad) -> Shape | None:
    """插件圆孔或长槽孔（Slot/Oval）的精确几何表示；无钻孔返回 None。"""
    hd = getattr(pad, "hole_diameter", None)
    if hd is None or hd <= 0:
        return None
    r = hd / 2.0
    hl = getattr(pad, "hole_length", None)
    if hl is not None and hl > hd + 1e-6:
        half_span = (hl - hd) / 2.0
        hole_ang = float(getattr(pad, "hole_angle", 0.0) or 0.0)
        if abs(hole_ang) < 1e-9 and pad.h > pad.w + 1e-6:
            hole_ang = 90.0
        rad = math.radians(pad.rot + hole_ang)
        dx = half_span * math.cos(rad)
        dy = half_span * math.sin(rad)
        return Capsule(Point(pad.x - dx, pad.y - dy), Point(pad.x + dx, pad.y + dy), r)
    return Circle(pad.x, pad.y, r)


def via_drill_shape(via: Via) -> Circle:
    return Circle(via.x, via.y, via.drill / 2.0)


def track_shapes(track: Track) -> list[Capsule]:
    """折线拆成逐段胶囊；单点走线退化成圆。"""
    pts = track.pts
    if not pts:
        return []
    if len(pts) == 1:
        return [Capsule(pts[0], pts[0], track.width / 2.0)]
    return [Capsule(pts[i], pts[i + 1], track.width / 2.0)
            for i in range(len(pts) - 1)]


def silk_shapes(silk: Silkscreen) -> list[Shape]:
    """丝印：有折线用胶囊，否则用矩形。"""
    pts = getattr(silk, "pts", None)
    if pts:
        if len(pts) == 1:
            r = max(getattr(silk, "stroke", 0.20), 0.01) / 2.0
            return [Capsule(pts[0], pts[0], r)]
        r = max(getattr(silk, "stroke", 0.20), 0.01) / 2.0
        return [Capsule(pts[i], pts[i + 1], r) for i in range(len(pts) - 1)]
    return [Rect(silk.x + silk.w / 2.0, silk.y + silk.h / 2.0, silk.w, silk.h)]


# ---------------------------------------------------------------------------
# 板边（支持矩形与任意非矩形多边形 outline，防凹槽/圆角外侧漏报）
# ---------------------------------------------------------------------------
def _board_polygon(board: Board) -> list[Point]:
    pts = list(board.outline) if getattr(board, "outline", None) else []
    if len(pts) >= 2 and pts[0].dist(pts[-1]) < 1e-9:
        pts = pts[:-1]
    if len(pts) >= 3:
        return pts
    return [
        Point(0.0, 0.0),
        Point(board.width, 0.0),
        Point(board.width, board.height),
        Point(0.0, board.height),
    ]


def point_in_polygon(p: Point, poly: Sequence[Point]) -> bool:
    """标准射线法判定点是否在简单多边形内部（含边上）。"""
    n = len(poly)
    if n < 3:
        return False
    inside = False
    for i in range(n):
        a = poly[i]
        b = poly[(i + 1) % n]
        # 点恰好在边上视为在内部（距离为 0 由距边计算捕获）
        if point_segment(p, a, b) <= EPS:
            return True
        if ((a.y > p.y) != (b.y > p.y)):
            x_inter = a.x + (p.y - a.y) * (b.x - a.x) / (b.y - a.y)
            if p.x < x_inter:
                inside = not inside
    return inside


def _shape_probe_points(shape: Shape) -> list[Point]:
    """提取形状的代表点，用于判定形状是否落在板框多边形外部。"""
    if isinstance(shape, Circle):
        return [Point(shape.cx, shape.cy)]
    if isinstance(shape, Rect):
        return [Point(shape.cx, shape.cy)]
    if isinstance(shape, Capsule):
        return [shape.p1, shape.p2]
    if isinstance(shape, Polygon):
        return list(shape.pts)
    return []


def board_edges(board: Board) -> list[tuple[Point, Point]]:
    poly = _board_polygon(board)
    n = len(poly)
    return [(poly[i], poly[(i + 1) % n]) for i in range(n)]


def shape_to_board_edge(shape: Shape, board: Board) -> float:
    """形状到板框边线的最小距离；压到板边或落在板框/凹槽外部一律返回 0。"""
    # 矩形板框精确 O(1) 解析解：任一形状在 [0,W]×[0,H] 内的四边最近距离严格等于其紧凑 AABB 到四边距离
    if not board.outline and board.width > 0 and board.height > 0:
        x0, y0, x1, y1 = shape_aabb(shape)
        d = min(x0, board.width - x1, y0, board.height - y1)
        return 0.0 if d <= 0.0 else d
    poly = _board_polygon(board)
    edges = [(poly[i], poly[(i + 1) % len(poly)]) for i in range(len(poly))]
    # 若代表点落在多边形外部（如 L 形缺口凹槽或倒角/圆角切掉的角外侧），直接判 0 避免漏报
    for pt in _shape_probe_points(shape):
        if not point_in_polygon(pt, poly):
            return 0.0
    return min(shape_to_segment(shape, a, b) for a, b in edges)


# ---------------------------------------------------------------------------
# 候选对剪枝（按层分组后使用）
# ---------------------------------------------------------------------------
def candidate_pairs(
    items: Sequence[tuple[str, tuple[float, float, float, float]]],
    reach: float,
) -> Iterable[tuple[str, str]]:
    """返回 AABB 膨胀 reach 后可能相交的对象 ID 对。

    网格哈希，避免 5000 焊盘时的 O(n^2)。同一对只返回一次。
    """
    if not items:
        return []
    cell = max(reach * 2.0, 1.0)
    grid: dict[tuple[int, int], list[str]] = {}
    boxes = {key: box for key, box in items}

    def cells_of(box: tuple[float, float, float, float]) -> Iterable[tuple[int, int]]:
        x0, y0, x1, y1 = box
        ix0, iy0 = math.floor(x0 / cell), math.floor(y0 / cell)
        ix1, iy1 = math.floor(x1 / cell), math.floor(y1 / cell)
        for ix in range(ix0, ix1 + 1):
            for iy in range(iy0, iy1 + 1):
                yield ix, iy

    for key, box in items:
        x0, y0, x1, y1 = box
        expanded = (x0 - reach, y0 - reach, x1 + reach, y1 + reach)
        for c in cells_of(expanded):
            grid.setdefault(c, []).append(key)

    seen: set[tuple[str, str]] = set()
    for key, box in items:
        for c in cells_of(box):
            for other in grid.get(c, []):
                if other == key:
                    continue
                pair = (key, other) if key < other else (other, key)
                if pair in seen:
                    continue
                seen.add(pair)
                if aabb_distance(box, boxes[other]) <= reach + EPS:
                    yield pair
