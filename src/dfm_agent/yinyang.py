"""阴阳拼（Yin-Yang Panelization）双面 SMT 省钢网求解与工程图渲染。

## 工业原理（双面贴片降本核心）
双面贴片 PCBA 若采用常规同面顺拼，需要开 **2 张钢网**（Top + Bottom）并经历 **2 次 SMT 换线开机**；
采用 **阴阳拼（同一拼板内 TOP 与 BOTTOM 严格 1:1 镜像成对排布）** 后：
  - 仅需开 **1 张合拼钢网**（直接省 1 张钢网费，嘉立创公开档位约 ¥120/张）；
  - 仅需 **1 次 SMT 贴片程序换线**（省 1 次工程开机/换线成本，保守估算 ¥80/次，换线工时减半）；
  - 必须配 **≥5mm 工艺边 + 不对称 L 形 Mark 点** 防止贴片机翻转识别出错。
"""

from __future__ import annotations

import html
from dataclasses import dataclass, field
from typing import Any

from .multi_panel import thickness_max_panel_mm
from .panelize import JLC_SPECIAL_MAX_MM, PanelSpec, solve_grid


@dataclass
class YinYangSlot:
    """阴阳拼中单个子板位（标记 TOP 正面 / BOTTOM 反面镜像）。"""

    index: int
    row: int
    col: int
    x: float
    y: float
    w: float
    h: float
    rotated: bool
    side: str          # "TOP" | "BOTTOM"

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "row": self.row,
            "col": self.col,
            "x": round(self.x, 3),
            "y": round(self.y, 3),
            "w": round(self.w, 3),
            "h": round(self.h, 3),
            "rotated": self.rotated,
            "side": self.side,
        }


@dataclass
class YinYangResult:
    """阴阳拼求解结果与 SMT 钢网/换线降本账本。"""

    ok: bool
    board_w: float = 0.0
    board_h: float = 0.0
    panel_w: float = 0.0
    panel_h: float = 0.0
    rail: float = 5.0
    spacing: float = 0.0
    cut: str = "vcut"
    pairs: int = 0
    total_units: int = 0
    symmetry_axis: str = "vertical"   # "vertical" (左右镜像) | "horizontal" (上下镜像)
    utilization: float = 0.0
    within_100x100: bool = False
    slots: list[YinYangSlot] = field(default_factory=list)
    smt_savings: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "reason": self.reason,
            "board_w": round(self.board_w, 3),
            "board_h": round(self.board_h, 3),
            "panel_w": round(self.panel_w, 3),
            "panel_h": round(self.panel_h, 3),
            "rail": round(self.rail, 3),
            "spacing": round(self.spacing, 3),
            "cut": self.cut,
            "pairs": self.pairs,
            "total_units": self.total_units,
            "symmetry_axis": self.symmetry_axis,
            "utilization": round(self.utilization, 4),
            "within_100x100": self.within_100x100,
            "smt_savings": dict(self.smt_savings),
            "warnings": list(self.warnings),
            "slots": [s.to_dict() for s in self.slots],
        }


