"""对抗性实测回归集：钉死嘉立创官网工艺口径、异网过孔短路检出与自动修复事务回滚。

对应独立工程师评审中暴露的 4 类 P0 级问题：
1. 严格按嘉立创官网 vtechnology.html 参数设计的合规板必须 0 误报
   （含官方最小过孔 0.15/0.25、官方推荐过孔 0.30/0.45、焊盘间距 0.15mm、线宽 0.10mm、板边距 0.20mm）
2. 异网过孔物理重叠短路与孔边到孔边 <0.20mm 必须检出 fatal（clearance_via_via）
3. 自动修复陷阱板：扩大过孔外径若会与相邻异网过孔碰撞制造短路，事务安全门必须回滚，
   严禁输出 clean=True / 0 违例通行证
4. 全部 13 条规则 × 4 套官方配置预设，`rules` / `format_basis` 口径与 YAML 配置严格单一真源一致
"""

from __future__ import annotations

import pytest

from dfm_agent.config import available_profiles, load_config
from dfm_agent.pipeline import run_with_fixes
from dfm_agent.scanner import available_rules, scan
from dfm_agent.models import Board, FixAction, Geometry, Pad, Point, Severity, Track, Via


def test_jlc_official_compliant_board_zero_false_positives():
    """严格按嘉立创官网 1-2 层 1oz 绿油工艺下限/推荐值设计的板子，必须 0 误报。"""
    geom = Geometry(
        board=Board(width=30.0, height=20.0, layer_stack=["L1", "L2"]),
        pads=[
            # 焊盘间距 0.15mm（官网 1oz 彩油 >=0.10mm 合规）
            Pad("P1", "VCC", x=5.0, y=5.0, w=1.0, h=0.6),
            Pad("P2", "GND", x=6.15, y=5.0, w=1.0, h=0.6),
            # 距板边 0.20mm（官网锣边 >=0.20mm 合规）
            Pad("P_EDGE", "SIG", x=0.70, y=15.0, w=1.0, h=0.6),
        ],
        vias=[
            # 嘉立创官网最小过孔 0.15/0.25（单边环宽 0.05mm 合规）
            Via("VIA_MIN", "VCC", x=12.0, y=10.0, drill=0.15, pad=0.25),
            # 嘉立创官网推荐过孔 0.30/0.45（外径比内径大 0.15mm，单边环宽 0.075mm 合规）
            Via("VIA_REC", "GND", x=15.0, y=10.0, drill=0.30, pad=0.45),
        ],
        tracks=[
            # 官网最小线宽 0.10mm 合规
            Track("TRK_MIN", "SIG", width=0.10, pts=[Point(18.0, 5.0), Point(25.0, 5.0)], layer="top"),
        ],
        nets={"VCC": 2, "GND": 2, "SIG": 2},
    )
    res = scan(geom, load_config())
    assert res.violations == [], f"官方合规板出现误报: {[v.to_dict() for v in res.violations]}"


def test_different_net_via_overlap_short_caught_as_fatal():
    """两个异网过孔物理重叠（短路）+ 孔边距 0.15mm，必须由 clearance_via_via 检出 fatal。"""
    # 中心距 0.45mm，孔径 0.30mm -> 孔边距 0.15mm < 0.20mm；外径 0.66mm -> 焊盘重叠 -0.21mm
    geom = Geometry(
        board=Board(width=20.0, height=20.0, layer_stack=["L1", "L2"]),
        vias=[
            Via("VIA_VCC", "VCC", x=10.00, y=10.0, drill=0.30, pad=0.66),
            Via("VIA_GND", "GND", x=10.45, y=10.0, drill=0.30, pad=0.66),
        ],
        nets={"VCC": 1, "GND": 1},
    )
    res = scan(geom, load_config())
    via_vs = [v for v in res.violations if v.rule_id == "clearance_via_via"]
    assert len(via_vs) == 1
    v = via_vs[0]
    assert v.severity == Severity.MORTAL
    assert v.measured < 0.0  # 物理重叠为负值


def test_hole_to_hole_violation_without_pad_overlap_caught():
    """焊盘未重叠（外径 0.30mm，间距 0.15mm >= 0.10mm），但孔边距 0.15mm < 0.20mm，必须检出 fatal。"""
    # drill=0.20, pad=0.30 (ring=0.05 合规), 中心距 0.35mm -> 孔边距 0.15mm < 0.20mm, 焊盘距 0.05mm < 0.10mm
    # 若 drill=0.20, pad=0.30, 中心距 0.38mm -> 孔边距 0.18mm < 0.20mm, 焊盘距 0.08mm
    # 若同网两孔 drill=0.20, pad=0.30, 中心距 0.35mm -> 同网仅检孔边到孔边 0.15mm < 0.20mm
    geom = Geometry(
        board=Board(width=20.0, height=20.0, layer_stack=["L1", "L2"]),
        vias=[
            Via("VIA_A", "GND", x=10.00, y=10.0, drill=0.20, pad=0.30),
            Via("VIA_B", "GND", x=10.35, y=10.0, drill=0.20, pad=0.30),
        ],
        nets={"GND": 2},
    )
    res = scan(geom, load_config())
    via_vs = [v for v in res.violations if v.rule_id == "clearance_via_via"]
    assert len(via_vs) == 1
    assert via_vs[0].severity == Severity.MORTAL
    assert via_vs[0].measured == pytest.approx(0.15, abs=1e-4)
    assert via_vs[0].limit == pytest.approx(0.20, abs=1e-4)


