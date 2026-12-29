"""走线间距规则：走线-走线 / 走线-焊盘。

为什么必须有这条：
  `fixer.py` 的 WIDEN_TRACE 会把低于下限的走线加宽到 `min_trace_width_mm`。
  如果邻线很近，加宽后铜可能贴上——而在此之前没有任何规则能发现这点，
  复扫会报「已解决 + 零回归」，形成**假修复**。
  这条规则同时是修复安全性的验收依据：加宽后若造成新违例，复扫必须能抓到。
"""

from __future__ import annotations

import math

from typing import Any

from ..geometry_engine import (
    Capsule, Circle, Rect, Shape, pad_shape, shape_aabb, shape_distance, shape_to_segment, via_pad_shape,
)
from ..models import (
    Geometry,
    Point,
    Severity,
    Violation,
    copper_layer_key,
    is_copper_layer,
    is_through_pad,
    net_relation,
    pad_aabb,
    segment_to_aabb,
)
from .base import Rule, register
from ..net_classify import is_protected_trace


def _segment_gap(p1: Point, p2: Point, p3: Point, p4: Point) -> tuple[float, float, float]:
    """返回中心线段距离及最近点对的中点坐标，交叉时直接标出交点。"""
    d1x, d1y = p2.x - p1.x, p2.y - p1.y
    d2x, d2y = p4.x - p3.x, p4.y - p3.y
    denom = d1x * d2y - d1y * d2x
    if abs(denom) > 1e-12:
        t = ((p3.x - p1.x) * d2y - (p3.y - p1.y) * d2x) / denom
        u = ((p3.x - p1.x) * d1y - (p3.y - p1.y) * d1x) / denom
        if 0.0 <= t <= 1.0 and 0.0 <= u <= 1.0:
            return 0.0, p1.x + t * d1x, p1.y + t * d1y

    def pt_seg(px: float, py: float, a: Point, b: Point) -> tuple[float, float, float]:
        vx, vy = b.x - a.x, b.y - a.y
        wx, wy = px - a.x, py - a.y
        L2 = vx * vx + vy * vy
        t = 0.0 if L2 < 1e-18 else max(0.0, min(1.0, (wx * vx + wy * vy) / L2))
        cx, cy = a.x + t * vx, a.y + t * vy
        return math.hypot(px - cx, py - cy), (px + cx) * 0.5, (py + cy) * 0.5

    return min(
        pt_seg(p1.x, p1.y, p3, p4),
        pt_seg(p2.x, p2.y, p3, p4),
        pt_seg(p3.x, p3.y, p1, p2),
        pt_seg(p4.x, p4.y, p1, p2),
    )


def _track_gap(a, b) -> tuple[float, float, float]:
    """保留最危险的线段对，避免多段折线一律标到走线起点。"""
    best = (float("inf"), 0.0, 0.0)
    # 用相邻段覆盖整条折线；单点折线退化成点
    def segs(t):
        if len(t.pts) == 1:
            return [(t.pts[0], t.pts[0])]
        return [(t.pts[i], t.pts[i + 1]) for i in range(len(t.pts) - 1)]

    other = segs(b)
    for p1, p2 in segs(a):
        for p3, p4 in other:
            best = min(best, _segment_gap(p1, p2, p3, p4))
            if best[0] == 0.0:
                return best
    return best


_CLEARANCE_EPS = 1e-4


def _segment_to_pad_distance(p1: Point, p2: Point, pad: Any, aabb: tuple[float, float, float, float], pshape: Any = None) -> float:
    """线段到焊盘的精确解析距离（覆盖轴对齐/旋转矩形、圆形、跑道、多边形）。"""
    sh = pshape if pshape is not None else pad_shape(pad)
    return shape_to_segment(sh, p1, p2)


def _point_to_pad_distance(pt: Point, pad: Any, aabb: tuple[float, float, float, float], pshape: Any = None) -> float:
    sh = pshape if pshape is not None else pad_shape(pad)
    return shape_distance(sh, Circle(pt.x, pt.y, 0.0))


