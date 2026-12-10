"""对官方面板 rev3-4layer 走完整链路：打开 -> 找 PCB -> 提取 -> 转 Geometry -> 扫描。"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
EXE = os.environ.get("LCEDA_EXE", "lceda-pro")
ROOT = Path(__file__).resolve().parents[1]
PROJ = (ROOT / ".cowork-temp/reference"
        "/using-easyeda-cli-to-design-pcb-with-ai-main/board/rev3-4layer"
        "/prompt-badge-4layer.eprj3")


def run(args, timeout=300):
    r = subprocess.run([EXE] + args, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=timeout)
    if r.returncode != 0:
        print(f"[FAIL] {args[0]} rc={r.returncode} {r.stderr[:200]}")
        return None
    try:
        return json.loads(r.stdout)
    except Exception:
        print(f"[BAD JSON] {r.stdout[:200]}")
        return None


print(f"目标: {Path(PROJ).name}  存在={Path(PROJ).exists()}")
op = run(["open", "--path", PROJ])
if not op:
    sys.exit(1)
sid = op["value"]["sessionId"]
print(f"session: {sid}")

pcbs = run(["invoke", "--session", sid, "--code",
            "return await eda.dmt_Pcb.getAllPcbsInfo();", "--timeout", "60000"])
# 刚打开的工程可能还没加载完 PCB 索引，轮询最多 30s
for _ in range(15):
    if (pcbs or {}).get("value"):
        break
    time.sleep(2)
    pcbs = run(["invoke", "--session", sid, "--code",
                "return await eda.dmt_Pcb.getAllPcbsInfo();", "--timeout", "60000"])

for p in (pcbs or {}).get("value", []):
    print(f"  PCB: {p['name']:<16} {p['uuid']}")

# 逐个提，找最大的
best = None
for p in (pcbs or {}).get("value", []):
    rr = run(["invoke", "--session", sid, "--code-file", "scripts/extract_geometry.js",
              "--args", json.dumps({"docUuid": p["uuid"]}), "--timeout", "180000"])
    v = (rr or {}).get("value") or {}
    c = v.get("counts") or {}
    tot = sum(c.values())
    print(f"  {p['name']:<16} pads={c.get('pads',0):<6} vias={c.get('vias',0):<5} lines={c.get('lines',0)}")
    if best is None or tot > best[1]:
        best = (p["name"], tot, p["uuid"])

if best:
    print(f"\n最大板: {best[0]}  uuid={best[2]}  合计={best[1]}")
    # 完整导出
    rr = run(["invoke", "--session", sid, "--code-file", "scripts/dump_full.js",
              "--args", json.dumps({"docUuid": best[2]}), "--timeout", "240000"])
    out = Path("cases/official/extracted_raw.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps((rr or {}).get("value"), ensure_ascii=False, indent=2),
                   encoding="utf-8")
    print(f"已落盘: {out}")
