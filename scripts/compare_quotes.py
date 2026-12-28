"""P2-2 面积测算与离线报价对账。只读本地回执，不访问厂商。"""
from __future__ import annotations

import argparse
import json
import re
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
FEES = ("fabrication_fen", "shipping_fen", "tax_fen", "other_fen", "stencil_fen")
TEXT = ("board_revision", "supplier", "process", "delivery", "tax_basis")
UNKNOWN = {"", "-", "—", "?", "n/a", "na", "none", "null", "unknown", "pending",
           "unconfirmed", "tbd", "未知", "待定", "待核", "待确认", "未确认", "未提供", "不详"}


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
        templates.append([dict(**common, **dict.fromkeys(TEXT + FEES[:-1]), date=None,
                               rows=p["rows"], columns=p["columns"], panels=p["panels"],
                               evidence={"path": None, "sha256": None}) for p in pair])
    data = {"kind": "area_estimates_only", "limits": COST_DISCLAIMER,
            "assumptions": "零间距 V-CUT，四边各 5 mm，仅检查外形与板厚，未检查铜距。",
            "groups": estimates}
    landed = [[dict(q, cut="vcut", rail_mm=5, spacing_mm=0, test_mode=None,
                    delivered_qty=q["rows"] * q["columns"] * q["panels"],
                    stencil_fen=None, surcharges_verified=False)
               for q in pair] for pair in templates]
    for name, obj in [("estimates", data), ("quotes.template", {"pairs": templates}),
                      ("quotes.landed.template", {"pairs": landed})]:
        (out / f"{name}.json").write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n",
                                         encoding="utf-8")
    return data


COMMON = ("supplier", "process", "delivery", "tax_basis", "date", "layers", "thickness_mm")
LEGACY = set(TEXT + FEES[:-1]) | set("width_mm height_mm layers qty thickness_mm date rows columns panels evidence".split())
EXTRA = set("requested_qty delivered_qty test_mode cut rail_mm spacing_mm stencil_fen surcharges_verified".split())
VERIFIED, PREQUOTE = "verified_landed_quote", "parameter_prequote_only"