def solve_yin_yang(
    board_w: float,
    board_h: float,
    spec: PanelSpec,
    thickness_mm: float = 1.6,
    stencil_cost_cny: float = 120.0,
    smt_setup_cny: float = 80.0,
) -> YinYangResult:
    """求解双面 SMT 阴阳拼排布（严格 1:1 TOP/BOTTOM 镜像成对）。"""
    pack = solve_grid(board_w, board_h, spec)
    if not pack.ok or pack.total < 2:
        return YinYangResult(
            ok=False,
            board_w=board_w,
            board_h=board_h,
            reason="可用区不足以容纳至少 1 对（2 片）阴阳拼子板",
        )

    # 展开网格坐标，强制保持偶数片（严格 TOP/BOTTOM 1:1 配对）
    raw_slots: list[tuple[int, int, float, float, float, float, bool]] = []
    y_cursor = spec.rail
    for r_idx, row in enumerate(pack.rows):
        x_cursor = spec.rail
        for c_idx in range(row.count):
            raw_slots.append((
                r_idx, c_idx,
                x_cursor, y_cursor,
                row.board_w, row.board_h,
                row.rotated,
            ))
            x_cursor += row.board_w + spec.spacing
        y_cursor += row.board_h + spec.spacing

    # 保证严格 180° 旋转/镜像钢网对称：若多列且列数为奇数，裁剪最后一列以保持偶数列镜像对称
    max_cols_init = max((s[1] for s in raw_slots), default=0) + 1
    if max_cols_init >= 3 and max_cols_init % 2 == 1:
        even_cols = max_cols_init - 1
        raw_slots = [s for s in raw_slots if s[1] < even_cols]

    # 若总片数仍为奇数（例如单列奇数行），裁掉最后 1 片保证 1:1 严格成对
    if len(raw_slots) % 2 == 1:
        raw_slots = raw_slots[:-1]

    max_cols = max((s[1] for s in raw_slots), default=0) + 1
    sym_axis = "vertical" if max_cols >= 2 else "horizontal"

    # 优先按列/行镜像，若奇数列导致配对不均则使用棋盘交替或顺序配对，严格保证 TOP == BOTTOM
    sides = [
        ("TOP" if (c_idx % 2 == 0) else "BOTTOM")
        if sym_axis == "vertical"
        else ("TOP" if (r_idx % 2 == 0) else "BOTTOM")
        for r_idx, c_idx, *_ in raw_slots
    ]
    if sides.count("TOP") != sides.count("BOTTOM"):
        sides = ["TOP" if ((r_idx + c_idx) % 2 == 0) else "BOTTOM" for r_idx, c_idx, *_ in raw_slots]
    if sides.count("TOP") != sides.count("BOTTOM"):
        sides = ["TOP" if (i % 2 == 0) else "BOTTOM" for i in range(len(raw_slots))]

    slots: list[YinYangSlot] = []
    for idx, ((r_idx, c_idx, x, y, uw, uh, rot), side) in enumerate(zip(raw_slots, sides)):
        slots.append(YinYangSlot(
            index=idx + 1,
            row=r_idx,
            col=c_idx,
            x=round(x, 3),
            y=round(y, 3),
            w=round(uw, 3),
            h=round(uh, 3),
            rotated=rot,
            side=side,
        ))

    # 重新统计实际包络尺寸
    inner_w = max(s.x + s.w for s in slots) - spec.rail
    inner_h = max(s.y + s.h for s in slots) - spec.rail
    pw = round(inner_w + 2 * spec.rail, 3)
    ph = round(inner_h + 2 * spec.rail, 3)
    board_area = sum(s.w * s.h for s in slots)
    panel_area = pw * ph
    util = round(board_area / panel_area, 4) if panel_area > 0 else 0.0
    within_100 = (pw <= JLC_SPECIAL_MAX_MM + 1e-6 and ph <= JLC_SPECIAL_MAX_MM + 1e-6)

    warnings = list(spec.validate())
    if spec.rail < 5.0 - 1e-6:
        warnings.append(
            f"阴阳拼用于双面 SMT 贴片，工艺边 {spec.rail}mm < 建议 5.0mm（需预留轨道与 L 形防反 Mark 点）"
        )
    if spec.cut.value == "vcut" and thickness_mm < 0.6 - 1e-6:
        warnings.append(
            f"板厚 {thickness_mm}mm < 0.6mm，嘉立创工艺不支持 V-CUT（易割断/变形），需改用邮票孔（STAMP）分板"
        )
    t_max = thickness_max_panel_mm(thickness_mm)
    if pw > t_max + 1e-6 or ph > t_max + 1e-6:
        warnings.append(
            f"板厚 {thickness_mm}mm 对应嘉立创拼板建议上限为 {t_max:.0f}×{t_max:.0f}mm（防过回流焊翘曲）"
        )

    pairs = len(slots) // 2
    normal_cost = round(2 * stencil_cost_cny + 2 * smt_setup_cny, 2)
    yy_cost = round(stencil_cost_cny + smt_setup_cny, 2)
    saving = round(normal_cost - yy_cost, 2)

    return YinYangResult(
        ok=True,
        board_w=board_w,
        board_h=board_h,
        panel_w=pw,
        panel_h=ph,
        rail=spec.rail,
        spacing=spec.spacing,
        cut=spec.cut.value,
        pairs=pairs,
        total_units=len(slots),
        symmetry_axis=sym_axis,
        utilization=util,
        within_100x100=within_100,
        slots=slots,
        smt_savings={
            "normal_stencils": 2,
            "yinyang_stencils": 1,
            "stencils_saved": 1,
            "normal_smt_setups": 2,
            "yinyang_smt_setups": 1,
            "normal_tooling_cny": normal_cost,
            "yinyang_tooling_cny": yy_cost,
            "saving_cny": saving,
            "changeover_reduction_pct": 50.0,
            "note": "按单张钢网 ¥120 + 单次换线开机 ¥80 保守估算；仅适用于正反面器件高度与回流温度兼容的双面板",
        },
        warnings=warnings,
    )


