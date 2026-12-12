"""修复方案生成：把违例转成可执行动作。

原则：
  1. 只给"参数明确的动作"，不给模糊建议（模糊的落到 MANUAL）。
  2. 带 expect 描述，供复验对比器核对。
  3. confidence < 1 的，需要在报告里标"需人工确认"。
"""

from __future__ import annotations

import copy
import math
from typing import Any

from .geometry_engine import (
    pad_shape,
    shape_distance,
    shape_to_board_edge,
    via_pad_shape,
)
from .models import (
    Fix,
    FixAction,
    Geometry,
    Pad,
    Via,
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
        shift_dx, shift_dy, sector_note = _choose_feasible_pad_shift(
            p2, p1, need, limit, pads, vias, board, cfg
        )
        return Fix(
            violation_id=v.vid,
            action=FixAction.MOVE_PAD,
            target=p2.id,
            params={"dx": shift_dx, "dy": shift_dy},
            expect=f"间距 {(v.measured or 0):.3f} → ≥{limit:.3f} mm{sector_note}",
            confidence=0.92,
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

    采用 Copy-on-Write 结构共享：仅浅拷贝容器列表并单独复制被修改的目标图元，
    原 `geo` 及其所有图元对象 100% 保持不变，同时消除万级图元大板上的全量 deepcopy 开销。
    """
    need_actions = {f.action for f in fixes if f.action != FixAction.MANUAL}
    new_board = copy.deepcopy(geo.board) if FixAction.INCREASE_PANEL_SPACING in need_actions else copy.copy(geo.board)
    pads_list = list(geo.pads)
    vias_list = list(geo.vias)
    tracks_list = list(geo.tracks)
    silks_list = list(geo.silks)
    zones_list = list(geo.zones)

    pad_idx = {p.id: i for i, p in enumerate(pads_list)} if FixAction.MOVE_PAD in need_actions else {}
    via_idx = (
        {v.id: i for i, v in enumerate(vias_list)}
        if (FixAction.RESIZE_VIA in need_actions or FixAction.MOVE_COMPONENT in need_actions)
        else {}
    )
    track_idx = {t.id: i for i, t in enumerate(tracks_list)} if FixAction.WIDEN_TRACE in need_actions else {}
    silk_idx = {s.id: i for i, s in enumerate(silks_list)} if FixAction.SHIFT_SILK in need_actions else {}

    applied: list[Fix] = []
    skipped: list[Fix] = []

    for f in fixes:
        if f.action == FixAction.MANUAL:
            skipped.append(f)
            continue

        if f.action == FixAction.MOVE_PAD:
            idx = pad_idx.get(f.target)
            if idx is None:
                skipped.append(f)
                continue
            obj = copy.copy(pads_list[idx])
            obj.x += float(f.params.get("dx", 0.0))
            obj.y += float(f.params.get("dy", 0.0))
            pads_list[idx] = obj
            applied.append(f)
            continue

        if f.action == FixAction.RESIZE_VIA:
            idx = via_idx.get(f.target)
            if idx is None:
                skipped.append(f)
                continue
            obj = copy.copy(vias_list[idx])
            obj.pad = float(f.params["new_pad"])
            vias_list[idx] = obj
            applied.append(f)
            continue

        if f.action == FixAction.WIDEN_TRACE:
            idx = track_idx.get(f.target)
            if idx is None:
                skipped.append(f)
                continue
            obj = copy.copy(tracks_list[idx])
            obj.width = float(f.params["new_width"])
            tracks_list[idx] = obj
            applied.append(f)
            continue

        if f.action == FixAction.SHIFT_SILK:
            idx = silk_idx.get(f.target)
            if idx is None:
                skipped.append(f)
                continue
            obj = copy.copy(silks_list[idx])
            obj.x += float(f.params.get("dx", 0.0))
            obj.y += float(f.params.get("dy", 0.0))
            silks_list[idx] = obj
            applied.append(f)
            continue

        if f.action == FixAction.MOVE_COMPONENT:
            idx = via_idx.get(f.target)
            if idx is None:
                skipped.append(f)
                continue
            obj = copy.copy(vias_list[idx])
            obj.x += float(f.params.get("dx", 0.0))
            obj.y += float(f.params.get("dy", 0.0))
            vias_list[idx] = obj
            applied.append(f)
            continue

        if f.action == FixAction.INCREASE_PANEL_SPACING:
            new_board.unit_spacing = float(f.params["new_spacing"])
            applied.append(f)
            continue

        # ADJUST_PASTE / NARROW_TRACE 等暂未实现 -> 跳过，交给人工
        skipped.append(f)

    new = copy.copy(geo)
    new.board = new_board
    new.pads = pads_list
    new.vias = vias_list
    new.tracks = tracks_list
    new.silks = silks_list
    new.zones = zones_list
    new.nets = dict(geo.nets)
    return new, applied, skipped


def _choose_feasible_pad_shift(
    moving: Pad,
    other: Pad,
    need: float,
    limit: float,
    pads: dict[str, Pad],
    vias: dict[str, Via],
    board: Any,
    cfg: dict[str, Any],
) -> tuple[float, float, str]:
    """可行方向扇区预检：优先沿连线外移；若该方向会撞邻近异网焊盘/过孔或越板边，
    则在 12 个候选扇区方向中挑选净空最大的自由方向，避免密集板上盲推回滚。
    """
    from dataclasses import replace as _dc_replace

    dx0, dy0 = moving.x - other.x, moving.y - other.y
    dist0 = math.hypot(dx0, dy0)
    base_ang = 0.0 if dist0 < 1e-9 else math.atan2(dy0, dx0)
    ux, uy = math.cos(base_ang), math.sin(base_ang)

    edge_limit = float(cfg.get("min_board_edge_margin_mm", 0.20))
    via_limit = float(cfg.get("min_via_to_pad_mm", limit))

    neighbor_pads = [
        p for p in pads.values()
        if p.id not in (moving.id, other.id)
        and p.layer == moving.layer
        and (not moving.net or not p.net or p.net != moving.net)
        and math.hypot(p.x - moving.x, p.y - moving.y) <= max(p.w, p.h) + max(moving.w, moving.h) + need * 5.0 + 2.0
    ]
    neighbor_vias = [
        vi for vi in vias.values()
        if (not moving.net or not vi.net or vi.net != moving.net)
        and math.hypot(vi.x - moving.x, vi.y - moving.y) <= vi.pad + max(moving.w, moving.h) + need * 5.0 + 2.0
    ]

    other_sh = pad_shape(other)
    has_board = board is not None and getattr(board, "width", 0.0) > 0 and getattr(board, "height", 0.0) > 0

    def _eval(cand_dx: float, cand_dy: float) -> tuple[bool, bool, float]:
        cand = _dc_replace(moving, x=moving.x + cand_dx, y=moving.y + cand_dy)
        sh = pad_shape(cand)
        solves_target = shape_distance(sh, other_sh) >= limit - 1e-4
        in_board = True
        if has_board:
            in_board = shape_to_board_edge(sh, board) >= edge_limit - 1e-4
        min_clr = float("inf")
        for np in neighbor_pads:
            d = shape_distance(sh, pad_shape(np)) - limit
            if d < min_clr:
                min_clr = d
        for nv in neighbor_vias:
            d = shape_distance(sh, via_pad_shape(nv)) - via_limit
            if d < min_clr:
                min_clr = d
        return solves_target, in_board, min_clr

    # 1. 快速路径：原始 0° 方向无碰撞且不越板边，直接沿用
    ok_t, ok_b, clr0 = _eval(ux * need, uy * need)
    if ok_t and ok_b and clr0 >= -1e-4:
        return (ux * need, uy * need, "")

    # 2. 扇区预检：搜索 12 个方向 × 多步长，找净空最大的自由方向
    best_score: tuple[int, int, float, float, float] | None = None
    best_shift = (ux * need, uy * need)
    best_ang = 0

    angles = (0, 30, -30, 60, -60, 90, -90, 120, -120, 150, -150, 180)
    base_span = max(moving.w, moving.h, other.w, other.h) + limit
    steps = (need, need * 1.5, need * 2.5, max(need * 4.0, base_span * 0.55), base_span)

    for deg in angles:
        rad = base_ang + math.radians(deg)
        ca, sa = math.cos(rad), math.sin(rad)
        for st in steps:
            cdx, cdy = ca * st, sa * st
            ok_t, ok_b, mclr = _eval(cdx, cdy)
            if not ok_t:
                continue
            clr_ok = 1 if mclr >= -1e-4 else 0
            score = (1 if ok_b else 0, clr_ok, min(mclr, 0.5), -st, -abs(deg))
            if best_score is None or score > best_score:
                best_score = score
                best_shift = (cdx, cdy)
                best_ang = deg
            if ok_b and clr_ok:
                break

    note = f"（扇区避障 {best_ang:+d}°）" if best_ang != 0 else ""
    return (best_shift[0], best_shift[1], note)
