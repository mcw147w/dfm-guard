"""零安装、单文件离线 HTML 可视化工作台（WP1）。

把 dfm-guard 的离线扫描、自动修复前后对比、板边拼板 TOP-3 与面积成本估算
封装成单个零 CDN / 零网络请求的 HTML 文件（< 2 MB），双击即可打开：
  - 左侧：PCB 交互式矢量预览（外框 / 走线 / 焊盘 / 过孔 / 违例热点可点击定位）
  - 右侧：违例清单（规则 / 实测值 / 阈值 / 工艺依据 / 修复动作）+ 严重级筛选
  - 顶部：一键切换「修复前 / 修复后」
  - 底部：拼板 TOP-3 方案卡片（含内嵌 SVG 缩略图与面积估算免责声明）
"""

from __future__ import annotations

import html
import json
from pathlib import Path
from typing import Any

from . import __version__
from .config import load_config
from .epcb2 import parse_epcb2, to_geometry_dict
from .extractor import from_dict, from_json_file, load_geometry
from .local_context import extract_violation_context
from .models import Geometry, ScanResult, Severity
from .panelize import CutType, PanelSpec, recommend_panel_plans
from .pipeline import apply_fixes, run_with_fixes
from .reporter import render_panel_svg


def _load_geometry(path: str | Path) -> Geometry:
    p = Path(path)
    if p.suffix.lower() == ".epcb2":
        return from_dict(to_geometry_dict(parse_epcb2(p)))
    if p.suffix.lower() == ".eprj3" or p.is_dir():
        return load_geometry(project=str(p))
    return from_json_file(p)


def _pt_xy(pt: Any) -> tuple[float, float]:
    if hasattr(pt, "x") and hasattr(pt, "y"):
        return (float(pt.x), float(pt.y))
    return (float(pt[0]), float(pt[1]))


def _board_bounds(geo: Geometry) -> tuple[float, float, float, float]:
    pts = list(geo.board.outline or [])
    if not pts and geo.board.width > 0 and geo.board.height > 0:
        return (0.0, 0.0, geo.board.width, geo.board.height)
    xs = [_pt_xy(pt)[0] for pt in pts]
    ys = [_pt_xy(pt)[1] for pt in pts]
    for p in geo.pads:
        xs.extend([p.x - p.w / 2.0, p.x + p.w / 2.0])
        ys.extend([p.y - p.h / 2.0, p.y + p.h / 2.0])
    for v in geo.vias:
        xs.extend([v.x - v.pad / 2.0, v.x + v.pad / 2.0])
        ys.extend([v.y - v.pad / 2.0, v.y + v.pad / 2.0])
    for t in geo.tracks:
        for pt in (t.pts or []):
            px, py = _pt_xy(pt)
            xs.append(px)
            ys.append(py)
    if not xs or not ys:
        return (0.0, 0.0, 50.0, 40.0)
    return (min(xs), min(ys), max(xs), max(ys))


def _object_centers(geo: Geometry) -> dict[str, tuple[float, float]]:
    centers: dict[str, tuple[float, float]] = {}
    for p in geo.pads:
        centers[p.id] = (p.x, p.y)
    for v in geo.vias:
        centers[v.id] = (v.x, v.y)
    for t in geo.tracks:
        pts = t.pts or []
        if pts:
            xys = [_pt_xy(p) for p in pts]
            centers[t.id] = (sum(p[0] for p in xys) / len(xys), sum(p[1] for p in xys) / len(xys))
    for s in (getattr(geo, "silks", None) or []):
        centers[s.id] = (float(s.x), float(s.y))
    return centers


