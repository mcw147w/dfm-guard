"""报告渲染：JSON + 单文件 HTML 仪表盘（离线可看，无外部依赖）。"""

from __future__ import annotations

import html
import json
from pathlib import Path


from .clustering import cluster
from .cost import estimate_violation_impact
from .models import ScanResult, Severity

SEV_COLOR = {
    Severity.MORTAL: "#d32f2f",
    Severity.COST: "#f57c00",
    Severity.DELAY: "#1976d2",
}
SEV_LABEL = {
    Severity.MORTAL: "致命（会报废/拒单）",
    Severity.COST: "加价（能做但涨钱）",
    Severity.DELAY: "拖延（需人工确认）",
}


def write_json(result: ScanResult, path: str | Path,
               deterministic: bool = False) -> Path:
    """写出 violations.json。

    deterministic=True 时省略 elapsed_ms 等运行态字段，
    保证同一输入两次扫描产出逐字节相同的文件（CI 回归 diff 用）。
    """
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(
        json.dumps(
            result.to_dict(deterministic=deterministic),
            ensure_ascii=False, indent=2, sort_keys=False,
        ) + ("\n" if deterministic else ""),
        encoding="utf-8",
    )
    return p


def write_html(result: ScanResult, path: str | Path,
               title: str = "DFM 预检报告") -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(render_html(result, title), encoding="utf-8", newline="\n")
    return p


def write_fix_run(run, out_dir: str | Path,
                  title: str = "DFM 预检 · 修复前后对比",
                  deterministic: bool = False) -> dict[str, Path]:
    """写一次“扫描 -> 修复 -> 复验”的全部产物。

    deterministic=True 时 before/after 两份 JSON 均省略 elapsed_ms，
    使同一输入的两次 apply 产出逐字节相同的文件。
    """
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    paths = {
        "before_json": write_json(run.before, out / "violations.json",
                                  deterministic=deterministic),
        "after_json": write_json(run.after, out / "after.json",
                                 deterministic=deterministic),
    }
    fix_plan = {
        "applied": [f.to_dict() for f in run.applied],
        "skipped": [f.to_dict() for f in run.skipped],
        "action_breakdown": run.action_breakdown,
        # summary() 里的耗时同样破坏确定性，确定性模式下剔除
        "summary": _det_summary(run.summary(), deterministic),
    }
    paths["fix_plan"] = out / "fix_plan.json"
    paths["fix_plan"].write_text(
        json.dumps(fix_plan, ensure_ascii=False, indent=2)
        + ("\n" if deterministic else ""),
        encoding="utf-8",
    )
    paths["html"] = out / "report.html"
    paths["html"].write_text(render_fix_html(run, title), encoding="utf-8", newline="\n")
    return paths


def _det_summary(summary: dict, deterministic: bool) -> dict:
    """确定性模式下剔除 summary 里随运行变化的字段。"""
    if not deterministic:
        return summary
    out = {}
    for k, v in summary.items():
        if isinstance(v, dict):
            out[k] = _det_summary(v, deterministic)
        elif k.endswith("_ms"):
            continue
        else:
            out[k] = v
    return out


def _v_rows(violations, fix_map=None) -> str:
    if not violations:
        return '<tr><td colspan="5" class="ok">无</td></tr>'
    rows = ""
    for v in violations:
        color = SEV_COLOR[v.severity]
        label = SEV_LABEL[v.severity]
        loc = v.location
        loc_txt = f"{loc.x:.2f}, {loc.y:.2f}" if loc else "—"
        fix_txt = "—"
        if fix_map and v.vid in fix_map:
            f = fix_map[v.vid]
            fix_txt = f'<code>{html.escape(f.action.value)}</code> {html.escape(f.target)}'
        rows += (
            f"<tr><td style=\"color:{color};font-weight:600\">{label}</td>"
            f"<td><code>{html.escape(v.rule_id)}</code></td>"
            f"<td>{html.escape(v.message)}</td>"
            f"<td><small>{loc_txt}</small></td>"
            f"<td>{fix_txt}</td></tr>"
        )
    return rows


