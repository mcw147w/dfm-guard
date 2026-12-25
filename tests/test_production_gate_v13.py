"""v13 配置零死键门禁 + 拼板工艺边配置驱动 + MCP 全量 Schema 对齐回归测试。"""

from __future__ import annotations

import json
from pathlib import Path
import xml.etree.ElementTree as ET

import pytest
import yaml

from dfm_agent import config
from dfm_agent.mcp_server import handle_request
from dfm_agent.panelize import CutType, PanelSpec, plan_smt_craft_rails

ROOT = Path(__file__).resolve().parents[1]
_META_KEYS = {"manufacturer", "version", "source_url", "effective_date", "preset_policy", "severity"}


def test_zero_dead_config_keys_across_all_profiles():
    """config/*.yaml 中每一个非元数据阈值键都必须在 src/dfm_agent/ 中被实际读取（0 死键）。"""
    src_corpus = "\n".join(
        p.read_text(encoding="utf-8") for p in sorted((ROOT / "src" / "dfm_agent").rglob("*.py"))
    )
    all_keys: set[str] = set()
    for yml in sorted((ROOT / "config").glob("*.yaml")):
        data = yaml.safe_load(yml.read_text(encoding="utf-8"))
        assert isinstance(data, dict)
        assert (data["min_panel_rail_mm"], data["min_panel_rail_smt_mm"]) == (3, 5)
        all_keys.update(k for k in data if k not in _META_KEYS)

    dead = sorted(k for k in all_keys if k not in src_corpus)
    assert dead == [], f"发现未被源码消费的配置死键: {dead}"


@pytest.fixture
def rail_profile(tmp_path, monkeypatch):
    cfg = config.load_config()
    cfg.update(min_panel_rail_mm=4.0, min_panel_rail_smt_mm=6.0)
    path = tmp_path / "strict_rails.yaml"
    path.write_text(yaml.safe_dump(cfg), encoding="utf-8")
    profiles = config.available_profiles()
    monkeypatch.setattr(config, "available_profiles", lambda: {**profiles, path.stem: path})
    return path.stem


def test_panel_rail_thresholds_driven_by_cfg(rail_profile):
    from dfm_agent.server import handle_api_request
    from dfm_agent.workbench import build_workbench_data

    custom_cfg = {
        "min_panel_rail_mm": 4.0,
        "min_panel_rail_smt_mm": 6.0,
        "min_panel_spacing_mm": 2.0,
    }
    spec_ok = PanelSpec(max_w=200.0, max_h=200.0, rail=4.0, spacing=2.0, cut=CutType.STAMP)
    assert spec_ok.validate(cfg=custom_cfg, for_smt=False) == []

    # 普通工艺边 3.5mm < 自定义 4.0mm -> 报错
    spec_bad_rail = PanelSpec(max_w=200.0, max_h=200.0, rail=3.5, cut=CutType.VCUT)
    probs = spec_bad_rail.validate(cfg=custom_cfg, for_smt=False)
    assert any("4mm" in m for m in probs)

    # SMT 工艺边 5.0mm < 自定义 6.0mm -> 报错，且 plan_smt_craft_rails 不生成 Mark 点
    spec_bad_smt = PanelSpec(max_w=200.0, max_h=200.0, rail=5.0, cut=CutType.VCUT)
    probs_smt = spec_bad_smt.validate(cfg=custom_cfg, for_smt=True)
    assert any("6mm" in m for m in probs_smt)

    plan_no_smt = plan_smt_craft_rails(120.0, 120.0, rail_mm=5.0, cfg=custom_cfg)
    assert plan_no_smt["smt_ready"] is False
    plan_ok_smt = plan_smt_craft_rails(120.0, 120.0, rail_mm=6.0, cfg=custom_cfg)
    assert plan_ok_smt["smt_ready"] is True

    # 直接走轻桥分派器，不启动 HTTP 服务。
    for endpoint, args in (
        ("/api/panelize", {"board_w": 40, "board_h": 30}),
        ("/api/multi-panel", {"boards": ["MCU:40x30:2"]}),
    ):
        assert handle_api_request("POST", endpoint, dict(args, rail=3.5))[0] == 200
        status, _, raw = handle_api_request("POST", endpoint, dict(args, rail=3.5, profile=rail_profile))
        assert status == 400 and "4mm" in json.loads(raw)["error"]
        assert handle_api_request("POST", endpoint, dict(args, rail=4, profile=rail_profile))[0] == 200

    with pytest.raises(ValueError, match="4mm"):
        build_workbench_data(ROOT / "cases/case3_baseline/extracted.json", profile=rail_profile, rail=3.5)


