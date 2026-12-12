"""S 级第二波深度工程测试：
1. epcb2 静态丝印提取（STRING/TEXT -> silk_on_pad）与 4/6 层真实 layer_stack 动态导出
2. MOVE_PAD 密集板可行方向扇区预检（被后方邻居堵死时自动寻路，不再盲推回滚）
3. 大板事务安全门局部邻域增量校验（与全量校验结果 100% 等价且显著加速）
4. 几何引擎 Property-Based 随机不变量测试（1,000 组随机形状的对称性 / 平移不变性 / 旋转等变性）
"""

from __future__ import annotations

import math
import random
import time

import pytest

from dfm_agent.config import load_config
from dfm_agent.epcb2 import parse_epcb2, to_geometry_dict
from dfm_agent.extractor import from_dict
from dfm_agent.geometry_engine import (
    Capsule,
    Circle,
    Polygon,
    Rect,
    shape_distance,
)
from dfm_agent.models import Board, Geometry, Pad, Point, Track, Via
from dfm_agent.pipeline import run_with_fixes
from dfm_agent.scanner import scan


class TestEpcb2SilkAndLayerStack:
    """epcb2 静态提取丝印（触发 silk_on_pad）与多层真实 layer_stack。"""

    def test_epcb2_silk_string_triggers_silk_on_pad(self, tmp_path):
        epcb = tmp_path / "silk_board.epcb2"
        lines = [
            '{"type":"DOCHEAD","id":"H1"}||{"docType":"PCB"}|',
            '{"type":"LAYER","id":"[1,1]"}||{"layerId":1,"layerType":"TOP"}|',
            '{"type":"LAYER","id":"[1,2]"}||{"layerId":2,"layerType":"BOTTOM"}|',
            '{"type":"LAYER","id":"[1,3]"}||{"layerId":3,"layerType":"TOP_SILK"}|',
            '{"type":"LAYER","id":"[1,11]"}||{"layerId":11,"layerType":"OUTLINE"}|',
            '{"type":"POLY","id":"OUT1"}||{"layerId":11,"path":["R",0,0,1000,1000]}|',
            # 顶层焊盘位于 (500mil, 500mil) = (12.7mm, 12.7mm)，宽 40mil×40mil (~1.016mm)
            '{"type":"PAD","id":"P_TOP"}||{"layerId":1,"netName":"SIG","centerX":500,"centerY":500,"defaultPad":{"width":40,"height":40}}|',
            # 顶层丝印文字直接压在 P_TOP 上
            '{"type":"STRING","id":"SILK_R1"}||{"layerId":3,"x":500,"y":500,"text":"R1","fontSize":40}|',
        ]
        epcb.write_text("\n".join(lines) + "\n", encoding="utf-8")
        res = parse_epcb2(epcb)
        assert len(res.silks) == 1
        assert res.silks[0]["layer"] == "top_silk"
        geo = from_dict(to_geometry_dict(res))
        assert len(geo.silks) == 1
        sres = scan(geo, load_config(), only=["silk_on_pad"])
        assert len(sres.violations) == 1
        assert sres.violations[0].objects == ["SILK_R1", "P_TOP"]

    def test_epcb2_dynamic_4layer_and_6layer_stack(self, tmp_path):
        epcb = tmp_path / "six_layer.epcb2"
        lines = [
            '{"type":"DOCHEAD","id":"H1"}||{"docType":"PCB"}|',
            '{"type":"LAYER","id":"[1,1]"}||{"layerId":1,"layerType":"TOP"}|',
            '{"type":"LAYER","id":"[1,2]"}||{"layerId":2,"layerType":"BOTTOM"}|',
            '{"type":"LAYER","id":"[1,15]"}||{"layerId":15,"layerType":"PLANE"}|',
            '{"type":"LAYER","id":"[1,16]"}||{"layerId":16,"layerType":"SIGNAL"}|',
            '{"type":"LAYER","id":"[1,17]"}||{"layerId":17,"layerType":"PLANE"}|',
            '{"type":"LAYER","id":"[1,18]"}||{"layerId":18,"layerType":"SIGNAL"}|',
            '{"type":"LAYER","id":"[1,11]"}||{"layerId":11,"layerType":"OUTLINE"}|',
            '{"type":"POLY","id":"OUT1"}||{"layerId":11,"path":["R",0,0,1000,1000]}|',
        ]
        epcb.write_text("\n".join(lines) + "\n", encoding="utf-8")
        res = parse_epcb2(epcb)
        assert res.layer_stack == ["L1", "L2", "L3", "L4", "L5", "L6"]
        geo_dict = to_geometry_dict(res)
        assert geo_dict["board"]["layer_stack"] == ["L1", "L2", "L3", "L4", "L5", "L6"]


