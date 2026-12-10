"""演示基线回归告警：构造一个「改坏」的板子，验证能抓出退化。"""
import copy
import json
import subprocess
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "cases/case1_clearance/extracted.json"
DEG = ROOT / "out/bl_test/degraded.json"
DEG.parent.mkdir(parents=True, exist_ok=True)

d = json.loads(SRC.read_text(encoding="utf-8"))

# 模拟「改版改坏」：
#  1) 把一个焊盘挪近另一个 -> 新增焊盘间距违例
#  2) 把一条走线收窄 -> 线宽违例加重
for p in d["pads"]:
    if p["id"] == "PAD_U1_2":
        p["y"] = p["y"] - 0.45      # 靠近 PAD_U1_1
for t in d["tracks"]:
    if t["id"] == "TRK_1":
        t["width"] = 0.05           # 从 0.25 收窄到 0.05

DEG.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
print(f"已生成退化板: {DEG.relative_to(ROOT)}")
print("改动: PAD_U1_2 下移 0.45mm（靠近 PAD_U1_1）；TRK_1 线宽 0.25 -> 0.05")
print()

env = {"PYTHONPATH": str(ROOT / "src"), "PYTHONIOENCODING": "utf-8",
       **{k: v for k, v in __import__("os").environ.items()
          if k not in ("PYTHONPATH", "PYTHONIOENCODING")}}

cmd = [sys.executable, "-m", "dfm_agent", "baseline", "diff",
       "--geometry", str(DEG),
       "--base", str(ROOT / "out/bl_test/base.json")]
r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True,
                   encoding="utf-8", errors="replace", timeout=120, env=env)
print(r.stdout)
if r.stderr:
    print("STDERR:", r.stderr[:300])
print(f"退出码: {r.returncode}  （有退化应为 1）")
