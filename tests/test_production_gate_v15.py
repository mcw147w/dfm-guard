"""Production Gate v15 — 锁定 Round-2 最终签收红队复审全部 12 项 P0 与关键 P1 修复。"""

from __future__ import annotations

import io
import json
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from dfm_agent import __main__ as cli_main
from dfm_agent.cad_export import export_multi_panel_dxf
from dfm_agent.config import load_config
from dfm_agent.epcb2 import parse_epcb2, to_geometry_dict
from dfm_agent.extractor import from_dict
from dfm_agent.junit import to_junit_xml
from dfm_agent.mcp_server import handle_request, serve_stdio
from dfm_agent.models import (
    Board,
    Fix,
    FixAction,
    Geometry,
    Pad,
    Point,
    ScanResult,
    Severity,
    Track,
    Via,
    Violation,
    Zone,
)
from dfm_agent.multi_panel import BoardItem, solve_multi_board
from dfm_agent.panelize import CutType, PanelSpec, check_panel_dfm, solve_grid
from dfm_agent.pipeline import scan
from dfm_agent.project_writer import write_fixes_to_project
from dfm_agent.smt_audit import audit_smt_readiness


def _rec(head: dict, body: dict) -> str:
    return (
        json.dumps(head, ensure_ascii=False, separators=(",", ":"))
        + "||"
        + json.dumps(body, ensure_ascii=False, separators=(",", ":"))
        + "|"
    )


# ---------------------------------------------------------------------------
# P0-1: epcb2 零孔径 hole dict 不得把 SMD 焊盘误判为 through
# ---------------------------------------------------------------------------
def test_v15_epcb2_zero_hole_dict_stays_smd(tmp_path: Path) -> None:
    epcb = tmp_path / "zero_hole.epcb2"
    lines = [
        _rec({"type": "DOCHEAD", "ticket": 1}, {"docType": "PCB", "uuid": "pcb-1"}),
        _rec({"type": "POLY", "id": "OUT1"}, {"layerId": 11, "path": ["R", 0, 2000, 2000, -2000]}),
        # SMD 焊盘在嘉立创 EDA 中常带 {"type": "ROUND", "width": 0, "height": 0}
        _rec(
            {"type": "PAD", "id": "p_smd"},
            {
                "layerId": 1,
                "num": "1",
                "centerX": 500.0,
                "centerY": 500.0,
                "padAngle": 0,
                "hole": {"type": "ROUND", "width": 0, "height": 0},
                "defaultPad": {"padType": "RECT", "width": 40.0, "height": 40.0, "radius": 0},
                "net": "VCC",
            },
        ),
    ]
    epcb.write_text("\n".join(lines) + "\n", encoding="utf-8")
    parsed = parse_epcb2(epcb)
    assert len(parsed.pads) == 1
    p = parsed.pads[0]
    assert p["layer"] == "top"
    assert p.get("hole_diameter") is None
    geo = from_dict(to_geometry_dict(parsed))
    assert geo.pads[0].is_smd is True


# ---------------------------------------------------------------------------
# P0-2: epcb2 旋转封装内 ATTR 位号偏移必须随封装 angle 旋转
# ---------------------------------------------------------------------------
def test_v15_epcb2_rotated_component_attr_offset(tmp_path: Path) -> None:
    epcb = tmp_path / "rot_attr.epcb2"
    # ATTR 在 (500, 500) mil = (12.70, 12.70) mm，origin=LEFT_BOTTOM，angle=90°
    # 旋转 90° 后局部偏移 (+w0/2, +h0/2) 变为 (-h0/2, +w0/2)：x 必须 < 12.70，y 必须 > 12.70
    lines = [
        _rec({"type": "DOCHEAD", "ticket": 1}, {"docType": "PCB", "uuid": "pcb-2"}),
        _rec({"type": "POLY", "id": "OUT1"}, {"layerId": 11, "path": ["R", 0, 2000, 2000, -2000]}),
        _rec(
            {"type": "ATTR", "id": "a1"},
            {
                "layerId": 3,
                "x": 500.0,
                "y": 500.0,
                "angle": 90.0,
                "origin": "LEFT_BOTTOM",
                "key": "Designator",
                "value": "R100",
                "showVal": 1,
                "fontSize": 40.0,
                "lineWidth": 6.0,
            },
        ),
    ]
    epcb.write_text("\n".join(lines) + "\n", encoding="utf-8")
    parsed = parse_epcb2(epcb)
    geo = from_dict(to_geometry_dict(parsed))
    assert len(geo.silks) == 1
    s = geo.silks[0]
    # Silkscreen (x, y) 为包围盒左下角，中心 cx = s.x + s.w/2, cy = s.y + s.h/2
    cx, cy = s.x + s.w * 0.5, s.y + s.h * 0.5
    assert cx < 12.70 - 0.30
    assert cy > 12.70 + 1.00


