"""探测 lceda-pro MCP 服务暴露的工具。"""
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
    try:
        raw = urllib.request.urlopen(req, timeout=20).read().decode("utf-8", "replace")
    except Exception as e:
        return {"_error": str(e)[:200]}
    # 可能是 SSE 格式
    if raw.startswith("event:") or "\ndata:" in raw:
        for line in raw.split("\n"):
            if line.startswith("data:"):
                try:
                    return json.loads(line[5:].strip())
                except Exception:
                    continue
        return {"_raw": raw[:400]}
    try:
        return json.loads(raw)
    except Exception:
        return {"_raw": raw[:400]}


print("=== 1. initialize ===")
r = rpc("initialize", {
    "protocolVersion": "2024-11-05",
    "capabilities": {},
    "clientInfo": {"name": "dfm-guard", "version": "0.2"},
})
print(json.dumps(r, ensure_ascii=False)[:600])

print("\n=== 2. tools/list ===")
r2 = rpc("tools/list", {}, rid=2)
tools = (r2.get("result") or {}).get("tools") or []
if tools:
    print(f"共 {len(tools)} 个工具：")
    for t in tools:
        name = t.get("name")
        desc = (t.get("description") or "").split("\n")[0][:90]
        print(f"  - {name}")
        if desc:
            print(f"      {desc}")
else:
    print(json.dumps(r2, ensure_ascii=False)[:800])

print("\n=== 3. resources/list ===")
r3 = rpc("resources/list", {}, rid=3)
print(json.dumps(r3, ensure_ascii=False)[:500])