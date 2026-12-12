"""性能基准（对应验收表的“单板扫描 ≤30s”）。

支持两类基准：
  1. 合成随机焊盘基准（默认 500 焊盘，可用 --pads 调整）
  2. 真实官方参考板基准（--real：cases/official/extracted.json，719 焊盘 / 380 过孔 / 2475 走线）
  3. --all：一次性输出合成 + 真实板完整基准
"""

from __future__ import annotations

import argparse
import random
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfm_agent.extractor import load_geometry  # noqa: E402
from dfm_agent.models import Board, Geometry, Pad  # noqa: E402
from dfm_agent.scanner import scan  # noqa: E402


def bench_synthetic(n: int) -> tuple[float, int, dict]:
    random.seed(42)
    board = Board(width=200.0, height=150.0, layer_stack=["L1", "L4"])
    pads = [
        Pad(
            id=f"P{i:04d}",
            net=f"N{i % 20}",
            x=random.uniform(5, 195),
            y=random.uniform(5, 145),
            w=0.6,
            h=0.4,
        )
        for i in range(n)
    ]
    geo = Geometry(board=board, pads=pads)
    t0 = time.perf_counter()
    result = scan(geo)
    ms = (time.perf_counter() - t0) * 1000
    return ms, len(result.violations), result.by_rule()


def bench_real(repeats: int = 3) -> tuple[float, dict, int, dict]:
    path = ROOT / "cases" / "official" / "extracted.json"
    geo = load_geometry(snapshot=str(path))
    times: list[float] = []
    result = None
    for _ in range(max(1, repeats)):
        t0 = time.perf_counter()
        result = scan(geo)
        times.append((time.perf_counter() - t0) * 1000)
    median_ms = statistics.median(times)
    assert result is not None
    return median_ms, geo.stats(), len(result.violations), result.by_rule()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pads", type=int, default=500)
    ap.add_argument("--real", action="store_true", help="运行官方真实参考板性能基准")
    ap.add_argument("--all", action="store_true", help="同时运行合成 + 官方真实参考板基准")
    ap.add_argument("--repeats", type=int, default=3, help="真实板重复次数（取中位数）")
    args = ap.parse_args()

    ok = True
    if not args.real or args.all:
        ms, n_viol, by_rule = bench_synthetic(args.pads)
        print(f"[synthetic] pads={args.pads} violations={n_viol} elapsed={ms:.1f} ms")
        print(f"            by_rule={by_rule}")
        ok = ok and (ms <= 30_000)

    if args.real or args.all:
        ms, stats, n_viol, by_rule = bench_real(args.repeats)
        print(
            f"[real:official] pads={stats['pads']} vias={stats['vias']} "
            f"tracks={stats['tracks']} nets={stats['nets']} "
            f"violations={n_viol} median_elapsed={ms:.1f} ms (repeats={args.repeats})"
        )
        print(f"                by_rule={by_rule}")
        ok = ok and (ms <= 30_000)

    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
