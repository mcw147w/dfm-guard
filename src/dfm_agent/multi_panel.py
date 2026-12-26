"""多板混拼（Multi-board Panelization）与 Guillotine 贯通 V-CUT 求解器。

## 工业依据（嘉立创公开拼板规范，2026-12-12 复核）

1. 嘉立创免费代拼仅支持「同款同向顺拼」，不同款混拼需用户自行排布后下单；
2. 文件内多款混拼通常要求：款式 <= 5 款，整板外框 <= 200×200 mm；
3. 板厚与拼板尺寸建议上限：0.6mm -> 100×100mm；0.8~1.2mm -> 200×200mm；1.6mm -> 300×300mm；
4. V-CUT 硬约束：只能走直线且必须从头到尾**贯通整板**（不可中途跳刀），且拼板总尺寸 >= 70×70mm；
   若混拼排布中存在被相邻子板阻挡的内部切线，则不可纯 V-CUT，需切换为邮票孔/铣槽（间距 1.6/2.0mm）。
"""

from __future__ import annotations

import html
from dataclasses import dataclass, field
from typing import Any

from .config import load_jlc_spec_2026
from .panelize import CutType, JLC_SPECIAL_MAX_MM, min_rail_mm

# 嘉立创多款混拼默认约束
JLC_MULTI_MAX_KINDS = 5
JLC_MULTI_MAX_SIZE_MM = 200.0
JLC_VCUT_MIN_MM = 70.0
JLC_VCUT_MIN_THICKNESS_MM = 0.6
_THICKNESS_PANEL_FALLBACK = ((0.6, 100.0), (1.2, 200.0), (1.6, 300.0))


def thickness_max_panel_mm(thickness_mm: float) -> float:
    """按 2026 规范表的板厚档位返回拼板最大边长；文件缺失时回退内置档位。"""
    table = load_jlc_spec_2026().get("pcb_fabrication", {}).get("thickness_max_panel_mm")
    tiers: list[tuple[float, float]] = []
    if isinstance(table, dict):
        for raw_thickness, raw_limit in table.items():
            try:
                tiers.append((float(raw_thickness), float(raw_limit)))
            except (TypeError, ValueError):
                continue
    if not tiers:
        tiers = list(_THICKNESS_PANEL_FALLBACK)
    tiers.sort()
    for tier_thickness, limit in tiers:
        if thickness_mm <= tier_thickness + 1e-6:
            return limit
    return tiers[-1][1]


def thickness_panel_limit_warnings(
    panel_w: float,
    panel_h: float,
    thickness_mm: float,
) -> list[str]:
    """按板厚上限校验拼板外框，合规时返回空列表。"""
    t_max = thickness_max_panel_mm(thickness_mm)
    if panel_w > t_max + 1e-6 or panel_h > t_max + 1e-6:
        return [
            f"板厚 {thickness_mm:g}mm 对应嘉立创拼板建议上限 {t_max:.0f}×{t_max:.0f}mm"
            f"（当前 {panel_w:.1f}×{panel_h:.1f}mm，过薄易变形）"
        ]
    return []


@dataclass
class BoardItem:
    """待混拼的一种单板规格。"""

    name: str
    w: float
    h: float
    qty: int = 1
    allow_rotate: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "w": round(self.w, 3),
            "h": round(self.h, 3),
            "qty": self.qty,
            "allow_rotate": self.allow_rotate,
        }


@dataclass
class PlacedBoard:
    """混拼中一块已落位子板（坐标原点为拼板左下角，已含工艺边偏移）。"""

    name: str
    instance: int
    x: float
    y: float
    w: float
    h: float
    rotated: bool
    color_index: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "instance": self.instance,
            "x": round(self.x, 3),
            "y": round(self.y, 3),
            "w": round(self.w, 3),
            "h": round(self.h, 3),
            "rotated": self.rotated,
        }


@dataclass
class CutLine:
    """混拼内部一条分板切线及其 V-CUT 贯通可行性判定。"""

    orientation: str      # "v" 垂直 | "h" 水平
    position: float       # 相对拼板左下角原点坐标（mm）
    through_panel: bool   # 是否可从头到尾无障碍贯通整板而不切穿任何子板
    blocked_by: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "orientation": self.orientation,
            "position": round(self.position, 3),
            "through_panel": self.through_panel,
            "blocked_by": list(self.blocked_by),
        }


@dataclass
class MultiPanelResult:
    """多板混拼求解结果。"""

    ok: bool
    placements: list[PlacedBoard] = field(default_factory=list)
    cuts: list[CutLine] = field(default_factory=list)
    panel_w: float = 0.0
    panel_h: float = 0.0
    rail: float = 5.0
    spacing: float = 0.0
    cut: str = "vcut"
    utilization: float = 0.0
    usable_utilization: float = 0.0
    within_100x100: bool = False
    full_vcut_feasible: bool = False
    recommended_cut: str = "vcut"
    warnings: list[str] = field(default_factory=list)
    unplaced: list[str] = field(default_factory=list)
    cost_comparison: dict[str, Any] = field(default_factory=dict)
    stamp_fallback: dict[str, Any] | None = None
    edge_conflicts: list[dict[str, Any]] = field(default_factory=list)
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "reason": self.reason,
            "panel_w": round(self.panel_w, 3),
            "panel_h": round(self.panel_h, 3),
            "rail": round(self.rail, 3),
            "spacing": round(self.spacing, 3),
            "cut": self.cut,
            "utilization": round(self.utilization, 4),
            "usable_utilization": round(self.usable_utilization, 4),
            "within_100x100": self.within_100x100,
            "full_vcut_feasible": self.full_vcut_feasible,
            "recommended_cut": self.recommended_cut,
            "warnings": list(self.warnings),
            "unplaced": list(self.unplaced),
            "cost_comparison": dict(self.cost_comparison),
            "stamp_fallback": dict(self.stamp_fallback) if self.stamp_fallback else None,
            "edge_conflicts": list(self.edge_conflicts),
            "placements": [p.to_dict() for p in self.placements],
            "cuts": [c.to_dict() for c in self.cuts],
        }


