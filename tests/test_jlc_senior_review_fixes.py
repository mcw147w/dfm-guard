"""嘉立创资深产线评审整改专项回归测试。

覆盖：
1. scan --project 无桌面客户端时自动离线回退解析 .epcb2
2. cost 国内站（CNY）/ 海外站（USD）双口径与 100×100mm 特价提示
3. panelize TOP-3 推荐文案自洽（不再在面积料费高于 #2 时误称「总料费最低」）
4. fixer 防断网保护（已连线过孔禁止平移）与防毁阻抗/电源线保护（敏感网络禁止自动收窄）
5. smt_audit 盘中孔（Via-in-Pad）、小孔径过孔（<0.30mm）与合理化评分
"""

from __future__ import annotations

from pathlib import Path

from dfm_agent.config import load_config
from dfm_agent.cost import compare_fab_matrix, estimate
from dfm_agent.extractor import load_geometry
from dfm_agent.fixer import generate_fixes
from dfm_agent.models import Board, FixAction, Geometry, Pad, Point, Track, Via
from dfm_agent.panelize import CutType, PanelSpec, recommend_panel_plans
from dfm_agent.scanner import scan
from dfm_agent.smt_audit import audit_smt_readiness

ROOT = Path(__file__).resolve().parents[1]


def test_load_geometry_project_offline_epcb2_fallback():
    """无 lceda-pro 客户端时，--project 应自动降级离线解析工程内的 .epcb2。"""
    eprj3 = ROOT / "third_party" / "aidileide" / "case1-blink-baseline" / "blink.eprj3"
    geo = load_geometry(project=eprj3, exe="/nonexistent/lceda-pro-missing")
    assert geo.board.width > 0 and geo.board.height > 0


def test_cost_region_cn_vs_intl_and_special_tier_note():
    """国内站默认人民币优先，海外站使用美元；100×100mm 5片输出特价框说明。"""
    est = estimate(96.52, 49.53, layers=2, qty=5, finish="osp")
    assert any("特价框" in n and "¥5" in n for n in est.notes)

    mx_cn = compare_fab_matrix(300.0, 220.0, region="cn")
    assert mx_cn["spec"]["region"] == "cn"
    assert mx_cn["spec"]["oversize_surcharge_cny"] > 0
    assert any("¥400" in w for w in mx_cn["warnings"])

    mx_intl = compare_fab_matrix(300.0, 220.0, region="intl")
    assert mx_intl["spec"]["region"] == "intl"
    assert any("$57.46" in w and "¥" not in w for w in mx_intl["warnings"])


def test_panelize_top3_reason_does_not_falsely_claim_lowest_cost():
    """当 100×100 特价框方案面积料费高于 #2 时，推荐理由不得误称「总料费最低」。"""
    spec = PanelSpec(rail=5.0, cut=CutType.VCUT)
    opts = recommend_panel_plans(40.0, 30.0, spec, need_qty=30)
    assert len(opts) >= 2
    min_cost = min(o.total_cost_cny for o in opts)
    top = opts[0]
    if top.total_cost_cny > min_cost + 1e-6:
        assert "总料费最低" not in top.reason
        assert "特价" in top.reason


def test_fixer_protects_connected_via_and_impedance_power_trace():
    """已连线过孔不得直接平移（防断网）；电源/差分线不得自动收窄（防毁阻抗/载流）。"""
    cfg = load_config()
    geo = Geometry(
        board=Board(width=40.0, height=40.0),
        pads=[
            Pad(id="P1", net="SIG_A", x=10.0, y=10.0, w=1.0, h=1.0, layer="top"),
        ],
        vias=[
            # 距 P1 边缘仅 0.05mm，且直接连着一段走线
            Via(id="V1", net="SIG_B", x=10.80, y=10.0, drill=0.3, pad=0.5),
        ],
        tracks=[
            Track(id="T_CONN", net="SIG_B", width=0.20, layer="top", pts=[Point(10.80, 10.0), Point(15.0, 10.0)]),
            # 两条间距不足的敏感网络走线（USB_DP 与 VCC_5V）
            Track(id="T_USB", net="USB_DP", width=0.25, layer="top", pts=[Point(20.0, 20.0), Point(25.0, 20.0)]),
            Track(id="T_PWR", net="VCC_5V", width=0.60, layer="top", pts=[Point(20.0, 20.48), Point(25.0, 20.48)]),
        ],
    )
    res = scan(geo, cfg=cfg)
    fixes = generate_fixes(res.violations, geo, cfg)

    via_fixes = [f for f in fixes if f.target == "V1" or "V1" in f.expect or "过孔 V1" in f.expect]
    assert via_fixes, "应命中 V1 相关违例修复项"
    assert all(f.action == FixAction.MANUAL for f in via_fixes)

    ct_fixes = [
        f for f in fixes
        if f.violation_id in {v.vid for v in res.violations if v.rule_id == "clearance_track"}
    ]
    assert ct_fixes, "应命中 USB_DP / VCC_5V 走线间距违例"
    assert all(f.action == FixAction.MANUAL for f in ct_fixes)


def test_smt_audit_via_in_pad_micro_drill_and_calibrated_score():
    """SMT 预审应检出盘中孔与 <0.30mm 高密过孔，并对正常参考板给出合理评分。"""
    geo = Geometry(
        board=Board(width=60.0, height=50.0),
        pads=[Pad(id="P_SMD", net="GND", x=20.0, y=20.0, w=1.2, h=1.2, layer="top", is_smd=True)],
        vias=[
            Via(id="V_IN_PAD", net="GND", x=20.0, y=20.0, drill=0.20, pad=0.45),
        ],
    )
    res = audit_smt_readiness(geo, region="cn")
    assert len(res.via_in_pad_hits) == 1
    assert res.micro_drill_via_count == 1
    assert any("盘中孔" in w for w in res.warnings)
    assert any("0.30mm" in w for w in res.warnings)

    # 官方 4 层参考板（已配 5mm 工艺边）评分不应被误伤至不及格
    official = load_geometry(snapshot=ROOT / "cases" / "official" / "extracted.json")
    off_res = audit_smt_readiness(official, rail_mm=5.0, region="cn")
    assert off_res.readiness_score >= 80
