"""间距类规则：焊盘间距 / 过孔到焊盘 / 孔到铜。

几何判定使用精确形状距离（旋转矩形 / 圆 / obround / 多边形 / 走线胶囊），
AABB 与空间网格只用于候选对无损剪枝。
"""

from __future__ import annotations

import math
from typing import Any

from ..geometry_engine import (
    Polygon,
    candidate_pairs,
    pad_shape,
    shape_aabb,
    shape_distance,
    shape_to_segment,
    track_shapes,
    pad_hole_shape,
    via_drill_shape,
    via_pad_shape,
)
from ..models import (
    Geometry,
    Point,
    Severity,
    Violation,
    copper_layer_key,
    is_copper_layer,
    is_inner_copper_layer,
    is_through_pad,
    copper_relation,
    net_relation,
)
from .base import Rule, register

# 0.1 μm 制造级边界容差：吸收 mil <-> mm 四位小数舍入抖动（约 0.000025 mm），避免精确等于阈值 T 时误报
_CLEARANCE_EPS = 1e-4


def _unassigned_note(a: str | None, b: str | None) -> str:
    return "（网络未分配，按异网检查）" if (not (a or "").strip() or not (b or "").strip()) else ""


class _IndexedPolygon:
    """为高顶点铺铜多边形（常见 300~600+ 顶点）构建边空间网格与 Y 射线桶索引。

    使每次点内判定与边距离查询从 O(V) 降至 O(1) 局部边数，消除 O(铺铜 × 图元 × 顶点数) 悬崖。
    """

    def __init__(self, pts: list[Point], cell: float = 2.0) -> None:
        self.pts = pts
        self.cell = cell
        inv = 1.0 / cell
        xs = [p.x for p in pts]
        ys = [p.y for p in pts]
        self.bbox = (min(xs), min(ys), max(xs), max(ys))
        self.edges: list[tuple[Point, Point, float, float, float, float]] = []
        self.edge_grid: dict[tuple[int, int], list[int]] = {}
        self.y_bands: dict[int, list[int]] = {}

        n = len(pts)
        for i in range(n):
            a = pts[i]
            b = pts[(i + 1) % n]
            ex0, ex1 = (a.x, b.x) if a.x <= b.x else (b.x, a.x)
            ey0, ey1 = (a.y, b.y) if a.y <= b.y else (b.y, a.y)
            eidx = len(self.edges)
            self.edges.append((a, b, ex0, ey0, ex1, ey1))

            cx0, cx1 = math.floor(ex0 * inv), math.floor(ex1 * inv)
            cy0, cy1 = math.floor(ey0 * inv), math.floor(ey1 * inv)
            for cx in range(cx0, cx1 + 1):
                for cy in range(cy0, cy1 + 1):
                    self.edge_grid.setdefault((cx, cy), []).append(eidx)
            for cy in range(cy0, cy1 + 1):
                self.y_bands.setdefault(cy, []).append(eidx)

    def contains(self, pt: Point) -> bool:
        px, py = pt.x, pt.y
        bx0, by0, bx1, by1 = self.bbox
        if px < bx0 or px > bx1 or py < by0 or py > by1:
            return False
        inside = False
        for eidx in self.y_bands.get(math.floor(py / self.cell), ()):
            pi, pj, _, _, _, _ = self.edges[eidx]
            if (pi.y > py) != (pj.y > py):
                x = (pj.x - pi.x) * (py - pi.y) / (pj.y - pi.y) + pi.x
                if px < x:
                    inside = not inside
        return inside

    def min_edge_distance(
        self,
        shape: Any,
        sbox: tuple[float, float, float, float],
        reach: float,
    ) -> float:
        inv = 1.0 / self.cell
        sx0, sy0, sx1, sy1 = sbox
        cx0 = math.floor((sx0 - reach) * inv)
        cx1 = math.floor((sx1 + reach) * inv)
        cy0 = math.floor((sy0 - reach) * inv)
        cy1 = math.floor((sy1 + reach) * inv)
        seen: set[int] = set()
        best = reach + 1.0
        for cx in range(cx0, cx1 + 1):
            for cy in range(cy0, cy1 + 1):
                for eidx in self.edge_grid.get((cx, cy), ()):
                    if eidx in seen:
                        continue
                    seen.add(eidx)
                    a, b, ex0, ey0, ex1, ey1 = self.edges[eidx]
                    if (
                        sx1 + reach < ex0
                        or ex1 + reach < sx0
                        or sy1 + reach < ey0
                        or ey1 + reach < sy0
                    ):
                        continue
                    d = shape_to_segment(shape, a, b)
                    if d < best:
                        best = d
                        if best <= 1e-9:
                            return 0.0
        return best

    def distance_to_shape(
        self,
        shape: Any,
        sbox: tuple[float, float, float, float],
        center: Point,
        reach: float,
    ) -> float:
        if self.contains(center):
            return 0.0
        return self.min_edge_distance(shape, sbox, reach)


