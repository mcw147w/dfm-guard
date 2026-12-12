"""阻焊桥 / 钢网开窗 / 丝印压焊盘。

阻焊桥与丝印检查都走精确形状距离；多边形焊盘的开窗外扩用 AABB 保守近似，
并在报告里说明（不让近似静默通过）。
"""

from __future__ import annotations

from typing import Any

from ..geometry_engine import (
    candidate_pairs,
    pad_mask_shape,
    pad_shape,
    shape_aabb,
    shape_distance,
    shape_intersects,
    silk_shapes,
)
from ..models import Geometry, Point, Severity, Violation, net_relation
from .base import Rule, register


@register
class SoldermaskBridge(Rule):
    id = "soldermask_bridge"
    name = "阻焊桥宽度"
    default_severity = Severity.MORTAL
    basis = "嘉立创官方 LDI 1:1 工艺：1oz 彩色油墨焊盘间距 ≥0.10 mm（黑白油墨 ≥0.13 mm，2oz ≥0.20 mm）"
    description = (
        "相邻焊盘的阻焊开窗之间若剩不下阻焊桥，过锡会连桥。"
        "嘉立创 2025-06 起全面采用 LDI 1:1 开窗（默认 soldermask_expansion_mm = 0.0）。"
    )

    #: 兜底值；实际以 config 的 soldermask_expansion_mm 为准
    MASK_EXPANSION = 0.0

    def format_basis(self, cfg: dict[str, Any] | None = None) -> str:
        if not cfg:
            return self.basis
        lim = float(cfg["min_soldermask_bridge_mm"])
        exp = float(cfg.get("soldermask_expansion_mm", self.MASK_EXPANSION))
        return f"嘉立创官方工艺：阻焊桥最小 {lim:.2f} mm（单边开窗补偿 {exp:.2f} mm）"

    def check(self, geo: Geometry, cfg: dict[str, Any]) -> list[Violation]:
        limit = float(cfg["min_soldermask_bridge_mm"])
        exp = float(cfg.get("soldermask_expansion_mm", self.MASK_EXPANSION))
        out: list[Violation] = []

        by_layer: dict[str, list] = {}
        for pad in geo.pads:
            by_layer.setdefault(pad.layer, []).append(pad)

        for layer, pads in by_layer.items():
            shapes = {p.id: pad_mask_shape(p, exp) for p in pads}
            items = [(p.id, shape_aabb(shapes[p.id])) for p in pads]
            by_id = {p.id: p for p in pads}

            for id_a, id_b in candidate_pairs(items, reach=limit):
                pa, pb = by_id[id_a], by_id[id_b]
                if net_relation(pa.net, pb.net) != "diff":
                    continue
                d = shape_distance(shapes[id_a], shapes[id_b])
                if d >= limit - 1e-12:
                    continue
                out.append(
                    self.violate(
                        f"焊盘 {pa.id}/{pb.id} 之间阻焊桥仅 {d:.3f} mm"
                        f" < 下限 {limit:.3f} mm（层 {layer}，存在连锡风险）",
                        [pa.id, pb.id],
                        cfg,
                        location=Point((pa.x + pb.x) / 2, (pa.y + pb.y) / 2),
                        measured=d,
                        limit=limit,
                        fix_hint=(
                            f"拉开 {pa.id}/{pb.id} 间距，或减小开窗补偿"
                            f"（当前单边 {exp:.3f} mm）"
                        ),
                    )
                )
        return out


@register
class PasteAperture(Rule):
    id = "paste_aperture"
    name = "钢网开窗比"
    default_severity = Severity.COST
    basis = "SMT 工艺：钢网开窗面积比宜在 0.90～1.10，超出易锡珠 / 少锡"
    description = "开窗面积比偏离 1 太远，贴片良率下降（加价 / 返修风险）。"

    def check(self, geo: Geometry, cfg: dict[str, Any]) -> list[Violation]:
        lo = float(cfg["paste_aperture_ratio_min"])
        hi = float(cfg["paste_aperture_ratio_max"])
        out: list[Violation] = []
        for pad in geo.pads:
            if not pad.paste or not pad.is_smd:
                continue
            ratio = pad.paste_ratio
            if ratio is None:
                continue
            if lo <= ratio <= hi:
                continue
            side = "过大（锡珠/桥连风险）" if ratio > hi else "过小（少锡/虚焊风险）"
            out.append(
                self.violate(
                    f"焊盘 {pad.id} 钢网开窗比 {ratio:.2f} {side}"
                    f"，建议区间 [{lo:.2f}, {hi:.2f}]",
                    [pad.id],
                    cfg,
                    location=Point(pad.x, pad.y),
                    measured=ratio,
                    limit=hi if ratio > hi else lo,
                    fix_hint=f"按 {pad.id} 焊盘尺寸调整钢网开窗至 {min(max(ratio, lo), hi):.2f}",
                )
            )
        return out


@register
class SilkOnPad(Rule):
    id = "silk_on_pad"
    name = "丝印压焊盘"
    default_severity = Severity.COST
    basis = "装配工艺：丝印压住焊盘会导致上锡不良 / 字符缺失"
    description = "丝印图元与焊盘开窗相交。"

    def check(self, geo: Geometry, cfg: dict[str, Any]) -> list[Violation]:
        out: list[Violation] = []
        if not geo.silks or not geo.pads:
            return out
        pad_info = [(p, pad_shape(p), shape_aabb(pad_shape(p))) for p in geo.pads]
        for silk in geo.silks:
            sl = str(silk.layer or "top_silk").lower()
            target_side = "bottom" if "bottom" in sl else "top"
            for sshape in silk_shapes(silk):
                sbox = shape_aabb(sshape)
                for pad, pshape, pbox in pad_info:
                    pl = str(pad.layer or "top").lower()
                    is_th = pl in ("through", "multi", "all", "12", "99") or pad.hole_diameter is not None
                    if not is_th and pl != target_side:
                        continue
                    if sbox[2] < pbox[0] or pbox[2] < sbox[0] or sbox[3] < pbox[1] or pbox[3] < sbox[1]:
                        continue
                    if not shape_intersects(sshape, pshape):
                        continue
                    out.append(
                        self.violate(
                            f"丝印 {silk.id} 与焊盘 {pad.id} 相交（层 {silk.layer}）",
                            [silk.id, pad.id],
                            cfg,
                            location=Point(pad.x, pad.y),
                            fix_hint=f"将 {silk.id} 外移或裁掉压盘部分（保持可读）",
                        )
                    )
        return out
