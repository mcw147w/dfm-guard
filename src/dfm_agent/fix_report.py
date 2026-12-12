"""可复核、可交互板面定位的 DFM 修复报告（fix_report.html，单文件零外链）。

特性：
  - 内联 SVG 板面叠加图（板框 / 焊盘 / 过孔 / 走线 / 丝印 + 彩色违例定位标）
  - 按规则、严重级、修复状态（已应用 / 已回滚转人工 / 待人工）实时筛选
  - 表格行 <-> 板面定位标双向点击高亮，清晰展示坐标、修复前后实测值与回滚原因
"""

from __future__ import annotations

import html
import json
from pathlib import Path
from typing import Any

from .models import FixAction, Geometry
from .pipeline import FixRun


def _esc(val: Any) -> str:
    return html.escape(str(val), quote=True)


def render_fix_report_html(
    geo: Geometry,
    run: FixRun,
    *,
    writeback: Any = None,
    title: str = "dfm-guard 事务修复与板面定位报告",
) -> str:
    bw = max(float(geo.board.width or 10.0), 1.0)
    bh = max(float(geo.board.height or 10.0), 1.0)
    pad_margin = max(bw, bh) * 0.06 + 1.0
    vx0, vy0 = -pad_margin, -pad_margin
    vw, vh = bw + 2 * pad_margin, bh + 2 * pad_margin

    # 建立 violation_id -> (status, fix) 映射
    applied_by_vid = {f.violation_id: f for f in run.applied}
    skipped_by_vid = {f.violation_id: f for f in run.skipped}
    after_by_key = {(v.rule_id, tuple(sorted(v.objects))): v for v in run.after.violations}

    # 构建 SVG 几何图层（大板做合理上限保护以防浏览器卡顿）
    svg_parts: list[str] = []
    # 板框
    if geo.board.outline and len(geo.board.outline) >= 3:
        pts_str = " ".join(f"{pt.x:.3f},{bh - pt.y:.3f}" for pt in geo.board.outline)
        svg_parts.append(f'<polygon points="{pts_str}" fill="#0f2922" stroke="#34d399" stroke-width="{max(bw, bh)*0.004:.3f}"/>')
    else:
        svg_parts.append(f'<rect x="0" y="0" width="{bw:.3f}" height="{bh:.3f}" fill="#0f2922" stroke="#34d399" stroke-width="{max(bw, bh)*0.004:.3f}"/>')

    # 走线（最多渲染 1500 条）
    for tr in geo.tracks[:1500]:
        if len(tr.pts) >= 2:
            pts_str = " ".join(f"{pt.x:.3f},{bh - pt.y:.3f}" for pt in tr.pts)
            col = "#ef4444" if tr.layer == "top" else ("#3b82f6" if tr.layer == "bottom" else "#a855f7")
            svg_parts.append(
                f'<polyline points="{pts_str}" fill="none" stroke="{col}" stroke-opacity="0.45" '
                f'stroke-width="{max(tr.width, 0.08):.3f}" stroke-linecap="round"/>'
            )

    # 焊盘（最多渲染 2000 颗）
    for p in geo.pads[:2000]:
        sy = bh - p.y
        svg_parts.append(
            f'<rect x="{p.x - p.w/2:.3f}" y="{sy - p.h/2:.3f}" width="{p.w:.3f}" height="{p.h:.3f}" '
            f'fill="#f59e0b" fill-opacity="0.55" transform="rotate({-p.rot:.2f} {p.x:.3f} {sy:.3f})"/>'
        )

    # 过孔（最多渲染 1000 颗）
    for vi in geo.vias[:1000]:
        sy = bh - vi.y
        svg_parts.append(f'<circle cx="{vi.x:.3f}" cy="{sy:.3f}" r="{vi.pad/2:.3f}" fill="#38bdf8" fill-opacity="0.65"/>')
        svg_parts.append(f'<circle cx="{vi.x:.3f}" cy="{sy:.3f}" r="{vi.drill/2:.3f}" fill="#0b1120"/>')

    # 汇总违例与定位标
    rows_data: list[dict[str, Any]] = []
    marker_r = max(bw, bh) * 0.018
    rules_seen: set[str] = set()

    for idx, v in enumerate(run.before.violations):
        rules_seen.add(v.rule_id)
        k = (v.rule_id, tuple(sorted(v.objects)))
        av = after_by_key.get(k)
        af = applied_by_vid.get(v.vid)
        sf = skipped_by_vid.get(v.vid)

        if af is not None:
            status = "applied"
            status_label = "已自动应用"
            action_str = f"{af.action.value} → {af.target} ({af.expect})"
        elif sf is not None and "回滚" in (sf.expect or ""):
            status = "rolled_back"
            status_label = "已拦截回滚"
            action_str = sf.expect or "安全门回滚"
        else:
            status = "manual"
            status_label = "转人工复核"
            action_str = (sf.expect if sf else "需人工确认")

        lx = round(v.location.x, 3) if v.location else round(bw / 2.0, 3)
        ly = round(v.location.y, 3) if v.location else round(bh / 2.0, 3)
        after_meas = "已消除" if av is None else (f"{av.measured:.3f}" if av.measured is not None else "-")
        before_meas = f"{v.measured:.3f}" if v.measured is not None else "-"
        lim_str = f"{v.limit:.3f}" if v.limit is not None else "-"

        color = "#22c55e" if status == "applied" else ("#a855f7" if status == "rolled_back" else ("#ef4444" if v.severity.value == "fatal" else "#f59e0b"))
        sy = bh - ly
        svg_parts.append(
            f'<g class="marker" data-idx="{idx}" data-rule="{_esc(v.rule_id)}" data-sev="{_esc(v.severity.value)}" '
            f'data-status="{status}" onclick="selectRow({idx})" style="cursor:pointer">'
            f'<circle cx="{lx:.3f}" cy="{sy:.3f}" r="{marker_r:.3f}" fill="{color}" fill-opacity="0.32" stroke="{color}" stroke-width="{marker_r*0.22:.3f}"/>'
            f'<circle cx="{lx:.3f}" cy="{sy:.3f}" r="{marker_r*0.35:.3f}" fill="{color}"/>'
            f'<title>{_esc(v.rule_id)} | {_esc(status_label)} | ({lx}, {ly}) mm</title></g>'
        )

        rows_data.append({
            "idx": idx,
            "rule": v.rule_id,
            "sev": v.severity.value,
            "status": status,
            "status_label": status_label,
            "objects": ", ".join(v.objects),
            "coord": f"({lx:.2f}, {ly:.2f})",
            "before": before_meas,
            "after": after_meas,
            "limit": lim_str,
            "action": action_str,
        })

    s = run.summary()
    wb_written = len(writeback.written) if writeback is not None else 0
    wb_deferred = len(writeback.deferred) if writeback is not None else 0
    rule_opts = "".join(f'<option value="{_esc(r)}">{_esc(r)}</option>' for r in sorted(rules_seen))

    rows_html = []
    for r in rows_data:
        badge_cls = f"badge-{r['status']}"
        rows_html.append(
            f'<tr id="row-{r["idx"]}" data-idx="{r["idx"]}" data-rule="{_esc(r["rule"])}" '
            f'data-sev="{_esc(r["sev"])}" data-status="{r["status"]}" onclick="selectRow({r["idx"]})">'
            f'<td><code>{_esc(r["rule"])}</code></td>'
            f'<td><span class="sev-{_esc(r["sev"])}">{_esc(r["sev"])}</span></td>'
            f'<td><span class="badge {badge_cls}">{_esc(r["status_label"])}</span></td>'
            f'<td><code>{_esc(r["objects"])}</code></td>'
            f'<td>{_esc(r["coord"])}</td>'
            f'<td>{_esc(r["before"])} → <b>{_esc(r["after"])}</b> <small>(限 {_esc(r["limit"])})</small></td>'
            f'<td>{_esc(r["action"])}</td>'
            f'</tr>'
        )

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8"/>
<title>{_esc(title)}</title>
<style>
  body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; margin: 0; background: #0b1120; color: #e2e8f0; }}
  header {{ padding: 16px 24px; background: #111827; border-bottom: 1px solid #1f2937; display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 12px; }}
  h1 {{ margin: 0; font-size: 18px; }}
  .kpi {{ display: flex; gap: 12px; flex-wrap: wrap; }}
  .card {{ background: #1e293b; padding: 8px 14px; border-radius: 8px; font-size: 13px; }}
  .card b {{ font-size: 16px; margin-left: 4px; }}
  .layout {{ display: grid; grid-template-columns: minmax(340px, 44%) 1fr; gap: 16px; padding: 16px 24px; height: calc(100vh - 90px); box-sizing: border-box; }}
  .board-pane {{ background: #111827; border: 1px solid #1f2937; border-radius: 10px; padding: 12px; display: flex; flex-direction: column; }}
  .board-pane svg {{ width: 100%; height: 100%; flex: 1; background: #020617; border-radius: 6px; }}
  .table-pane {{ background: #111827; border: 1px solid #1f2937; border-radius: 10px; padding: 12px; display: flex; flex-direction: column; overflow: hidden; }}
  .filters {{ display: flex; gap: 8px; margin-bottom: 10px; flex-wrap: wrap; }}
  select {{ background: #1e293b; color: #e2e8f0; border: 1px solid #334155; border-radius: 6px; padding: 6px 10px; font-size: 13px; }}
  .scroll {{ overflow: auto; flex: 1; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 12.5px; }}
  th, td {{ padding: 8px 10px; border-bottom: 1px solid #1f2937; text-align: left; }}
  th {{ position: sticky; top: 0; background: #1e293b; z-index: 1; }}
  tr {{ cursor: pointer; }}
  tr:hover {{ background: #1e293b; }}
  tr.active {{ background: #1d4ed8 !important; }}
  .badge {{ padding: 2px 7px; border-radius: 10px; font-size: 11px; font-weight: 600; }}
  .badge-applied {{ background: #14532d; color: #86efac; }}
  .badge-rolled_back {{ background: #4c1d95; color: #d8b4fe; }}
  .badge-manual {{ background: #78350f; color: #fde68a; }}
  .sev-fatal {{ color: #f87171; font-weight: 700; }}
  .sev-cost {{ color: #fbbf24; font-weight: 600; }}
  .sev-delay {{ color: #94a3b8; }}
  .marker.active circle {{ stroke: #ffffff !important; stroke-width: {marker_r*0.4:.3f} !important; }}
  .legend {{ font-size: 12px; color: #94a3b8; margin-top: 8px; display: flex; gap: 14px; flex-wrap: wrap; }}
</style>
</head>
<body>
<header>
  <h1>{_esc(title)}</h1>
  <div class="kpi">
    <div class="card">修复前违例 <b>{s['before']['total']}</b> (fatal {s['before']['fatal']})</div>
    <div class="card">修复后违例 <b>{s['after']['total']}</b> (fatal {s['after']['fatal']})</div>
    <div class="card">安全应用 <b>{s['applied']}</b> / 回滚转人工 <b>{s['skipped']}</b></div>
    <div class="card">新增回归 <b>{s['regressions']}</b></div>
    <div class="card">落盘写回 <b>{wb_written}</b> / 待人工 <b>{wb_deferred}</b></div>
  </div>
</header>
<div class="layout">
  <div class="board-pane">
    <svg id="board-svg" viewBox="{vx0:.3f} {vy0:.3f} {vw:.3f} {vh:.3f}" preserveAspectRatio="xMidYMid meet">
      {"".join(svg_parts)}
    </svg>
    <div class="legend">
      <span>● 绿色=已自动修复</span>
      <span>● 紫色=安全门拦截回滚</span>
      <span>● 红色=致命待处理</span>
      <span>● 黄色=加价待确认</span>
      <span>（点击板面定位标或右侧表格双向高亮）</span>
    </div>
  </div>
  <div class="table-pane">
    <div class="filters">
      <select id="f-rule" onchange="applyFilter()"><option value="">全部规则</option>{rule_opts}</select>
      <select id="f-status" onchange="applyFilter()">
        <option value="">全部状态</option>
        <option value="applied">已自动应用</option>
        <option value="rolled_back">已拦截回滚</option>
        <option value="manual">转人工复核</option>
      </select>
      <select id="f-sev" onchange="applyFilter()">
        <option value="">全部级别</option>
        <option value="fatal">fatal</option>
        <option value="cost">cost</option>
        <option value="delay">delay</option>
      </select>
    </div>
    <div class="scroll">
      <table>
        <thead><tr><th>规则</th><th>级别</th><th>状态</th><th>对象</th><th>坐标 (mm)</th><th>修复前 → 后</th><th>动作 / 回滚原因</th></tr></thead>
        <tbody>{"".join(rows_html) if rows_html else '<tr><td colspan="7">无违例记录</td></tr>'}</tbody>
      </table>
    </div>
  </div>
</div>
<script>
function selectRow(idx) {{
  document.querySelectorAll('tr.active, .marker.active').forEach(el => el.classList.remove('active'));
  const tr = document.getElementById('row-' + idx);
  if (tr) {{ tr.classList.add('active'); tr.scrollIntoView({{behavior:'smooth', block:'nearest'}}); }}
  const mk = document.querySelector('.marker[data-idx="' + idx + '"]');
  if (mk) {{ mk.classList.add('active'); }}
}}
function applyFilter() {{
  const r = document.getElementById('f-rule').value;
  const st = document.getElementById('f-status').value;
  const sv = document.getElementById('f-sev').value;
  const match = el => (!r || el.dataset.rule === r) && (!st || el.dataset.status === st) && (!sv || el.dataset.sev === sv);
  document.querySelectorAll('tbody tr[data-idx]').forEach(el => {{ el.style.display = match(el) ? '' : 'none'; }});
  document.querySelectorAll('.marker').forEach(el => {{ el.style.display = match(el) ? '' : 'none'; }});
}}
</script>
</body>
</html>
"""


def write_fix_report_html(
    geo: Geometry,
    run: FixRun,
    path: str | Path,
    *,
    writeback: Any = None,
) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(render_fix_report_html(geo, run, writeback=writeback), encoding="utf-8", newline="\n")
    return p
