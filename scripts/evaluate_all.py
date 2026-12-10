"""批量验证：对所有第三方板跑 DFM 检查，产出汇总表。

目的：证明工具在**别人的板子**上也能跑，而不只是我自造的案例。

用法：
  python scripts/evaluate_all.py
输出：
  third_party/eval_report.md   人可读汇总
  third_party/eval_report.json 机器可读
"""
import json
import subprocess
import sys
import time
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, "src")

EXE = r"D:\lceda-pro\lceda-pro.EXE"
TP = Path("third_party")
OUT = Path("out/eval")

from dfm_agent.config import load_config
from dfm_agent.epcb2 import read_pcb
from dfm_agent.extractor import from_dict
from dfm_agent.scanner import scan


def mil(mm_val):
    return float(mm_val) * 0.0254


def collect_boards():
    """找所有含 pcb 目录的 .eprj3 工程。"""
    boards = []
    for p in TP.rglob("*.eprj3"):
        pcb_dir = p.parent / "pcb"
        if not pcb_dir.is_dir():
            continue
        epcb2 = list(pcb_dir.glob("*.epcb2"))
        if not epcb2:
            continue
        boards.append({
            "name": p.parent.name,
            "rel": str(p.relative_to(TP)),
            "epcb2": epcb2[0],
        })
    return boards


def static_extract(epcb2_path: Path):
    """从 .epcb2 静态提取几何（不打开编辑器）。"""
    from dfm_agent.epcb2 import _outline_layer_ids, _parse_lines, extract_board

    recs = _parse_lines(epcb2_path.read_text(encoding="utf-8", errors="replace"))
    board = extract_board(recs)
    if not board.get("ok"):
        return None, board

    # 找铜层 id（top/bottom）
    copper_ids = set()
    for h, b in recs:
        if h.get("type") == "LAYER" and isinstance(b, dict):
            lt = b.get("layerType")
            if lt in ("TOP", "BOTTOM") and isinstance(b.get("layerId"), int):
                copper_ids.add(b["layerId"])

    pads, vias, tracks = [], [], []
    for h, b in recs:
        if not isinstance(b, dict):
            continue
        t = h.get("type")
        lid = b.get("layerId")
        top_id = min(copper_ids) if copper_ids else 1
        layer = "top" if lid == top_id else "bottom"

        if t == "PAD":
            dp = b.get("defaultPad") or {}
            if not isinstance(dp, dict):
                continue
            w = dp.get("width")
            hgt = dp.get("height")
            cx, cy = b.get("centerX"), b.get("centerY")
            if None in (w, hgt, cx, cy):
                continue
            hole = b.get("hole")
            is_tht = isinstance(hole, dict) and hole
            pads.append({
                "id": str(h.get("id")),
                "net": b.get("netName") or "",
                "x": mil(cx) + board["x0"],
                "y": mil(cy) + board["y0"],
                "w": mil(w), "h": mil(hgt),
                "shape": "rect",
                "rot": float(b.get("padAngle") or 0),
                "layer": "top" if b.get("layerId") in copper_ids else "bottom",
                "is_smd": not is_tht, "paste": not is_tht,
            })
        elif t == "VIA":
            d = b.get("holeDiameter")
            dia = b.get("diameter")
            x, y = b.get("x"), b.get("y")
            if None in (d, dia, x, y):
                continue
            vias.append({
                "id": str(h.get("id")), "net": b.get("netName") or "",
                "x": mil(x) + board["x0"], "y": mil(y) + board["y0"],
                "drill": mil(d), "pad": mil(dia),
            })
        elif t == "LINE":
            x1, y1, x2, y2 = (b.get(k) for k in ("startX", "startY", "endX", "endY"))
            w = b.get("width")
            if None in (x1, y1, x2, y2, w):
                continue
            tracks.append({
                "id": str(h.get("id")), "net": b.get("netName") or "",
                "width": mil(w),
                "pts": [[mil(x1) + board["x0"], mil(y1) + board["y0"]],
                        [mil(x2) + board["x0"], mil(y2) + board["y0"]]],
                "layer": "top",
            })

    nets = {}
    for o in pads + vias + tracks:
        if o["net"]:
            nets[o["net"]] = nets.get(o["net"], 0) + 1

    geo = {
        "_comment": f"静态解析自 {epcb2_path.name}",
        "board": {
            "width": board["width"], "height": board["height"],
            "layer_stack": ["L1", "L2"], "is_panel": False, "vcut_enabled": False,
        },
        "pads": pads, "vias": vias, "tracks": tracks, "silks": [], "nets": nets,
    }
    return geo, board


