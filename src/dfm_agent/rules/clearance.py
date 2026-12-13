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
from ..models import Geometry, Point, Severity, Violation, is_copper_layer, is_through_pad, net_relation
from .base import Rule, register

# 0.1 μm 制造级边界容差：吸收 mil <-> mm 四位小数舍入抖动（约 0.000025 mm），避免精确等于阈值 T 时误报
_CLEARANCE_EPS = 1e-4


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
    basis = "嘉立创官方工艺：同层异网焊盘最小间距 0.10 mm（1oz 外层）/ 0.09 mm（多层）"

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

        copper_layers = {p.layer for p in geo.pads if not _is_through(p)} | {"top", "bottom"}
        by_layer: dict[str, list] = {}
        for pad in geo.pads:
            if _is_through(pad):
                for lyr in copper_layers:
                    by_layer.setdefault(lyr, []).append(pad)
            else:
                by_layer.setdefault(pad.layer, []).append(pad)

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
                if net_relation(pa.net, pb.net) != "diff":
                    continue
                d = shape_distance(shapes[id_a], shapes[id_b])
                if d >= limit - _CLEARANCE_EPS:
                    continue
                seen_pairs.add(pk)
                if d <= 1e-9:
                    msg = (
                        f"焊盘 {pa.id} 与 {pb.id} 重叠/接触"
                        f"（网络 {pa.net}/{pb.net}，层 {layer}）"
                    )
                else:
                    msg = (
                        f"焊盘 {pa.id} 与 {pb.id} 间距 {d:.3f} mm < 工艺下限 {limit:.3f} mm"
                        f"（网络 {pa.net}/{pb.net}，层 {layer}）"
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
        # 铺铜（POUR / FILL / Zone）到同层异网焊盘 / 过孔 / 走线的铜间距检查
        zones = getattr(geo, "zones", None) or []
        if zones:
            for zone in zones:
                if len(zone.pts) < 3:
                    continue
                zpoly = Polygon(tuple(zone.pts))
                zbox = shape_aabb(zpoly)
                hole_entries: list[tuple[tuple[float, float, float, float], list[Point], Polygon]] = []
                for h in (getattr(zone, "holes", None) or []):
                    if len(h) >= 3:
                        xs = [p.x for p in h]
                        ys = [p.y for p in h]
                        hole_entries.append(((min(xs), min(ys), max(xs), max(ys)), h, Polygon(tuple(h))))

                def _find_containing_hole(pt: Point) -> Polygon | None:
                    px, py = pt.x, pt.y
                    for (hx0, hy0, hx1, hy1), hpts, hpoly in hole_entries:
                        if hx0 <= px <= hx1 and hy0 <= py <= hy1 and _point_in_polygon(pt, hpts):
                            return hpoly
                    return None

                def _shape_to_hole_wall(shape: Any, hpoly: Polygon) -> float:
                    return min(shape_to_segment(shape, a, b) for a, b in hpoly.edges())

                # 1) 铺铜 <-> 同层异网焊盘
                for pad in geo.pads:
                    if (pad.layer != zone.layer and not _is_through(pad)) or net_relation(pad.net, zone.net) != "diff":
                        continue
                    ps = pad_shape(pad)
                    if not _aabb_within(zbox, shape_aabb(ps), limit + 1e-6):
                        continue
                    hole_poly = _find_containing_hole(Point(pad.x, pad.y))
                    if hole_poly is not None:
                        d = _shape_to_hole_wall(ps, hole_poly)
                    else:
                        d = shape_distance(zpoly, ps)
                    if d >= limit - _CLEARANCE_EPS:
                        continue
                    out.append(
                        self.violate(
                            f"铺铜 {zone.id} 到异网焊盘 {pad.id} 铜距 {d:.3f} mm < 下限 {limit:.3f} mm"
                            f"（网络 {zone.net}/{pad.net}，层 {zone.layer}）",
                            [zone.id, pad.id],
                            cfg,
                            location=Point(pad.x, pad.y),
                            measured=d,
                            limit=limit,
                            fix_hint=f"增大铺铜 {zone.id} 避让间距或重铺铜，确保距异网焊盘 ≥{limit:.2f} mm",
                        )
                    )
                # 2) 铺铜 <-> 异网过孔外径
                for via in geo.vias:
                    if net_relation(via.net, zone.net) != "diff":
                        continue
                    vs = via_pad_shape(via)
                    if not _aabb_within(zbox, shape_aabb(vs), limit + 1e-6):
                        continue
                    hole_poly = _find_containing_hole(Point(via.x, via.y))
                    if hole_poly is not None:
                        d = _shape_to_hole_wall(vs, hole_poly)
                    else:
                        d = shape_distance(zpoly, vs)
                    if d >= limit - _CLEARANCE_EPS:
                        continue
                    out.append(
                        self.violate(
                            f"铺铜 {zone.id} 到异网过孔 {via.id} 铜距 {d:.3f} mm < 下限 {limit:.3f} mm"
                            f"（网络 {zone.net}/{via.net}，层 {zone.layer}）",
                            [zone.id, via.id],
                            cfg,
                            location=Point(via.x, via.y),
                            measured=d,
                            limit=limit,
                            fix_hint=f"增大铺铜 {zone.id} 对过孔 {via.id} 的反焊盘/避让间隙",
                        )
                    )
                # 3) 铺铜 <-> 同层异网走线
                for tr in geo.tracks:
                    if not is_copper_layer(tr.layer):
                        continue
                    if tr.layer != zone.layer or net_relation(tr.net, zone.net) != "diff":
                        continue
                    if tr.pts:
                        txs = [p.x for p in tr.pts]
                        tys = [p.y for p in tr.pts]
                        hw = tr.width * 0.5
                        if not _aabb_within(zbox, (min(txs) - hw, min(tys) - hw, max(txs) + hw, max(tys) + hw), limit + 1e-6):
                            continue
                    caps = track_shapes(tr)
                    if not caps:
                        continue
                    d = float("inf")
                    for cap in caps:
                        if not _aabb_within(zbox, shape_aabb(cap), limit + 1e-6):
                            continue
                        mid_pt = Point((cap.p1.x + cap.p2.x) * 0.5, (cap.p1.y + cap.p2.y) * 0.5)
                        hole_poly = _find_containing_hole(mid_pt)
                        if hole_poly is not None and _find_containing_hole(cap.p1) is hole_poly and _find_containing_hole(cap.p2) is hole_poly:
                            cd = _shape_to_hole_wall(cap, hole_poly)
                        else:
                            cd = shape_distance(zpoly, cap)
                        if cd < d:
                            d = cd
                            if d <= 1e-9:
                                break
                    if d >= limit - _CLEARANCE_EPS:
                        continue
                    out.append(
                        self.violate(
                            f"铺铜 {zone.id} 到异网走线 {tr.id} 铜距 {d:.3f} mm < 下限 {limit:.3f} mm"
                            f"（网络 {zone.net}/{tr.net}，层 {zone.layer}）",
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
    basis = "嘉立创官方工艺：过孔焊盘到异网焊盘最小间距 0.10 mm（多层 0.09 mm）"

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
                if net_relation(pad.net, via.net) != "diff":
                    continue
                if not _aabb_within(vbox, pad_boxes[pi], margin):
                    continue
                d = shape_distance(vshape, pad_shapes[pi])
                if d >= limit - _CLEARANCE_EPS:
                    continue
                out.append(
                    self.violate(
                        f"过孔 {via.id} 到焊盘 {pad.id} 间距 {d:.3f} mm < 下限 {limit:.3f} mm"
                        f"（网络 {via.net}/{pad.net}）",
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
        return f"嘉立创官方工艺：钻孔壁到异网铜皮最小 {lim:.2f} mm"
    description = "钻孔到异网铜的距离不足，存在层偏导致的短路风险。"

    def check(self, geo: Geometry, cfg: dict[str, Any]) -> list[Violation]:
        limit = float(cfg["min_drill_to_copper_mm"])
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
                    if net_relation(pad.net, via.net) != "diff":
                        continue
                    if not _aabb_within(dbox, pad_boxes[pi], margin):
                        continue
                    d = shape_distance(drill, pad_shapes[pi])
                    if d >= limit - _CLEARANCE_EPS:
                        continue
                    out.append(
                        self.violate(
                            f"过孔 {via.id} 钻孔壁到焊盘 {pad.id} 铜距 {d:.3f} mm"
                            f" < 下限 {limit:.3f} mm",
                            [via.id, pad.id],
                            cfg,
                            location=Point(via.x, via.y),
                            measured=d,
                            limit=limit,
                            fix_hint=f"减小 {via.id} 孔径或移开过孔",
                        )
                    )

            if track_grid:
                for gi in _query_grid(track_grid, dbox, margin, cell):
                    track = geo.tracks[valid_track_indices[gi]]
                    if net_relation(track.net, via.net) != "diff":
                        continue
                    if not _aabb_within(dbox, track_boxes[gi], margin):
                        continue
                    d = min(
                        (shape_distance(drill, cap) for cap in track_caps[gi]),
                        default=float("inf"),
                    )
                    if d >= limit - _CLEARANCE_EPS:
                        continue
                    out.append(
                        self.violate(
                            f"过孔 {via.id} 钻孔壁到走线 {track.id} 铜距 {d:.3f} mm"
                            f" < 下限 {limit:.3f} mm",
                            [via.id, track.id],
                            cfg,
                            location=Point(via.x, via.y),
                            measured=d,
                            limit=limit,
                            fix_hint=f"减小 {via.id} 孔径或移开过孔/走线",
                        )
                    )

        for pad_h, hshape in pth_holes:
            hbox = shape_aabb(hshape)
            kind = "槽孔" if (pad_h.hole_length and pad_h.hole_length > (pad_h.hole_diameter or 0) + 1e-6) else "插件钻孔"
            if pad_grid:
                for pi in _query_grid(pad_grid, hbox, margin, cell):
                    other = geo.pads[pi]
                    if other.id == pad_h.id or net_relation(other.net, pad_h.net) != "diff":
                        continue
                    if not _aabb_within(hbox, pad_boxes[pi], margin):
                        continue
                    d = shape_distance(hshape, pad_shapes[pi])
                    if d >= limit - _CLEARANCE_EPS:
                        continue
                    out.append(
                        self.violate(
                            f"焊盘 {pad_h.id} {kind}孔壁到异网焊盘 {other.id} 铜距 {d:.3f} mm"
                            f" < 下限 {limit:.3f} mm",
                            [pad_h.id, other.id],
                            cfg,
                            location=Point(pad_h.x, pad_h.y),
                            measured=d,
                            limit=limit,
                            fix_hint=f"移开 {pad_h.id} 或 {other.id}，确保钻孔/槽孔壁距异网铜 ≥{limit:.2f} mm",
                        )
                    )
            if track_grid:
                for gi in _query_grid(track_grid, hbox, margin, cell):
                    track = geo.tracks[valid_track_indices[gi]]
                    if net_relation(track.net, pad_h.net) != "diff":
                        continue
                    if not _aabb_within(hbox, track_boxes[gi], margin):
                        continue
                    d = min(
                        (shape_distance(hshape, cap) for cap in track_caps[gi]),
                        default=float("inf"),
                    )
                    if d >= limit - _CLEARANCE_EPS:
                        continue
                    out.append(
                        self.violate(
                            f"焊盘 {pad_h.id} {kind}孔壁到异网走线 {track.id} 铜距 {d:.3f} mm"
                            f" < 下限 {limit:.3f} mm",
                            [pad_h.id, track.id],
                            cfg,
                            location=Point(pad_h.x, pad_h.y),
                            measured=d,
                            limit=limit,
                            fix_hint=f"绕开 {pad_h.id} {kind}孔壁或缩小槽孔尺寸",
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
                is_diff = net_relation(va.net, vb.net) == "diff"
                center = math.hypot(va.x - vb.x, va.y - vb.y)
                d_pad = center - (va.pad + vb.pad) / 2.0
                d_hole = center - (va.drill + vb.drill) / 2.0

                if is_diff and d_pad < pad_lim - 1e-12:
                    if d_pad <= 1e-9:
                        msg = (
                            f"异网过孔 {va.id} 与 {vb.id} 焊盘重叠/接触（重叠 {-d_pad:.3f} mm，短路风险，"
                            f"网络 {va.net}/{vb.net}）"
                        )
                    else:
                        msg = (
                            f"异网过孔 {va.id} 与 {vb.id} 焊盘间距 {d_pad:.3f} mm < 下限 {pad_lim:.3f} mm"
                            f"（网络 {va.net}/{vb.net}）"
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

        # 2) 全形态孔-孔矩阵补齐：PTH/槽孔 ↔ 过孔孔、PTH/槽孔 ↔ PTH/槽孔（含圆孔与胶囊槽孔）
        pth_holes: list[tuple[str, str, float, float, Any]] = []
        for p in geo.pads:
            hs = pad_hole_shape(p)
            if hs is not None:
                pth_holes.append((p.id, p.net, p.x, p.y, hs))
        if pth_holes:
            all_holes: list[tuple[str, str, str, float, float, Any]] = [
                ("via", v.id, v.net, v.x, v.y, via_drill_shape(v)) for v in geo.vias
            ] + [
                ("pth", pid, pnet, px, py, hs) for pid, pnet, px, py, hs in pth_holes
            ]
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
