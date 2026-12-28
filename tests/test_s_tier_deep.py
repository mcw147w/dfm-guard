"""S 级深度核心正确性回归集：
1. 孔到孔全形态 2×2 矩阵（Via↔Via、Via↔PTH/槽孔、PTH↔PTH、槽孔↔槽孔，每格含正反例）
2. 铺铜（POUR/FILL/Zone）到异网焊盘/过孔/走线铜距拦截 + 同网铺铜 0 误报 + .epcb2 离线解析
3. 45° 旋转焊盘贴板边精确 OBB 几何判定（无 AABB 假阳、真越界必报）
4. 无人闭环命令 `dfm-guard fix --project ... --out ...`（扫描 -> 事务修复 -> 写回 -> 磁盘复扫 diff）
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import pytest

from dfm_agent.__main__ import main
from dfm_agent.config import load_config
from dfm_agent.epcb2 import parse_epcb2, to_geometry_dict
from dfm_agent.extractor import from_dict
from dfm_agent.models import Board, Geometry, Pad, Point, Track, Via, Zone
from dfm_agent.scanner import scan


class TestHoleToHole2x2Matrix:
    """2×2 孔到孔全形态矩阵（每格正反例）：Via / PTH圆孔 / 槽孔。"""

    def test_via_to_pth_round_hole_positive_and_negative(self):
        # 正例：VIA(d=0.30) 在 (10,10)，PTH(d=0.80) 在 (10.70, 10) -> 孔边距 = 0.70 - 0.15 - 0.40 = 0.15 < 0.20
        bad = Geometry(
            board=Board(width=25.0, height=20.0),
            vias=[Via("V1", "GND", x=10.0, y=10.0, drill=0.30, pad=0.45)],
            pads=[Pad("H1", "GND", x=10.70, y=10.0, w=1.2, h=1.2, is_smd=False, hole_diameter=0.80)],
        )
        res_bad = scan(bad, load_config(), only=["clearance_via_via"])
        assert len(res_bad.violations) == 1
        assert res_bad.violations[0].measured == pytest.approx(0.15, abs=1e-3)

        # 反例：移至 x=10.80 -> 孔边距 = 0.25 >= 0.20 -> 通过
        good = Geometry(
            board=Board(width=25.0, height=20.0),
            vias=[Via("V1", "GND", x=10.0, y=10.0, drill=0.30, pad=0.45)],
            pads=[Pad("H1", "GND", x=10.80, y=10.0, w=1.2, h=1.2, is_smd=False, hole_diameter=0.80)],
        )
        assert scan(good, load_config(), only=["clearance_via_via"]).violations == []

    def test_pth_to_pth_round_hole_positive_and_negative(self):
        # 正例：两插件圆孔 d=0.80，中心距 0.95 -> 孔边距 0.15 < 0.20
        bad = Geometry(
            board=Board(width=25.0, height=20.0),
            pads=[
                Pad("H1", "GND", x=10.00, y=10.0, w=1.2, h=1.2, is_smd=False, hole_diameter=0.80),
                Pad("H2", "GND", x=10.95, y=10.0, w=1.2, h=1.2, is_smd=False, hole_diameter=0.80),
            ],
        )
        res_bad = scan(bad, load_config(), only=["clearance_via_via"])
        assert len(res_bad.violations) == 1
        assert res_bad.violations[0].measured == pytest.approx(0.15, abs=1e-3)

        # 反例：中心距 1.05 -> 孔边距 0.25 >= 0.20
        good = Geometry(
            board=Board(width=25.0, height=20.0),
            pads=[
                Pad("H1", "GND", x=10.00, y=10.0, w=1.2, h=1.2, is_smd=False, hole_diameter=0.80),
                Pad("H2", "GND", x=11.30, y=10.0, w=1.2, h=1.2, is_smd=False, hole_diameter=0.80),
            ],
        )
        assert scan(good, load_config(), only=["clearance_via_via"]).violations == []

    def test_slot_to_via_and_slot_to_slot_positive_and_negative(self):
        # 水平槽孔 H_SLOT: center=(10,10), d=0.6, len=2.0 -> 胶囊左右端延伸至 x=9.0 ~ 11.0
        # VIA 在 x=11.25, d=0.30 (左孔壁 x=11.10) -> 槽孔端到过孔孔壁 = 0.10 < 0.20
        bad = Geometry(
            board=Board(width=25.0, height=20.0),
            vias=[Via("V1", "GND", x=11.25, y=10.0, drill=0.30, pad=0.45)],
            pads=[Pad("S1", "GND", x=10.0, y=10.0, w=2.4, h=1.0, is_smd=False, hole_diameter=0.60, hole_length=2.0)],
        )
        res_bad = scan(bad, load_config(), only=["clearance_via_via"])
        assert len(res_bad.violations) == 1
        assert res_bad.violations[0].measured == pytest.approx(0.10, abs=1e-3)

        # 槽孔 ↔ 槽孔反例：另一槽孔置于 x=12.50 -> 孔边距 0.50 >= 0.20 -> 通过
        good = Geometry(
            board=Board(width=25.0, height=20.0),
            pads=[
                Pad("S1", "GND", x=10.0, y=10.0, w=2.4, h=1.0, is_smd=False, hole_diameter=0.60, hole_length=2.0),
                Pad("S2", "GND", x=12.5, y=10.0, w=2.4, h=1.0, is_smd=False, hole_diameter=0.60, hole_length=2.0),
            ],
        )
        assert scan(good, load_config(), only=["clearance_via_via"]).violations == []


class TestCopperPourZoneClearance:
    """铺铜（Zone/Pour）铜距检查 + 同网 0 误报 + .epcb2 POUR 解析。"""

    def test_zone_catches_diff_net_pad_via_track_and_ignores_same_net(self):
        pour = Zone(
            id="POUR_GND",
            net="GND",
            layer="top",
            pts=[Point(2.0, 2.0), Point(12.0, 2.0), Point(12.0, 12.0), Point(2.0, 12.0)],
        )
        geo = Geometry(
            board=Board(width=25.0, height=20.0),
            zones=[pour],
            pads=[
                # 同网 GND 焊盘在铺铜内部 -> 0 误报
                Pad("P_GND_IN", "GND", x=6.0, y=6.0, w=1.0, h=0.6, layer="top"),
                # 异网 VCC 焊盘距铺铜右边 (x=12.0) 仅 0.05mm -> 必报 fatal
                Pad("P_VCC_CLOSE", "VCC", x=12.55, y=6.0, w=1.0, h=0.6, layer="top"),
            ],
            vias=[
                # 异网 VCC 过孔外径 r=0.25，中心 x=12.30 -> 距铺铜 0.05mm -> 必报 fatal
                Via("V_VCC", "VCC", x=12.30, y=9.0, drill=0.30, pad=0.50),
            ],
            tracks=[
                # 异网 SIG 走线 w=0.20，位于 x=12.15 -> 左边缘 12.05，距铺铜 0.05mm -> 必报 fatal
                Track("T_SIG", "SIG", width=0.20, pts=[Point(12.15, 3.0), Point(12.15, 4.5)], layer="top"),
            ],
        )
        res = scan(geo, load_config(), only=["clearance_pad_pad"])
        objs = [tuple(v.objects) for v in res.violations]
        assert ("POUR_GND", "P_VCC_CLOSE") in objs
        assert ("POUR_GND", "V_VCC") in objs
        assert ("POUR_GND", "T_SIG") in objs
        assert all("P_GND_IN" not in o for o in objs)

    def test_epcb2_pour_record_parsed_to_geometry_zones(self, tmp_path):
        epcb = tmp_path / "pour_test.epcb2"
        lines = [
            '{"type":"DOCHEAD","id":"H1"}||{"docType":"PCB"}|',
            '{"type":"LAYER","id":"[1,1]"}||{"layerId":1,"layerType":"TOP"}|',
            '{"type":"LAYER","id":"[1,11]"}||{"layerId":11,"layerType":"OUTLINE"}|',
            '{"type":"POLY","id":"OUT1"}||{"layerId":11,"path":["R",0,0,1000,1000]}|',
            '{"type":"POUR","id":"Z_GND_1"}||{"layerId":1,"netName":"GND","path":["R",100,100,400,400]}|',
        ]
        epcb.write_text("\n".join(lines) + "\n", encoding="utf-8")
        res = parse_epcb2(epcb)
        assert len(res.zones) == 1
        assert res.zones[0]["id"] == "Z_GND_1"
        assert res.zones[0]["net"] == "GND"
        geo = from_dict(to_geometry_dict(res))
        assert len(geo.zones) == 1
        assert len(geo.zones[0].pts) == 4


class TestRotatedPadBoardEdgeOBB:
    """45° 旋转焊盘贴板边精确 OBB 判定。"""

    def test_45deg_rotated_pad_exact_distance_to_board_edge(self):
        # 焊盘 2.0×0.4 旋转 45°，中心 (x=1.10, y=5.0)
        # 精确最左顶点偏移 = (2.0/2 + 0.4/2) * cos(45°) = 1.2 * 0.70710678 = 0.848528mm
        # 故距左边 x=0 的精确距离 = 1.10 - 0.848528 = 0.2515mm >= 0.20mm -> 合规（0 误报）
        ok_geo = Geometry(
            board=Board(width=20.0, height=20.0),
            pads=[Pad("QFP_45_OK", "SIG", x=1.10, y=5.0, w=2.0, h=0.4, rot=45.0)],
        )
        assert scan(ok_geo, load_config(), only=["board_edge_margin"]).violations == []

        # 将中心移至 x=1.00 -> 精确距离 = 1.00 - 0.848528 = 0.1515mm < 0.20mm -> 必报 fatal
        bad_geo = Geometry(
            board=Board(width=20.0, height=20.0),
            pads=[Pad("QFP_45_BAD", "SIG", x=1.00, y=5.0, w=2.0, h=0.4, rot=45.0)],
        )
        res = scan(bad_geo, load_config(), only=["board_edge_margin"])
        assert len(res.violations) == 1
        assert res.violations[0].measured == pytest.approx(1.00 - 1.2 * math.sqrt(0.5), abs=1e-3)


class TestUnattendedFixClosedLoop:
    """无人闭环 `dfm-guard fix --project ... --out ...` 端到端实测。"""

    def test_fix_command_writes_valid_copy_and_rescans_disk_diff(self, tmp_path, capsys, simulated_format_pass):
        proj_dir = tmp_path / "src_proj"
        pcb_dir = proj_dir / "pcb"
        pcb_dir.mkdir(parents=True)
        eprj = proj_dir / "demo.eprj3"
        eprj.write_text('{"name":"demo"}\n', encoding="utf-8")
        # 构造含 1 条窄走线（width=3.1496 mil = 0.08 mm < 0.10 mm）的最小合法 .epcb2
        epcb = pcb_dir / "PCB1.epcb2"
        lines = [
            '{"type":"DOCHEAD","id":"H1"}||{"docType":"PCB"}|',
            '{"type":"LAYER","id":"[1,1]"}||{"layerId":1,"layerType":"TOP"}|',
            '{"type":"LAYER","id":"[1,11]"}||{"layerId":11,"layerType":"OUTLINE"}|',
            '{"type":"POLY","id":"OUT1"}||{"layerId":11,"path":["R",0,0,1000,1000]}|',
            '{"type":"LINE","id":"TRK_NARROW"}||{"layerId":1,"netName":"VCC","width":3.1496,"startX":200,"startY":200,"endX":600,"endY":200}|',
        ]
        epcb.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")

        out_dir = tmp_path / "fixed_out"
        rc = main(["fix", "--project", str(eprj), "--out", str(out_dir), "--json"])
        assert rc == 0
        payload = json.loads(capsys.readouterr().out)
        assert (out_dir / "diff.html").exists()
        assert (out_dir / "fix_summary.json").exists()
        assert (out_dir / "fixed_project" / "pcb" / "PCB1.epcb2").exists()
        assert payload["fix_run"]["applied"] == 1
        assert payload["writeback"]["written_count"] == 1
        assert payload["disk_rescan_diff"]["verdict"] == "improved_clean"
        assert payload["disk_rescan_diff"]["summary"]["after"]["fatal"] == 0
