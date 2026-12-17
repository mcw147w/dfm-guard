"""v0.5.0 验收测试：多板混拼与 SMT 预审 HTTP 接口、真板 3mm 拓扑工作台、扩展 4 标签与视频脚本同步。"""

from __future__ import annotations

import json
import threading
import urllib.request
from pathlib import Path

from dfm_agent.server import create_server
from dfm_agent.workbench import build_workbench_data, render_workbench_html

REPO_ROOT = Path(__file__).resolve().parent.parent
RA6E2_BUGGY = REPO_ROOT / "third_party/aidileide/case1-ra6e2-mcu-devboard/board/pcb/PCB1_1.epcb2"


def _post_json(url: str, payload: dict) -> dict:
    raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=raw,
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read().decode("utf-8"))


def test_v050_serve_multi_panel_endpoint() -> None:
    srv = create_server("127.0.0.1", 0)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        base = f"http://127.0.0.1:{port}"
        res = _post_json(
            f"{base}/api/multi-panel",
            {
                "boards": ["MCU:45x30:2", "PWR:35x20:2"],
                "max_w": 150,
                "max_h": 150,
                "rail": 5.0,
                "cut": "vcut",
            },
        )
        assert res["ok"] is True
        assert res["placed_count"] == 4
        assert res["panel_w"] > 0 and res["panel_h"] > 0
        assert "<svg" in res["svg"]
        assert isinstance(res["cost_comparison"], dict)
    finally:
        srv.shutdown()
        srv.server_close()
        t.join(timeout=3)


def test_v050_serve_smt_audit_endpoint() -> None:
    srv = create_server("127.0.0.1", 0)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        base = f"http://127.0.0.1:{port}"
        res = _post_json(
            f"{base}/api/smt-audit",
            {
                "geometry_path": str(RA6E2_BUGGY),
                "profile": "jlc_default",
                "rail_mm": 5.0,
                "cut": "vcut",
                "region": "cn",
            },
        )
        assert res["ok"] is True
        assert res["pad_count"] > 100
        assert 0 <= res["readiness_score"] <= 100
        assert res["recommended_stencil_mm"] in (0.10, 0.12, 0.15)
    finally:
        srv.shutdown()
        srv.server_close()
        t.join(timeout=3)


def test_v050_real_board_workbench_with_local_context() -> None:
    data = build_workbench_data(RA6E2_BUGGY, profile="jlc_default", qty=20)
    assert data["before"]["summary"]["fatal"] == 18
    fatal_with_ctx = [
        v for v in data["before"]["violations"]
        if v["severity"] == "fatal" and v.get("local_context") and v["local_context"].get("guidance")
    ]
    assert len(fatal_with_ctx) == 18
    html = render_workbench_html(data)
    assert "3mm 物理拓扑护栏" in html
    assert "cdn.jsdelivr.net" not in html
    assert "unpkg.com" not in html
    assert len(html.encode("utf-8")) < 2 * 1024 * 1024


def test_v050_extension_four_tabs_and_video_script() -> None:
    ext_dir = REPO_ROOT / "extensions/lceda-dfm-guard"
    manifest = json.loads((ext_dir / "extension.json").read_text(encoding="utf-8"))
    assert tuple(int(x) for x in manifest["version"].split(".")) >= (0, 5, 0)
    panel_html = (ext_dir / "iframe/panel.html").read_text(encoding="utf-8")
    for endpoint in ("/api/scan", "/api/panelize", "/api/multi-panel", "/api/smt-audit"):
        assert endpoint in panel_html
    video_md = (REPO_ROOT / "docs/VIDEO-SCRIPT.md").read_text(encoding="utf-8")
    assert "v0." in video_md
    assert "#嘉立创EDA AI生态热身赛" in video_md
