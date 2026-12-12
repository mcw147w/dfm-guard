"""零依赖 stdio MCP Server 协议与工具调用测试。"""

from __future__ import annotations

import io
import json
from pathlib import Path

from dfm_agent.mcp_server import handle_request, serve_stdio

ROOT = Path(__file__).resolve().parents[1]


class TestMcpServer:
    def test_initialize_and_list_tools(self):
        init = handle_request({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
        assert init is not None
        assert init["result"]["serverInfo"]["name"] == "dfm-guard"

        listed = handle_request({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        assert listed is not None
        names = {t["name"] for t in listed["result"]["tools"]}
        assert {
            "dfm_scan",
            "dfm_rules",
            "panelize_solve",
            "panelize_multi_board",
            "panelize_generate_project",
            "panelize_merge_projects",
            "dfm_writeback_project",
            "validate_epcb2",
        } <= names

    def test_call_dfm_scan_and_multi_board(self, tmp_path):
        resp_scan = handle_request({
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {
                "name": "dfm_scan",
                "arguments": {
                    "geometry_path": str(ROOT / "cases/case1_clearance/extracted.json"),
                },
            },
        })
        assert resp_scan["result"]["isError"] is False
        scan_data = json.loads(resp_scan["result"]["content"][0]["text"])
        assert scan_data["summary"]["total"] == 4
        assert scan_data["summary"]["fatal"] == 4
        assert len(scan_data["clusters"]) >= 1

        out_html = tmp_path / "mcp_mix.html"
        resp_mix = handle_request({
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {
                "name": "panelize_multi_board",
                "arguments": {
                    "boards": [
                        {"name": "MCU", "w": 50, "h": 40, "qty": 1},
                        {"name": "Key", "w": 35, "h": 20, "qty": 2},
                    ],
                    "panel_w": 100,
                    "panel_h": 100,
                    "html_out": str(out_html),
                },
            },
        })
        assert resp_mix["result"]["isError"] is False
        mix_data = json.loads(resp_mix["result"]["content"][0]["text"])
        assert mix_data["ok"] is True
        assert mix_data["within_100x100"] is True
        assert out_html.exists()

    def test_stdio_ndjson_and_content_length_framing(self):
        # 1) NDJSON 传输
        req_line = json.dumps({"jsonrpc": "2.0", "id": 10, "method": "tools/call",
                               "params": {"name": "dfm_rules", "arguments": {}}}) + "\n"
        out_buf = io.StringIO()
        assert serve_stdio(io.StringIO(req_line), out_buf) == 0
        resp = json.loads(out_buf.getvalue().strip())
        rules_data = json.loads(resp["result"]["content"][0]["text"])
        assert rules_data["count"] == 13

        # 2) Content-Length 帧传输
        body = json.dumps({"jsonrpc": "2.0", "id": 11, "method": "ping"})
        framed = f"Content-Length: {len(body.encode('utf-8'))}\r\n\r\n{body}"
        out_buf2 = io.StringIO()
        assert serve_stdio(io.StringIO(framed), out_buf2) == 0
        raw2 = out_buf2.getvalue()
        assert raw2.startswith("Content-Length:")
        assert '"id": 11' in raw2
