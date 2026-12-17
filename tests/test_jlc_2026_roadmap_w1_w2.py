"""嘉立创官方最新规范（Week 1–2 产线规则与拼板联动深化）回归测试。

覆盖：
1. 半孔工艺专项门禁（最小孔径 >=0.50mm、单板 >=10×10mm、距非半孔异网铜 >=1.0mm）
2. 半孔边 × V-CUT 冲突拦截（fatal）与拼板求解器自动切换邮票孔/CNC
3. V-CUT 拼板 70×70mm 最小外形门禁
4. SMT Mark 点整板几何校验（>=3 颗、距板边 >=3.85mm、L 形非共线与非 180° 对称）
5. 盘中孔（POFV）距插件孔/安装孔 > 1.0mm 校验与 6 层免费盘中孔
6. jlc_6layer 工艺预设（内层 0.17mm 孔到铜、0.86mm 丝印降噪、free_via_in_pad）
"""

from __future__ import annotations

import pytest

from dfm_agent.config import available_profiles, load_config
from dfm_agent.models import Board, Geometry, Pad, Point, Severity, Track, Via
from dfm_agent.panelize import CutType, PanelSpec, check_panel_dfm, recommend_panel_plans
from dfm_agent.scanner import scan
from dfm_agent.smt_audit import audit_smt_readiness


def _make_castellated_board(
    *,
    width: float = 30.0,
    height: float = 25.0,
    drill: float = 0.60,
    pad_dia: float = 1.10,
    vcut_top: bool = False,
    extra_pads: list[Pad] | None = None,
    extra_tracks: list[Track] | None = None,
) -> Geometry:
    pads = [
        Pad(
            id=f"CAST_{i}",
            net=f"PIN_{i}",
            x=6.0 + i * 2.54,
            y=height,
            w=pad_dia,
            h=pad_dia,
            shape="circle",
            layer="multi",
            is_smd=False,
            hole_diameter=drill,
            plated=True,
        )
        for i in range(5)
    ]
    if extra_pads:
        pads.extend(extra_pads)
    board = Board(
        width=width,
        height=height,
        layer_stack=["top", "bottom"],
        vcut_enabled=vcut_top,
    )
    if vcut_top:
        board.vcut_lines = [("h", height)]
    return Geometry(board=board, pads=pads, tracks=extra_tracks or [])


def _make_fiducial(fid_id: str, x: float, y: float) -> Pad:
    return Pad(
        id=fid_id,
        net="",
        x=x,
        y=y,
        w=1.0,
        h=1.0,
        shape="circle",
        layer="top",
        is_smd=True,
        paste=False,
    )


