"""从 .epcb2 静态解析 PCB 几何（不依赖编辑器）。

格式实测：
  每条记录  {"type":"XXX","ticket":N,"id":"..."}||{数据}|
  记录之间用 \n 分隔，行尾带 |

板框判定：找 layerType == "OUTLINE" 的 layerId，再取该层上的 POLY，
读 path = ["R", x, y, w, h, ...]（单位 mil）。
不能只看 polyType，官方板用的是 "NORMAL"。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

MIL = 0.0254


def _parse_lines(text: str) -> list[tuple[dict, dict]]:
    recs = []
    for ln in text.split("\n"):
        ln = ln.strip()
        if not ln:
            continue
        if ln.endswith("|"):
            ln = ln[:-1]
        if "||" not in ln:
            continue
        head, body = ln.split("||", 1)
        try:
            h = json.loads(head)
        except json.JSONDecodeError:
            continue
        try:
            b = json.loads(body) if body.strip() else {}
        except json.JSONDecodeError:
            b = {}
        recs.append((h, b))
    return recs


def _outline_layer_ids(recs) -> set[int]:
    """找出所有 OUTLINE 图层的 layerId。"""
    ids = set()
    for h, b in recs:
        if h.get("type") == "LAYER" and isinstance(b, dict):
            if b.get("layerType") == "OUTLINE" and isinstance(b.get("layerId"), int):
                ids.add(b["layerId"])
    return ids


def extract_board(recs) -> dict:
    """从板框多边形提取板框尺寸（mm）。"""
    oids = _outline_layer_ids(recs)
    if not oids:
        return {"ok": False, "reason": "未找到 OUTLINE 图层"}

    candidates = []
    for h, b in recs:
        if h.get("type") != "POLY" or not isinstance(b, dict):
            continue
        if b.get("layerId") not in oids:
            continue
        path = b.get("path")
        if not isinstance(path, list) or len(path) < 5:
            continue
        if path[0] == "R":
            # ["R", x, y, w, h, ...] 单位 mil
            try:
                x, y, w, hgt = (float(v) for v in path[1:5])
            except (TypeError, ValueError):
                continue
            candidates.append({
                "x0": x * MIL, "y0": y * MIL,
                "w": w * MIL, "h": hgt * MIL,
                "raw": path,
            })

    if not candidates:
        return {"ok": False, "reason": "板框层上无可用矩形 POLY"}

    # 取面积最大的作为主板框（拼板时可能有多块）
    main = max(candidates, key=lambda c: c["w"] * c["h"])
    return {
        "ok": True,
        "width": round(main["w"], 4),
        "height": round(main["h"], 4),
        "x0": round(main["x0"], 4),
        "y0": round(main["y0"], 4),
        "count": len(candidates),
        "raw_path": main["raw"],
    }


def read_pcb(path: str | Path) -> dict:
    """读取一个 .epcb2，返回 {board, records_count, ...}。"""
    p = Path(path)
    recs = _parse_lines(p.read_text(encoding="utf-8", errors="replace"))
    return {
        "file": str(p),
        "records": len(recs),
        "board": extract_board(recs),
    }


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    for arg in sys.argv[1:]:
        r = read_pcb(arg)
        print(f"{Path(arg).name}: {r['records']} 条记录")
        b = r["board"]
        if b["ok"]:
            print(f"  板框 {b['width']} x {b['height']} mm  "
                  f"(原点 {b['x0']}, {b['y0']}; 共 {b['count']} 块)")
        else:
            print(f"  板框解析失败: {b['reason']}")