def test_mcp_schema_completeness_and_rules_profile_and_junit(tmp_path: Path, rail_profile):
    listed = handle_request({"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}})
    assert listed is not None
    tools = {t["name"]: t for t in listed["result"]["tools"]}

    # 1) Schema 补齐核对
    assert "profile" in tools["dfm_rules"]["inputSchema"]["properties"]
    assert "sarif_out" in tools["dfm_scan"]["inputSchema"]["properties"]
    assert "junit_out" in tools["dfm_scan"]["inputSchema"]["properties"]
    assert "layers" in tools["panelize_multi_board"]["inputSchema"]["properties"]
    for tname in (
        "panelize_solve",
        "panelize_multi_board",
        "panelize_merge_projects",
        "panelize_yin_yang",
        "panelize_export_fab_package",
        "panelize_generate_project",
    ):
        assert "spacing" in tools[tname]["inputSchema"]["properties"], f"{tname} 缺少 spacing schema"
        assert "profile" in tools[tname]["inputSchema"]["properties"]

    def panel(name, **args):
        return handle_request({
            "jsonrpc": "2.0", "id": 6, "method": "tools/call",
            "params": {"name": name, "arguments": dict(args, profile=rail_profile)},
        })["result"]

    size = {"board_w": 40, "board_h": 30}
    for tool, payload in (
        ("panelize_solve", size),
        ("panelize_yin_yang", size),
        ("panelize_multi_board", {"boards": [{"name": "A", "w": 40, "h": 30}]}),
        ("panelize_export_fab_package", dict(size, zip_out=str(tmp_path / "invalid.zip"))),
        ("panelize_generate_project", {"source_project": str(tmp_path / "absent"), "out_dir": str(tmp_path / "out")}),
        ("panelize_merge_projects", {"project_paths": [str(tmp_path / x) for x in ("a", "b")], "out_dir": str(tmp_path / "out")}),
    ):
        rejected = panel(tool, rail=3.5, **payload)
        assert rejected["isError"] and "4mm" in rejected["content"][0]["text"], tool
    assert not (tmp_path / "invalid.zip").exists()
    assert not (tmp_path / "out").exists()
    assert not panel("panelize_yin_yang", rail=0, **size)["isError"]
    assert panel("panelize_solve", rail=0, dxf_out=str(tmp_path / "no.dxf"), **size)["isError"]
    assert not (tmp_path / "no.dxf").exists()
    for width, ready in ((5, False), (6, True)):
        reply = panel("panelize_solve", rail=width, **size)
        assert not reply["isError"]
        craft = json.loads(reply["content"][0]["text"])["smt_craft"]
        assert craft["smt_ready"] is ready
        assert bool(craft["fiducials"]) is ready
        assert bool(craft["tooling_holes"]) is ready

    # 2) dfm_rules(profile="jlc_6layer") 返回动态阈值与 schema_version
    r_rules = handle_request({
        "jsonrpc": "2.0", "id": 2, "method": "tools/call",
        "params": {"name": "dfm_rules", "arguments": {"profile": "jlc_6layer"}},
    })
    assert r_rules is not None and r_rules["result"]["isError"] is False
    rdata = json.loads(r_rules["result"]["content"][0]["text"])
    assert rdata["schema_version"] == "1.0.0"
    assert rdata["count"] == 15
    by_id = {r["id"]: r for r in rdata["rules"]}
    assert "0.17 mm" in by_id["drill_to_copper"]["basis"]

    # 3) dfm_scan 支持 junit_out + sarif_out，且 apply_fixes 返回 action_breakdown
    junit_p = tmp_path / "mcp.xml"
    sarif_p = tmp_path / "mcp.sarif"
    r_scan = handle_request({
        "jsonrpc": "2.0", "id": 3, "method": "tools/call",
        "params": {
            "name": "dfm_scan",
            "arguments": {
                "geometry_path": str(ROOT / "cases/case3_baseline/extracted.json"),
                "sarif_out": str(sarif_p),
                "junit_out": str(junit_p),
            },
        },
    })
    assert r_scan is not None and r_scan["result"]["isError"] is False
    sdata = json.loads(r_scan["result"]["content"][0]["text"])
    assert sdata["sarif_report"] == str(sarif_p) and sarif_p.exists()
    assert sdata["junit_report"] == str(junit_p) and junit_p.exists()
    assert int(ET.fromstring(junit_p.read_text(encoding="utf-8")).attrib["tests"]) == 15

    r_fix = handle_request({
        "jsonrpc": "2.0", "id": 4, "method": "tools/call",
        "params": {
            "name": "dfm_scan",
            "arguments": {
                "geometry_path": str(ROOT / "cases/case1_clearance/extracted.json"),
                "apply_fixes": True,
            },
        },
    })
    assert r_fix is not None and r_fix["result"]["isError"] is False
    fdata = json.loads(r_fix["result"]["content"][0]["text"])
    assert "action_breakdown" in fdata
    assert "manual_ratio" in fdata["action_breakdown"]