def parse_board_spec(spec_str: str) -> BoardItem:
    """解析 CLI 字符串 'Name:WxH[:Qty]'，例如 'MCU:50x40:1' 或 'Sensor:25x20:2'。"""
    parts = [p.strip() for p in spec_str.split(":")]
    if len(parts) < 2 or len(parts) > 3:
        raise ValueError(f"板规格格式应为 Name:WxH[:Qty]，收到: {spec_str!r}")
    name = parts[0]
    dim = parts[1].lower().replace("*", "x")
    if "x" not in dim:
        raise ValueError(f"尺寸格式应为 WxH（单位 mm），收到: {parts[1]!r}")
    w_s, h_s = dim.split("x", 1)
    w, h = float(w_s), float(h_s)
    qty = int(parts[2]) if len(parts) == 3 and parts[2] else 1
    if w <= 0 or h <= 0 or qty <= 0:
        raise ValueError(f"板尺寸与数量必须为正: {spec_str!r}")
    return BoardItem(name=name, w=w, h=h, qty=qty)


@dataclass
class _FreeRect:
    x: float
    y: float
    w: float
    h: float


def _guillotine_pack(
    expanded: list[tuple[str, int, float, float, bool, int]],
    usable_w: float,
    usable_h: float,
    spacing: float,
    split_mode: str,
) -> tuple[list[PlacedBoard], list[str]]:
    """确定性 Guillotine Best-Short-Side-Fit (BSSF) 2D 装箱。

    通过给每个子板预留右侧与上侧 spacing 膨胀量实现严格板间距，
    并在边界处允许贴紧 usable_w / usable_h（不浪费最外侧多余 spacing）。
    """
    free_rects: list[_FreeRect] = [_FreeRect(0.0, 0.0, usable_w, usable_h)]
    placed: list[PlacedBoard] = []
    unplaced: list[str] = []

    for name, inst, bw, bh, allow_rot, cidx in expanded:
        best_score: tuple[float, float, float, float] | None = None
        best_idx = -1
        best_rot = False
        best_dims = (bw, bh)

        orientations = [(bw, bh, False)]
        if allow_rot and abs(bw - bh) > 1e-9:
            orientations.append((bh, bw, True))

        for fi, fr in enumerate(free_rects):
            for ow, oh, is_rot in orientations:
                if ow <= fr.w + 1e-9 and oh <= fr.h + 1e-9:
                    rem_w = fr.w - ow
                    rem_h = fr.h - oh
                    short_side = min(rem_w, rem_h)
                    long_side = max(rem_w, rem_h)
                    # BSSF 优先，并列时偏向左下紧凑（减少外包络）
                    score = (short_side, long_side, fr.y, fr.x)
                    if best_score is None or score < best_score:
                        best_score = score
                        best_idx = fi
                        best_rot = is_rot
                        best_dims = (ow, oh)

        if best_idx < 0:
            unplaced.append(f"{name}#{inst}")
            continue

        fr = free_rects.pop(best_idx)
        ow, oh = best_dims
        placed.append(PlacedBoard(
            name=name, instance=inst,
            x=fr.x, y=fr.y, w=ow, h=oh,
            rotated=best_rot, color_index=cidx,
        ))

        # 扣掉子板与 spacing 后的剩余自由矩形切分（Guillotine 直线切分）
        rw = fr.w - ow - spacing
        rh = fr.h - oh - spacing

        if split_mode == "sas":
            # Short Axis Split：沿较短剩余边方向切分
            horizontal_split = (fr.w - ow) <= (fr.h - oh)
        else:
            # Long Axis Split：沿较长剩余边方向切分
            horizontal_split = (fr.w - ow) > (fr.h - oh)

        if horizontal_split:
            # 上方整条 + 右侧与当前板等高区域
            if rh > 1e-6:
                free_rects.append(_FreeRect(fr.x, fr.y + oh + spacing, fr.w, rh))
            if rw > 1e-6:
                free_rects.append(_FreeRect(fr.x + ow + spacing, fr.y, rw, oh))
        else:
            # 右侧整条 + 上方与当前板等宽区域
            if rw > 1e-6:
                free_rects.append(_FreeRect(fr.x + ow + spacing, fr.y, rw, fr.h))
            if rh > 1e-6:
                free_rects.append(_FreeRect(fr.x, fr.y + oh + spacing, ow, rh))

    return placed, unplaced


