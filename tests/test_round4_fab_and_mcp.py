"""第四轮升级测试：全模式 DXF/Gerber 导出、一键板厂工艺包 ZIP 与 MCP Server 扩展工具。"""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

from dfm_agent.cad_export import (
    export_multi_fab_package_zip,
    export_panel_dxf,
    export_panel_gerber_gko,
    export_single_fab_package_zip,
    export_yinyang_dxf,
    export_yinyang_fab_package_zip,
    export_yinyang_gerber_gko,
)
from dfm_agent.mcp_server import handle_request
from dfm_agent.multi_panel import BoardItem, solve_multi_board
from dfm_agent.panelize import CutType, PanelSpec, solve_grid
from dfm_agent.yinyang import solve_yin_yang


def test_single_panel_dxf_and_gerber():
    spec = PanelSpec(max_w=100.0, max_h=100.0, rail=5.0, spacing=0.0, cut=CutType.VCUT)
    res = solve_grid(40.0, 30.0, spec)
    assert res.ok and res.total >= 4

    dxf = export_panel_dxf(res, spec)
    assert "AC1009" in dxf
    assert "OUTLINE" in dxf and "SUB_BOARDS" in dxf and "TOOLING" in dxf and "FIDUCIAL" in dxf
    assert dxf.strip().endswith("EOF")

    gko = export_panel_gerber_gko(res, spec)
    assert "%MOMM*%" in gko and "%FSLAX35Y35*%" in gko
    assert "G04 Tooling Holes 2.0mm" in gko
    assert "D03*" not in gko
    assert gko.strip().endswith("M02*")


def test_yinyang_dxf_top_bottom_layers_and_gerber():
    spec = PanelSpec(max_w=100.0, max_h=100.0, rail=5.0, spacing=0.0, cut=CutType.VCUT)
    yy = solve_yin_yang(40.0, 30.0, spec, thickness_mm=1.6)
    assert yy.ok and yy.pairs >= 1

    dxf = export_yinyang_dxf(yy)
    assert "TOP_BOARDS" in dxf and "BOTTOM_BOARDS" in dxf
    assert "TOP" in dxf and "BOTTOM" in dxf

    gko = export_yinyang_gerber_gko(yy)
    assert "Yin-Yang" in gko and "%MOMM*%" in gko and gko.strip().endswith("M02*")


def test_fab_package_zip_all_three_modes(tmp_path: Path):
    spec = PanelSpec(max_w=100.0, max_h=100.0, rail=5.0, spacing=0.0, cut=CutType.VCUT)

    # 1. Single mode
    single_res = solve_grid(40.0, 30.0, spec)
    z_single = export_single_fab_package_zip(
        single_res, spec, 40.0, 30.0, tmp_path / "single.zip", thickness_mm=1.6, layers=2,
    )
    # 2. Yin-Yang mode
    yy_res = solve_yin_yang(40.0, 30.0, spec, thickness_mm=1.6)
    z_yy = export_yinyang_fab_package_zip(yy_res, tmp_path / "yinyang.zip", thickness_mm=1.6, layers=4)
    # 3. Multi mode
    multi_res = solve_multi_board(
        [BoardItem("MCU", 45.0, 35.0, 1), BoardItem("Key", 30.0, 20.0, 2)],
        max_w=100.0, max_h=100.0, rail=5.0, cut=CutType.VCUT,
    )
    z_multi = export_multi_fab_package_zip(multi_res, tmp_path / "multi.zip", thickness_mm=1.6, layers=2)

    expected = {"panel.dxf", "panel.gko", "panel.html", "FAB_README.txt", "manifest.json"}
    for zp in (z_single, z_yy, z_multi):
        assert zp.exists() and zp.stat().st_size > 1000
        with zipfile.ZipFile(zp, "r") as zf:
            names = set(zf.namelist())
            assert expected.issubset(names)
            readme = zf.read("FAB_README.txt").decode("utf-8")
            assert "JLCPCB" in readme and "嘉立创" in readme
            manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
            assert manifest["mode"] in ("single", "yinyang", "multi")


def test_mcp_server_exposes_yinyang_and_fab_package(tmp_path: Path):
    list_resp = handle_request({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert list_resp is not None
    names = {t["name"] for t in list_resp["result"]["tools"]}
    assert "panelize_yin_yang" in names
    assert "panelize_export_fab_package" in names
    assert len(names) >= 10

    # Call panelize_yin_yang with DXF + ZIP export
    yy_dxf = tmp_path / "yy.dxf"
    yy_zip = tmp_path / "yy_fab.zip"
    call_yy = handle_request({
        "jsonrpc": "2.0",
        "id": 2,
        "method": "tools/call",
        "params": {
            "name": "panelize_yin_yang",
            "arguments": {
                "board_w": 40.0,
                "board_h": 30.0,
                "panel_w": 100.0,
                "panel_h": 100.0,
                "dxf_out": str(yy_dxf),
                "pack_zip_out": str(yy_zip),
            },
        },
    })
    assert call_yy is not None and not call_yy["result"]["isError"]
    yy_data = json.loads(call_yy["result"]["content"][0]["text"])
    assert yy_data["ok"] and yy_data["pairs"] >= 1
    assert yy_dxf.exists() and yy_zip.exists()

    # Call panelize_export_fab_package in multi mode
    multi_zip = tmp_path / "multi_fab.zip"
    call_pkg = handle_request({
        "jsonrpc": "2.0",
        "id": 3,
        "method": "tools/call",
        "params": {
            "name": "panelize_export_fab_package",
            "arguments": {
                "mode": "multi",
                "boards": [{"name": "A", "w": 40, "h": 30, "qty": 2}],
                "panel_w": 100.0,
                "panel_h": 100.0,
                "zip_out": str(multi_zip),
            },
        },
    })
    assert call_pkg is not None and not call_pkg["result"]["isError"]
    pkg_data = json.loads(call_pkg["result"]["content"][0]["text"])
    assert pkg_data["ok"] and pkg_data["mode"] == "multi"
    assert multi_zip.exists()