def _serialize_state(geo: Geometry, scan_res: ScanResult, fix_map: dict[str, str]) -> dict[str, Any]:
    minx, miny, maxx, maxy = _board_bounds(geo)
    centers = _object_centers(geo)

    # 控制单文件体积 < 2MB：对极大板截断可视化图元数量，保留全部违例热点
    pads = [
        {
            "id": p.id,
            "x": round(p.x, 3),
            "y": round(p.y, 3),
            "w": round(p.w, 3),
            "h": round(p.h, 3),
            "hole": round(p.hole_diameter or 0.0, 3),
            "net": p.net or "",
            "layer": p.layer or "top",
        }
        for p in geo.pads[:600]
    ]
    vias = [
        {
            "id": v.id,
            "x": round(v.x, 3),
            "y": round(v.y, 3),
            "pad_d": round(v.pad, 3),
            "drill_d": round(v.drill, 3),
            "net": v.net or "",
        }
        for v in geo.vias[:400]
    ]
    tracks = []
    for t in geo.tracks[:800]:
        pts = t.pts or []
        for i in range(len(pts) - 1):
            x1, y1 = _pt_xy(pts[i])
            x2, y2 = _pt_xy(pts[i + 1])
            tracks.append({
                "id": t.id,
                "x1": round(x1, 3),
                "y1": round(y1, 3),
                "x2": round(x2, 3),
                "y2": round(y2, 3),
                "w": round(t.width, 3),
                "layer": t.layer or "top",
            })
    outline = [[round(_pt_xy(pt)[0], 3), round(_pt_xy(pt)[1], 3)] for pt in (geo.board.outline or [])]

    violations = []
    ctx_budget = 30
    for idx, v in enumerate(scan_res.violations):
        if v.location is not None:
            cx, cy = _pt_xy(v.location)
        else:
            pts = [centers[oid] for oid in v.objects if oid in centers]
            if pts:
                cx = sum(p[0] for p in pts) / len(pts)
                cy = sum(p[1] for p in pts) / len(pts)
            else:
                cx = (minx + maxx) / 2.0
                cy = (miny + maxy) / 2.0
        hint = v.fix_hint or fix_map.get(v.objects[0] if v.objects else "") or (
            f"将 {', '.join(v.objects)} 调整至满足 ≥ {v.limit:.3f} mm"
            if v.limit is not None
            else "请结合工艺依据手动复核并调整几何参数"
        )
        local_ctx = None
        if ctx_budget > 0 and (v.severity == Severity.MORTAL or idx < 10):
            try:
                c = extract_violation_context(geo, v, radius_mm=3.0)
                raw_dirs = c.get("directions") or c.get("clearance_headroom_mm") or {}
                headroom_map = (
                    {d.get("direction", d.get("key", "?")): d.get("clearance_mm") for d in raw_dirs if isinstance(d, dict)}
                    if isinstance(raw_dirs, list)
                    else raw_dirs
                )
                local_ctx = {
                    "net_sensitivities": c.get("net_sensitivity") or c.get("net_sensitivities") or {},
                    "refdes": c.get("involved_components") or c.get("involved_refdes") or [],
                    "headroom": headroom_map,
                    "open_directions": c.get("open_directions") or [],
                    "guidance": c.get("agent_guidance_summary", ""),
                }
                ctx_budget -= 1
            except Exception:
                local_ctx = None
        violations.append(
            {
                "idx": idx + 1,
                "rule_id": v.rule_id,
                "severity": v.severity.value,
                "measured": round(v.measured, 4) if v.measured is not None else None,
                "limit": round(v.limit, 4) if v.limit is not None else None,
                "objects": list(v.objects),
                "message": v.message,
                "basis": v.basis,
                "fix_hint": hint,
                "x": round(cx, 3),
                "y": round(cy, 3),
                "local_context": local_ctx,
            }
        )

    summary = {
        "total": len(scan_res.violations),
        "fatal": sum(1 for v in scan_res.violations if v.severity == Severity.MORTAL),
        "cost": sum(1 for v in scan_res.violations if v.severity == Severity.COST),
        "delay": sum(1 for v in scan_res.violations if v.severity == Severity.DELAY),
    }
    return {
        "bounds": [round(minx, 3), round(miny, 3), round(maxx, 3), round(maxy, 3)],
        "outline": outline,
        "pads": pads,
        "vias": vias,
        "tracks": tracks,
        "violations": violations,
        "summary": summary,
    }