# ---------------------------------------------------------------------------
# P0-3: VcutMargin 必须覆盖纯 NPTH 孔与铜皮 Zone
# ---------------------------------------------------------------------------
def test_v15_vcut_margin_checks_npth_and_zone() -> None:
    cfg = load_config(None)
    board = Board(width=40.0, height=40.0, vcut_enabled=True)
    board.vcut_lines = [("v", 0.0)]  # type: ignore[attr-defined]

    # 1) 纯 NPTH（w=0, h=0, hole_diameter=2.0），中心距 V-CUT 线 x=0 距离 1.2mm -> 孔边距 0.2mm < 0.4mm
    geo_npth = Geometry(
        board=board,
        pads=[Pad(id="npth1", x=1.2, y=20.0, w=0.0, h=0.0, layer="through", hole_diameter=2.0, net="", is_smd=False)],
    )
    res_npth = scan(geo_npth, cfg=cfg, only=["vcut_margin"], with_fixes=False)
    assert any("npth1" in v.objects for v in res_npth.violations)

    # 2) 铺铜 Zone 距 V-CUT 线 x=0 距离 0.15mm < 0.4mm
    geo_zone = Geometry(
        board=board,
        zones=[Zone(id="z1", layer="top", net="GND", pts=[Point(0.15, 10.0), Point(10.0, 10.0), Point(10.0, 20.0), Point(0.15, 20.0)])],
    )
    res_zone = scan(geo_zone, cfg=cfg, only=["vcut_margin"], with_fixes=False)
    assert any("z1" in v.objects for v in res_zone.violations)


# ---------------------------------------------------------------------------
# P0-4: 任意角度槽孔（44° / 30° / 90°）解析焊环测量无误报且垂直槽对齐
# ---------------------------------------------------------------------------
def test_v15_slotted_pad_annular_ring_analytic_angles() -> None:
    cfg = load_config(None)

    # 44° 旋转椭圆焊盘 3.0×2.0，槽孔沿焊盘局部长轴（hole_angle=0）-> 局部四向焊环均为 0.5mm >= 0.18mm
    p44_aligned = Pad(
        id="slot44_ok", net="GND", x=15.0, y=15.0, w=3.0, h=2.0, layer="through",
        shape="oval", rot=44.0, is_smd=False, hole_diameter=1.0, hole_length=2.0, hole_angle=0.0,
    )
    assert scan(Geometry(board=Board(width=30.0, height=30.0), pads=[p44_aligned]), cfg=cfg, only=["via_annular_ring"], with_fixes=False).violations == []

    # 槽孔相对焊盘局部轴斜偏 44°（w=3.0, h=2.0, hole_length=2.0, hole_d=1.0）-> 解析焊环约 0.153mm < 0.18mm，必须精准报出
    p44_tilted = Pad(
        id="slot44_tilt", net="GND", x=15.0, y=15.0, w=3.0, h=2.0, layer="through",
        shape="oval", rot=0.0, is_smd=False, hole_diameter=1.0, hole_length=2.0, hole_angle=44.0,
    )
    vs = scan(Geometry(board=Board(width=30.0, height=30.0), pads=[p44_tilted]), cfg=cfg, only=["via_annular_ring"], with_fixes=False).violations
    assert len(vs) == 1
    assert vs[0].measured == pytest.approx(0.153, abs=0.005)

    # 垂直长焊盘（w=2.0, h=3.0, rot=0）+ 槽孔（hole_angle=0, hole_length=2.0, hole_d=1.0）
    # 与 geometry_engine 一致自动沿长轴竖直放置，四向焊环均为 0.5mm -> 不应误报
    p_vert = Pad(
        id="slot_vert", net="GND", x=15.0, y=15.0, w=2.0, h=3.6, layer="through",
        shape="oval", rot=0.0, is_smd=False, hole_diameter=1.0, hole_length=2.4, hole_angle=0.0,
    )
    assert scan(Geometry(board=Board(width=30.0, height=30.0), pads=[p_vert]), cfg=cfg, only=["via_annular_ring"], with_fixes=False).violations == []


