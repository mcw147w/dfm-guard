"""网络连通性检查（Union-Find）：防止自动修复把已连接的网络拉断（开路回归）。

原理：
  对指定网络集合中的铜层图元（Pad / Via / Track / Zone）建立电气连通图：
  - 两图元处于同一命名网络，且共享至少一个铜层（Via 与通孔焊盘跨全部铜层）；
  - 两图元精确几何距离 <= 1e-3 mm（接触或重叠），即视为电气连通；
  - 用 Union-Find 计算修复前后的连通分量数：若某网络的连通分量数增加，
    说明修复动作把原本连在一起的焊盘/走线/过孔/铺铜拉断了（产生开路）。
"""

from __future__ import annotations

from typing import Iterable

from .geometry_engine import (
    Polygon,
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
    by_net: dict[str, list[tuple[bool, str, tuple[float, float, float, float], list]]] = {}

    for pad in geo.pads:
        net = (pad.net or "").strip()
        if not net or (target_nets is not None and net not in target_nets):
            continue
        if not is_copper_layer(pad.layer):
            continue
        sh = pad_shape(pad)
        box = shape_aabb(sh)
        by_net.setdefault(net, []).append((is_through_pad(pad), str(pad.layer).lower(), box, [sh]))

    for via in geo.vias:
        net = (via.net or "").strip()
        if not net or (target_nets is not None and net not in target_nets):
            continue
        sh = via_pad_shape(via)
        box = shape_aabb(sh)
        by_net.setdefault(net, []).append((True, "through", box, [sh]))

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
        by_net.setdefault(net, []).append((False, str(tr.layer).lower(), box, shapes))

    for zone in geo.zones:
        net = (zone.net or "").strip()
        if not net or (target_nets is not None and net not in target_nets):
            continue
        if not is_copper_layer(zone.layer) or len(zone.pts) < 3:
            continue
        sh = Polygon(zone.pts)
        box = shape_aabb(sh)
        by_net.setdefault(net, []).append((False, str(zone.layer).lower(), box, [sh]))

    return by_net


def _count_components(
    entries: list[tuple[bool, str, tuple[float, float, float, float], list]],
    tol: float = 1e-3,
) -> int:
    n = len(entries)
    if n <= 1:
        return n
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

    for i in range(n):
        all_i, lyr_i, box_i, shapes_i = entries[i]
        for j in range(i + 1, n):
            if find(i) == find(j):
                continue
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

    return len({find(i) for i in range(n)})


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
    """对比修复前后连通分量数，返回被拉断（分量数上升）的网络列表。"""
    nets = {n.strip() for n in affected_nets if n and n.strip()} if affected_nets is not None else None
    if nets is not None and not nets:
        return []
    b_comp = net_components(before, target_nets=nets)
    a_comp = net_components(after, target_nets=nets)
    broken = [
        net for net, a_cnt in a_comp.items()
        if a_cnt > b_comp.get(net, a_cnt)
    ]
    return sorted(broken)
