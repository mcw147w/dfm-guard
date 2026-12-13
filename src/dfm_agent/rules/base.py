"""规则基类与注册表。

每条规则独立成模块，实现 `check(geo, cfg) -> list[Violation]`。
注册表按声明顺序执行，保证输出稳定（可回归测试）。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Iterable

from ..models import Geometry, Severity, Violation


class Rule(ABC):
    """所有工艺规则的基类。"""

    #: 规则唯一 ID，与 config 的 severity 映射键一致
    id: str = ""
    #: 人可读名称
    name: str = ""
    #: 默认严重级（可被配置覆盖）
    default_severity: Severity = Severity.COST
    #: 工艺依据（写进报告，可追溯）
    basis: str = ""
    #: 一句话说明检查什么
    description: str = ""

    @abstractmethod
    def check(self, geo: Geometry, cfg: dict[str, Any]) -> list[Violation]:
        """返回本条规则发现的所有违例。"""

    def format_basis(self, cfg: dict[str, Any] | None = None) -> str:
        """从当前生效配置动态派生工艺依据文本，杜绝文档说明与阈值两套数。"""
        return self.basis

    # -- 便捷构造 --------------------------------------------------------
    def violate(
        self,
        message: str,
        objects: Iterable[str],
        cfg: dict[str, Any],
        *,
        severity: Severity | None = None,
        **kw: Any,
    ) -> Violation:
        from ..config import severity_for

        return Violation(
            rule_id=self.id,
            severity=severity if severity is not None else severity_for(cfg, self.id, self.default_severity),
            message=message,
            objects=list(objects),
            basis=self.format_basis(cfg),
            **kw,
        )

    def __repr__(self) -> str:  # pragma: no cover
        return f"<Rule {self.id}>"


class RuleRegistry:
    """规则注册表：注册、列举、批量执行。"""

    def __init__(self) -> None:
        self._rules: dict[str, Rule] = {}

    def register(self, rule: Rule | type[Rule]) -> Rule:
        """接受规则实例或规则类（装饰器用法传进来的是类）。"""
        if isinstance(rule, type):
            if not issubclass(rule, Rule):
                raise TypeError(f"{rule!r} 不是 Rule 子类")
            rule = rule()
        if not rule.id:
            raise ValueError(f"规则 {rule!r} 缺少 id")
        if rule.id in self._rules:
            raise ValueError(f"规则 ID 重复: {rule.id}")
        self._rules[rule.id] = rule
        return rule

    def get(self, rule_id: str) -> Rule:
        return self._rules[rule_id]

    def ids(self) -> list[str]:
        return list(self._rules)

    def all(self) -> list[Rule]:
        return list(self._rules.values())

    def run(
        self,
        geo: Geometry,
        cfg: dict[str, Any],
        only: Iterable[str] | None = None,
        skip: Iterable[str] | None = None,
    ) -> list[Violation]:
        """按注册顺序执行规则；单条规则异常不拖垮整次扫描。"""
        only_set = set(only) if only else None
        skip_set = set(skip) if skip else set()

        exempt_rules = {"board_edge_margin", "via_annular_ring", "clearance_via_via", "vcut_margin"}
        feat_report = None

        out: list[Violation] = []
        for rule_id, rule in self._rules.items():
            if only_set is not None and rule_id not in only_set:
                continue
            if rule_id in skip_set:
                continue
            try:
                vs = rule.check(geo, cfg)
                if vs and rule_id in exempt_rules:
                    if feat_report is None:
                        from ..feature_recognizer import get_feature_report
                        feat_report = get_feature_report(geo)
                    exempt_ids = feat_report.exempt_ids_for(rule_id)
                    if exempt_ids:
                        vs = [
                            v for v in vs
                            if not (
                                v.objects
                                and set(v.objects) <= exempt_ids
                                and not (rule_id == "board_edge_margin" and "半孔" in v.message)
                            )
                        ]
                out.extend(vs)
            except Exception as exc:  # noqa: BLE001 - 规则隔离
                out.append(
                    Violation(
                        rule_id=rule_id,
                        severity=Severity.DELAY,
                        message=f"规则执行异常，需人工复核: {type(exc).__name__}: {exc}",
                        objects=[],
                        basis=rule.format_basis(cfg),
                    )
                )
        return out


# 全局注册表（规则模块 import 时自行注册）
registry = RuleRegistry()


def register(rule: Rule) -> Rule:
    """装饰器/函数两用：把规则注册进全局表。"""
    return registry.register(rule)
