"""v0.7.0 验收测试：IPC-2221B Table 6-1 双源对照、本地轻桥物理查表参数透传与 EDA 侧边栏物理查表 UI。"""

from __future__ import annotations

import json
import threading
import urllib.request
from pathlib import Path

import pytest

from dfm_agent.config import load_config
from dfm_agent.extractor import from_json_file
from dfm_agent.rules.physics import ipc2221b_required_clearance_mm
from dfm_agent.scanner import scan
from dfm_agent.server import create_server

REPO_ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.parametrize(
    ("delta_v", "b1", "b2", "b4"),
    [
        # 双源核验：SMPSPowerSupply & Summonmade (IPC-2221B Table 6-1, mm)
        (15.0, 0.05, 0.10, 0.05),
        (30.0, 0.05, 0.10, 0.05),
        (48.0, 0.10, 0.60, 0.13),
        (50.0, 0.10, 0.60, 0.13),
        (100.0, 0.10, 0.60, 0.13),
        (150.0, 0.20, 0.60, 0.40),
        (170.0, 0.20, 1.25, 0.40),
        (250.0, 0.20, 1.25, 0.40),
        (300.0, 0.20, 1.25, 0.40),
        (500.0, 0.25, 2.50, 0.80),
        (1000.0, 1.50, 5.00, 2.325),
    ],
)
def test_v070_ipc2221b_table_6_1_dual_source(delta_v: float, b1: float, b2: float, b4: float) -> None:
    assert ipc2221b_required_clearance_mm(delta_v, "B1") == pytest.approx(b1, abs=1e-4)
    assert ipc2221b_required_clearance_mm(delta_v, "B2") == pytest.approx(b2, abs=1e-4)
    assert ipc2221b_required_clearance_mm(delta_v, "B4") == pytest.approx(b4, abs=1e-4)


def test_v070_creepage_ipc2221b_b2_vs_b4_and_silent_default() -> None:
    geo = from_json_file(REPO_ROOT / "cases/case5_physics_creepage/extracted.json")
    base_cfg = load_config()
    # 未声明电压 -> 默认静默 0 报
    assert len(scan(geo, cfg=base_cfg).violations) == 0

    # 48V 压差下：B2 裸铜外层需 0.60 mm，P_HV1/P_GND1 实测 0.22 mm -> 命中；P_HV2/P_GND2 实测 0.80 mm -> 合规
    cfg_b2 = {
        **base_cfg,
        "net_voltages": {"HV_48V": 48.0, "GND": 0.0},
        "voltage_clearance_standard": "ipc2221b",
        "voltage_surface_class": "B2",
    }
    res_b2 = scan(geo, cfg=cfg_b2)
    hits_b2 = [v for v in res_b2.violations if v.rule_id == "creepage_clearance"]
    assert len(hits_b2) == 1
    assert set(hits_b2[0].objects) == {"P_HV1", "P_GND1"}
    assert hits_b2[0].limit == pytest.approx(0.60, abs=1e-4)
    assert "IPC-2221B Table 6-1" in hits_b2[0].basis

    # 325V 峰值（230VAC）下：B4 阻焊外层需 0.80 mm，P_HV1/P_GND1(0.22mm) 命中，P_HV2/P_GND2(0.80mm) 合规
    cfg_b4_hv = {
        **base_cfg,
        "net_voltages": {"HV_48V": 325.0, "GND": 0.0},
        "voltage_clearance_standard": "ipc2221b",
        "voltage_surface_class": "B4",
    }
    res_b4 = scan(geo, cfg=cfg_b4_hv)
    hits_b4 = [v for v in res_b4.violations if v.rule_id == "creepage_clearance"]
    assert len(hits_b4) == 1
    assert hits_b4[0].limit == pytest.approx(0.80, abs=1e-4)


def test_v070_serve_scan_accepts_physics_overrides() -> None:
    srv = create_server("127.0.0.1", 0)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        url = f"http://127.0.0.1:{port}/api/scan"
        payload = {
            "geometry_path": str(REPO_ROOT / "cases/case4_physics_current/extracted.json"),
            "profile": "jlc_default",
            "net_currents": {"VBAT": 2.0},
            "current_temp_rise_c": 20.0,
        }
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        assert data["ok"] is True
        rules_hit = {v["rule"] for v in data["violations"]}
        assert "trace_current" in rules_hit
        assert data["summary"]["fatal"] == 1
    finally:
        srv.shutdown()
        srv.server_close()
        t.join(timeout=3)


def test_v070_extension_physics_ui_and_crosscheck_doc() -> None:
    panel_html = (REPO_ROOT / "extensions/lceda-dfm-guard/iframe/panel.html").read_text(encoding="utf-8")
    assert 'id="netCurrents"' in panel_html
    assert 'id="netVoltages"' in panel_html
    assert 'id="surfaceClass"' in panel_html
    assert "IPC-2221B" in panel_html

    doc = (REPO_ROOT / "docs/IPC2221B_CLEARANCE_CROSSCHECK.md").read_text(encoding="utf-8")
    assert "SMPSPowerSupply" in doc
    assert "Summonmade" in doc
    assert "0.00305" in doc
