"""Evidence-aware checks for JLC's 18 PCB panel design considerations (guide 4069)."""
from __future__ import annotations

from collections import Counter
from html import escape
import math
from typing import Any

GUIDE = "https://www.jlc.com/portal/server_guide_4069.html"
VCUT = "https://www.jlc.com/portal/q7i50227.html"
YINYANG = "https://www.jlc.com/portal/server_guide_51482.html"

# Only measurements not reliably recoverable from a board envelope belong here.
_BOOL = {
    "bevel", "bevel_outward", "bevel_clear_of_rails", "has_holes_or_slots",
    "frame_closed", "usb_overhang", "usb_clear", "irregular", "wave_solder",
    "special_connector", "connector_rail_ok", "interference", "support_rail_ok",
    "large_opening", "opening_bridged", "holes_unplated", "orientation_exception",
    "vcut_eligible",
}
_MM = {
    "bevel_length_mm", "copper_to_cut_mm", "hole_to_cut_mm", "component_edge_mm",
    "tooling_diameter_mm", "mark_diameter_mm", "mark_opening_mm", "mark_edge_mm",
}
_COUNT = {"tooling_count", "top_marks", "bottom_marks"}
FACT_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "description": "Optional measured panel facts. Omit unknown values. All distances in mm.",
    "properties": {**{k: {"type": "boolean"} for k in sorted(_BOOL)},
                   **{k: {"type": "number", "minimum": 0} for k in sorted(_MM)},
                   **{k: {"type": "integer", "minimum": 0} for k in sorted(_COUNT)}},
}
LABELS = {"pass": "符合", "fail": "冲突", "advice": "建议", "review": "待核", "na": "不适用"}


def validate_facts(data: Any) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise ValueError("panel_facts 必须是 JSON 对象")
    for k, v in data.items():
        if k in _BOOL:
            valid = type(v) is bool
        elif k in _MM:
            valid = type(v) in (int, float) and 0 <= v <= 1e9 and math.isfinite(v)
        elif k in _COUNT:
            valid = type(v) is int and 0 <= v <= 1_000_000
        else:
            raise ValueError(f"panel_facts 未知字段 {k}")
        if not valid:
            raise ValueError(f"panel_facts.{k} 类型或数值无效")
    if data.get("has_holes_or_slots") is False and "hole_to_cut_mm" in data:
        raise ValueError("无安装孔或槽时不应提供 hole_to_cut_mm")
    if data.get("bevel") is False and "bevel_length_mm" in data:
        raise ValueError("无金手指斜边时不应提供 bevel_length_mm")
    return data