def _analyze_through_cuts(
    placements: list[PlacedBoard],
    rail: float,
    panel_w: float,
    panel_h: float,
) -> list[CutLine]:
    """提取所有内部子板边界线，逐条判定是否能无障碍贯通整板做 V-CUT。"""
    if len(placements) <= 1:
        return []

    eps = 1e-4
    inner_left = rail
    inner_right = panel_w - rail
    inner_bottom = rail
    inner_top = panel_h - rail

    v_coords: set[float] = set()
    h_coords: set[float] = set()

    for p in placements:
        for vx in (p.x, p.x + p.w):
            if inner_left + eps < vx < inner_right - eps:
                v_coords.add(round(vx, 3))
        for hy in (p.y, p.y + p.h):
            if inner_bottom + eps < hy < inner_top - eps:
                h_coords.add(round(hy, 3))

    cuts: list[CutLine] = []
    for vx in sorted(v_coords):
        blockers = [
            f"{p.name}#{p.instance}"
            for p in placements
            if p.x + eps < vx < p.x + p.w - eps
        ]
        cuts.append(CutLine(
            orientation="v",
            position=vx,
            through_panel=(len(blockers) == 0),
            blocked_by=blockers,
        ))
    for hy in sorted(h_coords):
        blockers = [
            f"{p.name}#{p.instance}"
            for p in placements
            if p.y + eps < hy < p.y + p.h - eps
        ]
        cuts.append(CutLine(
            orientation="h",
            position=hy,
            through_panel=(len(blockers) == 0),
            blocked_by=blockers,
        ))
    return cuts


