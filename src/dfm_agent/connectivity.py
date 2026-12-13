"""网络连通性检查（Union-Find）：防止自动修复把已连接的网络拉断（开路回归）。

原理：
  对指定网络集合中的铜层图元（Pad / Via / Track / Zone）建立电气连通图：
  - 两图元处于同一命名网络，且共享至少一个铜层（Via 与通孔焊盘跨全部铜层）；
  - 两图元精确几何距离 <= 1e-3 mm（接触或重叠），即视为电气连通；
  - 用 Union-Find 同时校验两道门禁：
      1) 连通分量数不得上升；
      2) 按焊盘分区（pad partitions）：修复前同属一个连通分量的任意 ≥2 个焊盘，
         修复后必须仍归属同一连通分量（防止“拆断一对、误并另一对”导致 2→2 分量数不变而漏检开路）。
"""

from __future__ import annotations

from typing import Iterable

from .geometry_engine import (
    Polygon,
    candidate_pairs,
    pad_shape,
    shape_aabb,
    shape_distance,
    track_shapes,
    via_pad_shape,
)
from .models import Geometry, is_copper_layer, is_through_pad


def _copper_prim_entries(
    geo: Geometry,
    target_nets: set[str] | None = None,
) -> dict[str, list[tuple[bool, str, tuple[float, float, float, float], list]]]:
    """按网络收集铜层图元：(is_all_layers, layer, aabb, shapes)。"""
    raw = _copper_prim_entries_with_ids(geo, target_nets=target_nets)
    return {
        net: [(all_l, lyr, box, shs) for all_l, lyr, box, shs, _pid in entries]
        for net, entries in raw.items()
    }


def _copper_prim_entries_with_ids(
    geo: Geometry,
    target_nets: set[str] | None = None,
) -> dict[str, list[tuple[bool, str, tuple[float, float, float, float], list, str | None]]]:
    """按网络收集铜层图元：(is_all_layers, layer, aabb, shapes, pad_id_or_none)。"""
    by_net: dict[str, list[tuple[bool, str, tuple[float, float, float, float], list, str | None]]] = {}

    for pad in geo.pads:
        net = (pad.net or "").strip()
        if not net or (target_nets is not None and net not in target_nets):
            continue
        if not is_copper_layer(pad.layer):
            continue
        sh = pad_shape(pad)
        box = shape_aabb(sh)
        by_net.setdefault(net, []).append((is_through_pad(pad), str(pad.layer).lower(), box, [sh], pad.id))

    for via in geo.vias:
        net = (via.net or "").strip()
        if not net or (target_nets is not None and net not in target_nets):
            continue
        sh = via_pad_shape(via)
        box = shape_aabb(sh)
        by_net.setdefault(net, []).append((True, "through", box, [sh], None))

    for tr in geo.tracks:
        net = (tr.net or "").strip()
        if not net or (target_nets is not None and net not in target_nets):
            continue
        if not is_copper_layer(tr.layer):
            continue
        shapes = track_shapes(tr)
        if not shapes:
            continue
        boxes = [shape_aabb(s) for s in shapes]
        box = (
            min(b[0] for b in boxes),
            min(b[1] for b in boxes),
            max(b[2] for b in boxes),
            max(b[3] for b in boxes),
        )
        by_net.setdefault(net, []).append((False, str(tr.layer).lower(), box, shapes, None))

    for zone in geo.zones:
        net = (zone.net or "").strip()
        if not net or (target_nets is not None and net not in target_nets):
            continue
        if not is_copper_layer(zone.layer) or len(zone.pts) < 3:
            continue
        sh = Polygon(zone.pts)
        box = shape_aabb(sh)
        by_net.setdefault(net, []).append((False, str(zone.layer).lower(), box, [sh], None))

    return by_net


