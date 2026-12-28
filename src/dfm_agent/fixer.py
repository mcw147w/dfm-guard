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
    shape_aabb,
    shape_distance,
    shape_to_board_edge,
    via_pad_shape,
)
from .models import (
    Fix,
    FixAction,
    Geometry,
    Pad,
    Point,
    Via,
    Violation,
    pad_aabb,
)



from .net_classify import PROTECTED_NET_TOKENS as _PROTECTED_NET_TOKENS
from .net_classify import is_protected_trace as _is_protected_trace, width_change_problem


class _FixerSpatialIndex:
    """为 generate_fixes 构建一次性局部空间网格，消除 O(违例数 × 全板图元数) 悬崖。"""

    def __init__(self, geo: Geometry, cell: float = 4.0) -> None:
        self.cell = cell
        self.pad_shapes: dict[str, tuple[Any, tuple[float, float, float, float]]] = {}
        self.via_shapes: dict[str, tuple[Any, tuple[float, float, float, float]]] = {}
        self.pad_grid: dict[tuple[str, int, int], list[Pad]] = {}
        self.via_grid: dict[tuple[int, int], list[Via]] = {}
        self.pads_by_comp: dict[str, list[Pad]] = {}
        self.tracks_by_net: dict[str, list[Any]] = {}
        self.unlabeled_tracks: list[Any] = []

        inv = 1.0 / cell
        for p in geo.pads:
            sh = pad_shape(p)
            bx = shape_aabb(sh)
            self.pad_shapes[p.id] = (sh, bx)
            if p.component:
                self.pads_by_comp.setdefault(p.component, []).append(p)
            cx0, cx1 = math.floor(bx[0] * inv), math.floor(bx[2] * inv)
            cy0, cy1 = math.floor(bx[1] * inv), math.floor(bx[3] * inv)
            for cx in range(cx0, cx1 + 1):
                for cy in range(cy0, cy1 + 1):
                    self.pad_grid.setdefault((p.layer, cx, cy), []).append(p)

        for v in geo.vias:
            sh = via_pad_shape(v)
            bx = shape_aabb(sh)
            self.via_shapes[v.id] = (sh, bx)
            cx0, cx1 = math.floor(bx[0] * inv), math.floor(bx[2] * inv)
            cy0, cy1 = math.floor(bx[1] * inv), math.floor(bx[3] * inv)
            for cx in range(cx0, cx1 + 1):
                for cy in range(cy0, cy1 + 1):
                    self.via_grid.setdefault((cx, cy), []).append(v)

        for tr in geo.tracks:
            tnet = str(getattr(tr, "net", "") or "")
            if tnet:
                self.tracks_by_net.setdefault(tnet, []).append(tr)
            else:
                self.unlabeled_tracks.append(tr)

    def query_pads(self, layer: str, box: tuple[float, float, float, float], margin: float) -> list[Pad]:
        inv = 1.0 / self.cell
        cx0 = math.floor((box[0] - margin) * inv)
        cx1 = math.floor((box[2] + margin) * inv)
        cy0 = math.floor((box[1] - margin) * inv)
        cy1 = math.floor((box[3] + margin) * inv)
        seen: set[str] = set()
        out: list[Pad] = []
        for cx in range(cx0, cx1 + 1):
            for cy in range(cy0, cy1 + 1):
                for p in self.pad_grid.get((layer, cx, cy), ()):
                    if p.id not in seen:
                        seen.add(p.id)
                        out.append(p)
        return out

    def query_vias(self, box: tuple[float, float, float, float], margin: float) -> list[Via]:
        inv = 1.0 / self.cell
        cx0 = math.floor((box[0] - margin) * inv)
        cx1 = math.floor((box[2] + margin) * inv)
        cy0 = math.floor((box[1] - margin) * inv)
        cy1 = math.floor((box[3] + margin) * inv)
        seen: set[str] = set()
        out: list[Via] = []
        for cx in range(cx0, cx1 + 1):
            for cy in range(cy0, cy1 + 1):
                for v in self.via_grid.get((cx, cy), ()):
                    if v.id not in seen:
                        seen.add(v.id)
                        out.append(v)
        return out


