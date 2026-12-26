"""阴阳拼（Yin-Yang Panelization）双面 SMT 省钢网求解与工程图渲染。

方案只描述板位、正反面与坐标映射。共用钢网取决于器件和工艺兼容性。
外框、钻孔和机械层文件不含完整铜层、阻焊、装配或生产审签。
"""

from __future__ import annotations

import html
import math
from dataclasses import dataclass, field
from typing import Any

from .multi_panel import thickness_max_panel_mm
from .panel_guide import render_guide
from .panelize import (CutType, JLC_SPECIAL_MAX_MM, PackingResult, PanelSpec, PanelDfmCheck,
                       _make_uniform_packing, _row_capacity, check_panel_dfm)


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
    mate: int = 0
    # x' = a*x + b*y + tx, y' = c*x + d*y + ty. Source and panel in mm, Y up.
    transform: tuple[float, ...] = ()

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
            "mate": self.mate,
            "transform": [round(t, 9) for t in self.transform],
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
    dfm_check: PanelDfmCheck | None = None
    quantity: dict[str, int] = field(default_factory=dict)

    def native_grid(self, spec: PanelSpec) -> PackingResult:
        """只允许能由原生 PANELIZE 偶行或偶列翻面精确表达的阵列。"""
        if not self.ok or not self.slots or self.symmetry_axis not in ("vertical", "horizontal"):
            raise ValueError(self.reason or "没有可写回的阴阳拼阵列")
        rows = max(s.row for s in self.slots) + 1
        cols = max(s.col for s in self.slots) + 1
        vertical = self.symmetry_axis == "vertical"
        if ((cols if vertical else rows) % 2 or rows * cols != len(self.slots)
                or self.total_units != len(self.slots)):
            raise ValueError("翻面方向必须完整成对")
        for i, s in enumerate(self.slots):
            r, c = divmod(i, cols)
            top = (c if vertical else r) % 2 == 0
            if (s.rotated or (s.row, s.col) != (r, c)
                    or s.side != ("TOP" if top else "BOTTOM")):
                raise ValueError("只支持与原板同向、逐行或逐列交替翻面的阵列")
        pack = _make_uniform_packing(self.board_w, self.board_h, rows, cols, False, spec)
        if (pack.panel_w, pack.panel_h) != (self.panel_w, self.panel_h):
            raise ValueError("阴阳拼规格与原生阵列尺寸不一致")
        return pack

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
            "dfm_check": self.dfm_check.to_dict() if self.dfm_check else None,
            "quantity": self.quantity,
        }