def _point_in_polygon(pt: Point, poly: list[Point]) -> bool:
    """射线法判断点是否在多边形内部（铺铜孔洞判定用）。"""
    if len(poly) < 3:
        return False
    inside = False
    j = len(poly) - 1
    for i in range(len(poly)):
        pi, pj = poly[i], poly[j]
        if (pi.y > pt.y) != (pj.y > pt.y):
            x = (pj.x - pi.x) * (pt.y - pi.y) / (pj.y - pi.y) + pi.x
            if pt.x < x:
                inside = not inside
        j = i
    return inside


def _in_zone_hole(zone: Any, pt: Point) -> bool:
    return any(
        _point_in_polygon(pt, hole)
        for hole in (getattr(zone, "holes", None) or [])
    )


def _build_grid(
    boxes: list[tuple[float, float, float, float]],
    cell: float,
) -> dict[tuple[int, int], list[int]]:
    grid: dict[tuple[int, int], list[int]] = {}
    for idx, (x0, y0, x1, y1) in enumerate(boxes):
        for cx in range(math.floor(x0 / cell), math.floor(x1 / cell) + 1):
            for cy in range(math.floor(y0 / cell), math.floor(y1 / cell) + 1):
                grid.setdefault((cx, cy), []).append(idx)
    return grid


def _query_grid(
    grid: dict[tuple[int, int], list[int]],
    box: tuple[float, float, float, float],
    margin: float,
    cell: float,
) -> list[int]:
    x0, y0, x1, y1 = box
    seen: set[int] = set()
    for cx in range(math.floor((x0 - margin) / cell), math.floor((x1 + margin) / cell) + 1):
        for cy in range(math.floor((y0 - margin) / cell), math.floor((y1 + margin) / cell) + 1):
            for idx in grid.get((cx, cy), ()):
                seen.add(idx)
    return sorted(seen)


def _aabb_within(
    a: tuple[float, float, float, float],
    b: tuple[float, float, float, float],
    margin: float,
) -> bool:
    return not (
        a[2] + margin < b[0]
        or b[2] + margin < a[0]
        or a[3] + margin < b[1]
        or b[3] + margin < a[1]
    )