class TestCastellatedAndVcutLinkage:
    def test_clean_castellated_board_passes(self):
        # 合规半孔 + 同网引出走线不应误报
        tr_same = Track(
            id="T_PIN0",
            net="PIN_0",
            width=0.25,
            layer="top",
            pts=[Point(6.0, 25.0), Point(6.0, 20.0)],
        )
        geo = _make_castellated_board(extra_tracks=[tr_same])
        res = scan(geo, only=["board_edge_margin", "vcut_margin"])
        assert len(res.violations) == 0

    def test_castellated_undersized_drill_fatal(self):
        geo = _make_castellated_board(drill=0.40, pad_dia=0.90)
        res = scan(geo, only=["board_edge_margin"])
        hits = [v for v in res.violations if "钻孔径" in v.message and "0.50" in v.message]
        assert len(hits) == 5
        assert all(v.severity == Severity.MORTAL for v in hits)

    def test_castellated_board_too_small_fatal(self):
        geo = _make_castellated_board(width=18.0, height=8.0)
        res = scan(geo, only=["board_edge_margin"])
        hits = [v for v in res.violations if "10×10" in v.message]
        assert len(hits) == 1
        assert hits[0].severity == Severity.MORTAL

    def test_castellated_to_non_castellated_copper_under_1mm_fatal(self):
        # 在距 CAST_0 (6.0, 25.0, r=0.55) 边缘约 0.55mm 处放异网焊盘
        intruder = Pad(
            id="P_NEAR",
            net="OTHER_NET",
            x=6.0,
            y=23.4,
            w=1.0,
            h=1.0,
            layer="top",
            is_smd=True,
        )
        geo = _make_castellated_board(extra_pads=[intruder])
        res = scan(geo, only=["board_edge_margin"])
        hits = [v for v in res.violations if "非半孔铜" in v.message]
        assert len(hits) >= 1
        assert hits[0].measured is not None and hits[0].measured < 1.0
        assert hits[0].limit == pytest.approx(1.0)

    def test_castellated_edge_vcut_conflict_is_fatal(self):
        geo = _make_castellated_board(vcut_top=True)
        res = scan(geo, only=["vcut_margin"])
        hits = [v for v in res.violations if "严禁半孔边走 V-CUT" in v.message]
        assert len(hits) == 1
        assert hits[0].severity == Severity.MORTAL

    def test_panelize_auto_switches_castellated_board_away_from_vcut(self):
        geo = _make_castellated_board(width=30.0, height=25.0)
        spec = PanelSpec(cut=CutType.VCUT)
        chk = check_panel_dfm(30.0, 25.0, spec, geo=geo)
        assert chk.vcut_safe is False
        assert chk.stamp_safe is True
        assert chk.recommended_cut == "stamp"
        assert any(c.conflict_type == "castellated_vcut" for c in chk.conflicts)

        opts = recommend_panel_plans(30.0, 25.0, spec, need_qty=30, geo=geo)
        assert opts
        # 首推方案应自动切换为非 V-CUT（邮票孔）
        assert opts[0].cut == "stamp"


class TestVcutMinSizeGate:
    def test_vcut_panel_under_70mm_is_fatal(self):
        geo = Geometry(
            board=Board(width=60.0, height=80.0, is_panel=True, vcut_enabled=True),
        )
        res = scan(geo, only=["vcut_margin"])
        hits = [v for v in res.violations if "70×70" in v.message]
        assert len(hits) == 1
        assert hits[0].severity == Severity.MORTAL

    def test_vcut_panel_ge_70mm_passes(self):
        geo = Geometry(
            board=Board(width=80.0, height=80.0, is_panel=True, vcut_enabled=True),
        )
        res = scan(geo, only=["vcut_margin"])
        assert len(res.violations) == 0


