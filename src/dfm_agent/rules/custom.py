"""自定义规则插件加载器（--rules-dir）。

允许用户在不修改 dfm-guard 内核源码、不污染内置 13 条规则注册表的前提下，
从本地目录动态加载自定义 `Rule` 子类，用于扩展厂内/项目特定 DFM 检查规则。
"""

from __future__ import annotations

import importlib.util
import inspect
from pathlib import Path
from typing import Iterable

from .base import Rule, registry as builtin_registry


def load_custom_rules(rules_dir: str | Path) -> list[Rule]:
    """从指定目录加载所有合法的自定义 `Rule` 子类实例。

    设计约束：
    - 忽略以下划线 `_` 开头的 Python 文件（如 `__init__.py`、`_helpers.py`）。
    - 即使外部规则文件误调用了 `@register`，加载完毕后也会还原全局内置注册表，
      确保 `len(available_rules())` 始终严格保持内置 13 条规则不被污染。
    - 按文件名与类名稳定排序，保证多次扫描输出确定性。
    """
    base = Path(rules_dir)
    if not base.exists():
        raise FileNotFoundError(f"自定义规则目录不存在: {base}")
    if not base.is_dir():
        raise NotADirectoryError(f"自定义规则路径不是目录: {base}")

    builtin_ids = set(builtin_registry.ids())
    snapshot = dict(builtin_registry._rules)
    loaded: list[Rule] = []
    seen_ids: set[str] = set()

    try:
        py_files = sorted(
            p for p in base.glob("*.py")
            if p.is_file() and not p.name.startswith("_")
        )
        for idx, py_file in enumerate(py_files):
            mod_name = f"_dfm_guard_custom_rule_{idx}_{py_file.stem}"
            spec = importlib.util.spec_from_file_location(mod_name, py_file)
            if spec is None or spec.loader is None:
                continue
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)

            instances: list[Rule] = []
            seen_types: set[type] = set()
            for _, obj in inspect.getmembers(mod):
                if inspect.isclass(obj):
                    if obj is Rule or not issubclass(obj, Rule):
                        continue
                    if obj.__module__ != mod.__name__ or inspect.isabstract(obj):
                        continue
                    if obj not in seen_types:
                        seen_types.add(obj)
                        instances.append(obj())
                elif isinstance(obj, Rule):
                    cls = type(obj)
                    if cls.__module__ != mod.__name__:
                        continue
                    if cls not in seen_types:
                        seen_types.add(cls)
                        instances.append(obj)

            instances.sort(key=lambda inst: (str(getattr(inst, "id", "")), type(inst).__name__))
            for inst in instances:
                rid = str(getattr(inst, "id", "") or "").strip()
                if not rid:
                    raise ValueError(f"自定义规则 {type(inst).__name__} ({py_file.name}) 缺少非空 id")
                if rid in builtin_ids:
                    raise ValueError(f"自定义规则 ID 与内置规则冲突: {rid}")
                if rid in seen_ids:
                    raise ValueError(f"自定义规则 ID 重复: {rid}")
                seen_ids.add(rid)
                loaded.append(inst)
    finally:
        # 严格还原全局内置注册表，保持 13 条内置规则红线不变
        builtin_registry._rules.clear()
        builtin_registry._rules.update(snapshot)

    return loaded


def merge_rules_for_listing(
    builtin_rules: list[dict[str, str]],
    extra_rules: Iterable[Rule] | None,
    cfg: dict,
) -> list[dict[str, str]]:
    """把内置规则列表与自定义规则合并用于 `dfm-guard rules --rules-dir` 展示。"""
    from ..config import severity_for

    out = list(builtin_rules)
    for r in extra_rules or ():
        out.append(
            {
                "id": r.id,
                "name": r.name or r.id,
                "default_severity": severity_for(cfg, r.id, r.default_severity).value,
                "basis": r.format_basis(cfg) or "自定义规则（--rules-dir）",
                "description": r.description or "",
                "source": "custom",
            }
        )
    return out
