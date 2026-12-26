"""按需使用的格式校验夹具，收集阶段不探测或调用 EDA。"""

import subprocess

import pytest


@pytest.fixture
def simulated_format_pass(monkeypatch):
    """仅供测试写回结构的用例显式选择。意外调用其他命令直接失败。"""
    def run(args, **kwargs):
        assert args[1:3] == ["format", "validate"]
        return subprocess.CompletedProcess(args, 0, stdout='{"ok":true,"problems":[]}')

    monkeypatch.setattr(subprocess, "run", run)


@pytest.fixture
def official_cli():
    """只允许缺少校验器时跳过，找到后所有执行、解析异常都必须失败。"""
    from dfm_agent.validate import cli_available

    if not cli_available():
        pytest.skip("未找到 lceda-pro（可用 LCEDA_EXE 指定路径）")
