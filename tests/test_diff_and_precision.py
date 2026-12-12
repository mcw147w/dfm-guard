"""测试 P1 几何精度升级（圆角/弧线/圆形板框、槽孔钻孔铜距）与改板对比 diff / dry-run 安全预演。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from dfm_agent.__main__ import main
from dfm_agent.config import load_config
from dfm_agent.diff import diff_files, diff_geometries, write_diff_html
from dfm_agent.epcb2 import _outline_from_path, _outline_polygon_from_path
from dfm_agent.mcp_server import handle_request
from dfm_agent.models import Board, Geometry, Pad, Point, Track, Via
from dfm_agent.scanner import scan

ROOT = Path(__file__).resolve().parents[1]


class TestArcAndPolygonOutlinePrecision:
    def test_circle_board_outline_catches_corner_pad_outside_circle(self):
        """圆形板框（半径 10mm）：落在外接矩形角上但超出圆弧的焊盘必须被 board_edge_margin 判 0 拦截。"""
        raw_pts = _outline_polygon_from_path(["CIRCLE", 10.0, 10.0, 10.0])
        assert raw_pts is not None and len(raw_pts) == 32
        bbox = _outline_from_path(["CIRCLE", 10.0, 10.0, 10.0])
        assert bbox == pytest.approx((0.0, 0.0, 20.0, 20.0))

        outline = [Point(x, y) for x, y in raw_pts]
        geo = Geometry(
            board=Board(width=20.0, height=20.0, outline=outline),
            pads=[
                # 位于圆心附近：合规
                Pad("P_OK", "VCC", x=10.0, y=10.0, w=1.0, h=1.0),
                # 位于 (1.5, 1.5)：矩形下距边 1.0mm，但距圆心 12.02mm > 半径 10mm，实际掉出圆板！
                Pad("P_OUT", "GND", x=1.5, y=1.5, w=1.0, h=1.0),
            ],
        )
        res = scan(geo, load_config(), only=["board_edge_margin"])
        assert len(res.violations) == 1
        assert res.violations[0].objects == ["P_OUT"]
        assert res.violations[0].measured == pytest.approx(0.0, abs=1e-6)

    def test_rounded_rect_and_arc_path_discretization(self):
        """圆角矩形与 ARC 弧段路径均能正确离散化为非矩形板框多边形。"""
        rr = _outline_polygon_from_path(["R", 0.0, 0.0, 40.0, 30.0, 5.0])
        assert rr is not None and len(rr) == 24
        arc_poly = _outline_polygon_from_path([0.0, 0.0, "L", 20.0, 0.0, "ARC", 90.0, 25.0, 5.0, "L", 0.0, 5.0])
        assert arc_poly is not None and len(arc_poly) >= 6


class TestSlotHoleDrillToCopper:
    def test_slotted_pth_pad_hole_to_diff_net_track_caught(self):
        """长槽孔（Slot）插件焊盘：槽孔长轴端壁到异网走线 <0.20mm 必须由 drill_to_copper 拦截。"""
        # 焊盘中心 (10, 10)，水平长槽孔 hole_diameter=0.8, hole_length=2.4 -> 槽孔左右延伸至 x=8.8 ~ 11.2
        # 异网走线位于 x=11.35，宽 0.10（左边缘 x=11.30）-> 槽孔壁到铜距 = 0.10mm < 0.20mm
        geo = Geometry(
            board=Board(width=25.0, height=20.0),
            pads=[
                Pad(
                    "USB_SHIELD", "GND", x=10.0, y=10.0, w=2.8, h=1.2,
                    is_smd=False, paste=False, hole_diameter=0.8, hole_length=2.4,
                ),
            ],
            tracks=[
                Track("SIG_1", "VCC", width=0.10, pts=[Point(11.35, 6.0), Point(11.35, 14.0)], layer="top"),
            ],
            nets={"GND": 1, "VCC": 1},
        )
        res = scan(geo, load_config(), only=["drill_to_copper"])
        assert len(res.violations) == 1
        v = res.violations[0]
        assert "槽孔" in v.message
        assert v.measured == pytest.approx(0.10, abs=1e-3)


class TestDiffAndDryRun:
    def test_diff_improved_clean_and_html_report(self, tmp_path):
        """case1_clearance -> case3_baseline 应判定为 improved_clean，退出码 0，并生成 HTML 报告。"""
        before = ROOT / "cases/case1_clearance/extracted.json"
        after = ROOT / "cases/case3_baseline/extracted.json"
        rep = diff_files(before, after, cfg=load_config())
        assert rep.verdict == "improved_clean"
        assert rep.exit_code() == 0
        assert len(rep.resolved) == 3
        assert len(rep.introduced) == 0

        html_out = tmp_path / "diff.html"
        write_diff_html(rep, html_out)
        content = html_out.read_text(encoding="utf-8")
        assert "改板通过" in content and "case1_clearance" in content

    def test_diff_cli_regression_returns_exit_code_1(self, capsys):
        """反向对比 case3_baseline -> case1_clearance 引入 4 条 fatal 回归，CLI 退出码必须为 1。"""
        rc = main([
            "diff",
            str(ROOT / "cases/case3_baseline/extracted.json"),
            str(ROOT / "cases/case1_clearance/extracted.json"),
            "--json",
        ])
        assert rc == 1
        data = json.loads(capsys.readouterr().out)
        assert data["verdict"] == "regressed"
        assert data["summary"]["introduced_fatal_count"] == 3

    def test_scan_apply_dry_run_blocks_disk_writeback(self, tmp_path, capsys):
        """--apply --dry-run 必须只输出预演摘要与回滚列表，绝不在磁盘创建 --write-project 目录。"""
        out_dir = tmp_path / "rep"
        wb_dir = tmp_path / "should_not_exist"
        rc = main([
            "scan",
            "--geometry", str(ROOT / "cases/case1_clearance/extracted.json"),
            "--apply",
            "--dry-run",
            "--write-project", str(wb_dir),
            "--out", str(out_dir),
            "--json",
        ])
        assert rc == 0
        assert not wb_dir.exists()
        payload = json.loads(capsys.readouterr().out)
        assert payload["dry_run"] is True
        assert len(payload["applied_fixes"]) >= 1

    def test_mcp_dfm_diff_tool(self):
        """MCP Server 新增 dfm_diff 工具可正常返回结构化对比结果。"""
        resp = handle_request({
            "jsonrpc": "2.0",
            "id": 99,
            "method": "tools/call",
            "params": {
                "name": "dfm_diff",
                "arguments": {
                    "before_path": str(ROOT / "cases/case1_clearance/extracted.json"),
                    "after_path": str(ROOT / "cases/case3_baseline/extracted.json"),
                },
            },
        })
        assert resp is not None and resp["result"]["isError"] is False
        data = json.loads(resp["result"]["content"][0]["text"])
        assert data["verdict"] == "improved_clean"
        assert data["summary"]["resolved_count"] == 3