def test_autofix_trap_board_rolls_back_instead_of_manufacturing_short():
    """修复陷阱板：VIA_X 环宽不足，但扩盘后会与紧邻异网 VIA_Y 碰撞短路。
    事务安全门必须自动回滚该 RESIZE_VIA 修复，不得输出 clean=True。
    """
    # VIA_X: drill=0.30, pad=0.36 -> 环宽 0.03mm < 0.05mm（违规），建议扩至 pad=0.42
    # VIA_Y: drill=0.30, pad=0.45（合规），置于 x=10.51 ->
    #   修复前：焊盘距 = 0.51 - 0.18 - 0.225 = 0.105mm >= 0.10mm（合规），孔边距 = 0.51 - 0.30 = 0.21mm >= 0.20mm（合规）
    #   若执行 RESIZE_VIA(pad=0.42)：焊盘距 = 0.51 - 0.21 - 0.225 = 0.075mm < 0.10mm（触发新致命违例！）
    geom = Geometry(
        board=Board(width=20.0, height=20.0, layer_stack=["L1", "L2"]),
        vias=[
            Via("VIA_X", "VCC", x=10.00, y=10.0, drill=0.30, pad=0.36),
            Via("VIA_Y", "GND", x=10.51, y=10.0, drill=0.30, pad=0.45),
        ],
        nets={"VCC": 1, "GND": 1},
    )
    run = run_with_fixes(geom, load_config())
    assert run.before.fatal_count == 1
    assert run.before.violations[0].rule_id == "via_annular_ring"
    # 安全门必须回滚，不得应用该破坏性修复
    assert len(run.applied) == 0
    assert len(run.skipped) == 1
    assert run.skipped[0].action == FixAction.MANUAL
    assert "回滚" in run.skipped[0].expect
    assert len(run.regressions) == 0
    # 复扫不得发“可下单通行证”
    assert run.after.fatal_count >= 1
    assert run.clean is False


@pytest.mark.parametrize("profile_name", sorted(available_profiles().keys()))
def test_rules_basis_matches_active_config_single_source_of_truth(profile_name):
    """全部 13 条规则在 4 套官方预设下，rules/explain 显示的工艺依据数字必须与生效 YAML 严格一致。"""
    cfg = load_config(profile=profile_name)
    rules = {r["id"]: r for r in available_rules(cfg)}
    assert len(rules) == 13
    assert f"{cfg['min_pad_to_pad_mm']:.2f} mm" in rules["clearance_pad_pad"]["basis"]
    assert f"{cfg['min_via_to_pad_mm']:.2f} mm" in rules["via_to_pad"]["basis"]
    assert f"{cfg['min_via_to_via_mm']:.2f} mm" in rules["clearance_via_via"]["basis"]
    assert f"{cfg['min_hole_to_hole_mm']:.2f} mm" in rules["clearance_via_via"]["basis"]
    assert f"{cfg['min_annular_ring_mm']:.3f} mm" in rules["via_annular_ring"]["basis"]
    assert f"{cfg['min_soldermask_bridge_mm']:.2f} mm" in rules["soldermask_bridge"]["basis"]
    assert f"{cfg['min_board_edge_margin_mm']:.2f} mm" in rules["board_edge_margin"]["basis"]
    assert f"{cfg['min_trace_width_mm']:.2f} mm" in rules["trace_width"]["basis"]
    assert f"{cfg['vcut_min_tab_mm']:.2f} mm" in rules["vcut_margin"]["basis"]
    assert f"{cfg['vcut_clearance_mm']:.2f} mm" in rules["vcut_margin"]["basis"]


def test_autofix_trap2_rolls_back_when_existing_violation_worsens():
    """修复陷阱板 2（已有违例恶化拦截）：修复前 VIA_X 与 VIA_Y 已有 clearance_via_via 违例（0.030mm < 0.10mm），
    若执行 RESIZE_VIA(pad 0.36->0.42) 会使同 key 违例恶化至 0.000mm，安全门必须拦截回滚。
    """
    # VIA_X: drill=0.30, pad=0.36 -> ring=0.030 < 0.050 (违规，建议扩至 pad=0.42)
    # VIA_Y: drill=0.30, pad=0.45 位于 x=10.435 ->
    #   修复前盘距 = 0.435 - 0.18 - 0.225 = 0.030mm < 0.10mm（已有 clearance_via_via 违例）
    #   若扩盘至 0.42：盘距 = 0.435 - 0.21 - 0.225 = 0.000mm（物理接触，已有违例恶化！）
    geom = Geometry(
        board=Board(width=20.0, height=20.0, layer_stack=["L1", "L2"]),
        vias=[
            Via("VIA_X", "VCC", x=10.00, y=10.0, drill=0.30, pad=0.36),
            Via("VIA_Y", "GND", x=10.435, y=10.0, drill=0.30, pad=0.45),
        ],
        nets={"VCC": 1, "GND": 1},
    )
    run = run_with_fixes(geom, load_config())
    assert len(run.applied) == 0
    assert any("已有违例恶化" in fx.expect for fx in run.skipped)
    assert run.clean is False
