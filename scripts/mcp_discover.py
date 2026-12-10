"""用 MCP discover 穷举 panel/panelize 相关命令，确认有无拼板 API。"""
import json
import sys
import urllib.request

sys.stdout.reconfigure(encoding="utf-8")
URL = "http://127.0.0.1:3031/"


def rpc(method, params=None, rid=1):
    payload = {"jsonrpc": "2.0", "id": rid, "method": method}
    if params is not None:
        payload["params"] = params
    req = urllib.request.Request(
        URL, data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json",
                 "Accept": "application/json, text/event-stream"},
        method="POST",
    )
    raw = urllib.request.urlopen(req, timeout=25).read().decode("utf-8", "replace")
    if raw.startswith("event:") or "\ndata:" in raw:
        for line in raw.split("\n"):
            if line.startswith("data:"):
                try:
                    return json.loads(line[5:].strip())
                except Exception:
                    continue
    return json.loads(raw)


def call_tool(name, args, rid):
    return rpc("tools/call", {"name": name, "arguments": args}, rid)


print("=== discover: panel ===")
r = call_tool("lceda-pro.discover", {"query": "panel"}, 10)
c = (r.get("result") or {}).get("content") or []
for item in c:
    txt = item.get("text") or ""
    print(txt[:800])
    if len(txt) > 800:
        print(f"  …（共 {len(txt)} 字符）")

print("\n=== discover: panelize ===")
r = call_tool("lceda-pro.discover", {"query": "panelize"}, 11)
for item in (r.get("result") or {}).get("content") or []:
    print((item.get("text") or "")[:600])

print("\n=== discover: validate ===")
r = call_tool("lceda-pro.discover", {"query": "validate"}, 12)
for item in (r.get("result") or {}).get("content") or []:
    print((item.get("text") or "")[:600])