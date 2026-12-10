"""用 lceda-pro format validate 校验生成的拼板文件（官方校验器）。"""
import json
import os
import subprocess
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
EXE = os.environ.get("LCEDA_EXE", "lceda-pro")
ROOT = Path(__file__).resolve().parents[1]

CASES = [
    ("原始工程（基线）",
     ROOT / ".cowork-temp/reference/using-easyeda-cli-to-design-pcb-with-ai-main"
            "/board/rev3-4layer/pcb/PCB1.epcb2"),
    ("我的拼板工程",
     ROOT / "out/panel_cli/pcb/PCB1.epcb2"),
]


def validate(path: Path):
    r = subprocess.run(
        [EXE, "format", "validate", "--file", str(path), "--max-problems", "20"],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=180,
    )
    try:
        return json.loads(r.stdout)
    except Exception:
        return {"_raw": r.stdout[:600], "_err": r.stderr[:300]}


for label, p in CASES:
    print(f"=== {label} ===")
    if not p.exists():
        print(f"  文件不存在: {p}\n")
        continue
    print(f"  {p.relative_to(ROOT)}  ({p.stat().st_size/1024:.0f} KB)")
    v = validate(p)
    if "_raw" in v:
        print(f"  原始输出: {v['_raw'][:300]}")
        print()
        continue
    val = v.get("value") or v
    ok = val.get("ok")
    print(f"  ok = {ok}")
    for k in ("errors", "warnings", "records", "documents"):
        if k in val:
            print(f"  {k} = {val[k]}")
    probs = val.get("problems") or []
    if probs:
        print(f"  前 {min(5, len(probs))} 个问题:")
        for pr in probs[:5]:
            print(f"    - {json.dumps(pr, ensure_ascii=False)[:200]}")
    print()