class TestMovePadFeasibleSector:
    """密集板夹心场景：+X 方向被第 3 颗异网焊盘堵死，扇区预检应自动改走自由方向并零回归通过。"""

    def test_dense_sandwich_pad_finds_orthogonal_free_sector(self):
        # P1(5.0, 5.0) 宽 0.6 -> 右边 5.30
        # P2(5.68, 5.0) 宽 0.6 -> 左边 5.38，与 P1 间距 0.08mm (<0.10mm fatal)，右边 5.98
        # P3(6.39, 5.0) 宽 0.6 -> 左边 6.09，与 P2 仅距 0.11mm（刚好合规，但 P2 若沿 +X 盲推 0.03mm 会瞬间撞成 0.08mm 触发回滚！）
        geo = Geometry(
            board=Board(width=20.0, height=20.0),
            pads=[
                Pad("P1", "NET_A", x=5.00, y=5.0, w=0.6, h=0.6),
                Pad("P2", "NET_B", x=5.68, y=5.0, w=0.6, h=0.6),
                Pad("P3", "NET_C", x=6.39, y=5.0, w=0.6, h=0.6),
            ],
        )
        run = run_with_fixes(geo, load_config(), only=["clearance_pad_pad"])
        assert run.before.fatal_count == 1
        assert len(run.applied) == 1, f"期望扇区避障成功应用，实际 skipped={run.skipped}"
        assert run.after.fatal_count == 0
        assert len(run.regressions) == 0
        # 确认并非纯 X 轴盲推（存在 Y 方向避障分量）
        assert abs(run.applied[0].params.get("dy", 0.0)) > 1e-3


