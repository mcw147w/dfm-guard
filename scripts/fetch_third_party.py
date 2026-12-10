"""完整下载第三方 .eprj3 工程（含 sch/pcb/panel 全部文件）。"""
import json
import sys
import urllib.request
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

REPO = "naixi000777/eprj3-doctor"
OUT = Path("third_party/eprj3-doctor")


def api(url):
    req = urllib.request.Request(url, headers={"User-Agent": "dfm-guard"})
    return json.loads(urllib.request.urlopen(req, timeout=30).read())


tree = api(f"https://api.github.com/repos/{REPO}/git/trees/main?recursive=1")
blobs = [t for t in tree["tree"] if t["type"] == "blob"
         and t["path"].startswith("tests/fixtures/")]

dl = 0
for b in blobs:
    rel = b["path"].replace("tests/fixtures/", "")
    dst = OUT / rel.replace("/", "\\")
    dst.parent.mkdir(parents=True, exist_ok=True)
    url = f"https://raw.githubusercontent.com/{REPO}/main/{b['path']}"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "dfm-guard"})
        dst.write_bytes(urllib.request.urlopen(req, timeout=30).read())
        dl += 1
    except Exception as e:
        print(f"  FAIL {rel}: {e}")

print(f"下载完成 {dl}/{len(blobs)} 个文件")
for d in sorted(OUT.glob("*")):
    if d.is_dir():
        n = len(list(d.rglob("*")))
        print(f"  {d.name}/  {n} 个条目")