def solve_yin_yang(
    board_w: float,
    board_h: float,
    spec: PanelSpec,
    thickness_mm: float = 1.6,
    stencil_cost_cny: float = 120.0,
    smt_setup_cny: float = 80.0,
    cfg: dict[str, Any] | None = None,
    *,
    geo: Any | None = None,
    panel_facts: dict[str, Any] | None = None,
    qty: int = 0,
) -> YinYangResult:
    """求解双面 SMT 阴阳拼排布（严格 1:1 TOP/BOTTOM 镜像成对）。"""
    def reject(reason):
        return YinYangResult(ok=False, board_w=board_w, board_h=board_h, reason=reason)

    sizes = (board_w, board_h, spec.max_w, spec.max_h, thickness_mm)
    nonneg = (spec.rail, spec.spacing, stencil_cost_cny, smt_setup_cny)
    if any(not math.isfinite(x) or x <= 0 for x in sizes) or any(
        not math.isfinite(x) or x < 0 for x in nonneg
    ) or type(qty) is not int or qty < 0:
        return reject("尺寸或板厚须为正数，间距、工艺边、估算费用与需求数量不能为负")
    # A common lattice avoids through-cuts crossing an adjacent rotated board.
    # On each axis the largest even extent is optimal for that orientation.
    candidates = []
    for rotated in ([False, True] if spec.allow_rotate and board_w != board_h else [False]):
        uw, uh = (board_h, board_w) if rotated else (board_w, board_h)
        cols = _row_capacity(spec.max_w - 2 * spec.rail, uw, spec.spacing)
        rows = _row_capacity(spec.max_h - 2 * spec.rail, uh, spec.spacing)
        for axis, nx, ny in (("vertical", cols - cols % 2, rows),
                             ("horizontal", cols, rows - rows % 2)):
            if not nx or not ny:
                continue
            pw = 2 * spec.rail + nx * uw + (nx - 1) * spec.spacing
            ph = 2 * spec.rail + ny * uh + (ny - 1) * spec.spacing
            size_ok = (spec.cut != CutType.VCUT or
                       spec.vcut_min_panel <= min(pw, ph) <= max(pw, ph) <= spec.vcut_max_panel)
            score = (size_ok, nx * ny, -round(pw * ph, 6), not rotated, axis == "vertical")
            candidates.append((score, nx, ny, rotated, axis))
    if not candidates:
        return reject("可用区不足以容纳至少 1 对（2 片）阴阳拼子板")
    _, nx, ny, rotated, sym_axis = max(candidates)
    if nx * ny > 100_000:
        return reject("阴阳拼板位超过 100000，请核实尺寸单位")
    pack = _make_uniform_packing(board_w, board_h, ny, nx, rotated, spec)
    pw, ph = pack.panel_w, pack.panel_h
    uw, uh = pack.rows[0].board_w, pack.rows[0].board_h
    slots: list[YinYangSlot] = []
    for r in range(ny):
        for c in range(nx):
            x = spec.rail + c * (uw + spec.spacing)
            y = spec.rail + r * (uh + spec.spacing)
            mr, mc = (r, nx - 1 - c) if sym_axis == "vertical" else (ny - 1 - r, c)
            idx = r * nx + c + 1
            mate = mr * nx + mc + 1
            # 原生 PANELIZE 翻转偶数列或行。偶数跨度上，镜面对位必定异侧。
            top = (c if sym_axis == "vertical" else r) % 2 == 0
            a, b, tx, d, e, ty = (0, -1, uw, 1, 0, 0) if rotated else (1, 0, 0, 0, 1, 0)
            if not top:
                if sym_axis == "vertical":
                    a, b, tx = -a, -b, uw - tx
                else:
                    d, e, ty = -d, -e, uh - ty
            slots.append(YinYangSlot(
                index=idx, row=r, col=c, x=round(x, 9), y=round(y, 9), w=uw, h=uh,
                rotated=rotated, side="TOP" if top else "BOTTOM", mate=mate,
                transform=(a, b, x + tx, d, e, y + ty),
            ))

    check = check_panel_dfm(
        board_w, board_h, spec, result=pack, geo=geo, cfg=cfg, thickness_mm=thickness_mm,
        vcut_clearance=float((cfg or {}).get("vcut_clearance_mm", 0.4)),
        route_clearance=float((cfg or {}).get("min_board_edge_margin_mm", 0.2)),
        panel_facts=panel_facts, mirrored=True,
    )
    panels = (qty + pack.total - 1) // pack.total
    quantity = (dict(requested=qty, panels=panels, delivered=panels * pack.total,
                     surplus=panels * pack.total - qty) if qty else {})
    util = pack.utilization
    within_100 = (pw <= JLC_SPECIAL_MAX_MM + 1e-6 and ph <= JLC_SPECIAL_MAX_MM + 1e-6)

    warnings = spec.validate(cfg=cfg, for_smt=True)
    if spec.cut == CutType.VCUT and thickness_mm <= 0.8:
        warnings.append(f"板厚 {thickness_mm:g}mm，核对 V-CUT 连接边有效宽度是否至少 5mm")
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
        dfm_check=check,
        quantity=quantity,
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
            "note": (f"假定每张钢网 ¥{stencil_cost_cny:g}、每次换线 ¥{smt_setup_cny:g}。"
                     "只有正反面器件、定位和回流工艺都兼容且能共用钢网时才可能节省，实际差额待报价。"),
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

    # Use exactly the coordinates of the mechanical plan (mm, Y up).
    from .cad_export import _tooling_and_fiducials
    holes, fids = _tooling_and_fiducials(pw, ph, res.rail)
    for coords, radius, fill, stroke in (
        (holes, 1.0, "#f6f8fa", "#8d6e63"), (fids, 0.5, "#d4a017", "#795548")
    ):
        for x, y in coords:
            parts.append(
                f'<circle cx="{ox+x*scale:.2f}" cy="{oy+draw_h-y*scale:.2f}" r="{radius*scale:.2f}" '
                f'fill="{fill}" stroke="{stroke}" stroke-width="0.6"/>'
            )

    # TOP (绿) / BOTTOM (蓝镜像) 子板
    for s in res.slots:
        bx = ox + s.x * scale
        by = oy + draw_h - (s.y + s.h) * scale
        bw_px, bh_px = s.w * scale, s.h * scale
        if s.side == "TOP":
            fill, stroke, tag = "#cfead4", "#1b5e20", f"#{s.index} TOP"
        else:
            fill, stroke, tag = "#cde7f5", "#0277bd", f"#{s.index} BOT"
        parts.append(
            f'<rect x="{bx:.2f}" y="{by:.2f}" width="{bw_px:.2f}" height="{bh_px:.2f}" '
            f'fill="{fill}" stroke="{stroke}" stroke-width="1.4"/>'
        )
        if bw_px >= 58 and bh_px >= 32:
            # The same asymmetric local fiducial must reflect across the displayed axis.
            a, b, tx, c, d, ty = s.transform or (1, 0, s.x, 0, 1, s.y)
            px, py = res.board_w * 0.13, res.board_h * 0.16
            mx = ox + (a * px + b * py + tx) * scale
            my = oy + draw_h - (c * px + d * py + ty) * scale
            parts.append(f'<circle cx="{mx:.2f}" cy="{my:.2f}" r="2.6" fill="{stroke}"/>')
        if bw_px >= 58 and bh_px >= 18:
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
        f'fill="#57606a" font-size="10.5">绿: TOP 正面 · 蓝: BOTTOM 镜像反面 · 紫虚线: 翻面轴 · 金点: 定位示意</text>'
    )
    parts.append("</svg>")
    return "".join(parts)


