"""过孔环宽规则。"""

from __future__ import annotations

import math

from typing import Any

from ..models import Geometry, Point, Severity, Violation
from .base import Rule, register


@register
class ViaAnnularRing(Rule):
    id = "via_annular_ring"
    name = "过孔环宽"
    default_severity = Severity.MORTAL
    basis = "嘉立创官方工艺：过孔外径须比内径大 ≥0.10 mm（即单边环宽 ≥0.05 mm，最小 0.15/0.25 mm 合规）"
    description = "环宽 =（外径 - 孔径）/ 2，不足会导致孔壁破环/断铜。"

    def format_basis(self, cfg: dict[str, Any] | None = None) -> str:
        if not cfg:
            return self.basis
        lim = float(cfg["min_annular_ring_mm"])
        return f"嘉立创官方工艺：过孔外径须比内径大 ≥{lim * 2:.2f} mm（单边环宽 ≥{lim:.3f} mm）"

    def check(self, geo: Geometry, cfg: dict[str, Any]) -> list[Violation]:
        limit = float(cfg["min_annular_ring_mm"])
        min_via_drill = float(cfg["min_via_drill_mm"])
        min_via_pad = float(cfg["min_via_pad_mm"])
        out: list[Violation] = []
        for via in geo.vias:
            if via.drill < min_via_drill - 1e-12:
                out.append(
                    self.violate(
                        f"过孔 {via.id} 孔径 {via.drill:.3f} mm < 官方最小钻孔下限 {min_via_drill:.3f} mm",
                        [via.id],
                        cfg,
                        location=Point(via.x, via.y),
                        measured=via.drill,
                        limit=min_via_drill,
                        fix_hint=f"将 {via.id} 孔径增至 ≥{min_via_drill:.3f} mm（外径同步 ≥{max(min_via_pad, min_via_drill + 2 * limit):.3f} mm）",
                    )
                )
                continue
            if via.pad < min_via_pad - 1e-12:
                out.append(
                    self.violate(
                        f"过孔 {via.id} 外径 {via.pad:.3f} mm < 官方最小外径下限 {min_via_pad:.3f} mm",
                        [via.id],
                        cfg,
                        location=Point(via.x, via.y),
                        measured=via.pad,
                        limit=min_via_pad,
                        fix_hint=f"将 {via.id} 外径扩至 ≥{min_via_pad:.3f} mm",
                    )
                )
                continue
            ring = via.annular_ring
            if ring >= limit - 1e-12:
                continue
            out.append(
                self.violate(
                    f"过孔 {via.id} 环宽 {ring:.3f} mm < 下限 {limit:.3f} mm"
                    f"（外径 {via.pad:.3f} / 孔径 {via.drill:.3f}）",
                    [via.id],
                    cfg,
                    location=Point(via.x, via.y),
                    measured=ring,
                    limit=limit,
                    fix_hint=(
                        f"将 {via.id} 外径扩至 {via.drill + 2 * limit:.3f} mm，"
                        f"或孔径缩至 {via.pad - 2 * limit:.3f} mm"
                    ),
                )
            )
        # 插件孔焊环与槽孔检查：优先根据真实板层栈推导层数，避免 4/6 层板在默认配置下误按 2 层判
        stack_layers = len(geo.board.layer_stack) if geo.board.layer_stack else 2
        if "profile_layers" in cfg:
            layers = int(cfg["profile_layers"])
            pth_lim = float(cfg.get("min_pth_annular_ring_mm", 0.15 if layers >= 4 else 0.18))
        else:
            layers = max(2, stack_layers)
            pth_lim = 0.15 if layers >= 4 else float(cfg.get("min_pth_annular_ring_mm", 0.18))
        npth_ring_lim = float(cfg["min_npth_annular_ring_mm"])
        for pad in geo.pads:
            if pad.hole_diameter is None or pad.hole_diameter <= 0:
                continue
            # 槽孔最小槽宽/槽长检查（官方 standards.ts：无铜槽宽 >=1.0；有铜槽双面 0.5/1.0，多层 0.35/0.70）
            if pad.hole_length is not None and pad.hole_length > pad.hole_diameter + 1e-6:
                if not pad.plated:
                    min_sw = 1.00
                    if pad.hole_diameter < min_sw - 1e-12:
                        out.append(
                            self.violate(
                                f"无铜槽孔 {pad.id} 槽宽 {pad.hole_diameter:.3f} mm < 官方下限 {min_sw:.3f} mm",
                                [pad.id],
                                cfg,
                                location=Point(pad.x, pad.y),
                                measured=pad.hole_diameter,
                                limit=min_sw,
                                fix_hint=f"加宽无铜槽孔 {pad.id} 至 ≥{min_sw:.2f} mm",
                            )
                        )
                else:
                    min_sw, min_sl = (0.35, 0.70) if layers >= 4 else (0.50, 1.00)
                    if pad.hole_diameter < min_sw - 1e-12 or pad.hole_length < min_sl - 1e-12:
                        out.append(
                            self.violate(
                                f"有铜槽孔 {pad.id} 尺寸 {pad.hole_diameter:.3f}×{pad.hole_length:.3f} mm "
                                f"< 官方下限 {min_sw:.2f}×{min_sl:.2f} mm（{layers} 层）",
                                [pad.id],
                                cfg,
                                location=Point(pad.x, pad.y),
                                measured=min(pad.hole_diameter, pad.hole_length),
                                limit=min_sw if pad.hole_diameter < min_sw - 1e-12 else min_sl,
                                fix_hint=f"调整槽孔 {pad.id} 至 ≥{min_sw:.2f}×{min_sl:.2f} mm",
                            )
                        )
            if pad.hole_length and pad.hole_length > pad.hole_diameter + 1e-6:
                # 在焊盘局部坐标系下对任意斜角槽孔端圆做精确解析内距计算（与 geometry_engine.pad_hole_shape 口径一致）
                hang = float(getattr(pad, "hole_angle", 0.0) or 0.0)
                if abs(hang) < 1e-9 and pad.h > pad.w + 1e-6:
                    hang = 90.0
                rad = math.radians(hang)
                half_span = (pad.hole_length - pad.hole_diameter) * 0.5
                ex = abs(half_span * math.cos(rad))
                ey = abs(half_span * math.sin(rad))
                hr = pad.hole_diameter * 0.5
                shp = str(getattr(pad, "shape", "rect") or "rect").lower()
                if shp == "circle":
                    ring = min(pad.w, pad.h) * 0.5 - (half_span + hr)
                elif shp in ("obround", "oval"):
                    # 跑道外轮廓：长轴半长 L_half、端圆半径 R_out
                    if pad.w >= pad.h:
                        r_out = pad.h * 0.5
                        seg_half = (pad.w - pad.h) * 0.5
                        # 端圆中心 (ex, ey) 到跑道中心线段 [(-seg_half,0), (seg_half,0)] 的距离
                        dx_c = max(0.0, ex - seg_half)
                        dist_to_axis = math.hypot(dx_c, ey)
                    else:
                        r_out = pad.w * 0.5
                        seg_half = (pad.h - pad.w) * 0.5
                        dy_c = max(0.0, ey - seg_half)
                        dist_to_axis = math.hypot(ex, dy_c)
                    ring = r_out - dist_to_axis - hr
                else:
                    # 矩形/其他焊盘：局部坐标边界 ±w/2, ±h/2
                    ring = min(pad.w * 0.5 - ex - hr, pad.h * 0.5 - ey - hr)
            else:
                ring = (min(pad.w, pad.h) - pad.hole_diameter) / 2.0
            if not pad.plated:
                # 纯无铜安装孔（无铜环，ring <= 0）合法；若无铜孔外包了铜环，官方要求单边环宽 >= 0.45 mm
                if ring > 1e-4 and ring < npth_ring_lim - 1e-12:
                    out.append(
                        self.violate(
                            f"无铜插件孔 {pad.id} 铜环宽 {ring:.3f} mm < 官方下限 {npth_ring_lim:.3f} mm"
                            f"（焊盘最小边 {min(pad.w, pad.h):.3f} / 孔径 {pad.hole_diameter:.3f}）",
                            [pad.id],
                            cfg,
                            location=Point(pad.x, pad.y),
                            measured=ring,
                            limit=npth_ring_lim,
                            fix_hint=f"将无铜孔 {pad.id} 铜环增至 ≥{npth_ring_lim:.2f} mm，或去掉无铜孔铜环",
                        )
                    )
                continue
            if getattr(pad, "plating_unknown", False) and ring <= 1e-4:
                out.append(
                    self.violate(
                        f"插件孔 {pad.id} 环宽为 {ring:.3f} mm（镀层未知，已按无铜孔放行，请确认是否为 NPTH 安装孔）",
                        [pad.id],
                        cfg,
                        severity=Severity.DELAY,
                        location=Point(pad.x, pad.y),
                        measured=ring,
                        limit=pth_lim,
                        fix_hint=f"若 {pad.id} 为无铜安装孔请标记 plated=false；若为 PTH 需增大焊盘外径至 ≥{pad.hole_diameter + 2 * pth_lim:.3f} mm",
                    )
                )
                continue
            if ring >= pth_lim - 1e-12:
                continue
            if pad.hole_length and pad.hole_length > pad.hole_diameter + 1e-6:
                req_short = pad.hole_diameter + 2 * pth_lim
                req_long = pad.hole_length + 2 * pth_lim
                hint = f"增大槽孔焊盘 {pad.id} 外廓至短边 ≥{req_short:.3f} mm、长边 ≥{req_long:.3f} mm"
            else:
                hint = f"增大插件焊盘 {pad.id} 外径至 ≥{pad.hole_diameter + 2 * pth_lim:.3f} mm"
            out.append(
                self.violate(
                    f"插件焊盘 {pad.id} 焊环仅 {ring:.3f} mm < 下限 {pth_lim:.3f} mm"
                    f"（焊盘最小边 {min(pad.w, pad.h):.3f} / 孔径 {pad.hole_diameter:.3f}）",
                    [pad.id],
                    cfg,
                    location=Point(pad.x, pad.y),
                    measured=ring,
                    limit=pth_lim,
                    fix_hint=hint,
                )
            )
        return out
