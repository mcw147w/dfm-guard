"""P2-2 面积测算与离线报价对账。只读本地回执，不访问厂商。"""
from __future__ import annotations

import argparse
import json
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

from dfm_evidence import keys, proof, read_json, require
from dfm_agent.panelize import (COST_DISCLAIMER, PanelSpec, _make_uniform_packing,
                                check_panel_dfm, default_price_per_m2, panel_cost)

# 宽、高、层数、需求片数、两种规则阵列（行、列）。只借用自制案例的外形。
SCENARIOS = ((40, 30, 2, 60, (3, 2), (4, 3)),
             (60, 45, 4, 120, (2, 2), (5, 4)),
             (50, 40, 2, 100, (2, 2), (5, 4)))
FEES = ("fabrication_fen", "shipping_fen", "tax_fen", "other_fen")
TEXT = ("board_revision", "supplier", "process", "delivery", "tax_basis")


def _positive(n):
    return type(n) is int and n > 0


def layout(width, height, layers, qty, rows, cols, thickness):
    """规则零间距 V-CUT，固定 5 mm 工艺边，不允许多生产来替代同量比较。"""
    require(all(_positive(n) for n in (layers, qty, rows, cols)) and rows * cols > 1,
            "层数、片数和阵列须为正整数，且至少两拼")
    require(all(type(n) in (int, float) and 0 < n <= 475 for n in (width, height, thickness)),
            "尺寸或板厚无效")
    spec = PanelSpec(max_w=475, max_h=475, allow_rotate=False)
    require(rows * height + 2 * spec.rail <= spec.max_h
            and cols * width + 2 * spec.rail <= spec.max_w and rows <= 10000, "阵列超限")
    packing = _make_uniform_packing(width, height, rows, cols, False, spec)
    check = check_panel_dfm(width, height, spec, packing, thickness_mm=thickness)
    require(check.vcut_safe and not check.size_issues, "尺寸或板厚不满足该 V-CUT 方案")
    cost = panel_cost(packing, width, height, qty, spec, layers=layers)
    require(cost["produced"] == qty, "实际交付片数与目标不一致")
    area = (Decimal(str(packing.panel_w)) * Decimal(str(packing.panel_h))
            * cost["panels_needed"] / 1_000_000)
    fen = area * Decimal(str(default_price_per_m2(layers))) * 100
    return {"rows": rows, "columns": cols, "panels": cost["panels_needed"],
            "panel_mm": [packing.panel_w, packing.panel_h], "utilization": packing.utilization,
            "area_m2": float(area), "estimated_fen": int(fen.quantize(1, rounding=ROUND_HALF_UP))}


def prepare(out):
    out.mkdir(parents=True, exist_ok=False)
    estimates, templates = [], []
    for w, h, layers, qty, a, b in SCENARIOS:
        pair = [layout(w, h, layers, qty, *grid, 1.6) for grid in (a, b)]
        common = dict(width_mm=w, height_mm=h, layers=layers, qty=qty, thickness_mm=1.6)
        estimates.append(dict(**common, alternatives=pair, cny_per_m2=default_price_per_m2(layers),
                              estimated_delta_fen=pair[0]["estimated_fen"] - pair[1]["estimated_fen"]))
        templates.append([dict(**common, **dict.fromkeys(TEXT + FEES), date=None,
                               rows=p["rows"], columns=p["columns"], panels=p["panels"],
                               evidence={"path": None, "sha256": None}) for p in pair])
    data = {"kind": "area_estimates_only", "limits": COST_DISCLAIMER,
            "assumptions": "零间距 V-CUT，四边各 5 mm，仅检查外形与板厚，未检查铜距。",
            "groups": estimates}
    for name, obj in [("estimates", data), ("quotes.template", {"pairs": templates})]:
        (out / f"{name}.json").write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n",
                                         encoding="utf-8")
    return data


def compare(path):
    data = read_json(path)
    keys(data, "pairs")
    require(isinstance(data["pairs"], list) and data["pairs"], "缺少报价组")
    seen, groups = set(), []
    for pair in data["pairs"]:
        require(isinstance(pair, list) and len(pair) == 2, "每组要求两个方案")
        totals = []
        for q in pair:
            keys(q, "width_mm height_mm layers qty thickness_mm date rows columns panels evidence "
                 + " ".join(TEXT + FEES))
            require(all(isinstance(q[k], str) and q[k].strip() for k in TEXT + ("date",)),
                    "缺少报价条件或日期")
            require(date.fromisoformat(q["date"]) <= date.today(), "报价日期在未来")
            require(all(type(q[k]) is int and q[k] >= 0 for k in FEES) and q["fabrication_fen"] > 0,
                    "金额须用非负整数分，制作费须为正")
            plan = layout(q["width_mm"], q["height_mm"], q["layers"], q["qty"],
                          q["rows"], q["columns"], q["thickness_mm"])
            require(_positive(q["panels"]) and plan["panels"] == q["panels"], "拼板张数不符")
            evidence = proof(path.parent, q["evidence"])
            sha = q["evidence"]["sha256"]
            require(evidence != path.resolve() and sha not in seen, "不能自证或复用同一报价凭据")
            seen.add(sha)
            totals.append(sum(q[k] for k in FEES))
        first, second = pair
        for k in TEXT + ("date", "width_mm", "height_mm", "layers", "qty", "thickness_mm"):
            require(first[k] == second[k], f"不可比的报价条件 {k}")
        require((first["rows"], first["columns"]) != (second["rows"], second["columns"]),
                "阵列相同")
        groups.append({"board_revision": first["board_revision"], "date": first["date"],
                       "qty": first["qty"], "totals_fen": totals, "delta_fen": totals[0] - totals[1],
                       "delta_pct": round(100 * (totals[0] - totals[1]) / totals[0], 2),
                       "evidence_sha256": [q["evidence"]["sha256"] for q in pair]})
    return {"kind": "submitted_quotes_pending_review", "groups": groups}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--prepare", type=Path, help="创建测算和空白对账模板")
    mode.add_argument("--quotes", type=Path, help="核对已填写的报价 JSON 与本地凭据")
    args = parser.parse_args()
    try:
        report = prepare(args.prepare) if args.prepare else compare(args.quotes)
    except (ValueError, TypeError, OSError) as exc:
        parser.error(str(exc))
    print(json.dumps(report, ensure_ascii=False, indent=2))