def _union_find_roots(
    entries: list[tuple[bool, str, tuple[float, float, float, float], list]],
    tol: float = 1e-3,
) -> list[int]:
    n = len(entries)
    if n == 0:
        return []
    parent = list(range(n))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb

    items = [(i, entries[i][2]) for i in range(n)]
    for i, j in candidate_pairs(items, reach=tol):
        if find(i) == find(j):
            continue
        all_i, lyr_i, box_i, shapes_i = entries[i]
        all_j, lyr_j, box_j, shapes_j = entries[j]
        if not (all_i or all_j or lyr_i == lyr_j):
            continue
        if (
            box_i[2] + tol < box_j[0]
            or box_j[2] + tol < box_i[0]
            or box_i[3] + tol < box_j[1]
            or box_j[3] + tol < box_i[1]
        ):
            continue
        connected = False
        for sa in shapes_i:
            for sb in shapes_j:
                if shape_distance(sa, sb) <= tol:
                    connected = True
                    break
            if connected:
                break
        if connected:
            union(i, j)

    return [find(i) for i in range(n)]


def _count_components(
    entries: list[tuple[bool, str, tuple[float, float, float, float], list]],
    tol: float = 1e-3,
) -> int:
    n = len(entries)
    if n <= 1:
        return n
    return len(set(_union_find_roots(entries, tol=tol)))


def _pad_partitions(
    geo: Geometry,
    net: str,
    tol: float = 1e-3,
) -> list[set[str]]:
    """返回指定网络中各连通分量所包含的焊盘 ID 集合列表（走线/过孔/铺铜仅作连通桥接）。"""
    clean_net = (net or "").strip()
    if not clean_net:
        return []
    raw = _copper_prim_entries_with_ids(geo, target_nets={clean_net}).get(clean_net, [])
    if not raw:
        return []
    plain = [(all_l, lyr, box, shs) for all_l, lyr, box, shs, _pid in raw]
    roots = _union_find_roots(plain, tol=tol)
    groups: dict[int, set[str]] = {}
    for idx, root in enumerate(roots):
        pid = raw[idx][4]
        if pid is not None:
            groups.setdefault(root, set()).add(pid)
    return list(groups.values())


def net_components(
    geo: Geometry,
    target_nets: Iterable[str] | None = None,
) -> dict[str, int]:
    """返回每个命名网络的连通分量数（1 = 完全连通，>1 = 存在分段/未连）。"""
    net_set = {n.strip() for n in target_nets if n and n.strip()} if target_nets is not None else None
    by_net = _copper_prim_entries(geo, target_nets=net_set)
    return {net: _count_components(entries) for net, entries in by_net.items()}


def find_broken_nets(
    before: Geometry,
    after: Geometry,
    affected_nets: Iterable[str] | None = None,
) -> list[str]:
    """对比修复前后连通分量数及焊盘分区，返回被拉断的网络列表。"""
    nets = {n.strip() for n in affected_nets if n and n.strip()} if affected_nets is not None else None
    if nets is not None and not nets:
        return []

    b_raw = _copper_prim_entries_with_ids(before, target_nets=nets)
    a_raw = _copper_prim_entries_with_ids(after, target_nets=nets)

    broken: set[str] = set()
    all_nets = set(b_raw) | set(a_raw)
    for net in all_nets:
        b_entries = b_raw.get(net, [])
        a_entries = a_raw.get(net, [])
        b_plain = [(e[0], e[1], e[2], e[3]) for e in b_entries]
        a_plain = [(e[0], e[1], e[2], e[3]) for e in a_entries]

        b_roots = _union_find_roots(b_plain)
        a_roots = _union_find_roots(a_plain)
        b_cnt = len(set(b_roots))
        a_cnt = len(set(a_roots))
        if a_cnt > b_cnt:
            broken.add(net)
            continue

        # 按焊盘分区校验：修复前同属一个连通分量的任意 ≥2 个焊盘，修复后必须仍归属同一分量
        b_groups: dict[int, set[str]] = {}
        for idx, r in enumerate(b_roots):
            pid = b_entries[idx][4]
            if pid is not None:
                b_groups.setdefault(r, set()).add(pid)
        a_groups: dict[int, set[str]] = {}
        for idx, r in enumerate(a_roots):
            pid = a_entries[idx][4]
            if pid is not None:
                a_groups.setdefault(r, set()).add(pid)
        a_parts = list(a_groups.values())

        for bp in b_groups.values():
            if len(bp) < 2:
                continue
            if not any(bp <= ap for ap in a_parts):
                broken.add(net)
                break

    return sorted(broken)
