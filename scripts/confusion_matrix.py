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
import os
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
REAL_BOARD_SOURCES = {
    "manual_senior_review",
    "official_jlcdfm",
    "official_open_source_dfm_extension",
}
OFFICIAL_SOURCE = "official_open_source_dfm_extension"

# 仓库外真实板缓存根目录（与 scripts/official_open_source_dfm.py 的 --cache-root 对齐）
CACHE_PREFIX = "@cache/"
CACHE_ROOT = Path(os.environ.get("DFM_CACHE", str(Path.home() / ".cache" / "dfm-guard-boards")))

# 官方扩展「最小线距」「焊盘/过孔到线间距」对铜距 ≤0（重叠/短路）显式跳过（edgeSpacingMil<=0 且已知网络 → continue），
# 因此 dfm-guard 报出的重叠类检出对该来源属于「官方口径无法判定」，不计入 FP，单独列示。
OFFICIAL_SKIP_OVERLAP_RULES = {"clearance_track"}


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
    skipped_rows: list[dict[str, Any]] = []
    excluded_rows: list[dict[str, Any]] = []
    discrepancies: list[dict[str, Any]] = []

    for item in entries:
        bid = str(item["id"])
        rel = str(item["path"])
        if rel.startswith(CACHE_PREFIX):
            p = CACHE_ROOT / rel[len(CACHE_PREFIX):]
            from_cache = True
        else:
            p = (ROOT / rel) if not Path(rel).is_absolute() else Path(rel)
            from_cache = False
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
            if from_cache:
                # 仓库外板缓存缺失：明确计入 skipped，绝不当作 TN 或静默丢弃
                skipped_rows.append({
                    "id": bid,
                    "path": rel,
                    "reason": "missing_cache",
                    "notes": notes,
                })
                continue
            raise FileNotFoundError(f"标注清单中的工程文件不存在: {rel}")

        geo = _load_board(p)
        prof = _resolve_profile(geo, str(item.get("profile") or "auto"))
        if prof not in cfg_cache:
            cfg_cache[prof] = load_config(profile=prof)
        rep = scan(geo, cfg_cache[prof])

        pred_fatal_rules = sorted({v.rule_id for v in rep.violations if v.severity == Severity.MORTAL})
        exp_fatal_rules = sorted({str(r) for r in expected})
        covered = [str(r) for r in (item.get("covered_fatal_rules") or [])]

        # 官方 18 项无法判定的 dfm-guard 检出：不计入 FP，单独列示
        uncovered: list[str] = []
        out_of_scope: list[str] = []
        pred_set = set(pred_fatal_rules)
        if covered:
            covered_set = set(covered)
            uncovered = sorted(pred_set - covered_set)
            pred_set &= covered_set
            fatal_measured: dict[str, list[float | None]] = {}
            for v in rep.violations:
                if v.severity == Severity.MORTAL:
                    fatal_measured.setdefault(v.rule_id, []).append(v.measured)
            for rid in sorted(pred_set):
                vals = fatal_measured.get(rid) or []
                # 官方「最小线距」「焊盘/过孔到线间距」对重叠（铜距 ≤0）显式跳过，无法判定
                if rid in OFFICIAL_SKIP_OVERLAP_RULES and vals and all(
                    m is not None and m <= 0 for m in vals
                ):
                    pred_set.discard(rid)
                    out_of_scope.append(rid)

        exp_set = set(exp_fatal_rules)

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

        if missed or extra or uncovered or out_of_scope:
            discrepancies.append({
                "id": bid,
                "path": rel,
                "profile": prof,
                "missed_fatal_rules": missed,
                "extra_fatal_rules": extra,
                "uncovered_fatal_rules": uncovered,
                "out_of_scope_fatal_rules": out_of_scope,
                "notes": notes,
            })

        labeled_rows.append({
            "id": bid,
            "path": rel,
            "profile": prof,
            "ground_truth_source": gt_src,
            "covered_fatal_rules": covered,
            "expected_fatal_rules": exp_fatal_rules,
            "predicted_fatal_rules": pred_fatal_rules,
            "uncovered_fatal_rules": uncovered,
            "out_of_scope_fatal_rules": out_of_scope,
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

    for ex in raw.get("excluded_samples") or []:
        excluded_rows.append({
            "id": str(ex.get("id")),
            "path": str(ex.get("path")),
            "status": str(ex.get("status") or "excluded"),
            "reason": str(ex.get("reason") or ""),
        })

    uncovered_rule_set = sorted({
        r for row in labeled_rows for r in row.get("uncovered_fatal_rules") or []
    })
    out_of_scope_boards = [row["id"] for row in labeled_rows if row.get("out_of_scope_fatal_rules")]

    gate_pass = (board_fn <= max_fn) and (total_rule_fn <= max_rule_fn) and (fp_rate <= max_fp_rate)
    return {
        "manifest": (
            manifest_path.resolve().relative_to(ROOT).as_posix()
            if manifest_path.resolve().is_relative_to(ROOT)
            else str(manifest_path)
        ),
        "labeled_boards": len(labeled_rows),
        "pending_label_boards": len(pending_rows),
        "skipped_boards": len(skipped_rows),
        "excluded_boards": len(excluded_rows),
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
        "evaluation_scope": {
            "cache_prefix": CACHE_PREFIX,
            "cache_env": "DFM_CACHE",
            "official_skip_overlap_rules": sorted(OFFICIAL_SKIP_OVERLAP_RULES),
            "out_of_scope_boards": out_of_scope_boards,
            "uncovered_rule_ids": uncovered_rule_set,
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
        "skipped_rows": skipped_rows,
        "excluded_rows": excluded_rows,
    }


def render_markdown(data: dict[str, Any]) -> str:
    bm = data["board_level_mortal"]
    rs = data["rule_level_summary"]
    tgt = data["acceptance_targets"]
    scope = data.get("evaluation_scope") or {}
    split = data.get("split_summary") or {}
    syn = split.get("synthetic_baseline") or {"boards": 0, "tp": 0, "fn": 0, "fp": 0, "tn": 0, "recall": 1.0, "fp_rate": 0.0}
    real = split.get("real_boards_review") or {"boards": 0, "tp": 0, "fn": 0, "fp": 0, "tn": 0, "recall": 1.0, "fp_rate": 0.0}
    lines = [
        "# 混淆矩阵评测报告（分栏：合成基线 vs 真实板官方/人工真值）",
        "",
        f"> 本文档由 `python scripts/confusion_matrix.py --manifest {data['manifest']} --write-md docs/CONFUSION_MATRIX.md` 自动生成。",
        f"> 验收红线：**板级 mortal FN ≤ `{tgt['max_mortal_fn']}`**、**规则级 mortal FN ≤ `{tgt['max_rule_mortal_fn']}`**、**板级 FP Rate < `{tgt['max_mortal_fp_rate']*100:.1f}%`**。",
        "> **真值来源分三类，逐板标注 `ground_truth_source`**：",
        "> 1. `built_in_synthetic` / `official_reference`：内置合成基线与官方 4 层参考板快照；",
        "> 2. `official_open_source_dfm_extension`：在 LCEDA Pro 无头命令空间内实跑**官方开源规则扩展**"
        "（[easyeda/eext-jlc-order-dfm-checker](https://github.com/easyeda/eext-jlc-order-dfm-checker)，Apache-2.0，commit `a384a0f`）"
        "的 18 项板级 DFM 标准，只采信其 `error` 项；原始证据见 `data/official_dfm/results/`。"
        "官方独立 JLCDFM 客户端 4.3.8 仅提供 GUI，LCEDA Pro 公共版 `pcb_Dfm.getDfmAvailability()` 实测返回 "
        "`{\"available\": false, \"reason\": \"NOT_PRIVATE\"}`，因此**如实标注来源，不冒充 official_jlcdfm**；",
        "> 3. `manual_senior_review`：资深工程师按嘉立创公开工艺规范逐条几何复核。",
        "> **计分口径**：真值只覆盖其来源声明能判定的规则子集（`covered_fatal_rules`）；范围外检出单独列示、不计 FP。"
        "官方 18 项对铜距 ≤0（重叠/短路）显式跳过，故此类检出按「官方口径无法判定」处理并单列；"
        "无法分析的样本（空文档、图元残留污染）列入 `excluded_samples`，缓存缺失的仓库外板计入 `skipped`，两者都不参与任何指标。",
        "",
        "## 〇、分栏总览（合成基线 vs 真实板官方/人工真值）",
        "",
        "| 指标 | 合成基线 / 官方参考板 | 真实板（官方开源扩展 + 人工复核） | 全量合计 |",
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
        f"| 已标注评测板数 | **{data['labeled_boards']}** |",
        f"| 待标注板数（`expected_fatal_rules: null`，不计入统计） | **{data['pending_label_boards']}** |",
        f"| 缓存缺失跳过板数（`@cache/` 仓库外板，不计入统计） | **{data.get('skipped_boards', 0)}** |",
        f"| 明确排除样本数（空文档 / 图元残留污染） | **{data.get('excluded_boards', 0)}** |",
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
        "| 板 ID | 工艺预设 | 真值来源 | 参与比对规则 | 真值致命规则 | `dfm-guard` 致命规则（原始） | 范围外检出（不计 FP） | 判定 |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for r in data["labeled_rows"]:
        exp_s = ", ".join(r["expected_fatal_rules"]) or "无"
        pred_s = ", ".join(r["predicted_fatal_rules"]) or "无"
        covered = r.get("covered_fatal_rules") or []
        cov_s = f"{len(covered)} 条" if covered else "全 13 条"
        outside = (r.get("uncovered_fatal_rules") or []) + (r.get("out_of_scope_fatal_rules") or [])
        out_s = ", ".join(outside) or "—"
        lines.append(
            f"| `{r['id']}` | `{r['profile']}` | `{r['ground_truth_source']}` | {cov_s} | {exp_s} | {pred_s} | {out_s} | **{r['verdict']}** |"
        )

    lines += ["", "## 三、口径与覆盖范围（为什么 FP 只按可判定规则计）", ""]
    lines += [
        "| 官方 18 项中的检查项 | 映射到 dfm-guard | 说明 |",
        "|---|---|---|",
        "| 最小线宽 | `trace_width` | 阈值按铜厚/层数分档，官方与 dfm-guard 同源 |",
        "| 最小线距（线对线） | `clearance_track` | 官方对铜距 ≤0（重叠）跳过，见下 |",
        "| 焊盘/过孔到线间距 | `clearance_track` | 官方该项只判焊盘/过孔 ↔ 走线；无「过孔 ↔ 焊盘」项，故 `via_to_pad` 不纳入 |",
        "| 有铜/无铜插件焊盘焊环 | `via_annular_ring` | 近似映射（dfm-guard 无插件焊环专用规则）；无铜孔环宽实测 0.000mm 视为纯 NPTH 机械孔，不计 fatal |",
        "| 丝印字符 | `silk_on_pad`（cost） | dfm-guard 判 cost，不参与 fatal 真值 |",
        "| 其余 12 项（孔径/孔距/阻焊/板边/V-CUT/阻抗等） | 无对应 | 官方产线专用项，超出 15 条内置规则范围 |",
        "",
        "- **参与 FP/FN 统计的规则**：`trace_width`、`clearance_track`、`via_annular_ring`（官方 18 项可判定的 3 条）。",
        f"- **官方对铜距 ≤0 显式跳过**：`{'`、`'.join(scope.get('official_skip_overlap_rules') or [])}` 的重叠类检出按「官方口径无法判定」处理，"
        f"涉及板：{('`' + '`、`'.join(scope['out_of_scope_boards']) + '`') if scope.get('out_of_scope_boards') else '无'}。"
        "若强行把这些重叠（短路级）检出计为 FP，板级 FP 将由 "
        f"{bm['fp']} 变为 {bm['fp'] + len(scope.get('out_of_scope_boards') or [])}，FP Rate 变为 "
        f"{(len(scope.get('out_of_scope_boards') or []) / max(1, bm['tn'])) * 100:.2f}%"
        "（两板由 TN 转 FP、TN 同步减 2；重叠铜距是真实短路，dfm-guard 报出并非误报，故不并入 FP）。",
        f"- **范围外检出规则**：`{'`、`'.join(scope.get('uncovered_rule_ids') or []) or '无'}` —— 这些 dfm-guard fatal 落在官方 18 项覆盖之外，"
        "本报告不把它们计成 FP，也不声称它们已通过官方验证；它们需要独立复核（内置 15 条规则中有 5 条在本轮官方真值里没有对照项）。",
        "",
    ]

    lines += ["## 四、差异与范围外检出归因", ""]
    if not data["discrepancies"]:
        lines.append("当前已标注样本中 **0 漏报、0 误报、0 范围外检出**。")
    else:
        lines += [
            "| 板 ID | 漏报规则 (FN) | 误报规则 (FP) | 范围外检出 | 备注/归因 |",
            "|---|---|---|---|---|",
        ]
        for d in data["discrepancies"]:
            outside = (d.get("uncovered_fatal_rules") or []) + (d.get("out_of_scope_fatal_rules") or [])
            lines.append(
                f"| `{d['id']}` | {', '.join(d['missed_fatal_rules']) or '—'} | "
                f"{', '.join(d['extra_fatal_rules']) or '—'} | {', '.join(outside) or '—'} | {d['notes']} |"
            )

    if data.get("excluded_rows") or data.get("skipped_rows"):
        lines += [
            "",
            "## 五、未纳入评测的样本（不影响任何指标）",
            "",
            "| 板 ID | 工程路径 | 状态 | 原因 |",
            "|---|---|---|---|",
        ]
        for p in data.get("excluded_rows") or []:
            lines.append(f"| `{p['id']}` | `{p['path']}` | `{p['status']}` | {p['reason']} |")
        for p in data.get("skipped_rows") or []:
            lines.append(
                f"| `{p['id']}` | `{p['path']}` | `skipped_missing` | 本地缓存缺失（`{CACHE_PREFIX}` 前缀 + `DFM_CACHE`），重新拉取后可复算 |"
            )

    lines += [
        "",
        "## 六、复现与扩充方法",
        "",
        "```bash",
        "# 仓库内 16 块（合成 6 + 仓库内真实板 10）：无需额外数据",
        f"python scripts/confusion_matrix.py --manifest {data['manifest']} --strict",
        "",
        "# 全量 47 块（另含 31 块仓库外真实板）：先把开源工程缓存到 DFM_CACHE",
        f"# 默认缓存根：{CACHE_PREFIX} -> $DFM_CACHE（缺省 ~/.cache/dfm-guard-boards）",
        f"DFM_CACHE=/path/to/dfm-guard-boards python scripts/confusion_matrix.py --manifest {data['manifest']} --strict",
        "```",
        "",
        "扩充方法：把待测板在官方开源扩展（或官方 JLCDFM 客户端导出报告）跑完后，"
        "将 `error` 项按 `scripts/official_open_source_dfm.py` 的映射规则填入 "
        "`data/jlcdfm_ground_truth_template.yaml` 的 `expected_fatal_rules`，并声明 `covered_fatal_rules`，重跑上述命令即可刷新本报告。",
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
            f"混淆矩阵（已标注 {data['labeled_boards']} 块，待标注 {data['pending_label_boards']} 块，"
            f"缓存缺失跳过 {data.get('skipped_boards', 0)} 块，明确排除 {data.get('excluded_boards', 0)} 块）: "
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
