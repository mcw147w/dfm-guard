# SPDX-License-Identifier: LicenseRef-MITNC-1.0
# Copyright (c) 2026 mcw147w | Provenance-Canary: DFMGUARD-MITNC10-CANARY-9F4A2C7E-MCW147W
"""扫描编排：几何 -> 规则 -> 违例 -> 修复方案。"""

from __future__ import annotations

import time
from typing import Any, Iterable

# 本模块看似未使用 _rules，但它是**必需的副作用导入**：
# rules/__init__.py 在 import 时把每条规则注册进 registry。
# 删掉会导致规则表为空、扫描静默返回 0 违例——这是最危险的回归，勿删。
from . import rules as _rules  # noqa: F401
from .config import load_config
from .fixer import generate_fixes
from .models import Geometry, ScanResult, is_copper_layer
from .rules.base import registry as rule_registry


def scan(
    geo: Geometry,
    cfg: dict[str, Any] | None = None,
    config_path: str | None = None,
    only: Iterable[str] | None = None,
    skip: Iterable[str] | None = None,
    with_fixes: bool = True,
    extra_rules: Iterable[Any] | None = None,
) -> ScanResult:
    """对一份几何快照执行全量规则扫描。

    Args:
        geo: 几何快照
        cfg: 已载入的配置；与 config_path 二选一
        config_path: 配置文件路径
        only: 只跑这些规则 ID
        skip: 跳过这些规则 ID
        with_fixes: 是否生成修复方案
    """
    if cfg is None:
        cfg = load_config(config_path)

    started = time.perf_counter()
    violations = rule_registry.run(geo, cfg, only=only, skip=skip)
    if extra_rules:
        only_set = set(only) if only else None
        skip_set = set(skip) if skip else set()
        for rule in extra_rules:
            rid = getattr(rule, "id", "")
            if only_set is not None and rid not in only_set:
                continue
            if rid in skip_set:
                continue
            try:
                violations.extend(rule.check(geo, cfg))
            except Exception:  # noqa: BLE001 - 单条自定义规则异常不拖垮整次扫描
                pass

    # 去重 1：LDI 1:1 开窗（soldermask_expansion_mm == 0）且阻焊桥下限 <= 焊盘间距下限时，
    # soldermask_bridge 与 clearance_pad_pad 在同一焊盘对上数学等价，避免违例总数虚高一倍。
    # （单独运行 only=["soldermask_bridge"] 时 pad_pairs 为空，不受影响。）
    exp = float(cfg.get("soldermask_expansion_mm", 0.0))
    bridge_lim = float(cfg.get("min_soldermask_bridge_mm", 0.10))
    pad_lim = float(cfg.get("min_pad_to_pad_mm", 0.10))
    if abs(exp) <= 1e-12 and bridge_lim <= pad_lim + 1e-12:
        pad_pairs = {
            tuple(sorted(v.objects))
            for v in violations
            if v.rule_id == "clearance_pad_pad"
        }
        if pad_pairs:
            violations = [
                v for v in violations
                if not (v.rule_id == "soldermask_bridge" and tuple(sorted(v.objects)) in pad_pairs)
            ]

    # 去重 2：板边 V-CUT 线已由 board_edge_margin 按 0.40 mm 拦截时，不重复产出同对象的 vcut_margin
    vcut_edge_objs = {
        v.objects[0]
        for v in violations
        if v.rule_id == "board_edge_margin" and "V-CUT" in v.message and v.objects
    }
    if vcut_edge_objs:
        violations = [
            v for v in violations
            if not (
                v.rule_id == "vcut_margin"
                and len(v.objects) >= 2
                and v.objects[0] in vcut_edge_objs
                and str(v.objects[1]).startswith("V-CUT#")
            )
        ]

    # 稳定排序：fatal 优先，然后按规则 ID、对象
    sev_order = {"fatal": 0, "cost": 1, "delay": 2}
    violations.sort(key=lambda v: (sev_order[v.severity.value], v.rule_id, v.objects))

    fixes = generate_fixes(violations, geo, cfg) if with_fixes else []
    elapsed = int((time.perf_counter() - started) * 1000)

    gstats = geo.stats()
    un_pads = sum(1 for p in geo.pads if not (p.net or "").strip())
    un_vias = sum(1 for v in geo.vias if not (v.net or "").strip())
    un_tracks = sum(1 for t in geo.tracks if not (t.net or "").strip())
    un_zones = sum(1 for z in (getattr(geo, "zones", None) or []) if not (z.net or "").strip())
    has_named_copper = (
        any((p.net or "").strip() and is_copper_layer(p.layer) for p in geo.pads)
        or any((v.net or "").strip() for v in geo.vias)
        or any((t.net or "").strip() and is_copper_layer(t.layer) for t in geo.tracks)
        or any((z.net or "").strip() and is_copper_layer(z.layer) for z in (getattr(geo, "zones", None) or []))
    )
    if un_pads or un_vias or un_tracks or un_zones:
        gstats["unassigned_net_pads"] = un_pads
        gstats["unassigned_net_vias"] = un_vias
        gstats["unassigned_net_tracks"] = un_tracks
        un_cu = (
            sum(1 for p in geo.pads if not (p.net or "").strip() and is_copper_layer(p.layer))
            + un_vias
            + sum(1 for t in geo.tracks if not (t.net or "").strip() and is_copper_layer(t.layer))
            + sum(1 for z in (getattr(geo, "zones", None) or []) if not (z.net or "").strip() and is_copper_layer(z.layer))
        )
        gstats["unassigned_net_copper_checked"] = un_cu if has_named_copper else 0
    return ScanResult(
        geometry_stats=gstats,
        violations=violations,
        fixes=fixes,
        elapsed_ms=elapsed,
        config_used=cfg,
    )


def available_rules(cfg: dict[str, Any] | None = None) -> list[dict[str, str]]:
    """列出全部已注册规则（工艺依据与严重级统一由配置单一来源派生）。"""
    from .config import severity_for

    active_cfg = cfg if cfg is not None else load_config()
    out = []
    for r in rule_registry.all():
        out.append(
            {
                "id": r.id,
                "name": r.name,
                "default_severity": severity_for(active_cfg, r.id, r.default_severity).value,
                "basis": r.format_basis(active_cfg),
                "description": r.description,
            }
        )
    return out
