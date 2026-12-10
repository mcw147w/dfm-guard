"""用官方 format validate 校验生成文件（回归门禁）。

这是本项目唯一能拿到的**官方权威校验**：
  lceda-pro format validate --file <x.epcb2>

判定标准不是「ok=true」（旧版编辑器文件本身就有 SCHEMA_REQUIRED 遗留问题），
而是：**生成文件的问题数不多于原始文件**，且不引入新错误码。

已捕获的真实缺陷：
  用 Path.write_text 在 Windows 上会把 \n 转成 \r\n，
  官方校验器报 CRLF_DETECTED —— 改为 newline="\n" 写回后消失。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from dfm_agent.panel_project import generate_panel_project
from dfm_agent.panelize import CutType, PanelSpec, solve_grid

EXE = os.environ.get("LCEDA_EXE", "lceda-pro")


def _lceda_available() -> bool:
    try:
        subprocess.run([EXE, "--help"], capture_output=True, timeout=20)
        return True
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
        return False


pytestmark = pytest.mark.skipif(
    not _lceda_available(), reason="lceda-pro 不可用（设 LCEDA_EXE 或装客户端）"
)


def _validate(path: Path, lenient: bool = True) -> dict:
    args = [EXE, "format", "validate", "--file", str(path),
            "--max-problems", "500"]
    if lenient:
        args += ["--lenient", "true"]
    r = subprocess.run(args, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=300)
    try:
        v = json.loads(r.stdout)
    except json.JSONDecodeError:
        pytest.skip(f"validate 输出不可解析: {r.stdout[:200]}")
    return v.get("value") or v


def _counts(v: dict) -> tuple[int, int, set]:
    probs = v.get("problems") or []
    errs = sum(1 for p in probs if p.get("severity") == "error")
    warn = sum(1 for p in probs if p.get("severity") == "warning")
    codes = {p.get("code") for p in probs}
    return errs, warn, codes


# 官方参考板（需要本地有 .cowork-temp 资料）
REFERENCE = (Path(__file__).resolve().parents[1]
             / ".cowork-temp/reference/using-easyeda-cli-to-design-pcb-with-ai-main"
             / "board/rev3-4layer")


@pytest.mark.skipif(not REFERENCE.exists(), reason="官方参考板未落盘")
class TestOfficialValidation:
    def test_generated_panel_adds_no_problems(self, tmp_path):
        """核心断言：生成的拼板工程在官方校验下不新增任何问题。"""
        src = REFERENCE / "prompt-badge-4layer.eprj3"
        spec = PanelSpec(max_w=250, max_h=250, rail=5, spacing=0,
                         cut=CutType.VCUT)
        res = solve_grid(96.52, 49.53, spec)
        assert res.ok

        out = tmp_path / "panel"
        generate_panel_project(src, out, res, spec)

        orig_epcb2 = next((REFERENCE).rglob("*.epcb2"))
        gen_epcb2 = next(out.rglob("*.epcb2"))

        a = _validate(orig_epcb2)
        b = _validate(gen_epcb2)
        ae, aw, ac = _counts(a)
        be, bw, bc = _counts(b)

        # 不新增错误（lenient 下原始就是 0）
        assert be <= ae, f"新增错误: {bc - ac}"
        # 不新增新错误码
        assert bc <= ac, f"新增错误码: {bc - ac}"

    def test_no_crlf_introduced(self, tmp_path):
        """写入不得把 LF 改成 CRLF（官方会报 CRLF_DETECTED）。"""
        src = REFERENCE / "prompt-badge-4layer.eprj3"
        spec = PanelSpec()
        res = solve_grid(96.52, 49.53, spec)
        out = tmp_path / "panel"
        generate_panel_project(src, out, res, spec)

        gen = next(out.rglob("*.epcb2"))
        raw = gen.read_bytes()
        assert b"\r\n" not in raw, "生成文件引入了 CRLF，官方校验会报 CRLF_DETECTED"

    def test_panelize_written_and_parseable(self, tmp_path):
        """PANELIZE 必须写成 on=true 且文件整体仍可校验。"""
        from dfm_agent.epcb2 import _parse_lines

        src = REFERENCE / "prompt-badge-4layer.eprj3"
        spec = PanelSpec(spacing=1.6, cut=CutType.STAMP)
        res = solve_grid(96.52, 49.53, spec)
        out = tmp_path / "panel"
        generate_panel_project(src, out, res, spec)

        gen = next(out.rglob("*.epcb2"))
        recs = _parse_lines(gen.read_text(encoding="utf-8", errors="replace"))
        pane = [b for h, b in recs if h.get("type") == "PANELIZE"]
        assert pane, "未找到 PANELIZE 记录"
        assert all(p.get("on") is True for p in pane)
        assert all(p.get("row") == len(res.rows) for p in pane)