def main():
    cfg = load_config()
    boards = collect_boards()
    print(f"发现 {len(boards)} 块含 PCB 的第三方工程\n")

    OUT.mkdir(parents=True, exist_ok=True)
    rows = []

    for i, bd in enumerate(boards, 1):
        name = bd["rel"].replace("\\", "/")
        try:
            geo_dict, board_info = static_extract(bd["epcb2"])
        except Exception as e:
            rows.append({"board": name, "status": "error", "reason": str(e)[:80]})
            print(f"[{i}/{len(boards)}] {name[:50]:<50} 解析失败: {e}")
            continue

        if geo_dict is None:
            rows.append({"board": name, "status": "no_outline",
                         "reason": board_info.get("reason", "")})
            print(f"[{i}/{len(boards)}] {name[:50]:<50} 无板框")
            continue

        try:
            geo = from_dict(geo_dict)
            t0 = time.perf_counter()
            res = scan(geo, cfg=cfg)
            dt = (time.perf_counter() - t0) * 1000
        except Exception as e:
            rows.append({"board": name, "status": "scan_error", "reason": str(e)[:80]})
            print(f"[{i}/{len(boards)}] {name[:50]:<50} 扫描失败: {e}")
            continue

        row = {
            "board": name,
            "status": "ok",
            "board_mm": f"{board_info['width']:.1f}x{board_info['height']:.1f}",
            "pads": len(geo.pads),
            "vias": len(geo.vias),
            "tracks": len(geo.tracks),
            "violations": len(res.violations),
            "fatal": res.fatal_count,
            "cost": res.cost_count,
            "ms": round(dt, 1),
            "by_rule": res.by_rule(),
        }
        rows.append(row)
        print(f"[{i}/{len(boards)}] {name[:50]:<50} "
              f"{len(geo.pads):>5}pad {len(geo.vias):>4}via "
              f"→ {len(res.violations):>3}违例 {dt:>6.0f}ms")

    ok = [r for r in rows if r.get("status") == "ok"]
    print(f"\n成功 {len(ok)}/{len(rows)} 块")
    if ok:
        print(f"总计违例 {sum(r['violations'] for r in ok)} 条")
        print(f"平均耗时 {sum(r['ms'] for r in ok)/len(ok):.0f} ms")

    (OUT / "eval_report.json").write_text(
        json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")

    # Markdown 汇总
    md = ["# 第三方板批量验证报告\n",
          f"共 {len(rows)} 块工程，成功解析 {len(ok)} 块。\n",
          "| 工程 | 板框(mm) | 焊盘 | 过孔 | 走线 | 违例 | 致命 | 耗时(ms) |",
          "|---|---|---|---|---|---|---|---|"]
    for r in rows:
        if r.get("status") == "ok":
            md.append(f"| {r['board']} | {r['board_mm']} | {r['pads']} | "
                      f"{r['vias']} | {r['tracks']} | {r['violations']} | "
                      f"{r['fatal']} | {r['ms']} |")
        else:
            md.append(f"| {r['board']} | — | — | — | — | — | — | {r.get('status')} |")
    (OUT / "eval_report.md").write_text("\n".join(md), encoding="utf-8")
    print(f"\n报告: {OUT/'eval_report.md'}")


main()
