"""官方 JLCDFM 检查结果导入与 3-way 差分对账模块。

支持导入官方 JLCDFM（或人工按 JLCDFM 导出的 CSV / JSON 报告），
与 dfm-guard 扫描结果按规范化规则类别做三向差分：
  - both（双方共同检出）
  - official_only（仅官方 JLCDFM 检出 — 标明是否超出 13 条工艺几何规则范围）
  - dfm_guard_only（仅 dfm-guard 检出 — 需复核是否为阈值更严或误报）

可输出结构化 JSON 与零外部依赖的离线三栏 HTML 对账报告。
"""

from __future__ import annotations

import csv
import html
import json
from pathlib import Path
from typing import Any

from .models import ScanResult, Severity

# 官方 JLCDFM 常见检查项名称（中/英）到 dfm-guard 13 条工艺几何规则 ID 的映射
JLCDFM_RULE_ALIASES: dict[str, str] = {
    # 线距 / 铜距
    "clearance_track": "clearance_track",
    "trace_spacing": "clearance_track",
    "track_spacing": "clearance_track",
    "min_trace_spacing": "clearance_track",
    "line_spacing": "clearance_track",
    "线距": "clearance_track",
    "最小线距": "clearance_track",
    "导线间距": "clearance_track",
    # 线宽
    "trace_width": "trace_width",
    "trace_width": "trace_width",
    "track_width": "trace_width",
    "line_width": "trace_width",
    "线宽": "trace_width",
    "最小线宽": "trace_width",
    # 焊盘间距
    "clearance_pad_pad": "clearance_pad_pad",
    "pad_spacing": "clearance_pad_pad",
    "pad_to_pad": "clearance_pad_pad",
    "焊盘间距": "clearance_pad_pad",
    # 过孔间距
    "clearance_via_via": "clearance_via_via",
    "via_spacing": "clearance_via_via",
    "via_to_via": "clearance_via_via",
    "hole_to_hole": "clearance_via_via",
    "过孔间距": "clearance_via_via",
    "孔间距": "clearance_via_via",
    # 孔到铜
    "drill_to_copper": "drill_to_copper",
    "hole_to_copper": "drill_to_copper",
    "drill_to_track": "drill_to_copper",
    "孔到铜": "drill_to_copper",
    "孔到线": "drill_to_copper",
    # 钻孔孔径
    "min_drill": "min_drill",
    "min_hole": "min_drill",
    "hole_size": "min_drill",
    "最小孔径": "min_drill",
    "钻孔孔径": "min_drill",
    # 焊环
    "annular_ring": "annular_ring",
    "pad_annular_ring": "annular_ring",
    "pth_annular_ring": "annular_ring",
    "焊环": "annular_ring",
    "焊盘焊环": "annular_ring",
    "via_annular_ring": "via_annular_ring",
    "过孔焊环": "via_annular_ring",
    # 阻焊桥
    "soldermask_bridge": "soldermask_bridge",
    "solder_mask_bridge": "soldermask_bridge",
    "mask_bridge": "soldermask_bridge",
    "阻焊桥": "soldermask_bridge",
    # 丝印
    "silk_over_pad": "silk_over_pad",
    "silkscreen_over_pad": "silk_over_pad",
    "丝印上焊盘": "silk_over_pad",
    "丝印盖焊盘": "silk_over_pad",
    "silk_width": "silk_width",
    "silkscreen_width": "silk_width",
    "丝印线宽": "silk_width",
    "丝印字符": "silk_width",
    # 板边 & V-CUT
    "board_edge_margin": "board_edge_margin",
    "edge_clearance": "board_edge_margin",
    "copper_to_edge": "board_edge_margin",
    "铜到板边": "board_edge_margin",
    "板边距": "board_edge_margin",
    "vcut_margin": "vcut_margin",
    "v_cut_margin": "vcut_margin",
    "vcut_clearance": "vcut_margin",
    "v-cut边距": "vcut_margin",
}