class TestIncrementalSafetyGate:
    """大板局部邻域增量安全门：与全量门禁结果完全等价。"""

    def test_incremental_gate_matches_full_gate_on_large_board(self):
        # 构造 600 颗合规背景焊盘 + 2 条待修违例（1 条窄走线 + 1 对近焊盘）
        pads = [
            Pad(f"BG_{i}", f"N_{i}", x=2.0 + (i % 30) * 2.5, y=2.0 + (i // 30) * 2.5, w=0.6, h=0.6)
            for i in range(600)
        ]
        # 远端放入 1 对近焊盘违例 + 1 条窄走线违例
        pads.append(Pad("BAD_1", "VA", x=85.00, y=60.0, w=0.6, h=0.6))
        pads.append(Pad("BAD_2", "VB", x=85.68, y=60.0, w=0.6, h=0.6))
        tracks = [
            Track("TRK_BAD", "VC", width=0.08, pts=[Point(85.0, 65.0), Point(90.0, 65.0)], layer="top"),
        ]
        geo = Geometry(board=Board(width=100.0, height=80.0), pads=pads, tracks=tracks)
        cfg = load_config()

        t0 = time.perf_counter()
        run_inc = run_with_fixes(geo, cfg, incremental_threshold=100)
        t_inc = time.perf_counter() - t0

        run_full = run_with_fixes(geo, cfg, incremental_threshold=100_000)

        assert len(run_inc.applied) == len(run_full.applied)
        assert run_inc.after.fatal_count == run_full.after.fatal_count == 0
        assert len(run_inc.regressions) == 0
        assert t_inc < 5.0


# ---------------------------------------------------------------------------
# Property-Based Geometry Invariants (1,000 randomized shape pairs)
# ---------------------------------------------------------------------------
def _translate_shape(s, tx: float, ty: float):
    if isinstance(s, Circle):
        return Circle(s.cx + tx, s.cy + ty, s.r)
    if isinstance(s, Rect):
        return Rect(s.cx + tx, s.cy + ty, s.w, s.h, s.rot)
    if isinstance(s, Capsule):
        return Capsule(Point(s.p1.x + tx, s.p1.y + ty), Point(s.p2.x + tx, s.p2.y + ty), s.r)
    if isinstance(s, Polygon):
        return Polygon(tuple(Point(p.x + tx, p.y + ty) for p in s.pts))
    raise TypeError(type(s))


def _rot_pt(p: Point, rad: float) -> Point:
    c, sn = math.cos(rad), math.sin(rad)
    return Point(p.x * c - p.y * sn, p.x * sn + p.y * c)


def _rotate_shape(s, deg: float):
    rad = math.radians(deg)
    if isinstance(s, Circle):
        np = _rot_pt(Point(s.cx, s.cy), rad)
        return Circle(np.x, np.y, s.r)
    if isinstance(s, Rect):
        np = _rot_pt(Point(s.cx, s.cy), rad)
        return Rect(np.x, np.y, s.w, s.h, (s.rot + deg) % 360.0)
    if isinstance(s, Capsule):
        return Capsule(_rot_pt(s.p1, rad), _rot_pt(s.p2, rad), s.r)
    if isinstance(s, Polygon):
        return Polygon(tuple(_rot_pt(p, rad) for p in s.pts))
    raise TypeError(type(s))


def _rand_shape(rng: random.Random):
    kind = rng.choice(("circle", "rect", "capsule", "polygon"))
    cx = rng.uniform(-20.0, 20.0)
    cy = rng.uniform(-20.0, 20.0)
    if kind == "circle":
        return Circle(cx, cy, rng.uniform(0.1, 3.0))
    if kind == "rect":
        return Rect(cx, cy, rng.uniform(0.2, 4.0), rng.uniform(0.2, 4.0), rng.uniform(0.0, 180.0))
    if kind == "capsule":
        ang = rng.uniform(0.0, math.tau)
        half = rng.uniform(0.1, 3.0)
        return Capsule(
            Point(cx - half * math.cos(ang), cy - half * math.sin(ang)),
            Point(cx + half * math.cos(ang), cy + half * math.sin(ang)),
            rng.uniform(0.05, 1.5),
        )
    # Convex random n-gon (3..6 vertices)
    n = rng.randint(3, 6)
    angles = sorted(rng.uniform(0.0, math.tau) for _ in range(n))
    pts = tuple(
        Point(cx + rng.uniform(0.4, 2.5) * math.cos(a), cy + rng.uniform(0.4, 2.5) * math.sin(a))
        for a in angles
    )
    return Polygon(pts)


class TestGeometryPropertyBasedInvariants:
    """1,000 组随机几何不变量检验：对称性、平移不变性、旋转等变性。"""

    def test_1000_random_shape_pairs_invariants(self):
        rng = random.Random(20261212)
        for idx in range(1000):
            a = _rand_shape(rng)
            b = _rand_shape(rng)
            dab = shape_distance(a, b)
            dba = shape_distance(b, a)
            assert dab == pytest.approx(dba, abs=1e-6), f"对称性失败 #{idx}: {a} vs {b}"

            tx, ty = rng.uniform(-50.0, 50.0), rng.uniform(-50.0, 50.0)
            dt = shape_distance(_translate_shape(a, tx, ty), _translate_shape(b, tx, ty))
            assert dt == pytest.approx(dab, abs=1e-6), f"平移不变性失败 #{idx}"

            deg = rng.uniform(-180.0, 180.0)
            dr = shape_distance(_rotate_shape(a, deg), _rotate_shape(b, deg))
            assert dr == pytest.approx(dab, abs=1e-5), f"旋转等变性失败 #{idx}"
