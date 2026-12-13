# Agent 端到端 MCP 闭环演示（dfm-guard 作为 AI 的制造门禁后端）

> **定位**：`dfm-guard` 不替代画板 AI，而是作为任何画板/编码 Agent（Gemini / Antigravity、Claude Code、Cursor、DeepSeek MCP 宿主等）的**确定性制造门禁后端**——通过零依赖 stdio MCP Server（`dfm-guard mcp`，JSON-RPC 2.0）把「生成 → 扫描 → 事务修复 → 拼板下单」串成可复现闭环。

## 一、固定四步闭环流程

| 步骤 | MCP 工具 | 典型入参 | 期望输出 |
|---:|---|---|---|
| 1 | `dfm_scan` | `geometry_path="cases/case1_clearance/extracted.json", apply_fixes=False` | 检出 3 条 `fatal`（焊盘间距、线宽、过孔焊环） |
| 2 | `dfm_scan` | `geometry_path="cases/case1_clearance/extracted.json", apply_fixes=True` | 事务安全修复应用 `3/3` 项（含连通性门禁防断网） |
| 3 | 复验断言 | 读取 `after.summary.fatal` | 修复后 `0 fatal`（`0 total`） |
| 4 | `panelize_solve` | `board_w=40, board_h=30, qty=30, cut="vcut"` | 输出 TOP-3 拼板方案（含 `≤100×100` 特价框与面积估算） |

## 二、一键复现命令

```bash
# 运行真实 stdio JSON-RPC 2.0 端到端闭环（不依赖外网、不消耗 Token）
python scripts/agent_demo.py

# 导出真实执行记录到 Markdown
python scripts/agent_demo.py --write-md docs/compatibility/gemini_antigravity.md
```

## 三、多宿主兼容实测记录

| 宿主 / 模型 | 状态 | 记录文件 |
|---|---|---|
| Gemini / Antigravity（MCP Stdio） | **已实测通过（4/4 PASS）** | [`docs/compatibility/gemini_antigravity.md`](compatibility/gemini_antigravity.md) |
| DeepSeek（MCP 兼容客户端） | 待真机实测（已提供标准化复测模板） | [`docs/compatibility/deepseek_template.md`](compatibility/deepseek_template.md) |
| Claude Code（MCP Stdio） | 待真机实测（已提供标准化复测模板） | [`docs/compatibility/claude_code_template.md`](compatibility/claude_code_template.md) |

> **透明原则**：所有兼容记录均须来自真实 MCP 会话或 `scripts/agent_demo.py` 实测输出，未实测宿主明确标注「待真机实测」，绝不编造对话日志。
