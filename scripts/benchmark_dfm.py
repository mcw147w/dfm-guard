"""Offline, single-cohort DFM evaluation. See docs/P1-BENCHMARK.md."""
from __future__ import annotations

import argparse
import csv
import html
import json
import sys
import zipfile
from collections import Counter
from pathlib import Path

import yaml

SCRIPTS = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS))
try:
    if ("dfm_evidence" in sys.modules
            and Path(getattr(sys.modules["dfm_evidence"], "__file__", "") or "").resolve()
            != SCRIPTS / "dfm_evidence.py"):
        raise ValueError("foreign module: dfm_evidence")
    import dfm_evidence as evidence
    evidence.check_origins()
except ValueError as exc:
    if __name__ != "__main__":
        raise
    print(f"[INVALID] {exc}", file=sys.stderr)
    raise SystemExit(2) from exc
from dfm_agent.config import severity_for
from dfm_agent.models import Severity
from dfm_agent.rules.base import registry
from dfm_agent.scanner import scan

RULES = evidence.RULES
DECISIONS = ("TP", "FP", "FN", "TN")


def metrics(outcomes):
    counts = Counter(outcomes)
    tp, fp, fn, tn = (counts[k] for k in DECISIONS)

    def ratio(n, d):
        return n / d if d else None

    return dict(TP=tp, FP=fp, FN=fn, TN=tn, support=tp + fn, negative_support=fp + tn, evaluated=tp + fp + fn + tn,
                precision=ratio(tp, tp + fp), recall=ratio(tp, tp + fn),
                f1=ratio(2 * tp, 2 * tp + fp + fn))


def verdict(actual, predicted):
    return ("TP" if predicted else "FN") if actual else ("FP" if predicted else "TN")


def checked_hits(findings):
    """Registry errors are objectless delay records. Never turn one into a decision."""
    hits = {}
    for v in findings:
        evidence.require(v.rule_id in RULES, f"unknown prediction: {v.rule_id}")
        evidence.check_finite((v.measured, getattr(v, "limit", None), getattr(v, "location", None)))
        if v.severity == Severity.DELAY and not v.objects:
            raise ValueError(f"{v.rule_id}: {v.message}")
        hits.setdefault(v.rule_id, []).append(v)
    return hits


def compare_extension(row, hits):
    """Keep the old projection separate from the scope of the reference."""
    previous = row.pop("_receipt")
    fatal = {k for k, vs in hits.items() if any(v.severity == Severity.MORTAL for v in vs)}
    mapped = fatal & evidence.MAPPED
    track = hits.get("clearance_track", [])
    evidence.require(all(v.measured is not None for v in track), "missing clearance measurement")
    positive = [v for v in track if v.measured > 0]
    old_unjudged = []
    if track and not positive:
        mapped.discard("clearance_track")
        if row["declared_states"].get("clearance_track") == "pass":
            old_unjudged.append("clearance_track")
    row["legacy_verdict"] = verdict("fail" in row["declared_states"].values(), bool(mapped))
    row["receipt_matches"] = (
        row["legacy_verdict"] == previous["board_verdict"]
        and sorted(mapped) == sorted(previous["dfm_fatal_comparable"])
        and sorted(fatal - evidence.MAPPED) == sorted(previous["dfm_fatal_outside_official_scope"])
        and old_unjudged == previous["overlap_unjudged"]
    )
    # Positive-gap evidence cannot be satisfied by detecting only a short.
    hits["clearance_track"] = positive
    allowed = set(row["ring_pad_ids"])
    ring = hits.get("via_annular_ring", [])
    hits["via_annular_ring"] = [v for v in ring if len(v.objects) == 1 and v.objects[0] in allowed]
    row["excluded_ring_objects"] = sorted({obj for v in ring for obj in v.objects if obj not in allowed})


def outcomes(states, predictions, pending):
    result = {}
    for rid in RULES:
        state = states.get(rid, "uncovered")
        if state in ("fail", "pass"):
            result[rid] = "unknown" if rid in pending else verdict(state == "fail", rid in predictions)
        else:
            result[rid] = state
    return result