def solve_multi_board(
    items: list[BoardItem],
    max_w: float = JLC_MULTI_MAX_SIZE_MM,
    max_h: float = JLC_MULTI_MAX_SIZE_MM,
    rail: float = 5.0,
    spacing: float = 0.0,
    cut: CutType = CutType.VCUT,
    thickness_mm: float = 1.6,
    price_per_m2: float = 410.0,
    _compute_fallback: bool = True,
    cfg: dict[str, Any] | None = None,
) -> MultiPanelResult:
    """多板混拼 Guillotine 求解器：支持 V-CUT 贯通可行性判定与分板工艺自动推荐。"""
    if not items:
        return MultiPanelResult(ok=False, reason="未提供任何待混拼单板")
    if max_w <= 0 or max_h <= 0 or rail < 0:
        return MultiPanelResult(ok=False, reason="拼板上限或工艺边参数非法")

    rail_limit = min_rail_mm(cfg)
    usable_w = max_w - 2 * rail
    usable_h = max_h - 2 * rail
    if usable_w <= 0 or usable_h <= 0:
        return MultiPanelResult(ok=False, reason="工艺边已占满拼板，无可用区")

    # 展开待装箱矩形
    raw_expanded: list[tuple[str, int, float, float, bool, int]] = []
    for cidx, it in enumerate(items):
        if it.w <= 0 or it.h <= 0 or it.qty <= 0:
            return MultiPanelResult(ok=False, reason=f"单板 {it.name} 尺寸或数量非法")
        for k in range(1, it.qty + 1):
            raw_expanded.append((it.name, k, it.w, it.h, it.allow_rotate, cidx))

    # 4 种确定性排序 × 2 种 Guillotine 切分策略 = 8 组候选择优
    orders = [
        sorted(raw_expanded, key=lambda x: -(x[2] * x[3])),
        sorted(raw_expanded, key=lambda x: -max(x[2], x[3])),
        sorted(raw_expanded, key=lambda x: (-x[3], -x[2])),
        sorted(raw_expanded, key=lambda x: (-x[2], -x[3])),
    ]

    best_tuple = None
    best_res: MultiPanelResult | None = None

    for seq in orders:
        for split_mode in ("sas", "las"):
            placed_rel, unplaced = _guillotine_pack(
                seq, usable_w, usable_h, spacing, split_mode,
            )
            if not placed_rel:
                continue

            # 平移加上工艺边 rail
            placed = [
                PlacedBoard(
                    name=p.name, instance=p.instance,
                    x=round(p.x + rail, 3), y=round(p.y + rail, 3),
                    w=round(p.w, 3), h=round(p.h, 3),
                    rotated=p.rotated, color_index=p.color_index,
                )
                for p in placed_rel
            ]
            inner_w = max(p.x + p.w for p in placed) - rail
            inner_h = max(p.y + p.h for p in placed) - rail
            pw = round(inner_w + 2 * rail, 3)
            ph = round(inner_h + 2 * rail, 3)

            board_area = sum(p.w * p.h for p in placed)
            panel_area = pw * ph
            usable_area = inner_w * inner_h
            util = round(board_area / panel_area, 4) if panel_area else 0.0
            u_util = round(board_area / usable_area, 4) if usable_area else 0.0
            within_100 = (
                pw <= JLC_SPECIAL_MAX_MM + 1e-6 and ph <= JLC_SPECIAL_MAX_MM + 1e-6
            )

            cuts = _analyze_through_cuts(placed, rail, pw, ph)
            blocked_cuts = [c for c in cuts if not c.through_panel]
            size_vcut_ok = (
                len(placed) <= 1
                or (pw >= JLC_VCUT_MIN_MM - 1e-6 and ph >= JLC_VCUT_MIN_MM - 1e-6)
            )
            thickness_vcut_ok = thickness_mm >= JLC_VCUT_MIN_THICKNESS_MM - 1e-6
            full_vcut = (len(blocked_cuts) == 0) and size_vcut_ok and thickness_vcut_ok

            # 择优排序键：全装下优先 -> 卡100x100优先 -> (若选V-CUT)全贯通优先 -> 总面积最小
            score_key = (
                len(unplaced),
                not within_100,
                (not full_vcut) if cut == CutType.VCUT else False,
                round(panel_area, 2),
                -util,
            )

            if best_tuple is None or score_key < best_tuple:
                best_tuple = score_key
                warnings: list[str] = []
                if len(items) > JLC_MULTI_MAX_KINDS:
                    warnings.append(
                        f"当前混拼 {len(items)} 款，超出嘉立创文件内混拼常规上限（≤{JLC_MULTI_MAX_KINDS} 款）"
                    )
                if len(items) > 1 and (pw > JLC_MULTI_MAX_SIZE_MM + 1e-6 or ph > JLC_MULTI_MAX_SIZE_MM + 1e-6):
                    warnings.append(
                        f"多款混拼外框 {pw:.1f}×{ph:.1f}mm 超出常规 200×200mm 混拼建议上限"
                    )
                t_max = thickness_max_panel_mm(thickness_mm)
                if pw > t_max + 1e-6 or ph > t_max + 1e-6:
                    warnings.append(
                        f"板厚 {thickness_mm}mm 对应嘉立创拼板建议上限为 {t_max:.0f}×{t_max:.0f}mm"
                    )
                if rail < rail_limit - 1e-9:
                    warnings.append(f"工艺边 {rail}mm < 最小 {rail_limit:g}mm")
                if cut == CutType.STAMP and spacing < 1.6 - 1e-9:
                    warnings.append(f"邮票孔间距 {spacing}mm < 官方最小 1.6mm")
                if cut == CutType.VCUT and not thickness_vcut_ok:
                    warnings.append(
                        f"板厚 {thickness_mm}mm < 0.6mm（嘉立创不支持超薄板 V-CUT 走刀），强制建议改用邮票孔/铣槽（STAMP）"
                    )
                if cut == CutType.VCUT and not size_vcut_ok:
                    warnings.append(
                        f"拼板外框 {pw:.1f}×{ph:.1f}mm < V-CUT 最小夹持尺寸 70×70mm，建议改用邮票孔"
                    )
                if blocked_cuts:
                    first_b = blocked_cuts[0]
                    orient_zh = "垂直" if first_b.orientation == "v" else "水平"
                    warnings.append(
                        f"存在 {len(blocked_cuts)} 条内部切线无法贯通整板"
                        f"（如 {orient_zh}线@{first_b.position:.1f}mm 被 {', '.join(first_b.blocked_by)} 阻挡）："
                        "不可纯 V-CUT 走刀，建议切换为邮票孔/铣槽（STAMP，间距 1.6/2.0mm）"
                    )

                if cut == CutType.VCUT:
                    tiny_boards = [pl.name for pl in placed if min(pl.w, pl.h) <= 15.0 + 1e-6]
                    if tiny_boards:
                        warnings.append(
                            f"子板 {', '.join(sorted(set(tiny_boards)))} 单边 ≤15mm，按嘉立创最新 V-CUT 规范会产生小板 V 割额外加工费"
                        )
                    v_cnt = sum(1 for c in cuts if c.orientation == "v")
                    h_cnt = sum(1 for c in cuts if c.orientation == "h")
                    if v_cnt > 25 or h_cnt > 25:
                        warnings.append(
                            f"单方向 V-CUT 刀路数（X={v_cnt}, Y={h_cnt}）超过嘉立创产线 25 条上限，建议缩小拼板或改用邮票孔"
                        )
                    if 0.6 <= thickness_mm <= 0.8 + 1e-6:
                        warnings.append(
                            f"板厚 {thickness_mm:g}mm（≤0.8mm 薄板）按嘉立创 V-CUT 规范连接边宽度需 ≥5.0mm（常规为 3.0mm）"
                        )

                rec_cut = "vcut" if full_vcut else "stamp"

                # 面积与料费对比：混拼成 1 张整板 vs 各子板分别单独加工艺边出板
                separate_area_mm2 = sum(
                    (p.w + 2 * rail) * (p.h + 2 * rail) for p in placed
                )
                sep_cost = round((separate_area_mm2 / 1e6) * price_per_m2, 2)
                mix_cost = round((panel_area / 1e6) * price_per_m2, 2)
                area_save_pct = (
                    round((1.0 - panel_area / separate_area_mm2) * 100.0, 2)
                    if separate_area_mm2 > 0 else 0.0
                )

                best_res = MultiPanelResult(
                    ok=(len(unplaced) == 0),
                    placements=placed,
                    cuts=cuts,
                    panel_w=pw,
                    panel_h=ph,
                    rail=rail,
                    spacing=spacing,
                    cut=cut.value,
                    utilization=util,
                    usable_utilization=u_util,
                    within_100x100=within_100,
                    full_vcut_feasible=full_vcut,
                    recommended_cut=rec_cut,
                    warnings=warnings,
                    unplaced=unplaced,
                    cost_comparison={
                        "separate_area_cm2": round(separate_area_mm2 / 100.0, 2),
                        "mixed_area_cm2": round(panel_area / 100.0, 2),
                        "area_saving_pct": area_save_pct,
                        "separate_board_cost_cny": sep_cost,
                        "mixed_board_cost_cny": mix_cost,
                        "separate_orders": len(items),
                        "mixed_orders": 1,
                        "note": "料费按公开平米单价折算；混拼同时将多款打样合并为 1 份工程单",
                    },
                    reason=(
                        "" if not unplaced
                        else f"可用区 {usable_w:.1f}×{usable_h:.1f}mm 无法全部装下，未放入: {', '.join(unplaced)}"
                    ),
                )

    if best_res is None:
        return MultiPanelResult(
            ok=False,
            reason=f"可用区 {usable_w:.1f}×{usable_h:.1f}mm 放不下任何子板",
        )

    # 当请求 V-CUT 但存在阻挡切线 / 尺寸不足 / 超薄板禁 V-CUT 时，自动生成 STAMP 1.6mm 重排对照方案
    if _compute_fallback and cut == CutType.VCUT and not best_res.full_vcut_feasible and best_res.ok:
        fb_spacing = max(spacing, 1.6)
        fb = solve_multi_board(
            items=items,
            max_w=max_w,
            max_h=max_h,
            rail=rail,
            spacing=fb_spacing,
            cut=CutType.STAMP,
            thickness_mm=thickness_mm,
            price_per_m2=price_per_m2,
            _compute_fallback=False,
            cfg=cfg,
        )
        base_area = best_res.panel_w * best_res.panel_h
        fb_area = fb.panel_w * fb.panel_h if fb.ok else 0.0
        area_delta = round(((fb_area / base_area) - 1.0) * 100.0, 2) if (fb.ok and base_area > 0) else None
        best_res.stamp_fallback = {
            "ok": fb.ok,
            "spacing": round(fb_spacing, 3),
            "panel_w": round(fb.panel_w, 3),
            "panel_h": round(fb.panel_h, 3),
            "utilization": round(fb.utilization, 4),
            "within_100x100": fb.within_100x100,
            "area_delta_pct": area_delta,
            "mixed_board_cost_cny": fb.cost_comparison.get("mixed_board_cost_cny") if fb.ok else None,
            "reason": fb.reason,
        }

    return best_res