def _pad_focus(a: Point, b: Point, pad: Any, shape: Shape, distance: float) -> Point:
    """在已确定最小间距的线段上取热点。仅用于定位，不重判间距。"""
    dx, dy = b.x - a.x, b.y - a.y
    length2 = dx * dx + dy * dy
    if not length2:
        return a

    # 先试焊盘中心的投影，穿心时直接落在中心。矩形擦角时试四角投影。
    candidates = [Point(pad.x, pad.y)]
    if isinstance(shape, Rect):
        candidates.extend(shape.corners())
    elif isinstance(shape, Capsule):
        candidates.extend((shape.p1, shape.p2))
    for p in candidates:
        t = ((p.x - a.x) * dx + (p.y - a.y) * dy) / length2
        q = a if t <= 0 else b if t >= 1 else Point(a.x + t * dx, a.y + t * dy)
        if shape_distance(shape, Circle(q.x, q.y, 0.0)) <= distance + 1e-9:
            return q

    # 任意凹多边形也适用。保留仍含极小点的半段，不假设点距单峰。
    for _ in range(36):
        if a.dist(b) <= 1e-7:
            break
        mid = Point((a.x + b.x) / 2, (a.y + b.y) / 2)
        if shape_to_segment(shape, a, mid) <= distance + 1e-9:
            b = mid
        else:
            a = mid
    return Point((a.x + b.x) / 2, (a.y + b.y) / 2)


