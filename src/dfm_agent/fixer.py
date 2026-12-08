"""修复方案生成：把违例转成可执行动作。

原则：
  1. 只给"参数明确的动作"，不给模糊建议（模糊的落到 MANUAL）。
  2. 带 expect 描述，供复验对比器核对。
  3. confidence < 1 的，需要在报告里标"需人工确认"。
"""

from __future__ import annotations

import copy
from typing import Any

from .models import (
    Fix,
    FixAction,
    Geometry,
    Severity,
    Violation,
    pad_aabb,
)


def generate_fixes(
    violations: list[Violation],
    geo: Geometry,
    cfg: dict[str, Any],
) -> list[Fix]:
    """为每条违例生成修复动作（能自动修的给参数，不能的标 MANUAL）。"""
    pads = {p.id: p for p in geo.pads}
    vias = {v.id: v for v in geo.vias}
    tracks = {t.id: t for t in geo.tracks}
    silks = {s.id: s for s in geo.silks}

    fixes: list[Fix] = []
    for v in violations:
        fix = _fix_one(v, pads, vias, tracks, silks, cfg, geo.board)
        if fix is not None:
            fixes.append(fix)
    return fixes


def _fix_one(
    v: Violation,
    pads: dict,
    vias: dict,
    tracks: dict,
    silks: dict,
    cfg: dict[str, Any],
    board: Any = None,
) -> Fix | None:
    rid = v.rule_id

    if rid == "via_annular_ring":
        via = vias.get(v.objects[0]) if v.objects else None
        if via is None:
            return _manual(v, "过孔对象缺失，无法计算参数")
        limit = float(cfg["min_annular_ring_mm"])
        new_pad = via.drill + 2 * limit
        return Fix(
            violation_id=v.vid,
            action=FixAction.RESIZE_VIA,
            target=via.id,
            params={"new_pad": new_pad, "old_pad": via.pad},
            expect=f"环宽 {via.annular_ring:.3f} → {limit:.3f} mm",
        )

    if rid == "trace_width":
        tr = tracks.get(v.objects[0]) if v.objects else None
        if tr is None:
            return _manual(v, "走线对象缺失")
        limit = float(cfg["min_trace_width_mm"])
        return Fix(
            violation_id=v.vid,
            action=FixAction.WIDEN_TRACE,
            target=tr.id,
            params={"new_width": limit, "old_width": tr.width},
            expect=f"线宽 {tr.width:.3f} → {limit:.3f} mm",
        )

    if rid in ("clearance_pad_pad", "soldermask_bridge"):
        if len(v.objects) < 2:
            return _manual(v, "涉事对象不足两个")
        p1, p2 = pads.get(v.objects[0]), pads.get(v.objects[1])
        if p1 is None or p2 is None:
            return _manual(v, "焊盘对象缺失")
        limit = float(
            cfg["min_pad_to_pad_mm"]
            if rid == "clearance_pad_pad"
            else cfg["min_soldermask_bridge_mm"]
        )
        need = max(0.0, limit - (v.measured or 0.0)) + 0.01
        # 沿两盘中心连线方向外移较小的那颗
        dx, dy = p2.x - p1.x, p2.y - p1.y
        dist = (dx * dx + dy * dy) ** 0.5
        if dist < 1e-9:
            # 完全重合，沿 X 轴退开
            ux, uy = 1.0, 0.0
        else:
            ux, uy = dx / dist, dy / dist
        return Fix(
            violation_id=v.vid,
            action=FixAction.MOVE_PAD,
            target=p2.id,
            params={"dx": ux * need, "dy": uy * need},
            expect=f"间距 {(v.measured or 0):.3f} → {(v.measured or 0) + need:.3f} mm",
            confidence=0.9,  # 可能撞到别的东西，需复验
        )

    if rid in ("via_to_pad", "drill_to_copper"):
        if len(v.objects) < 2:
            return _manual(v, "涉事对象不足两个")
        via = vias.get(v.objects[0])
        pad = pads.get(v.objects[1])
        if via is None or pad is None:
            return _manual(v, "对象缺失或顺序不符")
        limit = float(
            cfg["min_via_to_pad_mm"]
            if rid == "via_to_pad"
            else cfg["min_drill_to_copper_mm"]
        )
        need = max(0.0, limit - (v.measured or 0.0)) + 0.01
        dx, dy = via.x - pad.x, via.y - pad.y
        dist = (dx * dx + dy * dy) ** 0.5
        ux, uy = (1.0, 0.0) if dist < 1e-9 else (dx / dist, dy / dist)
        return Fix(
            violation_id=v.vid,
            action=FixAction.MOVE_COMPONENT,  # 过孔移动
            target=via.id,
            params={"dx": ux * need, "dy": uy * need},
            expect=f"间距 {(v.measured or 0):.3f} → {(v.measured or 0) + need:.3f} mm",
            confidence=0.85,
        )

    if rid == "silk_on_pad":
        if len(v.objects) < 2:
            return _manual(v, "涉事对象不足两个")
        silk = silks.get(v.objects[0])
        pad = pads.get(v.objects[1])
        if silk is None or pad is None:
            return _manual(v, "丝印或焊盘对象缺失")
        dx, dy = _shift_silk_clear(silk, pad, margin=0.10)
        return Fix(
            violation_id=v.vid,
            action=FixAction.SHIFT_SILK,
            target=silk.id,
            params={"dx": dx, "dy": dy},
            expect="丝印脱离焊盘开窗",
            confidence=0.9,
        )

    if rid == "board_edge_margin":
        obj_id = v.objects[0] if v.objects else ""
        limit = float(cfg["min_board_edge_margin_mm"])
        need = max(0.0, limit - (v.measured or 0.0)) + 0.01
        if obj_id in pads and board is not None:
            pad = pads[obj_id]
            x0, y0, x1, y1 = pad_aabb(pad)
            options = [
                (x0, 0.0, need, "left"),
                (board.width - x1, 0.0, -need, "right"),
                (y0, 1.0, need, "bottom"),
                (board.height - y1, 1.0, -need, "top"),
            ]
            _, axis, delta, side = min(options, key=lambda t: t[0])
            dx, dy = (delta, 0.0) if axis == 0.0 else (0.0, delta)
            return Fix(
                violation_id=v.vid,
                action=FixAction.MOVE_PAD,
                target=obj_id,
                params={"dx": dx, "dy": dy},
                expect=f"板边距 {(v.measured or 0):.3f} → {limit:.3f} mm（向{side}内移）",
                confidence=0.8,
            )
        if obj_id in vias and board is not None:
            via = vias[obj_id]
            x0, y0 = via.x - via.pad / 2, via.y - via.pad / 2
            x1, y1 = via.x + via.pad / 2, via.y + via.pad / 2
            options = [
                (x0, 0.0, need, "left"),
                (board.width - x1, 0.0, -need, "right"),
                (y0, 1.0, need, "bottom"),
                (board.height - y1, 1.0, -need, "top"),
            ]
            _, axis, delta, side = min(options, key=lambda t: t[0])
            dx, dy = (delta, 0.0) if axis == 0.0 else (0.0, delta)
            return Fix(
                violation_id=v.vid,
                action=FixAction.MOVE_COMPONENT,
                target=obj_id,
                params={"dx": dx, "dy": dy},
                expect=f"板边距 {(v.measured or 0):.3f} → {limit:.3f} mm（向{side}内移）",
                confidence=0.8,
            )
        return _manual(v, "板边距修复需人工确认方向")

    if rid == "paste_aperture":
        return _manual(v, "钢网开窗需按实际 stencil 参数调整")

    if rid == "panel_spacing":
        limit = float(cfg["min_panel_spacing_mm"])
        return Fix(
            violation_id=v.vid,
            action=FixAction.INCREASE_PANEL_SPACING,
            target="BOARD",
            params={"new_spacing": limit},
            expect=f"拼板间距 → {limit:.3f} mm",
        )

    if rid == "vcut_margin":
        return _manual(v, "V-CUT 需结合拼板方式人工确认")

    return _manual(v, "无自动修复策略")