class TestSmtFiducialAndPofvRules:
    def test_valid_l_shape_asymmetric_fiducials_pass(self):
        # 3 颗 L 形不对称分布且距板边 >= 3.85mm（注意绕 (40,30) 180° 旋转不重合）
        pads = [
            Pad(id="U1_1", net="SIG", x=40.0, y=30.0, w=0.8, h=0.8, layer="top", is_smd=True),
            _make_fiducial("FID1", 6.0, 6.0),
            _make_fiducial("FID2", 74.0, 6.0),
            _make_fiducial("FID3", 6.0, 50.0),
        ]
        geo = Geometry(board=Board(width=80.0, height=60.0), pads=pads)
        res = audit_smt_readiness(geo, rail_mm=0.0)
        assert res.fiducial_count == 3
        assert len(res.fiducial_layout_issues) == 0

    def test_fiducial_insufficient_and_edge_distance_flagged(self):
        pads = [
            Pad(id="U1_1", net="SIG", x=40.0, y=30.0, w=0.8, h=0.8, layer="top", is_smd=True),
            _make_fiducial("FID1", 2.5, 6.0),   # 距左边 2.5mm < 3.85mm
            _make_fiducial("FID2", 74.0, 54.0),
        ]
        geo = Geometry(board=Board(width=80.0, height=60.0), pads=pads)
        res = audit_smt_readiness(geo, rail_mm=0.0)
        kinds = {i["kind"] for i in res.fiducial_layout_issues}
        assert "insufficient_count" in kinds
        assert "edge_distance" in kinds

    def test_fiducial_collinear_and_rotational_symmetric_flagged(self):
        # 1) 3 颗共线
        pads_col = [
            Pad(id="U1_1", net="SIG", x=40.0, y=30.0, w=0.8, h=0.8, layer="top", is_smd=True),
            _make_fiducial("FID1", 10.0, 10.0),
            _make_fiducial("FID2", 40.0, 10.0),
            _make_fiducial("FID3", 70.0, 10.0),
        ]
        res_col = audit_smt_readiness(Geometry(board=Board(width=80.0, height=60.0), pads=pads_col), rail_mm=0.0)
        assert any(i["kind"] == "collinear" for i in res_col.fiducial_layout_issues)

        # 2) 4 颗 180° 中心对称
        pads_sym = [
            Pad(id="U1_1", net="SIG", x=40.0, y=30.0, w=0.8, h=0.8, layer="top", is_smd=True),
            _make_fiducial("FID1", 6.0, 6.0),
            _make_fiducial("FID2", 74.0, 6.0),
            _make_fiducial("FID3", 6.0, 54.0),
            _make_fiducial("FID4", 74.0, 54.0),
        ]
        res_sym = audit_smt_readiness(Geometry(board=Board(width=80.0, height=60.0), pads=pads_sym), rail_mm=0.0)
        assert any(i["kind"] == "rotational_symmetric" for i in res_sym.fiducial_layout_issues)

    def test_pofv_to_pth_under_1mm_flagged_and_6layer_free_pofv(self):
        pads = [
            Pad(id="BGA_1", net="SIG", x=20.0, y=20.0, w=1.0, h=1.0, layer="top", is_smd=True),
            # 插件孔/安装孔中心距 BGA_1 1.4mm，钻孔半径 0.5mm + 过孔钻孔半径 0.15mm -> 孔边间距 0.75mm <= 1.0mm
            Pad(id="J1_1", net="GND", x=21.4, y=20.0, w=1.6, h=1.6, layer="multi", is_smd=False, hole_diameter=1.0),
        ]
        vias = [Via(id="V_POFV", net="SIG", x=20.0, y=20.0, drill=0.30, pad=0.50)]
        geo6 = Geometry(board=Board(width=60.0, height=50.0, layer_stack=["top", "in1", "in2", "in3", "in4", "bottom"]), pads=pads, vias=vias)
        res6 = audit_smt_readiness(geo6, rail_mm=5.0)
        assert len(res6.pofv_to_pth_violations) == 1
        assert res6.pofv_to_pth_violations[0]["measured_mm"] < 1.0
        assert any("免费盘中孔" in w for w in res6.warnings)


class TestJlc6LayerProfile:
    def test_jlc_6layer_profile_outer_020_vs_inner_017_and_live_free_vip(self):
        assert "jlc_6layer" in available_profiles()
        cfg6 = load_config(profile="jlc_6layer")
        assert cfg6["profile_layers"] == 6
        assert cfg6["free_via_in_pad"] is True
        assert cfg6["min_drill_to_copper_mm"] == pytest.approx(0.20)
        assert cfg6["min_drill_to_copper_inner_mm"] == pytest.approx(0.17)
        assert cfg6["min_via_to_pad_mm"] == pytest.approx(0.10)
        assert cfg6["min_silk_text_height_mm"] == pytest.approx(0.86)

        # 1) 外层 (top) 钻孔壁到异网铜 0.18mm：6 层预设仍严格守住 0.20mm，不静默放宽！
        geo_outer = Geometry(
            board=Board(width=30.0, height=30.0, layer_stack=["top", "in1", "in2", "in3", "in4", "bottom"]),
            pads=[Pad(id="P1", net="VCC", x=10.83, y=10.0, w=1.0, h=1.0, layer="top")],
            vias=[Via(id="V1", net="GND", x=10.0, y=10.0, drill=0.30, pad=0.50)],
        )
        r6_outer = scan(geo_outer, cfg=cfg6, only=["drill_to_copper"])
        assert len(r6_outer.violations) == 1

        # 2) 内层 (inner1) 钻孔壁到异网走线 0.18mm：6 层内层 0.17mm 放行，0.16mm 拦截
        geo_inner_ok = Geometry(
            board=Board(width=30.0, height=30.0, layer_stack=["top", "in1", "in2", "in3", "in4", "bottom"]),
            tracks=[Track(id="T_IN_OK", net="VCC", width=0.20, layer="inner1", pts=[Point(10.43, 8.0), Point(10.43, 12.0)])],
            vias=[Via(id="V1", net="GND", x=10.0, y=10.0, drill=0.30, pad=0.50)],
        )
        geo_inner_bad = Geometry(
            board=Board(width=30.0, height=30.0, layer_stack=["top", "in1", "in2", "in3", "in4", "bottom"]),
            tracks=[Track(id="T_IN_BAD", net="VCC", width=0.20, layer="inner1", pts=[Point(10.41, 8.0), Point(10.41, 12.0)])],
            vias=[Via(id="V1", net="GND", x=10.0, y=10.0, drill=0.30, pad=0.50)],
        )
        assert len(scan(geo_inner_ok, cfg=cfg6, only=["drill_to_copper"]).violations) == 0
        assert len(scan(geo_inner_bad, cfg=cfg6, only=["drill_to_copper"]).violations) == 1

        # 3) cfg["free_via_in_pad"] 真实生效（非死键）
        geo_vip = Geometry(
            board=Board(width=40.0, height=40.0, layer_stack=["top", "bottom"]),
            pads=[Pad(id="P_SMD", net="SIG", x=20.0, y=20.0, w=1.0, h=1.0, layer="top", is_smd=True)],
            vias=[Via(id="V_VIP", net="SIG", x=20.0, y=20.0, drill=0.30, pad=0.50)],
        )
        res_free = audit_smt_readiness(geo_vip, rail_mm=5.0, cfg=cfg6)
        assert any("免费盘中孔" in w for w in res_free.warnings)


