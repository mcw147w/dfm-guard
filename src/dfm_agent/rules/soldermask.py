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
    silk_shapes,
)
from ..models import is_through_pad, Geometry, Point, Severity, Violation, copper_relation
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

        by_layer: dict[str, list] = {"top": [], "bottom": []}
        for pad in geo.pads:
            if is_through_pad(pad):
                by_layer["top"].append(pad)
                by_layer["bottom"].append(pad)
            elif pad.layer in ("top", "bottom"):
                by_layer[pad.layer].append(pad)

        seen_pairs: set[tuple[str, str]] = set()
        for layer, pads in by_layer.items():
            if len(pads) < 2:
                continue
            shapes = {p.id: pad_mask_shape(p, exp) for p in pads}
            items = [(p.id, shape_aabb(shapes[p.id])) for p in pads]
            by_id = {p.id: p for p in pads}

            for id_a, id_b in candidate_pairs(items, reach=limit):
                pair_key = (id_a, id_b) if id_a < id_b else (id_b, id_a)
                if pair_key in seen_pairs:
                    continue
                pa, pb = by_id[id_a], by_id[id_b]
                if copper_relation(pa.net, pb.net) != "diff":
                    continue
                d = shape_distance(shapes[id_a], shapes[id_b])
                if d >= limit - 1e-4:
                    continue
                seen_pairs.add(pair_key)
                out.append(
                    self.violate(
                        f"焊盘 {pa.id}/{pb.id} 之间阻焊桥仅 {d:.3f} mm"
                        f" < 下限 {limit:.3f} mm（层 {layer}，存在连锡风险）" + ("（网络未分配，按异网检查）" if (not (pa.net or "").strip() or not (pb.net or "").strip()) else ""),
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

    def format_basis(self, cfg: dict[str, Any] | None = None) -> str:
        if not cfg:
            return self.basis
        lo = float(cfg.get("paste_aperture_ratio_min", 0.90))
        hi = float(cfg.get("paste_aperture_ratio_max", 1.10))
        return f"SMT 工艺：钢网开窗面积比宜在 {lo:.2f}～{hi:.2f}，超出易锡珠 / 少锡"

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
        import math

        out: list[Violation] = []
        if not geo.silks:
            return out
        text_dims = bool(cfg.get("check_silk_text_dims", False))
        min_text_h = float(cfg["min_silk_text_height_mm"])

        # 为焊盘按面建空间网格，避免 O(丝印数 × 焊盘数) 全量扫描
        cell = 4.0
        pad_info: list[tuple[Any, Any, tuple[float, float, float, float]]] = []
        side_grids: dict[str, dict[tuple[int, int], list[int]]] = {"top": {}, "bottom": {}}
        for idx, p in enumerate(geo.pads):
            psh = pad_shape(p)
            pbox = shape_aabb(psh)
            pad_info.append((p, psh, pbox))
            pl = str(p.layer or "top").lower()
            is_th = pl in ("through", "multi", "all", "12", "99") or p.hole_diameter is not None
            sides = ("top", "bottom") if is_th else ((pl,) if pl in ("top", "bottom") else ())
            if not sides:
                continue
            cx0 = math.floor(pbox[0] / cell)
            cx1 = math.floor(pbox[2] / cell)
            cy0 = math.floor(pbox[1] / cell)
            cy1 = math.floor(pbox[3] / cell)
            for sname in sides:
                g = side_grids[sname]
                for cx in range(cx0, cx1 + 1):
                    for cy in range(cy0, cy1 + 1):
                        g.setdefault((cx, cy), []).append(idx)

        margin = 0.15
        for silk in geo.silks:
            sl = str(silk.layer or "top_silk").lower()
            target_side = "bottom" if "bottom" in sl else "top"
            # 矩形丝印可能是器件外框而非字符；字符间距默认只对折线字符检查，
            # 需要严格模式时用 check_silk_text_dims 一并覆盖矩形丝印。
            check_spacing = getattr(silk, "pts", None) is not None or text_dims
            stroke = float(getattr(silk, "stroke", 0.0) or 0.0)
            if 0 < stroke < 0.10 - 1e-12:
                out.append(
                    self.violate(
                        f"丝印 {silk.id} 线宽 {stroke:.3f} mm < 下限 0.100 mm",
                        [silk.id],
                        cfg,
                        location=Point(silk.x, silk.y),
                        measured=stroke,
                        limit=0.10,
                        fix_hint=f"加粗 {silk.id} 丝印线宽至 ≥0.10 mm",
                    )
                )
            if (getattr(silk, "is_text", False) or text_dims) and getattr(silk, "pts", None) is None and 0 < silk.h < min_text_h - 1e-12:
                out.append(
                    self.violate(
                        f"丝印 {silk.id} 字高 {silk.h:.3f} mm < 下限 {min_text_h:.3f} mm",
                        [silk.id],
                        cfg,
                        location=Point(silk.x, silk.y),
                        measured=silk.h,
                        limit=min_text_h,
                        fix_hint=f"增高 {silk.id} 字符至 ≥{min_text_h:.2f} mm，或改用矢量字体",
                    )
                )
            grid = side_grids[target_side]
            for sshape in silk_shapes(silk):
                sbox = shape_aabb(sshape)
                seen_pad_idx: set[int] = set()
                cx0 = math.floor((sbox[0] - margin) / cell)
                cx1 = math.floor((sbox[2] + margin) / cell)
                cy0 = math.floor((sbox[1] - margin) / cell)
                cy1 = math.floor((sbox[3] + margin) / cell)
                cand_idxs: list[int] = []
                for cx in range(cx0, cx1 + 1):
                    for cy in range(cy0, cy1 + 1):
                        for pidx in grid.get((cx, cy), ()):
                            if pidx not in seen_pad_idx:
                                seen_pad_idx.add(pidx)
                                cand_idxs.append(pidx)
                cand_idxs.sort()
                for pidx in cand_idxs:
                    pad, pshape, pbox = pad_info[pidx]
                    if (sbox[2] < pbox[0] - margin or pbox[2] < sbox[0] - margin
                            or sbox[3] < pbox[1] - margin or pbox[3] < sbox[1] - margin):
                        continue
                    d = shape_distance(sshape, pshape)
                    if d <= 1e-9:
                        out.append(
                            self.violate(
                                f"丝印 {silk.id} 与焊盘 {pad.id} 相交（层 {silk.layer}）",
                                [silk.id, pad.id],
                                cfg,
                                location=Point(pad.x, pad.y),
                                fix_hint=f"将 {silk.id} 外移或裁掉压盘部分（保持可读）",
                            )
                        )
                    elif check_spacing and d < 0.15 - 1e-12:
                        out.append(
                            self.violate(
                                f"丝印 {silk.id} 距焊盘 {pad.id} 仅 {d:.3f} mm < 0.150 mm",
                                [silk.id, pad.id],
                                cfg,
                                location=Point(pad.x, pad.y),
                                measured=d,
                                limit=0.15,
                                fix_hint=f"将 {silk.id} 外移，确保距焊盘 ≥0.15 mm",
                            )
                        )
        return out
