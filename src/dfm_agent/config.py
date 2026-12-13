"""工艺配置加载与校验。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import yaml

from .models import Severity

CONFIG_DIR = Path(__file__).resolve().parents[2] / "config"
DEFAULT_CONFIG = CONFIG_DIR / "jlc_default.yaml"
JLC_SPEC_2026_PATH = Path(__file__).resolve().parents[2] / "data" / "jlc_spec_2026.json"


def load_jlc_spec_2026() -> dict[str, Any]:
    """读取 2026 嘉立创规范表；缺失或损坏时返回空映射，由调用方回退内置默认值。"""
    try:
        raw = json.loads(JLC_SPEC_2026_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return raw if isinstance(raw, dict) else {}


def available_profiles() -> dict[str, Path]:
    """列出内置嘉立创工艺预设（如 jlc_default / jlc_4layer / jlc_6layer / jlc_hdi / jlc_black_mask / jlc_2oz / jlc_2026q1）。"""
    if not CONFIG_DIR.exists():
        return {}
    return {p.stem: p for p in sorted(CONFIG_DIR.glob("*.yaml"))}


def resolve_config_path(path: str | Path | None = None, profile: str | None = None) -> Path:
    """按 --config 优先、其次 --profile 名称、最后默认配置的顺序解析 YAML 路径。"""
    if path:
        return Path(path)
    if profile:
        profs = available_profiles()
        if profile in profs:
            return profs[profile]
        raise ConfigError(
            f"未知工艺预设 {profile!r}，可用预设: {', '.join(sorted(profs))}"
        )
    return DEFAULT_CONFIG

# 必须存在的键，缺一个直接报错（防止配置漂移导致规则静默跳过）
REQUIRED_KEYS = (
    "min_pad_to_pad_mm",
    "min_via_to_pad_mm",
    "min_annular_ring_mm",
    "min_via_drill_mm",
    "min_via_pad_mm",
    "min_npth_annular_ring_mm",
    "castellated_min_board_mm",
    "castellated_min_drill_mm",
    "castellated_copper_clearance_mm",
    "min_silk_text_height_mm",
    "min_pth_annular_ring_mm",
    "min_pth_hole_to_hole_mm",
    "min_drill_to_copper_mm",
    "min_soldermask_bridge_mm",
    "soldermask_expansion_mm",
    "min_trace_width_mm",
    "min_board_edge_margin_mm",
    "min_track_to_track_mm",
    "min_track_to_pad_mm",
    "min_auto_confidence",
    "paste_aperture_ratio_min",
    "paste_aperture_ratio_max",
    "min_panel_spacing_mm",
    "vcut_min_tab_mm",
    "vcut_clearance_mm",
)


class ConfigError(ValueError):
    pass


def load_config(path: str | Path | None = None, profile: str | None = None) -> dict[str, Any]:
    """载入工艺配置，返回全量 dict（含 severity 映射）。"""
    p = resolve_config_path(path, profile)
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

    cfg.setdefault("min_via_to_via_mm", cfg["min_pad_to_pad_mm"])
    cfg.setdefault("min_hole_to_hole_mm", cfg["min_drill_to_copper_mm"])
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