# ---------------------------------------------------------------------------
# P0-5: 多板工程回写精确记录 target_epcb2 / orig_epcb2（即使目标板不是字母序第一块）
# ---------------------------------------------------------------------------
def test_v15_multi_board_writeback_records_exact_target(tmp_path: Path) -> None:
    proj = tmp_path / "multi_proj"
    pcb_dir = proj / "PCB"
    pcb_dir.mkdir(parents=True)
    # 字母序靠前的空板 a_board.epcb2（小文件）
    (pcb_dir / "a_board.epcb2").write_text(
        _rec({"type": "DOCHEAD", "ticket": 1}, {"docType": "PCB", "uuid": "pcb-a"}) + "\n",
        encoding="utf-8",
    )
    # 目标板 z_target.epcb2（更大，包含目标过孔 v_target）
    z_lines = [
        _rec({"type": "DOCHEAD", "ticket": 1}, {"docType": "PCB", "uuid": "pcb-z"}),
        _rec({"type": "POLY", "id": "OUT1"}, {"layerId": 11, "path": ["R", 0, 2000, 2000, -2000]}),
        _rec({"type": "VIA", "id": "v_target"}, {"net": "GND", "x": 100.0, "y": 100.0, "holeDiameter": 8.0, "diameter": 16.0}),
    ]
    (pcb_dir / "z_target.epcb2").write_text("\n".join(z_lines) + "\n", encoding="utf-8")

    out_dir = tmp_path / "out_proj"
    fix = Fix(
        violation_id="via_annular_ring:v_target",
        action=FixAction.RESIZE_VIA,
        target="v_target",
        params={"drill": 0.30, "pad": 0.60},
    )
    wb = write_fixes_to_project(pcb_dir / "z_target.epcb2", out_dir, [fix], overwrite=True)
    assert wb.orig_epcb2 is not None and wb.orig_epcb2.name == "z_target.epcb2"
    assert wb.target_epcb2 is not None and wb.target_epcb2.name == "z_target.epcb2"
    assert wb.epcb2_files[0].name == "z_target.epcb2"


# ---------------------------------------------------------------------------
# P0-6: MCP serve_stdio Content-Length 按 UTF-8 精确字节读取中文帧
# ---------------------------------------------------------------------------
def test_v15_mcp_serve_stdio_utf8_content_length() -> None:
    req1 = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {"clientInfo": {"name": "嘉立创中文客户端测试", "version": "1.0"}},
    }
    req2 = {
        "jsonrpc": "2.0",
        "id": 2,
        "method": "tools/list",
        "params": {},
    }
    body1 = json.dumps(req1, ensure_ascii=False)
    body2 = json.dumps(req2, ensure_ascii=False)
    stream = (
        f"Content-Length: {len(body1.encode('utf-8'))}\r\n\r\n{body1}"
        f"Content-Length: {len(body2.encode('utf-8'))}\r\n\r\n{body2}"
    )
    inp = io.StringIO(stream)
    out = io.StringIO()
    rc = serve_stdio(stdin=inp, stdout=out)
    assert rc == 0
    raw_out = out.getvalue()
    assert '"id": 1' in raw_out
    assert '"id": 2' in raw_out
    assert "-32700" not in raw_out


