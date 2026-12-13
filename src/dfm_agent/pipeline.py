"""修复 -> 复验流水线：before / after 对比与逐条事务回归拦截。

这是“修复闭环”的核心：
  1. 先扫一遍，拿到违例和修复方案；
  2. 在几何副本上**逐条事务式**试应用可自动执行的修复；
     - 小/中板（图元总数 <= incremental_threshold）：逐条全量复扫；
     - 大板（图元总数 > incremental_threshold）：对局部图元修复采用「受影响对象 + 邻域半径」
       增量复扫拦截回归，全部应用后再执行 1 次全板终验，兼顾零回归与大板性能；
     一旦引入任何新增违例、已有违例恶化或 fatal 数上升，立即回滚该条修复并转人工；
  3. 输出最终 before / after 对比与零回归确认。
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any, Iterable

from .connectivity import find_broken_nets
from .fixer import apply_fixes
from .geometry_engine import pad_shape, shape_aabb, silk_shapes, via_pad_shape
from .models import Fix, FixAction, Geometry, ScanResult, Violation
from .scanner import scan

LOCAL_FIX_ACTIONS = frozenset({
    FixAction.MOVE_PAD,
    FixAction.MOVE_COMPONENT,
    FixAction.RESIZE_VIA,
    FixAction.WIDEN_TRACE,
    FixAction.SHIFT_SILK,
})


def _key(v: Violation) -> tuple[str, tuple[str, ...]]:
    return (v.rule_id, tuple(sorted(v.objects)))


@dataclass
class FixRun:
    before: ScanResult
    after: ScanResult
    applied: list[Fix] = field(default_factory=list)
    skipped: list[Fix] = field(default_factory=list)
    broken_nets: list[str] = field(default_factory=list)

    @property
    def resolved(self) -> list[Violation]:
        after_keys = {_key(v) for v in self.after.violations}
        return [v for v in self.before.violations if _key(v) not in after_keys]

    @property
    def remaining(self) -> list[Violation]:
        return list(self.after.violations)

    @property
    def regressions(self) -> list[Violation]:
        before_keys = {_key(v) for v in self.before.violations}
        return [v for v in self.after.violations if _key(v) not in before_keys]

    @property
    def improved(self) -> bool:
        return len(self.after.violations) < len(self.before.violations)

    @property
    def fatal_clean(self) -> bool:
        return self.after.fatal_count == 0 and not self.broken_nets

    @property
    def action_breakdown(self) -> dict[str, Any]:
        """按动作类型拆解自动应用项与转人工比例，避免将单一动作总数误读为全自动修复。"""
        by_action: dict[str, int] = {}
        for f in self.applied:
            k = f.action.value
            by_action[k] = by_action.get(k, 0) + 1
        rolled_back = sum(1 for f in self.skipped if "回滚" in (f.expect or ""))
        manual_only = len(self.skipped) - rolled_back
        total = len(self.applied) + len(self.skipped)
        manual_ratio = round(len(self.skipped) / total, 4) if total > 0 else 0.0
        return {
            "applied_total": len(self.applied),
            "applied_by_action": dict(sorted(by_action.items())),
            "rolled_back_count": rolled_back,
            "manual_handoff_count": manual_only,
            "manual_total_count": len(self.skipped),
            "manual_ratio": manual_ratio,
        }

    @property
    def fully_clean(self) -> bool:
        return len(self.after.violations) == 0 and not self.broken_nets

    @property
    def clean(self) -> bool:
        return self.fatal_clean

    def summary(self) -> dict[str, Any]:
        return {
            "before": {
                "total": len(self.before.violations),
                **self.before.by_severity(),
            },
            "after": {
                "total": len(self.after.violations),
                **self.after.by_severity(),
            },
            "applied": len(self.applied),
            "skipped": len(self.skipped),
            "resolved": len(self.resolved),
            "remaining": len(self.remaining),
            "regressions": len(self.regressions),
            "broken_nets": list(self.broken_nets),
            "improved": self.improved,
            "clean": self.clean,
            "fatal_clean": self.fatal_clean,
            "fully_clean": self.fully_clean,
        }


def _worsened_violations(
    before_vs: list[Violation],
    after_vs: list[Violation],
) -> list[str]:
    """检测同 key 已有违例在应用修复后是否发生数值恶化（例如间距从 0.03mm 进一步缩小到 0.01mm）。"""
    b_map = {_key(v): v for v in before_vs}
    worsened: list[str] = []
    for av in after_vs:
        k = _key(av)
        bv = b_map.get(k)
        if bv is None or bv.measured is None or av.measured is None:
            continue
        if av.rule_id == "paste_aperture":
            def _dev(val: float) -> float:
                return max(0.0, 0.90 - val, val - 1.10)
            if _dev(av.measured) > _dev(bv.measured) + 1e-6:
                worsened.append(f"{av.rule_id}({bv.measured:.3f}->{av.measured:.3f})")
        else:
            if av.measured < bv.measured - 1e-6:
                worsened.append(f"{av.rule_id}({bv.measured:.3f}->{av.measured:.3f})")
    return worsened


def _target_aabb(geo: Geometry, target_id: str) -> tuple[float, float, float, float] | None:
    for p in geo.pads:
        if p.id == target_id:
            return shape_aabb(pad_shape(p))
    for vi in geo.vias:
        if vi.id == target_id:
            return shape_aabb(via_pad_shape(vi))
    for tr in geo.tracks:
        if tr.id == target_id and tr.pts:
            r = tr.width / 2.0
            xs = [pt.x for pt in tr.pts]
            ys = [pt.y for pt in tr.pts]
            return (min(xs) - r, min(ys) - r, max(xs) + r, max(ys) + r)
    for sk in geo.silks:
        if sk.id == target_id:
            boxes = [shape_aabb(sh) for sh in silk_shapes(sk)]
            if boxes:
                return (
                    min(b[0] for b in boxes),
                    min(b[1] for b in boxes),
                    max(b[2] for b in boxes),
                    max(b[3] for b in boxes),
                )
            return (sk.x, sk.y, sk.x + sk.w, sk.y + sk.h)
    comp_boxes = [shape_aabb(pad_shape(p)) for p in geo.pads if p.component == target_id]
    if comp_boxes:
        return (
            min(b[0] for b in comp_boxes),
            min(b[1] for b in comp_boxes),
            max(b[2] for b in comp_boxes),
            max(b[3] for b in comp_boxes),
        )
    return None


def _box_overlap(
    a: tuple[float, float, float, float],
    b: tuple[float, float, float, float],
) -> bool:
    return not (a[2] < b[0] or b[2] < a[0] or a[3] < b[1] or b[3] < a[1])


def _extract_local_geometry(
    geo: Geometry,
    window: tuple[float, float, float, float],
) -> Geometry:
    """截取与局部窗口相交的全部图元子集，用于大板增量安全门预检。"""
    pads = [p for p in geo.pads if _box_overlap(shape_aabb(pad_shape(p)), window)]
    vias = [v for v in geo.vias if _box_overlap(shape_aabb(via_pad_shape(v)), window)]
    tracks = []
    for tr in geo.tracks:
        if not tr.pts:
            continue
        r = tr.width / 2.0
        xs = [pt.x for pt in tr.pts]
        ys = [pt.y for pt in tr.pts]
        if _box_overlap((min(xs) - r, min(ys) - r, max(xs) + r, max(ys) + r), window):
            tracks.append(tr)
    silks = []
    for sk in geo.silks:
        sboxes = [shape_aabb(sh) for sh in silk_shapes(sk)]
        if not sboxes:
            continue
        sb = (
            min(b[0] for b in sboxes),
            min(b[1] for b in sboxes),
            max(b[2] for b in sboxes),
            max(b[3] for b in sboxes),
        )
        if _box_overlap(sb, window):
            silks.append(sk)
    zones = []
    for z in geo.zones:
        if not z.pts:
            continue
        xs = [pt.x for pt in z.pts]
        ys = [pt.y for pt in z.pts]
        if _box_overlap((min(xs), min(ys), max(xs), max(ys)), window):
            zones.append(z)
    return Geometry(
        board=geo.board,
        pads=pads,
        vias=vias,
        tracks=tracks,
        silks=silks,
        zones=zones,
        nets=geo.nets,
    )


def run_with_fixes(
    geo: Geometry,
    cfg: dict[str, Any] | None = None,
    only: Iterable[str] | None = None,
    skip: Iterable[str] | None = None,
    incremental_threshold: int = 500,
) -> FixRun:
    before = scan(geo, cfg=cfg, only=only, skip=skip, with_fixes=True)
    cur_geo = geo
    cur_scan = before
    cur_keys = {_key(v) for v in before.violations}
    has_filter = bool(only or skip)
    cur_full_scan = scan(geo, cfg=cfg, only=None, skip=None, with_fixes=False) if has_filter else before
    cur_full_keys = {_key(v) for v in cur_full_scan.violations}
    before_full_scan = cur_full_scan

    total_prims = (
        len(geo.pads) + len(geo.vias) + len(geo.tracks) + len(geo.silks) + len(geo.zones)
    )
    use_incremental = total_prims > incremental_threshold
    did_incremental = False

    applied: list[Fix] = []
    skipped: list[Fix] = []
    before_v_by_id = {v.vid: v for v in before.violations}
    min_conf = float((cfg or {}).get("min_auto_confidence", 0.80))

    for f in before.fixes:
        if f.action == FixAction.MANUAL:
            skipped.append(f)
            continue

        # 置信度门控：低于自动应用门槛的修复一律降级转人工
        if f.confidence < min_conf - 1e-9:
            skipped.append(
                replace(
                    f,
                    action=FixAction.MANUAL,
                    expect=f"置信度 {f.confidence:.2f} 低于自动应用门槛 {min_conf:.2f}，转人工确认",
                )
            )
            continue

        # 重复修复去重：若该违例已被前序修复一并解决（如 clearance_pad_pad 已同时解决 soldermask_bridge），
        # 直接跳过，不重复执行；也不计入“转人工”，因为不需要人工动作
        orig_v = before_v_by_id.get(f.violation_id)
        if orig_v is not None and _key(orig_v) not in cur_keys:
            continue

        cand_geo, step_applied, step_skipped = apply_fixes(cur_geo, [f])
        if not step_applied:
            skipped.extend(step_skipped)
            continue

        local_checked = False
        if use_incremental and f.action in LOCAL_FIX_ACTIONS:
            b_box = _target_aabb(cur_geo, f.target)
            a_box = _target_aabb(cand_geo, f.target)
            if b_box is not None and a_box is not None:
                rad = 5.0
                win = (
                    min(b_box[0], a_box[0]) - rad,
                    min(b_box[1], a_box[1]) - rad,
                    max(b_box[2], a_box[2]) + rad,
                    max(b_box[3], a_box[3]) + rad,
                )
                sub_before = _extract_local_geometry(cur_geo, win)
                sub_after = _extract_local_geometry(cand_geo, win)
                # 回滚守护必须跑全量规则（不带 only/skip），防止 --only/--skip 放行跨规则新增 fatal
                loc_before_scan = scan(sub_before, cfg=cfg, only=None, skip=None, with_fixes=False)
                loc_after_scan = scan(sub_after, cfg=cfg, only=None, skip=None, with_fixes=False)
                loc_before_keys = {_key(v) for v in loc_before_scan.violations}
                loc_after_keys = {_key(v) for v in loc_after_scan.violations}
                new_keys = loc_after_keys - loc_before_keys
                worsened = _worsened_violations(loc_before_scan.violations, loc_after_scan.violations)
                fatal_up = loc_after_scan.fatal_count > loc_before_scan.fatal_count
                local_checked = True
                did_incremental = True

        if not local_checked:
            cand_full_scan = scan(cand_geo, cfg=cfg, only=None, skip=None, with_fixes=False)
            cand_full_keys = {_key(v) for v in cand_full_scan.violations}
            if has_filter:
                cand_scan = scan(cand_geo, cfg=cfg, only=only, skip=skip, with_fixes=False)
                cand_keys = {_key(v) for v in cand_scan.violations}
            else:
                cand_scan = cand_full_scan
                cand_keys = cand_full_keys
            new_keys = cand_full_keys - cur_full_keys
            worsened = _worsened_violations(cur_full_scan.violations, cand_full_scan.violations)
            fatal_up = cand_full_scan.fatal_count > cur_full_scan.fatal_count
            target_unresolved = orig_v is not None and _key(orig_v) in cand_keys
        else:
            target_unresolved = orig_v is not None and _key(orig_v) in loc_after_keys

        # 连通性硬门禁：检查被移动目标所属网络是否被拉断（产生开路）
        broken_step: list[str] = []
        if f.action in (FixAction.MOVE_PAD, FixAction.MOVE_COMPONENT, FixAction.NARROW_TRACE, FixAction.RESIZE_VIA):
            aff_nets: set[str] = set()
            for p in cur_geo.pads:
                if (p.id == f.target or (f.action == FixAction.MOVE_COMPONENT and p.component == f.target)) and p.net:
                    aff_nets.add(p.net)
            for vi in cur_geo.vias:
                if vi.id == f.target and vi.net:
                    aff_nets.add(vi.net)
            for tr in cur_geo.tracks:
                if tr.id == f.target and tr.net:
                    aff_nets.add(tr.net)
            if aff_nets:
                broken_step = find_broken_nets(cur_geo, cand_geo, aff_nets)

        if new_keys or worsened or fatal_up or broken_step or target_unresolved:
            reasons: list[str] = []
            if broken_step:
                reasons.append("网络断线(" + ", ".join(broken_step) + ")")
            if target_unresolved:
                reasons.append("目标违例未消除")
            if new_keys:
                reasons.append("新增违例(" + ", ".join(sorted({rid for rid, _ in new_keys})) + ")")
            if worsened:
                reasons.append("已有违例恶化(" + ", ".join(worsened) + ")")
            if fatal_up and not new_keys:
                reasons.append("fatal数上升")
            rolled_back = replace(
                f,
                action=FixAction.MANUAL,
                confidence=0.0,
                expect=f"已拦截回滚：应用后导致{'、'.join(reasons)}，请人工复核",
            )
            skipped.append(rolled_back)
            continue

        cur_geo = cand_geo
        if not local_checked:
            cur_scan = cand_scan
            cur_keys = cand_keys
            cur_full_scan = cand_full_scan
            cur_full_keys = cand_full_keys
        else:
            cur_keys = (cur_keys - (loc_before_keys - loc_after_keys)) | loc_after_keys
            cur_full_keys = (cur_full_keys - (loc_before_keys - loc_after_keys)) | loc_after_keys
        applied.extend(step_applied)

    if did_incremental:
        final_full_scan = scan(cur_geo, cfg=cfg, only=None, skip=None, with_fixes=False)
        before_fatal_keys = {_key(v) for v in before_full_scan.violations if v.severity.value == "fatal"}
        final_fatal_keys = {_key(v) for v in final_full_scan.violations if v.severity.value == "fatal"}
        final_worsened = _worsened_violations(before_full_scan.violations, final_full_scan.violations)
        if (
            final_full_scan.fatal_count > before_full_scan.fatal_count
            or bool(final_fatal_keys - before_fatal_keys)
            or bool(final_worsened)
        ):
            # 增量局部窗口漏检了全局新增 fatal：保守回退到修复前并全部转人工
            rolled = [
                replace(
                    f,
                    action=FixAction.MANUAL,
                    confidence=0.0,
                    expect="已拦截回滚：全板终检发现新增 fatal 违例，请人工复核",
                )
                for f in applied
            ]
            return FixRun(before=before, after=before, applied=[], skipped=skipped + rolled)
        cur_scan = scan(cur_geo, cfg=cfg, only=only, skip=skip, with_fixes=False) if has_filter else final_full_scan

    return FixRun(before=before, after=cur_scan, applied=applied, skipped=skipped)