@register
class ClearancePadPad(Rule):
    id = "clearance_pad_pad"
    name = "焊盘间距"
    default_severity = Severity.MORTAL
    basis = "嘉立创官方工艺：同层异网焊盘最小间距 0.10 mm"

    def format_basis(self, cfg: dict[str, Any] | None = None) -> str:
        if not cfg:
            return self.basis
        lim = float(cfg["min_pad_to_pad_mm"])
        return f"嘉立创官方工艺：同层异网焊盘最小间距 {lim:.2f} mm"
    description = "同层不同网络焊盘之间的最小间距不足时判违例。"

    def check(self, geo: Geometry, cfg: dict[str, Any]) -> list[Violation]:
        limit = float(cfg["min_pad_to_pad_mm"])
        out: list[Violation] = []

        def _is_through(p) -> bool:
            return is_through_pad(p)

        copper_layers = {copper_layer_key(p.layer) for p in geo.pads if not _is_through(p)} | {"top", "bottom"}
        by_layer: dict[str, list] = {}
        for pad in geo.pads:
            if _is_through(pad):
                for lyr in copper_layers:
                    by_layer.setdefault(lyr, []).append(pad)
            else:
                by_layer.setdefault(copper_layer_key(pad.layer), []).append(pad)

        seen_pairs: set[tuple[str, str]] = set()
        for layer, pads in by_layer.items():
            shapes = {p.id: pad_shape(p) for p in pads}
            items = [(p.id, shape_aabb(shapes[p.id])) for p in pads]
            by_id = {p.id: p for p in pads}

            for id_a, id_b in candidate_pairs(items, reach=limit):
                pk = (min(id_a, id_b), max(id_a, id_b))
                if pk in seen_pairs:
                    continue
                pa, pb = by_id[id_a], by_id[id_b]
                if copper_relation(pa.net, pb.net) != "diff":
                    continue
                d = shape_distance(shapes[id_a], shapes[id_b])
                if d >= limit - _CLEARANCE_EPS:
                    continue
                seen_pairs.add(pk)
                note = _unassigned_note(pa.net, pb.net)
                if d <= 1e-9:
                    msg = (
                        f"焊盘 {pa.id} 与 {pb.id} 重叠/接触"
                        f"（网络 {pa.net}/{pb.net}，层 {layer}）{note}"
                    )
                else:
                    msg = (
                        f"焊盘 {pa.id} 与 {pb.id} 间距 {d:.3f} mm < 工艺下限 {limit:.3f} mm"
                        f"（网络 {pa.net}/{pb.net}，层 {layer}）{note}"
                    )
                out.append(
                    self.violate(
                        msg,
                        [pa.id, pb.id],
                        cfg,
                        location=Point((pa.x + pb.x) / 2, (pa.y + pb.y) / 2),
                        measured=d,
                        limit=limit,
                        fix_hint=(
                            f"将 {pb.id} 沿最短路方向外移 "
                            f"{max(0.0, limit - d) + 0.01:.3f} mm，或缩小焊盘"
                        ),
                    )
                )
        # 铺铜（POUR / FILL / Zone）到同层异网焊盘 / 过孔 / 走线的铜间距检查（边索引 + 图元网格加速）
        zones = getattr(geo, "zones", None) or []
        if zones:
            prim_cell = 4.0
            pad_entries = [(p, pad_shape(p)) for p in geo.pads]
            pad_boxes = [shape_aabb(sh) for _, sh in pad_entries]
            pad_grid = _build_grid(pad_boxes, prim_cell)

            via_entries = [(v, via_pad_shape(v)) for v in geo.vias]
            via_boxes = [shape_aabb(sh) for _, sh in via_entries]
            via_grid = _build_grid(via_boxes, prim_cell)

            track_entries: list[tuple[Any, list[Any], tuple[float, float, float, float]]] = []
            track_boxes: list[tuple[float, float, float, float]] = []
            for tr in geo.tracks:
                if not is_copper_layer(tr.layer) or not tr.pts:
                    continue
                caps = track_shapes(tr)
                if not caps:
                    continue
                txs = [p.x for p in tr.pts]
                tys = [p.y for p in tr.pts]
                hw = tr.width * 0.5
                tbox = (min(txs) - hw, min(tys) - hw, max(txs) + hw, max(tys) + hw)
                track_entries.append((tr, caps, tbox))
                track_boxes.append(tbox)
            track_grid = _build_grid(track_boxes, prim_cell)

            reach = limit + 1e-5
            for zone in zones:
                if len(zone.pts) < 3:
                    continue
                zone_layer = copper_layer_key(zone.layer)
                z_idx = _IndexedPolygon(list(zone.pts), cell=2.0)
                zbox = z_idx.bbox
                hole_polys: list[_IndexedPolygon] = [
                    _IndexedPolygon(list(h), cell=2.0)
                    for h in (getattr(zone, "holes", None) or [])
                    if len(h) >= 3
                ]

                def _find_containing_hole(pt: Point) -> _IndexedPolygon | None:
                    for hp in hole_polys:
                        if hp.contains(pt):
                            return hp
                    return None

                # 1) 铺铜 <-> 同层异网焊盘
                for pidx in _query_grid(pad_grid, zbox, reach, prim_cell):
                    pad, ps = pad_entries[pidx]
                    if (copper_layer_key(pad.layer) != zone_layer and not _is_through(pad)) or copper_relation(pad.net, zone.net) != "diff":
                        continue
                    pbox = pad_boxes[pidx]
                    if not _aabb_within(zbox, pbox, reach):
                        continue
                    # 凹焊盘中心可能位于无铜凹口，必须取实际铜边上的点判断包含。
                    ctr = ps.pts[0] if isinstance(ps, Polygon) else Point(pad.x, pad.y)
                    hole_poly = _find_containing_hole(ctr)
                    if hole_poly is not None:
                        d = hole_poly.min_edge_distance(ps, pbox, reach)
                    else:
                        d = z_idx.distance_to_shape(ps, pbox, ctr, reach)
                    if d >= limit - _CLEARANCE_EPS:
                        continue
                    out.append(
                        self.violate(
                            f"铺铜 {zone.id} 到异网焊盘 {pad.id} 铜距 {d:.3f} mm < 下限 {limit:.3f} mm"
                            f"（网络 {zone.net}/{pad.net}，层 {zone.layer}）{_unassigned_note(pad.net, zone.net)}",
                            [zone.id, pad.id],
                            cfg,
                            location=ctr,
                            measured=d,
                            limit=limit,
                            fix_hint=f"增大铺铜 {zone.id} 避让间距或重铺铜，确保距异网焊盘 ≥{limit:.2f} mm",
                        )
                    )
                # 2) 铺铜 <-> 异网过孔外径
                for vidx in _query_grid(via_grid, zbox, reach, prim_cell):
                    via, vs = via_entries[vidx]
                    if copper_relation(via.net, zone.net) != "diff":
                        continue
                    vbox = via_boxes[vidx]
                    if not _aabb_within(zbox, vbox, reach):
                        continue
                    ctr = Point(via.x, via.y)
                    hole_poly = _find_containing_hole(ctr)
                    if hole_poly is not None:
                        d = hole_poly.min_edge_distance(vs, vbox, reach)
                    else:
                        d = z_idx.distance_to_shape(vs, vbox, ctr, reach)
                    if d >= limit - _CLEARANCE_EPS:
                        continue
                    out.append(
                        self.violate(
                            f"铺铜 {zone.id} 到异网过孔 {via.id} 铜距 {d:.3f} mm < 下限 {limit:.3f} mm"
                            f"（网络 {zone.net}/{via.net}，层 {zone.layer}）{_unassigned_note(via.net, zone.net)}",
                            [zone.id, via.id],
                            cfg,
                            location=ctr,
                            measured=d,
                            limit=limit,
                            fix_hint=f"增大铺铜 {zone.id} 对过孔 {via.id} 的反焊盘/避让间隙",
                        )
                    )
                # 3) 铺铜 <-> 同层异网走线
                for tidx in _query_grid(track_grid, zbox, reach, prim_cell):
                    tr, caps, tbox = track_entries[tidx]
                    if copper_layer_key(tr.layer) != zone_layer or copper_relation(tr.net, zone.net) != "diff":
                        continue
                    if not _aabb_within(zbox, tbox, reach):
                        continue
                    d = float("inf")
                    for cap in caps:
                        cbox = shape_aabb(cap)
                        if not _aabb_within(zbox, cbox, reach):
                            continue
                        mid_pt = Point((cap.p1.x + cap.p2.x) * 0.5, (cap.p1.y + cap.p2.y) * 0.5)
                        hole_poly = _find_containing_hole(mid_pt)
                        if hole_poly is not None and _find_containing_hole(cap.p1) is hole_poly and _find_containing_hole(cap.p2) is hole_poly:
                            cd = hole_poly.min_edge_distance(cap, cbox, reach)
                        else:
                            cd = z_idx.distance_to_shape(cap, cbox, mid_pt, reach)
                        if cd < d:
                            d = cd
                            if d <= 1e-9:
                                break
                    if d >= limit - _CLEARANCE_EPS:
                        continue
                    out.append(
                        self.violate(
                            f"铺铜 {zone.id} 到异网走线 {tr.id} 铜距 {d:.3f} mm < 下限 {limit:.3f} mm"
                            f"（网络 {zone.net}/{tr.net}，层 {zone.layer}）{_unassigned_note(tr.net, zone.net)}",
                            [zone.id, tr.id],
                            cfg,
                            location=tr.pts[0] if tr.pts else Point(0, 0),
                            measured=d,
                            limit=limit,
                            fix_hint=f"增大铺铜 {zone.id} 与走线 {tr.id} 的避让规则并重铺铜",
                        )
                    )
        return out


