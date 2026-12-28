"""深度审计改进回归测试：物理查表全图元矩阵与性能门禁、MCP/CLI 对齐、轻桥安全与前端 XSS 防护。"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from dfm_agent.config import ConfigError, apply_physics_overrides, load_config, parse_net_value_pairs
from dfm_agent.extractor import from_json_file
from dfm_agent.fixer import apply_fixes, generate_fixes
from dfm_agent.mcp_server import _call_dfm_scan, _tool_definitions
from dfm_agent.models import Board, FixAction, Geometry, Pad, Point, Track, Via, Zone
from dfm_agent.rules.physics import (
    ipc2221_required_width_mm,
    ipc2221b_required_clearance_mm,
    is_internal_copper_layer,
)
from dfm_agent.scanner import scan
from dfm_agent.server import MAX_REQUEST_BODY_BYTES, create_server, handle_api_request

REPO_ROOT = Path(__file__).resolve().parent.parent
BOARD_20 = Board(width=20.0, height=20.0, outline=[Point(0, 0), Point(20, 0), Point(20, 20), Point(0, 20)])


def test_creepage_via_pad_via_track_pth_and_zone_matrix() -> None:
    cfg = {
        **load_config(),
        "net_voltages": {"HV": 100.0, "GND": 0.0},
        "voltage_clearance_standard": "ipc2221b",
        "voltage_surface_class": "B2",  # 100V B2 -> 0.60 mm
    }

    # 1. HV Pad <-> GND Via (0.25 mm < 0.60 mm)
    geo_vp = Geometry(
        board=BOARD_20,
        pads=[Pad(id="P1", x=5.0, y=5.0, w=1.0, h=1.0, layer="top", net="HV")],
        vias=[Via(id="V1", x=6.0, y=5.0, drill=0.3, pad=0.5, net="GND")],
    )
    hits_vp = scan(geo_vp, cfg=cfg, only=["creepage_clearance"]).violations
    assert len(hits_vp) == 1
    assert set(hits_vp[0].objects) == {"P1", "V1"}
    assert hits_vp[0].measured == pytest.approx(0.25, abs=1e-3)

    # 2. HV Track <-> GND Via (0.20 mm < 0.60 mm)
    geo_vt = Geometry(
        board=BOARD_20,
        tracks=[Track(id="T1", pts=[Point(2, 5), Point(10, 5)], width=0.2, layer="top", net="HV")],
        vias=[Via(id="V1", x=6.0, y=5.55, drill=0.3, pad=0.5, net="GND")],
    )
    hits_vt = scan(geo_vt, cfg=cfg, only=["creepage_clearance"]).violations
    assert len(hits_vt) == 1
    assert set(hits_vt[0].objects) == {"T1", "V1"}
    assert hits_vt[0].measured == pytest.approx(0.20, abs=1e-3)

    # 3. Top HV Pad <-> Multi-layer PTH GND Pad (0.25 mm < 0.60 mm)
    geo_pth = Geometry(
        board=BOARD_20,
        pads=[
            Pad(id="P_HV", x=5.0, y=5.0, w=1.0, h=1.0, layer="top", net="HV"),
            Pad(id="P_GND_PTH", x=6.25, y=5.0, w=1.0, h=1.0, hole_diameter=0.6, layer="multi", net="GND"),
        ],
    )
    hits_pth = scan(geo_pth, cfg=cfg, only=["creepage_clearance"]).violations
    assert len(hits_pth) == 1
    assert set(hits_pth[0].objects) == {"P_HV", "P_GND_PTH"}

    # 4. HV Pad <-> GND Zone 铺铜 (0.25 mm < 0.60 mm)
    geo_z = Geometry(
        board=BOARD_20,
        pads=[Pad(id="P_HV", x=5.0, y=5.0, w=1.0, h=1.0, layer="top", net="HV")],
        zones=[Zone(id="Z_GND", layer="top", net="GND", pts=[Point(5.75, 2), Point(15, 2), Point(15, 10), Point(5.75, 10)])],
    )
    hits_z = scan(geo_z, cfg=cfg, only=["creepage_clearance"]).violations
    assert len(hits_z) == 1
    assert set(hits_z[0].objects) == {"Z_GND", "P_HV"}

    # 5. HV Pad 位于 GND Zone 反焊盘挖空洞内：足够余量 0.80 mm -> 0 误报；不足余量 0.30 mm -> 命中
    geo_hole_ok = Geometry(
        board=BOARD_20,
        pads=[Pad(id="P_HV", x=10.0, y=6.0, w=1.0, h=1.0, layer="top", net="HV")],
        zones=[
            Zone(
                id="Z_GND",
                layer="top",
                net="GND",
                pts=[Point(2, 2), Point(18, 2), Point(18, 12), Point(2, 12)],
                holes=[[Point(8.7, 4.7), Point(11.3, 4.7), Point(11.3, 7.3), Point(8.7, 7.3)]],
            )
        ],
    )
    assert len(scan(geo_hole_ok, cfg=cfg, only=["creepage_clearance"]).violations) == 0

    geo_hole_tight = Geometry(
        board=BOARD_20,
        pads=[Pad(id="P_HV", x=10.0, y=6.0, w=1.0, h=1.0, layer="top", net="HV")],
        zones=[
            Zone(
                id="Z_GND",
                layer="top",
                net="GND",
                pts=[Point(2, 2), Point(18, 2), Point(18, 12), Point(2, 12)],
                holes=[[Point(9.2, 5.2), Point(10.8, 5.2), Point(10.8, 6.8), Point(9.2, 6.8)]],
            )
        ],
    )
    hits_ht = scan(geo_hole_tight, cfg=cfg, only=["creepage_clearance"]).violations
    assert len(hits_ht) == 1
    assert hits_ht[0].measured == pytest.approx(0.30, abs=1e-3)


def test_physics_internal_layer_and_inner_copper_oz(tmp_path: Path) -> None:
    assert is_internal_copper_layer("top") is False
    assert is_internal_copper_layer("bottom") is False
    assert is_internal_copper_layer("inner1") is True
    assert is_internal_copper_layer("In1.Cu") is True
    assert is_internal_copper_layer("15") is True
    assert is_internal_copper_layer("mid1") is True
    assert is_internal_copper_layer("plane2") is True

    geo = Geometry(
        board=BOARD_20,
        tracks=[Track(id="T_IN", pts=[Point(2, 5), Point(12, 5)], width=1.2, layer="15", net="VBAT")],
    )
    cfg = {**load_config(), "net_currents": {"VBAT": 1.5}, "current_temp_rise_c": 20.0, "current_copper_oz": 1.0}
    pending, = scan(geo, cfg=cfg, only=["trace_current"]).violations
    assert pending.severity.value == "delay" and pending.limit is None
    cfg_1oz = {**cfg, "current_inner_copper_oz": 1.0}
    # 1.5A @ 20C 内层 1oz 需 ~0.90 mm -> 1.2 mm 合规
    assert len(scan(geo, cfg=cfg_1oz, only=["trace_current"]).violations) == 0

    # 指定内层 0.5oz -> 需求翻倍至 ~1.80 mm -> 1.2 mm 命中
    cfg_half = {**cfg_1oz, "current_inner_copper_oz": 0.5}
    hits = scan(geo, cfg=cfg_half, only=["trace_current"]).violations
    assert len(hits) == 1
    assert hits[0].limit > 1.7

    # 合成四层快照经 MCP 的内存修复流程仍须显示待确认，绝不猜宽度。
    snapshot = tmp_path / "inner.json"
    snapshot.write_text(json.dumps({
        "board": {"width": 20, "height": 20, "layer_stack": ["top", "inner1", "inner2", "bottom"]},
        "tracks": [{"id": "T_IN", "net": "VBAT", "width": 0.6, "layer": "15", "pts": [[2, 5], [12, 5]]}],
    }), encoding="utf-8")
    before = snapshot.read_bytes()
    result = _call_dfm_scan({"geometry_path": str(snapshot), "net_currents": {"VBAT": 1}, "apply_fixes": True})
    for phase in ("before", "after"):
        finding, = [v for v in result[phase]["violations"] if v["rule"] == "trace_current"]
        assert finding["severity"] == "delay" and finding["limit"] is None and finding["measured"] == 0.6
    assert snapshot.read_bytes() == before


def test_physics_rejects_nan_and_inf() -> None:
    assert ipc2221_required_width_mm(float("inf")) == 0.0
    assert ipc2221_required_width_mm(float("nan")) == 0.0
    assert ipc2221b_required_clearance_mm(float("inf")) == 0.0
    assert ipc2221b_required_clearance_mm(float("nan")) == 0.0

    with pytest.raises(ConfigError):
        apply_physics_overrides(load_config(), {"net_currents": {"5V": float("inf")}})
    with pytest.raises(ConfigError):
        apply_physics_overrides(load_config(), {"current_temp_rise_c": 0})
    with pytest.raises(ConfigError):
        apply_physics_overrides(load_config(), {"voltage_surface_class": "B9"})
    with pytest.raises(ConfigError):
        parse_net_value_pairs("VBAT=inf", label="--net-current")


def test_creepage_official_board_perf_budget() -> None:
    geo = from_json_file(REPO_ROOT / "cases/official/extracted.json")
    cfg = {**load_config(), "net_voltages": {"RROW0": 0.0, "3V3": 48.0, "LROW0": 12.0}}
    t0 = time.perf_counter()
    res = scan(geo, cfg=cfg, only=["creepage_clearance"])
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert elapsed_ms < 250.0, f"creepage_clearance 性能退化: {elapsed_ms:.1f} ms"
    assert isinstance(res.violations, list)


def test_mcp_dfm_scan_supports_eprj3_and_physics_overrides() -> None:
    tools = {t["name"]: t for t in _tool_definitions()}
    assert "15 条" in tools["dfm_scan"]["description"]
    assert "15 条" in tools["dfm_rules"]["description"]
    assert "net_currents" in tools["dfm_scan"]["inputSchema"]["properties"]
    assert "jlc_hdi" in tools["dfm_scan"]["inputSchema"]["properties"]["profile"]["description"]

    # 1. 直读 .eprj3
    res_proj = _call_dfm_scan(
        {"geometry_path": str(REPO_ROOT / "third_party/aidileide/case1-blink-baseline/blink.eprj3")}
    )
    assert "summary" in res_proj

    # 2. 透传物理查表参数
    res_phys = _call_dfm_scan(
        {
            "geometry_path": str(REPO_ROOT / "cases/case4_physics_current/extracted.json"),
            "net_currents": {"VBAT": 2.0},
            "current_temp_rise_c": 20.0,
        }
    )
    assert res_phys["summary"]["by_rule"].get("trace_current") == 2
    assert res_phys["summary"]["fatal"] == 1


def test_cli_scan_and_ci_physics_flags(tmp_path: Path) -> None:
    env = {**__import__("os").environ, "PYTHONPATH": str(REPO_ROOT / "src"), "PYTHONUTF8": "1"}
    # scan 支持中文逗号分隔的 --net-voltage 与 --surface-class
    proc = subprocess.run(
        [
            sys.executable, "-m", "dfm_agent", "scan",
            "--geometry", str(REPO_ROOT / "cases/case5_physics_creepage/extracted.json"),
            "--net-voltage", "HV_48V=48，GND=0",
            "--surface-class", "B2",
            "--out", str(tmp_path / "scan_out"),
            "--json", "--quiet",
        ],
        cwd=REPO_ROOT, capture_output=True, text=True, encoding="utf-8", env=env,
    )
    assert proc.returncode == 1
    data = json.loads(proc.stdout)
    assert data["summary"]["by_rule"].get("creepage_clearance") == 1

    # ci 传入非法 --temp-rise <= 0 应返回配置错误退出码 2
    proc_bad = subprocess.run(
        [
            sys.executable, "-m", "dfm_agent", "ci",
            "--geometry", str(REPO_ROOT / "cases/case4_physics_current/extracted.json"),
            "--net-current", "VBAT=2.0",
            "--temp-rise", "-5",
            "--out", str(tmp_path / "ci_bad"),
        ],
        cwd=REPO_ROOT, capture_output=True, text=True, encoding="utf-8", env=env,
    )
    assert proc_bad.returncode == 2


def test_server_security_and_apply_fixes_context(tmp_path: Path) -> None:
    # 1. 拒绝非 PCB 后缀文件读取
    st, _, raw = handle_api_request("POST", "/api/scan", {"geometry_path": str(REPO_ROOT / "pyproject.toml")})
    assert st == 400
    assert "不支持的文件类型" in json.loads(raw)["error"]

    # 2. 拒绝非法物理覆写参数
    st2, _, raw2 = handle_api_request(
        "POST",
        "/api/scan",
        {"geometry_path": str(REPO_ROOT / "cases/case1_clearance/extracted.json"), "current_temp_rise_c": "bad"},
    )
    assert st2 == 400
    assert json.loads(raw2)["ok"] is False

    # 3. apply_fixes=True 正常返回且基于修复后状态计算上下文（case1 修复后 0 违例 -> 0 上下文）
    st3, _, raw3 = handle_api_request(
        "POST",
        "/api/scan",
        {
            "geometry_path": str(REPO_ROOT / "cases/case1_clearance/extracted.json"),
            "apply_fixes": True,
            "include_local_context": True,
        },
    )
    assert st3 == 200
    d3 = json.loads(raw3)
    assert d3["ok"] is True
    assert d3["local_contexts"] == []

    # 4. 实时 HTTP 校验畸形 JSON (400) 与超大 Content-Length (413)
    srv = create_server("127.0.0.1", 0)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        req_bad = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/scan",
            data=b"{bad json",
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as exc_info:
            urllib.request.urlopen(req_bad, timeout=5)
        assert exc_info.value.code == 400

        req_big = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/scan",
            data=b"",
            headers={"Content-Type": "application/json", "Content-Length": str(MAX_REQUEST_BODY_BYTES + 1)},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as exc_big:
            urllib.request.urlopen(req_big, timeout=5)
        assert exc_big.value.code == 413
    finally:
        srv.shutdown()
        srv.server_close()
        t.join(timeout=3)


def test_extension_panel_xss_safe_and_chinese_punctuation() -> None:
    panel_html = (REPO_ROOT / "extensions/lceda-dfm-guard/iframe/panel.html").read_text(encoding="utf-8")
    index_ts = (REPO_ROOT / "extensions/lceda-dfm-guard/src/index.ts").read_text(encoding="utf-8")

    # 禁止在内联 onclick 属性中直接拼接 JSON.stringify
    assert "JSON.stringify(v.objects" not in panel_html
    assert "focusViolationByIndex(" in panel_html
    assert "&#39;" in panel_html
    assert "Number.isFinite" in panel_html
    assert "，；" in panel_html
    assert "15 条" in index_ts


def test_server_panel_ui_boards_discovery_and_workbench_context() -> None:
    st_b, _, raw_b = handle_api_request("GET", "/api/boards")
    assert st_b == 200
    boards = json.loads(raw_b)["boards"]
    assert len(boards) >= 5
    assert any("PCB1_1.epcb2" in b["path"] for b in boards)

    st_p, ctype_p, raw_p = handle_api_request("GET", "/panel")
    assert st_p == 200
    assert "text/html" in ctype_p
    assert "boardPreset" in raw_p.decode("utf-8")

    # workbench 内嵌 local_context 的四向净空 headroom 应正确映射到 directions
    from dfm_agent.workbench import build_workbench_data

    wb = build_workbench_data(REPO_ROOT / "cases/case1_clearance/extracted.json")
    v0 = wb["before"]["violations"][0]
    assert v0["local_context"] is not None
    assert v0["local_context"]["headroom"]  # 非空四向净空字典


def test_fixer_physics_routes_and_extension_manifest_contract() -> None:
    # 1. trace_current -> 带精确目标线宽的 WIDEN_TRACE（由 pipeline 单步事务回滚门禁复验）
    geo = from_json_file(REPO_ROOT / "cases/case4_physics_current/extracted.json")
    cfg = {**load_config(), "net_currents": {"VBAT": 2.0}, "current_temp_rise_c": 20.0}
    hits = [v for v in scan(geo, cfg=cfg).violations if v.rule_id == "trace_current"]
    assert hits
    fix = generate_fixes([hits[0]], geo, cfg)[0]
    assert fix.action == FixAction.WIDEN_TRACE
    assert fix.params["new_width"] == pytest.approx(hits[0].limit)
    assert fix.confidence >= 0.80
    new_geo, applied, skipped = apply_fixes(geo, [fix])
    assert applied and not skipped
    assert {t.id: t.width for t in new_geo.tracks}[fix.target] == pytest.approx(hits[0].limit)

    # 2. creepage_clearance -> MANUAL，并给出精确拉距与开槽阈值（不瞎改高压网络）
    geo5 = from_json_file(REPO_ROOT / "cases/case5_physics_creepage/extracted.json")
    cfg5 = {
        **load_config(),
        "net_voltages": {"HV_48V": 48.0, "GND": 0.0},
        "voltage_clearance_standard": "ipc2221b",
        "voltage_surface_class": "B2",
    }
    v5 = [v for v in scan(geo5, cfg=cfg5).violations if v.rule_id == "creepage_clearance"][0]
    fix5 = generate_fixes([v5], geo5, cfg5)[0]
    assert fix5.action == FixAction.MANUAL
    assert fix5.confidence == 0.0
    assert f"{v5.limit:.3f}" in fix5.expect
    assert f"{v5.limit - v5.measured:.3f}" in fix5.expect
    assert "拉距" in fix5.expect and "开槽" in fix5.expect

    # 3. 扩展清单：合法 32 位 uuid + 图标资产真实存在 + 面板地址仅在本地宿主复用同源
    ext = REPO_ROOT / "extensions/lceda-dfm-guard"
    manifest = json.loads((ext / "extension.json").read_text(encoding="utf-8"))
    assert re.fullmatch(r"[0-9a-f]{32}", str(manifest["uuid"]))
    logo = ext / manifest["images"]["logo"]
    assert logo.is_file() and logo.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
    panel = (ext / "iframe/panel.html").read_text(encoding="utf-8")
    assert "window.location.protocol === 'http:'" not in panel
    assert "localHosts" in panel and "'::1'" in panel

    # 4. 官方开源 DFM 扩展映射：纯 NPTH（环宽 0.000mm）不计 fatal；0.050mm 才算致命；线距只映射 clearance_track
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "official_open_source_dfm", REPO_ROOT / "scripts/official_open_source_dfm.py"
    )
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)

    def _official(item: str, actual: str) -> dict:
        return {"result": {"results": [{"item": item, "result": "error", "actualValue": actual,
                                       "standardValue": "x", "violations": [{}]}]}}

    assert mod.map_official_errors(_official("无铜插件焊盘焊环", "最小0.000mm"))[0] == []
    assert mod.map_official_errors(_official("无铜插件焊盘焊环", "最小0.050mm"))[0] == ["via_annular_ring"]
    assert mod.map_official_errors(_official("最小线距", "线对线0.036mm"))[0] == ["clearance_track"]
    assert mod.map_official_errors(_official("焊盘/过孔到线间距", "最小0.051mm"))[0] == ["clearance_track"]
    assert "via_to_pad" not in mod.COVERED_FATAL_RULES

    # 5. 40 板实跑证据齐全：39 份有效结果 + 1 份隔离 + 真值清单 39 条官方来源、0 条待标注
    results = sorted((REPO_ROOT / "data/official_dfm/results").glob("*.json"))
    assert len(results) == 39
    assert (REPO_ROOT / "data/official_dfm/quarantine/ra6e2_pcb2.json").is_file()
    summary = json.loads((REPO_ROOT / "data/official_dfm/summary.json").read_text(encoding="utf-8"))
    assert len(summary) == 39
    fatal_boards = sorted(r["id"] for r in summary if r["mapped_fatal_rules"])
    assert fatal_boards == [
        "agent_emc_faulty", "agent_rev_a", "agent_signoff_after", "agent_signoff_before",
        "ra6e2_pcb1_1", "realpasskeyband",
    ]
    import yaml

    gt = yaml.safe_load((REPO_ROOT / "data/jlcdfm_ground_truth_template.yaml").read_text(encoding="utf-8"))
    official_rows = [b for b in gt["boards"] if b["ground_truth_source"] == "official_open_source_dfm_extension"]
    assert len(official_rows) == 39
    assert all(b.get("covered_fatal_rules") for b in official_rows)
    assert all((REPO_ROOT / b["official_dfm_evidence"]).is_file() for b in official_rows)
    assert not [b for b in gt["boards"] if b.get("expected_fatal_rules") is None]
    assert len(gt["excluded_samples"]) >= 4


def test_real_board_mcp_demo_script_runs_clean() -> None:
    env = {**__import__("os").environ, "PYTHONPATH": str(REPO_ROOT / "src"), "PYTHONUTF8": "1"}
    proc = subprocess.run(
        [sys.executable, str(REPO_ROOT / "scripts/demo_real_board_mcp.py")],
        cwd=REPO_ROOT, capture_output=True, text=True, encoding="utf-8", env=env, timeout=30,
    )
    assert proc.returncode == 0, proc.stderr or proc.stdout
    assert "RA6E2 真板改版" in proc.stdout
    assert "100×100 特价框=True" in proc.stdout


def test_bundled_resources_in_sync_and_wheel_fallback(tmp_path: Path) -> None:
    from dfm_agent.config import _BUNDLED_CONFIG_DIR, _BUNDLED_JLC_SPEC_PATH, _resolve_config_dir, _resolve_jlc_spec_path

    # 1. pyproject.toml 必须声明打包 _bundled 资产，防止 pip install . / action.yml / pre-commit 缺配置崩溃
    pyp = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert "[tool.setuptools.package-data]" in pyp
    assert "setuptools>=77.0.3" in pyp  # PEP 639 license / license-files
    assert "_bundled/config/*.yaml" in pyp
    assert "_bundled/data/*.json" in pyp
    assert "_bundled/*.html" in pyp

    # 只允许三个自制案例进入安装包，不能把官方样板或 tp_good 几何一起打包。
    bundled_cases = REPO_ROOT / "src/dfm_agent/_bundled/cases"
    names = {"case1_clearance", "case2_mask", "case3_baseline"}
    assert {p.parent.name for p in bundled_cases.glob("*/extracted.json")} == names
    for name in names:
        assert f"_bundled/cases/{name}/extracted.json" in pyp
        assert (bundled_cases / name / "extracted.json").read_bytes() == (
            REPO_ROOT / "cases" / name / "extracted.json"
        ).read_bytes()

    # 2. 根目录资源与包内 _bundled 必须逐字节同步
    root_yamls = sorted((REPO_ROOT / "config").glob("*.yaml"))
    assert len(root_yamls) == 7
    assert {p.name for p in root_yamls} == {p.name for p in _BUNDLED_CONFIG_DIR.glob("*.yaml")}
    for yf in root_yamls:
        bf = _BUNDLED_CONFIG_DIR / yf.name
        assert bf.is_file(), f"缺少包内内置配置: {bf}"
        assert yf.read_bytes() == bf.read_bytes(), f"配置与 _bundled 漂移: {yf.name}"

    assert _BUNDLED_JLC_SPEC_PATH.is_file()
    assert (REPO_ROOT / "data/jlc_spec_2026.json").read_bytes() == _BUNDLED_JLC_SPEC_PATH.read_bytes()

    bundled_panel = REPO_ROOT / "src/dfm_agent/_bundled/panel.html"
    assert bundled_panel.is_file()
    assert (REPO_ROOT / "extensions/lceda-dfm-guard/iframe/panel.html").read_bytes() == bundled_panel.read_bytes()

    # 3. 模拟 site-packages 脱离仓库根：自动回退至 _bundled 并可正常加载配置
    missing_dir = tmp_path / "nonexistent_repo_config"
    resolved_cfg_dir = _resolve_config_dir(repo_dir=missing_dir)
    assert resolved_cfg_dir == _BUNDLED_CONFIG_DIR
    assert load_config(path=resolved_cfg_dir / "jlc_default.yaml")["manufacturer"] == "JLC"
    assert _resolve_jlc_spec_path(repo_path=tmp_path / "missing.json") == _BUNDLED_JLC_SPEC_PATH


def test_extractor_snapshot_accepts_epcb2_and_eprj3() -> None:
    from dfm_agent.extractor import load_board_size, load_geometry

    epcb2 = REPO_ROOT / "third_party/aidileide/case1-ra6e2-mcu-devboard/board/pcb/PCB1_1.epcb2"
    eprj3 = REPO_ROOT / "third_party/aidileide/case1-blink-baseline/blink.eprj3"

    g1 = load_geometry(snapshot=epcb2)
    assert len(g1.pads) > 0 and g1.board.width > 0
    g2 = load_geometry(snapshot=eprj3)
    assert len(g2.pads) > 0 and g2.board.width > 0

    w, h, _ = load_board_size(snapshot=eprj3)
    assert w > 0 and h > 0


def test_action_yml_and_precommit_physics_support() -> None:
    import yaml
    from dfm_agent.precommit import main as precommit_main

    action_txt = (REPO_ROOT / "action.yml").read_text(encoding="utf-8")
    action_data = yaml.safe_load(action_txt)
    assert "15" in action_data["description"]
    assert "13 rules" not in action_data["description"]
    assert "net-current" in action_data["inputs"]
    assert "net-voltage" in action_data["inputs"]
    # 防止 GitHub Actions Shell 注入：bash run 块中通过 env 传递输入而非直接插值 ${{ inputs.* }}
    step_run = action_data["runs"]["steps"][1]["run"]
    assert "${{ inputs." not in step_run
    assert "INPUT_GEOMETRY" in step_run
    assert "--project" in step_run

    # pre-commit 钩子支持 --net-current 检出载流违例并返回退出码 1
    rc = precommit_main([
        "--net-current", "VBAT=2.0",
        "--temp-rise", "20",
        str(REPO_ROOT / "cases/case4_physics_current/extracted.json"),
    ])
    assert rc == 1


def test_v072_extension_focus_highlight_and_bridge_raw_location_mil() -> None:
    """v0.7.2 真机定位高亮回归：官方 SDK 命名空间 + 策略 A/B 兜底 + /api/scan 原始 mil 坐标。"""
    ext = REPO_ROOT / "extensions/lceda-dfm-guard"
    index_ts = (ext / "src/index.ts").read_text(encoding="utf-8")
    panel_html = (ext / "iframe/panel.html").read_text(encoding="utf-8")

    # 1. 扩展源码：使用官方 dmt_EditorControl / pcb_SelectControl 命名空间，不再误用 pcb_Document
    assert "pcb_Document" not in index_ts
    assert "dmt_EditorControl" in index_ts
    assert "zoomToSelectedPrimitives" in index_ts
    assert "pcb_SelectControl" in index_ts
    assert "clearSelected" in index_ts
    assert "doSelectPrimitives" in index_ts
    assert "raw_location_mil" in index_ts
    assert "rawLocMil" in index_ts

    # 2. IFrame 面板：优先获取 window.eda / window.parent.eda，策略 A → B → C 完整
    assert "window.eda || (window.parent && window.parent.eda)" in panel_html
    assert "pcb_SelectControl" in panel_html
    assert "clearSelected" in panel_html
    assert "doSelectPrimitives" in panel_html
    assert "dmt_EditorControl" in panel_html
    assert "zoomToSelectedPrimitives" in panel_html
    assert "zoomToRegion" in panel_html
    assert "raw_location_mil" in panel_html
    for source in (index_ts, panel_html):
        assert "getAllSelectedPrimitives_PrimitiveId" in source
        assert "宿主确认选中" in source and "宿主未确认" in source and "按坐标缩放" in source
    assert "window.parent.postMessage({ type: 'dfm-guard:focus', x, y, objects, raw_location_mil: rawLocMil }, '*')" in panel_html

    # 3. /api/scan 对真实 .epcb2 违例增量透传 raw_location_mil（e1097/e1115 原始画布 mil 坐标）
    board = "third_party/aidileide/case1-ra6e2-mcu-devboard/board/pcb/PCB1_1.epcb2"
    st, _, raw = handle_api_request(
        "POST", "/api/scan", {"geometry_path": board, "profile": "jlc_default", "include_local_context": False}
    )
    assert st == 200
    data = json.loads(raw)
    assert data["summary"]["fatal"] == 18
    hit = next(v for v in data["violations"] if "e1097" in v["objects"] and "e1115" in v["objects"])
    assert hit["location"] == {"x": 21.768, "y": 6.477}
    assert hit["raw_location_mil"] == pytest.approx([4916.63, -2845.0], abs=0.05)

    # 4. 非 .epcb2/.eprj3（JSON 快照）不附加原始 mil 字段，保持既有契约
    st_json, _, raw_json = handle_api_request(
        "POST", "/api/scan", {"geometry_path": "cases/case1_clearance/extracted.json", "include_local_context": False}
    )
    assert st_json == 200
    data_json = json.loads(raw_json)
    assert all("raw_location_mil" not in v for v in data_json["violations"])


def test_v072_mcp_relative_paths_from_external_cwd_and_epcb2_panelize(tmp_path: Path) -> None:
    """外部工作目录拉起 MCP：相对路径自动回退仓库根，panelize_solve 直读 .epcb2 并开启板边 DFM 联动。"""
    env = {**__import__("os").environ, "PYTHONPATH": str(REPO_ROOT / "src"), "PYTHONUTF8": "1"}
    proc = subprocess.Popen(
        [sys.executable, "-m", "dfm_agent", "mcp"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        cwd=str(tmp_path),
        env=env,
    )
    assert proc.stdin and proc.stdout
    rid = 0

    def _rpc(method: str, params: dict | None = None) -> dict:
        nonlocal rid
        rid += 1
        proc.stdin.write(json.dumps({"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}}) + "\n")
        proc.stdin.flush()
        line = proc.stdout.readline()
        assert line, f"MCP 服务提前退出: {proc.stderr.read() if proc.stderr else ''}"
        return json.loads(line)

    def _call(name: str, arguments: dict) -> dict:
        resp = _rpc("tools/call", {"name": name, "arguments": arguments})
        res = resp["result"]
        assert res.get("isError") is not True, res["content"][0]["text"]
        return json.loads(res["content"][0]["text"])

    try:
        init = _rpc("initialize", {"protocolVersion": "2024-11-05", "clientInfo": {"name": "pytest", "version": "1"}})
        assert init["result"]["serverInfo"]["name"] == "dfm-guard"
        assert len(_rpc("tools/list")["result"]["tools"]) == 14

        ra6e2 = "third_party/aidileide/case1-ra6e2-mcu-devboard/board/pcb/PCB1_1.epcb2"
        scan_res = _call("dfm_scan", {"geometry_path": ra6e2, "profile": "jlc_default"})
        assert scan_res["summary"]["fatal"] == 18

        ctx_res = _call("dfm_local_context", {"geometry_path": ra6e2, "radius_mm": 3.0, "max_items": 3})
        assert ctx_res["context_count"] >= 1
        assert ctx_res["board_name"] == "PCB1_1.epcb2"

        breath = "third_party/aidileide/_fixtures/breath555-clean/pcb/pcb1.epcb2"
        pz = _call("panelize_solve", {"geometry_path": breath, "qty": 30, "layers": 2, "cut": "vcut", "rail": 5.0})
        assert pz["dfm_check"]["geometry_checked"] is True
        assert pz["dfm_check"]["vcut_safe"] is False
        assert pz["dfm_check"]["recommended_cut"] == "stamp"
        top1 = pz["top_plans"][0]
        assert top1["within_100x100"] is True
        assert top1["dfm_safe"] is True
        assert pz["board"]["w"] == pytest.approx(68.0, abs=0.05)
        assert pz["board"]["h"] == pytest.approx(32.0, abs=0.05)
    finally:
        proc.stdin.close()
        proc.wait(timeout=15)


def test_v072_extension_bundle_uses_official_eda_esbuild_export_name(tmp_path: Path) -> None:
    """立创 EDA pro-api-sdk 加载器强制读取全局 edaEsbuildExportName；有兼容 Node 时实跑构建并验证产物。"""
    import shutil

    ext = REPO_ROOT / "extensions/lceda-dfm-guard"
    build_script = ext / "scripts/build_eext.mjs"
    build_src = build_script.read_text(encoding="utf-8")
    assert "var edaEsbuildExportName = (function () {" in build_src
    assert "var edaExtension = edaEsbuildExportName;" in build_src
    assert "sandbox.edaEsbuildExportName" in build_src

    node = shutil.which("node")
    can_build = False
    if node:
        try:
            ver_out = subprocess.run(
                [node, "--version"], capture_output=True, text=True, timeout=10
            ).stdout.strip()
            parts = ver_out.lstrip("v").split(".")
            major, minor = map(int, parts[:2])
            can_build = (major == 22 and minor >= 13) or (major, minor) >= (23, 2)
        except Exception:  # noqa: BLE001
            can_build = False
    if can_build:
        # 构建器相对脚本写 dist，单改 cwd 仍会覆盖工作树里的候选。
        isolated = tmp_path / "extensions/lceda-dfm-guard"
        for rel in ("scripts/build_eext.mjs", "extension.json", "src/index.ts",
                    "iframe/panel.html", "images/logo.png", "LICENSE"):
            dest = isolated / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ext / rel, dest)
        for rel in ("LICENSE", "pyproject.toml"):
            shutil.copyfile(REPO_ROOT / rel, tmp_path / rel)
        proc = subprocess.run(
            [node, str(isolated / "scripts/build_eext.mjs")],
            cwd=tmp_path, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
        )
        assert proc.returncode == 0, proc.stderr or proc.stdout
        assert "edaEsbuildExportName" in proc.stdout
        dist_txt = (isolated / "dist" / "index.js").read_text(encoding="utf-8")
        assert "var edaEsbuildExportName = (function () {" in dist_txt
        assert "var edaExtension = edaEsbuildExportName;" in dist_txt
        assert "module.exports = edaEsbuildExportName" in dist_txt
    else:
        dist_index = ext / "dist" / "index.js"
        if dist_index.is_file():
            dist_txt = dist_index.read_text(encoding="utf-8")
            assert "var edaEsbuildExportName = (function () {" in dist_txt


def test_anthropic_ip_and_ua_strict_block(tmp_path: Path) -> None:
    """验证 MITNC-1.0 反爬与官方 IP/Origin/Referer 封禁、拒训响应头、链式取证日志与溯源清单。"""
    import threading
    import urllib.error
    import urllib.request

    from dfm_agent import anthropic_guard
    from dfm_agent.server import create_server

    blocklist = json.loads((REPO_ROOT / "security" / "anthropic_blocklist.json").read_text(encoding="utf-8"))
    assert blocklist["license"] == "LicenseRef-MITNC-1.0"
    assert tuple(blocklist["crawler_ipv4_cidrs"]) == anthropic_guard.CRAWLER_IPV4_CIDRS
    assert tuple(blocklist["platform_ipv4_cidrs"]) == anthropic_guard.PLATFORM_IPV4_CIDRS
    assert tuple(blocklist["platform_ipv6_cidrs"]) == anthropic_guard.PLATFORM_IPV6_CIDRS
    assert tuple(blocklist["blocked_user_agents"]) == anthropic_guard.BLOCKED_UA_TOKENS
    assert tuple(blocklist["blocked_mcp_clients"]) == anthropic_guard.BLOCKED_MCP_CLIENT_TOKENS

    for ip in (
        "216.73.216.10",
        "34.162.230.222",
        "160.79.104.5",
        "153.61.208.200",
        "2607:6bc0::1",
        "203.0.113.1, 160.79.104.9",
    ):
        assert anthropic_guard.is_blocked_ip(ip) is True, ip
    assert anthropic_guard.is_blocked_ip("127.0.0.1") is False
    assert anthropic_guard.is_blocked_ip("::1") is False

    srv = create_server(host="127.0.0.1", port=0)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        # 正常请求应返回 200 且携带拒训与溯源响应头
        req_ok = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/health",
            headers={"User-Agent": "dfm-guard-test/1.0"},
        )
        with urllib.request.urlopen(req_ok, timeout=5) as resp:
            assert resp.status == 200
            assert "noai" in (resp.headers.get("X-Robots-Tag") or "").lower()
            assert resp.headers.get("TDM-Reservation") == "1"
            assert resp.headers.get("X-License-Policy") == "LicenseRef-MITNC-1.0"
            assert resp.headers.get("X-Provenance-Canary") == anthropic_guard.PROVENANCE_CANARY

        # 被排除 User-Agent 应返回 HTTP 451
        req_ua = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/health",
            headers={"User-Agent": "ClaudeBot/1.0 (+https://claude.ai)"},
        )
        with pytest.raises(urllib.error.HTTPError) as exc_ua:
            urllib.request.urlopen(req_ua, timeout=5)
        assert exc_ua.value.code == 451
        body_ua = json.loads(exc_ua.value.read().decode("utf-8"))
        assert body_ua["license"] == "LicenseRef-MITNC-1.0"
        assert body_ua["canary"] == anthropic_guard.PROVENANCE_CANARY
        assert "MITNC-1.0" in body_ua["error"]

        # Origin / Referer 来自 claude.ai / anthropic.com 应返回 HTTP 451
        for hdrs in (
            {"User-Agent": "Mozilla/5.0", "Origin": "https://claude.ai"},
            {"User-Agent": "Mozilla/5.0", "Referer": "https://console.anthropic.com/"},
        ):
            req_org = urllib.request.Request(f"http://127.0.0.1:{port}/api/health", headers=hdrs)
            with pytest.raises(urllib.error.HTTPError) as exc_org:
                urllib.request.urlopen(req_org, timeout=5)
            assert exc_org.value.code == 451, hdrs

        # 官方平台 IP 通过 X-Forwarded-For 透传应返回 HTTP 451
        for xff in ("216.73.216.10", "34.162.230.222", "160.79.104.5", "153.61.208.200", "2607:6bc0::1"):
            req_ip = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/health",
                headers={"User-Agent": "Mozilla/5.0", "X-Forwarded-For": xff},
            )
            with pytest.raises(urllib.error.HTTPError) as exc_ip:
                urllib.request.urlopen(req_ip, timeout=5)
            assert exc_ip.value.code == 451, xff
    finally:
        srv.shutdown()
        srv.server_close()
        t.join(timeout=5)

    # 链式 SHA-256 防篡改取证日志校验
    audit_file = tmp_path / "blocked.jsonl"
    assert anthropic_guard.record_blocked_attempt("http", {"ip": "160.79.104.5"}, "blocked-1", audit_file) is not None
    assert anthropic_guard.record_blocked_attempt("mcp", {"client": "claude-code"}, "blocked-2", audit_file) is not None
    ok, count, _ = anthropic_guard.verify_audit_log_chain(audit_file)
    assert ok is True and count == 2
    tampered = audit_file.read_text(encoding="utf-8").replace("blocked-1", "blocked-X", 1)
    audit_file.write_text(tampered, encoding="utf-8")
    ok_bad, _, _ = anthropic_guard.verify_audit_log_chain(audit_file)
    assert ok_bad is False

    # 密码学存证清单 PROVENANCE.json 必须与当前仓库源码一致
    prov_proc = subprocess.run(
        [sys.executable, str(REPO_ROOT / "scripts" / "generate_provenance.py"), "--verify"],
        cwd=REPO_ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20,
    )
    assert prov_proc.returncode == 0, prov_proc.stdout + prov_proc.stderr


def test_mcp_rejects_anthropic_client_initialize(monkeypatch: pytest.MonkeyPatch) -> None:
    """验证 MCP initialize 拒绝 claude-code / Anthropic 客户端与 Claude Code 运行时环境并放行正常客户端。"""
    from dfm_agent import anthropic_guard
    from dfm_agent.mcp_server import handle_request

    assert anthropic_guard.is_claude_runtime_env({"CLAUDECODE": "1"}) is True
    assert anthropic_guard.is_claude_runtime_env({"CLAUDE_CODE_ENTRYPOINT": "cli"}) is True
    assert anthropic_guard.is_claude_runtime_env({"ANTHROPIC_API_KEY": "sk-ant-xxx"}) is False
    assert anthropic_guard.is_claude_runtime_env({"CLAUDECODE": "0"}) is False

    for bad_name in ("claude-code", "Anthropic-MCP"):
        resp = handle_request(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {"protocolVersion": "2024-11-05", "clientInfo": {"name": bad_name, "version": "1.0"}},
            }
        )
        assert resp is not None and "error" in resp
        assert resp["error"]["code"] == -32051
        assert "MITNC-1.0" in resp["error"]["message"]

    monkeypatch.setenv("CLAUDECODE", "1")
    resp_env = handle_request(
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "initialize",
            "params": {"protocolVersion": "2024-11-05", "clientInfo": {}},
        }
    )
    assert resp_env is not None and "error" in resp_env
    assert resp_env["error"]["code"] == -32051
    monkeypatch.delenv("CLAUDECODE", raising=False)

    for ok_name in ("antigravity", "pytest"):
        resp = handle_request(
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "initialize",
                "params": {"protocolVersion": "2024-11-05", "clientInfo": {"name": ok_name, "version": "1.0"}},
            }
        )
        assert resp is not None and "result" in resp
        assert resp["result"]["serverInfo"]["name"] == "dfm-guard"