def evaluate_board(row):
    if row["source"] == "extension_18" and "overlap_pairs" not in row:
        evidence.extension_scope(row)
    geo = row.pop("_geo")
    cfg = evidence.scoring_config(row["profile"], row.get("electrical"), row.get("physics_unknown"))
    states = row["states"]
    grades = row["severities"]
    fatal = {r.id for r in registry.all() if severity_for(cfg, r.id, r.default_severity) == Severity.MORTAL}
    if geo.board.vcut_enabled:
        fatal.add("vcut_margin")
    result = scan(geo, cfg, with_fixes=False)
    if "effective_electrical" in row:
        evidence.require({k: result.config_used[k] for k in evidence.ELECTRICAL} == row["effective_electrical"],
                         "effective electrical configuration changed")
    hits = checked_hits(result.violations)
    if row["source"] == "extension_18":
        compare_extension(row, hits)
    # The registry runs exemptions but not scanner-level cross-rule deduplication.
    raw = hits.copy()
    dedup = {"soldermask_bridge", "vcut_margin"}
    individual = checked_hits(registry.run(geo, cfg, only=dedup))
    for rid in dedup:
        raw[rid] = individual.get(rid, [])

    def predictions(groups):
        return {k: ("fatal" if Severity.MORTAL in levels else "cost")
                for k, vs in groups.items()
                if (levels := {v.severity for v in vs} - {Severity.DELAY})}

    predicted = predictions(hits)
    underlying = predictions(raw)
    pending = {k for k, vs in hits.items() if vs and k not in predicted}
    row["pending"] = sorted(pending)
    row["predicted"] = sorted(predicted)
    row["predicted_severities"] = predicted
    row["raw_severities"] = underlying
    row["outcomes"] = outcomes(states, predicted, pending)
    row["raw_outcomes"] = outcomes(states, underlying, {k for k, vs in raw.items() if vs and k not in underlying})
    row["severity_mismatches"] = sorted(
        k for k, grade in grades.items() if states[k] == "fail" and grade != "unknown"
        and k in predicted and predicted[k] != grade)
    fatal_hits = {k for k, grade in predicted.items() if grade == "fatal"}
    row["outside_fatal"] = sorted(fatal_hits - states.keys())
    fatal_outcomes = {}
    for k, state in states.items():
        if state == "na":
            continue
        grade = grades.get(k, "unknown")
        if state == "fail":
            if grade == "cost":
                continue
            if grade == "unknown":
                fatal_outcomes[k] = "unknown"
                continue
        elif k not in fatal:
            continue
        fatal_outcomes[k] = ("unknown" if state == "unknown" or k in pending else
                              verdict(state == "fail", k in fatal_hits))
    row["fatal_scope"] = sorted(fatal_outcomes)
    row["fatal_outcomes"] = fatal_outcomes
    row["discrepancies"] = [
        dict(rule=k, verdict=v, raw_verdict=row["raw_outcomes"][k], fatal_verdict=fatal_outcomes.get(k),
             expected_severity=grades.get(k), locator=row["references"][k],
             findings=[dict(objects=h.objects, severity=h.severity.value, measured=h.measured, limit=h.limit)
                       for h in hits.get(k, [])])
        for k, v in row["outcomes"].items() if v in {"FP", "FN"} or k in row["severity_mismatches"]
    ]
    known = fatal_outcomes.values()
    row["board"] = ("unknown" if "unknown" in known or not fatal_outcomes else
                    verdict(any(k in ("TP", "FN") for k in known), any(k in ("TP", "FP") for k in known)))