@register
class ViaToPad(Rule):
    id = "via_to_pad"
    name = "过孔到焊盘间距"
    default_severity = Severity.MORTAL
    basis = "嘉立创官方工艺：过孔焊盘到异网焊盘最小间距 0.10 mm"

    def format_basis(self, cfg: dict[str, Any] | None = None) -> str:
        if not cfg:
            return self.basis
        lim = float(cfg["min_via_to_pad_mm"])
        return f"嘉立创官方工艺：过孔焊盘到异网焊盘最小间距 {lim:.2f} mm"
    description = "过孔焊环与异网焊盘过近，钻孔偏移时易短路。"

    def check(self, geo: Geometry, cfg: dict[str, Any]) -> list[Violation]:
        limit = float(cfg["min_via_to_pad_mm"])
        out: list[Violation] = []
        if not geo.vias or not geo.pads:
            return out

        pad_shapes = [pad_shape(p) for p in geo.pads]
        pad_boxes = [shape_aabb(s) for s in pad_shapes]
        cell = max(2.0, limit * 4.0)
        pad_grid = _build_grid(pad_boxes, cell)
        margin = limit + 1e-6

        for via in geo.vias:
            vshape = via_pad_shape(via)
            vbox = shape_aabb(vshape)
            for pi in _query_grid(pad_grid, vbox, margin, cell):
                pad = geo.pads[pi]
                if copper_relation(pad.net, via.net) != "diff":
                    continue
                if not _aabb_within(vbox, pad_boxes[pi], margin):
                    continue
                d = shape_distance(vshape, pad_shapes[pi])
                if d >= limit - _CLEARANCE_EPS:
                    continue
                out.append(
                    self.violate(
                        f"过孔 {via.id} 到焊盘 {pad.id} 间距 {d:.3f} mm < 下限 {limit:.3f} mm"
                        f"（网络 {via.net}/{pad.net}）{_unassigned_note(pad.net, via.net)}",
                        [via.id, pad.id],
                        cfg,
                        location=Point(via.x, via.y),
                        measured=d,
                        limit=limit,
                        fix_hint=f"移动过孔 {via.id} 远离焊盘，或缩小过孔外径",
                    )
                )
        return out


