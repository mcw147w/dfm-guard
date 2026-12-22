"""工艺配置加载与校验。"""

from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any

import yaml

from .models import Severity

_REPO_CONFIG_DIR = Path(__file__).resolve().parents[2] / "config"
_BUNDLED_CONFIG_DIR = Path(__file__).resolve().parent / "_bundled" / "config"
_REPO_JLC_SPEC_PATH = Path(__file__).resolve().parents[2] / "data" / "jlc_spec_2026.json"
_BUNDLED_JLC_SPEC_PATH = Path(__file__).resolve().parent / "_bundled" / "data" / "jlc_spec_2026.json"


def _resolve_config_dir(
    repo_dir: Path | None = None,
    bundled_dir: Path | None = None,
) -> Path:
    """优先使用仓库根目录 config/；非可编辑 wheel 安装时自动回退至包内 _bundled/config/。"""
    rd = repo_dir if repo_dir is not None else _REPO_CONFIG_DIR
    bd = bundled_dir if bundled_dir is not None else _BUNDLED_CONFIG_DIR
    if rd.is_dir() and (rd / "jlc_default.yaml").is_file():
        return rd
    if bd.is_dir():
        return bd
    return rd


def _resolve_jlc_spec_path(
    repo_path: Path | None = None,
    bundled_path: Path | None = None,
) -> Path:
    rp = repo_path if repo_path is not None else _REPO_JLC_SPEC_PATH
    bp = bundled_path if bundled_path is not None else _BUNDLED_JLC_SPEC_PATH
    if rp.is_file():
        return rp
    if bp.is_file():
        return bp
    return rp


CONFIG_DIR = _resolve_config_dir()
DEFAULT_CONFIG = CONFIG_DIR / "jlc_default.yaml"
JLC_SPEC_2026_PATH = _resolve_jlc_spec_path()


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
    "current_temp_rise_c",
    "current_copper_oz",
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

    # 可选阈值一旦提供，也必须能用于距离比较和空间索引。
    optional_limits = (
        "min_via_to_via_mm", "min_hole_to_hole_mm",
        "min_panel_rail_mm", "min_panel_rail_smt_mm",
        "min_drill_to_copper_inner_mm", "min_drill_to_copper_inner_track_mm",
        "min_drill_to_copper_inner_pad_mm",
    )
    for k in REQUIRED_KEYS + optional_limits:
        if k not in cfg:
            continue
        v = cfg[k]
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise ConfigError(f"配置项 {k} 应为数值，实际 {type(v).__name__}")
        try:
            if not math.isfinite(v):
                raise ConfigError(f"配置项 {k} 必须为有限数值")
        except OverflowError as exc:
            raise ConfigError(f"配置项 {k} 超出数值范围") from exc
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
    # 物理查表规则配置（默认空 = 静默不报不猜）
    cfg.setdefault("net_currents", {})
    cfg.setdefault("net_voltages", {})
    cfg.setdefault("voltage_clearance_tiers", [])
    cfg.setdefault("voltage_clearance_pairs", {})
    cfg.setdefault("voltage_clearance_standard", "ipc2221b")
    cfg.setdefault("voltage_surface_class", "B4")
    # YAML 与 CLI / MCP 使用同一套物理参数校验，防止无效值被规则静默跳过。
    for key in ("net_currents", "net_voltages", "voltage_clearance_tiers",
                "voltage_clearance_pairs", "voltage_clearance_standard", "voltage_surface_class"):
        if cfg[key] is None:
            raise ConfigError(f"配置项 {key} 不能为 null")
    cfg.update(apply_physics_overrides({}, cfg))
    return cfg


def severity_for(cfg: dict[str, Any], rule_id: str, default: Severity = Severity.COST) -> Severity:
    """按配置取规则严重级；未配置用默认值。"""
    raw = (cfg.get("severity") or {}).get(rule_id)
    if raw is None:
        return default
    return Severity.parse(raw)


_PAIR_SPLIT_RE = re.compile(r"[,;，；\n]+")
_KV_SPLIT_RE = re.compile(r"[=:：]")


def parse_net_value_pairs(raw: str | list[str] | None, *, label: str = "参数") -> dict[str, float]:
    """解析命令行/表单中的 `NET=VAL, NET2=VAL2` 映射（兼容中英文逗号/分号/冒号）。"""
    if not raw:
        return {}
    chunks = raw if isinstance(raw, list) else [raw]
    out: dict[str, float] = {}
    for chunk in chunks:
        for item in _PAIR_SPLIT_RE.split(str(chunk or "")):
            s = item.strip()
            if not s:
                continue
            parts = s.split("=", 1) if "=" in s else _KV_SPLIT_RE.split(s, maxsplit=1)
            if len(parts) != 2 or not parts[0].strip() or not parts[1].strip():
                raise ConfigError(f"{label} 格式无效: {s!r}（应为 NET=数值，如 VBAT=2.0）")
            net_name = parts[0].strip()
            try:
                val = float(parts[1].strip())
            except ValueError as exc:
                raise ConfigError(f"{label} 数值无效: {s!r}") from exc
            if not math.isfinite(val):
                raise ConfigError(f"{label} 必须为有限数值: {s!r}")
            out[net_name] = val
    return out


