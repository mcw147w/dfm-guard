"""第 5~10 轮升级全量测试：Excellon .DRL 钻孔/邮票孔、嘉立创全景比价、SARIF 2.1.0、SMT 贴片预审、12 MCP 工具与 Playground 2.0。"""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

from dfm_agent.cad_export import (
    export_multi_fab_package_zip,
    export_multi_panel_drill_drl,
    export_panel_drill_drl,
    export_yinyang_drill_drl,
)
from dfm_agent.cost import compare_fab_matrix
from dfm_agent.extractor import from_json_file
from dfm_agent.mcp_server import handle_request
from dfm_agent.models import Geometry, Board, Pad
from dfm_agent.multi_panel import BoardItem, solve_multi_board
from dfm_agent.panelize import CutType, PanelSpec, solve_grid
from dfm_agent.sarif import SARIF_VERSION, to_sarif, write_sarif
from dfm_agent.scanner import scan
from dfm_agent.smt_audit import audit_smt_readiness
from dfm_agent.yinyang import solve_yin_yang


def test_round5_excellon_drill_vcut_and_stamp_mouse_bites(tmp_path: Path):
    # V-CUT mode: T01 tooling holes only
    spec_v = PanelSpec(max_w=100.0, max_h=100.0, rail=5.0, spacing=0.0, cut=CutType.VCUT)
    res_v = solve_grid(40.0, 30.0, spec_v)
    drl_v = export_panel_drill_drl(res_v, spec_v)
    assert "M48" in drl_v and "METRIC,TZ" in drl_v and "T01C2.000" in drl_v
    assert "T02C0.600" not in drl_v and drl_v.strip().endswith("M30")

    # STAMP mode: T01 tooling holes + T02 Ø0.80mm mouse-bite holes
    spec_s = PanelSpec(max_w=120.0, max_h=120.0, rail=5.0, spacing=1.6, cut=CutType.STAMP)
    res_s = solve_grid(40.0, 30.0, spec_s)
    drl_s = export_panel_drill_drl(res_s, spec_s)
    assert "T01C2.000" in drl_s and "T02C0.600" in drl_s

    # Yin-Yang + Multi-panel DRL + ZIP contains panel.drl
    yy = solve_yin_yang(40.0, 30.0, spec_s)
    assert "T02C0.600" in export_yinyang_drill_drl(yy)

    multi = solve_multi_board(
        [BoardItem("A", 40.0, 30.0, 2)],
        max_w=120.0, max_h=120.0, rail=5.0, spacing=1.6, cut=CutType.STAMP,
    )
    assert "T02C0.600" in export_multi_panel_drill_drl(multi)
    zp = export_multi_fab_package_zip(multi, tmp_path / "fab.zip")
    with zipfile.ZipFile(zp) as zf:
        assert "panel.drl" in zf.namelist()
        assert "T02C0.600" in zf.read("panel.drl").decode("utf-8")


def test_round6_fab_quote_matrix_and_warnings():
    mx_small = compare_fab_matrix(80.0, 60.0, layers=2, copper_oz=1.0, soldermask="green")
    assert mx_small["spec"]["within_100x100"] is True
    assert len(mx_small["finishes"]) == 4
    assert len(mx_small["finishes"][0]["tiers"]) == 5
    # 100x100 5pcs 2L leaded HASL special tier
    assert mx_small["finishes"][0]["tiers"][0]["total_cny"] == 5.0

    mx_heavy = compare_fab_matrix(150.0, 120.0, layers=4, copper_oz=2.0, soldermask="black")
    assert mx_heavy["spec"]["within_100x100"] is False
    assert any("2oz" in w for w in mx_heavy["warnings"])
    assert any("黑油" in w for w in mx_heavy["warnings"])


def test_round7_sarif_v210_export(tmp_path: Path):
    geo = from_json_file(Path("cases/case1_clearance/extracted.json"))
    res = scan(geo)
    sarif = to_sarif(res, artifact_uri="cases/case1_clearance/board.epcb2")
    assert sarif["version"] == SARIF_VERSION
    run = sarif["runs"][0]
    assert run["tool"]["driver"]["name"] == "dfm-guard"
    assert len(run["tool"]["driver"]["rules"]) == 13
    assert len(run["results"]) == len(res.violations)
    assert any(r["level"] == "error" for r in run["results"])

    out_p = write_sarif(res, tmp_path / "dfm.sarif")
    loaded = json.loads(out_p.read_text(encoding="utf-8"))
    assert loaded["version"] == "2.1.0"