def summarize(report):
    rows = report["rows"]
    for row in rows:
        evaluate_board(row)
    report["boards"] = metrics(row["board"] for row in rows)
    report["unjudged_boards"] = [r["id"] for r in rows if r["board"] == "unknown"]
    report["families"] = dict(sorted(Counter(r["family"] for r in rows).items()))
    report["rules"] = {k: metrics(r["outcomes"][k] for r in rows) for k in RULES}
    report["raw_rules"] = {k: metrics(r["raw_outcomes"][k] for r in rows) for k in RULES}
    report["fatal_micro"] = metrics(v for r in rows for v in r["fatal_outcomes"].values())
    report["failures"] = [dict(id=r["id"], **item) for r in rows for item in r["discrepancies"]]
    if report["mode"] == "retest":
        report["legacy_projection"] = metrics(r["legacy_verdict"] for r in rows)
        report["receipt_matches"] = all(r["receipt_matches"] for r in rows)
    report["strict_issues"] = []
    if any(r["states"].get(k) in ("pass", "fail") for r in rows for k in r["pending"]):
        report["strict_issues"].append("manual judgement required")
    if any(r["declared_states"].get(k) in ("pass", "fail") for r in rows for k in r.get("physics_unknown", {})):
        report["strict_issues"].append("incomplete electrical reference")
    if report["split"] == "blind":
        if len(rows) < 8:
            report["strict_issues"].append("fewer than 8 new boards")
        for name in ("boards", "fatal_micro"):
            for key in ("precision", "recall"):
                value = report[name][key]
                if value is None or value < 0.95:
                    report["strict_issues"].append(f"{name}.{key} undefined or below 95%")
        if report["unjudged_boards"]:
            report["strict_issues"].append("boards without fatal adjudication")
    elif report["failures"] or not report.get("receipt_matches", True):
        report["strict_issues"].append("reference mismatch")
    return report


