"""官方 JLCDFM / CAM 真值混淆矩阵评测脚本（mortal/fatal 级漏报与误报量化）。

以带标注的真实板 / 订单板（`expected_fatal_rules` 非 null）为真值集，统计：
  1. 板级 mortal 门禁混淆矩阵（TP / FN 漏报 / FP 误报 / TN）与误报率；
  2. 规则级 mortal 混淆矩阵（逐规则 TP / FP / FN）；
  3. 每条误报与漏报的逐板归因明细；
  4. 明确区分「已标注样本数」与「待标注样本数」，绝不把未标注板混入准确率。

用法：
    python scripts/confusion_matrix.py
    python scripts/confusion_matrix.py --manifest data/jlcdfm_ground_truth_template.yaml --write-md docs/CONFUSION_MATRIX.md
    python scripts/confusion_matrix.py --strict   # 门禁：mortal FN == 0 且 FP_rate < 5%
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from dfm_agent.config import load_config
from dfm_agent.epcb2 import parse_epcb2, to_geometry_dict
from dfm_agent.extractor import from_dict, from_json_file
from dfm_agent.models import Severity
from dfm_agent.scanner import scan


def _load_board(board_path: Path):
    if board_path.suffix.lower() == ".epcb2":
        return from_dict(to_geometry_dict(parse_epcb2(board_path)))
    return from_json_file(board_path)


def _resolve_profile(geo: Any, requested: str) -> str:
    if requested and requested != "auto":
        return requested
    raw = getattr(geo.board, "layer_stack", 2)
    layers = len(raw) if isinstance(raw, (list, tuple)) else int(raw or 2)
    if layers >= 6:
        return "jlc_6layer"
    if layers >= 4:
        return "jlc_4layer"
    return "jlc_default"


SYNTHETIC_SOURCES = {"built_in_synthetic", "official_reference", "case_expect"}
REAL_BOARD_SOURCES = {"manual_senior_review", "official_jlcdfm"}


def _summarize_subset(rows: list[dict[str, Any]]) -> dict[str, Any]:
    tp = sum(1 for r in rows if r["verdict"] == "TP")
    fn = sum(1 for r in rows if r["verdict"].startswith("FN"))
    fp = sum(1 for r in rows if r["verdict"].startswith("FP"))
    tn = sum(1 for r in rows if r["verdict"] == "TN")
    pos = tp + fn
    neg = fp + tn
    return {
        "boards": len(rows),
        "tp": tp,
        "fn": fn,
        "fp": fp,
        "tn": tn,
        "recall": round(tp / pos, 4) if pos > 0 else 1.0,
        "fp_rate": round(fp / neg, 4) if neg > 0 else 0.0,
        "sources": sorted({r["ground_truth_source"] for r in rows}),
    }


def evaluate_manifest(manifest_path: Path) -> dict[str, Any]:
    raw = yaml.safe_load(manifest_path.read_text(encoding="utf-8")) or {}
    targets = raw.get("acceptance_targets") or {}
    max_fn = int(targets.get("max_mortal_fn", 0))
    max_fp_rate = float(targets.get("max_mortal_fp_rate", 0.05))

    entries = raw.get("boards") or []
    cfg_cache: dict[str, dict[str, Any]] = {}

    board_tp = board_fn = board_fp = board_tn = 0
    rule_tp: Counter[str] = Counter()
    rule_fp: Counter[str] = Counter()
    rule_fn: Counter[str] = Counter()

    labeled_rows: list[dict[str, Any]] = []
    pending_rows: list[dict[str, Any]] = []
    discrepancies: list[dict[str, Any]] = []

    for item in entries:
        bid = str(item["id"])
        rel = str(item["path"])
        p = (ROOT / rel) if not Path(rel).is_absolute() else Path(rel)
        expected = item.get("expected_fatal_rules")
        gt_src = str(item.get("ground_truth_source") or "unknown")
        notes = str(item.get("notes") or "")

        if expected is None:
            pending_rows.append({
                "id": bid,
                "path": rel,
                "ground_truth_source": gt_src,
                "notes": notes,
            })
            continue

        if not p.exists():
            raise FileNotFoundError(f"标注清单中的工程文件不存在: {rel}")

        geo = _load_board(p)
        prof = _resolve_profile(geo, str(item.get("profile") or "auto"))
        if prof not in cfg_cache:
            cfg_cache[prof] = load_config(profile=prof)
        rep = scan(geo, cfg_cache[prof])

        pred_fatal_rules = sorted({v.rule_id for v in rep.violations if v.severity == Severity.MORTAL})
        exp_fatal_rules = sorted({str(r) for r in expected})

        exp_set = set(exp_fatal_rules)
        pred_set = set(pred_fatal_rules)

        has_exp = len(exp_set) > 0
        has_pred = len(pred_set) > 0
        if has_exp and has_pred:
            board_tp += 1
            verdict = "TP"
        elif has_exp and not has_pred:
            board_fn += 1
            verdict = "FN (漏报)"
        elif not has_exp and has_pred:
            board_fp += 1
            verdict = "FP (误报)"
        else:
            board_tn += 1
            verdict = "TN"

        matched = sorted(exp_set & pred_set)
        missed = sorted(exp_set - pred_set)
        extra = sorted(pred_set - exp_set)

        for r in matched:
            rule_tp[r] += 1
        for r in missed:
            rule_fn[r] += 1
        for r in extra:
            rule_fp[r] += 1

        if missed or extra:
            discrepancies.append({
                "id": bid,
                "path": rel,
                "profile": prof,
                "missed_fatal_rules": missed,
                "extra_fatal_rules": extra,
                "notes": notes,
            })

        labeled_rows.append({
            "id": bid,
            "path": rel,
            "profile": prof,
            "ground_truth_source": gt_src,
            "expected_fatal_rules": exp_fatal_rules,
            "predicted_fatal_rules": pred_fatal_rules,
            "verdict": verdict,
            "missed": missed,
            "extra": extra,
            "notes": notes,
        })

    neg_total = board_fp + board_tn
    fp_rate = round(board_fp / neg_total, 4) if neg_total > 0 else 0.0
    pos_total = board_tp + board_fn
    recall = round(board_tp / pos_total, 4) if pos_total > 0 else 1.0

    max_rule_fn = int(targets.get("max_rule_mortal_fn", max_fn))
    all_rules = sorted(set(rule_tp) | set(rule_fp) | set(rule_fn))
    per_rule = {
        r: {
            "tp": rule_tp[r],
            "fp": rule_fp[r],
            "fn": rule_fn[r],
            "precision": round(rule_tp[r] / (rule_tp[r] + rule_fp[r]), 4) if (rule_tp[r] + rule_fp[r]) > 0 else 1.0,
            "recall": round(rule_tp[r] / (rule_tp[r] + rule_fn[r]), 4) if (rule_tp[r] + rule_fn[r]) > 0 else 1.0,
        }
        for r in all_rules
    }
    total_rule_tp = sum(rule_tp.values())
    total_rule_fp = sum(rule_fp.values())
    total_rule_fn = sum(rule_fn.values())
    rule_precision = round(total_rule_tp / (total_rule_tp + total_rule_fp), 4) if (total_rule_tp + total_rule_fp) > 0 else 1.0
    rule_recall = round(total_rule_tp / (total_rule_tp + total_rule_fn), 4) if (total_rule_tp + total_rule_fn) > 0 else 1.0

    gate_pass = (board_fn <= max_fn) and (total_rule_fn <= max_rule_fn) and (fp_rate <= max_fp_rate)
    return {
        "manifest": str(manifest_path.relative_to(ROOT)) if manifest_path.is_relative_to(ROOT) else str(manifest_path),
        "labeled_boards": len(labeled_rows),
        "pending_label_boards": len(pending_rows),
        "board_level_mortal": {
            "tp": board_tp,
            "fn": board_fn,
            "fp": board_fp,
            "tn": board_tn,
            "recall": recall,
            "fp_rate": fp_rate,
        },
        "rule_level_summary": {
            "tp": total_rule_tp,
            "fn": total_rule_fn,
            "fp": total_rule_fp,
            "precision": rule_precision,
            "recall": rule_recall,
        },
        "acceptance_targets": {
            "max_mortal_fn": max_fn,
            "max_rule_mortal_fn": max_rule_fn,
            "max_mortal_fp_rate": max_fp_rate,
            "gate_pass": gate_pass,
        },
        "rule_level_mortal": per_rule,
        "discrepancies": discrepancies,
        "split_summary": {
            "synthetic_baseline": _summarize_subset(
                [r for r in labeled_rows if r["ground_truth_source"] in SYNTHETIC_SOURCES]
            ),
            "real_boards_review": _summarize_subset(
                [r for r in labeled_rows if r["ground_truth_source"] in REAL_BOARD_SOURCES]
            ),
        },
        "labeled_rows": labeled_rows,
        "pending_rows": pending_rows,
    }


def render_markdown(data: dict[str, Any]) -> str:
    bm = data["board_level_mortal"]
    rs = data["rule_level_summary"]
    tgt = data["acceptance_targets"]
    split = data.get("split_summary") or {}
    syn = split.get("synthetic_baseline") or {"boards": 0, "tp": 0, "fn": 0, "fp": 0, "tn": 0, "recall": 1.0, "fp_rate": 0.0}
    real = split.get("real_boards_review") or {"boards": 0, "tp": 0, "fn": 0, "fp": 0, "tn": 0, "recall": 1.0, "fp_rate": 0.0}
    lines = [
        "# 混淆矩阵评测报告（分栏：合成基线 vs 真实开源板抽检）",
        "",
        f"> 本文档由 `python scripts/confusion_matrix.py --manifest {data['manifest']} --write-md docs/CONFUSION_MATRIX.md` 自动生成。",
        f"> 验收红线：**板级 mortal FN ≤ `{tgt['max_mortal_fn']}`**、**规则级 mortal FN ≤ `{tgt['max_rule_mortal_fn']}`**、**板级 FP Rate < `{tgt['max_mortal_fp_rate']*100:.1f}%`**。",
        "> **边界与透明度声明**：本报告严格把**内置合成基线**与**真实开源 LCEDA 导出板抽检**分栏统计；真实开源板当前真值来源明确标注为 `manual_senior_review`（资深工程师按嘉立创公开工艺规范逐条几何复核），**不冒充官方 JLCDFM 客户端终判**；待官方 JLCDFM 复核样本标记为 `pending_jlcdfm_label`，**不计入**任何指标。",
        "",
        "## 〇、分栏总览（合成基线 vs 真实开源板抽检）",
        "",
        "| 指标 | 合成基线 / 官方参考板 | 真实开源板抽检（`manual_senior_review`） | 全量合计 |",
        "|---|---:|---:|---:|",
        f"| 样本板数 | **{syn['boards']}** | **{real['boards']}** | **{data['labeled_boards']}** |",
        f"| 板级 TP（真致命且拦截） | {syn['tp']} | {real['tp']} | **{bm['tp']}** |",
        f"| 板级 FN（漏放） | **{syn['fn']}** | **{real['fn']}** | **{bm['fn']}** |",
        f"| 板级 FP（好板误拦） | {syn['fp']} | {real['fp']} | **{bm['fp']}** |",
        f"| 板级 TN（好板放行） | {syn['tn']} | {real['tn']} | **{bm['tn']}** |",
        f"| 板级 Mortal Recall | {syn['recall']*100:.1f}% | {real['recall']*100:.1f}% | **{bm['recall']*100:.1f}%** |",
        f"| 板级 Mortal FP Rate | {syn['fp_rate']*100:.2f}% | {real['fp_rate']*100:.2f}% | **{bm['fp_rate']*100:.2f}%** |",
        "",
        "## 一、双口径 Mortal 混淆矩阵（板级门禁 + 规则级 P/R）",
        "",
        "### 1.1 板级门禁口径（Board-level Gate）",
        "",
        "| 指标 | 实测值 |",
        "|---|---:|",
        f"| 已标注评测板数（内置/参考基线） | **{data['labeled_boards']}** |",
        f"| 待官方 JLCDFM 标注真板数（未计入统计） | **{data['pending_label_boards']}** |",
        f"| 板级 TP（真有致命项且成功拦截） | **{bm['tp']}** |",
        f"| **板级 FN（整板漏放）** | **{bm['fn']}** |",
        f"| 板级 FP（好板误拦） | **{bm['fp']}** |",
        f"| 板级 TN（好板正确放行） | **{bm['tn']}** |",
        f"| 板级 Mortal 召回率（Recall） | **{bm['recall']*100:.1f}%** |",
        f"| 板级 Mortal 误报率（FP Rate） | **{bm['fp_rate']*100:.2f}%** |",
        "",
        "### 1.2 规则级致命口径（Rule-level Precision / Recall）",
        "",
        "| 指标 | 实测值 |",
        "|---|---:|",
        f"| 规则级 TP（逐规则命中真值致命项） | **{rs['tp']}** |",
        f"| **规则级 FN（漏检真值致命规则）** | **{rs['fn']}** |",
        f"| 规则级 FP（多报非真值致命规则） | **{rs['fp']}** |",
        f"| 规则级 Precision | **{rs['precision']*100:.1f}%** |",
        f"| 规则级 Recall | **{rs['recall']*100:.1f}%** |",
        f"| 双口径门禁验收结果 | **{'PASS' if tgt['gate_pass'] else 'FAIL'}** |",
        "",
        "| 规则 ID | Rule TP | Rule FP | Rule FN | Precision | Recall |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for rid, st in data["rule_level_mortal"].items():
        lines.append(
            f"| `{rid}` | {st['tp']} | {st['fp']} | {st['fn']} | "
            f"{st['precision']*100:.1f}% | {st['recall']*100:.1f}% |"
        )
    lines += [
        "",
        "## 二、逐板评测明细（已标注样本）",
        "",
        "| 板 ID | 工艺预设 | 真值来源 | 官方/真值致命规则 | `dfm-guard` 检出致命规则 | 判定 |",
        "|---|---|---|---|---|---|",
    ]
    for r in data["labeled_rows"]:
        exp_s = ", ".join(r["expected_fatal_rules"]) or "无"
        pred_s = ", ".join(r["predicted_fatal_rules"]) or "无"
        lines.append(
            f"| `{r['id']}` | `{r['profile']}` | `{r['ground_truth_source']}` | {exp_s} | {pred_s} | **{r['verdict']}** |"
        )

    lines += ["", "## 三、差异与误报/漏报归因", ""]
    if not data["discrepancies"]:
        lines.append("当前已标注样本中 **0 漏报、0 误报**。")
    else:
        lines += [
            "| 板 ID | 漏报规则 (FN) | 误报规则 (FP) | 备注/归因 |",
            "|---|---|---|---|",
        ]
        for d in data["discrepancies"]:
            lines.append(
                f"| `{d['id']}` | {', '.join(d['missed_fatal_rules']) or '—'} | "
                f"{', '.join(d['extra_fatal_rules']) or '—'} | {d['notes']} |"
            )

    if data["pending_rows"]:
        lines += [
            "",
            "## 四、待补充官方 JLCDFM 真值队列（扩展至 50–100 块真板）",
            "",
            "| 板 ID | 工程路径 | 状态 | 备注 |",
            "|---|---|---|---|",
        ]
        for p in data["pending_rows"]:
            lines.append(f"| `{p['id']}` | `{p['path']}` | `pending_jlcdfm_label` | {p['notes']} |")

    lines += [
        "",
        "## 五、复现与扩充方法",
        "",
        "```bash",
        f"python scripts/confusion_matrix.py --manifest {data['manifest']} --strict",
        "```",
        "",
        "将真实下单板或开源板在嘉立创官方 JLCDFM 跑完后，把致命项列表填入 `data/jlcdfm_ground_truth_template.yaml` 的 `expected_fatal_rules` 字段并重跑上述命令即可刷新混淆矩阵。",
        "",
    ]
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="dfm-guard vs JLCDFM 真值混淆矩阵评测")
    parser.add_argument(
        "--manifest",
        default=str(ROOT / "data" / "jlcdfm_ground_truth_template.yaml"),
        help="真值标注 YAML 路径",
    )
    parser.add_argument("--json", action="store_true", help="输出机器可读 JSON")
    parser.add_argument("--write-md", default=None, help="将 Markdown 报告写入指定路径")
    parser.add_argument("--strict", action="store_true", help="若不满足 FN==0 且 FP_rate<5% 则返回非零退出码")
    args = parser.parse_args()

    data = evaluate_manifest(Path(args.manifest))
    if args.write_md:
        out = Path(args.write_md)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(render_markdown(data), encoding="utf-8")

    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    else:
        bm = data["board_level_mortal"]
        rs = data["rule_level_summary"]
        print(
            f"混淆矩阵（已标注 {data['labeled_boards']} 块，待标注 {data['pending_label_boards']} 块）: "
            f"板级 TP={bm['tp']} FN={bm['fn']} FP={bm['fp']} TN={bm['tn']} (Recall={bm['recall']*100:.1f}% FP_rate={bm['fp_rate']*100:.2f}%) | "
            f"规则级 TP={rs['tp']} FN={rs['fn']} FP={rs['fp']} (P={rs['precision']*100:.1f}% R={rs['recall']*100:.1f}%)"
        )
        if args.write_md:
            print(f"Markdown 报告已写入: {args.write_md}")

    if args.strict and not data["acceptance_targets"]["gate_pass"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