def render_yin_yang_svg(res: YinYangResult, max_px: int = 560) -> str:
    """将阴阳拼结果渲染为等比例内联 SVG（绿=TOP 正面，蓝=BOTTOM 反面镜像，含对称翻转轴与 L 形 Mark 点）。"""
    if not res.ok or not res.slots:
        return (
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 320 100" width="100%" height="100">'
            '<rect x="2" y="2" width="316" height="96" rx="8" fill="#fff5f5" stroke="#ef9a9a"/>'
            '<text x="160" y="54" text-anchor="middle" fill="#c62828" font-size="13">'
            '无法生成阴阳拼排布</text></svg>'
        )

    pw, ph = res.panel_w, res.panel_h
    margin = 54.0
    usable_px = max(160.0, float(max_px) - 2 * margin)
    scale = min(usable_px / pw, usable_px / ph)
    draw_w, draw_h = pw * scale, ph * scale
    svg_w, svg_h = draw_w + 2 * margin, draw_h + 2 * margin + 24.0
    ox, oy = margin, margin

    parts: list[str] = [
        f'<svg id="yinyang-svg" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {svg_w:.1f} {svg_h:.1f}" '
        f'style="width:100%;max-width:{int(svg_w)}px;height:auto;display:block;margin:0 auto">',
        f'<rect x="{ox:.2f}" y="{oy:.2f}" width="{draw_w:.2f}" height="{draw_h:.2f}" '
        f'rx="3" fill="#e6eee8" stroke="#4b6b53" stroke-width="1.6"/>',
    ]

    # 工艺边 4 定位孔 + 3 L 形防反 Mark 点
    if res.rail >= 3.0:
        c_off = res.rail * scale * 0.5
        hole_r = max(2.2, 1.0 * scale)
        mark_r = max(1.6, 0.5 * scale)
        for cx, cy in [
            (ox + c_off, oy + c_off),
            (ox + draw_w - c_off, oy + c_off),
            (ox + c_off, oy + draw_h - c_off),
            (ox + draw_w - c_off, oy + draw_h - c_off),
        ]:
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

    # TOP (绿) / BOTTOM (蓝镜像) 子板
    for s in res.slots:
        bx = ox + s.x * scale
        by = oy + draw_h - (s.y + s.h) * scale
        bw_px, bh_px = s.w * scale, s.h * scale
        if s.side == "TOP":
            fill, stroke, tag = "#cfead4", "#1b5e20", f"#{s.index} TOP"
        else:
            fill, stroke, tag = "#cde7f5", "#0277bd", f"#{s.index} BOT ⇄"
        parts.append(
            f'<rect x="{bx:.2f}" y="{by:.2f}" width="{bw_px:.2f}" height="{bh_px:.2f}" '
            f'fill="{fill}" stroke="{stroke}" stroke-width="1.4"/>'
        )
        if bw_px >= 28 and bh_px >= 18:
            parts.append(
                f'<text x="{bx + bw_px / 2:.2f}" y="{by + bh_px / 2 + 4:.2f}" '
                f'text-anchor="middle" fill="{stroke}" font-size="10.5" font-weight="700">'
                f'{html.escape(tag)}</text>'
            )

    # 对称翻转轴线
    if res.symmetry_axis == "vertical":
        ax = ox + draw_w / 2.0
        parts.append(
            f'<line x1="{ax:.2f}" y1="{oy - 8:.2f}" x2="{ax:.2f}" y2="{oy + draw_h + 8:.2f}" '
            f'stroke="#7b1fa2" stroke-width="1.4" stroke-dasharray="5,3"/>'
        )
    else:
        ay = oy + draw_h / 2.0
        parts.append(
            f'<line x1="{ox - 8:.2f}" y1="{ay:.2f}" x2="{ox + draw_w + 8:.2f}" y2="{ay:.2f}" '
            f'stroke="#7b1fa2" stroke-width="1.4" stroke-dasharray="5,3"/>'
        )

    dim_y = oy - 16.0
    parts.append(
        f'<line x1="{ox:.2f}" y1="{dim_y:.2f}" x2="{ox + draw_w:.2f}" y2="{dim_y:.2f}" stroke="#37474f"/>'
        f'<text x="{ox + draw_w / 2:.2f}" y="{dim_y - 5:.2f}" text-anchor="middle" '
        f'fill="#1f2328" font-size="11.5" font-weight="600">{pw:.1f} × {ph:.1f} mm ({res.pairs} 对阴阳拼)</text>'
    )
    leg_y = oy + draw_h + 24.0
    parts.append(
        f'<text x="{ox + draw_w / 2:.2f}" y="{leg_y:.2f}" text-anchor="middle" '
        f'fill="#57606a" font-size="10.5">绿: TOP 正面 · 蓝: BOTTOM 镜像反面 · 紫虚线: 180° 翻转对称轴 · 金点: L形防反 Mark 点</text>'
    )
    parts.append("</svg>")
    return "".join(parts)


