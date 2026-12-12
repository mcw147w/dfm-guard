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

import math
from dataclasses import dataclass, field, replace
from typing import Any, Iterable

from .fixer import apply_fixes
from .geometry_engine import pad_shape, shape_aabb, via_pad_shape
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
    def clean(self) -> bool:
        return self.after.fatal_count == 0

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
            "improved": self.improved,
            "clean": self.clean,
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


def _pts_bounds(pts: Iterable[Any], r: float = 0.0) -> tuple[float, float, float, float]:
    xs = [pt[0] if isinstance(pt, (tuple, list)) else pt.x for pt in pts]
    ys = [pt[1] if isinstance(pt, (tuple, list)) else pt.y for pt in pts]
    return (min(xs) - r, min(ys) - r, max(xs) + r, max(ys) + r)


def _target_aabb(geo: Geometry, target_id: str) -> tuple[float, float, float, float] | None:
    for p in geo.pads:
        if p.id == target_id:
            return shape_aabb(pad_shape(p))
    for vi in geo.vias:
        if vi.id == target_id:
            return shape_aabb(via_pad_shape(vi))
    for tr in geo.tracks:
        if tr.id == target_id and tr.pts:
            return _pts_bounds(tr.pts, tr.width / 2.0)
    for sk in geo.silks:
        if sk.id == target_id:
            return (sk.x - sk.w / 2.0, sk.y - sk.h / 2.0, sk.x + sk.w / 2.0, sk.y + sk.h / 2.0)
    return None


def _box_overlap(
    a: tuple[float, float, float, float],
    b: tuple[float, float, float, float],
) -> bool:
    return not (a[2] < b[0] or b[2] < a[0] or a[3] < b[1] or b[3] < a[1])


