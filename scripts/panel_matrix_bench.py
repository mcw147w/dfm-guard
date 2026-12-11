"""多板型泛化评测矩阵：一次性跑通 5 类不同尺寸/层数/板边约束的板型，输出可复现的实测表。

用法：
    python scripts/panel_matrix_bench.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfm_agent.config import load_config
from dfm_agent.extractor import from_json_file
from dfm_agent.models import Board, Geometry, Pad, Point, Track, Via
from dfm_agent.panelize import CutType, PanelSpec, check_panel_dfm, recommend_panel_plans, solve_grid
from dfm_agent.scanner import scan


def _make_edge_sensor_board() -> Geometry:
    """28×18mm 贴边排针超小传感器板：验证 <70mm V-CUT 夹持限制 + 0.25mm 贴边焊盘自动切邮票孔。"""
    return Geometry(
        board=Board(width=28.0, height=18.0, layer_stack=["L1", "L2"]),
        pads=[
            Pad("J_EDGE_1", "VCC", x=0.75, y=5.0, w=1.0, h=1.0),   # 左边距 0.25mm
            Pad("J_EDGE_2", "GND", x=0.75, y=7.54, w=1.0, h=1.0),  # 左边距 0.25mm
            Pad("U1_1", "SDA", x=14.0, y=9.0, w=0.6, h=0.6),
            Pad("U1_2", "SCL", x=14.0, y=10.5, w=0.6, h=0.6),
        ],
        vias=[Via("V1", "GND", x=10.0, y=9.0, drill=0.30, pad=0.60)],
        tracks=[Track("T1", "VCC", width=0.20, pts=[Point(1.5, 5.0), Point(10.0, 5.0)])],
        nets={"VCC": 2, "GND": 2, "SDA": 1, "SCL": 1},
    )


def main() -> int:
    cfg = load_config()
    spec = PanelSpec(max_w=250.0, max_h=250.0, rail=5.0, spacing=0.0, cut=CutType.VCUT)

    boards: list[tuple[str, int, int, Geometry]] = []
    official_snap = ROOT / "cases" / "official" / "extracted.json"
    if official_snap.exists():
        boards.append(("官方 4 层参考板 (`prompt-badge-4layer`)", 4, 100, from_json_file(official_snap)))
    boards.extend([
        ("双层贴边接口小板（传感器模块）", 2, 30, _make_edge_sensor_board()),
        ("双层常规控制板 (`case1_clearance`)", 2, 30, from_json_file(ROOT / "cases/case1_clearance/extracted.json")),
        ("双层合规基准板 (`case3_baseline`)", 2, 50, from_json_file(ROOT / "cases/case3_baseline/extracted.json")),
        ("四层主控板 (`case2_mask`)", 4, 50, from_json_file(ROOT / "cases/case2_mask/extracted.json")),
    ])

    print("| 板型 | 单板尺寸 (mm) | 层数/目标量 | DFM 违例 | 板边最小距 | TOP-1 推荐方案 | 外形 (mm) | 利用率 | 预计料费 |")
    print("|---|---|---|---|---|---|---|---|---|")

    for label, layers, qty, geo in boards:
        bw, bh = geo.board.width, geo.board.height
        price = 410.0 if layers <= 2 else 460.0
        sc = scan(geo, cfg=cfg, with_fixes=False)
        res = solve_grid(bw, bh, spec)
        dfm = check_panel_dfm(bw, bh, spec, result=res, geo=geo)
        plans = recommend_panel_plans(bw, bh, spec, need_qty=qty, price_per_m2=price, geo=geo)
        top1 = plans[0]
        margin_str = f"{dfm.min_edge_margin_mm:.3f} mm" if dfm.min_edge_margin_mm is not None else "—"
        box_mark = " (≤100×100)" if top1.within_100x100 else ""
        plan_desc = f"{top1.cut.upper()} {top1.rows}×{top1.cols} ({top1.per_panel}片/板×{top1.panels_needed}板)"
        print(
            f"| {label} | {bw:.2f}×{bh:.2f} | {layers}层 / {qty}片 | "
            f"{len(sc.violations)} 条 (fatal {sc.fatal_count}) | {margin_str} | "
            f"{plan_desc} | {top1.panel_w:.1f}×{top1.panel_h:.1f}{box_mark} | "
            f"{top1.utilization*100:.1f}% | ¥{top1.total_cost_cny:.2f} |"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
