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

from ..geometry_engine import Circle, pad_shape, shape_aabb, shape_distance, shape_to_segment, via_pad_shape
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


def _seg_seg_distance(p1: Point, p2: Point, p3: Point, p4: Point) -> float:
    """两条线段的最近距离；相交返回 0。

    用采样近似（每段 24 点），够稳且可预测。
    对布线检查而言，1/24 段长的误差远小于工艺公差，可以接受。
    """
    # 快速判交：用参数化求解，比采样准
    d1x, d1y = p2.x - p1.x, p2.y - p1.y
    d2x, d2y = p4.x - p3.x, p4.y - p3.y
    denom = d1x * d2y - d1y * d2x
    if abs(denom) > 1e-12:
        t = ((p3.x - p1.x) * d2y - (p3.y - p1.y) * d2x) / denom
        u = ((p3.x - p1.x) * d1y - (p3.y - p1.y) * d1x) / denom
        if 0.0 <= t <= 1.0 and 0.0 <= u <= 1.0:
            return 0.0

    def pt_seg(px: float, py: float, a: Point, b: Point) -> float:
        vx, vy = b.x - a.x, b.y - a.y
        wx, wy = px - a.x, py - a.y
        L2 = vx * vx + vy * vy
        if L2 < 1e-12:
            return ((px - a.x) ** 2 + (py - a.y) ** 2) ** 0.5
        t = max(0.0, min(1.0, (wx * vx + wy * vy) / L2))
        cx, cy = a.x + t * vx, a.y + t * vy
        return ((px - cx) ** 2 + (py - cy) ** 2) ** 0.5

    return min(
        pt_seg(p1.x, p1.y, p3, p4),
        pt_seg(p2.x, p2.y, p3, p4),
        pt_seg(p3.x, p3.y, p1, p2),
        pt_seg(p4.x, p4.y, p1, p2),
    )


def _track_centerline_distance(a, b) -> float:
    """两条折线（中心线）的最小距离。"""
    best = float("inf")
    # 用相邻段覆盖整条折线；单点折线退化成点
    def segs(t):
        if len(t.pts) == 1:
            return [(t.pts[0], t.pts[0])]
        return [(t.pts[i], t.pts[i + 1]) for i in range(len(t.pts) - 1)]

    for p1, p2 in segs(a):
        for p3, p4 in segs(b):
            best = min(best, _seg_seg_distance(p1, p2, p3, p4))
            if best == 0.0:
                return 0.0
    return best


_CLEARANCE_EPS = 1e-4


def _segment_to_pad_distance(p1: Point, p2: Point, pad: Any, aabb: tuple[float, float, float, float], pshape: Any = None) -> float:
    """线段到焊盘的精确解析距离（覆盖轴对齐/旋转矩形、圆形、跑道、多边形）。"""
    sh = pshape if pshape is not None else pad_shape(pad)
    return shape_to_segment(sh, p1, p2)


def _point_to_pad_distance(pt: Point, pad: Any, aabb: tuple[float, float, float, float], pshape: Any = None) -> float:
    sh = pshape if pshape is not None else pad_shape(pad)
    return shape_distance(sh, Circle(pt.x, pt.y, 0.0))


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

        import math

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
                center = _track_centerline_distance(a, b)
                gap = center - (a.width + b.width) / 2.0
                if gap >= limit_t2t - _CLEARANCE_EPS:
                    continue
                out.append(
                    self.violate(
                        f"走线 {a.id} 与 {b.id} 铜间距 {gap:.3f} mm < 下限 {limit_t2t:.3f} mm"
                        f"（网络 {a.net}/{b.net}，层 {layer}）",
                        [a.id, b.id],
                        cfg,
                        location=a.pts[0] if a.pts else Point(0, 0),
                        measured=gap,
                        limit=limit_t2t,
                        fix_hint=(
                            f"挪开 {b.id} 或收窄其中之一；"
                            f"若是加宽导致，应回退该加宽"
                        ),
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
                    if len(t.pts) == 1:
                        best = _point_to_pad_distance(t.pts[0], pad, box, psh)
                    else:
                        for k in range(len(t.pts) - 1):
                            best = min(
                                best,
                                _segment_to_pad_distance(t.pts[k], t.pts[k + 1], pad, box, psh),
                            )
                    gap = best - hw
                    if gap >= limit_t2p - _CLEARANCE_EPS:
                        continue
                    out.append(
                        self.violate(
                            f"走线 {t.id} 到焊盘 {pad.id} 铜间距 {gap:.3f} mm "
                            f"< 下限 {limit_t2p:.3f} mm（网络 {t.net}/{pad.net}）",
                            [t.id, pad.id],
                            cfg,
                            location=t.pts[0] if t.pts else Point(0, 0),
                            measured=gap,
                            limit=limit_t2p,
                            fix_hint=f"移开走线 {t.id} 或减小线宽",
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
                            fix_hint=f"移开走线 {t.id} 或调整过孔 {via.id} 焊盘外径",
                        )
                    )
        return out


def _point_to_aabb(p: Point, box: tuple[float, float, float, float]) -> float:
    x0, y0, x1, y1 = box
    dx = max(x0 - p.x, 0.0, p.x - x1)
    dy = max(y0 - p.y, 0.0, p.y - y1)
    return (dx * dx + dy * dy) ** 0.5