def render_fix_html(run, title: str = "DFM 预检 · 修复前后对比") -> str:
    s = run.summary()
    b, a = s["before"], s["after"]
    fix_map = {f.violation_id: f for f in run.before.fixes}

    cards = [
        ("修复前", b["total"], "#333"),
        ("修复前 fatal", b["fatal"], SEV_COLOR[Severity.MORTAL]),
        ("修复后", a["total"], "#2e7d32"),
        ("修复后 fatal", a["fatal"], SEV_COLOR[Severity.MORTAL]),
        ("已应用", s["applied"], "#1976d2"),
        ("已解决", s["resolved"], "#2e7d32"),
        ("新增回归", s["regressions"], "#d32f2f"),
        ("转人工", s["skipped"], "#f57c00"),
    ]
    cards_html = "".join(
        f'<div class="card"><div class="cv" style="color:{c}">{v}</div>'
        f'<div class="cl">{html.escape(k)}</div></div>'
        for k, v, c in cards
    )

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(title)}</title>
<style>
  :root {{ --bd: #e3e8ee; --muted: #6b7785; }}
  * {{ box-sizing: border-box; }}
  body {{ margin: 0; padding: 28px; background: #f6f8fa;
         font-family: -apple-system, "Segoe UI", "Microsoft YaHei", sans-serif;
         color: #1f2328; line-height: 1.6; }}
  .wrap {{ max-width: 1180px; margin: 0 auto; }}
  h1 {{ font-size: 22px; margin: 0 0 4px; }}
  .meta {{ color: var(--muted); font-size: 13px; margin-bottom: 22px; }}
  .cards {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(130px, 1fr));
            gap: 12px; margin-bottom: 24px; }}
  .card {{ background: #fff; border: 1px solid var(--bd); border-radius: 10px;
           padding: 14px; text-align: center; }}
  .cv {{ font-size: 28px; font-weight: 700; line-height: 1.2; }}
  .cl {{ font-size: 12px; color: var(--muted); margin-top: 4px; }}
  section {{ background: #fff; border: 1px solid var(--bd); border-radius: 10px;
             padding: 18px 20px; margin-bottom: 18px; }}
  h2 {{ font-size: 15px; margin: 0 0 14px; padding-bottom: 8px;
        border-bottom: 1px solid var(--bd); }}
  table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
  th {{ text-align: left; padding: 8px 10px; background: #f0f3f6;
        border-bottom: 1px solid var(--bd); font-weight: 600; white-space: nowrap; }}
  td {{ padding: 8px 10px; border-bottom: 1px solid #eef1f4; vertical-align: top; }}
  tr:last-child td {{ border-bottom: none; }}
  code {{ background: #eef1f4; padding: 1px 5px; border-radius: 4px;
          font-size: 12px; font-family: Consolas, monospace; }}
  .ok {{ color: #2e7d32; text-align: center; padding: 18px; }}
  .warn {{ color: #f57c00; font-weight: 600; }}
  .flt-bar {{ display:flex; gap:8px; align-items:center; flex-wrap:wrap; margin-bottom:10px; }}
  .flt-btn {{ border:1px solid var(--bd); background:#f6f8fa; color:#475569; padding:4px 10px; border-radius:999px; font-size:12px; cursor:pointer; }}
  .flt-btn.active {{ background:#0f172a; color:#fff; border-color:#0f172a; }}
  .fatal-banner {{ background:#ecfdf5; border:1px solid #a7f3d0; color:#065f46; padding:10px 14px; border-radius:8px; font-size:13px; margin-bottom:16px; }}
  .foot {{ color: var(--muted); font-size: 12px; text-align: center;
           margin-top: 26px; padding-top: 14px; border-top: 1px solid var(--bd); }}
</style>
</head>
<body>
<div class="wrap">
  <h1>{html.escape(title)}</h1>
  <div class="meta">
    修复前 {b['total']} 条 -> 修复后 {a['total']} 条 ·
    已应用 {s['applied']} / 转人工 {s['skipped']} ·
    新增回归 {s['regressions']} · 修复后 fatal {a['fatal']}
  </div>
  <div class="cards">{cards_html}</div>

  <section>
    <h2>已解决（{len(run.resolved)}）</h2>
    <table>
      <tr><th>严重级</th><th>规则</th><th>问题</th><th>位置</th><th>修复动作</th></tr>
      {_v_rows(run.resolved, fix_map)}
    </table>
  </section>

  <section>
    <h2>仍剩余 / 转人工（{len(run.remaining)}）</h2>
    <table>
      <tr><th>严重级</th><th>规则</th><th>问题</th><th>位置</th><th>修复动作</th></tr>
      {_v_rows(run.remaining)}
    </table>
  </section>

  <section>
    <h2>新增回归（{len(run.regressions)}）</h2>
    <table>
      <tr><th>严重级</th><th>规则</th><th>问题</th><th>位置</th><th>修复动作</th></tr>
      {_v_rows(run.regressions)}
    </table>
  </section>

  <div class="foot">
    dfm-guard · 修复闭环演示 · 工艺阈值以板厂最新工艺文件为准<br>
    嘉立创EDA AI生态热身赛 · #嘉立创EDA AI生态热身赛
  </div>
</div>
</body>
</html>
"""


def render_html(result: ScanResult, title: str = "DFM 预检报告") -> str:
    d = result.to_dict()
    summ = d["summary"]
    geo = d["geometry"]
    cfg = d["config"]

    # ---- 顶部指标卡 ----
    cards = [
        ("违例总数", summ["total"], "#333"),
        ("致命", summ["fatal"], SEV_COLOR[Severity.MORTAL]),
        ("加价", summ["cost"], SEV_COLOR[Severity.COST]),
        ("拖延", summ["delay"], SEV_COLOR[Severity.DELAY]),
    ]
    cards_html = "".join(
        f'<div class="card"><div class="cv" style="color:{c}">{v}</div>'
        f'<div class="cl">{html.escape(str(k))}</div></div>'
        for k, v, c in cards
    )

    # ---- 几何概况 ----
    geo_rows = "".join(
        f"<tr><td>{html.escape(k)}</td><td>{v}</td></tr>"
        for k, v in geo.items()
    )

    # ---- 规则命中分布 ----
    rule_rows = ""
    for rid, cnt in sorted(summ["by_rule"].items(), key=lambda x: -x[1]):
        rule_rows += f"<tr><td><code>{html.escape(rid)}</code></td><td>{cnt}</td></tr>"
    if not rule_rows:
        rule_rows = '<tr><td colspan="2" class="ok">无违例</td></tr>'

    # ---- 违例明细 ----
    fix_map = {f["violation_id"]: f for f in d["fixes"]}
    v_rows = ""
    for v in d["violations"]:
        sev = v["severity"]
        color = SEV_COLOR[Severity.parse(sev)]
        label = SEV_LABEL[Severity.parse(sev)]
        fix = fix_map.get(v["id"])
        fix_txt = "—"
        if fix:
            if fix["action"] == "manual":
                fix_txt = f'<span class="warn">人工</span> {html.escape(fix["expect"])}'
            else:
                params = ", ".join(f"{k}={v2:+.3f}" if isinstance(v2, float) else f"{k}={v2}"
                                   for k, v2 in fix["params"].items())
                fix_txt = (f'<code>{html.escape(fix["action"])}</code> '
                           f'{html.escape(fix["target"])} '
                           f'<small>{html.escape(params)}</small>')
        loc = v["location"]
        loc_txt = f'{loc["x"]:.2f}, {loc["y"]:.2f}' if loc else "—"
        v_rows += (
            f'<tr class="vrow" data-sev="{html.escape(sev)}">'
            f'<td style="color:{color};font-weight:600">{label}</td>'
            f'<td><code>{html.escape(v["rule"])}</code></td>'
            f'<td>{html.escape(v["message"])}</td>'
            f'<td><small>{loc_txt}</small></td>'
            f'<td>{fix_txt}</td>'
            f'</tr>'
        )
    if not v_rows:
        v_rows = ('<tr><td colspan="5" class="ok">'
                  '本次已检查的规则未发现违例'
                  '<br><small>仅覆盖 dfm-guard 已实现的几何工艺规则；'
                  '不含电气、阻抗、载流、热与装配检查。下单前仍需人工复核。</small>'
                  '</td></tr>')

    # ---- 修复统计 ----
    auto = sum(1 for f in d["fixes"] if f["action"] != "manual")
    manual = len(d["fixes"]) - auto
    fix_rate = (auto / len(d["fixes"]) * 100) if d["fixes"] else 0.0

    # ---- 告警根因聚类 ----
    clusters = cluster(result.violations)
    if clusters:
        cluster_rows = ""
        for c in clusters:
            c_sev = Severity.parse(c.severity)
            c_col = SEV_COLOR[c_sev]
            c_lbl = SEV_LABEL[c_sev]
            bbox_txt = (
                f"({c.bbox[0]:.1f},{c.bbox[1]:.1f})~({c.bbox[2]:.1f},{c.bbox[3]:.1f})"
                if c.bbox else "—"
            )
            cluster_rows += (
                f'<tr>'
                f'<td style="color:{c_col};font-weight:600">{c_lbl}</td>'
                f'<td><code>{html.escape(c.rule_id)}</code></td>'
                f'<td><strong>×{c.count}</strong></td>'
                f'<td><small>{html.escape(c.measured_span)}</small></td>'
                f'<td><small>{html.escape(bbox_txt)}</small></td>'
                f'<td>{html.escape(c.action)}</td>'
                f'</tr>'
            )
        cluster_section = f"""
  <section>
    <h2>告警根因聚类（{len(result.violations)} 条违例 → {len(clusters)} 个根因组）</h2>
    <table>
      <tr><th>最高严重级</th><th>规则</th><th>聚合数</th><th>实测值范围</th><th>空间范围 (mm)</th><th>批量处置建议</th></tr>
      {cluster_rows}
    </table>
  </section>"""
    else:
        cluster_section = ""

    # ---- 违例级加价与交期影响估算 ----
    impact = estimate_violation_impact(result.violations)
    if impact.items:
        imp_rows = "".join(
            f'<tr>'
            f'<td style="color:{SEV_COLOR[Severity.parse(it.severity)]};font-weight:600">'
            f'{SEV_LABEL[Severity.parse(it.severity)]}</td>'
            f'<td><code>{html.escape(it.rule_id)}</code></td>'
            f'<td>{it.count}</td>'
            f'<td>{"+¥" + f"{it.surcharge_cny:.0f}" if it.surcharge_cny > 0 else "—"}</td>'
            f'<td>{"+" + str(it.delay_days) + " 工作日" if it.delay_days > 0 else "—"}</td>'
            f'<td>{html.escape(it.reason)}</td>'
            f'</tr>'
            for it in impact.items
        )
        impact_section = f"""
  <section>
    <h2>成本与交期影响估算（工艺加价 +¥{impact.surcharge_cny:.0f} · 返工风险 ¥{impact.rework_risk_cny:.0f} · 交期 +{impact.delay_days} 工作日）</h2>
    <table>
      <tr><th>最高严重级</th><th>规则</th><th>命中数</th><th>单单加价估算</th><th>交期影响</th><th>工艺说明</th></tr>
      {imp_rows}
    </table>
    <p style="margin:8px 0 0;font-size:12px;color:#6b7785">{html.escape(impact.note)}</p>
  </section>"""
    else:
        impact_section = ""

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(title)}</title>
<style>
  :root {{ --bd: #e3e8ee; --muted: #6b7785; }}
  * {{ box-sizing: border-box; }}
  body {{ margin: 0; padding: 28px; background: #f6f8fa;
         font-family: -apple-system, "Segoe UI", "Microsoft YaHei", sans-serif;
         color: #1f2328; line-height: 1.6; }}
  .wrap {{ max-width: 1180px; margin: 0 auto; }}
  h1 {{ font-size: 22px; margin: 0 0 4px; }}
  .meta {{ color: var(--muted); font-size: 13px; margin-bottom: 22px; }}
  .cards {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
            gap: 12px; margin-bottom: 24px; }}
  .card {{ background: #fff; border: 1px solid var(--bd); border-radius: 10px;
           padding: 16px; text-align: center; }}
  .cv {{ font-size: 30px; font-weight: 700; line-height: 1.2; }}
  .cl {{ font-size: 12px; color: var(--muted); margin-top: 4px; }}
  section {{ background: #fff; border: 1px solid var(--bd); border-radius: 10px;
             padding: 18px 20px; margin-bottom: 18px; }}
  h2 {{ font-size: 15px; margin: 0 0 14px; padding-bottom: 8px;
        border-bottom: 1px solid var(--bd); }}
  table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
  th {{ text-align: left; padding: 8px 10px; background: #f0f3f6;
        border-bottom: 1px solid var(--bd); font-weight: 600; white-space: nowrap; }}
  td {{ padding: 8px 10px; border-bottom: 1px solid #eef1f4; vertical-align: top; }}
  tr:last-child td {{ border-bottom: none; }}
  code {{ background: #eef1f4; padding: 1px 5px; border-radius: 4px;
          font-size: 12px; font-family: Consolas, monospace; }}
  .ok {{ color: #2e7d32; text-align: center; padding: 18px; }}
  .warn {{ color: #f57c00; font-weight: 600; }}
  .grid2 {{ display: grid; grid-template-columns: 1fr 1fr; gap: 18px; }}
  @media (max-width: 760px) {{ .grid2 {{ grid-template-columns: 1fr; }} }}
  .flt-bar {{ display:flex; gap:8px; align-items:center; flex-wrap:wrap; margin-bottom:10px; }}
  .flt-btn {{ border:1px solid var(--bd); background:#f6f8fa; color:#475569; padding:4px 10px; border-radius:999px; font-size:12px; cursor:pointer; }}
  .flt-btn.active {{ background:#0f172a; color:#fff; border-color:#0f172a; }}
  .fatal-banner {{ background:#ecfdf5; border:1px solid #a7f3d0; color:#065f46; padding:10px 14px; border-radius:8px; font-size:13px; margin-bottom:16px; }}
  .foot {{ color: var(--muted); font-size: 12px; text-align: center;
           margin-top: 26px; padding-top: 14px; border-top: 1px solid var(--bd); }}
</style>
</head>
<body>
<div class="wrap">
  <h1>{html.escape(title)}</h1>
  <div class="meta">
    工艺源：{html.escape(str(cfg.get("manufacturer")))} v{html.escape(str(cfg.get("version")))}
    &nbsp;·&nbsp; 规则源：{html.escape(str(cfg.get("source_url") or "—"))}
    &nbsp;·&nbsp; 扫描耗时：{summ["elapsed_ms"]} ms
  </div>

  <div class="cards">{cards_html}</div>
  {f'<div class="fatal-banner">✅ <strong>已检查项 0 致命违例（Fatal）</strong>；另有 {summ["cost"]} 项 Cost 加价提醒与 {summ["delay"]} 项 Delay 确认项（默认优先聚焦致命项，可在下方明细栏一键展开）。</div>' if summ["fatal"] == 0 and summ["total"] > 10 else ''}

  <div class="grid2">
    <section>
      <h2>几何概况</h2>
      <table>{geo_rows}</table>
    </section>
    <section>
      <h2>规则命中分布</h2>
      <table>
        <tr><th>规则</th><th>命中数</th></tr>
        {rule_rows}
      </table>
    </section>
  </div>
{cluster_section}
{impact_section}

  <section>
    <h2>修复方案（自动 {auto} 条 / 人工 {manual} 条 · 自动率 {fix_rate:.1f}%）</h2>
    <div class="flt-bar">
      <button class="flt-btn{' active' if not (summ['fatal'] == 0 and summ['total'] > 10) else ''}" onclick="filterRows('all', this)">全部 ({summ['total']})</button>
      <button class="flt-btn{' active' if (summ['fatal'] == 0 and summ['total'] > 10) else ''}" onclick="filterRows('fatal', this)">致命 ({summ['fatal']})</button>
      <button class="flt-btn" onclick="filterRows('cost', this)">加价 ({summ['cost']})</button>
      <button class="flt-btn" onclick="filterRows('delay', this)">拖延 ({summ['delay']})</button>
    </div>
    <table>
      <tr><th>严重级</th><th>规则</th><th>问题</th><th>位置</th><th>修复</th></tr>
      {v_rows}
    </table>
  </section>

  <div class="foot">
    本报告由 dfm-guard 自动生成 · 工艺阈值以板厂最新工艺文件为准<br>
    嘉立创EDA AI生态热身赛 · #嘉立创EDA AI生态热身赛
  </div>
</div>
<script>
function filterRows(sev, btn) {{
  document.querySelectorAll('.flt-btn').forEach(b => b.classList.remove('active'));
  if (btn) btn.classList.add('active');
  document.querySelectorAll('tr.vrow').forEach(tr => {{
    tr.style.display = (sev === 'all' || tr.dataset.sev === sev) ? '' : 'none';
  }});
}}
(function() {{
  const defBtn = document.querySelector('.flt-btn.active');
  if (defBtn && defBtn.textContent.indexOf('致命') === 0) filterRows('fatal', defBtn);
}})();
</script>
</body>
</html>
"""


# --------------------------------------------------------------------------
# 拼板内联 SVG 工程图 + 单文件 HTML 可视化报告（零外部依赖）
# --------------------------------------------------------------------------
def render_panel_svg(
    board_w: float,
    board_h: float,
    result,
    spec,
    dfm_check=None,
    max_px: int = 540,
    compact: bool = False,
) -> str:
    """将拼板求解结果渲染为精确等比例内联 SVG（含工艺边、旋转极性、V-CUT/邮票孔与板边冲突高亮）。"""
    from .panelize import CutType, vcut_plan

    if not result or not result.ok or result.panel_w <= 0 or result.panel_h <= 0:
        return (
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 320 100" width="100%" height="100">'
            '<rect x="2" y="2" width="316" height="96" rx="8" fill="#fff5f5" stroke="#ef9a9a"/>'
            '<text x="160" y="54" text-anchor="middle" fill="#c62828" font-size="13">'
            '当前规格无法生成可行拼板排布</text></svg>'
        )

    pw, ph = float(result.panel_w), float(result.panel_h)
    margin = 18.0 if compact else 52.0
    usable_px = max(120.0, float(max_px) - 2 * margin)
    scale = min(usable_px / pw, usable_px / ph)

    draw_w = pw * scale
    draw_h = ph * scale
    svg_w = draw_w + 2 * margin
    svg_h = draw_h + (2 * margin if compact else 2 * margin + 22.0)

    ox = margin
    oy = margin

    # 提取冲突边集合（针对未旋转单板的边：bottom/right/top/left）
    conflict_edges: dict[str, str] = {}
    if dfm_check is not None:
        for c in getattr(dfm_check, "conflicts", []):
            prev = conflict_edges.get(c.edge)
            if prev != "route_margin":
                conflict_edges[c.edge] = c.conflict_type

    parts: list[str] = [
        f'<svg xmlns="http://www.w3.org/2000/svg" '
        f'viewBox="0 0 {svg_w:.1f} {svg_h:.1f}" '
        f'style="width:100%;max-width:{int(svg_w)}px;height:auto;display:block;margin:0 auto" '
        f'role="img" aria-label="拼板排布图 {pw:.1f}x{ph:.1f}mm">'
    ]

    # 1. 拼板外框（含工艺边底色）
    parts.append(
        f'<rect x="{ox:.2f}" y="{oy:.2f}" width="{draw_w:.2f}" height="{draw_h:.2f}" '
        f'rx="3" fill="#e6eee8" stroke="#4b6b53" stroke-width="1.6"/>'
    )

    rail_px = spec.rail * scale
    # 四角定位孔（Ø2.0mm）与 3 个 L 形不对称光学 Mark 点（Ø1.0mm，符合嘉立创 SMT 防反规范）
    if spec.rail >= 3.0 and not compact:
        hole_r = max(2.2, 1.0 * scale)
        mark_r = max(1.5, 0.5 * scale)
        c_off = rail_px * 0.5
        parts.append('<g class="layer-tooling">')
        corners = [
            (ox + c_off, oy + c_off),
            (ox + draw_w - c_off, oy + c_off),
            (ox + c_off, oy + draw_h - c_off),
            (ox + draw_w - c_off, oy + draw_h - c_off),
        ]
        for cx, cy in corners:
            parts.append(
                f'<circle cx="{cx:.2f}" cy="{cy:.2f}" r="{hole_r:.2f}" '
                f'fill="#f6f8fa" stroke="#8d6e63" stroke-width="1.2"/>'
            )
        for mx, my in [
            (ox + c_off * 2.4, oy + c_off),
            (ox + c_off * 2.4, oy + draw_h - c_off),
            (ox + draw_w - c_off * 2.4, oy + draw_h - c_off),
        ]:
            parts.append(
                f'<circle cx="{mx:.2f}" cy="{my:.2f}" r="{mark_r:.2f}" '
                f'fill="#d4a017" stroke="#795548" stroke-width="0.6"/>'
            )
        parts.append("</g>")

    # 2. 逐行绘制单板阵列（从左下原点向上映射到 SVG 坐标：svg_y = oy + draw_h - (y_mm + h_mm)*scale）
    y_mm = spec.rail
    idx = 0
    stamp_bridges: list[tuple[float, float, str]] = []  # (cx_px, cy_px, "h"|"v")

    for r_i, row in enumerate(result.rows):
        x_mm = spec.rail
        bh_mm = row.board_h
        bw_mm = row.board_w
        for c_i in range(row.count):
            idx += 1
            bx = ox + x_mm * scale
            by = oy + draw_h - (y_mm + bh_mm) * scale
            bw_px = bw_mm * scale
            bh_px = bh_mm * scale

            fill = "#cde7f5" if row.rotated else "#cfead4"
            stroke = "#0277bd" if row.rotated else "#1b5e20"
            parts.append(
                f'<rect x="{bx:.2f}" y="{by:.2f}" width="{bw_px:.2f}" height="{bh_px:.2f}" '
                f'fill="{fill}" stroke="{stroke}" stroke-width="1.2"/>'
            )

            # Pin-1 / 朝向指示圆点：0° 在左上角，旋转 90° 在右上角
            dot_r = max(1.6, min(bw_px, bh_px) * 0.06)
            dot_pad = max(3.2, dot_r * 1.9)
            if bw_px > 12 and bh_px > 12:
                dx = (bx + bw_px - dot_pad) if row.rotated else (bx + dot_pad)
                dy = by + dot_pad
                parts.append(
                    f'<circle class="layer-labels" cx="{dx:.2f}" cy="{dy:.2f}" r="{dot_r:.2f}" '
                    f'fill="{stroke}" opacity="0.75"/>'
                )

            # 板边冲突高亮边
            if conflict_edges:
                # 映射原始单板边到当前旋转状态
                for orig_edge, ctype in conflict_edges.items():
                    mapped = orig_edge
                    if row.rotated:
                        rot_map = {
                            "bottom": "right",
                            "right": "top",
                            "top": "left",
                            "left": "bottom",
                        }
                        mapped = rot_map.get(orig_edge, orig_edge)
                    ecol = "#d32f2f" if ctype == "route_margin" else "#ef6c00"
                    if mapped == "top":
                        lx1, ly1, lx2, ly2 = bx, by, bx + bw_px, by
                    elif mapped == "bottom":
                        lx1, ly1, lx2, ly2 = bx, by + bh_px, bx + bw_px, by + bh_px
                    elif mapped == "left":
                        lx1, ly1, lx2, ly2 = bx, by, bx, by + bh_px
                    else:
                        lx1, ly1, lx2, ly2 = bx + bw_px, by, bx + bw_px, by + bh_px
                    parts.append(
                        f'<line class="layer-dfm" x1="{lx1:.2f}" y1="{ly1:.2f}" x2="{lx2:.2f}" y2="{ly2:.2f}" '
                        f'stroke="{ecol}" stroke-width="2.6"/>'
                    )

            # 单板编号与旋转角标签
            if not compact and bw_px >= 26 and bh_px >= 18:
                fsize = max(9, min(12, int(min(bw_px, bh_px) * 0.24)))
                lbl = f"#{idx}" + (" ↻90°" if row.rotated else "")
                parts.append(
                    f'<text class="layer-labels" x="{bx + bw_px / 2:.2f}" y="{by + bh_px / 2 + fsize * 0.35:.2f}" '
                    f'text-anchor="middle" fill="#1f2328" font-size="{fsize}" '
                    f'font-family="Consolas,sans-serif" font-weight="600">'
                    f'{html.escape(lbl)}</text>'
                )

            # 收集邮票孔桥接点（相邻列之间、首尾行与工艺边之间）
            if spec.cut == CutType.STAMP and spec.spacing > 0:
                if c_i < row.count - 1:
                    gx = bx + bw_px + (spec.spacing * scale) / 2.0
                    gy = by + bh_px / 2.0
                    stamp_bridges.append((gx, gy, "v"))
                if r_i < len(result.rows) - 1:
                    gx = bx + bw_px / 2.0
                    gy = by - (spec.spacing * scale) / 2.0
                    stamp_bridges.append((gx, gy, "h"))

            x_mm += bw_mm + spec.spacing
        y_mm += bh_mm + spec.spacing

    # 3. 分板切割特征：V-CUT 走刀虚线 vs 邮票孔组
    if spec.cut == CutType.VCUT and result.total > 1:
        vlines = vcut_plan(result, board_w, board_h, spec)
        # 去重贯穿整板工艺边的水平/垂直走刀线，符合 V-CUT 直线贯通切割特性
        v_xs = sorted({round(l.position, 3) for l in vlines if l.orientation == "v"})
        h_ys = sorted({round(l.position, 3) for l in vlines if l.orientation == "h"})
        # 同时加上工艺边内侧分界 V-CUT 线
        if spec.rail > 0:
            inner_right = round(pw - spec.rail, 3)
            inner_top = round(ph - spec.rail, 3)
            v_xs = sorted(set(v_xs) | {round(spec.rail, 3), inner_right})
            h_ys = sorted(set(h_ys) | {round(spec.rail, 3), inner_top})
        parts.append('<g class="layer-cuts">')
        for vx in v_xs:
            px = ox + vx * scale
            parts.append(
                f'<line x1="{px:.2f}" y1="{oy - 4:.2f}" '
                f'x2="{px:.2f}" y2="{oy + draw_h + 4:.2f}" '
                f'stroke="#d32f2f" stroke-width="1.2" stroke-dasharray="5,3"/>'
            )
        for hy in h_ys:
            py = oy + draw_h - hy * scale
            parts.append(
                f'<line x1="{ox - 4:.2f}" y1="{py:.2f}" '
                f'x2="{ox + draw_w + 4:.2f}" y2="{py:.2f}" '
                f'stroke="#d32f2f" stroke-width="1.2" stroke-dasharray="5,3"/>'
            )
        parts.append("</g>")
    elif spec.cut == CutType.STAMP:
        hole_r = max(1.1, 0.28 * scale)
        step_px = max(2.8, 1.0 * scale)
        parts.append('<g class="layer-cuts">')
        for gx, gy, orient in stamp_bridges:
            for k in (-2, -1, 0, 1, 2):
                hx = gx + (k * step_px if orient == "h" else 0.0)
                hy = gy + (k * step_px if orient == "v" else 0.0)
                parts.append(
                    f'<circle cx="{hx:.2f}" cy="{hy:.2f}" r="{hole_r:.2f}" '
                    f'fill="#ffffff" stroke="#546e7a" stroke-width="0.8"/>'
                )
        parts.append("</g>")

    # 4. 外框尺寸标注与图例
    if not compact:
        # 顶部总宽尺寸线
        dim_y = oy - 16.0
        w_tag = f"{pw:.2f} mm" + (" (≤100mm 特价框)" if pw <= 100.0 + 1e-6 and ph <= 100.0 + 1e-6 else "")
        parts.append(
            f'<line x1="{ox:.2f}" y1="{dim_y:.2f}" x2="{ox + draw_w:.2f}" y2="{dim_y:.2f}" '
            f'stroke="#37474f" stroke-width="1"/>'
            f'<line x1="{ox:.2f}" y1="{dim_y - 4:.2f}" x2="{ox:.2f}" y2="{dim_y + 4:.2f}" stroke="#37474f"/>'
            f'<line x1="{ox + draw_w:.2f}" y1="{dim_y - 4:.2f}" x2="{ox + draw_w:.2f}" y2="{dim_y + 4:.2f}" stroke="#37474f"/>'
            f'<text x="{ox + draw_w / 2:.2f}" y="{dim_y - 5:.2f}" text-anchor="middle" '
            f'fill="#1f2328" font-size="11.5" font-weight="600">{html.escape(w_tag)}</text>'
        )
        # 右侧总高尺寸线
        dim_x = ox + draw_w + 16.0
        h_tag = f"{ph:.2f} mm"
        parts.append(
            f'<line x1="{dim_x:.2f}" y1="{oy:.2f}" x2="{dim_x:.2f}" y2="{oy + draw_h:.2f}" '
            f'stroke="#37474f" stroke-width="1"/>'
            f'<line x1="{dim_x - 4:.2f}" y1="{oy:.2f}" x2="{dim_x + 4:.2f}" y2="{oy:.2f}" stroke="#37474f"/>'
            f'<line x1="{dim_x - 4:.2f}" y1="{oy + draw_h:.2f}" x2="{dim_x + 4:.2f}" y2="{oy + draw_h:.2f}" stroke="#37474f"/>'
            f'<text x="{dim_x + 8:.2f}" y="{oy + draw_h / 2:.2f}" text-anchor="middle" '
            f'transform="rotate(90 {dim_x + 8:.2f} {oy + draw_h / 2:.2f})" '
            f'fill="#1f2328" font-size="11.5" font-weight="600">{html.escape(h_tag)}</text>'
        )
        # 底部图例说明
        leg_y = oy + draw_h + 24.0
        cut_desc = (
            "红色虚线: V-CUT 贯通走刀线"
            if spec.cut == CutType.VCUT
            else (f"白色排孔: 邮票孔桥接 (间距 {spec.spacing:.1f}mm)" if spec.cut == CutType.STAMP else "铣槽分板")
        )
        legend = f"工艺边 {spec.rail:.1f}mm · 绿块: 0°朝向 · 蓝块: 旋转90° · {cut_desc}"
        parts.append(
            f'<text x="{ox + draw_w / 2:.2f}" y="{leg_y:.2f}" text-anchor="middle" '
            f'fill="#57606a" font-size="11">{html.escape(legend)}</text>'
        )

    parts.append("</svg>")
    return "".join(parts)


def render_panel_html(
    board_w: float,
    board_h: float,
    result,
    spec,
    cost: dict | None = None,
    dfm_check=None,
    top_plans: list | None = None,
    title: str = "dfm-guard · 拼板编排与工艺联动报告",
) -> str:
    """生成零外部依赖的单文件拼板 HTML 报告（含内联 SVG 工程图、DFM 联动预检与 TOP-3 方案缩略图对比）。"""
    svg_main = render_panel_svg(board_w, board_h, result, spec, dfm_check=dfm_check, max_px=520)

    within_100 = (
        result.ok
        and result.panel_w <= 100.0 + 1e-6
        and result.panel_h <= 100.0 + 1e-6
    )
    cost_val = f"¥{cost['cost_actual']:.2f}" if (cost and cost.get("ok")) else "—"
    util_val = f"{result.utilization * 100:.1f}%" if result.ok else "—"
    size_val = f"{result.panel_w:.1f}×{result.panel_h:.1f}" if result.ok else "不可行"

    if dfm_check is None:
        dfm_status, dfm_col = "未启用", "#6b7785"
    elif not dfm_check.stamp_safe:
        dfm_status, dfm_col = "露铜风险", "#d32f2f"
    elif not dfm_check.vcut_safe:
        dfm_status, dfm_col = "建议切邮票孔", "#f57c00"
    else:
        dfm_status, dfm_col = "工艺合规", "#2e7d32"

    cards = [
        ("单板装载", f"{result.total} 片/板" if result.ok else "0", "#1f2328"),
        ("拼板外形 (mm)", size_val, "#1976d2" if within_100 else "#333"),
        ("整板材料利用率", util_val, "#2e7d32"),
        ("预计总料费", cost_val, "#1f2328"),
        ("DFM 联动判定", dfm_status, dfm_col),
    ]
    cards_html = "".join(
        f'<div class="card"><div class="cv" style="color:{c};font-size:24px">{html.escape(str(v))}</div>'
        f'<div class="cl">{html.escape(k)}</div></div>'
        for k, v, c in cards
    )

    # DFM 联动详情
    dfm_notes_html = ""
    dfm_rows_html = ""
    if dfm_check is not None:
        for n in dfm_check.notes:
            dfm_notes_html += f"<li>{html.escape(n)}</li>"
        for c in dfm_check.conflicts:
            ccol = "#d32f2f" if c.conflict_type == "route_margin" else "#f57c00"
            clbl = "锣边露铜 (<0.20)" if c.conflict_type == "route_margin" else "V-CUT切伤 (<0.40)"
            dfm_rows_html += (
                f'<tr><td style="color:{ccol};font-weight:600">{html.escape(clbl)}</td>'
                f'<td><code>{html.escape(c.kind)}:{html.escape(c.object_id)}</code></td>'
                f'<td>{html.escape(c.edge)}</td>'
                f'<td>{c.distance_mm:.3f} mm (限 ≥{c.limit_mm:.2f})</td></tr>'
            )
    if not dfm_rows_html:
        dfm_rows_html = '<tr><td colspan="4" class="ok">未检出板边几何冲突</td></tr>'

    # TOP-3 候选方案卡片（支持点击实时切换主画布 SVG 与 CLI 命令）
    plans_html = ""
    templates_html = ""
    default_cmd = (
        f"dfm-guard panelize --project board.eprj3 --cut {spec.cut.value} "
        f"--rail {spec.rail:g} --spacing {spec.spacing:g} --generate out/panel_proj"
    )
    if top_plans:
        plan_cards = []
        for idx, p in enumerate(top_plans, 1):
            badge = (
                '<span class="badge badge-rec">★ TOP-1 推荐</span>'
                if p.recommended
                else f'<span class="badge">候选 #{idx}</span>'
            )
            b100 = (
                ' <span class="badge badge-100">≤100×100 特价框</span>'
                if p.within_100x100 else ""
            )
            bsafe = (
                ' <span class="badge badge-ok">DFM 合规</span>'
                if p.dfm_safe
                else ' <span class="badge badge-warn">⚠ 工艺风险</span>'
            )
            mini_svg = ""
            if p.packing is not None and p.spec is not None:
                mini_svg = render_panel_svg(
                    board_w, board_h, p.packing, p.spec,
                    dfm_check=dfm_check, max_px=210, compact=True,
                )
                full_svg = render_panel_svg(
                    board_w, board_h, p.packing, p.spec,
                    dfm_check=dfm_check, max_px=520, compact=False,
                )
                templates_html += f'<template id="plan-svg-{idx}">{full_svg}</template>'
            border_cls = "plan-card rec" if p.recommended else "plan-card"
            rot_txt = "混排" if p.mixed_rotation else ("旋转90°" if p.rotated else "0°统一")
            plan_cmd = (
                f"dfm-guard panelize --project board.eprj3 --cut {p.cut} "
                f"--panel-w {p.panel_w:.1f} --panel-h {p.panel_h:.1f} "
                f"--rail {p.rail_mm:g} --spacing {p.spacing_mm:g} "
                f"--qty {p.eval_qty} --generate out/panel_{p.plan_id}"
            )
            plan_cards.append(
                f'<div class="{border_cls}" data-plan-idx="{idx}" '
                f'data-title="{html.escape(p.title)}" '
                f'data-cmd="{html.escape(plan_cmd)}" '
                f'onclick="selectPlan(this)" title="点击切换主画布预览该方案">'
                f'<div style="margin-bottom:8px">{badge}{b100}{bsafe}</div>'
                f'<div style="font-weight:700;font-size:15px;margin-bottom:6px">{html.escape(p.title)}</div>'
                f'<div style="margin:10px 0;background:#fafbfc;border:1px solid #eef1f4;border-radius:6px;padding:6px">'
                f'{mini_svg}</div>'
                f'<div style="font-size:12.5px;line-height:1.65">'
                f'<div><strong>切法：</strong>{html.escape(p.cut.upper())}（间距 {p.spacing_mm:.1f}mm / 工艺边 {p.rail_mm:.1f}mm）</div>'
                f'<div><strong>阵列：</strong>{p.rows}行 × {p.cols}列（{rot_txt}）= <strong>{p.per_panel}</strong> 片/板</div>'
                f'<div><strong>外形：</strong>{p.panel_w:.1f} × {p.panel_h:.1f} mm（利用率 <strong>{p.utilization*100:.1f}%</strong>）</div>'
                f'<div><strong>产量：</strong>{p.panels_needed} 板 → 共 {p.produced} 片（余 {p.surplus} 片）</div>'
                f'<div><strong>料费：</strong><strong>¥{p.total_cost_cny:.2f}</strong>（均摊 ¥{p.unit_cost_cny:.2f}/片）</div>'
                f'<div style="color:#57606a;margin-top:4px">{html.escape(p.reason)}</div>'
                f'</div></div>'
            )
        plans_html = (
            '<section><h2>TOP-3 候选拼板方案对比（点击任意卡片实时切换主画布）</h2>'
            '<div class="plans-grid">' + "".join(plan_cards) + "</div></section>"
        )

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(title)}</title>
<style>
  :root {{ --bd: #e3e8ee; --muted: #6b7785; }}
  * {{ box-sizing: border-box; }}
  body {{ margin: 0; padding: 28px; background: #f6f8fa;
         font-family: -apple-system, "Segoe UI", "Microsoft YaHei", sans-serif;
         color: #1f2328; line-height: 1.6; }}
  .wrap {{ max-width: 1180px; margin: 0 auto; }}
  h1 {{ font-size: 22px; margin: 0 0 4px; }}
  .meta {{ color: var(--muted); font-size: 13px; margin-bottom: 20px; }}
  .cards {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
            gap: 12px; margin-bottom: 22px; }}
  .card {{ background: #fff; border: 1px solid var(--bd); border-radius: 10px;
           padding: 14px; text-align: center; }}
  .cv {{ font-weight: 700; line-height: 1.25; }}
  .cl {{ font-size: 12px; color: var(--muted); margin-top: 4px; }}
  section {{ background: #fff; border: 1px solid var(--bd); border-radius: 10px;
             padding: 18px 20px; margin-bottom: 18px; }}
  h2 {{ font-size: 15px; margin: 0 0 14px; padding-bottom: 8px;
        border-bottom: 1px solid var(--bd); }}
  .grid2 {{ display: grid; grid-template-columns: 1.25fr 1fr; gap: 18px; }}
  .plans-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(290px, 1fr)); gap: 14px; }}
  .plan-card {{ border: 1px solid var(--bd); border-radius: 10px; padding: 14px; background: #fff; cursor: pointer; transition: box-shadow .15s, border-color .15s; }}
  .plan-card:hover {{ box-shadow: 0 3px 12px rgba(0,0,0,.07); }}
  .plan-card.rec {{ border: 2px solid #2e7d32; background: #f9fdf9; }}
  .plan-card.active {{ box-shadow: 0 0 0 3px rgba(25,118,210,.22); border-color: #1976d2; }}
  .toolbar {{ display: flex; flex-wrap: wrap; gap: 12px; align-items: center; margin-bottom: 10px;
              padding: 8px 12px; background: #f6f8fa; border: 1px solid var(--bd); border-radius: 8px; font-size: 12.5px; }}
  .toolbar label {{ display: inline-flex; align-items: center; gap: 5px; cursor: pointer; user-select: none; }}
  .cmd-bar {{ display: flex; gap: 8px; align-items: center; margin-top: 10px; padding: 8px 10px;
              background: #f0f3f6; border-radius: 6px; font-size: 12px; }}
  .cmd-bar code {{ flex: 1; background: transparent; word-break: break-all; }}
  .btn {{ border: 1px solid #1976d2; background: #1976d2; color: #fff; border-radius: 6px;
          padding: 4px 10px; font-size: 12px; cursor: pointer; white-space: nowrap; }}
  .btn:hover {{ background: #1565c0; }}
  .hide-cuts .layer-cuts {{ display: none; }}
  .hide-tooling .layer-tooling {{ display: none; }}
  .hide-dfm .layer-dfm {{ display: none; }}
  .hide-labels .layer-labels {{ display: none; }}
  .badge {{ display: inline-block; padding: 2px 7px; border-radius: 12px; font-size: 11px;
            font-weight: 600; background: #eef1f4; color: #37474f; }}
  .badge-rec {{ background: #2e7d32; color: #fff; }}
  .badge-100 {{ background: #e3f2fd; color: #1565c0; }}
  .badge-ok {{ background: #e8f5e9; color: #2e7d32; }}
  .badge-warn {{ background: #fff3e0; color: #e65100; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 12.5px; }}
  th {{ text-align: left; padding: 7px 9px; background: #f0f3f6;
        border-bottom: 1px solid var(--bd); font-weight: 600; }}
  td {{ padding: 7px 9px; border-bottom: 1px solid #eef1f4; vertical-align: top; }}
  code {{ background: #eef1f4; padding: 1px 5px; border-radius: 4px;
          font-size: 12px; font-family: Consolas, monospace; }}
  ul {{ margin: 0 0 12px; padding-left: 18px; font-size: 13px; }}
  .ok {{ color: #2e7d32; text-align: center; padding: 14px; }}
  @media (max-width: 820px) {{ .grid2 {{ grid-template-columns: 1fr; }} }}
  .foot {{ color: var(--muted); font-size: 12px; text-align: center;
           margin-top: 24px; padding-top: 14px; border-top: 1px solid var(--bd); }}
</style>
</head>
<body>
<div class="wrap">
  <h1>{html.escape(title)}</h1>
  <div class="meta">
    单板尺寸：{board_w:.2f} × {board_h:.2f} mm
    &nbsp;·&nbsp; 当前分离方式：{html.escape(spec.cut.value.upper())}（间距 {spec.spacing:.1f} mm / 工艺边 {spec.rail:.1f} mm）
    &nbsp;·&nbsp; 拼板上限：{spec.max_w:.0f} × {spec.max_h:.0f} mm
  </div>

  <div class="cards">{cards_html}</div>

  <div class="grid2">
    <section>
      <h2 id="main-svg-title">当前拼板工程排布图（离线交互式 SVG 工作台）</h2>
      <div class="toolbar">
        <label><input type="checkbox" checked onchange="toggleLayer('hide-cuts', !this.checked)"> V-CUT/邮票孔刀路</label>
        <label><input type="checkbox" checked onchange="toggleLayer('hide-tooling', !this.checked)"> 定位孔 &amp; L形Mark点</label>
        <label><input type="checkbox" checked onchange="toggleLayer('hide-dfm', !this.checked)"> 板边DFM冲突高亮</label>
        <label><input type="checkbox" checked onchange="toggleLayer('hide-labels', !this.checked)"> 编号 &amp; 旋转极性</label>
      </div>
      <div id="main-svg-host">{svg_main}</div>
      <div class="cmd-bar">
        <code id="cli-cmd">{html.escape(default_cmd)}</code>
        <button class="btn" type="button" onclick="copyCli(this)">复制生成命令</button>
      </div>
    </section>
    <section>
      <h2>DFM × 拼板板边联动预检</h2>
      <ul>{dfm_notes_html}</ul>
      <table>
        <tr><th>风险类型</th><th>对象</th><th>最近板边</th><th>实测边距</th></tr>
        {dfm_rows_html}
      </table>
    </section>
  </div>

  {plans_html}

  <div class="foot">
    本报告由 dfm-guard 自动生成 · 料费按嘉立创公开平米单价做量级估算，实际报价以下单系统为准<br>
    嘉立创EDA AI生态热身赛 · #嘉立创EDA AI生态热身赛
  </div>
</div>
{templates_html}
<script>
function toggleLayer(cls, hide) {{
  var host = document.getElementById('main-svg-host');
  if (!host) return;
  if (hide) host.classList.add(cls); else host.classList.remove(cls);
}}
function selectPlan(el) {{
  var idx = el.getAttribute('data-plan-idx');
  var tpl = document.getElementById('plan-svg-' + idx);
  var host = document.getElementById('main-svg-host');
  if (tpl && host) {{
    host.innerHTML = tpl.innerHTML;
  }}
  var titleEl = document.getElementById('main-svg-title');
  if (titleEl) {{
    titleEl.textContent = '工程排布图预览：' + (el.getAttribute('data-title') || '');
  }}
  var cmdEl = document.getElementById('cli-cmd');
  if (cmdEl && el.getAttribute('data-cmd')) {{
    cmdEl.textContent = el.getAttribute('data-cmd');
  }}
  document.querySelectorAll('.plan-card').forEach(function(c) {{ c.classList.remove('active'); }});
  el.classList.add('active');
}}
function copyCli(btn) {{
  var cmd = document.getElementById('cli-cmd').textContent;
  if (navigator.clipboard && navigator.clipboard.writeText) {{
    navigator.clipboard.writeText(cmd).then(function() {{
      var old = btn.textContent; btn.textContent = '已复制 ✓';
      setTimeout(function() {{ btn.textContent = old; }}, 1500);
    }});
  }}
}}
</script>
</body>
</html>
"""


def write_panel_html(
    path: str | Path,
    board_w: float,
    board_h: float,
    result,
    spec,
    cost: dict | None = None,
    dfm_check=None,
    top_plans: list | None = None,
    title: str = "dfm-guard · 拼板编排与工艺联动报告",
) -> Path:
    """写出单文件拼板 HTML 可视化报告。"""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(
        render_panel_html(
            board_w, board_h, result, spec,
            cost=cost, dfm_check=dfm_check, top_plans=top_plans, title=title,
        ),
        encoding="utf-8",
    )
    return p