@register
class DrillToCopper(Rule):
    id = "drill_to_copper"
    name = "孔到铜距离"
    default_severity = Severity.MORTAL
    basis = "嘉立创官方工艺：钻孔壁到异网铜皮最小 0.20 mm"

    def format_basis(self, cfg: dict[str, Any] | None = None) -> str:
        if not cfg:
            return self.basis
        lim = float(cfg["min_drill_to_copper_mm"])
        inner_tr = cfg.get("min_drill_to_copper_inner_track_mm", cfg.get("min_drill_to_copper_inner_mm"))
        inner_pad = float(cfg.get("min_drill_to_copper_inner_pad_mm", lim))
        if inner_tr is not None and abs(float(inner_tr) - lim) > 1e-6:
            return f"嘉立创官方工艺：钻孔壁到异网铜皮外层最小 {lim:.2f} mm / 内层最小 {float(inner_tr):.2f} mm（仅内层走线，内层焊盘与铺铜 {inner_pad:.2f} mm）"
        return f"嘉立创官方工艺：钻孔壁到异网铜皮最小 {lim:.2f} mm"
    description = "钻孔到异网铜的距离不足，存在层偏导致的短路风险。"

    def check(self, geo: Geometry, cfg: dict[str, Any]) -> list[Violation]:
        outer_limit = float(cfg["min_drill_to_copper_mm"])
        inner_track_limit = float(
            cfg.get("min_drill_to_copper_inner_track_mm", cfg.get("min_drill_to_copper_inner_mm", outer_limit))
        )
        inner_pad_limit = float(cfg.get("min_drill_to_copper_inner_pad_mm", outer_limit))
        limit = max(outer_limit, inner_track_limit, inner_pad_limit)

        def _eff_limit(layer: str | None, kind: str = "track") -> float:
            # 保守取值：嘉立创 6 层规范原文为「内层线距过孔内径 >= 6.7mil (0.17mm)」，
            # 仅内层走线适用 inner_track_limit (0.17mm)，内层焊盘与铺铜适用 inner_pad_limit (0.20mm)。
            if is_inner_copper_layer(layer):
                return inner_track_limit if kind == "track" else inner_pad_limit
            return outer_limit

        out: list[Violation] = []
        pth_holes = [(p, pad_hole_shape(p)) for p in geo.pads]
        pth_holes = [(p, hs) for p, hs in pth_holes if hs is not None]
        if not geo.vias and not pth_holes:
            return out

        cell = max(2.0, limit * 4.0)
        margin = limit + 1e-6

        pad_shapes = [pad_shape(p) for p in geo.pads]
        pad_boxes = [shape_aabb(s) for s in pad_shapes]
        pad_grid = _build_grid(pad_boxes, cell) if pad_boxes else {}

        track_caps: list[list] = []
        track_boxes: list[tuple[float, float, float, float]] = []
        valid_track_indices: list[int] = []
        for ti, tr in enumerate(geo.tracks):
            if not is_copper_layer(tr.layer):
                continue
            caps = track_shapes(tr)
            if not caps:
                continue
            bbs = [shape_aabb(c) for c in caps]
            union_bb = (
                min(b[0] for b in bbs),
                min(b[1] for b in bbs),
                max(b[2] for b in bbs),
                max(b[3] for b in bbs),
            )
            track_caps.append(caps)
            track_boxes.append(union_bb)
            valid_track_indices.append(ti)
        track_grid = _build_grid(track_boxes, cell) if track_boxes else {}

        for via in geo.vias:
            drill = via_drill_shape(via)
            dbox = shape_aabb(drill)

            if pad_grid:
                for pi in _query_grid(pad_grid, dbox, margin, cell):
                    pad = geo.pads[pi]
                    if copper_relation(pad.net, via.net) != "diff":
                        continue
                    if not _aabb_within(dbox, pad_boxes[pi], margin):
                        continue
                    eff_lim = _eff_limit(pad.layer, "pad")
                    d = shape_distance(drill, pad_shapes[pi])
                    if d >= eff_lim - _CLEARANCE_EPS:
                        continue
                    out.append(
                        self.violate(
                            f"过孔 {via.id} 钻孔壁到焊盘 {pad.id} 铜距 {d:.3f} mm"
                            f" < 下限 {eff_lim:.3f} mm{_unassigned_note(pad.net, via.net)}",
                            [via.id, pad.id],
                            cfg,
                            location=Point(via.x, via.y),
                            measured=d,
                            limit=eff_lim,
                            fix_hint=f"减小 {via.id} 孔径或移开过孔",
                        )
                    )

            if track_grid:
                for gi in _query_grid(track_grid, dbox, margin, cell):
                    track = geo.tracks[valid_track_indices[gi]]
                    if copper_relation(track.net, via.net) != "diff":
                        continue
                    if not _aabb_within(dbox, track_boxes[gi], margin):
                        continue
                    eff_lim = _eff_limit(track.layer, "track")
                    d = min(
                        (shape_distance(drill, cap) for cap in track_caps[gi]),
                        default=float("inf"),
                    )
                    if d >= eff_lim - _CLEARANCE_EPS:
                        continue
                    out.append(
                        self.violate(
                            f"过孔 {via.id} 钻孔壁到走线 {track.id} 铜距 {d:.3f} mm"
                            f" < 下限 {eff_lim:.3f} mm{_unassigned_note(track.net, via.net)}",
                            [via.id, track.id],
                            cfg,
                            location=Point(via.x, via.y),
                            measured=d,
                            limit=eff_lim,
                            fix_hint=f"减小 {via.id} 孔径或移开过孔/走线",
                        )
                    )

        for pad_h, hshape in pth_holes:
            hbox = shape_aabb(hshape)
            kind = "槽孔" if (pad_h.hole_length and pad_h.hole_length > (pad_h.hole_diameter or 0) + 1e-6) else "插件钻孔"
            if pad_grid:
                for pi in _query_grid(pad_grid, hbox, margin, cell):
                    other = geo.pads[pi]
                    if other.id == pad_h.id:
                        continue
                    # 纯无铜 NPTH 孔（无铜环）不含铜皮，不应作为“异网铜”触发孔到铜违例（孔-孔由 clearance_via_via 负责）
                    if (
                        not other.plated
                        and other.hole_diameter is not None
                        and min(other.w, other.h) <= other.hole_diameter + 1e-4
                    ):
                        continue
                    if pad_h.plated and copper_relation(other.net, pad_h.net) != "diff":
                        continue
                    if not _aabb_within(hbox, pad_boxes[pi], margin):
                        continue
                    eff_lim = _eff_limit(other.layer, "pad")
                    d = shape_distance(hshape, pad_shapes[pi])
                    if d >= eff_lim - _CLEARANCE_EPS:
                        continue
                    out.append(
                        self.violate(
                            f"焊盘 {pad_h.id} {kind}孔壁到异网焊盘 {other.id} 铜距 {d:.3f} mm"
                            f" < 下限 {eff_lim:.3f} mm{_unassigned_note(other.net, pad_h.net)}",
                            [pad_h.id, other.id],
                            cfg,
                            location=Point(pad_h.x, pad_h.y),
                            measured=d,
                            limit=eff_lim,
                            fix_hint=f"移开 {pad_h.id} 或 {other.id}，确保钻孔/槽孔壁距异网铜 ≥{eff_lim:.2f} mm",
                        )
                    )
            if track_grid:
                for gi in _query_grid(track_grid, hbox, margin, cell):
                    track = geo.tracks[valid_track_indices[gi]]
                    if pad_h.plated and copper_relation(track.net, pad_h.net) != "diff":
                        continue
                    if not _aabb_within(hbox, track_boxes[gi], margin):
                        continue
                    eff_lim = _eff_limit(track.layer, "track")
                    d = min(
                        (shape_distance(hshape, cap) for cap in track_caps[gi]),
                        default=float("inf"),
                    )
                    if d >= eff_lim - _CLEARANCE_EPS:
                        continue
                    out.append(
                        self.violate(
                            f"焊盘 {pad_h.id} {kind}孔壁到异网走线 {track.id} 铜距 {d:.3f} mm"
                            f" < 下限 {eff_lim:.3f} mm{_unassigned_note(track.net, pad_h.net)}",
                            [pad_h.id, track.id],
                            cfg,
                            location=Point(pad_h.x, pad_h.y),
                            measured=d,
                            limit=eff_lim,
                            fix_hint=f"绕开 {pad_h.id} {kind}孔壁或缩小槽孔尺寸",
                        )
                    )

        # --- 钻孔壁（过孔 + 插件孔/NPTH/槽孔）到异网铺铜 Zone ---
        zones = getattr(geo, "zones", None) or []
        if zones:
            for zone in zones:
                if len(zone.pts) < 3 or not is_copper_layer(zone.layer):
                    continue
                eff_lim = _eff_limit(zone.layer, "zone")
                z_idx = _IndexedPolygon(list(zone.pts), cell=2.0)
                hole_idxs = [
                    _IndexedPolygon(list(h), cell=2.0)
                    for h in (getattr(zone, "holes", None) or [])
                    if len(h) >= 3
                ]
                zbb = z_idx.bbox

                def _dist_shape_to_zone(sh: Any, sbox: tuple[float, float, float, float], pt: Point) -> float:
                    if _in_zone_hole(zone, pt):
                        return min(
                            (hi.min_edge_distance(sh, sbox, margin) for hi in hole_idxs),
                            default=float("inf"),
                        )
                    return z_idx.distance_to_shape(sh, sbox, pt, margin)

                for via in geo.vias:
                    if copper_relation(via.net, zone.net) != "diff":
                        continue
                    drill = via_drill_shape(via)
                    sbox = shape_aabb(drill)
                    if not _aabb_within(sbox, zbb, eff_lim + 1e-6):
                        continue
                    d = _dist_shape_to_zone(drill, sbox, Point(via.x, via.y))
                    if d >= eff_lim - _CLEARANCE_EPS:
                        continue
                    out.append(
                        self.violate(
                            f"过孔 {via.id} 钻孔壁到异网铺铜 {zone.id} 铜距 {d:.3f} mm"
                            f" < 下限 {eff_lim:.3f} mm（层 {zone.layer}）{_unassigned_note(via.net, zone.net)}",
                            [via.id, zone.id],
                            cfg,
                            location=Point(via.x, via.y),
                            measured=d,
                            limit=eff_lim,
                            fix_hint=f"增大铺铜 {zone.id} 对过孔 {via.id} 的反焊盘避让间距至 ≥{eff_lim:.2f} mm",
                        )
                    )

                for pad_h, hshape in pth_holes:
                    if pad_h.plated and copper_relation(pad_h.net, zone.net) != "diff":
                        continue
                    sbox = shape_aabb(hshape)
                    if not _aabb_within(sbox, zbb, eff_lim + 1e-6):
                        continue
                    d = _dist_shape_to_zone(hshape, sbox, Point(pad_h.x, pad_h.y))
                    if d >= eff_lim - _CLEARANCE_EPS:
                        continue
                    kind = "槽孔" if (pad_h.hole_length and pad_h.hole_length > (pad_h.hole_diameter or 0) + 1e-6) else "插件钻孔"
                    out.append(
                        self.violate(
                            f"焊盘 {pad_h.id} {kind}孔壁到异网铺铜 {zone.id} 铜距 {d:.3f} mm"
                            f" < 下限 {eff_lim:.3f} mm（层 {zone.layer}）{_unassigned_note(pad_h.net, zone.net)}",
                            [pad_h.id, zone.id],
                            cfg,
                            location=Point(pad_h.x, pad_h.y),
                            measured=d,
                            limit=eff_lim,
                            fix_hint=f"增大铺铜 {zone.id} 对 {pad_h.id} {kind}的避让间距至 ≥{eff_lim:.2f} mm",
                        )
                    )
        return out