def _via_has_connected_tracks(
    via: Any,
    tracks: dict[str, Any],
    spatial_idx: _FixerSpatialIndex | None = None,
) -> bool:
    """检查过孔是否直接连接了走线端点；若已连线，单独平移过孔会造成开路断网。"""
    radius = float(getattr(via, "pad", 0.0)) * 0.5 + 0.05
    vx, vy = float(via.x), float(via.y)
    vnet = str(getattr(via, "net", "") or "")
    if spatial_idx is not None and vnet:
        cand_tracks = spatial_idx.tracks_by_net.get(vnet, []) + spatial_idx.unlabeled_tracks
    else:
        cand_tracks = tracks.values()
    for tr in cand_tracks:
        tnet = str(getattr(tr, "net", "") or "")
        if vnet and tnet and vnet != tnet:
            continue
        pts = getattr(tr, "pts", None) or getattr(tr, "points", None) or []
        for pt in pts:
            if math.hypot(float(pt.x) - vx, float(pt.y) - vy) <= radius:
                return True
    return False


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
    spatial_idx = _FixerSpatialIndex(geo) if violations else None

    fixes: list[Fix] = []
    for v in violations:
        fix = _fix_one(v, pads, vias, tracks, silks, cfg, geo.board, spatial_idx=spatial_idx)
        if fix is not None:
            fixes.append(fix)
    return fixes


def via_clearance_guidance(v: Violation) -> str:
    """该规则也检查同网孔距及槽孔，不能一律判成异网短路。"""
    hint = v.fix_hint or "人工调整孔位并核对孔距"
    target = f"（间距下限 {v.limit:g} mm）" if v.limit is not None else ""
    return (f"禁止自动移动或缩孔。先核对网络及相连走线，{hint}{target}。"
            "在副本中复核焊环、邻铜和连通性，再重跑 DRC 与 DFM。")