def audit_panel(w, h, spec, pack, dfm, facts=None, *, mirrored=False):
    """Use final dimensions. Never infer component, hole, mask or process facts from pads."""
    f = validate_facts({} if facts is None else facts)
    rows: list[dict[str, Any]] = []
    def add(title, status, detail):
        rows.append(dict(id=f"P{len(rows)+1:02}", title=title, status=status, detail=detail))

    def verdict(ok, bad="fail"):
        return "review" if ok is None else ("pass" if ok else bad)

    def conditional(condition, ok, bad="fail"):
        if condition is None:
            return "review"
        return verdict(ok, bad) if condition else "na"

    def all_known(values):
        if False in values:
            return False
        return None if None in values else True

    def measure(k, test):
        return test(f[k]) if k in f else None

    def show(k):
        return f"{f[k]:g} mm" if k in f else "未提供"

    cut = spec.cut.value
    vc, stamp = cut == "vcut", cut == "stamp"
    short, long = sorted((pack.panel_w, pack.panel_h))
    rail = spec.rail
    rotations = {r.rotated for r in pack.rows}
    grid = len({(r.count, r.board_w) for r in pack.rows}) == 1
    add("小板拼版", verdict(pack.total > 1, "advice") if min(w, h) < 30 else "na",
        f"单板短边 {min(w,h):g} mm，整拼 {pack.total} 片。短边不足 30 mm 时建议拼板。")
    eligible = f.get("vcut_eligible")
    if vc:
        pref = verdict(eligible)
    elif not dfm.vcut_safe or eligible is False:
        pref = "na"
    else:
        pref = "advice" if eligible else "review"
    add("分板选择", pref, "先核对外形和设备条件。可直线贯穿时优先考虑 V 割。")
    size_ok = 70 <= short and long <= 475
    thick = dfm.thickness_mm
    machine = all_known([size_ok, grid, None if thick is None else thick >= 0.6])
    add("V 割机台与刀路", verdict(machine) if vc else "na",
        f"实际 {pack.panel_w:g} × {pack.panel_h:g} mm，板厚 {thick if thick is not None else '待核'} mm。"
        "两边 70–475 mm，板厚至少 0.6 mm，刀路应连续贯穿。"
        + ("当前行列不齐。" if not grid else ""))
    bevel = all_known([f.get("bevel_outward"), f.get("bevel_clear_of_rails"),
                       measure("bevel_length_mm", lambda x: x >= 50)])
    status = conditional(f.get("bevel", True if "bevel_length_mm" in f else None), bevel)
    if status == "pass" and f["bevel_length_mm"] > 330:
        status = "review"
    add("金手指斜边", status, f"斜边 {show('bevel_length_mm')}。朝外、避开工艺边，常规 50–330 mm，超长需核实指定工厂。")
    gap = spec.spacing
    s = verdict(gap == 0) if vc else ("pass" if gap in (1.6, 2) else ("fail" if stamp and gap < 1.6 else "advice"))
    add("单板间隙", s, f"{cut}，间隙 {gap:g} mm。直线 V 割按零间隙，锣空常用 1.6 或 2 mm。")
    limit = 0.4 if vc else 0.2
    # An edge measurement proves a conflict for a flush cut. A stamp-hole edge
    # is not the board outline. Missing polygon copper cannot certify clearance.
    d = f.get("copper_to_cut_mm")
    m = dfm.min_edge_margin_mm
    blocked = vc and (any(c.conflict_type == "castellated_vcut" for c in dfm.conflicts)
                      or (m is not None and m < limit - 1e-9))
    clr = "fail" if blocked else verdict(None if d is None else d >= limit)
    add("切割与铜", clr if vc or stamp else "na",
        f"{'V 割中心线' if vc else '邮票孔边'}距铜须 ≥ {limit:g} mm，实测输入 {show('copper_to_cut_mm')}。"
        + (f"已解析图元最小板边距 {m:.4f} mm。" if m is not None else "未测得图元板边距。")
        + "板边距不能证明已覆盖铺铜或实际孔边。")
    holes = f.get("has_holes_or_slots", True if "hole_to_cut_mm" in f else None)
    add("安装孔与槽", conditional(holes, measure("hole_to_cut_mm", lambda x: x >= 1), "advice"),
        f"孔槽边至切割位置 {show('hole_to_cut_mm')}，建议留出至少 1 mm。")
    same = len(rotations) == 1
    add("单板方向", "na" if mirrored or f.get("orientation_exception") else verdict(same, "advice"),
        "阴阳拼采用对称翻面。" if mirrored else "常规拼板宜统一方向，特殊避让另核。")
    add("常规外形与翘曲", verdict(short <= 150 and long <= 200, "advice"),
        f"短边 {short:g} mm，长边 {long:g} mm。常规建议控制在 150 × 200 mm 内，另核板厚与器件重量。")
    add("闭合外框", verdict(f.get("frame_closed")), "检查实际机械层外框闭合和夹持刚度。")
    add("外伸 USB", conditional(f.get("usb_overhang"), f.get("usb_clear")),
        "外伸接口需核对邻板包络，必要时倒扣或增距。")
    locators = all_known([
        measure("tooling_count", lambda x: x == 4), f.get("holes_unplated"),
        measure("tooling_diameter_mm", lambda x: x == 2),
        measure("top_marks", lambda x: 2 <= x <= 4), measure("bottom_marks", lambda x: 2 <= x <= 4),
        measure("mark_diameter_mm", lambda x: x == 1), measure("mark_opening_mm", lambda x: x == 2),
        measure("mark_edge_mm", lambda x: x >= 3.85),
    ])
    rail_status = "fail" if rail < 3 else ("advice" if rail < 5 else verdict(locators, "advice"))
    add("工艺边与定位", rail_status,
        f"工艺边 {rail:g} mm，最小 3 mm，常用 5 mm。核四个 Ø2 mm 非金属孔、每面 2–4 个 Ø1 mm 光点、Ø2 mm 开窗及光点中心 3.85 mm 边距。")
    add("异形板夹持", conditional(f.get("irregular"), rail >= 3),
        "异形单板或整拼需两侧工艺边，另核支撑。")
    near = measure("component_edge_mm", lambda x: x < 3)
    add("板边元件", conditional(near, rail >= 3),
        f"元件边距 {show('component_edge_mm')}，不足 3 mm 时应加工艺边。")
    add("波峰焊", conditional(f.get("wave_solder"), measure("component_edge_mm", lambda x: x > 5)),
        f"元件边距 {show('component_edge_mm')}，波峰焊时须大于 5 mm。")
    add("特殊连接器", conditional(f.get("special_connector"), f.get("connector_rail_ok"), "advice"),
        "按连接器外伸量核实工艺边是否需加宽。")
    add("装配后干涉", conditional(f.get("interference"), f.get("support_rail_ok")),
        "有干涉时需核实中间可拆辅助边和装配空间。")
    add("大开口支撑", conditional(f.get("large_opening"), f.get("opening_bridged")),
        "核实大开口临时填充、连接方式和焊后拆除方案。")
    counts = Counter(r["status"] for r in rows)
    return {"source": GUIDE, "references": [VCUT, YINYANG], "items": rows,
            "declared": dict(f), "counts": {k: counts[k] for k in LABELS},
            "needs_review": any(counts[k] for k in ("fail", "review", "advice"))}


def require_clear(check, spec):
    """Strict review stops before writing any output, including an incomplete panel."""
    if not check or not check.guide:
        raise ValueError("没有可复核的拼板结果")
    issues = [r["id"] for r in check.guide["items"] if r["status"] not in ("pass", "na")]
    unsafe = not check.stamp_safe or (spec.cut.value == "vcut" and not check.vcut_safe)
    if issues or unsafe or check.size_issues:
        raise ValueError("严格拼板复核未通过，请先预览。" + summary(check.guide)
                         + " " + ", ".join(issues + check.size_issues))


def summary(guide):
    return "拼板 18 项 · " + " / ".join(f"{v} {guide['counts'][k]}" for k, v in LABELS.items())


def render_guide(guide):
    if not guide:
        return ""
    lines = "".join(
        f'<tr><td>{r["id"]}</td><td>{escape(r["title"])}</td>'
        f'<td><b>{LABELS[r["status"]]}</b></td><td>{escape(r["detail"])}</td></tr>'
        for r in guide["items"]
    )
    return (f'<section id="panel-guide"><h2>{summary(guide)}</h2>'
            f'<p>依据 <a href="{GUIDE}">嘉立创拼板指南</a> · '
            f'<a href="{VCUT}">V 割说明</a> · <a href="{YINYANG}">阴阳拼说明</a>。'
            '结果基于输入和推算，待核项不计通过。制造前请复核实际生产稿。</p>'
            '<table><tr><th>编号</th><th>检查项</th><th>结果</th><th>依据与操作</th></tr>'
            f'{lines}</table></section>')