BUILTIN_RULE_IDS: set[str] = {
    "clearance_pad_pad",
    "via_to_pad",
    "drill_to_copper",
    "clearance_via_via",
    "via_annular_ring",
    "clearance_track",
    "soldermask_bridge",
    "paste_aperture",
    "silk_on_pad",
    "trace_width",
    "board_edge_margin",
    "panel_spacing",
    "vcut_margin",
}


def normalize_jlcdfm_rule(raw_rule: str) -> tuple[str, bool]:
    """将官方 JLCDFM 规则名规范化为 dfm-guard 规则 ID。

    返回 (normalized_id, in_builtin_scope)。
    """
    key = (raw_rule or "").strip().lower().replace(" ", "_").replace("-", "_")
    if key in JLCDFM_RULE_ALIASES:
        mapped = JLCDFM_RULE_ALIASES[key]
        return mapped, (mapped in BUILTIN_RULE_IDS)
    raw_clean = (raw_rule or "").strip()
    if raw_clean in JLCDFM_RULE_ALIASES:
        mapped = JLCDFM_RULE_ALIASES[raw_clean]
        return mapped, (mapped in BUILTIN_RULE_IDS)
    return f"jlcdfm:{raw_clean or 'unknown'}", False


def _norm_severity(raw: str | None) -> str:
    s = (raw or "warning").strip().lower()
    if s in {"fatal", "mortal", "error", "critical", "红", "致命", "阻断"}:
        return "fatal"
    if s in {"cost", "warn", "warning", "黄", "加价", "告警"}:
        return "cost"
    return "delay"


def load_jlcdfm_report(path: str | Path) -> list[dict[str, Any]]:
    """加载官方 JLCDFM 导出的 JSON 或 CSV 报告。"""
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"JLCDFM 报告文件不存在: {p}")

    suffix = p.suffix.lower()
    raw_items: list[dict[str, Any]] = []
    if suffix == ".json":
        payload = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(payload, list):
            raw_items = [x for x in payload if isinstance(x, dict)]
        elif isinstance(payload, dict):
            for k in ("items", "violations", "issues", "results", "findings"):
                if isinstance(payload.get(k), list):
                    raw_items = [x for x in payload[k] if isinstance(x, dict)]
                    break
    elif suffix == ".csv":
        with p.open("r", encoding="utf-8-sig", newline="") as fp:
            reader = csv.DictReader(fp)
            for row in reader:
                if row:
                    raw_items.append(dict(row))
    else:
        raise ValueError(f"不支持的 JLCDFM 报告格式: {suffix}（仅支持 .json / .csv）")

    normalized: list[dict[str, Any]] = []
    for idx, item in enumerate(raw_items):
        raw_rule = str(
            item.get("rule_id")
            or item.get("rule")
            or item.get("category")
            or item.get("jlc_rule")
            or item.get("check_item")
            or ""
        ).strip()
        norm_id, in_scope = normalize_jlcdfm_rule(raw_rule)
        raw_objs = item.get("objects") or item.get("refs") or item.get("ref") or item.get("location") or ""
        if isinstance(raw_objs, list):
            objs = [str(x).strip() for x in raw_objs if str(x).strip()]
        else:
            objs = [x.strip() for x in str(raw_objs).replace(";", ",").split(",") if x.strip()]
        normalized.append(
            {
                "index": idx + 1,
                "raw_rule": raw_rule or "unknown",
                "rule_id": norm_id,
                "in_builtin_scope": in_scope,
                "severity": _norm_severity(str(item.get("severity") or item.get("level") or "")),
                "measured": item.get("measured") or item.get("actual") or "",
                "limit": item.get("limit") or item.get("spec") or "",
                "objects": objs,
                "message": str(item.get("message") or item.get("description") or item.get("detail") or "").strip(),
            }
        )
    return normalized


