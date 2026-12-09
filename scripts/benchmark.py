"""性能基准（对应验收表的“单板扫描 ≤30s”）。默认 500 焊盘，可用 --pads 调整。"""

from __future__ import annotations

import random
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from dfm_agent.models import Board, Geometry, Pad  # noqa: E402
from dfm_agent.scanner import scan  # noqa: E402


def main() -> int:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--pads", type=int, default=500)
    n = ap.parse_args().pads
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
    print(f"pads={len(pads)} violations={len(result.violations)} "
          f"elapsed={ms:.1f} ms")
    print(f"by_rule={result.by_rule()}")
    return 0 if ms <= 30_000 else 1


if __name__ == "__main__":
    raise SystemExit(main())
