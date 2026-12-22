"""官方格式校验器封装的测试。

重点：
  1. CompareResult.clean 的判定逻辑（不新增问题/错误/错误码）
  2. lceda-pro 不可用时正确返回 available=False（不假装通过）
  3. 真实文件校验（有 lceda-pro 且参考板在时）
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from dfm_agent.validate import (
    CompareResult,
    ValidateResult,
    cli_available,
    compare,
    validate_file,
)

REFERENCE = (Path(__file__).resolve().parents[1]
             / ".cowork-temp/reference/using-easyeda-cli-to-design-pcb-with-ai-main"
             / "board/rev3-4layer")


def _vr(total=20, errors=0, codes=None) -> ValidateResult:
    probs = [{"severity": "warning", "code": c} for c in (codes or [])]
    probs += [{"severity": "warning", "code": "X"}] * max(0, total - len(probs))
    probs += [{"severity": "error", "code": "E"}] * errors
    return ValidateResult(
        available=True, ok=True, problems=probs, errors=errors,
        warnings=len(probs) - errors,
        codes={p["code"] for p in probs},
    )


class TestCompareLogic:
    def test_clean_when_identical(self):
        c = CompareResult(available=True, before=_vr(), after=_vr())
        assert c.delta_total == 0
        assert c.delta_errors == 0
        assert c.new_codes == set()
        assert c.clean

    def test_not_clean_when_more_problems(self):
        c = CompareResult(available=True, before=_vr(total=20),
                          after=_vr(total=21))
        assert c.delta_total == 1
        assert not c.clean

    def test_not_clean_when_more_errors(self):
        c = CompareResult(available=True, before=_vr(errors=0),
                          after=_vr(errors=1))
        assert c.delta_errors == 1
        assert not c.clean

    def test_not_clean_when_new_code(self):
        c = CompareResult(available=True,
                          before=_vr(codes=["A", "B"]),
                          after=_vr(codes=["A", "B", "CRLF_DETECTED"]))
        assert "CRLF_DETECTED" in c.new_codes
        assert not c.clean

    def test_clean_when_fewer_problems(self):
        c = CompareResult(available=True, before=_vr(total=22),
                          after=_vr(total=20))
        assert c.delta_total == -2
        assert c.clean

    def test_unavailable_never_claims_clean(self):
        c = CompareResult(available=False, reason="lceda-pro 不可用")
        assert not c.clean
        assert "未校验" in c.summary()

    def test_failed_validation_is_not_zero_delta(self, tmp_path, monkeypatch):
        pcb = tmp_path / "board.epcb2"
        pcb.touch()
        for stdout in ("", "{}", '{"ok":false,"error":"no result"}'):
            def invalid_response(*args, **kwargs):
                return subprocess.CompletedProcess([], 1, stdout=stdout)
            monkeypatch.setattr(subprocess, "run", invalid_response)
            result = compare(pcb, pcb)
            assert result.available and not result.clean
            assert "未完成校验" in result.summary()
        assert not CompareResult(available=True, before=_vr()).clean

    def test_summary_contains_numbers(self):
        c = CompareResult(available=True, before=_vr(total=20),
                          after=_vr(total=20))
        s = c.summary()
        assert "20" in s and "增量 +0" in s

    def test_to_dict_shape(self):
        c = CompareResult(available=True, before=_vr(), after=_vr())
        d = c.to_dict()
        assert d["available"] is True
        assert d["clean"] is True
        assert d["before"]["total"] == d["after"]["total"]


class TestMissingFile:
    def test_missing_file_reports_error(self, tmp_path):
        r = validate_file(tmp_path / "nope.epcb2")
        assert r.available
        assert r.ok is False
        assert "不存在" in r.reason


@pytest.mark.skipif(not REFERENCE.exists(), reason="官方参考板未落盘")
class TestRealValidation:
    def test_compare_original_with_itself_is_clean(self):
        if not cli_available():
            pytest.skip("lceda-pro 不可用")
        epcb = next(REFERENCE.rglob("*.epcb2"))
        c = compare(epcb, epcb)
        if not c.available:
            pytest.skip("校验器不可用")
        assert c.delta_total == 0
        assert c.clean

    def test_original_file_validates(self):
        if not cli_available():
            pytest.skip("lceda-pro 不可用")
        epcb = next(REFERENCE.rglob("*.epcb2"))
        r = validate_file(epcb, lenient=True)
        if not r.available:
            pytest.skip("校验器不可用")
        # lenient 下旧版编辑器文件应为 ok
        assert r.ok is True
        assert r.errors == 0
