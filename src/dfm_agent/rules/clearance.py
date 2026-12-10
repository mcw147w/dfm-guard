"""间距类规则：焊盘间距 / 过孔到焊盘 / 孔到铜。

几何判定使用精确形状距离（旋转矩形 / 圆 / obround / 多边形 / 走线胶囊），
AABB 只用于候选对剪枝。
"""

from __future__ import annotations

from typing import Any

from ..geometry_engine import (
    candidate_pairs,
    pad_shape,
    shape_aabb,
    shape_distance,
    track_shapes,
    via_drill_shape,
    via_pad_shape,
)
from ..models import Geometry, Point, Severity, Violation, net_relation
from .base import Rule, register


@register
class ClearancePadPad(Rule):
    id = "clearance_pad_pad"
    name = "焊盘间距"
    default_severity = Severity.MORTAL
    basis = "嘉立创板厂工艺：同层异网焊盘最小间距 0.15 mm（外层）"
    description = "同层不同网络焊盘之间的最小间距不足时判违例。"

    def check(self, geo: Geometry, cfg: dict[str, Any]) -> list[Violation]:
        limit = float(cfg["min_pad_to_pad_mm"])
        out: list[Violation] = []

        by_layer: dict[str, list] = {}
        for pad in geo.pads:
            by_layer.setdefault(pad.layer, []).append(pad)

        for layer, pads in by_layer.items():
            shapes = {p.id: pad_shape(p) for p in pads}
            items = [(p.id, shape_aabb(shapes[p.id])) for p in pads]
            by_id = {p.id: p for p in pads}

            for id_a, id_b in candidate_pairs(items, reach=limit):
                pa, pb = by_id[id_a], by_id[id_b]
                if net_relation(pa.net, pb.net) != "diff":
                    continue
                d = shape_distance(shapes[id_a], shapes[id_b])
                if d >= limit - 1e-12:
                    continue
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
        return out


@register
class ViaToPad(Rule):
    id = "via_to_pad"
    name = "过孔到焊盘间距"
    default_severity = Severity.MORTAL
    basis = "嘉立创官方 standards.ts：焊盘/过孔到线间距 ≥0.10 mm（多层 0.09）；本项目 via-to-pad 取 0.15 mm（官方参考板实测最小 0.165）"
    description = "过孔焊环与异网焊盘过近，钻孔偏移时易短路。"

    def check(self, geo: Geometry, cfg: dict[str, Any]) -> list[Violation]:
        limit = float(cfg["min_via_to_pad_mm"])
        out: list[Violation] = []
        pad_shapes = {p.id: pad_shape(p) for p in geo.pads}
        for via in geo.vias:
            vshape = via_pad_shape(via)
            for pad in geo.pads:
                if net_relation(pad.net, via.net) != "diff":
                    continue
                d = shape_distance(vshape, pad_shapes[pad.id])
                if d >= limit - 1e-12:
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
    basis = "嘉立创板厂工艺：孔壁到异网铜皮最小 0.20 mm"
    description = "钻孔到异网铜的距离不足，存在层偏导致的短路风险。"

    def check(self, geo: Geometry, cfg: dict[str, Any]) -> list[Violation]:
        limit = float(cfg["min_drill_to_copper_mm"])
        out: list[Violation] = []
        pad_shapes = {p.id: pad_shape(p) for p in geo.pads}
        track_caps = {t.id: track_shapes(t) for t in geo.tracks}

        for via in geo.vias:
            drill = via_drill_shape(via)

            for pad in geo.pads:
                if net_relation(pad.net, via.net) != "diff":
                    continue
                d = shape_distance(drill, pad_shapes[pad.id])
                if d >= limit - 1e-12:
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

            for track in geo.tracks:
                if net_relation(track.net, via.net) != "diff":
                    continue
                d = min((shape_distance(drill, cap) for cap in track_caps[track.id]),
                        default=float("inf"))
                if d >= limit - 1e-12:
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
        return out
