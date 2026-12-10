"""对任意 .eprj3 跑完整链路：列 PCB -> 提几何 -> 转换 -> 扫描。
用法: python scripts/scan_any.py "<path.eprj3>" [outdir]
"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
EXE = os.environ.get("LCEDA_EXE", "lceda-pro")
MIL = 0.0254


def run(a, t=300):
    r = subprocess.run([EXE] + a, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=t)
    try:
        return json.loads(r.stdout)
    except Exception:
        return {"_raw": r.stdout[:400], "_err": r.stderr[:300]}


def main():
    proj = sys.argv[1]
    outdir = Path(sys.argv[2] if len(sys.argv) > 2 else "out/any")
    outdir.mkdir(parents=True, exist_ok=True)

    print(f"工程: {Path(proj).name}")
    op = run(["open", "--path", proj])
    sid = op.get("value", {}).get("sessionId")
    if not sid:
        print("打开失败:", op)
        return
    print(f"session: {sid}")

    # 等 PCB 索引就绪
    pcbs = None
    for i in range(15):
        q = run(["invoke", "--session", sid, "--code",
                 "const a = await eda.dmt_Pcb.getAllPcbsInfo(); return a ? a.map(p=>p.name) : null;",
                 "--timeout", "60000"])
        if q.get("value"):
            pcbs = run(["invoke", "--session", sid, "--code",
                        "return await eda.dmt_Pcb.getAllPcbsInfo();", "--timeout", "60000"])
            break
        time.sleep(2)
    if not pcbs or not pcbs.get("value"):
        print("没有 PCB 文档")
        return

    results = []
    for p in pcbs["value"]:
        rr = run(["invoke", "--session", sid, "--code-file", "scripts/extract_v2.js",
                  "--args", json.dumps({"docUuid": p["uuid"]}), "--timeout", "240000"])
        v = (rr or {}).get("value") or {}
        n = v.get("n", 0)
        nv = len(v.get("vias") or [])
        nl = len(v.get("lines") or [])
        print(f"  {p['name']:<22} pads={n:<5} vias={nv:<4} lines={nl}")
        results.append((p["name"], p["uuid"], n, v))

    # 取焊盘最多的
    best = max(results, key=lambda x: x[2])
    name, uuid, n, v = best
    print(f"\n最大: {name}  pads={n}")

    if n == 0:
        print("该板无焊盘，跳过扫描")
        return

    # 转换
    pads = []
    for i, p in enumerate(v["pads"]):
        ps = p.get("padShape")
        x, y = p.get("x"), p.get("y")
        if x is None or y is None or not ps:
            continue
        tag = str(ps[0]).upper()
        w = float(ps[1]) * MIL if ps[1] else None
        h = float(ps[2]) * MIL if len(ps) > 2 and ps[2] else w
        if w is None:
            continue
        shape = "circle" if "CIRCLE" in tag or "ROUND" in tag else (
            "obround" if any(t in tag for t in ("OVAL", "OBROUND", "CAPSULE")) else "rect")
        hd = p.get("hole")
        is_tht = isinstance(hd, list) and len(hd) >= 2
        pads.append({
            "id": p["id"], "net": p.get("net") or "",
            "x": round(x * MIL, 4), "y": round(y * MIL, 4),
            "w": round(w, 4), "h": round(h, 4), "shape": shape,
            "rot": float(p.get("rotation") or 0),
            "layer": "top" if p.get("layer") == 1 else "bottom",
            "is_smd": not is_tht, "paste": not is_tht,
        })

    vias = []
    for i, vv in enumerate(v.get("vias") or []):
        x, y, hd, dia = vv.get("x"), vv.get("y"), vv.get("holeDiameter"), vv.get("diameter")
        if None in (x, y, hd, dia):
            continue
        vias.append({"id": vv["id"], "net": vv.get("net") or "",
                     "x": round(x * MIL, 4), "y": round(y * MIL, 4),
                     "drill": round(hd * MIL, 4), "pad": round(dia * MIL, 4)})

    tracks = []
    for i, l in enumerate(v.get("lines") or []):
        vals = [l.get(k) for k in ("x1", "y1", "x2", "y2", "width")]
        if any(z is None for z in vals):
            continue
        tracks.append({"id": l["id"], "net": l.get("net") or "",
                       "width": round(l["width"] * MIL, 4),
                       "pts": [[round(l["x1"] * MIL, 4), round(l["y1"] * MIL, 4)],
                               [round(l["x2"] * MIL, 4), round(l["y2"] * MIL, 4)]],
                       "layer": "top" if l.get("layer") == 1 else "bottom"})

    # 板框：用对象包围盒推断
    xs = [o["x"] for o in pads] + [o["x"] for o in vias]
    ys = [o["y"] for o in pads] + [o["y"] for o in vias]
    for t in tracks:
        xs += [pt[0] for pt in t["pts"]]
        ys += [pt[1] for pt in t["pts"]]
    bw = round(max(xs) - min(xs) + 5, 2) if xs else 50
    bh = round(max(ys) - min(ys) + 5, 2) if ys else 50
    # 平移到底部原点
    minx, miny = min(xs) - 2.5, min(ys) - 2.5
    for o in pads + vias:
        o["x"] = round(o["x"] - minx, 4)
        o["y"] = round(o["y"] - miny, 4)
    for t in tracks:
        t["pts"] = [[round(pt[0] - minx, 4), round(pt[1] - miny, 4)] for pt in t["pts"]]

    nets = {}
    for o in pads + vias + tracks:
        if o["net"]:
            nets[o["net"]] = nets.get(o["net"], 0) + 1

    geo = {"_comment": f"从 {Path(proj).name} / {name} 真实提取",
           "board": {"width": bw, "height": bh, "layer_stack": ["L1", "L2"],
                     "is_panel": False, "vcut_enabled": False},
           "pads": pads, "vias": vias, "tracks": tracks, "silks": [], "nets": nets}
    f = outdir / "extracted.json"
    f.write_text(json.dumps(geo, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"已写 {f}  (pads={len(pads)} vias={len(vias)} tracks={len(tracks)} nets={len(nets)})")


main()
