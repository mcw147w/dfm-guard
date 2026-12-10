import json
import subprocess
import sys
import time
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
EXE = r"D:\lceda-pro\lceda-pro.EXE"
PROJ = (r"D:\deeptutor\jlc-dfm-agent\third_party\eprj3-doctor\good-board"
        r"\project\eprj3-example.eprj3")


def run(a, t=180):
    r = subprocess.run([EXE] + a, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=t)
    try:
        return json.loads(r.stdout)
    except Exception:
        return {"_raw": r.stdout[:300]}


op = run(["open", "--path", PROJ])
sid = op.get("value", {}).get("sessionId")
print("session:", sid)

pcbs = None
for _ in range(10):
    q = run(["invoke", "--session", sid, "--code",
             "const a=await eda.dmt_Pcb.getAllPcbsInfo(); return a?a.length:null;",
             "--timeout", "60000"])
    if q.get("value"):
        pcbs = run(["invoke", "--session", sid, "--code",
                    "return await eda.dmt_Pcb.getAllPcbsInfo();", "--timeout", "60000"])
        break
    time.sleep(2)

uuid = pcbs["value"][0]["uuid"]
print("pcb:", uuid)

r = run(["invoke", "--session", sid, "--code-file", "scripts/probe_board.js",
         "--args", json.dumps({"docUuid": uuid}), "--timeout", "180000"])
print(json.dumps(r.get("value"), ensure_ascii=False, indent=1)[:1500])
