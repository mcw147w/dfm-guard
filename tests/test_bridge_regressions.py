"""HTTP 轻桥的坐标、拼板写回与并发日志回归。"""

import json
import threading
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from pathlib import Path

import pytest

from dfm_agent import epcb2, extractor, server
from dfm_agent.anthropic_guard import record_blocked_attempt, verify_audit_log_chain

BOARDS = Path(__file__).resolve().parents[1] / "third_party/aidileide"
RA6E2 = BOARDS / "case1-ra6e2-mcu-devboard/board/RA6E2.eprj3"


def test_active_editor_origin_wins_over_first_project_file(monkeypatch):
    def active_board(*args, **kwargs):
        return extractor.from_lceda_payload({
            "outline": {"bbox": {"minX": 1000, "minY": -700, "maxX": 2000, "maxY": -100}},
            "lines": [{"id": "e1", "layer": 1, "net": "N", "width": 2,
                       "x1": 1100, "y1": -600, "x2": 1500, "y2": -600}],
        })

    monkeypatch.setattr(extractor, "from_project", active_board)
    monkeypatch.setattr(epcb2, "parse_epcb2", lambda p: pytest.fail(f"重复读取子板 {p}"))
    for fix in (False, True):
        status, _, raw = server.handle_api_request("POST", "/api/scan", {
            "project_path": str(RA6E2), "apply_fixes": fix,
        })
        assert status == 200, raw
        data = json.loads(raw)
        violations = (data["before"] if fix else data)["violations"]
        hit = next(v for v in violations if v["rule"] == "trace_width")
        assert hit["raw_location_mil"] == pytest.approx([1100, -600], abs=0.01)


def test_offline_scan_uses_selected_board_once_and_honors_explicit_file(monkeypatch, tmp_path):
    assert extractor.load_board_size(snapshot=RA6E2.parent / "pcb/PCB3.epcb2") == (56.515, 27.051, "static")
    pcb = tmp_path / "pcb"
    pcb.mkdir()
    (pcb / "A.epcb2").touch()
    (pcb / "B.epcb2").touch()
    calls = []

    def read_board(path):
        calls.append(path.name)
        if path.name == "A.epcb2":
            return epcb2.StaticResult(board_ok=False)
        return epcb2.StaticResult(
            board_ok=True, width_mm=20, height_mm=20, x0_mm=25.4, y0_mm=-12.7,
            origin_shift_mm=[2.54, 5.08],
            tracks=[{"id": "e2", "layer": "top", "net": "N", "width": 0.05,
                     "pts": [[2.54, 2.54], [5.08, 2.54]]}],
        )

    def offline(*args, **kwargs):
        raise extractor.ExtractError("offline")

    monkeypatch.setattr(extractor, "from_project", offline)
    monkeypatch.setattr(epcb2, "parse_epcb2", read_board)
    status, _, raw = server.handle_api_request("POST", "/api/scan", {"project_path": str(tmp_path)})
    assert status == 200, raw
    assert calls == ["A.epcb2", "B.epcb2"]
    hit = next(v for v in json.loads(raw)["violations"] if v["rule"] == "trace_width")
    assert hit["raw_location_mil"] == [1000, -600]


def test_panel_project_writes_requested_grid_to_new_copy_only(tmp_path, simulated_format_pass):
    source = BOARDS / "_fixtures/breath555-clean/breath555.eprj3"
    pcb = source.parent / "pcb/pcb1.epcb2"
    original = pcb.read_bytes()
    out = tmp_path / "panel"
    args = {"project_path": str(source), "out_dir": str(out), "rows": 2, "cols": 3, "spacing": 1.6}
    for invalid in ({"rows": 0}, {"cols": 1.5}, {"rail": float("nan")}, {"project_path": str(RA6E2)}):
        assert server.handle_api_request("POST", "/api/panel-project", {**args, **invalid})[0] == 400
        assert not out.exists()
    status, _, raw = server.handle_api_request("POST", "/api/panel-project", args)
    assert status == 200, raw
    exported = json.loads(raw)
    assert Path(exported["result"]) == out / source.name
    validation = exported["validation"]
    assert exported["ok"] and validation["status"] == "passed" and validation["clean"], validation
    generated = out / "pcb/pcb1.epcb2"
    panel = epcb2.parse_epcb2(generated).panelize
    assert (panel["row"], panel["column"]) == (2, 3)
    assert panel["rowSpacing"] == pytest.approx(1.6 / 0.0254, abs=0.001)
    assert panel["horizontalStamp"]["on"]
    assert pcb.read_bytes() == original
    assert server.handle_api_request("POST", "/api/panel-project", {**args, "overwrite": True})[0] == 400