@register
class ClearanceTrack(Rule):
    id = "clearance_track"
    name = "走线间距"
    default_severity = Severity.MORTAL
    basis = "嘉立创官方工艺：异网走线到走线 / 走线到焊盘最小间距 0.10 mm（多层 0.09 mm）"

    def format_basis(self, cfg: dict[str, Any] | None = None) -> str:
        if not cfg:
            return self.basis
        t2t = float(cfg["min_track_to_track_mm"])
        t2p = float(cfg["min_track_to_pad_mm"])
        return f"嘉立创官方工艺：异网线-线 ≥{t2t:.2f} mm，线-盘 ≥{t2p:.2f} mm"
    description = (
        "异网走线之间的铜间距不足时判违例；同时检查走线到异网焊盘。"
        "这条规则是 WIDEN_TRACE 修复的安全网：加宽后若撞线，复扫必须能发现。"
    )

    def check(self, geo: Geometry, cfg: dict[str, Any]) -> list[Violation]:
        limit_t2t = float(cfg.get("min_track_to_track_mm", 0.10))
        limit_t2p = float(cfg.get("min_track_to_pad_mm", 0.10))
        out: list[Violation] = []

        if not geo.tracks:
            return out

        min_width = float(cfg.get("min_trace_width_mm", 0.10))

        def can_narrow(track, gap, limit):
            return (not is_protected_trace(track) and track.width > min_width + _CLEARANCE_EPS
                    and gap + (track.width - min_width) / 2 >= limit - 1e-9)

        def _track_aabb(t) -> tuple[float, float, float, float] | None:
            if not t.pts:
                return None
            hw = t.width * 0.5
            xs = [pt.x for pt in t.pts]
            ys = [pt.y for pt in t.pts]
            return (min(xs) - hw, min(ys) - hw, max(xs) + hw, max(ys) + hw)

        cell = max(2.0, limit_t2t * 4.0, limit_t2p * 4.0)

        # --- 走线 vs 走线（同层，空间网格 + AABB 无损剪枝）---
        copper_tracks = [t for t in geo.tracks if is_copper_layer(t.layer)]
        by_layer: dict[str, list] = {}
        for t in copper_tracks:
            by_layer.setdefault(copper_layer_key(t.layer), []).append(t)

        for layer, tracks in by_layer.items():
            boxes = [_track_aabb(t) for t in tracks]
            grid: dict[tuple[int, int], list[int]] = {}
            pad_margin = limit_t2t + 1e-6
            cand_pairs: set[tuple[int, int]] = set()

            for idx, box in enumerate(boxes):
                if box is None:
                    continue
                x0, y0, x1, y1 = box
                cx0 = math.floor((x0 - pad_margin) / cell)
                cy0 = math.floor((y0 - pad_margin) / cell)
                cx1 = math.floor((x1 + pad_margin) / cell)
                cy1 = math.floor((y1 + pad_margin) / cell)
                for cx in range(cx0, cx1 + 1):
                    for cy in range(cy0, cy1 + 1):
                        bucket = grid.get((cx, cy))
                        if bucket:
                            for prev in bucket:
                                cand_pairs.add((prev, idx))
                        grid.setdefault((cx, cy), []).append(idx)

            for i, j in sorted(cand_pairs):
                a, b = tracks[i], tracks[j]
                if net_relation(a.net, b.net) != "diff":
                    continue
                ba, bb = boxes[i], boxes[j]
                assert ba is not None and bb is not None
                if (
                    ba[2] + pad_margin < bb[0]
                    or bb[2] + pad_margin < ba[0]
                    or ba[3] + pad_margin < bb[1]
                    or bb[3] + pad_margin < ba[1]
                ):
                    continue
                center, x, y = _track_gap(a, b)
                gap = center - (a.width + b.width) / 2.0
                if gap >= limit_t2t - _CLEARANCE_EPS:
                    continue
                if center <= 1e-9:
                    hint = "异网走线中心线相交或重合，收窄无法消除短路，请人工改线后复查连通性"
                else:
                    candidates = [tr for tr in (a, b) if can_narrow(tr, gap, limit_t2t)]
                    hint = (f"调整走线路径，或在确认载流与阻抗后收窄 {max(candidates, key=lambda t: t.width).id}"
                            if candidates else "请人工调整走线路径，复查间距、载流与阻抗")
                out.append(
                    self.violate(
                        f"走线 {a.id} 与 {b.id} 铜间距 {gap:.3f} mm < 下限 {limit_t2t:.3f} mm"
                        f"（网络 {a.net}/{b.net}，层 {layer}）",
                        [a.id, b.id],
                        cfg,
                        location=a.pts[0] if a.pts else Point(0, 0),
                        focus_location=Point(x, y),
                        measured=gap,
                        limit=limit_t2t,
                        fix_hint=hint,
                    )
                )

        # --- 走线 vs 焊盘（同层，空间网格 + 精确形状 AABB 无损剪枝）---
        m_t2p = limit_t2p + 1e-6
        if geo.pads:
            track_layers = set(by_layer) | {"top", "bottom"}
            pads_by_layer: dict[str, list[tuple[int, Any, Any, tuple[float, float, float, float]]]] = {}
            for pi, pad in enumerate(geo.pads):
                if not is_copper_layer(pad.layer):
                    continue
                psh = pad_shape(pad)
                pbox = shape_aabb(psh)
                is_th = is_through_pad(pad)
                if is_th:
                    for lyr in track_layers:
                        pads_by_layer.setdefault(lyr, []).append((pi, pad, psh, pbox))
                else:
                    pads_by_layer.setdefault(copper_layer_key(pad.layer), []).append((pi, pad, psh, pbox))

            pad_grids: dict[str, dict[tuple[int, int], list[tuple[int, Any, Any, tuple[float, float, float, float]]]]] = {}
            for layer, entries in pads_by_layer.items():
                pg: dict[tuple[int, int], list] = {}
                for entry in entries:
                    _, _, _, (px0, py0, px1, py1) = entry
                    for cx in range(math.floor(px0 / cell), math.floor(px1 / cell) + 1):
                        for cy in range(math.floor(py0 / cell), math.floor(py1 / cell) + 1):
                            pg.setdefault((cx, cy), []).append(entry)
                pad_grids[layer] = pg

            for t in copper_tracks:
                pg = pad_grids.get(copper_layer_key(t.layer))
                if not pg:
                    continue
                tbox = _track_aabb(t)
                if tbox is None:
                    continue
                tx0, ty0, tx1, ty1 = tbox
                seen_pads: dict[int, tuple[Any, Any, tuple[float, float, float, float]]] = {}
                for cx in range(math.floor((tx0 - m_t2p) / cell), math.floor((tx1 + m_t2p) / cell) + 1):
                    for cy in range(math.floor((ty0 - m_t2p) / cell), math.floor((ty1 + m_t2p) / cell) + 1):
                        for pi, pad, psh, pbox in pg.get((cx, cy), ()):
                            if pi not in seen_pads:
                                seen_pads[pi] = (pad, psh, pbox)

                hw = t.width / 2.0
                for pi in sorted(seen_pads.keys()):
                    pad, psh, box = seen_pads[pi]
                    if net_relation(pad.net, t.net) != "diff":
                        continue
                    if (
                        tx1 + m_t2p < box[0]
                        or box[2] + m_t2p < tx0
                        or ty1 + m_t2p < box[1]
                        or box[3] + m_t2p < ty0
                    ):
                        continue
                    best = float("inf")
                    nearest = 0
                    if len(t.pts) == 1:
                        best = _point_to_pad_distance(t.pts[0], pad, box, psh)
                    else:
                        for k in range(len(t.pts) - 1):
                            d = _segment_to_pad_distance(t.pts[k], t.pts[k + 1], pad, box, psh)
                            if d < best:
                                best, nearest = d, k
                    gap = best - hw
                    if gap >= limit_t2p - _CLEARANCE_EPS:
                        continue
                    focus = (t.pts[0] if len(t.pts) == 1 else
                             _pad_focus(t.pts[nearest], t.pts[nearest + 1], pad, psh, best))
                    if best <= 1e-9:
                        hint = f"走线 {t.id} 中心线触及异网焊盘 {pad.id}，收窄无法消除短路，请绕开焊盘并复查连通性"
                    elif can_narrow(t, gap, limit_t2p):
                        hint = f"移开走线 {t.id}，或在确认载流与阻抗后减小线宽"
                    else:
                        hint = f"请人工调整走线 {t.id}，绕开异网焊盘 {pad.id}"
                    out.append(
                        self.violate(
                            f"走线 {t.id} 到焊盘 {pad.id} 铜间距 {gap:.3f} mm "
                            f"< 下限 {limit_t2p:.3f} mm（网络 {t.net}/{pad.net}）",
                            [t.id, pad.id],
                            cfg,
                            location=t.pts[0] if t.pts else Point(0, 0),
                            focus_location=focus,
                            measured=gap,
                            limit=limit_t2p,
                            fix_hint=hint,
                        )
                    )

        # --- 走线 vs 过孔外铜环（贯穿所有铜层，守卫 WIDEN_TRACE / RESIZE_VIA 物理短路）---
        if geo.vias:
            via_grid: dict[tuple[int, int], list[tuple[int, Any, Any, tuple[float, float, float, float]]]] = {}
            for vi, via in enumerate(geo.vias):
                vsh = via_pad_shape(via)
                vbox = shape_aabb(vsh)
                for cx in range(math.floor(vbox[0] / cell), math.floor(vbox[2] / cell) + 1):
                    for cy in range(math.floor(vbox[1] / cell), math.floor(vbox[3] / cell) + 1):
                        via_grid.setdefault((cx, cy), []).append((vi, via, vsh, vbox))

            for t in copper_tracks:
                tbox = _track_aabb(t)
                if tbox is None:
                    continue
                tx0, ty0, tx1, ty1 = tbox
                seen_vias: dict[int, tuple[Any, Any, tuple[float, float, float, float]]] = {}
                for cx in range(math.floor((tx0 - m_t2p) / cell), math.floor((tx1 + m_t2p) / cell) + 1):
                    for cy in range(math.floor((ty0 - m_t2p) / cell), math.floor((ty1 + m_t2p) / cell) + 1):
                        for vi, via, vsh, vbox in via_grid.get((cx, cy), ()):
                            if vi not in seen_vias:
                                seen_vias[vi] = (via, vsh, vbox)

                hw = t.width / 2.0
                for vi in sorted(seen_vias.keys()):
                    via, vsh, vbox = seen_vias[vi]
                    if net_relation(via.net, t.net) != "diff":
                        continue
                    if (
                        tx1 + m_t2p < vbox[0]
                        or vbox[2] + m_t2p < tx0
                        or ty1 + m_t2p < vbox[1]
                        or vbox[3] + m_t2p < ty0
                    ):
                        continue
                    best = float("inf")
                    if len(t.pts) == 1:
                        best = shape_distance(vsh, Circle(t.pts[0].x, t.pts[0].y, 0.0))
                    else:
                        for k in range(len(t.pts) - 1):
                            best = min(best, shape_to_segment(vsh, t.pts[k], t.pts[k + 1]))
                    gap = best - hw
                    if gap >= limit_t2p - _CLEARANCE_EPS:
                        continue
                    out.append(
                        self.violate(
                            f"走线 {t.id} 到过孔 {via.id} 外焊环铜间距 {gap:.3f} mm "
                            f"< 下限 {limit_t2p:.3f} mm（网络 {t.net}/{via.net}，层 {t.layer}）",
                            [t.id, via.id],
                            cfg,
                            location=Point(via.x, via.y),
                            measured=gap,
                            limit=limit_t2p,
                            fix_hint=(f"走线 {t.id} 中心线触及异网过孔 {via.id} 外焊环范围，请人工绕线并复查连通性"
                                      if best <= 1e-9 else f"调整走线 {t.id}，保留过孔 {via.id} 所需环宽"),
                        )
                    )
        return out


def _point_to_aabb(p: Point, box: tuple[float, float, float, float]) -> float:
    x0, y0, x1, y1 = box
    dx = max(x0 - p.x, 0.0, p.x - x1)
    dy = max(y0 - p.y, 0.0, p.y - y1)
    return (dx * dx + dy * dy) ** 0.5
