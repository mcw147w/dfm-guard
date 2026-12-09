"""走线间距规则：走线-走线 / 走线-焊盘。

为什么必须有这条：
  `fixer.py` 的 WIDEN_TRACE 会把低于下限的走线加宽到 `min_trace_width_mm`。
  如果邻线很近，加宽后铜可能贴上——而在此之前没有任何规则能发现这点，
  复扫会报「已解决 + 零回归」，形成**假修复**。
  这条规则同时是修复安全性的验收依据：加宽后若造成新违例，复扫必须能抓到。
"""

from __future__ import annotations

from typing import Any

from ..models import (
    Geometry,
    Point,
    Severity,
    Violation,
    pad_aabb,
    segment_to_aabb,
    track_aabb,
)
from .base import Rule, register


def _seg_seg_distance(p1: Point, p2: Point, p3: Point, p4: Point) -> float:
    """两条线段的最近距离；相交返回 0。

    用采样近似（每段 24 点），够稳且可预测。
    对布线检查而言，1/24 段长的误差远小于工艺公差，可以接受。
    """
    from ..models import _segment_intersects_aabb  # noqa: F401  复用几何工具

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


@register
class ClearanceTrack(Rule):
    id = "clearance_track"
    name = "走线间距"
    default_severity = Severity.MORTAL
    basis = (
        "官方 standards.ts：焊盘/过孔/走线到走线间距 ≥0.10 mm（多层 0.09）；"
        "本项目取 0.10 mm 保守值"
    )
    description = (
        "异网走线之间的铜间距不足时判违例；同时检查走线到异网焊盘。"
        "这条规则是 WIDEN_TRACE 修复的安全网：加宽后若撞线，复扫必须能发现。"
    )

    def check(self, geo: Geometry, cfg: dict[str, Any]) -> list[Violation]:
        limit_t2t = float(cfg.get("min_track_to_track_mm", 0.10))
        limit_t2p = float(cfg.get("min_track_to_pad_mm", 0.10))
        out: list[Violation] = []

        # --- 走线 vs 走线（同层）---
        by_layer: dict[str, list] = {}
        for t in geo.tracks:
            by_layer.setdefault(t.layer, []).append(t)

        for layer, tracks in by_layer.items():
            n = len(tracks)
            for i in range(n):
                a = tracks[i]
                for j in range(i + 1, n):
                    b = tracks[j]
                    if a.net == b.net:
                        continue
                    center = _track_centerline_distance(a, b)
                    gap = center - (a.width + b.width) / 2.0
                    if gap >= limit_t2t:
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

        # --- 走线 vs 焊盘 ---
        for t in geo.tracks:
            hw = t.width / 2.0
            for pad in geo.pads:
                if pad.net == t.net:
                    continue
                if pad.layer != t.layer:
                    continue
                box = pad_aabb(pad)
                best = float("inf")
                if len(t.pts) == 1:
                    best = _point_to_aabb(t.pts[0], box)
                else:
                    for k in range(len(t.pts) - 1):
                        best = min(
                            best,
                            segment_to_aabb(t.pts[k], t.pts[k + 1], box),
                        )
                gap = best - hw
                if gap >= limit_t2p:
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
        return out


def _point_to_aabb(p: Point, box: tuple[float, float, float, float]) -> float:
    x0, y0, x1, y1 = box
    dx = max(x0 - p.x, 0.0, p.x - x1)
    dy = max(y0 - p.y, 0.0, p.y - y1)
    return (dx * dx + dy * dy) ** 0.5