def render_yin_yang_html(res: YinYangResult, title: str = "dfm-guard · 双面 SMT 阴阳拼工程报告") -> str:
    """生成零依赖单文件阴阳拼 HTML 工程报告。"""
    svg = render_yin_yang_svg(res, max_px=650)
    sv = res.smt_savings or {}
    warn_li = "".join(f"<li>{html.escape(w)}</li>" for w in res.warnings)
    checks = render_guide(res.dfm_check.guide) if res.dfm_check else ""
    qty = res.quantity
    order = (f"需求 {qty['requested']} 片，需 {qty['panels']} 张整拼，合计 {qty['delivered']} 片，"
             f"余 {qty['surplus']} 片。" if qty else "")
    rows = "".join(
        f"<tr><td>#{s.index}</td><td>#{s.mate}</td><td><strong>{s.side}</strong></td>"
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
    <div class="card"><div class="cv" style="color:#1565c0">¥{sv.get('saving_cny', 0):.0f}</div><div class="cl">共用钢网的假设差额，非报价</div></div>
    <div class="card"><div class="cv">{res.utilization*100:.1f}%</div><div class="cl">整板材料利用率</div></div>
  </div>
  <section>
    <h2>阴阳拼工程图（TOP / BOTTOM 镜像配对）</h2>
    <p>{order}仅供板位规划。投产前须核查铜层翻面、内层叠构、定位与器件干涉。</p>
    {svg}
  </section>
  <section>
    <h2>工艺校核与 SMT 钢网成本对比</h2>
    <ul>{warn_li}</ul>
    <p style="font-size:12.5px;color:#57606a">{html.escape(sv.get('note', ''))}</p>
    <table><tr><th>编号</th><th>配对</th><th>贴片面</th><th>坐标 (mm)</th><th>占宽 × 占高</th><th>旋转</th></tr>{rows}</table>
  </section>
  {checks}
  <div class="foot">dfm-guard · 双面 SMT 阴阳拼求解器 · #嘉立创EDA AI生态热身赛</div>
</div>
</body>
</html>
"""
