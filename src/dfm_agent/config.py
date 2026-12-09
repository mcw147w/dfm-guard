"""工艺配置加载与校验。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from .models import Severity

DEFAULT_CONFIG = Path(__file__).resolve().parents[2] / "config" / "jlc_default.yaml"

# 必须存在的键，缺一个直接报错（防止配置漂移导致规则静默跳过）
REQUIRED_KEYS = (
    "min_pad_to_pad_mm",
    "min_via_to_pad_mm",
    "min_annular_ring_mm",
    "min_drill_to_copper_mm",
    "min_soldermask_bridge_mm",
    "soldermask_expansion_mm",
    "min_trace_width_mm",
    "min_board_edge_margin_mm",
    "min_track_to_track_mm",
    "min_track_to_pad_mm",
    "paste_aperture_ratio_min",
    "paste_aperture_ratio_max",
    "min_panel_spacing_mm",
    "vcut_min_tab_mm",
    "vcut_clearance_mm",
)


class ConfigError(ValueError):
    pass


def load_config(path: str | Path | None = None) -> dict[str, Any]:
    """载入工艺配置，返回全量 dict（含 severity 映射）。"""
    p = Path(path) if path else DEFAULT_CONFIG
    if not p.exists():
        raise ConfigError(f"工艺配置文件不存在: {p}")

    with p.open("r", encoding="utf-8") as fh:
        cfg = yaml.safe_load(fh)

    if not isinstance(cfg, dict):
        raise ConfigError(f"配置格式错误，应为映射: {p}")

    missing = [k for k in REQUIRED_KEYS if k not in cfg]
    if missing:
        raise ConfigError(f"配置缺少必需键: {', '.join(missing)}")

    # 数值合法性
    for k in REQUIRED_KEYS:
        v = cfg[k]
        if not isinstance(v, (int, float)):
            raise ConfigError(f"配置项 {k} 应为数值，实际 {type(v).__name__}")
        if v < 0:
            raise ConfigError(f"配置项 {k} 不应为负: {v}")

    if cfg["paste_aperture_ratio_min"] > cfg["paste_aperture_ratio_max"]:
        raise ConfigError("paste_aperture_ratio_min 不应大于 max")

    sev = cfg.get("severity") or {}
    if not isinstance(sev, dict):
        raise ConfigError("severity 应为映射")
    for rule_id, raw in sev.items():
        Severity.parse(raw)  # 提前炸，别等扫描时才炸

    cfg.setdefault("manufacturer", "JLC")
    cfg.setdefault("version", "unknown")
    cfg.setdefault("source_url", "")
    return cfg


def severity_for(cfg: dict[str, Any], rule_id: str, default: Severity = Severity.COST) -> Severity:
    """按配置取规则严重级；未配置用默认值。"""
    raw = (cfg.get("severity") or {}).get(rule_id)
    if raw is None:
        return default
    return Severity.parse(raw)
