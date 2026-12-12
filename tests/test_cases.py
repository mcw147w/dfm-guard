"""三个测试案例的端到端验收。

官方要求「至少 3 个可运行的测试案例，README 写明安装步骤、运行命令和预期结果」，
这个文件就是那三个案例的机器可验证版本。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from dfm_agent.config import load_config
from dfm_agent.extractor import from_json_file
from dfm_agent.scanner import scan

ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "cases"


@pytest.fixture(scope="module")
def cfg():
    return load_config()


def _scan(case: str, cfg):
    geo = from_json_file(CASES / case / "extracted.json")
    return scan(geo, cfg=cfg)


class TestCase1Clearance:
    """人工埋入 4 处缺陷，预期全部检出。"""

    def test_defect_count(self, cfg):
        r = _scan("case1_clearance", cfg)
        # 埋点：焊盘间距 / 阻焊桥 / 过孔环宽 / 线宽
        assert len(r.violations) == 4, [v.message for v in r.violations]

    def test_all_rules_hit(self, cfg):
        r = _scan("case1_clearance", cfg)
        hit = set(r.by_rule())
        expected = {
            "clearance_pad_pad",
            "soldermask_bridge",
            "via_annular_ring",
            "trace_width",
        }
        assert hit == expected

    def test_fatal_count(self, cfg):
        r = _scan("case1_clearance", cfg)
        assert r.fatal_count == 4

    def test_exit_code_nonzero(self, cfg):
        r = _scan("case1_clearance", cfg)
        assert r.exit_code() == 1

    def test_every_violation_has_fix(self, cfg):
        r = _scan("case1_clearance", cfg)
        assert len(r.fixes) == len(r.violations)

    def test_violation_has_basis(self, cfg):
        r = _scan("case1_clearance", cfg)
        for v in r.violations:
            assert v.basis, f"{v.rule_id} 缺少工艺依据"


class TestCase2Mask:
    """跨工艺域：阻焊桥 / 钢网开窗 / 丝印。"""

    def test_defect_count(self, cfg):
        r = _scan("case2_mask", cfg)
        assert len(r.violations) == 4, [v.message for v in r.violations]

    def test_all_rules_hit(self, cfg):
        r = _scan("case2_mask", cfg)
        assert set(r.by_rule()) == {
            "clearance_pad_pad",
            "soldermask_bridge",
            "paste_aperture",
            "silk_on_pad",
        }

    def test_severity_split(self, cfg):
        r = _scan("case2_mask", cfg)
        assert r.fatal_count == 2
        assert r.cost_count == 2


class TestCase3Baseline:
    """合规板 —— 验证不误报，这是最难的一项。"""

    def test_zero_violations(self, cfg):
        r = _scan("case3_baseline", cfg)
        assert r.violations == [], [v.message for v in r.violations]

    def test_exit_code_zero(self, cfg):
        r = _scan("case3_baseline", cfg)
        assert r.exit_code() == 0

    def test_geometry_parsed(self, cfg):
        r = _scan("case3_baseline", cfg)
        assert r.geometry_stats["pads"] > 0
        assert r.geometry_stats["vias"] > 0


class TestCrossCaseInvariants:
    """跨案例的稳定性约束。"""

    def test_no_rule_crash(self, cfg):
        """任何案例都不应出现「规则执行异常」。"""
        for case in ("case1_clearance", "case2_mask", "case3_baseline"):
            r = _scan(case, cfg)
            crashed = [v for v in r.violations if "规则执行异常" in v.message]
            assert not crashed, f"{case} 有规则崩溃: {[c.message for c in crashed]}"

    def test_deterministic(self, cfg):
        """同一输入两次扫描结果完全一致（可回归）。"""
        a = _scan("case1_clearance", cfg)
        b = _scan("case1_clearance", cfg)
        assert [v.vid for v in a.violations] == [v.vid for v in b.violations]
        assert a.by_rule() == b.by_rule()

    def test_vid_stable(self, cfg):
        """违例 ID 稳定，便于报告与修复对照。"""
        a = _scan("case2_mask", cfg)
        b = _scan("case2_mask", cfg)
        assert {v.vid for v in a.violations} == {v.vid for v in b.violations}