# ---------------------------------------------------------------------------
# 多板混拼内联 SVG 图纸 + 单文件 HTML 报告
# ---------------------------------------------------------------------------
_PALETTE = [
    ("#cfead4", "#1b5e20"),   # 绿
    ("#cde7f5", "#0277bd"),   # 蓝
    ("#ede7f6", "#5e35b1"),   # 紫
    ("#fff3e0", "#e65100"),   # 橙
    ("#e0f2f1", "#00695c"),   # 青
]


def render_multi_panel_svg(res: MultiPanelResult, max_px: int = 560) -> str:
    """将多板混拼结果渲染为等比例内联 SVG（含子板配色、贯通/受阻 V-CUT 线与 L 形 Mark 点）。"""
    if not res.placements or res.panel_w <= 0 or res.panel_h <= 0:
        return (
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 320 100" width="100%" height="100">'
            '<rect x="2" y="2" width="316" height="96" rx="8" fill="#fff5f5" stroke="#ef9a9a"/>'
            '<text x="160" y="54" text-anchor="middle" fill="#c62828" font-size="13">'
            '无法生成可行混拼排布</text></svg>'
        )

    pw, ph = res.panel_w, res.panel_h
    margin = 54.0
    usable_px = max(160.0, float(max_px) - 2 * margin)
    scale = min(usable_px / pw, usable_px / ph)
    draw_w, draw_h = pw * scale, ph * scale
    svg_w, svg_h = draw_w + 2 * margin, draw_h + 2 * margin + 24.0
    ox, oy = margin, margin

    parts: list[str] = [
        f'<svg id="mix-panel-svg" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {svg_w:.1f} {svg_h:.1f}" '
        f'style="width:100%;max-width:{int(svg_w)}px;height:auto;display:block;margin:0 auto">'
    ]

    # 外框与工艺边
    parts.append(
        f'<rect x="{ox:.2f}" y="{oy:.2f}" width="{draw_w:.2f}" height="{draw_h:.2f}" '
        f'rx="3" fill="#e6eee8" stroke="#4b6b53" stroke-width="1.6"/>'
    )

    # 4 个定位孔 + 3 个 L 形不对称光学 Mark 点（符合嘉立创 SMT 防反规范）
    if res.rail >= 3.0:
        c_off = res.rail * scale * 0.5
        hole_r = max(2.2, 1.0 * scale)
        mark_r = max(1.6, 0.5 * scale)
        parts.append('<g class="layer-tooling">')
        for cx, cy in [
            (ox + c_off, oy + c_off),
            (ox + draw_w - c_off, oy + c_off),
            (ox + c_off, oy + draw_h - c_off),
            (ox + draw_w - c_off, oy + draw_h - c_off),
        ]:
            parts.append(
                f'<circle cx="{cx:.2f}" cy="{cy:.2f}" r="{hole_r:.2f}" '
                f'fill="#f6f8fa" stroke="#8d6e63" stroke-width="1.2"/>'
            )
        for mx, my in [
            (ox + c_off * 2.4, oy + c_off),
            (ox + c_off * 2.4, oy + draw_h - c_off),
            (ox + draw_w - c_off * 2.4, oy + draw_h - c_off),
        ]:
            parts.append(
                f'<circle cx="{mx:.2f}" cy="{my:.2f}" r="{mark_r:.2f}" '
                f'fill="#d4a017" stroke="#795548" stroke-width="0.6"/>'
            )
        parts.append("</g>")

    # 逐块绘制子板
    for p in res.placements:
        fill, stroke = _PALETTE[p.color_index % len(_PALETTE)]
        bx = ox + p.x * scale
        by = oy + draw_h - (p.y + p.h) * scale
        bw_px, bh_px = p.w * scale, p.h * scale
        rot_str = "90°" if p.rotated else "0°"
        parts.append(
            f'<rect class="board-rect" x="{bx:.2f}" y="{by:.2f}" width="{bw_px:.2f}" height="{bh_px:.2f}" '
            f'fill="{fill}" stroke="{stroke}" stroke-width="1.4" '
            f'data-name="{html.escape(f"{p.name}#{p.instance}")}" '
            f'data-pos="({p.x:.1f}, {p.y:.1f}) mm" '
            f'data-size="{p.w:.1f}×{p.h:.1f} mm" '
            f'data-rot="{rot_str}"/>'
        )
        # 板边 DFM 冲突高亮边（<0.20mm 露铜标红，<0.40mm V-CUT 切伤标橙）
        if res.edge_conflicts:
            edge_sev: dict[str, str] = {}
            for ec in res.edge_conflicts:
                if ec.get("board_name") == p.name and ec.get("instance") == p.instance:
                    me = str(ec.get("mapped_edge") or ec.get("orig_edge") or "")
                    if me and edge_sev.get(me) != "route_margin":
                        edge_sev[me] = str(ec.get("conflict_type") or "vcut_margin")
            for me, ctype in edge_sev.items():
                ecol = "#d32f2f" if ctype == "route_margin" else "#ef6c00"
                if me == "top":
                    lx1, ly1, lx2, ly2 = bx, by, bx + bw_px, by
                elif me == "bottom":
                    lx1, ly1, lx2, ly2 = bx, by + bh_px, bx + bw_px, by + bh_px
                elif me == "left":
                    lx1, ly1, lx2, ly2 = bx, by, bx, by + bh_px
                else:
                    lx1, ly1, lx2, ly2 = bx + bw_px, by, bx + bw_px, by + bh_px
                parts.append(
                    f'<line class="layer-dfm" x1="{lx1:.2f}" y1="{ly1:.2f}" '
                    f'x2="{lx2:.2f}" y2="{ly2:.2f}" stroke="{ecol}" stroke-width="3.0"/>'
                )

        # 标签
        if bw_px >= 28 and bh_px >= 20:
            rot_tag = " ↻90°" if p.rotated else ""
            lbl1 = f"{p.name}#{p.instance}{rot_tag}"
            lbl2 = f"{p.w:.0f}×{p.h:.0f}mm"
            parts.append(
                f'<g class="layer-labels">'
                f'<text x="{bx + bw_px / 2:.2f}" y="{by + bh_px / 2 - 2:.2f}" '
                f'text-anchor="middle" fill="#1f2328" font-size="11" font-weight="700">'
                f'{html.escape(lbl1)}</text>'
                f'<text x="{bx + bw_px / 2:.2f}" y="{by + bh_px / 2 + 12:.2f}" '
                f'text-anchor="middle" fill="#455a64" font-size="9.5">'
                f'{html.escape(lbl2)}</text>'
                f'</g>'
            )

    # 绘制内部切线：贯通线（红虚线）vs 受阻不可贯通线（橙点划线）
    parts.append('<g class="layer-cuts">')
    for c in res.cuts:
        col = "#d32f2f" if c.through_panel else "#f57c00"
        dash = "6,3" if c.through_panel else "2,3"
        status_txt = "全板贯通 (可 V-CUT)" if c.through_panel else "受阻不可贯通 (需 STAMP/铣槽)"
        orient_txt = "垂直 V" if c.orientation == "v" else "水平 H"
        blockers_txt = html.escape(", ".join(c.blocked_by) or "无")
        if c.orientation == "v":
            px = ox + c.position * scale
            parts.append(
                f'<line class="cut-line" x1="{px:.2f}" y1="{oy - 4:.2f}" x2="{px:.2f}" y2="{oy + draw_h + 4:.2f}" '
                f'stroke="{col}" stroke-width="1.6" stroke-dasharray="{dash}" '
                f'data-orient="{orient_txt}" data-pos="{c.position:.2f} mm" '
                f'data-status="{status_txt}" data-blockers="{blockers_txt}"/>'
            )
        else:
            py = oy + draw_h - c.position * scale
            parts.append(
                f'<line class="cut-line" x1="{ox - 4:.2f}" y1="{py:.2f}" x2="{ox + draw_w + 4:.2f}" y2="{py:.2f}" '
                f'stroke="{col}" stroke-width="1.6" stroke-dasharray="{dash}" '
                f'data-orient="{orient_txt}" data-pos="{c.position:.2f} mm" '
                f'data-status="{status_txt}" data-blockers="{blockers_txt}"/>'
            )
    parts.append("</g>")

    # 外框尺寸标注
    dim_y = oy - 16.0
    w_lbl = f"{pw:.1f} mm" + (" (≤100mm 特价框)" if res.within_100x100 else "")
    parts.append(
        f'<line x1="{ox:.2f}" y1="{dim_y:.2f}" x2="{ox + draw_w:.2f}" y2="{dim_y:.2f}" stroke="#37474f"/>'
        f'<text x="{ox + draw_w / 2:.2f}" y="{dim_y - 5:.2f}" text-anchor="middle" '
        f'fill="#1f2328" font-size="11.5" font-weight="600">{html.escape(w_lbl)}</text>'
    )
    dim_x = ox + draw_w + 16.0
    parts.append(
        f'<line x1="{dim_x:.2f}" y1="{oy:.2f}" x2="{dim_x:.2f}" y2="{oy + draw_h:.2f}" stroke="#37474f"/>'
        f'<text x="{dim_x + 8:.2f}" y="{oy + draw_h / 2:.2f}" text-anchor="middle" '
        f'transform="rotate(90 {dim_x + 8:.2f} {oy + draw_h / 2:.2f})" '
        f'fill="#1f2328" font-size="11.5" font-weight="600">{ph:.1f} mm</text>'
    )

    leg_y = oy + draw_h + 24.0
    leg = "红虚线: 可贯通 V-CUT 刀路 · 橙点线: 受阻切线(需邮票孔/铣槽) · 金点: L形防反 Mark 点"
    parts.append(
        f'<text x="{ox + draw_w / 2:.2f}" y="{leg_y:.2f}" text-anchor="middle" '
        f'fill="#57606a" font-size="10.5">{html.escape(leg)}</text>'
    )
    parts.append("</svg>")
    return "".join(parts)