def _receipt(path, q, seen):
    ref = q.get("evidence")
    if ref is None or ref == {"path": None, "sha256": None}:
        return None, False
    f = proof(path.parent, ref)
    sha = ref["sha256"]
    require(f != path.resolve() and sha not in seen, "不能自证或复用同一报价凭据")
    seen.add(sha)
    with f.open("rb") as stream:
        header = stream.read(12)
    # File type and byte identity are checkable here, contents still require review.
    return sha, header.startswith((b"%PDF-", b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff"))


def _amount(total, requested, delivered, unknown, verified):
    def unit(n):
        return int((Decimal(total) / n).quantize(1, rounding=ROUND_HALF_UP))
    return dict(requested_qty=requested, delivered_qty=delivered, surplus_pieces=delivered-requested,
                known_subtotal_fen=total, unknown_fees=unknown,
                per_requested_piece_fen=unit(requested), per_delivered_piece_fen=unit(delivered),
                claim_tier=VERIFIED if verified and not unknown else PREQUOTE)


def _order(path, q, seen, *, bundle=None):
    require(isinstance(q, dict) and set(q) <= LEGACY | EXTRA, "未知报价字段")
    legacy = set(q) == LEGACY
    require(LEGACY - {"qty", "evidence", "rows", "columns"} <= set(q), "缺少报价字段")
    require(all(isinstance(q[k], str) and q[k].strip() for k in TEXT + ("date",)),
            "缺少报价条件或日期")
    require(date.fromisoformat(q["date"]) <= date.today(), "报价日期在未来")
    test = q.get("test_mode")
    require(legacy or test in ("full", "sampling"), "必须明确 test_mode")
    qty, n = q.get("requested_qty", q.get("qty")), q["panels"]
    require(all(_positive(v) for v in (qty, q.get("qty", qty), n, q["layers"]))
            and q.get("qty", qty) == qty, "需求、层数或张数无效")
    w, h, t = q["width_mm"], q["height_mm"], q["thickness_mm"]
    require(all(type(v) in (int, float) and 0 < v <= 475 for v in (w, h, t)), "尺寸无效")
    cut = q.get("cut", "vcut")
    gap, rail = q.get("spacing_mm", 0), q.get("rail_mm", 0 if cut == "single" else 5)
    require(cut in ("single", "vcut", "stamp") and type(gap) in (int, float)
            and (0 < gap < 475 if cut == "stamp" else gap == 0)
            and type(rail) in (int, float) and rail == (0 if cut == "single" else 5),
            "分板方式、间距或工艺边无效")
    rows, cols = q.get("rows", 1), q.get("columns", 1)
    require(_positive(rows) and _positive(cols), "阵列无效")
    if bundle:
        # Already the outside dimensions of a mixed panel, not a uniform array.
        require(cut in ("vcut", "stamp") and (rows, cols) == (1, 1) and min(w, h) > 2 * rail,
                "混拼需提供含工艺边的整拼外形")
        require(qty == sum(bundle.values()), "混拼需求与各板不一致")
        delivered = n * len(bundle)
        panel = [w, h]
    elif cut == "single":
        require(rows == cols == 1 and qty == n, "单板须 1×1 且张数等于需求")
        delivered, panel = n, [w, h]
    else:
        delivered = rows * cols * n
        require(rows * cols > 1 and rows <= 10000, "至少两拼")
        panel = [round(size * k + gap * (k - 1) + 2 * rail, 6)
                 for size, k in ((w, cols), (h, rows))]
        require(max(panel) <= 475, "阵列超限")
        if cut == "vcut":
            layout(w, h, q["layers"], delivered, rows, cols, t)
    stated = q.get("delivered_qty", delivered)
    require(_positive(stated) and stated == delivered >= qty, "实际交付片数与拼板张数或需求不符")
    require(_positive(q["fabrication_fen"]) and all(
        q.get(k) is None or type(q[k]) is int and q[k] >= 0 for k in FEES), "费用须为整数分或未知")
    require(type(q.get("surcharges_verified", False)) is bool, "附加费确认字段无效")
    sha, original = _receipt(path, q, seen)
    require(not legacy or sha, "旧模板需要报价凭据")
    unknown_terms = [k for k in TEXT if q[k].strip().casefold() in UNKNOWN]
    amount = _amount(sum(q[k] for k in FEES if q.get(k) is not None), qty, delivered,
                     [k for k in FEES if q.get(k) is None],
                     original and q.get("surcharges_verified") and test is not None and not unknown_terms)
    return dict(**amount, board_revision=q["board_revision"], test_mode=test, cut=cut,
                panel_mm=panel, spacing_mm=gap, rail_mm=rail, rows=rows, columns=cols,
                panels=n, evidence_sha256=sha, unknown_terms=unknown_terms,
                receipt_recognized=original, surcharges_verified=q.get("surcharges_verified", False))


def _group(path, pair, seen):
    multi = isinstance(pair, dict)
    if multi:
        keys(pair, "mode singles merged members")
        require(pair["mode"] == "multi_bundle" and isinstance(pair["singles"], list)
                and len(pair["singles"]) >= 2, "混拼要求至少两笔独立订单")
        firsts, second = pair["singles"], pair["merged"]
    else:
        require(isinstance(pair, list) and len(pair) == 2, "每组要求两个方案")
        firsts, second = pair[:1], pair[1]
    parts = [_order(path, q, seen) for q in firsts]
    first = firsts[0]
    bundle = None
    if multi:
        bundle = {p["board_revision"]: p["requested_qty"] for p in parts}
        require(len(bundle) == len(parts) and len(set(bundle.values())) == 1
                and all(p["cut"] == "single" for p in parts)
                and isinstance(pair["members"], list)
                and sorted(bundle) == sorted(pair["members"]), "混拼每套须含各独立版次各一片且套数一致")
        a = _amount(sum(p["known_subtotal_fen"] for p in parts), sum(bundle.values()),
                    sum(p["delivered_qty"] for p in parts),
                    sorted({key for p in parts for key in p["unknown_fees"]}),
                    all(p["claim_tier"] == VERIFIED for p in parts))
        a["orders"] = parts
    else:
        a = parts[0]
    b = _order(path, second, seen, bundle=bundle)
    require((not multi or b["test_mode"] is not None) and all(p["test_mode"] == b["test_mode"] for p in parts), "test_mode 不同，测试口径不可比")
    for k in COMMON + (() if multi else ("width_mm", "height_mm", "board_revision")):
        require(all(q[k] == second[k] for q in firsts), f"不可比的报价条件 {k}")
    require(a["requested_qty"] == b["requested_qty"], "需求片数不一致")
    require(multi or any(a[k] != b[k] for k in ("rows", "columns", "cut", "spacing_mm")), "阵列相同")
    totals = [p["known_subtotal_fen"] for p in (a, b)]
    same_qty = a["delivered_qty"] == b["delivered_qty"]
    orders = parts + [b]
    missing_terms = sorted({k for p in orders for k in p["unknown_terms"]})
    tier = VERIFIED if same_qty and a["claim_tier"] == b["claim_tier"] == VERIFIED else PREQUOTE
    result = dict(mode="multi_bundle" if multi else "pair", board_revision=b["board_revision"],
                  date=first["date"], qty=a["requested_qty"], test_mode=b["test_mode"],
                  same_delivery_qty=same_qty,
                  alternatives=[a, b], known_delta_fen=totals[0] - totals[1], claim_tier=tier,
                  evidence_sha256=[p["evidence_sha256"] for p in orders], limits=[])
    if multi:
        result.update(members=sorted(bundle), requested_sets=next(iter(bundle.values())),
                      delivered_sets=b["panels"])
    if any(p["unknown_fees"] for p in orders):
        result["limits"].append("仅比较已知小计，未知费用未计入。")
    if missing_terms:
        result["limits"].append("以下报价条件未确认，不能认定同条件到手价：" + "、".join(missing_terms))
    if not all(p["receipt_recognized"] for p in orders):
        result["limits"].append("缺少独立的 PDF、PNG 或 JPEG 原始凭据。")
    if not all(p["surcharges_verified"] for p in orders):
        result["limits"].append("未全部确认工艺附加费。")
    if not same_qty:
        result["limits"].append("交付量不同，已知小计之差不能当作等量节省，单价按需求和实际交付分别折算。")
    if b["test_mode"] is None:
        result["limits"].append("旧模板未声明测试口径，仅保留历史小计。")
    if tier == VERIFIED or (same_qty and not missing_terms and set(first) == set(second) == LEGACY
                            and all(p["unknown_fees"] == ["stencil_fen"] for p in (a, b))):
        result.update(totals_fen=totals, delta_fen=totals[0] - totals[1],
                      delta_pct=round(100 * (totals[0] - totals[1]) / totals[0], 2))
    return result


def compare(path):
    data = read_json(path)
    keys(data, "pairs")
    require(isinstance(data["pairs"], list) and data["pairs"], "缺少报价组")
    seen = set()
    return {"kind": "submitted_quotes_pending_review",
            "review": "程序只核对字段、文件头和摘要。凭据的金额、订单条件与真实性仍需人工核对。",
            "groups": [_group(path, pair, seen) for pair in data["pairs"]]}


def observations(path):
    """Read case C's cm-based DOM transcription. Never infer missing charges."""
    data = read_json(path)
    require(data["kind"] == "official_online_parameter_prequote_transcription"
            and data["currency"] == "CNY", "不支持的计价来源")
    orders = {}
    shapes = {"single": ("3.708", "2.845"), "vcut": ("8.417", "9.534"), "stamp": ("8.617", "9.934")}
    for row in data["records"]:
        m = re.fullmatch(r"Q(30|100|150)-(single|Vcut|stamp)(?:-(sampling|full))?", row["id"])
        require(m and (m[3] or "full") == row["test"], "记录与测试方式不一致")
        qty, cut = int(m[1]), m[2].lower()
        key = qty, cut, row["test"]
        require(key not in orders and (row["width_cm"], row["height_cm"]) == shapes[cut],
                "重复记录或外形与 C 板录入值不符")
        orders[key] = dict(board_revision="C", supplier=data["source"], process=data["process"],
                           date=data["date"], delivery="unconfirmed", tax_basis="unconfirmed",
                           layers=2, thickness_mm=1.6, width_mm=37.08, height_mm=28.45, qty=qty,
                           rows=1 if cut == "single" else 3, columns=1 if cut == "single" else 2,
                           cut=cut, spacing_mm=2 if cut == "stamp" else 0, panels=row["quantity"],
                           test_mode=row["test"], fabrication_fen=row["total_fen"],
                           shipping_fen=row["shipping_fen"], tax_fen=row["tax_fen"], other_fen=None)
    groups, rejected = [], []
    for qty in (30, 100, 150):
        for cut in ("vcut", "stamp"):
            alt = orders[qty, cut, "full"]
            g = _group(path, [orders[qty, "single", "full"], alt], set())
            # Use the actual rounded calculator dimensions, not recomputed estimates.
            g["alternatives"][1]["panel_mm"] = [float(Decimal(x) * 10) for x in shapes[cut]]
            groups.append(g)
            if (qty, "single", "sampling") in orders:
                try:
                    _group(path, [orders[qty, "single", "sampling"], alt], set())
                except ValueError as exc:
                    if "test_mode" not in str(exc):
                        raise
                    rejected.append(dict(qty=qty, cut=cut, reason=str(exc)))
                else:
                    raise ValueError("未拦截抽测与全测混比")
    return dict(kind=data["kind"], groups=groups, rejected=rejected, limits=data["limits"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--prepare", type=Path, help="创建测算和空白对账模板")
    mode.add_argument("--quotes", type=Path, help="核对已填写的报价 JSON 与本地凭据")
    mode.add_argument("--observations", type=Path, help="只读核对真板 C 官网参数抄录")
    args = parser.parse_args()
    try:
        report = (observations(args.observations) if args.observations else
                  prepare(args.prepare) if args.prepare else compare(args.quotes))
    except (ValueError, TypeError, KeyError, OSError) as exc:
        parser.error(str(exc))
    print(json.dumps(report, ensure_ascii=False, indent=2))
