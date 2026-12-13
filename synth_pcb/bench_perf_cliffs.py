"""四大性能悬崖优化前后对比基准（无破坏、纯内存压测）。"""

from __future__ import annotations

import math
import random
import time

from dfm_agent.config import load_config
from dfm_agent.connectivity import find_broken_nets
from dfm_agent.fixer import generate_fixes
from dfm_agent.models import Board, Geometry, Pad, Point, Silkscreen, Track, Via, Zone
from dfm_agent.scanner import scan


def bench_fixer_dense(n: int = 15) -> dict:
    """n×n 密集焊盘阵（约 2*n*(n-1) 条间距违例），测 generate_fixes 耗时。"""
    pads = [
        Pad(id=f"P_{r}_{c}", net=f"N_{r}_{c}", x=5.0 + c * 1.05, y=5.0 + r * 1.05, w=1.0, h=1.0, layer="top")
        for r in range(n) for c in range(n)
    ]
    geo = Geometry(board=Board(width=n * 1.2 + 20.0, height=n * 1.2 + 20.0), pads=pads)
    cfg = load_config()
    res = scan(geo, cfg=cfg, only=["clearance_pad_pad"])
    t0 = time.perf_counter()
    fixes = generate_fixes(res.violations, geo, cfg)
    dt = time.perf_counter() - t0
    return {"pads": len(pads), "violations": len(res.violations), "fixes": len(fixes), "time_s": round(dt, 4)}


def bench_fixer_random(n_pads: int = 3000) -> dict:
    """随机焊盘板（按 ~2500 条违例密度缩放板面，对齐压测报告 10k 焊盘 / 2465 违例）。"""
    rng = random.Random(42)
    scale = math.sqrt(n_pads / 1000.0)
    bw, bh = round(80.0 * scale, 1), round(65.0 * scale, 1)
    pads = [
        Pad(
            id=f"RP_{i}", net=f"RN_{i}",
            x=round(rng.uniform(2.0, bw - 2.0), 3),
            y=round(rng.uniform(2.0, bh - 2.0), 3),
            w=1.0, h=0.8, layer="top",
        )
        for i in range(n_pads)
    ]
    geo = Geometry(board=Board(width=bw, height=bh), pads=pads)
    cfg = load_config()
    res = scan(geo, cfg=cfg, only=["clearance_pad_pad"])
    t0 = time.perf_counter()
    fixes = generate_fixes(res.violations, geo, cfg)
    dt = time.perf_counter() - t0
    return {"pads": n_pads, "violations": len(res.violations), "fixes": len(fixes), "time_s": round(dt, 4)}


def bench_pour_complex(n_pours: int = 21, n_verts: int = 600, n_pads: int = 719, n_vias: int = 380) -> dict:
    """21 块 600 顶点复杂弧形铺铜 + 719 焊盘 + 380 过孔，测 clearance_pad_pad 耗时。"""
    rng = random.Random(7)
    zones = []
    for k in range(n_pours):
        cx = 15.0 + (k % 7) * 14.0
        cy = 15.0 + (k // 7) * 24.0
        r = 12.0
        pts = [
            Point(cx + r * math.cos(2 * math.pi * i / n_verts), cy + r * math.sin(2 * math.pi * i / n_verts))
            for i in range(n_verts)
        ]
        hole = [
            Point(cx + 0.5 * math.cos(2 * math.pi * i / 32), cy + 0.5 * math.sin(2 * math.pi * i / 32))
            for i in range(32)
        ]
        zones.append(Zone(id=f"Z_{k}", net="GND", layer="top", pts=pts, holes=[hole]))
    pads = [
        Pad(id=f"P_{i}", net=f"SIG_{i}", x=rng.uniform(5.0, 110.0), y=rng.uniform(5.0, 75.0), w=0.8, h=0.6, layer="top")
        for i in range(n_pads)
    ]
    vias = [
        Via(id=f"V_{i}", net=f"VS_{i}", x=rng.uniform(5.0, 110.0), y=rng.uniform(5.0, 75.0), drill=0.3, pad=0.5)
        for i in range(n_vias)
    ]
    geo = Geometry(board=Board(width=120.0, height=85.0), pads=pads, vias=vias, zones=zones)
    cfg = load_config()
    t0 = time.perf_counter()
    res = scan(geo, cfg=cfg, only=["clearance_pad_pad"])
    dt = time.perf_counter() - t0
    return {"pours": n_pours, "verts_per_pour": n_verts, "pads": n_pads, "vias": n_vias, "violations": len(res.violations), "time_s": round(dt, 4)}


def bench_connectivity(n_elems: int = 3000) -> dict:
    """单网络 n_elems 个元件，测 find_broken_nets 耗时。"""
    pads = [
        Pad(id=f"GP_{i}", net="GND", x=2.0 + (i % 100) * 1.2, y=2.0 + (i // 100) * 1.2, w=0.8, h=0.8, layer="top")
        for i in range(n_elems)
    ]
    geo = Geometry(board=Board(width=130.0, height=130.0), pads=pads)
    t0 = time.perf_counter()
    broken = find_broken_nets(geo, geo, {"GND"})
    dt = time.perf_counter() - t0
    return {"net_elems": n_elems, "broken": len(broken), "time_s": round(dt, 4)}


def bench_silk_on_pad(n_silks: int = 2000, n_pads: int = 5000) -> dict:
    """2,000 丝印 × 5,000 焊盘，测 silk_on_pad 耗时。"""
    rng = random.Random(99)
    pads = [
        Pad(id=f"SP_{i}", net=f"N_{i}", x=rng.uniform(2.0, 198.0), y=rng.uniform(2.0, 148.0), w=1.0, h=0.8, layer="top")
        for i in range(n_pads)
    ]
    silks = [
        Silkscreen(id=f"S_{i}", x=rng.uniform(2.0, 198.0), y=rng.uniform(2.0, 148.0), w=1.5, h=1.2, layer="top_silk")
        for i in range(n_silks)
    ]
    geo = Geometry(board=Board(width=200.0, height=150.0), pads=pads, silks=silks)
    cfg = load_config()
    t0 = time.perf_counter()
    res = scan(geo, cfg=cfg, only=["silk_on_pad"])
    dt = time.perf_counter() - t0
    return {"silks": n_silks, "pads": n_pads, "violations": len(res.violations), "time_s": round(dt, 4)}


if __name__ == "__main__":
    import json
    import sys
    tasks = [
        ("fixer_dense_15x15", lambda: bench_fixer_dense(15)),
        ("fixer_dense_20x20", lambda: bench_fixer_dense(20)),
        ("fixer_random_10k", lambda: bench_fixer_random(10000)),
        ("pour_21x600_verts", lambda: bench_pour_complex(21, 600, 719, 380)),
        ("connectivity_8k", lambda: bench_connectivity(8000)),
        ("silk_2kx5k", lambda: bench_silk_on_pad(2000, 5000)),
    ]
    out = {}
    for name, fn in tasks:
        r = fn()
        out[name] = r
        print(f"  [{name:20s}] {json.dumps(r)}", flush=True)