def render_multi_panel_html(
    res: MultiPanelResult,
    title: str = "dfm-guard · 多板混拼（Guillotine）工程报告",
) -> str:
    """生成零依赖单文件多板混拼 HTML 报告。"""
    svg = render_multi_panel_svg(res)
    cc = res.cost_comparison or {}
    warn_li = "".join(f"<li>{html.escape(w)}</li>" for w in res.warnings) or "<li>全部满足嘉立创混拼与 V-CUT 贯通规范</li>"
    place_rows = "".join(
        f"<tr><td><strong>{html.escape(p.name)}#{p.instance}</strong></td>"
        f"<td>({p.x:.1f}, {p.y:.1f})</td>"
        f"<td>{p.w:.1f} × {p.h:.1f} mm</td>"
        f"<td>{'↻90°' if p.rotated else '0°'}</td></tr>"
        for p in res.placements
    )
    cut_rows = "".join(
        f"<tr><td>{'垂直 V' if c.orientation == 'v' else '水平 H'}</td>"
        f"<td>{c.position:.2f} mm</td>"
        f"<td style='color:{'#2e7d32' if c.through_panel else '#e65100'};font-weight:600'>"
        f"{'✅ 全板贯通' if c.through_panel else '⚠ 受阻不可贯通'}</td>"
        f"<td>{html.escape(', '.join(c.blocked_by) or '—')}</td></tr>"
        for c in res.cuts
    ) or '<tr><td colspan="4" style="text-align:center;color:#6b7785">无内部切线</td></tr>'

    fb = res.stamp_fallback
    if fb:
        if fb.get("ok"):
            delta_s = f"+{fb['area_delta_pct']:.1f}%" if (fb.get("area_delta_pct") or 0) >= 0 else f"{fb['area_delta_pct']:.1f}%"
            fb_block = f"""
  <section>
    <h2>V-CUT 不可行 → STAMP 邮票孔（间距 {fb['spacing']:.1f}mm）自动重排对照</h2>
    <table>
      <tr><th>方案</th><th>拼板外框 (mm)</th><th>材料利用率</th><th>≤100×100 特价框</th><th>面积变化</th></tr>
      <tr><td>原排布（V-CUT 不可贯通/受限）</td><td>{res.panel_w:.1f} × {res.panel_h:.1f}</td><td>{res.utilization*100:.1f}%</td><td>{'是' if res.within_100x100 else '否'}</td><td>基准</td></tr>
      <tr><td><strong>推荐重排（STAMP {fb['spacing']:.1f}mm）</strong></td><td><strong>{fb['panel_w']:.1f} × {fb['panel_h']:.1f}</strong></td><td><strong>{fb['utilization']*100:.1f}%</strong></td><td><strong>{'✅ 是' if fb['within_100x100'] else '否'}</strong></td><td><strong>{delta_s}</strong></td></tr>
    </table>
  </section>"""
        else:
            fb_block = f"""
  <section>
    <h2>STAMP 邮票孔（间距 {fb['spacing']:.1f}mm）自动重排尝试</h2>
    <p style="color:#c62828;margin:0">{html.escape(fb.get('reason') or '当前上限无法以 1.6mm 间距装下全部子板，请适当放宽 --panel-w/--panel-h。')}</p>
  </section>"""
    else:
        fb_block = ""

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>{html.escape(title)}</title>
<style>
  body {{ margin:0; padding:28px; background:#f6f8fa; font-family:-apple-system,"Segoe UI","Microsoft YaHei",sans-serif; color:#1f2328; }}
  .wrap {{ max-width:1120px; margin:0 auto; }}
  .cards {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(160px,1fr)); gap:12px; margin:18px 0; }}
  .card {{ background:#fff; border:1px solid #e3e8ee; border-radius:10px; padding:14px; text-align:center; }}
  .cv {{ font-size:22px; font-weight:700; }}
  .cl {{ font-size:12px; color:#6b7785; margin-top:4px; }}
  section {{ background:#fff; border:1px solid #e3e8ee; border-radius:10px; padding:18px; margin-bottom:16px; }}
  h2 {{ font-size:15px; margin:0 0 12px; padding-bottom:8px; border-bottom:1px solid #e3e8ee; }}
  .grid2 {{ display:grid; grid-template-columns:1.25fr 1fr; gap:16px; }}
  table {{ width:100%; border-collapse:collapse; font-size:12.5px; }}
  th {{ text-align:left; padding:7px 8px; background:#f0f3f6; border-bottom:1px solid #e3e8ee; }}
  td {{ padding:7px 8px; border-bottom:1px solid #eef1f4; }}
  .foot {{ text-align:center; font-size:12px; color:#6b7785; margin-top:20px; }}
  .toolbar {{ display:flex; flex-wrap:wrap; gap:12px; align-items:center; justify-content:space-between; margin-bottom:10px;
              padding:8px 12px; background:#f6f8fa; border:1px solid #e3e8ee; border-radius:8px; font-size:12.5px; }}
  .toolbar .checks {{ display:flex; flex-wrap:wrap; gap:12px; align-items:center; }}
  .toolbar label {{ display:inline-flex; align-items:center; gap:5px; cursor:pointer; user-select:none; }}
  .toolbar button {{ padding:4px 10px; border:1px solid #cfd8dc; border-radius:6px; background:#fff; cursor:pointer; font-size:12px; color:#1f2328; }}
  .toolbar button:hover {{ background:#eef3f7; }}
  .inspector {{ margin-bottom:10px; padding:7px 12px; background:#f8fafc; border-left:3px solid #1565c0; border-radius:4px; font-size:12.5px; color:#37474f; }}
  .board-rect {{ cursor:pointer; transition:opacity 0.12s, stroke-width 0.12s; }}
  .board-rect:hover {{ opacity:0.86; stroke-width:2.4; }}
  .cut-line {{ cursor:pointer; }}
  .cut-line:hover {{ stroke-width:3.0; }}
  .hide-cuts .layer-cuts {{ display:none; }}
  .hide-tooling .layer-tooling {{ display:none; }}
  .hide-dfm .layer-dfm {{ display:none; }}
  .hide-labels .layer-labels {{ display:none; }}
</style>
</head>
<body>
<div class="wrap">
  <h1>{html.escape(title)}</h1>
  <div class="cards">
    <div class="card"><div class="cv">{res.panel_w:.1f}×{res.panel_h:.1f}</div><div class="cl">混拼外框 (mm)</div></div>
    <div class="card"><div class="cv" style="color:#2e7d32">{res.utilization*100:.1f}%</div><div class="cl">整板材料利用率</div></div>
    <div class="card"><div class="cv" style="color:#1565c0">{cc.get('area_saving_pct', 0):.1f}%</div><div class="cl">较单出省板材面积</div></div>
    <div class="card"><div class="cv">{res.recommended_cut.upper()}</div><div class="cl">推荐分板工艺</div></div>
    <div class="card"><div class="cv">{'✅ 是' if res.within_100x100 else '否'}</div><div class="cl">卡入 ≤100×100 特价框</div></div>
  </div>
  <div class="grid2">
    <section>
      <h2>多板混拼工程图（离线交互式 SVG 工作台）</h2>
      <div class="toolbar">
        <div class="checks">
          <label><input type="checkbox" checked onchange="toggleMixLayer('hide-cuts', !this.checked)"> 贯通/受阻刀路</label>
          <label><input type="checkbox" checked onchange="toggleMixLayer('hide-tooling', !this.checked)"> 定位孔 &amp; L形Mark点</label>
          <label><input type="checkbox" checked onchange="toggleMixLayer('hide-dfm', !this.checked)"> 子板边沿DFM冲突</label>
          <label><input type="checkbox" checked onchange="toggleMixLayer('hide-labels', !this.checked)"> 子板编号与尺寸</label>
        </div>
        <button type="button" onclick="exportMixSvg()">导出 SVG 图纸</button>
      </div>
      <div id="mix-inspector" class="inspector">悬停或点击任意子板 / 切线查看精确坐标、旋转角或 V-CUT 阻挡明细</div>
      <div id="mix-svg-host">{svg}</div>
    </section>
    <section>
      <h2>工艺约束与 V-CUT 贯通校验</h2>
      <ul>{warn_li}</ul>
      <table><tr><th>方向</th><th>位置</th><th>贯通判定</th><th>阻挡子板</th></tr>{cut_rows}</table>
    </section>
  </div>{fb_block}
  <section>
    <h2>子板落位坐标明细（原点为拼板左下角）</h2>
    <table><tr><th>子板</th><th>左下角坐标 (mm)</th><th>占宽 × 占高</th><th>旋转</th></tr>{place_rows}</table>
  </section>
  <div class="foot">dfm-guard · 多板混拼 Guillotine 求解器 · #嘉立创EDA AI生态热身赛</div>
</div>
<script>
function toggleMixLayer(cls, hide) {{
  var host = document.getElementById('mix-svg-host');
  if (!host) return;
  if (hide) host.classList.add(cls); else host.classList.remove(cls);
}}
function exportMixSvg() {{
  var svg = document.getElementById('mix-panel-svg');
  if (!svg) return;
  var blob = new Blob([svg.outerHTML], {{type: 'image/svg+xml;charset=utf-8'}});
  var url = URL.createObjectURL(blob);
  var a = document.createElement('a');
  a.href = url;
  a.download = 'dfm-guard-mix-panel.svg';
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  URL.revokeObjectURL(url);
}}
(function() {{
  var host = document.getElementById('mix-svg-host');
  var info = document.getElementById('mix-inspector');
  if (!host || !info) return;
  function inspect(el) {{
    if (el.classList && el.classList.contains('board-rect')) {{
      info.textContent = '子板 ' + el.dataset.name + ' · 坐标 ' + el.dataset.pos + ' · 尺寸 ' + el.dataset.size + ' · 旋转 ' + el.dataset.rot;
    }} else if (el.classList && el.classList.contains('cut-line')) {{
      info.textContent = '切线 ' + el.dataset.orient + ' @ ' + el.dataset.pos + ' · ' + el.dataset.status + ' · 阻挡子板: ' + el.dataset.blockers;
    }}
  }}
  host.addEventListener('mouseover', function(e) {{ inspect(e.target); }});
  host.addEventListener('click', function(e) {{ inspect(e.target); }});
}})();
</script>
</body>
</html>
"""
