"""批量下载第三方评测板：只下 .eprj3 工程相关文件（跳过文档/图片）。

来源：
  whycantiusemyname/eprj3-lens      4 块留出板 + 缺陷变体
  aidileide/eprj3-eco-pilot         呼吸灯板（clean / buggy 两版）
  naixi000777/eprj3-doctor          5 个测试工程（已下）
  7vLLL/eprj3diff                   真实案例
"""
import json
import sys
import urllib.request
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

TARGETS = [
    ("whycantiusemyname/eprj3-lens", "benchmarks/boards/"),
    ("aidileide/eprj3-eco-pilot", "examples/"),
    ("7vLLL/eprj3diff", "examples/"),
]

# 只要工程文件，跳过 md/json 说明（answer key 单独下）
EXTS = (".eprj3", ".epcb2", ".esch2", ".epan2", ".evar", ".ecfg")
OUT = Path("third_party")

total = 0
for repo, prefix in TARGETS:
    slug = repo.split("/")[0]
    print(f"\n=== {repo} ===")
    try:
        req = urllib.request.Request(
            f"https://api.github.com/repos/{repo}/git/trees/main?recursive=1",
            headers={"User-Agent": "dfm-guard"})
        tree = json.loads(urllib.request.urlopen(req, timeout=30).read())
    except Exception as e:
        print(f"  列目录失败: {e}")
        continue

    blobs = [t for t in tree["tree"] if t["type"] == "blob"
             and t["path"].startswith(prefix)
             and t["path"].endswith(EXTS)]
    print(f"  待下载 {len(blobs)} 个工程文件")

    ok = 0
    for b in blobs:
        rel = b["path"].replace(prefix, "")
        dst = OUT / slug / rel.replace("/", "\\")
        dst.parent.mkdir(parents=True, exist_ok=True)
        url = f"https://raw.githubusercontent.com/{repo}/main/{b['path']}"
        try:
            rq = urllib.request.Request(url, headers={"User-Agent": "dfm-guard"})
            dst.write_bytes(urllib.request.urlopen(rq, timeout=60).read())
            ok += 1
        except Exception as e:
            print(f"    FAIL {rel}: {e}")
    print(f"  成功 {ok}/{len(blobs)}")
    total += ok

print(f"\n合计下载 {total} 个工程文件")
