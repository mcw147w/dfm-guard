"""v0.6.0 物理查表规则验收测试（13 条工艺几何 + 2 条物理查表 = 15 条内置规则）。"""

from __future__ import annotations

from pathlib import Path

import pytest

from dfm_agent.config import load_config
from dfm_agent.extractor import from_json_file
from dfm_agent.models import Severity
from dfm_agent.net_classify import is_power_net_name, is_protected_trace
from dfm_agent.rules.physics import ipc2221_required_width_mm
from dfm_agent.scanner import available_rules, scan

REPO_ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.parametrize(
    ("current_a", "temp_rise_c", "copper_oz", "internal", "expected_mm", "tol_mm"),
    [
        # 对照源 A: TraceWidthCalculator.com (1.37 mil/oz) & 对照源 B: CalcFormula/WiredWhite/AtlasPCB (1.378 mil/oz)
        (0.5, 10.0, 1.0, False, 0.116, 0.006),
        (1.0, 10.0, 1.0, False, 0.302, 0.005),
        (2.0, 10.0, 1.0, False, 0.786, 0.008),
        (3.0, 10.0, 1.0, False, 1.375, 0.010),
        (5.0, 10.0, 1.0, False, 2.782, 0.015),
        (10.0, 10.0, 1.0, False, 7.236, 0.020),
        (1.0, 10.0, 1.0, True, 0.786, 0.008),
        (2.0, 10.0, 1.0, True, 2.045, 0.012),
        (2.0, 10.0, 2.0, False, 0.393, 0.008),
        (6.0, 20.0, 1.0, False, 2.349, 0.015),
        (2.0, 20.0, 1.0, False, 0.516, 0.008),
    ],
)
def test_v060_ipc2221_dual_source_crosscheck(
    current_a: float,
    temp_rise_c: float,
    copper_oz: float,
    internal: bool,
    expected_mm: float,
    tol_mm: float,
) -> None:
    got = ipc2221_required_width_mm(current_a, temp_rise_c=temp_rise_c, copper_oz=copper_oz, internal=internal)
    assert abs(got - expected_mm) <= tol_mm, f"got={got:.4f} vs expected={expected_mm:.4f}"


def test_v060_trace_current_silent_without_declaration_and_accurate_with_declaration() -> None:
    geo = from_json_file(REPO_ROOT / "cases/case4_physics_current/extracted.json")
    cfg_silent = load_config()
    # 默认未声明 net_currents -> 严守静默品格，0 报
    res_silent = scan(geo, cfg=cfg_silent)
    assert len(res_silent.violations) == 0

    # 声明 VBAT: 2.0 A / ΔT=20℃ / 1oz -> 需 >= 0.516 mm
    cfg_decl = {**cfg_silent, "net_currents": {"VBAT": 2.0}, "current_temp_rise_c": 20.0, "current_copper_oz": 1.0}
    res = scan(geo, cfg=cfg_decl)
    hits = [v for v in res.violations if v.rule_id == "trace_current"]
    assert len(hits) == 2
    by_obj = {v.objects[0]: v for v in hits}
    # 0.20 mm < 0.516 * 0.5 -> fatal
    assert by_obj["T_VBAT_THIN"].severity == Severity.MORTAL
    # 0.40 mm >= 0.516 * 0.5 但 < 0.516 -> cost (warn)
    assert by_obj["T_VBAT_WARN"].severity == Severity.COST
    # 0.60 mm 合规；VDD_3V3 未声明电流 -> 静默不报
    assert "T_VBAT_OK" not in by_obj
    assert "T_UNDECLARED_PWR" not in by_obj
    assert "IPC-2221" in by_obj["T_VBAT_THIN"].basis


def test_v060_creepage_clearance_silent_without_declaration_and_hits_with_user_config() -> None:
    geo = from_json_file(REPO_ROOT / "cases/case5_physics_creepage/extracted.json")
    cfg_silent = load_config()
    # 默认未声明电压 -> 仅工艺几何规则跑，0.20/0.22 mm 均 >= 0.10 mm，0 报
    res_silent = scan(geo, cfg=cfg_silent)
    assert len(res_silent.violations) == 0

    # 第一阶段：用户显式声明电压与档位（ΔV >= 40V -> 0.50 mm）
    cfg_tiers = {
        **cfg_silent,
        "net_voltages": {"HV_48V": 48.0, "GND": 0.0},
        "voltage_clearance_tiers": [{"min_delta_v": 40.0, "min_clearance_mm": 0.50}],
    }
    res_tiers = scan(geo, cfg=cfg_tiers)
    hits = [v for v in res_tiers.violations if v.rule_id == "creepage_clearance"]
    assert len(hits) == 1
    assert set(hits[0].objects) == {"P_HV1", "P_GND1"}
    assert hits[0].severity == Severity.MORTAL
    assert "用户配置" in hits[0].basis

    # 网络对直配模式
    cfg_pairs = {
        **cfg_silent,
        "voltage_clearance_pairs": {"HV_48V|GND": 0.60},
    }
    res_pairs = scan(geo, cfg=cfg_pairs)
    hits_p = [v for v in res_pairs.violations if v.rule_id == "creepage_clearance"]
    assert len(hits_p) == 1
    assert set(hits_p[0].objects) == {"P_HV1", "P_GND1"}


def test_v060_fifteen_rules_registered_and_net_classify_shared() -> None:
    ids = [r["id"] for r in available_rules()]
    assert len(ids) == 15
    assert "trace_current" in ids
    assert "creepage_clearance" in ids
    assert is_power_net_name("VBAT")
    assert is_power_net_name("VDD_3V3")
    assert not is_power_net_name("SPI_MOSI")

    class _DummyTrack:
        width = 0.2
        net = "VBAT"

    assert is_protected_trace(_DummyTrack()) is True


def test_v060_crosscheck_doc_and_boundary_docs_present() -> None:
    crosscheck = (REPO_ROOT / "docs/IPC2221_CROSSCHECK.md").read_text(encoding="utf-8")
    assert "TraceWidthCalculator" in crosscheck
    assert "CalcFormula" in crosscheck
    assert "0.048" in crosscheck and "0.024" in crosscheck

    design = (REPO_ROOT / "docs/DESIGN.md").read_text(encoding="utf-8")
    assert "不做电气仿真" in design and "做查表类物理检查" in design

    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    assert "13 条工艺几何" in readme and "2 条物理查表" in readme
    assert "为什么敢查载流" in readme
