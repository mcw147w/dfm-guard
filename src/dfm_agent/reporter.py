"""报告渲染：JSON + 单文件 HTML 仪表盘（离线可看，无外部依赖）。"""

from __future__ import annotations

import html
import json
from pathlib import Path
from typing import Any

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
    p.write_text(render_html(result, title), encoding="utf-8")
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
    paths["html"].write_text(render_fix_html(run, title), encoding="utf-8")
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
            f'<tr>'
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

  <section>
    <h2>修复方案（自动 {auto} 条 / 人工 {manual} 条 · 自动率 {fix_rate:.1f}%）</h2>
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
</body>
</html>
"""