def split_voltage_pair(key: str) -> tuple[str, str] | None:
    """优先按 NET1|NET2 拆分，保留网络名内的冒号，同时兼容旧版 NET1:NET2。"""
    parts = [s.strip() for s in key.split("|" if "|" in key else ":")]
    if len(parts) != 2 or not all(parts) or parts[0].upper() == parts[1].upper():
        return None
    return parts[0], parts[1]


def apply_physics_overrides(cfg: dict[str, Any], overrides: dict[str, Any]) -> dict[str, Any]:
    """将请求/CLI 传入的物理查表覆写参数严格校验并合并到配置副本中（不修改原 dict）。"""
    merged = dict(cfg)

    def _validate_net_dict(key: str, raw_val: Any, *, require_non_negative: bool = False) -> dict[str, float]:
        if not isinstance(raw_val, dict):
            raise ConfigError(f"{key} 应为映射（网络名 -> 数值）")
        cleaned: dict[str, float] = {}
        for k, v in raw_val.items():
            name = str(k).strip() if k is not None else ""
            if not name:
                raise ConfigError(f"{key} 网络名不能为空")
            if isinstance(v, bool):
                raise ConfigError(f"{key}[{name}] 应为数值，不能为布尔值")
            try:
                fv = float(v)
            except (TypeError, ValueError, OverflowError) as exc:
                raise ConfigError(f"{key}[{name}] 数值无效: {v!r}") from exc
            if not math.isfinite(fv):
                raise ConfigError(f"{key}[{name}] 必须为有限数值: {v!r}")
            if require_non_negative and fv < 0:
                raise ConfigError(f"{key}[{name}] 不应为负: {fv}")
            cleaned[name] = fv
        return cleaned

    def _validate_pos_float(key: str, raw_val: Any) -> float:
        if isinstance(raw_val, bool):
            raise ConfigError(f"{key} 应为正数，不能为布尔值")
        try:
            fv = float(raw_val)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ConfigError(f"{key} 应为有效正数，实际: {raw_val!r}") from exc
        if not math.isfinite(fv) or fv <= 0:
            raise ConfigError(f"{key} 必须为有限正数，实际: {raw_val!r}")
        return fv

    if overrides.get("net_currents") is not None:
        base_nc = dict(merged.get("net_currents") or {})
        base_nc.update(_validate_net_dict("net_currents", overrides["net_currents"], require_non_negative=True))
        merged["net_currents"] = base_nc

    if overrides.get("net_voltages") is not None:
        base_nv = dict(merged.get("net_voltages") or {})
        base_nv.update(_validate_net_dict("net_voltages", overrides["net_voltages"], require_non_negative=False))
        merged["net_voltages"] = base_nv

    for pos_key in ("current_temp_rise_c", "current_copper_oz", "current_inner_copper_oz"):
        if overrides.get(pos_key) is not None:
            merged[pos_key] = _validate_pos_float(pos_key, overrides[pos_key])

    if overrides.get("voltage_clearance_standard") is not None:
        std = str(overrides["voltage_clearance_standard"]).strip().lower()
        if std not in ("ipc2221b", "user"):
            raise ConfigError(f"voltage_clearance_standard 仅支持 ipc2221b 或 user，实际: {std!r}")
        merged["voltage_clearance_standard"] = std

    if overrides.get("voltage_surface_class") is not None:
        sc = str(overrides["voltage_surface_class"]).strip().upper()
        if sc not in ("B1", "B2", "B4"):
            raise ConfigError(f"voltage_surface_class 仅支持 B1 / B2 / B4，实际: {sc!r}")
        merged["voltage_surface_class"] = sc

    if overrides.get("voltage_clearance_tiers") is not None:
        tiers = overrides["voltage_clearance_tiers"]
        if not isinstance(tiers, list):
            raise ConfigError("voltage_clearance_tiers 应为列表")
        for idx, t in enumerate(tiers):
            if not isinstance(t, dict):
                raise ConfigError(f"voltage_clearance_tiers[{idx}] 应为对象")
            _validate_pos_float(f"voltage_clearance_tiers[{idx}].min_clearance_mm", t.get("min_clearance_mm"))
            dv_raw = t.get("min_delta_v")
            if isinstance(dv_raw, bool):
                raise ConfigError(f"voltage_clearance_tiers[{idx}].min_delta_v 不能为布尔值")
            try:
                dv = float(dv_raw)
            except (TypeError, ValueError, OverflowError) as exc:
                raise ConfigError(f"voltage_clearance_tiers[{idx}].min_delta_v 无效: {dv_raw!r}") from exc
            if not math.isfinite(dv) or dv < 0:
                raise ConfigError(f"voltage_clearance_tiers[{idx}].min_delta_v 必须为非负有限数: {dv_raw!r}")
        merged["voltage_clearance_tiers"] = tiers

    if overrides.get("voltage_clearance_pairs") is not None:
        pairs = _validate_net_dict(
            "voltage_clearance_pairs", overrides["voltage_clearance_pairs"], require_non_negative=True
        )
        for key, clearance in pairs.items():
            if split_voltage_pair(key) is None or clearance <= 0:
                raise ConfigError(f"voltage_clearance_pairs[{key}] 应指定两个不同网络与正间距，例如 HV|GND: 0.6")
        merged["voltage_clearance_pairs"] = pairs

    return merged
