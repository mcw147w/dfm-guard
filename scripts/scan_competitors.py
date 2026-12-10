"""抓取竞品 README，提取功能清单与关键指标。"""
import json
import re
import sys
import urllib.request

sys.stdout.reconfigure(encoding="utf-8")

REPOS = [
    ("whycantiusemyname/eprj3-lens", "main"),
    ("aidileide/eprj3-eco-pilot", "main"),
    ("naixi000777/eprj3-doctor", "main"),
    ("yakiooo/eda-diff-mcp", "main"),
    ("7vLLL/eprj3diff", "main"),
]

def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": "dfm-guard"})
    return urllib.request.urlopen(req, timeout=25).read().decode("utf-8", "replace")

for repo, br in REPOS:
    print("=" * 70)
    print(f"### {repo}")
    try:
        txt = fetch(f"https://raw.githubusercontent.com/{repo}/{br}/README.md")
    except Exception as e:
        print(f"  README 获取失败: {e}")
        continue

    # 标题
    title = next((l for l in txt.split("\n") if l.startswith("# ")), "")
    print(f"  标题: {title[:80]}")

    # 规则/检查项数量线索
    for pat, label in [
        (r"(\d+)\s*条?\s*(?:检查|规则|rule)", "规则数"),
        (r"(\d+)\s*pass", "测试数"),
        (r"(?:accuracy|准确率|检出率)[：:\s]*([\d.]+%?)", "准确率"),
    ]:
        m = re.findall(pat, txt, re.I)
        if m:
            print(f"  {label}: {m[:5]}")

    # 二级标题（功能模块）
    heads = [l[3:].strip() for l in txt.split("\n") if l.startswith("## ")]
    if heads:
        print(f"  主要章节({len(heads)}):")
        for h in heads[:12]:
            print(f"    - {h[:60]}")
    print()