def build_workbench_data(
    geometry_path: str | Path,
    *,
    profile: str | None = None,
    qty: int = 30,
    panel_w: float = 250.0,
    panel_h: float = 250.0,
    rail: float = 5.0,
    cut: str = "vcut",
    thickness_mm: float = 1.6,
) -> dict[str, Any]:
    """运行完整扫描 + 自动修复 + 拼板 TOP-3，构造工作台内嵌 JSON 数据。"""
    p = Path(geometry_path)
    geo = _load_geometry(p)
    raw_layers = getattr(geo.board, "layer_stack", 2)
    layers = len(raw_layers) if isinstance(raw_layers, (list, tuple)) else int(raw_layers or 2)
    resolved_profile = profile or (
        "jlc_6layer" if layers >= 6 else ("jlc_4layer" if layers >= 4 else "jlc_default")
    )
    cfg = load_config(profile=resolved_profile)

    fix_run = run_with_fixes(geo, cfg)
    after_geo = apply_fixes(geo, fix_run.applied)[0] if fix_run.applied else geo
    fix_map: dict[str, str] = {}
    for fx in fix_run.before.fixes:
        desc = f"{fx.action} [{fx.target}] -> {fx.expect}" if fx.expect else f"{fx.action} [{fx.target}]"
        fix_map.setdefault(fx.target, desc)

    # 拼板依据设计板框，不能把器件包围盒或预览取整结果当作生产尺寸。
    board_w, board_h = geo.board.width, geo.board.height
    if board_w <= 0 or board_h <= 0:
        raise ValueError("无法确定单板尺寸")

    cut_enum = CutType(cut)
    spec = PanelSpec(
        max_w=panel_w,
        max_h=panel_h,
        rail=rail,
        cut=cut_enum,
        spacing=0.0 if cut_enum == CutType.VCUT else 1.6,
    )
    plans = recommend_panel_plans(
        board_w,
        board_h,
        spec,
        need_qty=qty,
        geo=after_geo,
        top_k=3,
        layers=layers,
        thickness_mm=thickness_mm,
        cfg=cfg,
    )

    panel_cards = []
    for idx, opt in enumerate(plans, start=1):
        svg = render_panel_svg(
            board_w,
            board_h,
            opt.packing,
            opt.spec,
            max_px=340,
            compact=True,
        )
        panel_cards.append(
            {
                "rank": idx,
                "label": opt.title,
                "grid": f"{opt.cols}×{opt.rows}（每拼 {opt.per_panel} 片）",
                "panel_size": f"{opt.panel_w:.1f}×{opt.panel_h:.1f} mm",
                "utilization_pct": round(opt.utilization * 100.0, 1),
                "cut": opt.cut,
                "special_100": bool(opt.within_100x100),
                "est_total_cny": round(opt.total_cost_cny, 2) if opt.total_cost_cny is not None else None,
                "est_unit_cny": round(opt.unit_cost_cny, 2) if opt.unit_cost_cny is not None else None,
                "panels_needed": int(opt.panels_needed),
                "dfm_ok": bool(opt.dfm_safe),
                "svg": svg,
            }
        )

    return {
        "version": __version__,
        "board_name": p.name,
        "profile": resolved_profile,
        "layers": layers,
        "board_w": board_w,
        "board_h": board_h,
        "qty": qty,
        "applied_fixes_count": len(fix_run.applied),
        "skipped_fixes_count": len(fix_run.skipped),
        "broken_nets": list(fix_run.broken_nets),
        "before": _serialize_state(geo, fix_run.before, fix_map),
        "after": _serialize_state(after_geo, fix_run.after, fix_map),
        "panel_plans": panel_cards,
        "cost_disclaimer": "以上费用为按嘉立创常规板材面积折算的参考估算，非最终下单到手价（未含特殊工艺/加急/运费）；实际报价请以嘉立创下单页为准。",
    }


