"""过孔环宽规则。"""

from __future__ import annotations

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
        out: list[Violation] = []
        for via in geo.vias:
            ring = via.annular_ring
            if ring >= limit:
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
        # 插件孔焊环检查（嘉立创官方极限：单双面 >=0.18mm，多层 >=0.15mm）
        layers = int(cfg.get("profile_layers", 2))
        pth_lim = float(cfg.get("min_pth_annular_ring_mm", 0.15 if layers >= 4 else 0.18))
        for pad in geo.pads:
            if pad.hole_diameter is None or pad.hole_diameter <= 0:
                continue
            if not pad.plated:
                continue  # NPTH 无铜安装孔没有铜焊环，不进入有铜插件孔焊环检查
            ring = (min(pad.w, pad.h) - pad.hole_diameter) / 2.0
            if ring >= pth_lim - 1e-12:
                continue
            out.append(
                self.violate(
                    f"插件焊盘 {pad.id} 焊环仅 {ring:.3f} mm < 下限 {pth_lim:.3f} mm"
                    f"（焊盘最小边 {min(pad.w, pad.h):.3f} / 孔径 {pad.hole_diameter:.3f}）",
                    [pad.id],
                    cfg,
                    location=Point(pad.x, pad.y),
                    measured=ring,
                    limit=pth_lim,
                    fix_hint=f"增大插件焊盘 {pad.id} 外径至 ≥{pad.hole_diameter + 2 * pth_lim:.3f} mm",
                )
            )
        return out