# ---------------------------------------------------------------------------
# P0-7 + P1: MCP dfm_scan(apply_fixes=True) 输出 sarif/junit & mode 校验
# ---------------------------------------------------------------------------
def test_v15_mcp_scan_apply_fixes_reports_and_mode_validation(tmp_path: Path) -> None:
    geo_path = tmp_path / "board.json"
    geo_path.write_text(json.dumps({
        "board": {"width": 40.0, "height": 40.0},
        "vias": [{"id": "v1", "x": 10.0, "y": 10.0, "drill": 0.15, "pad": 0.30, "net": "GND"}],
    }), encoding="utf-8")
    sarif_p = tmp_path / "after.sarif"
    junit_p = tmp_path / "after.xml"
    resp = handle_request({
        "jsonrpc": "2.0",
        "id": 10,
        "method": "tools/call",
        "params": {
            "name": "dfm_scan",
            "arguments": {
                "geometry_path": str(geo_path),
                "apply_fixes": True,
                "sarif_out": str(sarif_p),
                "junit_out": str(junit_p),
            },
        },
    })
    assert resp is not None and not resp["result"]["isError"]
    payload = json.loads(resp["result"]["content"][0]["text"])
    assert sarif_p.exists() and payload["sarif_report"] == str(sarif_p)
    assert junit_p.exists() and payload["junit_report"] == str(junit_p)

    bad_mode = handle_request({
        "jsonrpc": "2.0",
        "id": 11,
        "method": "tools/call",
        "params": {
            "name": "panelize_export_fab_package",
            "arguments": {"mode": "invalid_mode", "zip_out": str(tmp_path / "x.zip"), "board_w": 50, "board_h": 50},
        },
    })
    assert bad_mode is not None and bad_mode["result"]["isError"] is True


# ---------------------------------------------------------------------------
# P0-8: CLI group / baseline save / baseline diff 支持 --profile
# ---------------------------------------------------------------------------
def test_v15_cli_group_and_baseline_accept_profile(tmp_path: Path) -> None:
    geo_path = tmp_path / "b.json"
    geo_path.write_text(json.dumps({
        "board": {"width": 40.0, "height": 40.0},
        "tracks": [{"id": "t1", "layer": "top", "width": 0.10, "net": "SIG", "pts": [[5.0, 5.0], [15.0, 5.0]]}],
    }), encoding="utf-8")
    bl_path = tmp_path / "bl.json"

    assert cli_main.main(["group", "--geometry", str(geo_path), "--profile", "jlc_4layer", "--json"]) == 0
    assert cli_main.main(["baseline", "save", "--geometry", str(geo_path), "--out", str(bl_path), "--profile", "jlc_4layer"]) == 0
    assert bl_path.exists()
    assert cli_main.main(["baseline", "diff", "--geometry", str(geo_path), "--base", str(bl_path), "--profile", "jlc_4layer"]) == 0


# ---------------------------------------------------------------------------
# P0-9: JUnit XML 清洗 XML 1.0 非法控制字符
# ---------------------------------------------------------------------------
def test_v15_junit_sanitizes_xml10_control_chars() -> None:
    res = ScanResult(
        geometry_stats={"pads": 0, "vias": 0, "tracks": 1},
        violations=[
            Violation(
                rule_id="trace_width",
                severity=Severity.MORTAL,
                objects=["trk\x01_1"],
                message="线宽不足\x00\x0b\x1f详情\r\n第二行",
                measured=0.05,
                limit=0.127,
            )
        ],
    )
    xml_text = to_junit_xml(res, deterministic=True)
    root = ET.fromstring(xml_text)
    assert root.tag == "testsuites"
    assert "\x00" not in xml_text
    assert "\x0b" not in xml_text
    assert "\x1f" not in xml_text


# ---------------------------------------------------------------------------
# P0-10: 多板混拼 STAMP 模式 DXF 绝不输出 VCUT_THROUGH / VCUT_BLOCKED 实体
# ---------------------------------------------------------------------------
def test_v15_multi_panel_dxf_stamp_has_no_vcut_entities() -> None:
    res = solve_multi_board(
        [BoardItem("A", 30.0, 30.0, 1), BoardItem("B", 30.0, 30.0, 1)],
        max_w=100.0,
        max_h=100.0,
        rail=5.0,
        spacing=1.6,
        cut=CutType.STAMP,
    )
    assert res.ok
    assert str(res.recommended_cut).lower() == "stamp"
    dxf = export_multi_panel_dxf(res)
    entities_part = dxf.split("ENTITIES", 1)[1]
    assert "VCUT_THROUGH" not in entities_part
    assert "VCUT_BLOCKED" not in entities_part