def _fix_one(
    v: Violation,
    pads: dict,
    vias: dict,
    tracks: dict,
    silks: dict,
    cfg: dict[str, Any],
    board: Any = None,
    spatial_idx: _FixerSpatialIndex | None = None,
) -> Fix | None:
    rid = v.rule_id

    if rid == "clearance_via_via":
        return _manual(v, via_clearance_guidance(v))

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

    if rid == "trace_current":
        tr = tracks.get(v.objects[0]) if v.objects else None
        if tr is None:
            return _manual(v, "走线对象缺失，无法计算载流目标线宽")
        if v.limit is None or float(v.limit) <= 0:
            return _manual(v, v.fix_hint or "载流查表目标线宽缺失，请核对 net_currents / current_temp_rise_c 配置")
        target_w = round(float(v.limit), 4)
        if tr.width + 1e-4 >= target_w:
            return _manual(v, "当前线宽已满足 IPC-2221 载流查表需求，请复核电流声明")
        return Fix(
            violation_id=v.vid,
            action=FixAction.WIDEN_TRACE,
            target=tr.id,
            params={"new_width": target_w, "old_width": tr.width},
            expect=(
                f"线宽 {tr.width:.3f} → {target_w:.3f} mm"
                "（IPC-2221 载流查表；加宽后由事务回滚门禁复验线距/短路）"
            ),
            confidence=0.86,
        )

    if rid == "clearance_track":
        min_w = float(cfg.get("min_trace_width_mm", 0.10))
        both_tracks = len(v.objects) >= 2 and all(oid in tracks for oid in v.objects[:2])
        limit = float(
            cfg.get("min_track_to_track_mm", 0.10)
            if both_tracks
            else cfg.get("min_track_to_pad_mm", 0.10)
        )
        if v.measured is None or not math.isfinite(v.measured):
            return _manual(v, "缺少有效的铜间距测量值，请先复核几何")
        need = max(0.0, limit - v.measured) + 0.01
        cand_tracks = [tracks[oid] for oid in v.objects if oid in tracks]
        # 选择线宽大于工艺下限且非电源/阻抗/差分线的最宽走线进行收窄
        cand_tracks = [t for t in cand_tracks if t.width > min_w + 1e-4]
        safe_tracks = [t for t in cand_tracks if not _is_protected_trace(t)]
        if cand_tracks and not safe_tracks:
            tr0 = max(cand_tracks, key=lambda t: t.width)
            return _manual(
                v,
                f"走线 {tr0.id}（网络 {tr0.net or '未命名'}，宽 {tr0.width:.3f}mm）疑似电源/阻抗/差分线，禁止自动收窄，请人工调整布线",
            )
        if safe_tracks:
            tr = max(safe_tracks, key=lambda t: t.width)
            # 中心线不动时，单侧间隙最多增加可收窄线宽的一半。
            best_gap = v.measured + (tr.width - min_w) / 2.0
            if best_gap < limit - 1e-9:
                return _manual(
                    v, f"走线 {tr.id} 即使收窄至 {min_w:.4f} mm，间距最多 {best_gap:.4f} mm，"
                    f"仍低于 {limit:.4f} mm。请人工改线并复查连通性",
                )
            new_w = max(min_w, round(tr.width - 2.0 * need, 4))
            if new_w < tr.width - 1e-4:
                return Fix(
                    violation_id=v.vid,
                    action=FixAction.NARROW_TRACE,
                    target=tr.id,
                    params={"new_width": new_w, "old_width": tr.width},
                    expect=f"收窄走线 {tr.width:.3f} → {new_w:.3f} mm 以拉开线距",
                    confidence=0.88,
                )
        return _manual(v, "走线已接近最小线宽下限，无法通过收窄拉开间距")

    if rid in ("clearance_pad_pad", "soldermask_bridge"):
        if len(v.objects) < 2:
            return _manual(v, "涉事对象不足两个")
        p1, p2 = pads.get(v.objects[0]), pads.get(v.objects[1])
        if p1 is None or p2 is None:
            return _manual(v, "焊盘对象缺失")
        # 封装完整性保护：同一器件内部焊盘禁止拆散单动，必须人工更换/修改封装
        if p1.component and p1.component == p2.component:
            return _manual(
                v,
                f"同一封装 {p1.component} 内部焊盘间距不足，禁止单独移动焊盘，请人工调整封装",
            )
        limit = float(
            cfg["min_pad_to_pad_mm"]
            if rid == "clearance_pad_pad"
            else cfg["min_soldermask_bridge_mm"]
        )
        need = max(0.0, limit - (v.measured or 0.0)) + 0.01
        if p2.component:
            comp_pads = (
                spatial_idx.pads_by_comp.get(p2.component, [p2])
                if spatial_idx is not None
                else [p for p in pads.values() if p.component == p2.component]
            )
            shift_dx, shift_dy, sector_note = _choose_feasible_pad_shift(
                p2, p1, need, limit, pads, vias, board, cfg, group_pads=comp_pads, spatial_idx=spatial_idx
            )
            return Fix(
                violation_id=v.vid,
                action=FixAction.MOVE_COMPONENT,
                target=p2.component,
                params={"dx": shift_dx, "dy": shift_dy},
                expect=f"整体平移器件 {p2.component}：间距 {(v.measured or 0):.3f} → ≥{limit:.3f} mm{sector_note}",
                confidence=0.92,
            )
        shift_dx, shift_dy, sector_note = _choose_feasible_pad_shift(
            p2, p1, need, limit, pads, vias, board, cfg, spatial_idx=spatial_idx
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
        if _via_has_connected_tracks(via, tracks, spatial_idx=spatial_idx):
            return _manual(
                v,
                f"过孔 {via.id} 已连接走线，单独平移过孔会导致断网开路，已安全降级为人工微调",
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
        dx, dy = _shift_silk_clear(silk, pad, margin=0.16)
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
            if pad.component:
                return Fix(
                    violation_id=v.vid,
                    action=FixAction.MOVE_COMPONENT,
                    target=pad.component,
                    params={"dx": dx, "dy": dy},
                    expect=f"板边距 {(v.measured or 0):.3f} → {limit:.3f} mm（整体平移器件 {pad.component} 向{side}内移）",
                    confidence=0.70,
                )
            return Fix(
                violation_id=v.vid,
                action=FixAction.MOVE_PAD,
                target=obj_id,
                params={"dx": dx, "dy": dy},
                expect=f"板边距 {(v.measured or 0):.3f} → {limit:.3f} mm（向{side}内移）",
                confidence=0.70,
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
                confidence=0.70,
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

    if rid == "creepage_clearance":
        if v.limit is None or float(v.limit) <= 0:
            return _manual(v, "电压差间距阈值缺失，请核对 net_voltages / voltage_clearance_* 配置")
        limit = float(v.limit)
        measured = float(v.measured or 0.0)
        need = max(0.0, limit - measured)
        pair = " / ".join(v.objects) if v.objects else "涉事对象"
        return _manual(
            v,
            f"{pair} 实测 {measured:.3f} mm < 电压差间距下限 {limit:.3f} mm："
            f"需沿连线方向拉距 ≥{need:.3f} mm，或在高压侧开槽（槽宽 ≥1.0 mm 且槽深覆盖两侧铜皮）；"
            "禁止以收窄高压网络载流线宽的方式塞进间距",
        )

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


def _shift_silk_clear(silk: Any, pad: Any, margin: float = 0.16) -> tuple[float, float]:
    """选一个最小位移，把丝印（矩形或折线）移出焊盘包围盒（四方向取最小，含 0.15mm 字符间距裕量）。"""
    pts = getattr(silk, "pts", None)
    if pts:
        half_s = float(getattr(silk, "stroke", 0.0) or 0.0) / 2.0
        sx0 = min(pt.x for pt in pts) - half_s
        sy0 = min(pt.y for pt in pts) - half_s
        sx1 = max(pt.x for pt in pts) + half_s
        sy1 = max(pt.y for pt in pts) + half_s
    else:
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
            dx = float(f.params.get("dx", 0.0))
            dy = float(f.params.get("dy", 0.0))
            obj.x += dx
            obj.y += dy
            if obj.points:
                obj.points = [Point(pt.x + dx, pt.y + dy) for pt in obj.points]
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

        if f.action in (FixAction.WIDEN_TRACE, FixAction.NARROW_TRACE):
            obj = tracks.get(f.target)
            if obj is None:
                skipped.append(f)
                continue
            if width_change_problem(obj, f.params, narrowing=f.action == FixAction.NARROW_TRACE):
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
            dx = float(f.params.get("dx", 0.0))
            dy = float(f.params.get("dy", 0.0))
            obj.x += dx
            obj.y += dy
            if obj.pts:
                obj.pts = [Point(pt.x + dx, pt.y + dy) for pt in obj.pts]
            applied.append(f)
            continue

        if f.action == FixAction.MOVE_COMPONENT:
            dx = float(f.params.get("dx", 0.0))
            dy = float(f.params.get("dy", 0.0))
            obj = vias.get(f.target)
            if obj is not None:
                obj.x += dx
                obj.y += dy
                applied.append(f)
                continue
            comp_pads = [p for p in new.pads if p.component == f.target]
            if not comp_pads:
                skipped.append(f)
                continue
            for p in comp_pads:
                p.x += dx
                p.y += dy
                if p.points:
                    p.points = [Point(pt.x + dx, pt.y + dy) for pt in p.points]
            applied.append(f)
            continue

        if f.action == FixAction.INCREASE_PANEL_SPACING:
            new.board.unit_spacing = float(f.params["new_spacing"])
            applied.append(f)
            continue

        # 未实现的动作交给人工。
        skipped.append(f)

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
    group_pads: list[Pad] | None = None,
    spatial_idx: _FixerSpatialIndex | None = None,
) -> tuple[float, float, str]:
    """可行方向扇区预检：优先沿连线外移；若该方向会撞邻近异网焊盘/过孔或越板边，
    则在 12 个候选扇区方向中以「板内 > 无碰撞 > 位移最小 > 净空更大」排序挑选方向。
    当提供 group_pads 时，对整个封装所有焊盘同步做刚体碰撞检测。
    """
    from dataclasses import replace as _dc_replace

    moving_group = group_pads if group_pads else [moving]
    if moving_group[0].id != moving.id:
        moving_group = [moving] + [p for p in moving_group if p.id != moving.id]
    group_ids = {p.id for p in moving_group}

    dx0, dy0 = moving.x - other.x, moving.y - other.y
    dist0 = math.hypot(dx0, dy0)
    base_ang = 0.0 if dist0 < 1e-9 else math.atan2(dy0, dx0)
    ux, uy = math.cos(base_ang), math.sin(base_ang)

    edge_limit = float(cfg.get("min_board_edge_margin_mm", 0.20))
    via_limit = float(cfg.get("min_via_to_pad_mm", limit))
    base_span = max(moving.w, moving.h, other.w, other.h) + limit
    max_step = max(need * 5.0, base_span) + max(limit, via_limit) + 1.0

    if spatial_idx is not None:
        mboxes = [spatial_idx.pad_shapes[mp.id][1] for mp in moving_group]
        gbox = (
            min(b[0] for b in mboxes),
            min(b[1] for b in mboxes),
            max(b[2] for b in mboxes),
            max(b[3] for b in mboxes),
        )
        layers_needed = {mp.layer for mp in moving_group}
        cand_pads: list[Pad] = []
        for lyr in layers_needed:
            cand_pads.extend(spatial_idx.query_pads(lyr, gbox, max_step))
        neighbor_pad_entries: list[tuple[Pad, Any, tuple[float, float, float, float]]] = [
            (p, *spatial_idx.pad_shapes[p.id])
            for p in cand_pads
            if p.id not in group_ids and p.id != other.id
        ]
        cand_vias = spatial_idx.query_vias(gbox, max_step)
        neighbor_via_entries: list[tuple[Via, Any, tuple[float, float, float, float]]] = [
            (vi, *spatial_idx.via_shapes[vi.id])
            for vi in cand_vias
        ]
        other_sh = spatial_idx.pad_shapes[other.id][0]
    else:
        neighbor_pad_entries = []
        for p in pads.values():
            if p.id in group_ids or p.id == other.id:
                continue
            if any(
                p.layer == mp.layer
                and (not mp.net or not p.net or p.net != mp.net)
                and math.hypot(p.x - mp.x, p.y - mp.y) <= max(p.w, p.h) + max(mp.w, mp.h) + need * 5.0 + 2.0
                for mp in moving_group
            ):
                sh = pad_shape(p)
                neighbor_pad_entries.append((p, sh, shape_aabb(sh)))
        neighbor_via_entries = []
        for vi in vias.values():
            if any(
                (not mp.net or not vi.net or vi.net != mp.net)
                and math.hypot(vi.x - mp.x, vi.y - mp.y) <= vi.pad + max(mp.w, mp.h) + need * 5.0 + 2.0
                for mp in moving_group
            ):
                sh = via_pad_shape(vi)
                neighbor_via_entries.append((vi, sh, shape_aabb(sh)))
        other_sh = pad_shape(other)

    has_board = board is not None and getattr(board, "width", 0.0) > 0 and getattr(board, "height", 0.0) > 0
    pad_prune_r = limit + 0.501
    via_prune_r = via_limit + 0.501

    def _eval(cand_dx: float, cand_dy: float, fast_reject: bool = False) -> tuple[bool, bool, float]:
        in_board = True
        min_clr = float("inf")
        solves_target = False
        for mp in moving_group:
            pts = [Point(pt.x + cand_dx, pt.y + cand_dy) for pt in mp.points] if mp.points else None
            cand = _dc_replace(mp, x=mp.x + cand_dx, y=mp.y + cand_dy, points=pts)
            sh = pad_shape(cand)
            if mp.id == moving.id:
                solves_target = shape_distance(sh, other_sh) >= limit - 1e-4
                if fast_reject and not solves_target:
                    return False, False, -1e9
            if has_board and shape_to_board_edge(sh, board) < edge_limit - 1e-4:
                in_board = False
            sx0, sy0, sx1, sy1 = shape_aabb(sh)
            for np, np_sh, np_box in neighbor_pad_entries:
                if np.layer != mp.layer:
                    continue
                if mp.net and np.net and np.net == mp.net:
                    continue
                if (
                    sx1 + pad_prune_r < np_box[0]
                    or np_box[2] + pad_prune_r < sx0
                    or sy1 + pad_prune_r < np_box[1]
                    or np_box[3] + pad_prune_r < sy0
                ):
                    continue
                d = shape_distance(sh, np_sh) - limit
                if d < min_clr:
                    min_clr = d
            for nv, nv_sh, nv_box in neighbor_via_entries:
                if mp.net and nv.net and nv.net == mp.net:
                    continue
                if (
                    sx1 + via_prune_r < nv_box[0]
                    or nv_box[2] + via_prune_r < sx0
                    or sy1 + via_prune_r < nv_box[1]
                    or nv_box[3] + via_prune_r < sy0
                ):
                    continue
                d = shape_distance(sh, nv_sh) - via_limit
                if d < min_clr:
                    min_clr = d
        return solves_target, in_board, min_clr

    def _snap_grid(val: float, step: float = 0.05) -> float:
        if abs(val) < 1e-9:
            return 0.0
        sign = 1.0 if val > 0 else -1.0
        return round(sign * math.ceil(abs(val) / step - 1e-9) * step, 4)

    # 1. 快速路径：原始 0° 方向对齐 0.05mm 栅格后无碰撞且不越板边，直接沿用
    g0_dx, g0_dy = _snap_grid(ux * need), _snap_grid(uy * need)
    ok_t, ok_b, clr0 = _eval(g0_dx, g0_dy, fast_reject=True)
    if ok_t and ok_b and clr0 >= -1e-4:
        return (g0_dx, g0_dy, "")

    # 2. 扇区预检：搜索 12 个方向 × 多步长，按「板内 > 无碰撞 > 位移最小 > 正交优先 > 净空更大」排序
    best_score: tuple[int, int, float, int, float, float] | None = None
    best_shift = (g0_dx, g0_dy)
    best_ang = 0

    angles = (0, 90, -90, 180, 30, -30, 60, -60, 120, -120, 150, -150)
    steps = (need, need * 1.5, need * 2.5, max(need * 4.0, base_span * 0.55), base_span)

    for deg in angles:
        rad = base_ang + math.radians(deg)
        ca, sa = math.cos(rad), math.sin(rad)
        is_ortho = 1 if (abs(ca) < 1e-6 or abs(sa) < 1e-6) else 0
        for st in steps:
            cdx, cdy = _snap_grid(ca * st), _snap_grid(sa * st)
            disp = math.hypot(cdx, cdy)
            ok_t, ok_b, mclr = _eval(cdx, cdy, fast_reject=True)
            if not ok_t:
                continue
            clr_ok = 1 if mclr >= -1e-4 else 0
            score = (1 if ok_b else 0, clr_ok, -round(disp, 4), is_ortho, min(mclr, 0.5), -abs(deg))
            if best_score is None or score > best_score:
                best_score = score
                best_shift = (cdx, cdy)
                best_ang = deg
            if ok_b and clr_ok:
                break

    note = f"（扇区避障 {best_ang:+d}°）" if best_ang != 0 else ""
    return (best_shift[0], best_shift[1], note)