def render(report, out):
    """Write a fresh report directory. Never overwrite an input or an earlier freeze."""
    encoded = json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)
    audit = report["mode"] == "audit"
    if audit:
        data = report["rows"]
    else:
        data = [dict(id=r["id"], family=r["family"], board=r["board"], rule=k,
                     expected=r["states"].get(k, "uncovered"), predicted=k in r["predicted"],
                     verdict=r["outcomes"][k], expected_severity=r["severities"].get(k, ""),
                     predicted_severity=r["predicted_severities"].get(k, ""),
                     fatal_verdict=r["fatal_outcomes"].get(k, ""), raw_verdict=r["raw_outcomes"][k],
                     raw_severity=r["raw_severities"].get(k, ""), locator=r["references"].get(k, ""),
                     sha256=r["sha256"], evidence_sha256=r["evidence_sha256"])
                for r in report["rows"] for k in RULES]
    out.mkdir(parents=True, exist_ok=False)
    (out / "report.json").write_text(encoded + "\n", encoding="utf-8", newline="\n")
    with (out / "rows.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=data[0].keys(), lineterminator="\n")
        writer.writeheader()
        for row in data:
            writer.writerow({k: "'" + v if isinstance(v, str) and v.lstrip().startswith(("=", "@", "+", "-"))
                             else v for k, v in row.items()})
    if not audit:
        scopes = [("boards", report["boards"]), ("fatal_micro", report["fatal_micro"]),
                  *report["rules"].items(), *(("raw/" + k, v) for k, v in report["raw_rules"].items())]
        with (out / "metrics.csv").open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.writer(stream, lineterminator="\n")
            writer.writerow(["scope", *report["boards"]])
            for name, m in scopes:
                writer.writerow([name, *("N/A" if v is None else v for v in m.values())])

    def table(headers, records):
        def cell(v):
            return "N/A" if v is None else html.escape(f"{v:.2%}" if isinstance(v, float) else str(v))
        return "<table><tr>" + "".join(f"<th>{cell(h)}</th>" for h in headers) + "</tr>" + "".join(
            "<tr>" + "".join(f"<td>{cell(v)}</td>" for v in row) + "</tr>" for row in records) + "</table>"

    title = "历史输入盘点 · 未计分" if audit else " / ".join(
        report[k] for k in ("cohort", "split", "kind", "source"))
    page = ('<!doctype html><html lang="zh"><meta charset="utf-8"><title>DFM Guard · P1</title>'
            '<style>body{font:15px system-ui;margin:3% 5%;color:#162a40}table{border-collapse:collapse;'
            'width:100%;margin-bottom:2em}th,td{padding:.46em;text-align:left;border-bottom:1px solid #ccd7da}'
            'th{background:#174957;color:white}tr:nth-child(odd){background:#f1f6f7}</style>'
            f'<h1>DFM Guard · {html.escape(title)}</h1><a href="report.json">JSON</a> · '
            '<a href="rows.csv">逐行 CSV</a>')
    if audit:
        page += "<p>两份清单有交集，禁止相加。历史候选尚未绑定原始报告。</p>"
        page += table(["集合", "记录", "类别", "家族", "状态", "权利"], (
            [r[k] for k in ("collection", "id", "kind", "family", "status", "rights")] for r in data))
    else:
        page += (f' · <a href="metrics.csv">指标 CSV</a><p>{len(report["rows"])} 板 · '
                 f'{len(report["families"])} 家族 · 仅比较已判定规则。N/A 表示分母为零。</p>')
        if report["mode"] == "retest":
            page += "<p>历史候选复证，仅适用于开源扩展。未执行独立桌面终判。</p>"
        if report["strict_issues"]:
            page += "<p>严格门禁未通过 · " + html.escape(", ".join(report["strict_issues"])) + "</p>"
        page += "<p>主指标使用去重后的可见规则。raw/ 单列去重前命中。致命指标按参考和预测的实际严重级计算。</p>"
        page += table(["范围", *report["boards"]], [[k, *v.values()] for k, v in scopes])
        page += table(["样本", "家族", "板级", "无法判定 / 不适用", "范围外致命项", "误报 / 漏报 / 严重级"], (
            [r["id"], r["family"], r["board"],
             ", ".join(k for k, v in r["outcomes"].items()
                       if v in ("unknown", "na") or r["fatal_outcomes"].get(k) == "unknown"),
             ", ".join(r["outside_fatal"]), ", ".join(d["rule"] + " " + (
                 "严重级不符" if d["rule"] in r["severity_mismatches"] else d["verdict"])
                                                        for d in r["discrepancies"])] for r in report["rows"]))
    (out / "report.html").write_text(page + "</html>\n", encoding="utf-8", newline="\n")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="mode", required=True)
    sub.add_parser("fingerprint")
    for mode in ("audit", "selftest", "retest", "prepare", "score"):
        cmd = sub.add_parser(mode)
        if mode != "prepare":
            cmd.add_argument("--out", required=True, type=Path, help="new directory")
            cmd.add_argument("--strict", action="store_true", help="nonzero for metric gate failure")
        if mode == "retest":
            cmd.add_argument("--batch", required=True, choices=("agenteda", "specguard"))
            cmd.add_argument("--evidence", required=True, type=Path)
        if mode in ("prepare", "score"):
            cmd.add_argument("--manifest", required=True, type=Path)
        if mode == "score":
            cmd.add_argument("--sha256", required=True, help="independently archived manifest digest")
    args = parser.parse_args(argv)
    try:
        if getattr(args, "out", None) and args.out.exists():
            raise ValueError("use a new output directory")
        engine = evidence.fingerprint()
        if args.mode == "fingerprint":
            print(engine)
            return 0
        ledger = evidence.inventory()
        if args.mode == "audit":
            report = ledger
        elif args.mode == "selftest":
            report = evidence.selftest(ledger)
        elif args.mode == "retest":
            report = evidence.retest(args.evidence, args.batch, ledger)
        else:
            report = evidence.reviewed(args.manifest, args.manifest.parent, ledger, getattr(args, "sha256", None))
            if args.mode == "prepare":
                print(report["manifest_sha256"])
                return 0
        report["engine_sha256"] = engine
        if args.mode != "audit":
            summarize(report)
        evidence.require(evidence.fingerprint() == engine, "engine changed during evaluation")
        render(report, args.out)
        print(json.dumps({k: report[k] for k in ("mode", "cohort", "legacy", "unique_content", "scored", "boards",
                         "fatal_micro", "strict_issues", "receipt_matches") if k in report}, ensure_ascii=False))
        return int(args.strict and bool(report.get("strict_issues")))
    except (ValueError, TypeError, KeyError, IndexError, AttributeError, OSError, ArithmeticError, RuntimeError,
            yaml.YAMLError, zipfile.BadZipFile) as exc:
        print(f"[INVALID] {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