def render_yin_yang_html(res: YinYangResult, title: str = "dfm-guard · 双面 SMT 阴阳拼工程报告") -> str:
    """生成零依赖单文件阴阳拼 HTML 工程报告。"""
    svg = render_yin_yang_svg(res)
    sv = res.smt_savings or {}
    warn_li = "".join(f"<li>{html.escape(w)}</li>" for w in res.warnings) or "<li>已满足双面 SMT 阴阳拼工艺边与对称翻转规范</li>"
    rows = "".join(
        f"<tr><td>#{s.index}</td><td><strong>{s.side}</strong></td>"
        f"<td>({s.x:.1f}, {s.y:.1f})</td><td>{s.w:.1f} × {s.h:.1f} mm</td>"
        f"<td>{'↻90°' if s.rotated else '0°'}</td></tr>"
        for s in res.slots
    )
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>{html.escape(title)}</title>
<style>
  body {{ margin:0; padding:28px; background:#f6f8fa; font-family:-apple-system,"Segoe UI","Microsoft YaHei",sans-serif; color:#1f2328; }}
  .wrap {{ max-width:1080px; margin:0 auto; }}
  .cards {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(160px,1fr)); gap:12px; margin:18px 0; }}
  .card {{ background:#fff; border:1px solid #e3e8ee; border-radius:10px; padding:14px; text-align:center; }}
  .cv {{ font-size:22px; font-weight:700; }}
  .cl {{ font-size:12px; color:#6b7785; margin-top:4px; }}
  section {{ background:#fff; border:1px solid #e3e8ee; border-radius:10px; padding:18px; margin-bottom:16px; }}
  h2 {{ font-size:15px; margin:0 0 12px; padding-bottom:8px; border-bottom:1px solid #e3e8ee; }}
  table {{ width:100%; border-collapse:collapse; font-size:12.5px; }}
  th {{ text-align:left; padding:7px 8px; background:#f0f3f6; border-bottom:1px solid #e3e8ee; }}
  td {{ padding:7px 8px; border-bottom:1px solid #eef1f4; }}
  .foot {{ text-align:center; font-size:12px; color:#6b7785; margin-top:20px; }}
</style>
</head>
<body>
<div class="wrap">
  <h1>{html.escape(title)}</h1>
  <div class="cards">
    <div class="card"><div class="cv">{res.panel_w:.1f}×{res.panel_h:.1f}</div><div class="cl">阴阳拼外框 (mm)</div></div>
    <div class="card"><div class="cv" style="color:#2e7d32">{res.pairs} 对 ({res.total_units} 片)</div><div class="cl">TOP/BOTTOM 1:1 成对</div></div>
    <div class="card"><div class="cv" style="color:#1565c0">省 ¥{sv.get('saving_cny', 0):.0f}</div><div class="cl">省 1 张钢网 + 1 次换线</div></div>
    <div class="card"><div class="cv">{res.utilization*100:.1f}%</div><div class="cl">整板材料利用率</div></div>
  </div>
  <section>
    <h2>阴阳拼工程图（TOP / BOTTOM 镜像配对）</h2>
    {svg}
  </section>
  <section>
    <h2>工艺校核与 SMT 钢网成本对比</h2>
    <ul>{warn_li}</ul>
    <p style="font-size:12.5px;color:#57606a">{html.escape(sv.get('note', ''))}</p>
    <table><tr><th>编号</th><th>贴片面</th><th>坐标 (mm)</th><th>占宽 × 占高</th><th>旋转</th></tr>{rows}</table>
  </section>
  <div class="foot">dfm-guard · 双面 SMT 阴阳拼求解器 · #嘉立创EDA AI生态热身赛</div>
</div>
</body>
</html>
"""