class TestReviewRegressionFixes:
    def test_castellated_bottom_with_interior_vcut_does_not_block_vcut(self):
        """半孔在 bottom 边、V-CUT 线在板内竖向切割时，vcut_margin 与 check_panel_dfm 一致放行 V-CUT。"""
        pads = [
            Pad(id=f"CB_{i}", net=f"N_{i}", x=6.0 + i * 2.54, y=0.0, w=1.1, h=1.1,
                shape="circle", layer="multi", is_smd=False, hole_diameter=0.60, plated=True)
            for i in range(5)
        ]
        board = Board(width=30.0, height=25.0, layer_stack=["top", "bottom"], vcut_enabled=True)
        board.vcut_lines = [("v", 15.0)]
        geo = Geometry(board=board, pads=pads)

        assert len(scan(geo, only=["vcut_margin"]).violations) == 0
        chk = check_panel_dfm(30.0, 25.0, PanelSpec(cut=CutType.VCUT), geo=geo)
        assert chk.vcut_safe is True
        assert not any(c.conflict_type == "castellated_vcut" for c in chk.conflicts)

    def test_castellated_bottom_1xN_strip_no_rail_keeps_vcut_safe(self):
        """半孔在 bottom 边且采用 1×3 无工艺边横向拼板（仅竖向 V-CUT），check_panel_dfm 不误杀 V-CUT。"""
        from dfm_agent.panelize import solve_grid

        pads = [
            Pad(id=f"CB_{i}", net=f"N_{i}", x=6.0 + i * 2.54, y=0.0, w=1.1, h=1.1,
                shape="circle", layer="multi", is_smd=False, hole_diameter=0.60, plated=True)
            for i in range(5)
        ]
        geo = Geometry(board=Board(width=30.0, height=80.0, layer_stack=["top", "bottom"]), pads=pads)
        spec = PanelSpec(max_w=100.0, max_h=85.0, rail=0.0, spacing=0.0, cut=CutType.VCUT)
        pk = solve_grid(30.0, 80.0, spec)
        assert pk.ok and len(pk.rows) == 1 and pk.rows[0].count >= 2
        chk = check_panel_dfm(30.0, 80.0, spec, result=pk, geo=geo)
        assert chk.vcut_safe is True

    def test_new_thresholds_and_hard_gate_severity_are_config_driven(self):
        """新增半孔与 V-CUT 门禁阈值及 severity 可通过 cfg 覆盖，不再硬编码绕过配置体系。"""
        cfg = load_config()
        cfg["castellated_min_drill_mm"] = 0.35
        geo_cast = _make_castellated_board(drill=0.40, pad_dia=0.90)
        assert len(scan(geo_cast, cfg=cfg, only=["board_edge_margin"]).violations) == 0

        cfg2 = load_config()
        cfg2["vcut_min_panel_mm"] = 50.0
        geo_vc = Geometry(board=Board(width=60.0, height=80.0, is_panel=True, vcut_enabled=True))
        assert len(scan(geo_vc, cfg=cfg2, only=["vcut_margin"]).violations) == 0

        cfg3 = load_config()
        cfg3["severity"] = dict(cfg3.get("severity") or {}, vcut_hard_gate="cost")
        res3 = scan(geo_vc, cfg=cfg3, only=["vcut_margin"])
        assert len(res3.violations) == 1
        assert res3.violations[0].severity == Severity.COST


    def test_recommend_panel_plans_preserves_safe_1xN_vcut_for_bottom_castellated(self):
        """推荐器应按各候选实际排布复核半孔边：1×3 无工艺边横向拼板不切 bottom 半孔，V-CUT 方案 dfm_safe=True。"""
        pads = [
            Pad(id=f"CB_{i}", net=f"N_{i}", x=6.0 + i * 2.54, y=0.0, w=1.1, h=1.1,
                shape="circle", layer="multi", is_smd=False, hole_diameter=0.60, plated=True)
            for i in range(5)
        ]
        geo = Geometry(board=Board(width=30.0, height=80.0, layer_stack=["top", "bottom"]), pads=pads)
        spec = PanelSpec(max_w=100.0, max_h=85.0, rail=0.0, spacing=0.0, cut=CutType.VCUT)
        opts = recommend_panel_plans(30.0, 80.0, spec, need_qty=30, geo=geo)
        vcut_opts = [o for o in opts if o.cut == "vcut"]
        assert vcut_opts, "应保留可行的 1×3 V-CUT 候选方案"
        assert any(o.dfm_safe for o in vcut_opts)


    def test_fiducial_min_count_2_does_not_false_trigger_collinear(self):
        """fiducial_min_count 调为 2 时，2 颗合规 Mark 点不得因不足 3 点而误报 collinear。"""
        cfg = load_config()
        cfg["fiducial_min_count"] = 2
        pads = [
            Pad(id="U1_1", net="SIG", x=40.0, y=30.0, w=0.8, h=0.8, layer="top", is_smd=True),
            _make_fiducial("FID1", 6.0, 6.0),
            _make_fiducial("FID2", 74.0, 54.0),
        ]
        res = audit_smt_readiness(Geometry(board=Board(width=80.0, height=60.0), pads=pads), rail_mm=0.0, cfg=cfg)
        assert not any(i["kind"] == "collinear" for i in res.fiducial_layout_issues)

    def test_synth_pcb_w1w2_dual_track_benchmark_perfect(self, tmp_path):
        """synth_pcb 新增 bm_jlc_2026_w1w2_suite.yaml 双轨评测应保持 P=1.0/R=1.0/F2=1.0/FFP=0。"""
        pytest.importorskip("shapely")
        import subprocess, sys
        from pathlib import Path as _P

        root = _P(__file__).resolve().parents[1]
        cfg_yaml = root / "synth_pcb" / "configs" / "bm_jlc_2026_w1w2_suite.yaml"
        assert cfg_yaml.exists()
        out_dir = tmp_path / "w1w2_bench"
        subprocess.run(
            [sys.executable, str(root / "synth_pcb" / "generate.py"), "--config", str(cfg_yaml), "--out", str(out_dir)],
            check=True,
        )
        rep_json = tmp_path / "w1w2_report.json"
        subprocess.run(
            [
                sys.executable, str(root / "synth_pcb" / "run_deep_eval.py"),
                "--manifest", str(out_dir / "manifest.json"),
                "--profile", "jlc_6layer",
                "--out", str(rep_json),
            ],
            check=True,
        )
        import json
        rep = json.loads(rep_json.read_text(encoding="utf-8"))
        for key in ("summary_extracted_json", "summary_eprj3_offline"):
            s = rep[key]
            assert s["tp"] == 17 and s["fp"] == 0 and s["fn"] == 0
            assert s["precision"] == 1.0 and s["recall"] == 1.0 and s["f2"] == 1.0
            assert s["forbidden_fp_hits"] == 0


    def test_cli_scan_smt_audit_passes_profile_cfg(self, tmp_path):
        """CLI `scan --profile jlc_6layer --smt-audit --json` 应将 cfg 透传至 SMT 预审。"""
        import json, os, subprocess, sys
        from pathlib import Path as _P

        root = _P(__file__).resolve().parents[1]
        geo_data = {
            "board": {"width": 60.0, "height": 50.0, "layer_stack": ["top", "inner1", "inner2", "inner3", "inner4", "bottom"]},
            "pads": [
                {"id": "U1_1", "net": "SIG1", "x": 20.0, "y": 25.0, "w": 1.2, "h": 1.2, "layer": "top", "is_smd": True},
                {"id": "PTH1", "net": "GND", "x": 21.1, "y": 25.0, "w": 1.6, "h": 1.6, "hole_diameter": 1.0, "layer": "multi", "is_smd": False},
            ],
            "vias": [
                {"id": "V1", "net": "SIG1", "x": 20.0, "y": 25.0, "pad": 0.45, "drill": 0.25},
            ],
            "tracks": [],
            "silks": [],
        }
        geo_file = tmp_path / "board_6l.json"
        geo_file.write_text(json.dumps(geo_data), encoding="utf-8")
        out_dir = tmp_path / "cli_out"
        env = dict(os.environ, PYTHONPATH=str(root / "src"), PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
        proc = subprocess.run(
            [
                sys.executable, "-m", "dfm_agent", "scan",
                "--geometry", str(geo_file),
                "--profile", "jlc_6layer",
                "--smt-audit", "--json", "--out", str(out_dir),
            ],
            capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, check=False,
        )
        data = json.loads(proc.stdout)
        smt = data["smt_audit"]
        assert smt["via_in_pad_count"] == 1
        assert len(smt["pofv_to_pth_violations"]) == 1
        assert any("免费盘中孔" in n for n in smt["checklist"])

    def test_mcp_smt_audit_accepts_profile_cfg(self, tmp_path):
        """MCP `dfm_smt_audit` 传入 profile='jlc_6layer' 应激活 6 层免费盘中孔与 POFV-PTH 约束。"""
        import json
        from dfm_agent.mcp_server import handle_request

        geo_data = {
            "board": {"width": 60.0, "height": 50.0, "layer_stack": ["top", "inner1", "inner2", "inner3", "inner4", "bottom"]},
            "pads": [
                {"id": "U1_1", "net": "SIG1", "x": 20.0, "y": 25.0, "w": 1.2, "h": 1.2, "layer": "top", "is_smd": True},
                {"id": "PTH1", "net": "GND", "x": 21.1, "y": 25.0, "w": 1.6, "h": 1.6, "hole_diameter": 1.0, "layer": "multi", "is_smd": False},
            ],
            "vias": [
                {"id": "V1", "net": "SIG1", "x": 20.0, "y": 25.0, "pad": 0.45, "drill": 0.25},
            ],
            "tracks": [],
            "silks": [],
        }
        geo_file = tmp_path / "board_6l_mcp.json"
        geo_file.write_text(json.dumps(geo_data), encoding="utf-8")
        resp = handle_request({
            "jsonrpc": "2.0",
            "id": 99,
            "method": "tools/call",
            "params": {
                "name": "dfm_smt_audit",
                "arguments": {
                    "geometry_path": str(geo_file),
                    "profile": "jlc_6layer",
                },
            },
        })
        assert resp is not None
        payload = json.loads(resp["result"]["content"][0]["text"])
        assert payload["via_in_pad_count"] == 1
        assert len(payload["pofv_to_pth_violations"]) == 1
        assert any("免费盘中孔" in n for n in payload["checklist"])

    def test_third_party_benchmark_zero_exceptions(self):
        """scripts/benchmark_third_party.py 在仓库内真实第三方板上应保持 0 异常。"""
        import importlib.util
        from pathlib import Path as _P

        root = _P(__file__).resolve().parents[1]
        tp_dir = root / "third_party"
        if not tp_dir.exists() or not any(tp_dir.rglob("*.epcb2")):
            pytest.skip("third_party 样例未随仓库检出")
        spec = importlib.util.spec_from_file_location("benchmark_third_party", root / "scripts" / "benchmark_third_party.py")
        mod = importlib.util.module_from_spec(spec)
        assert spec and spec.loader
        spec.loader.exec_module(mod)
        res = mod.run_benchmark(tp_dir)
        assert res["total_boards"] >= 40
        assert res["exceptions"] == 0
        assert res["succeeded"] == res["total_boards"]


    def test_eext_extension_manifest_valid(self):
        """立创 EDA Pro .eext 扩展清单与 src/index.ts 导出函数保持一致。"""
        import json
        from pathlib import Path as _P

        ext_dir = _P(__file__).resolve().parents[1] / "extensions" / "lceda-dfm-guard"
        manifest = json.loads((ext_dir / "extension.json").read_text(encoding="utf-8"))
        for key in ("name", "displayName", "description", "version", "license", "categories", "entry", "headerMenus"):
            assert manifest.get(key), f"extension.json 缺少字段 {key}"
        pcb_menus = manifest["headerMenus"].get("pcb") or []
        assert len(pcb_menus) >= 1
        index_ts = (ext_dir / "src" / "index.ts").read_text(encoding="utf-8")
        for menu in pcb_menus:
            for item in menu.get("menuItems") or []:
                fn = item["registerFn"]
                assert f"function {fn}(" in index_ts, f"src/index.ts 未导出菜单回调 {fn}"

    def test_playground_html_w5w6_controls_present(self):
        """Playground 3.0 应包含半孔边冲突控件、6 层工艺预设与对应逻辑钩子。"""
        from pathlib import Path as _P

        html = (_P(__file__).resolve().parents[1] / "docs" / "demo" / "playground.html").read_text(encoding="utf-8")
        for needle in (
            'id="layerProfile"',
            'id="castellatedEdge"',
            "loadPreset('castellated')",
            "loadPreset('jlc6l')",
            "castVcutConflict",
            "jlc_6layer",
        ):
            assert needle in html, f"playground.html 缺少 {needle}"


    def test_confusion_matrix_script_labeled_baseline(self):
        """scripts/confusion_matrix.py 应在已标注基线上满足 FN==0 且 FP_rate<5%。"""
        import importlib.util
        from pathlib import Path as _P

        root = _P(__file__).resolve().parents[1]
        spec = importlib.util.spec_from_file_location("confusion_matrix", root / "scripts" / "confusion_matrix.py")
        mod = importlib.util.module_from_spec(spec)
        assert spec and spec.loader
        spec.loader.exec_module(mod)
        res = mod.evaluate_manifest(root / "data" / "jlcdfm_ground_truth_template.yaml")
        assert res["labeled_boards"] >= 5
        # 待标注队列已清零：原 pending 空文档已移入 excluded_samples
        assert res["pending_label_boards"] == 0
        assert res["excluded_boards"] >= 4
        assert res["board_level_mortal"]["fn"] == 0
        assert res["board_level_mortal"]["fp_rate"] < 0.05
        assert res["acceptance_targets"]["gate_pass"] is True

    def test_fix_run_action_breakdown_reports_manual_ratio(self):
        """FixRun.action_breakdown 应准确区分白名单自动动作类型与转人工比例。"""
        from pathlib import Path as _P
        from dfm_agent.config import load_config
        from dfm_agent.extractor import from_json_file
        from dfm_agent.pipeline import run_with_fixes

        root = _P(__file__).resolve().parents[1]
        geo = from_json_file(root / "cases" / "case2_mask" / "extracted.json")
        run = run_with_fixes(geo, load_config())
        bd = run.action_breakdown
        assert bd["applied_total"] == len(run.applied)
        assert bd["manual_total_count"] == len(run.skipped)
        assert sum(bd["applied_by_action"].values()) == bd["applied_total"]
        assert 0.0 <= bd["manual_ratio"] <= 1.0