def compare_jlcdfm(
    scan_result: ScanResult,
    official_items: list[dict[str, Any]],
    *,
    board_name: str = "",
    profile: str = "",
) -> dict[str, Any]:
    """将 dfm-guard 扫描结果与官方 JLCDFM 报告做三向差分。"""
    dg_by_rule: dict[str, list[dict[str, Any]]] = {}
    for v in scan_result.violations:
        dg_by_rule.setdefault(v.rule_id, []).append(
            {
                "rule_id": v.rule_id,
                "severity": v.severity.value,
                "measured": round(v.measured, 4) if v.measured is not None else None,
                "limit": round(v.limit, 4) if v.limit is not None else None,
                "objects": list(v.objects),
                "message": v.message,
                "basis": v.basis,
            }
        )

    off_by_rule: dict[str, list[dict[str, Any]]] = {}
    for item in official_items:
        off_by_rule.setdefault(item["rule_id"], []).append(item)

    dg_rules = set(dg_by_rule)
    off_rules = set(off_by_rule)

    both_rules = sorted(dg_rules & off_rules)
    official_only_rules = sorted(off_rules - dg_rules)
    dfm_guard_only_rules = sorted(dg_rules - off_rules)

    both = [
        {
            "rule_id": rid,
            "dfm_guard_count": len(dg_by_rule[rid]),
            "official_count": len(off_by_rule[rid]),
            "dfm_guard_items": dg_by_rule[rid],
            "official_items": off_by_rule[rid],
        }
        for rid in both_rules
    ]
    official_only = [
        {
            "rule_id": rid,
            "in_builtin_scope": rid in BUILTIN_RULE_IDS,
            "reason": (
                "属于 13 条工艺几何规则范围但 dfm-guard 未报（需排查漏报或阈值差异）"
                if rid in BUILTIN_RULE_IDS
                else "超出 dfm-guard 13 条工艺几何规则范围（官方 JLCDFM 扩展产线项，可通过 --rules-dir 自定义扩展）"
            ),
            "official_count": len(off_by_rule[rid]),
            "official_items": off_by_rule[rid],
        }
        for rid in official_only_rules
    ]
    dfm_guard_only = [
        {
            "rule_id": rid,
            "dfm_guard_count": len(dg_by_rule[rid]),
            "reason": "仅 dfm-guard 报出（可能为本地更严预设、cost/delay 提示项或潜在误报，建议人工复核）",
            "dfm_guard_items": dg_by_rule[rid],
        }
        for rid in dfm_guard_only_rules
    ]

    in_scope_official = [x for x in official_only if x["in_builtin_scope"]]
    out_scope_official = [x for x in official_only if not x["in_builtin_scope"]]

    return {
        "board_name": board_name,
        "profile": profile,
        "summary": {
            "dfm_guard_total_violations": len(scan_result.violations),
            "dfm_guard_fatal": sum(1 for v in scan_result.violations if v.severity == Severity.MORTAL),
            "official_total_items": len(official_items),
            "both_rule_count": len(both),
            "official_only_rule_count": len(official_only),
            "official_only_in_scope_count": len(in_scope_official),
            "official_only_out_of_scope_count": len(out_scope_official),
            "dfm_guard_only_rule_count": len(dfm_guard_only),
        },
        "both": both,
        "official_only": official_only,
        "dfm_guard_only": dfm_guard_only,
    }


