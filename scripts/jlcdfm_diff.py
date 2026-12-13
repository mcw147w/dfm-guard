"""官方 JLCDFM 结果三向对账 CLI 脚本（WP3）。

用法：
    python scripts/jlcdfm_diff.py --geometry cases/case1_clearance/extracted.json --jlcdfm data/sample_jlcdfm_report.json --out out/jlcdfm_diff.html
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from dfm_agent.config import load_config
from dfm_agent.epcb2 import parse_epcb2, to_geometry_dict
from dfm_agent.extractor import from_dict, from_json_file
from dfm_agent.jlcdfm_diff import compare_jlcdfm, load_jlcdfm_report, write_jlcdfm_diff_html
from dfm_agent.scanner import scan


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="dfm-guard vs 官方 JLCDFM 三向对账脚本")
    parser.add_argument("--geometry", required=True, help="工程文件（.json 或 .epcb2）")
    parser.add_argument("--jlcdfm", required=True, help="官方 JLCDFM 导出报告（.csv 或 .json）")
    parser.add_argument("--out", default="out/jlcdfm_diff.html", help="三栏离线 HTML 输出路径")
    parser.add_argument("--json-out", default=None, help="可选：输出结构化 JSON 路径")
    parser.add_argument("--profile", default=None, help="内置嘉立创工艺预设")
    args = parser.parse_args(argv)

    p = Path(args.geometry)
    geo = from_dict(to_geometry_dict(parse_epcb2(p))) if p.suffix.lower() == ".epcb2" else from_json_file(p)
    cfg = load_config(profile=args.profile)
    scan_res = scan(geo, cfg=cfg)
    official_items = load_jlcdfm_report(args.jlcdfm)
    diff = compare_jlcdfm(scan_res, official_items, board_name=p.name, profile=args.profile or "jlc_default")
    html_path = write_jlcdfm_diff_html(diff, args.out)
    if args.json_out:
        jp = Path(args.json_out)
        jp.parent.mkdir(parents=True, exist_ok=True)
        jp.write_text(json.dumps(diff, ensure_ascii=False, indent=2), encoding="utf-8", newline="\n")

    s = diff["summary"]
    print(f"三向对账 HTML: {html_path}")
    print(
        f"双方共同检出: {s['both_rule_count']} 类 | "
        f"仅官方检出: {s['official_only_rule_count']} 类（范围外 {s['official_only_out_of_scope_count']}） | "
        f"仅 dfm-guard: {s['dfm_guard_only_rule_count']} 类"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