def test_bridge_cli_and_workbench_panelize_the_actual_outline(tmp_path, monkeypatch, capsys):
    from dfm_agent.__main__ import main
    from dfm_agent.workbench import build_workbench_data

    board = BOARDS / "_fixtures/breath555-clean/pcb/pcb1.epcb2"
    assert main(["panelize", "--geometry", str(board), "--auto-safe", "--qty", "30", "--json"]) == 0
    cli = json.loads(capsys.readouterr().out)
    assert cli["packing"]["total"] == 2 and cli["spec"]["cut"] == "stamp"
    monkeypatch.chdir(tmp_path)
    args = {"geometry_path": str(board.relative_to(BOARDS.parents[1]))}
    status, _, raw = server.handle_api_request("POST", "/api/panelize", args)
    assert status == 200, raw
    data = json.loads(raw)
    wb = build_workbench_data(board)
    for result in (wb, data):
        assert (result["board_w"], result["board_h"]) == pytest.approx((67.9958, 32.004))
    best = data["plans"][0]
    assert (best["cols"], best["rows"], best["cut"]) == (1, 2, "stamp")
    assert (best["panel_w"], best["panel_h"]) == (78.0, 75.61)
    assert wb["panel_plans"][0]["grid"].startswith("1×2")
    status, _, raw = server.handle_api_request("POST", "/api/workbench", args)
    assert status == 200 and board.name in raw.decode()

    four_layer = BOARDS / "case4-4layer-294part-audit/board/pcb/pcb1.epcb2"
    status, _, raw = server.handle_api_request("POST", "/api/panelize", {"geometry_path": str(four_layer)})
    assert status == 200 and json.loads(raw)["plans"]
    assert not any(plan["within_100x100"] for plan in json.loads(raw)["plans"])


def test_concurrent_audit_writers_keep_one_complete_chain(tmp_path):
    path = tmp_path / "audit.jsonl"
    start = threading.Barrier(8, timeout=10)

    def write_batch(worker):
        start.wait()
        for n in range(8):
            record_blocked_attempt("http", {"id": 8 * worker + n}, "test\u2028event", path)

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(write_batch, range(8)))
    ok, count, reason = verify_audit_log_chain(path)
    assert ok and count == 64, reason
    with path.open(encoding="utf-8") as records:
        assert sorted(json.loads(row)["details"]["id"] for row in records) == list(range(64))


def test_rejected_chunk_can_arrive_after_error_is_sent(monkeypatch):
    """客户端发完分块长度后，错误回执与剩下的数据可能正好在路上交错。"""
    monkeypatch.setattr(server, "MAX_REQUEST_BODY_BYTES", 16)
    sent = threading.Event()
    send = server._BridgeHandler._send_bytes

    def on_send(handler, status, ctype, raw):
        send(handler, status, ctype, raw)
        sent.set()

    monkeypatch.setattr(server._BridgeHandler, "_send_bytes", on_send)
    with server.create_server(port=0) as srv:
        worker = threading.Thread(target=srv.serve_forever, daemon=True)
        worker.start()
        conn = HTTPConnection(*srv.server_address, timeout=5)
        try:
            conn.putrequest("POST", "/api/scan")
            conn.putheader("Transfer-Encoding", "chunked")
            conn.endheaders()
            conn.send(b"1000\r\n")
            assert sent.wait(timeout=3)
            conn.send(b"x" * 4096 + b"\r\n0\r\n\r\n")
            response = conn.getresponse()
            assert response.status == 413 and response.will_close
            assert response.headers["X-License-Policy"]
            assert json.loads(response.read())["ok"] is False
        finally:
            conn.close()
            srv.shutdown()
            worker.join(timeout=5)


def test_policy_headers_preserve_bridge_preflight_and_post(monkeypatch):
    data = json.dumps({"geometry_path": "cases/case1_clearance/extracted.json", "note": "真板"},
                      ensure_ascii=False).encode()
    split = data.index("真".encode()) + 1  # UTF-8 字符横跨两个分块
    monkeypatch.setattr(server, "MAX_REQUEST_BODY_BYTES", len(data))
    chunked = {"Transfer-Encoding": "chunked"}
    with server.create_server(port=0) as srv:
        worker = threading.Thread(target=srv.serve_forever, daemon=True)
        worker.start()
        try:
            for method, body, extra, expected in (
                ("OPTIONS", None, {}, 204),
                ("POST", None, {}, 400),
                ("POST", data, {}, 200),
                ("POST", iter([data[:split], data[split:]]), {}, 200),
                ("POST", iter([data, b" "]), {}, 413),
                ("POST", b"X\r\n", chunked, 400),
                ("POST", b"1\r\naXX", chunked, 400),
                ("POST", b"0\r\n\r\n", {**chunked, "Content-Length": "5"}, 400),
            ):
                conn = HTTPConnection(*srv.server_address, timeout=5)
                try:
                    headers = {"Origin": "https://pro.lceda.cn", "Content-Type": "application/json"}
                    if method == "OPTIONS":
                        headers["Access-Control-Request-Method"] = "POST"
                        headers["Access-Control-Request-Headers"] = "content-type"
                    conn.request(method, "/api/scan", body=body, headers={**headers, **extra})
                    response = conn.getresponse()
                    assert response.status == expected
                    assert response.headers["Access-Control-Allow-Origin"] == "*"
                    assert "POST" in response.headers["Access-Control-Allow-Methods"]
                    assert "content-type" in response.headers["Access-Control-Allow-Headers"].lower()
                    for name in ("X-Robots-Tag", "TDM-Reservation", "X-License-Policy", "X-Provenance-Canary"):
                        assert response.headers[name]
                    raw = response.read()
                    if expected == 200:
                        assert json.loads(raw)["summary"]["fatal"] == 3
                finally:
                    conn.close()
        finally:
            srv.shutdown()
            worker.join(timeout=5)
