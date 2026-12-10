"""告警聚类：把成百条违例收成几组，让工程师「改一处、解一片」。

为什么需要：
  官方板跑出 47 条焊盘间距违例，如果逐条列，工程师看一眼就关了——
  这叫告警疲劳（alert fatigue），是所有 DFM 工具的通病。
  实际上那 47 条往往来自少数几个封装/同一类设计习惯，
  聚合成「11 个 0603 封装，改库一处即可」才有行动价值。

聚类维度（按优先级）：
  1. 同规则 + 同实测值区间 + 空间相邻 -> 同一根因
  2. 同规则 + 同实测值区间         -> 同一类设计习惯
  3. 同规则                        -> 兜底
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field

from .models import Point, Violation


@dataclass
class Cluster:
    """一组同根因的违例。"""

    rule_id: str
    #: 聚类依据：root_cause(同根因) / pattern(同类模式) / rule(同规则)
    basis: str
    members: list[Violation] = field(default_factory=list)
    #: 实测值范围
    measured_min: float | None = None
    measured_max: float | None = None
    #: 空间范围
    bbox: tuple[float, float, float, float] | None = None
    #: 一句话修复建议
    action: str = ""

    @property
    def count(self) -> int:
        return len(self.members)

    @property
    def severity(self) -> str:
        order = {"fatal": 0, "cost": 1, "delay": 2}
        return min((m.severity.value for m in self.members),
                   key=lambda s: order.get(s, 9))

    @property
    def measured_span(self) -> str:
        if self.measured_min is None:
            return "—"
        if self.measured_min == self.measured_max:
            return f"{self.measured_min:.4f} mm"
        return f"{self.measured_min:.4f} ~ {self.measured_max:.4f} mm"

    def to_dict(self) -> dict:
        return {
            "rule": self.rule_id,
            "basis": self.basis,
            "count": self.count,
            "severity": self.severity,
            "measured": self.measured_span,
            "bbox": [round(v, 2) for v in self.bbox] if self.bbox else None,
            "action": self.action,
            "members": [m.vid for m in self.members],
        }


# 相邻判定半径（mm）：同根因违例通常挤在同一颗元件周围。
# 实测标定：11 个 0603 元件间距 8mm 排布时，
#   12mm -> 全并成 1 组（过粗，丢失行动粒度）
#    4mm -> 11 组，每组正好是一个元件的 4 条（正确）
#    2mm -> 同 4mm（说明 4mm 已到临界，再小无收益）
ADJACENT_RADIUS_MM = 4.0
# 实测值视为「同一档」的容差（mm）
VALUE_SAME_TOL_MM = 0.005


def _same_value_bucket(a: float | None, b: float | None) -> bool:
    if a is None or b is None:
        return a is None and b is None
    return abs(a - b) <= VALUE_SAME_TOL_MM


def _dist(p: Point | None, q: Point | None) -> float:
    if p is None or q is None:
        return float("inf")
    return p.dist(q)


def _bbox_of(vs: list[Violation]) -> tuple[float, float, float, float] | None:
    pts = [v.location for v in vs if v.location is not None]
    if not pts:
        return None
    xs = [p.x for p in pts]
    ys = [p.y for p in pts]
    return (min(xs), min(ys), max(xs), max(ys))


def _action_for(rule_id: str, count: int, basis: str) -> str:
    """按规则给出「一改解一片」的动作建议。"""
    if rule_id in ("clearance_pad_pad", "soldermask_bridge"):
        if basis == "root_cause":
            return f"{count} 处集中在同一区域，优先检查该区域的封装库焊盘尺寸"
        return f"{count} 处属同类问题，检查是否为同一封装规格，改库可一次解决"
    if rule_id == "clearance_track":
        return f"{count} 处走线过近，多为同一布线习惯，调整规则或统一加大避让"
    if rule_id == "via_annular_ring":
        return f"{count} 个过孔环宽不足，可能是过孔规则统一偏小，改库/改规则一次生效"
    if rule_id == "trace_width":
        return f"{count} 条走线偏细，多为同一信号类别，统一加宽即可"
    if rule_id == "board_edge_margin":
        return f"{count} 个对象贴边，检查板框是否需外扩或器件整体内移"
    if rule_id == "drill_to_copper":
        return f"{count} 处孔铜过近，检查过孔放置策略"
    return f"{count} 处同类违例，建议按类批量处理"


def cluster(violations: list[Violation],
            adjacent_radius: float = ADJACENT_RADIUS_MM) -> list[Cluster]:
    """把违例聚成若干组。

    返回按 (严重级, 数量降序) 排好序的聚类列表。
    """
    if not violations:
        return []

    # 先按规则分组
    by_rule: dict[str, list[Violation]] = defaultdict(list)
    for v in violations:
        by_rule[v.rule_id].append(v)

    clusters: list[Cluster] = []

    for rule_id, vs in by_rule.items():
        if len(vs) == 1:
            v = vs[0]
            clusters.append(Cluster(
                rule_id=rule_id, basis="single", members=[v],
                measured_min=v.measured, measured_max=v.measured,
                bbox=_bbox_of([v]),
                action=v.fix_hint or "单条违例，按提示修复",
            ))
            continue

        # 尝试按「实测值 + 空间相邻」细分 -> root_cause
        used = [False] * len(vs)
        groups: list[tuple[str, list[Violation]]] = []

        for i in range(len(vs)):
            if used[i]:
                continue
            seed = vs[i]
            group = [seed]
            used[i] = True
            for j in range(i + 1, len(vs)):
                if used[j]:
                    continue
                cand = vs[j]
                if not _same_value_bucket(seed.measured, cand.measured):
                    continue
                # 与组内任一成员相邻即并入
                if any(_dist(m.location, cand.location) <= adjacent_radius
                       for m in group):
                    group.append(cand)
                    used[j] = True
            groups.append(("root_cause", group))

        # 每组再判断：>=2 才算真聚类，否则降级为 pattern
        for basis, group in groups:
            if len(group) >= 2:
                b = "root_cause"
            else:
                b = "pattern"
            ms = [g.measured for g in group if g.measured is not None]
            clusters.append(Cluster(
                rule_id=rule_id, basis=b, members=group,
                measured_min=min(ms) if ms else None,
                measured_max=max(ms) if ms else None,
                bbox=_bbox_of(group),
                action=_action_for(rule_id, len(group), b),
            ))

    # 排序：fatal 优先，然后按数量降序
    sev_order = {"fatal": 0, "cost": 1, "delay": 2}
    clusters.sort(key=lambda c: (sev_order.get(c.severity, 9), -c.count))
    return clusters