def render_jlcdfm_diff_html(diff: dict[str, Any]) -> str:
    """渲染零外部依赖、单文件离线的三栏 JLCDFM 对账 HTML 报告。"""
    s = diff["summary"]
    board = html.escape(diff.get("board_name") or "未命名工程")
    prof = html.escape(diff.get("profile") or "jlc_default")

    def _badge(sev: str) -> str:
        cls = "sev-fatal" if sev == "fatal" else ("sev-cost" if sev == "cost" else "sev-delay")
        return f'<span class="badge {cls}">{html.escape(sev.upper())}</span>'

    def _render_both() -> str:
        if not diff["both"]:
            return '<div class="empty">无共同命中的规则类别。</div>'
        cards = []
        for entry in diff["both"]:
            rid = html.escape(entry["rule_id"])
            dg_samples = "".join(
                f"<li>{_badge(x['severity'])} {html.escape(x['message'])}</li>"
                for x in entry["dfm_guard_items"][:5]
            )
            off_samples = "".join(
                f"<li>{_badge(x['severity'])} [{html.escape(x['raw_rule'])}] {html.escape(x['message'] or ', '.join(x['objects']))}</li>"
                for x in entry["official_items"][:5]
            )
            cards.append(
                f"""<div class="card card-both">
                  <div class="card-head"><strong>{rid}</strong>
                    <span class="meta">dfm-guard {entry['dfm_guard_count']} 条 / 官方 {entry['official_count']} 条</span>
                  </div>
                  <div class="sub">dfm-guard：<ul>{dg_samples}</ul></div>
                  <div class="sub">官方 JLCDFM：<ul>{off_samples}</ul></div>
                </div>"""
            )
        return "\n".join(cards)

    def _render_official_only() -> str:
        if not diff["official_only"]:
            return '<div class="empty">无仅官方 JLCDFM 检出项。</div>'
        cards = []
        for entry in diff["official_only"]:
            rid = html.escape(entry["rule_id"])
            scope_tag = (
                '<span class="badge sev-fatal">13条工艺几何范围内·需查漏报</span>'
                if entry["in_builtin_scope"]
                else '<span class="badge sev-delay">13条工艺几何范围外·产线扩展项</span>'
            )
            samples = "".join(
                f"<li>{_badge(x['severity'])} [{html.escape(x['raw_rule'])}] {html.escape(x['message'] or ', '.join(x['objects']))}</li>"
                for x in entry["official_items"][:5]
            )
            cards.append(
                f"""<div class="card card-off">
                  <div class="card-head"><strong>{rid}</strong> {scope_tag}</div>
                  <div class="reason">{html.escape(entry['reason'])}</div>
                  <ul>{samples}</ul>
                </div>"""
            )
        return "\n".join(cards)

    def _render_dg_only() -> str:
        if not diff["dfm_guard_only"]:
            return '<div class="empty">无仅 dfm-guard 检出项。</div>'
        cards = []
        for entry in diff["dfm_guard_only"]:
            rid = html.escape(entry["rule_id"])
            samples = "".join(
                f"<li>{_badge(x['severity'])} {html.escape(x['message'])}</li>"
                for x in entry["dfm_guard_items"][:5]
            )
            cards.append(
                f"""<div class="card card-dg">
                  <div class="card-head"><strong>{rid}</strong>
                    <span class="meta">{entry['dfm_guard_count']} 条</span>
                  </div>
                  <div class="reason">{html.escape(entry['reason'])}</div>
                  <ul>{samples}</ul>
                </div>"""
            )
        return "\n".join(cards)

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>dfm-guard vs 官方 JLCDFM 三向对账报告</title>
<style>
  :root {{ --bg:#0f172a; --panel:#1e293b; --border:#334155; --text:#e2e8f0; --muted:#94a3b8;
           --green:#10b981; --amber:#f59e0b; --red:#ef4444; --blue:#38bdf8; }}
  * {{ box-sizing:border-box; }}
  body {{ margin:0; font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;
          background:var(--bg); color:var(--text); line-height:1.5; }}
  header {{ padding:20px 24px; border-bottom:1px solid var(--border); background:#0b1220; }}
  header h1 {{ margin:0 0 6px; font-size:20px; }}
  header p {{ margin:0; color:var(--muted); font-size:13px; }}
  .kpi-row {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(160px,1fr)); gap:12px; padding:16px 24px; }}
  .kpi {{ background:var(--panel); border:1px solid var(--border); border-radius:10px; padding:12px 14px; }}
  .kpi .v {{ font-size:24px; font-weight:700; }}
  .kpi .k {{ font-size:12px; color:var(--muted); }}
  .grid {{ display:grid; grid-template-columns:repeat(3,minmax(0,1fr)); gap:16px; padding:0 24px 28px; }}
  @media (max-width:980px) {{ .grid {{ grid-template-columns:1fr; }} }}
  .col {{ background:var(--panel); border:1px solid var(--border); border-radius:12px; padding:14px; }}
  .col h2 {{ margin:0 0 12px; font-size:15px; display:flex; justify-content:space-between; align-items:center; }}
  .card {{ background:#0f172a; border:1px solid var(--border); border-radius:8px; padding:10px 12px; margin-bottom:10px; font-size:13px; }}
  .card-both {{ border-left:3px solid var(--green); }}
  .card-off {{ border-left:3px solid var(--amber); }}
  .card-dg {{ border-left:3px solid var(--blue); }}
  .card-head {{ display:flex; justify-content:space-between; gap:8px; align-items:center; margin-bottom:6px; flex-wrap:wrap; }}
  .meta, .reason {{ font-size:12px; color:var(--muted); margin-bottom:6px; }}
  .sub {{ margin-top:6px; font-size:12px; }}
  ul {{ margin:4px 0 0 18px; padding:0; }}
  li {{ margin-bottom:4px; }}
  .badge {{ display:inline-block; padding:1px 6px; border-radius:4px; font-size:11px; font-weight:600; }}
  .sev-fatal {{ background:#7f1d1d; color:#fecaca; }}
  .sev-cost {{ background:#78350f; color:#fde68a; }}
  .sev-delay {{ background:#1e3a8a; color:#bfdbfe; }}
  .empty {{ color:var(--muted); font-size:13px; padding:16px 4px; text-align:center; }}
  footer {{ padding:12px 24px 24px; color:var(--muted); font-size:12px; }}
</style>
</head>
<body>
<header>
  <h1>dfm-guard vs 官方 JLCDFM 三向对账报告</h1>
  <p>工程：<strong>{board}</strong> · 预设：<strong>{prof}</strong> · 定位：dfm-guard 是下单前的离线第一道网（15 条内置规则：13 工艺几何 + 2 物理查表），官方 JLCDFM 为产线终判。</p>
</header>
<section class="kpi-row">
  <div class="kpi"><div class="v" style="color:var(--green)">{s['both_rule_count']}</div><div class="k">双方共同检出规则类</div></div>
  <div class="kpi"><div class="v" style="color:var(--amber)">{s['official_only_rule_count']}</div><div class="k">仅官方检出（内置内 {s['official_only_in_scope_count']} / 范围外 {s['official_only_out_of_scope_count']}）</div></div>
  <div class="kpi"><div class="v" style="color:var(--blue)">{s['dfm_guard_only_rule_count']}</div><div class="k">仅 dfm-guard 检出规则类</div></div>
  <div class="kpi"><div class="v">{s['dfm_guard_total_violations']} / {s['official_total_items']}</div><div class="k">总条目数（dfm-guard / 官方）</div></div>
</section>
<main class="grid">
  <section class="col">
    <h2><span>1. 双方共同检出（Both）</span><span>{s['both_rule_count']}</span></h2>
    {_render_both()}
  </section>
  <section class="col">
    <h2><span>2. 仅官方 JLCDFM 检出（Official Only）</span><span>{s['official_only_rule_count']}</span></h2>
    {_render_official_only()}
  </section>
  <section class="col">
    <h2><span>3. 仅 dfm-guard 检出（dfm-guard Only）</span><span>{s['dfm_guard_only_rule_count']}</span></h2>
    {_render_dg_only()}
  </section>
</main>
<footer>单文件离线 HTML（零外部 CDN/网络请求）。可通过 <code>dfm-guard scan --rules-dir &lt;dir&gt;</code> 扩展自定义规则覆盖厂内专项。</footer>
</body>
</html>
"""


def write_jlcdfm_diff_html(diff: dict[str, Any], out_path: str | Path) -> Path:
    p = Path(out_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(render_jlcdfm_diff_html(diff), encoding="utf-8", newline="\n")
    return p