@register
class ClearanceViaVia(Rule):
    id = "clearance_via_via"
    name = "过孔间距 / 孔边到孔边"
    default_severity = Severity.MORTAL
    basis = "嘉立创官方工艺：异网过孔焊盘边到边 ≥0.10 mm，孔边到孔边 ≥0.20 mm"
    description = "异网过孔外径过近/重叠（物理短路）或钻孔孔边到孔边不足，钻孔易破壁短路。"

    def format_basis(self, cfg: dict[str, Any] | None = None) -> str:
        if not cfg:
            return self.basis
        p_lim = float(cfg.get("min_via_to_via_mm", cfg["min_pad_to_pad_mm"]))
        h_lim = float(cfg.get("min_hole_to_hole_mm", cfg["min_drill_to_copper_mm"]))
        return f"嘉立创官方工艺：异网过孔盘-盘 ≥{p_lim:.2f} mm，孔边-孔边 ≥{h_lim:.2f} mm"

    def check(self, geo: Geometry, cfg: dict[str, Any]) -> list[Violation]:
        pad_lim = float(cfg.get("min_via_to_via_mm", cfg["min_pad_to_pad_mm"]))
        hole_lim = float(cfg.get("min_hole_to_hole_mm", cfg["min_drill_to_copper_mm"]))
        reach = max(pad_lim, hole_lim)
        out: list[Violation] = []

        # 1) 过孔-过孔：异网盘-盘间距/短路 + 全网络孔边-孔边机械下限
        if len(geo.vias) >= 2:
            by_id = {v.id: v for v in geo.vias}
            items = [(v.id, shape_aabb(via_pad_shape(v))) for v in geo.vias]
            for id_a, id_b in candidate_pairs(items, reach=reach):
                va, vb = by_id[id_a], by_id[id_b]
                is_diff = copper_relation(va.net, vb.net) == "diff"
                center = math.hypot(va.x - vb.x, va.y - vb.y)
                d_pad = center - (va.pad + vb.pad) / 2.0
                d_hole = center - (va.drill + vb.drill) / 2.0

                if is_diff and d_pad < pad_lim - 1e-12:
                    note = _unassigned_note(va.net, vb.net)
                    if d_pad <= 1e-9:
                        msg = (
                            f"异网过孔 {va.id} 与 {vb.id} 焊盘重叠/接触（重叠 {-d_pad:.3f} mm，短路风险，"
                            f"网络 {va.net}/{vb.net}）{note}"
                        )
                    else:
                        msg = (
                            f"异网过孔 {va.id} 与 {vb.id} 焊盘间距 {d_pad:.3f} mm < 下限 {pad_lim:.3f} mm"
                            f"（网络 {va.net}/{vb.net}）{note}"
                        )
                    out.append(
                        self.violate(
                            msg,
                            [va.id, vb.id],
                            cfg,
                            location=Point((va.x + vb.x) / 2.0, (va.y + vb.y) / 2.0),
                            measured=d_pad,
                            limit=pad_lim,
                            fix_hint=f"拉开过孔 {va.id}/{vb.id} 间距，或缩小过孔外径并复核环宽",
                        )
                    )
                elif d_hole < hole_lim - 1e-12:
                    out.append(
                        self.violate(
                            f"过孔 {va.id} 与 {vb.id} 孔边到孔边仅 {d_hole:.3f} mm < 下限 {hole_lim:.3f} mm"
                            f"（网络 {va.net}/{vb.net}）",
                            [va.id, vb.id],
                            cfg,
                            location=Point((va.x + vb.x) / 2.0, (va.y + vb.y) / 2.0),
                            measured=d_hole,
                            limit=hole_lim,
                            fix_hint=f"增大过孔 {va.id}/{vb.id} 中心距或减小钻孔直径",
                        )
                    )

        # 2) 全形态孔-孔矩阵补齐：PTH/NPTH/槽孔 ↔ 过孔孔、PTH ↔ PTH（0.45 mm）、NPTH ↔ NPTH（仅按机械孔距 0.20 mm，不套 PTH 0.45）
        pad_holes: list[tuple[str, str, str, float, float, Any]] = []
        for p in geo.pads:
            hs = pad_hole_shape(p)
            if hs is not None:
                kind = "pth" if p.plated else "npth"
                pad_holes.append((kind, p.id, p.net, p.x, p.y, hs))
        if pad_holes:
            all_holes: list[tuple[str, str, str, float, float, Any]] = [
                ("via", v.id, v.net, v.x, v.y, via_drill_shape(v)) for v in geo.vias
            ] + pad_holes
            h_map = {f"{kind}:{oid}": (kind, oid, net, x, y, sh) for kind, oid, net, x, y, sh in all_holes}
            h_items = [(k, shape_aabb(v[5])) for k, v in h_map.items()]
            pth_hole_lim = float(cfg.get("min_pth_hole_to_hole_mm", 0.45))
            h_reach = max(hole_lim, pth_hole_lim)
            for ka, kb in candidate_pairs(h_items, reach=h_reach):
                ta, ida, na, xa, ya, sha = h_map[ka]
                tb, idb, nb, xb, yb, shb = h_map[kb]
                if ta == "via" and tb == "via":
                    continue  # 已在步骤 1 检查
                pair_lim = pth_hole_lim if (ta == "pth" and tb == "pth") else hole_lim
                d_hole = shape_distance(sha, shb)
                if d_hole >= pair_lim - 1e-12:
                    continue
                out.append(
                    self.violate(
                        f"钻孔/槽孔 {ida} 与 {idb} 孔边到孔边仅 {d_hole:.3f} mm < 下限 {pair_lim:.3f} mm"
                        f"（网络 {na}/{nb}）",
                        [ida, idb],
                        cfg,
                        location=Point((xa + xb) / 2.0, (ya + yb) / 2.0),
                        measured=d_hole,
                        limit=pair_lim,
                        fix_hint=f"拉开 {ida} 与 {idb} 钻孔/槽孔间距，确保孔边到孔边 ≥{pair_lim:.2f} mm",
                    )
                )
        return out