def render_workbench_html(data: dict[str, Any]) -> str:
    """将工作台数据渲染为单个零外部依赖、零网络请求的离线 HTML 文件。"""
    # 转义 </script> 防止内嵌 JSON 提前闭合 script 标签
    embedded_json = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    title = html.escape(f"dfm-guard 离线 DFM 工作台 · {data['board_name']}")
    b_sum = data["before"]["summary"]
    a_sum = data["after"]["summary"]

    panel_html_parts = []
    for card in data["panel_plans"]:
        special_badge = (
            '<span class="pill pill-green">≤100×100 特价框</span>'
            if card["special_100"]
            else '<span class="pill pill-muted">标准拼板</span>'
        )
        price_txt = (
            f"估算总价 ¥{card['est_total_cny']:.2f}（单板约 ¥{card['est_unit_cny']:.2f}，需 {card['panels_needed']} 拼）"
            if card["est_total_cny"] is not None
            else "面积估算见明细"
        )
        panel_html_parts.append(
            f"""<article class="panel-card">
              <div class="panel-head">
                <strong>TOP-{card['rank']} · {html.escape(card['label'])}</strong>
                {special_badge}
              </div>
              <div class="panel-svg">{card['svg']}</div>
              <div class="panel-meta">
                <div>排布：<strong>{html.escape(card['grid'])}</strong> · 工艺：<code>{html.escape(card['cut'])}</code></div>
                <div>拼板尺寸：{html.escape(card['panel_size'])} · 利用率：<strong>{card['utilization_pct']}%</strong></div>
                <div>{html.escape(price_txt)}</div>
              </div>
            </article>"""
        )
    panel_section = "\n".join(panel_html_parts) or '<div class="empty">当前尺寸未生成可用拼板方案。</div>'

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title}</title>
<style>
  :root {{ --bg:#0b1220; --surface:#111c33; --card:#16233e; --border:#263759; --text:#e6edf7;
           --muted:#94a3b8; --accent:#38bdf8; --fatal:#ef4444; --cost:#f59e0b; --delay:#60a5fa; --ok:#10b981; }}
  * {{ box-sizing:border-box; }}
  body {{ margin:0; font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;
          background:var(--bg); color:var(--text); line-height:1.5; }}
  header {{ display:flex; flex-wrap:wrap; justify-content:space-between; align-items:center; gap:12px;
            padding:16px 24px; background:var(--surface); border-bottom:1px solid var(--border); }}
  .brand h1 {{ margin:0; font-size:19px; letter-spacing:0.2px; }}
  .brand .sub {{ font-size:12px; color:var(--muted); margin-top:2px; }}
  .toggle-group {{ display:flex; gap:8px; align-items:center; flex-wrap:wrap; }}
  button.tab {{ border:1px solid var(--border); background:var(--card); color:var(--text);
                padding:8px 14px; border-radius:8px; cursor:pointer; font-size:13px; font-weight:600; }}
  button.tab.active {{ background:var(--accent); color:#041225; border-color:var(--accent); }}
  .kpi-bar {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(145px,1fr)); gap:10px; padding:14px 24px 0; }}
  .kpi {{ background:var(--surface); border:1px solid var(--border); border-radius:10px; padding:10px 14px; }}
  .kpi .num {{ font-size:22px; font-weight:700; }}
  .kpi .lbl {{ font-size:12px; color:var(--muted); }}
  .workspace {{ display:grid; grid-template-columns:minmax(0,1.25fr) minmax(0,1fr); gap:16px; padding:16px 24px; }}
  @media (max-width:960px) {{ .workspace {{ grid-template-columns:1fr; }} }}
  .pane {{ background:var(--surface); border:1px solid var(--border); border-radius:12px; padding:14px; display:flex; flex-direction:column; min-height:460px; }}
  .pane-head {{ display:flex; justify-content:space-between; align-items:center; gap:8px; margin-bottom:10px; flex-wrap:wrap; }}
  .pane-head h2 {{ margin:0; font-size:15px; }}
  .svg-wrap {{ flex:1; background:#070d18; border:1px solid var(--border); border-radius:10px; overflow:hidden; position:relative; min-height:380px; }}
  #board-svg {{ width:100%; height:100%; min-height:380px; display:block; }}
  .hotspot {{ cursor:pointer; transition:transform .15s ease; }}
  .hotspot:hover circle.ring {{ stroke-width:0.6; }}
  .filters {{ display:flex; gap:6px; flex-wrap:wrap; }}
  .flt {{ border:1px solid var(--border); background:transparent; color:var(--muted); padding:4px 10px;
          border-radius:999px; font-size:12px; cursor:pointer; }}
  .flt.active {{ background:var(--card); color:var(--text); border-color:var(--accent); }}
  .vlist {{ flex:1; overflow-y:auto; max-height:440px; display:flex; flex-direction:column; gap:10px; padding-right:4px; }}
  .vcard {{ background:var(--card); border:1px solid var(--border); border-radius:10px; padding:10px 12px; cursor:pointer; font-size:13px; }}
  .vcard.selected {{ border-color:var(--accent); box-shadow:0 0 0 1px var(--accent); }}
  .vcard-top {{ display:flex; justify-content:space-between; align-items:center; gap:8px; margin-bottom:4px; }}
  .sev {{ font-size:11px; font-weight:700; padding:2px 7px; border-radius:5px; }}
  .sev-fatal {{ background:#7f1d1d; color:#fecaca; }}
  .sev-cost {{ background:#78350f; color:#fde68a; }}
  .sev-delay {{ background:#1e3a8a; color:#bfdbfe; }}
  .kv {{ font-size:12px; color:var(--muted); margin-top:4px; }}
  .hint {{ font-size:12px; color:#a7f3d0; margin-top:6px; background:#06281e; border:1px solid #0f5132; padding:5px 8px; border-radius:6px; }}
  .panel-sec {{ padding:0 24px 28px; }}
  .panel-sec h2 {{ font-size:16px; margin:6px 0 10px; }}
  .panel-grid {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(280px,1fr)); gap:14px; }}
  .panel-card {{ background:var(--surface); border:1px solid var(--border); border-radius:12px; padding:12px; }}
  .panel-head {{ display:flex; justify-content:space-between; align-items:center; gap:8px; margin-bottom:8px; font-size:13px; }}
  .panel-svg {{ background:#ffffff; border-radius:8px; padding:6px; text-align:center; overflow:hidden; }}
  .panel-svg svg {{ max-width:100%; height:auto; }}
  .panel-meta {{ font-size:12px; color:var(--muted); margin-top:8px; display:flex; flex-direction:column; gap:3px; }}
  .pill {{ font-size:11px; padding:2px 7px; border-radius:999px; font-weight:600; }}
  .pill-green {{ background:#064e3b; color:#a7f3d0; }}
  .pill-muted {{ background:#1e293b; color:#cbd5e1; }}
  .disclaimer {{ margin-top:10px; font-size:12px; color:var(--muted); }}
  .empty {{ padding:28px 12px; text-align:center; color:var(--ok); font-size:14px; }}
</style>
</head>
<body>
<header>
  <div class="brand">
    <h1>dfm-guard 离线 DFM 可视化工作台</h1>
    <div class="sub">工程：{html.escape(data['board_name'])} · {data['board_w']}×{data['board_h']} mm · {data['layers']} 层 · 预设 <code>{html.escape(data['profile'])}</code> · v{html.escape(data['version'])}</div>
  </div>
  <div class="toggle-group">
    <button id="btn-before" class="tab active" onclick="setMode('before')">修复前（{b_sum['total']} 项 / fatal {b_sum['fatal']}）</button>
    <button id="btn-after" class="tab" onclick="setMode('after')">修复后（{a_sum['total']} 项 / fatal {a_sum['fatal']}）</button>
  </div>
</header>

<section class="kpi-bar" id="kpi-bar"></section>

<main class="workspace">
  <section class="pane">
    <div class="pane-head">
      <h2>板图矢量预览与违例热点（点击热点联动右侧明细）</h2>
      <span style="font-size:12px;color:var(--muted)">红=Fatal · 黄=Cost · 蓝=Delay</span>
    </div>
    <div class="svg-wrap">
      <svg id="board-svg" xmlns="http://www.w3.org/2000/svg"></svg>
    </div>
  </section>

  <section class="pane">
    <div class="pane-head">
      <h2>违例清单与修复建议</h2>
      <div class="filters">
        <button class="flt active" data-sev="all" onclick="setSev('all')">全部</button>
        <button class="flt" data-sev="fatal" onclick="setSev('fatal')">Fatal</button>
        <button class="flt" data-sev="cost" onclick="setSev('cost')">Cost</button>
        <button class="flt" data-sev="delay" onclick="setSev('delay')">Delay</button>
      </div>
    </div>
    <div id="vlist" class="vlist"></div>
  </section>
</main>

<section class="panel-sec">
  <h2>拼板 TOP-3 推荐（目标数量 {data['qty']} 片 · 联动板边 DFM）</h2>
  <div class="panel-grid">
    {panel_section}
  </div>
  <p class="disclaimer">提示：{html.escape(data['cost_disclaimer'])}（单文件离线生成，零外部 CDN / 零网络请求。）</p>
</section>

<script id="workbench-data" type="application/json">{embedded_json}</script>
<script>
const DATA = JSON.parse(document.getElementById('workbench-data').textContent);
let MODE = 'before';
let SEV_FILTER = 'all';
let SELECTED_IDX = null;

function esc(s) {{
  return String(s == null ? '' : s)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
}}

function sevColor(sev) {{
  if (sev === 'fatal') return '#ef4444';
  if (sev === 'cost') return '#f59e0b';
  return '#60a5fa';
}}

function setMode(m) {{
  MODE = m;
  SELECTED_IDX = null;
  document.getElementById('btn-before').classList.toggle('active', m === 'before');
  document.getElementById('btn-after').classList.toggle('active', m === 'after');
  render();
}}

function setSev(sev) {{
  SEV_FILTER = sev;
  document.querySelectorAll('.flt').forEach(b => b.classList.toggle('active', b.dataset.sev === sev));
  render();
}}

function selectViolation(idx) {{
  SELECTED_IDX = idx;
  render();
  const el = document.querySelector(`.vcard[data-idx="${{idx}}"]`);
  if (el) el.scrollIntoView({{ behavior: 'smooth', block: 'nearest' }});
}}

function render() {{
  const st = DATA[MODE];
  const s = st.summary;
  document.getElementById('kpi-bar').innerHTML = `
    <div class="kpi"><div class="num" style="color:${{s.fatal ? '#ef4444' : '#10b981'}}">${{s.fatal}}</div><div class="lbl">Fatal 阻断项</div></div>
    <div class="kpi"><div class="num" style="color:#f59e0b">${{s.cost}}</div><div class="lbl">Cost 加价项</div></div>
    <div class="kpi"><div class="num" style="color:#60a5fa">${{s.delay}}</div><div class="lbl">Delay 延误/确认项</div></div>
    <div class="kpi"><div class="num" style="color:#10b981">${{DATA.applied_fixes_count}}</div><div class="lbl">自动修复已应用</div></div>
    <div class="kpi"><div class="num">${{DATA.broken_nets.length}}</div><div class="lbl">连通性门禁断网数</div></div>
  `;

  const visible = st.violations.filter(v => SEV_FILTER === 'all' || v.severity === SEV_FILTER);
  renderSvg(st, visible);
  renderList(visible);
}}

function renderSvg(st, visible) {{
  const [minx, miny, maxx, maxy] = st.bounds;
  const w = Math.max(10, maxx - minx);
  const h = Math.max(10, maxy - miny);
  const pad = Math.max(w, h) * 0.08;
  const svg = document.getElementById('board-svg');
  svg.setAttribute('viewBox', `${{minx - pad}} ${{miny - pad}} ${{w + pad * 2}} ${{h + pad * 2}}`);

  const parts = [];
  if (st.outline && st.outline.length >= 3) {{
    const pts = st.outline.map(p => `${{p[0]}},${{p[1]}}`).join(' ');
    parts.push(`<polygon points="${{pts}}" fill="#0f291e" stroke="#22c55e" stroke-width="${{Math.max(0.2, w * 0.004)}}"/>`);
  }} else {{
    parts.push(`<rect x="${{minx}}" y="${{miny}}" width="${{w}}" height="${{h}}" fill="#0f291e" stroke="#22c55e" stroke-width="${{Math.max(0.2, w * 0.004)}}"/>`);
  }}

  for (const t of st.tracks) {{
    const col = String(t.layer).includes('bot') ? '#3b82f6' : '#f97316';
    parts.push(`<line x1="${{t.x1}}" y1="${{t.y1}}" x2="${{t.x2}}" y2="${{t.y2}}" stroke="${{col}}" stroke-width="${{Math.max(0.12, t.w)}}" stroke-linecap="round" opacity="0.85"/>`);
  }}
  for (const p of st.pads) {{
    parts.push(`<rect x="${{p.x - p.w/2}}" y="${{p.y - p.h/2}}" width="${{p.w}}" height="${{p.h}}" rx="${{Math.min(p.w,p.h)*0.15}}" fill="#eab308" opacity="0.9"/>`);
    if (p.hole > 0) {{
      parts.push(`<circle cx="${{p.x}}" cy="${{p.y}}" r="${{p.hole/2}}" fill="#070d18"/>`);
    }}
  }}
  for (const v of st.vias) {{
    parts.push(`<circle cx="${{v.x}}" cy="${{v.y}}" r="${{v.pad_d/2}}" fill="#38bdf8" opacity="0.85"/>`);
    parts.push(`<circle cx="${{v.x}}" cy="${{v.y}}" r="${{v.drill_d/2}}" fill="#070d18"/>`);
  }}

  const rBase = Math.max(0.8, Math.min(w, h) * 0.032);
  for (const v of visible) {{
    const col = sevColor(v.severity);
    const active = SELECTED_IDX === v.idx;
    const r = active ? rBase * 1.45 : rBase;
    parts.push(`
      <g class="hotspot" onclick="selectViolation(${{v.idx}})">
        <circle class="ring" cx="${{v.x}}" cy="${{v.y}}" r="${{r}}" fill="${{col}}" fill-opacity="${{active ? 0.35 : 0.18}}" stroke="${{col}}" stroke-width="${{Math.max(0.18, rBase * 0.22)}}"/>
        <circle cx="${{v.x}}" cy="${{v.y}}" r="${{r * 0.28}}" fill="${{col}}"/>
        <title>#${{v.idx}} ${{esc(v.rule_id)}}: ${{esc(v.message)}}</title>
      </g>
    `);
  }}
  svg.innerHTML = parts.join('');
}}

function renderHeadroom(v) {{
  const hr = v.local_context && v.local_context.headroom;
  if (!hr || typeof hr !== 'object') return '';
  const order = ['右 (+X)', '左 (-X)', '上 (+Y)', '下 (-Y)'];
  const items = Object.entries(hr)
    .filter(([, val]) => val != null && isFinite(Number(val)))
    .sort((a, b) => {{
      const ia = order.indexOf(a[0]);
      const ib = order.indexOf(b[0]);
      return (ia < 0 ? 99 : ia) - (ib < 0 ? 99 : ib);
    }});
  if (!items.length) return '';
  const chips = items.map(([k, val]) => {{
    const num = Number(val);
    const col = num >= 0.30 ? '#34d399' : (num >= 0.15 ? '#fbbf24' : '#f87171');
    return `<span style="display:inline-block;margin:2px 4px 0 0;padding:1px 7px;border-radius:999px;border:1px solid ${{col}};color:${{col}};font-size:11px">${{esc(k)}} ${{num.toFixed(2)}}mm</span>`;
  }}).join('');
  return `<div class="kv" style="margin-top:6px">3mm 四向净空：${{chips}}</div>`;
}}

function renderList(visible) {{
  const box = document.getElementById('vlist');
  if (!visible.length) {{
    box.innerHTML = '<div class="empty">当前视图下 0 项违例，符合所选嘉立创工艺边界。</div>';
    return;
  }}
  box.innerHTML = visible.map(v => `
    <div class="vcard ${{SELECTED_IDX === v.idx ? 'selected' : ''}}" data-idx="${{v.idx}}" onclick="selectViolation(${{v.idx}})">
      <div class="vcard-top">
        <strong>#${{v.idx}} ${{esc(v.rule_id)}}</strong>
        <span class="sev sev-${{esc(v.severity)}}">${{esc(v.severity.toUpperCase())}}</span>
      </div>
      <div>${{esc(v.message)}}</div>
      <div class="kv">实测：${{v.measured != null ? v.measured + ' mm' : '-'}} · 阈值：${{v.limit != null ? v.limit + ' mm' : '-'}} · 对象：<code>${{esc(v.objects.join(', '))}}</code></div>
      <div class="kv">工艺依据：${{esc(v.basis)}}</div>
      <div class="hint">修复建议：${{esc(v.fix_hint)}}</div>
      ${{renderHeadroom(v)}}
      ${{v.local_context && v.local_context.guidance ? `<div class="kv" style="margin-top:6px;padding:6px 8px;background:#0a1d2b;border:1px solid #1e3a5f;border-radius:6px;color:#bae6fd">3mm 物理拓扑护栏：${{esc(v.local_context.guidance)}}</div>` : ''}}
    </div>
  `).join('');
}}

render();
</script>
</body>
</html>
"""


def write_workbench_html(
    geometry_path: str | Path,
    out_path: str | Path,
    *,
    profile: str | None = None,
    qty: int = 30,
    panel_w: float = 250.0,
    panel_h: float = 250.0,
    rail: float = 5.0,
    cut: str = "vcut",
    thickness_mm: float = 1.6,
) -> tuple[Path, dict[str, Any]]:
    data = build_workbench_data(
        geometry_path,
        profile=profile,
        qty=qty,
        panel_w=panel_w,
        panel_h=panel_h,
        rail=rail,
        cut=cut,
        thickness_mm=thickness_mm,
    )
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render_workbench_html(data), encoding="utf-8", newline="\n")
    return out, data