def _manual(v: Violation, reason: str) -> Fix:
    return Fix(
        violation_id=v.vid,
        action=FixAction.MANUAL,
        target=(v.objects[0] if v.objects else "UNKNOWN"),
        params={},
        expect=reason,
        confidence=0.0,
    )


def _shift_silk_clear(silk: Any, pad: Any, margin: float = 0.10) -> tuple[float, float]:
    """选一个最小位移，把丝印矩形移出焊盘包围盒（四方向取最小）。"""
    sx0, sy0, sx1, sy1 = silk.x, silk.y, silk.x + silk.w, silk.y + silk.h
    px0, py0, px1, py1 = pad_aabb(pad)
    options = [
        (px0 - sx1 - margin, 0.0),   # 左移
        (px1 + margin - sx0, 0.0),   # 右移
        (0.0, py0 - sy1 - margin),   # 下移
        (0.0, py1 + margin - sy0),   # 上移
    ]
    # 取绝对位移最小的方向
    dx, dy = min(options, key=lambda t: abs(t[0]) + abs(t[1]))
    return dx, dy


def apply_fixes(
    geo: Geometry,
    fixes: list[Fix],
) -> tuple[Geometry, list[Fix], list[Fix]]:
    """在几何副本上应用修复动作，返回 (新几何, 已应用, 跳过)。

    这是离线快照的“真正改版”；接 `.eprj3` 时，同一套 FixAction 会由
    `easyeda-api` / `lceda-pro invoke` 执行，verifier 再复跑官方 DFM/DRC。
    """
    new = copy.deepcopy(geo)
    pads = {p.id: p for p in new.pads}
    vias = {v.id: v for v in new.vias}
    tracks = {t.id: t for t in new.tracks}
    silks = {s.id: s for s in new.silks}
    applied: list[Fix] = []
    skipped: list[Fix] = []

    for f in fixes:
        if f.action == FixAction.MANUAL:
            skipped.append(f)
            continue

        if f.action == FixAction.MOVE_PAD:
            obj = pads.get(f.target)
            if obj is None:
                skipped.append(f)
                continue
            obj.x += float(f.params.get("dx", 0.0))
            obj.y += float(f.params.get("dy", 0.0))
            applied.append(f)
            continue

        if f.action == FixAction.RESIZE_VIA:
            obj = vias.get(f.target)
            if obj is None:
                skipped.append(f)
                continue
            obj.pad = float(f.params["new_pad"])
            applied.append(f)
            continue

        if f.action == FixAction.WIDEN_TRACE:
            obj = tracks.get(f.target)
            if obj is None:
                skipped.append(f)
                continue
            obj.width = float(f.params["new_width"])
            applied.append(f)
            continue

        if f.action == FixAction.SHIFT_SILK:
            obj = silks.get(f.target)
            if obj is None:
                skipped.append(f)
                continue
            obj.x += float(f.params.get("dx", 0.0))
            obj.y += float(f.params.get("dy", 0.0))
            applied.append(f)
            continue

        if f.action == FixAction.MOVE_COMPONENT:
            obj = vias.get(f.target)
            if obj is None:
                skipped.append(f)
                continue
            obj.x += float(f.params.get("dx", 0.0))
            obj.y += float(f.params.get("dy", 0.0))
            applied.append(f)
            continue

        if f.action == FixAction.INCREASE_PANEL_SPACING:
            new.board.unit_spacing = float(f.params["new_spacing"])
            applied.append(f)
            continue

        # ADJUST_PASTE / NARROW_TRACE 等暂未实现 -> 跳过，交给人工
        skipped.append(f)

    return new, applied, skipped
