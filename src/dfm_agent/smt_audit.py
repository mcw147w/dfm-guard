"""嘉立创 SMT 贴片可制造性预审模块（工艺边夹持区避让、细间距钢网厚度推荐与炉前检查清单）。

零外部依赖，直接基于 Geometry 焊盘坐标与尺寸进行确定性空间审计：
  1. SMT 导轨夹持区（板边 < rail_mm）器件焊盘干涉风险
  2. 细间距 IC（pitch <= 0.50mm）识别与最优激光钢网厚度推荐（0.10 / 0.12 / 0.15mm）
  3. 工艺边定位孔、L 形防反 Mark 点与回流焊炉前自查清单
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

from .config import load_jlc_spec_2026
from .models import Geometry

_SMT_SPEC_FALLBACK = {
    "yinyang_saving_usd": 33.77,
    "min_assembly_fee_per_board_usd": 0.48,
}


def _smt_spec() -> dict[str, Any]:
    loaded = load_jlc_spec_2026().get("smt_pcba")
    spec = dict(_SMT_SPEC_FALLBACK)
    if isinstance(loaded, dict):
        spec.update(loaded)
    return spec


def _pad_side(layer: str) -> str | None:
    compact = "".join(ch for ch in str(layer or "").lower() if ch.isalnum())
    if compact in ("top", "toplayer", "fcu", "l1"):
        return "top"
    if compact in ("bottom", "bottomlayer", "bcu", "l2"):
        return "bottom"
    return None


@dataclass
class SmtAuditResult:
    """SMT 贴片可制造性预审结果。"""

    board_w: float
    board_h: float
    rail_mm: float
    cut: str
    pad_count: int
    edge_clamp_risk_pads: list[dict[str, Any]] = field(default_factory=list)
    min_pad_pitch_mm: float | None = None
    fine_pitch_pairs: int = 0
    recommended_stencil_mm: float = 0.12
    stencil_reason: str = ""
    readiness_score: int = 100
    checklist: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "board": {"w": round(self.board_w, 2), "h": round(self.board_h, 2)},
            "rail_mm": self.rail_mm,
            "cut": self.cut,
            "pad_count": self.pad_count,
            "edge_clamp_risk_count": len(self.edge_clamp_risk_pads),
            "edge_clamp_risk_pads": self.edge_clamp_risk_pads[:20],
            "min_pad_pitch_mm": round(self.min_pad_pitch_mm, 3) if self.min_pad_pitch_mm is not None else None,
            "fine_pitch_pairs": self.fine_pitch_pairs,
            "recommended_stencil_mm": self.recommended_stencil_mm,
            "stencil_reason": self.stencil_reason,
            "readiness_score": self.readiness_score,
            "checklist": list(self.checklist),
            "warnings": list(self.warnings),
        }


def audit_smt_readiness(
    geo: Geometry,
    *,
    rail_mm: float = 5.0,
    cut: str = "vcut",
    clamp_keepout_mm: float = 3.0,
) -> SmtAuditResult:
    """对 Geometry 执行确定性 SMT 贴片可制造性审计。"""
    bw = float(geo.board.width)
    bh = float(geo.board.height)
    pads = list(geo.pads)

    # 1. 扫描贴片轨道夹持区（默认距上下/左右板边 < clamp_keepout_mm，且未加工艺边时风险最高）
    edge_risks: list[dict[str, Any]] = []
    if bw > 0 and bh > 0:
        for p in pads:
            rx = p.w * 0.5
            ry = p.h * 0.5
            d_left = p.x - rx
            d_right = bw - (p.x + rx)
            d_bottom = p.y - ry
            d_top = bh - (p.y + ry)
            min_edge = min(d_left, d_right, d_bottom, d_top)
            if min_edge < clamp_keepout_mm:
                edge_risks.append({
                    "id": p.id,
                    "net": p.net,
                    "layer": p.layer,
                    "x": round(p.x, 3),
                    "y": round(p.y, 3),
                    "edge_clearance_mm": round(min_edge, 3),
                })

    # 2. 空间网格加速计算最小焊盘中心距（仅统计相邻 <= 1.2mm 的同层异网/同封装焊盘对）
    cell = 1.2
    grid: dict[tuple[str, int, int], list[Any]] = {}
    for p in pads:
        gx = int(math.floor(p.x / cell))
        gy = int(math.floor(p.y / cell))
        grid.setdefault((p.layer, gx, gy), []).append(p)

    min_pitch: float | None = None
    fine_pairs = 0
    seen_pairs: set[tuple[str, str]] = set()
    for (layer, gx, gy), bucket in grid.items():
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                nb = grid.get((layer, gx + dx, gy + dy))
                if not nb:
                    continue
                for a in bucket:
                    for b in nb:
                        if a.id >= b.id:
                            continue
                        key = (a.id, b.id)
                        if key in seen_pairs:
                            continue
                        dist = math.hypot(a.x - b.x, a.y - b.y)
                        if dist < 0.05 or dist > 1.2:
                            continue
                        seen_pairs.add(key)
                        if min_pitch is None or dist < min_pitch:
                            min_pitch = dist
                        if dist <= 0.55:
                            fine_pairs += 1

    # 3. 激光钢网厚度推荐
    if min_pitch is not None and min_pitch <= 0.45:
        stencil_mm = 0.10
        stencil_reason = f"检测到超细间距焊盘（最小中心距 {min_pitch:.2f} mm ≤ 0.45 mm），推荐 0.10 mm 激光钢网防连锡"
    elif min_pitch is not None and min_pitch <= 0.65:
        stencil_mm = 0.12
        stencil_reason = f"检测到细间距 IC（最小中心距 {min_pitch:.2f} mm），推荐标准 0.12 mm 钢网兼顾下锡与防桥连"
    else:
        stencil_mm = 0.12
        stencil_reason = "未发现 ≤0.5mm 超细间距器件，默认采用嘉立创标准 0.12 mm 激光钢网"

    warnings: list[str] = []
    smt_spec = _smt_spec()
    has_top_smt = any(p.is_smd and _pad_side(p.layer) == "top" for p in pads)
    has_bottom_smt = any(p.is_smd and _pad_side(p.layer) == "bottom" for p in pads)
    score = 100
    if edge_risks:
        score -= min(30, 10 + len(edge_risks))
        if rail_mm < 5.0:
            warnings.append(
                f"板边 {clamp_keepout_mm:.1f}mm 夹持区内有 {len(edge_risks)} 个焊盘，且当前工艺边 {rail_mm:.1f}mm < 5.0mm，强烈建议拼板加 5mm 工艺边防止 SMT 轨道压损器件"
            )
        else:
            warnings.append(
                f"板边 {clamp_keepout_mm:.1f}mm 内有 {len(edge_risks)} 个焊盘（已配置 {rail_mm:.1f}mm 工艺边保护，分板时注意 V-CUT 应力）"
            )
    if fine_pairs > 0:
        score -= min(20, 5 + fine_pairs // 4)
        warnings.append(
            f"存在 {fine_pairs} 对 ≤0.55mm 细间距焊盘，建议优先选用沉金（ENIG）表面处理并启用 0.10~0.12mm 钢网"
        )
    yinyang_saving = float(smt_spec.get("yinyang_saving_usd", 33.77))
    if has_top_smt and has_bottom_smt:
        warnings.append(
            f"检测到 TOP/BOTTOM 双面 SMT 贴片，阴阳拼（panelize --yin-yang）可省 1 次开机+钢网费 "
            f"${yinyang_saving:.2f}/批"
        )
    min_assembly_fee = float(smt_spec.get("min_assembly_fee_per_board_usd", 0.48))
    if bw < 20.0 or bh < 20.0:
        score -= 15
        warnings.append(f"单板尺寸 {bw:.1f}×{bh:.1f}mm 过小，SMT 机器无法单板夹持，必须拼板至 ≥70×70mm 并加工艺边")
        warnings.append(
            f"小批量超小板单板贴片费低于 ${min_assembly_fee:.2f}/片时会补收差额，建议拼板规避"
        )

    score = max(35, min(100, score))
    checklist = [
        f"激光钢网厚度：{stencil_mm:.2f} mm（{stencil_reason}）",
        f"工艺边规格：建议 ≥5.0 mm（含 4×Ø2.0mm 定位孔 + 3×Ø1.0mm L 形防反 Mark 点）",
        f"分板工艺核对：{cut.upper()}（高敏 MLCC 电容距 V-CUT 线建议 ≥2.0 mm，防止分板应力裂纹）",
        "坐标文件与 BOM：导出前核对 0° 封装方向与立创商城 LCSC 编号（Cxxxxxxx）一一对应",
    ]
    if has_top_smt and has_bottom_smt:
        checklist.append(
            f"双面 SMT：评估 1:1 阴阳拼，单批可省开机+钢网费 ${yinyang_saving:.2f}（panelize --yin-yang）"
        )
    if bw < 20.0 or bh < 20.0:
        checklist.append(
            f"超小板：拼板至标准整板，规避 ${min_assembly_fee:.2f}/片 的单板最低贴片费补收"
        )

    return SmtAuditResult(
        board_w=bw,
        board_h=bh,
        rail_mm=rail_mm,
        cut=cut,
        pad_count=len(pads),
        edge_clamp_risk_pads=edge_risks,
        min_pad_pitch_mm=min_pitch,
        fine_pitch_pairs=fine_pairs,
        recommended_stencil_mm=stencil_mm,
        stencil_reason=stencil_reason,
        readiness_score=score,
        checklist=checklist,
        warnings=warnings,
    )
