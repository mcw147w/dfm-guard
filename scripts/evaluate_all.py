"""批量评测：对所有第三方/官方板跑 DFM 检查，产出可复现的实测表。

诚实原则：
  - 静态模式拿不到器件焊盘（封装库不在工程文件里），这是硬限制
  - 报告里必须区分「完整提取(CLI)」和「静态提取」两种来源
  - 解析失败的板子也要列出来，不能只报成功的

用法:
  python scripts/evaluate_all.py              # 静态模式（零依赖）
  python scripts/evaluate_all.py --cli        # CLI 模式（需编辑器运行）
"""
import json
import sys
import time
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, "src")

from dfm_agent.config import load_config
from dfm_agent.epcb2 import parse_epcb2, to_geometry_dict
from dfm_agent.extractor import from_dict
from dfm_agent.scanner import scan

TP = Path("third_party")
OUT = Path("out/eval")
# 官方参考板单独放
OFFICIAL = Path(".cowork-temp/reference/using-easyeda-cli-to-design-pcb-with-ai-main/"
                "board/rev3-4layer/pcb/PCB1.epcb2")


def collect_boards():
    boards = []
    for p in TP.rglob("*.eprj3"):
        pcb_dir = p.parent / "pcb"
        if not pcb_dir.is_dir():
            continue
        epcb2 = list(pcb_dir.glob("*.epcb2"))
        if not epcb2:
            continue
        boards.append({
            "name": str(p.parent.relative_to(TP)).replace("\\", "/"),
            "epcb2": epcb2[0],
        })
    # 官方板
    if OFFICIAL.exists():
        boards.append({"name": "official/prompt-badge-4layer", "epcb2": OFFICIAL})
    return boards


def main():
    cfg = load_config()
    boards = collect_boards()
    OUT.mkdir(parents=True, exist_ok=True)

    print(f"共发现 {len(boards)} 块含 PCB 的工程\n")
    rows = []

    for i, bd in enumerate(boards, 1):
        name = bd["name"]
        try:
            res = parse_epcb2(bd["epcb2"])
        except Exception as e:
            rows.append({"board": name, "status": "parse_error",
                         "reason": str(e)[:60]})
            print(f"[{i:>2}/{len(boards)}] {name[:46]:<46} 解析失败")
            continue

        if not res.board_ok:
            rows.append({"board": name, "status": "no_outline",
                         "reason": "未找到板框"})
            print(f"[{i:>2}/{len(boards)}] {name[:46]:<46} 无板框")
            continue

        try:
            geo = from_dict(to_geometry_dict(res))
            t0 = time.perf_counter()
            sr = scan(geo, cfg=cfg)
            dt = (time.perf_counter() - t0) * 1000
        except Exception as e:
            rows.append({"board": name, "status": "scan_error",
                         "reason": str(e)[:60]})
            print(f"[{i:>2}/{len(boards)}] {name[:46]:<46} 扫描失败")
            continue

        row = {
            "board": name,
            "status": "ok",
            "board_mm": f"{res.width_mm:.1f}x{res.height_mm:.1f}",
            "pads_resolved": res.resolved_pad_count,
            "pads_declared": res.declared_pad_count,
            "pads_missing": res.unresolved_pad_count,
            "vias": len(res.vias),
            "tracks": len(res.tracks),
            "components": len(res.components),
            "violations": len(sr.violations),
            "fatal": sr.fatal_count,
            "cost": sr.cost_count,
            "ms": round(dt, 1),
            "by_rule": sr.by_rule(),
        }
        rows.append(row)
        miss = f" (缺{row['pads_missing']}pad)" if row["pads_missing"] else ""
        print(f"[{i:>2}/{len(boards)}] {name[:46]:<46} "
              f"{row['pads_resolved']:>4}pad{miss} {row['vias']:>4}via "
              f"→ {row['violations']:>3}违例 {dt:>6.0f}ms")

    ok = [r for r in rows if r.get("status") == "ok"]
    print(f"\n{'='*70}")
    print(f"成功解析 {len(ok)}/{len(rows)} 块")
    if ok:
        print(f"合计违例 {sum(r['violations'] for r in ok)} 条")
        print(f"合计焊盘 {sum(r['pads_resolved'] for r in ok)} 个（另有 "
              f"{sum(r['pads_missing'] for r in ok)} 个因封装库未加载未纳入）")
        print(f"平均耗时 {sum(r['ms'] for r in ok)/len(ok):.0f} ms")

    (OUT / "eval_report.json").write_text(
        json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")

    # Markdown
    md = [
        "# 第三方 + 官方板 批量验证报告",
        "",
        f"共 {len(rows)} 块工程，成功解析 {len(ok)} 块。",
        "",
        "> **提取方式**：静态解析 `.epcb2`（零依赖，不需要打开编辑器）。",
        "> **已知限制**：器件焊盘的几何定义在封装库中，不随工程文件走，",
        "> 因此静态模式只能拿到独立焊盘（PAD 记录），器件焊盘标注为「缺」。",
        "> 完整焊盘需用 `--project` 模式（CLI + 编辑器加载封装库）。",
        "",
        "## 成功解析的板",
        "",
        "| 工程 | 板框(mm) | 焊盘(解析/声明) | 过孔 | 走线 | 器件 | 违例 | 致命 | 耗时(ms) |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for r in ok:
        md.append(
            f"| {r['board']} | {r['board_mm']} | "
            f"{r['pads_resolved']}/{r['pads_declared']} | "
            f"{r['vias']} | {r['tracks']} | {r['components']} | "
            f"{r['violations']} | {r['fatal']} | {r['ms']} |"
        )

    bad = [r for r in rows if r.get("status") != "ok"]
    if bad:
        md += ["", "## 未能解析的板（如实列出）", "",
               "| 工程 | 原因 |", "|---|---|"]
        for r in bad:
            md.append(f"| {r['board']} | {r.get('status')}: {r.get('reason','')} |")

    (OUT / "eval_report.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print(f"\n报告: {OUT/'eval_report.md'}")


main()