# ---------------------------------------------------------------------------
# P0-11: Mark 点 3.0mm 禁布区必须检出走线、过孔、通孔焊盘侵入
# ---------------------------------------------------------------------------
def test_v15_fiducial_keepout_checks_tracks_vias_and_tht() -> None:
    fid = Pad(
        id="FID1", x=10.0, y=10.0, w=1.0, h=1.0,
        layer="top", shape="circle", net="", is_smd=True, paste=False, component="FID1",
    )

    # 1) 走线侵入（距圆心 2.0mm，净距约 1.4mm < 3.0mm）
    geo_tr = Geometry(
        board=Board(width=40.0, height=40.0),
        pads=[fid],
        tracks=[Track(id="t_in", layer="top", width=0.2, net="SIG", pts=[Point(12.0, 5.0), Point(12.0, 15.0)])],
    )
    r_tr = audit_smt_readiness(geo_tr)
    assert any(v["fiducial_id"] == "FID1" for v in r_tr.fiducial_keepout_violations)

    # 2) 过孔侵入
    geo_via = Geometry(
        board=Board(width=40.0, height=40.0),
        pads=[fid],
        vias=[Via(id="v_in", x=12.0, y=10.0, drill=0.3, pad=0.6, net="GND")],
    )
    r_via = audit_smt_readiness(geo_via)
    assert any(v["fiducial_id"] == "FID1" for v in r_via.fiducial_keepout_violations)

    # 3) 通孔焊盘侵入（layer="through"）
    geo_tht = Geometry(
        board=Board(width=40.0, height=40.0),
        pads=[
            fid,
            Pad(id="tht_in", x=12.0, y=10.0, w=1.6, h=1.6, layer="through", hole_diameter=0.8, net="GND", is_smd=False),
        ],
    )
    r_tht = audit_smt_readiness(geo_tht)
    assert any(v["fiducial_id"] == "FID1" for v in r_tht.fiducial_keepout_violations)


# ---------------------------------------------------------------------------
# P0-12a: 大尺寸 D2PAK/QFN 焊盘（10×10mm）边缘盘中孔不得漏检
# ---------------------------------------------------------------------------
def test_v15_vip_large_d2pak_pad_edge_via_detected() -> None:
    geo = Geometry(
        board=Board(width=50.0, height=50.0),
        pads=[Pad(id="d2pak", x=20.0, y=20.0, w=10.0, h=10.0, layer="top", shape="rect", net="VIN", is_smd=True)],
        vias=[Via(id="v_edge", x=24.5, y=24.5, drill=0.3, pad=0.6, net="VIN")],
    )
    rep = audit_smt_readiness(geo)
    assert len(rep.via_in_pad_hits) == 1
    assert rep.via_in_pad_hits[0]["via_id"] == "v_edge"


# ---------------------------------------------------------------------------
# P0-12b: check_panel_dfm 板厚-最大拼板尺寸表 & 0 < rail < 3.0mm 硬拦
# ---------------------------------------------------------------------------
def test_v15_check_panel_dfm_thickness_limit_and_narrow_rail() -> None:
    # 0.8mm 板厚拼板上限为 200×200mm；拼出 210×210mm 必须报超限
    spec_big = PanelSpec(max_w=250.0, max_h=250.0, rail=5.0, spacing=0.0, cut=CutType.VCUT)
    res_big = solve_grid(100.0, 100.0, spec_big)
    assert res_big.ok and res_big.panel_w > 200.0
    chk_thick = check_panel_dfm(100.0, 100.0, spec_big, result=res_big, thickness_mm=0.8)
    assert chk_thick.vcut_safe is False
    assert any("200" in s for s in chk_thick.size_issues)

    # 工艺边 1.0mm（0 < rail < 3.0mm）必须拦截
    spec_narrow = PanelSpec(max_w=150.0, max_h=150.0, rail=1.0, spacing=0.0, cut=CutType.VCUT)
    res_narrow = solve_grid(50.0, 50.0, spec_narrow)
    chk_rail = check_panel_dfm(50.0, 50.0, spec_narrow, result=res_narrow, thickness_mm=1.6)
    assert chk_rail.vcut_safe is False
    assert any("3.0mm" in s for s in chk_rail.size_issues)
