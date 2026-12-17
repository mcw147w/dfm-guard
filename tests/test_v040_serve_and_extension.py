"""v0.4.0 本地 HTTP 轻桥（dfm-guard serve）、LCEDA 伴侣扩展与 CI Windows 路径门禁测试。"""

from __future__ import annotations

import json
import re
import threading
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _http_json(url: str, method: str = "GET", payload: dict | None = None) -> tuple[int, dict]:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=10) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


def test_v040_serve_live_http_endpoints() -> None:
    from dfm_agent.server import create_server

    srv = create_server("127.0.0.1", 0)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    base = f"http://127.0.0.1:{port}"
    try:
        # 1. GET /api/health
        st, health = _http_json(f"{base}/api/health")
        assert st == 200 and health["ok"] is True
        assert health["rules_count"] == 15

        # 2. POST /api/scan (with local_contexts)
        geo = str(ROOT / "cases" / "case1_clearance" / "extracted.json")
        st, scan_res = _http_json(
            f"{base}/api/scan",
            method="POST",
            payload={"geometry_path": geo, "profile": "jlc_default", "include_local_context": True},
        )
        assert st == 200 and scan_res["ok"] is True
        assert scan_res["summary"]["fatal"] == 3
        assert len(scan_res["local_contexts"]) == 3

        # 3. POST /api/local-context
        st, ctx_res = _http_json(
            f"{base}/api/local-context",
            method="POST",
            payload={"geometry_path": geo, "radius_mm": 3.0},
        )
        assert st == 200 and ctx_res["ok"] is True
        assert ctx_res["context_count"] == 3

        # 4. POST /api/panelize
        st, pz_res = _http_json(
            f"{base}/api/panelize",
            method="POST",
            payload={"board_w": 40.0, "board_h": 30.0, "qty": 30, "cut": "vcut"},
        )
        assert st == 200 and pz_res["ok"] is True
        assert len(pz_res["plans"]) >= 1
        assert "<svg" in pz_res["plans"][0]["svg"]

        # 5. POST /api/workbench (returns offline HTML < 2MB, zero CDN)
        req = urllib.request.Request(
            f"{base}/api/workbench",
            data=json.dumps({"geometry_path": geo, "qty": 30}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            html_txt = resp.read().decode("utf-8")
            assert resp.status == 200
            assert "<!DOCTYPE html>" in html_txt
            assert len(html_txt) < 2 * 1024 * 1024
            assert not re.search(r'<script[^>]+src=["\']https?://', html_txt, re.I)
    finally:
        srv.shutdown()
        srv.server_close()
        t.join(timeout=5)


def test_v040_serve_cors_options_preflight() -> None:
    from dfm_agent.server import create_server

    srv = create_server("127.0.0.1", 0)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/scan", method="OPTIONS")
        with urllib.request.urlopen(req, timeout=5) as resp:
            assert resp.status == 204
            assert resp.headers.get("Access-Control-Allow-Origin") == "*"
    finally:
        srv.shutdown()
        srv.server_close()
        t.join(timeout=5)


def test_v040_lceda_extension_v040_manifest_and_iframe() -> None:
    ext_dir = ROOT / "extensions" / "lceda-dfm-guard"
    manifest = json.loads((ext_dir / "extension.json").read_text(encoding="utf-8"))
    pkg = json.loads((ext_dir / "package.json").read_text(encoding="utf-8"))
    index_ts = (ext_dir / "src" / "index.ts").read_text(encoding="utf-8")
    panel_html = (ext_dir / "iframe" / "panel.html").read_text(encoding="utf-8")

    assert manifest["version"] == pkg["version"]
    assert tuple(int(x) for x in manifest["version"].split(".")) >= (0, 4, 0)
    assert "openWorkbenchPanel" in index_ts
    assert "focusCoordinate" in index_ts
    assert "127.0.0.1:18765" in index_ts and "127.0.0.1:18765" in panel_html
    assert not re.search(r'<script[^>]+src=["\']https?://', panel_html, re.I)

    for menu in manifest["headerMenus"]["pcb"]:
        for item in menu["menuItems"]:
            fn = item["registerFn"]
            assert f"function {fn}(" in index_ts, f"index.ts 缺少导出函数 {fn}"


def test_v040_ci_workflow_has_windows_max_path_gate() -> None:
    ci_yml = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "MAX_PATH" in ci_yml or "120" in ci_yml