def test_round8_smt_audit_fine_pitch_and_clamp_risk():
    geo = Geometry(
        board=Board(width=50.0, height=40.0),
        pads=[
            # Near board edge (<3mm) -> clamp risk
            Pad(id="P_EDGE", net="VCC", layer="F.Cu", x=1.2, y=10.0, w=1.0, h=1.0),
            # Fine-pitch 0.40mm IC pins -> should recommend 0.10mm stencil
            Pad(id="IC1_1", net="D0", layer="F.Cu", x=25.0, y=20.0, w=0.22, h=0.8),
            Pad(id="IC1_2", net="D1", layer="F.Cu", x=25.4, y=20.0, w=0.22, h=0.8),
            Pad(id="IC1_3", net="D2", layer="F.Cu", x=25.8, y=20.0, w=0.22, h=0.8),
        ],
    )
    audit = audit_smt_readiness(geo, rail_mm=3.0, cut="vcut")
    assert len(audit.edge_clamp_risk_pads) == 1
    assert audit.min_pad_pitch_mm is not None and abs(audit.min_pad_pitch_mm - 0.4) < 0.02
    assert audit.recommended_stencil_mm == 0.10
    assert audit.fine_pitch_pairs >= 2
    assert audit.readiness_score < 100
    assert len(audit.checklist) >= 4


def test_round8_mcp_server_12_tools_cost_and_smt(tmp_path: Path):
    list_resp = handle_request({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert list_resp is not None
    names = {t["name"] for t in list_resp["result"]["tools"]}
    assert "dfm_cost_quote" in names
    assert "dfm_smt_audit" in names
    assert len(names) == 13

    quote_resp = handle_request({
        "jsonrpc": "2.0", "id": 2, "method": "tools/call",
        "params": {
            "name": "dfm_cost_quote",
            "arguments": {"board_w": 80, "board_h": 60, "layers": 4, "copper_oz": 2.0},
        },
    })
    assert quote_resp is not None and not quote_resp["result"]["isError"]
    qdata = json.loads(quote_resp["result"]["content"][0]["text"])
    assert qdata["spec"]["layers"] == 4 and len(qdata["finishes"]) == 4

    smt_resp = handle_request({
        "jsonrpc": "2.0", "id": 3, "method": "tools/call",
        "params": {
            "name": "dfm_smt_audit",
            "arguments": {"geometry_path": "cases/official/extracted.json"},
        },
    })
    assert smt_resp is not None and not smt_resp["result"]["isError"]
    sdata = json.loads(smt_resp["result"]["content"][0]["text"])
    assert sdata["pad_count"] == 719 and sdata["recommended_stencil_mm"] in (0.10, 0.12)

    # Also test drill_out via MCP panelize_solve
    drl_p = tmp_path / "mcp.drl"
    pz_resp = handle_request({
        "jsonrpc": "2.0", "id": 4, "method": "tools/call",
        "params": {
            "name": "panelize_solve",
            "arguments": {"board_w": 40, "board_h": 30, "panel_w": 100, "panel_h": 100, "cut": "stamp", "drill_out": str(drl_p)},
        },
    })
    assert pz_resp is not None and not pz_resp["result"]["isError"]
    assert drl_p.exists() and "T02C0.600" in drl_p.read_text(encoding="utf-8")


def test_round9_playground_v2_features_present():
    html = Path("docs/demo/playground.html").read_text(encoding="utf-8")
    for token in ("renderIsoSvg", "toggleViewMode", "downloadDrill", "downloadGerber", "renderQuoteMatrix", "parseEpcb2"):
        assert token in html, f"playground.html missing {token}"


def test_round10_official_jlc_spec_alignment():
    from dfm_agent.cad_export import _tooling_and_fiducials
    _, fids = _tooling_and_fiducials(100.0, 100.0, 5.0)
    assert len(fids) == 3
    for fx, fy in fids:
        assert min(fx, 100.0 - fx, fy, 100.0 - fy) >= 3.85 - 1e-6

    res_tiny = solve_multi_board(
        [BoardItem("TinySensor", 14.0, 30.0, 2)],
        max_w=100.0, max_h=100.0, rail=5.0, cut=CutType.VCUT, thickness_mm=0.8,
    )
    assert res_tiny.ok
    assert any("15mm" in w for w in res_tiny.warnings)
    assert any("5.0mm" in w for w in res_tiny.warnings)