class _LocalSpatialIndex:
    """大板增量安全门空间网格缓存（避免每条 fix 线性重算全板万级图元 AABB）。"""

    def __init__(self, geo: Geometry, cell: float = 2.5) -> None:
        self.cell = cell
        self.entries: dict[tuple[str, str], tuple[int, Any, tuple[float, float, float, float]]] = {}
        self.by_id: dict[str, list[tuple[str, str]]] = {}
        self.buckets: dict[tuple[int, int], list[tuple[str, str]]] = {}
        self.oversized: set[tuple[str, str]] = set()

        for i, p in enumerate(geo.pads):
            self._insert("pad", p.id, i, p, shape_aabb(pad_shape(p)))
        for i, v in enumerate(geo.vias):
            self._insert("via", v.id, i, v, shape_aabb(via_pad_shape(v)))
        for i, tr in enumerate(geo.tracks):
            if not tr.pts:
                continue
            self._insert("track", tr.id, i, tr, _pts_bounds(tr.pts, tr.width / 2.0))
        for i, sk in enumerate(geo.silks):
            self._insert(
                "silk",
                sk.id,
                i,
                sk,
                (sk.x - sk.w / 2.0, sk.y - sk.h / 2.0, sk.x + sk.w / 2.0, sk.y + sk.h / 2.0),
            )
        for i, z in enumerate(geo.zones):
            if not z.pts:
                continue
            self._insert("zone", z.id, i, z, _pts_bounds(z.pts, 0.0))

    def _cells(self, box: tuple[float, float, float, float]) -> tuple[int, int, int, int]:
        c = self.cell
        return (
            math.floor(box[0] / c),
            math.floor(box[1] / c),
            math.floor(box[2] / c),
            math.floor(box[3] / c),
        )

    def _insert(
        self,
        kind: str,
        obj_id: str,
        order_idx: int,
        obj: Any,
        box: tuple[float, float, float, float],
    ) -> None:
        key = (kind, obj_id)
        self.entries[key] = (order_idx, obj, box)
        self.by_id.setdefault(obj_id, []).append(key)
        ix0, iy0, ix1, iy1 = self._cells(box)
        if (ix1 - ix0 + 1) * (iy1 - iy0 + 1) > 256:
            self.oversized.add(key)
        else:
            for ix in range(ix0, ix1 + 1):
                for iy in range(iy0, iy1 + 1):
                    self.buckets.setdefault((ix, iy), []).append(key)

    def apply_single_local(self, base_geo: Geometry, f: Fix) -> Geometry | None:
        """利用预建 order_idx 在 O(1) 定位目标图元并做 Copy-on-Write 单步替换。"""
        import copy as _copy

        kind = {
            FixAction.MOVE_PAD: "pad",
            FixAction.RESIZE_VIA: "via",
            FixAction.MOVE_COMPONENT: "via",
            FixAction.WIDEN_TRACE: "track",
            FixAction.SHIFT_SILK: "silk",
        }.get(f.action)
        if not kind or (kind, f.target) not in self.entries:
            return None
        idx = self.entries[(kind, f.target)][0]
        new_geo = _copy.copy(base_geo)
        if kind == "pad":
            lst = list(base_geo.pads)
            obj = _copy.copy(lst[idx])
            obj.x += float(f.params.get("dx", 0.0))
            obj.y += float(f.params.get("dy", 0.0))
            lst[idx] = obj
            new_geo.pads = lst
        elif kind == "via":
            lst = list(base_geo.vias)
            obj = _copy.copy(lst[idx])
            if f.action == FixAction.RESIZE_VIA:
                obj.pad = float(f.params["new_pad"])
            else:
                obj.x += float(f.params.get("dx", 0.0))
                obj.y += float(f.params.get("dy", 0.0))
            lst[idx] = obj
            new_geo.vias = lst
        elif kind == "track":
            lst = list(base_geo.tracks)
            obj = _copy.copy(lst[idx])
            obj.width = float(f.params["new_width"])
            lst[idx] = obj
            new_geo.tracks = lst
        elif kind == "silk":
            lst = list(base_geo.silks)
            obj = _copy.copy(lst[idx])
            obj.x += float(f.params.get("dx", 0.0))
            obj.y += float(f.params.get("dy", 0.0))
            lst[idx] = obj
            new_geo.silks = lst
        return new_geo

    def target_aabb(self, action: FixAction, target_id: str) -> tuple[float, float, float, float] | None:
        prefer = {
            FixAction.MOVE_PAD: "pad",
            FixAction.RESIZE_VIA: "via",
            FixAction.MOVE_COMPONENT: "via",
            FixAction.WIDEN_TRACE: "track",
            FixAction.SHIFT_SILK: "silk",
        }.get(action)
        if prefer and (prefer, target_id) in self.entries:
            return self.entries[(prefer, target_id)][2]
        keys = self.by_id.get(target_id)
        if keys:
            return self.entries[keys[0]][2]
        return None

    def compute_updated_target(
        self,
        action: FixAction,
        target_id: str,
        cand_geo: Geometry,
    ) -> tuple[tuple[str, str], int, Any, tuple[float, float, float, float]] | None:
        kind = {
            FixAction.MOVE_PAD: "pad",
            FixAction.RESIZE_VIA: "via",
            FixAction.MOVE_COMPONENT: "via",
            FixAction.WIDEN_TRACE: "track",
            FixAction.SHIFT_SILK: "silk",
        }.get(action)
        if not kind or (kind, target_id) not in self.entries:
            return None
        order_idx, _, _ = self.entries[(kind, target_id)]
        if kind == "pad":
            obj = cand_geo.pads[order_idx]
            box = shape_aabb(pad_shape(obj))
        elif kind == "via":
            obj = cand_geo.vias[order_idx]
            box = shape_aabb(via_pad_shape(obj))
        elif kind == "track":
            obj = cand_geo.tracks[order_idx]
            box = _pts_bounds(obj.pts, obj.width / 2.0)
        else:
            obj = cand_geo.silks[order_idx]
            box = (obj.x - obj.w / 2.0, obj.y - obj.h / 2.0, obj.x + obj.w / 2.0, obj.y + obj.h / 2.0)
        return ((kind, target_id), order_idx, obj, box)

    def commit_update(
        self,
        key: tuple[str, str],
        order_idx: int,
        obj: Any,
        box: tuple[float, float, float, float],
    ) -> None:
        self.entries[key] = (order_idx, obj, box)
        ix0, iy0, ix1, iy1 = self._cells(box)
        if (ix1 - ix0 + 1) * (iy1 - iy0 + 1) > 256:
            self.oversized.add(key)
        else:
            for ix in range(ix0, ix1 + 1):
                for iy in range(iy0, iy1 + 1):
                    self.buckets.setdefault((ix, iy), []).append(key)

    def extract_window(
        self,
        base_geo: Geometry,
        window: tuple[float, float, float, float],
        override: tuple[tuple[str, str], int, Any, tuple[float, float, float, float]] | None = None,
    ) -> Geometry:
        ix0, iy0, ix1, iy1 = self._cells(window)
        seen: set[tuple[str, str]] = set(self.oversized)
        for ix in range(ix0, ix1 + 1):
            for iy in range(iy0, iy1 + 1):
                for k in self.buckets.get((ix, iy), ()):
                    seen.add(k)
        if override is not None:
            seen.add(override[0])

        ov_key = override[0] if override is not None else None
        pads: list[tuple[int, Any]] = []
        vias: list[tuple[int, Any]] = []
        tracks: list[tuple[int, Any]] = []
        silks: list[tuple[int, Any]] = []
        zones: list[tuple[int, Any]] = []

        for k in seen:
            if k == ov_key and override is not None:
                order_idx, obj, box = override[1], override[2], override[3]
            else:
                entry = self.entries.get(k)
                if entry is None:
                    continue
                order_idx, obj, box = entry
            if not _box_overlap(box, window):
                continue
            kind = k[0]
            if kind == "pad":
                pads.append((order_idx, obj))
            elif kind == "via":
                vias.append((order_idx, obj))
            elif kind == "track":
                tracks.append((order_idx, obj))
            elif kind == "silk":
                silks.append((order_idx, obj))
            elif kind == "zone":
                zones.append((order_idx, obj))

        pads.sort(key=lambda t: t[0])
        vias.sort(key=lambda t: t[0])
        tracks.sort(key=lambda t: t[0])
        silks.sort(key=lambda t: t[0])
        zones.sort(key=lambda t: t[0])

        return Geometry(
            board=base_geo.board,
            pads=[o for _, o in pads],
            vias=[o for _, o in vias],
            tracks=[o for _, o in tracks],
            silks=[o for _, o in silks],
            zones=[o for _, o in zones],
            nets=base_geo.nets,
        )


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
        if _box_overlap(_pts_bounds(tr.pts, tr.width / 2.0), window):
            tracks.append(tr)
    silks = [
        sk for sk in geo.silks
        if _box_overlap(
            (sk.x - sk.w / 2.0, sk.y - sk.h / 2.0, sk.x + sk.w / 2.0, sk.y + sk.h / 2.0),
            window,
        )
    ]
    zones = []
    for z in geo.zones:
        if not z.pts:
            continue
        if _box_overlap(_pts_bounds(z.pts, 0.0), window):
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

    total_prims = (
        len(geo.pads) + len(geo.vias) + len(geo.tracks) + len(geo.silks) + len(geo.zones)
    )
    use_incremental = total_prims > incremental_threshold
    spatial_idx = _LocalSpatialIndex(cur_geo) if use_incremental else None
    did_incremental = False

    applied: list[Fix] = []
    skipped: list[Fix] = []

    for f in before.fixes:
        if f.action == FixAction.MANUAL:
            skipped.append(f)
            continue

        if use_incremental and spatial_idx is not None and f.action in LOCAL_FIX_ACTIONS:
            fast_cand = spatial_idx.apply_single_local(cur_geo, f)
            if fast_cand is not None:
                cand_geo, step_applied, step_skipped = fast_cand, [f], []
            else:
                cand_geo, step_applied, step_skipped = apply_fixes(cur_geo, [f])
        else:
            cand_geo, step_applied, step_skipped = apply_fixes(cur_geo, [f])
        if not step_applied:
            skipped.extend(step_skipped)
            continue

        local_checked = False
        pending_update = None
        if use_incremental and spatial_idx is not None and f.action in LOCAL_FIX_ACTIONS:
            b_box = spatial_idx.target_aabb(f.action, f.target)
            pending_update = spatial_idx.compute_updated_target(f.action, f.target, cand_geo)
            a_box = pending_update[3] if pending_update is not None else _target_aabb(cand_geo, f.target)
            if b_box is not None and a_box is not None and pending_update is not None:
                rad = 1.2
                win = (
                    min(b_box[0], a_box[0]) - rad,
                    min(b_box[1], a_box[1]) - rad,
                    max(b_box[2], a_box[2]) + rad,
                    max(b_box[3], a_box[3]) + rad,
                )
                sub_before = spatial_idx.extract_window(cur_geo, win)
                sub_after = spatial_idx.extract_window(cand_geo, win, override=pending_update)
                loc_before_scan = scan(sub_before, cfg=cfg, only=only, skip=skip, with_fixes=False)
                loc_after_scan = scan(sub_after, cfg=cfg, only=only, skip=skip, with_fixes=False)
                loc_before_keys = {_key(v) for v in loc_before_scan.violations}
                loc_after_keys = {_key(v) for v in loc_after_scan.violations}
                new_keys = loc_after_keys - loc_before_keys
                worsened = _worsened_violations(loc_before_scan.violations, loc_after_scan.violations)
                fatal_up = loc_after_scan.fatal_count > loc_before_scan.fatal_count
                local_checked = True
                did_incremental = True

        if not local_checked:
            cand_scan = scan(cand_geo, cfg=cfg, only=only, skip=skip, with_fixes=False)
            cand_keys = {_key(v) for v in cand_scan.violations}
            new_keys = cand_keys - cur_keys
            worsened = _worsened_violations(cur_scan.violations, cand_scan.violations)
            fatal_up = cand_scan.fatal_count > cur_scan.fatal_count

        if new_keys or worsened or fatal_up:
            reasons: list[str] = []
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
        if pending_update is not None and spatial_idx is not None:
            spatial_idx.commit_update(*pending_update)
        if not local_checked:
            cur_scan = cand_scan
            cur_keys = cand_keys
        applied.extend(step_applied)

    if did_incremental:
        cur_scan = scan(cur_geo, cfg=cfg, only=only, skip=skip, with_fixes=False)

    return FixRun(before=before, after=cur_scan, applied=applied, skipped=skipped)
