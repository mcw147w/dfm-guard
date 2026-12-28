# 多厂商模型与 TRAE 接入记录

2026-12-26 复核。前三列结果来自同一套历史公开开发样例，按 Q1、Q2、Q3 顺序，每题一次。✓ 为该协议逐项符合，× 为该题未通过。下表**没有把两种评分协议的结果相加**。

| 模型厂商与本地量化版本 | 无工具 | 规定调用 dfm_scan | 严格 stdio 核对 | 严格结果 |
| --- | --- | --- | --- | --- |
| Alibaba · Qwen3.5-4B-Q4_K_M | × × ✓ | ✓ ✓ ✓ | ✓ ✓ ✓ | 3/3 |
| IBM · granite-4.0-h-micro-Q4_K_M | × × ✓ | ✓ × ✓ | ✓ ✓ ✓ | 3/3 |
| Mistral · Ministral-3-3B-Instruct-2512-Q4_K_M | × × × | ✓ × ✓ | ✓ ✓ ✓ | 3/3 |
| Google · gemma-4-E2B-it-Q4_K_M | × × × | ✓ × ✓ | ✓ ✓ × | 2/3 |

[逐题结果、协议及记录摘要](validation/model-results.json) · [配对运行器](../scripts/run_model_trial.py) · [stdio 客户端与复放器](../scripts/verify_model_stdio.py)

**怎样理解这张表。** 使用同一个本地推理宿主加载四家模型，以冻结时的开发版为准。引擎指纹 `48b16eb6…`，历史配对协议 `ce5327e3…`。这次重新核对了对应历史源码、24 份配对记录和 12 个 stdio 结果，未重新发起模型推理。当前工程在那之后还修改过拼板实现。这里不代表四款厂商原生客户端，不计作独立新板盲测，也不能据此推算全部 PCB 的正确率。

- **配对组**使用相同公开题面和 JSON 输出格式。无工具组只读题面。有工具组明确要求调用唯一的 `dfm_scan`，锁定安全参数并在进程内分发工具。温度 0，种子 42，单次输出上限 512 tokens。核对原始致命数、全部规则集合、内存修复动作数、复扫致命数及总数。四家各有三次成功工具调用，只有 Qwen 三题答案都正确。第二题中 Granite、Gemma 只列出钢网开窗，Ministral 漏了丝印压焊盘。
- **严格 stdio 组**通过真正的标准输入输出启动本地 MCP 服务。只向模型暴露一个扫描工具，使用 `tool_choice=auto` 并明确要求扫描。核对总数、致命、加价、拖延，以及每项的规则名、级别、实测值、阈值和修复提示。Gemma 在第三题返回了一个占位条目，尽管总数为零，该题仍判错。此组不要求逐个复述 `fixes[].params`。
- **早期 Gemini / Antigravity** 另保留[历史集成记录](compatibility/gemini_antigravity.md)。记录属于不同版本和任务，未纳入上表。

## TRAE CN 终端转录

TRAE CN 3.4.44 在同一会话中通过三个终端进程执行公开案例。三份回执的输入摘要在运行前后相同，工具退出码均为 0。表中四个数字依次表示总数、致命、加价和拖延。

| 输入 | 修前 | 内存复扫 | 应用数 | 新增回归 | 核对字段 |
| --- | --- | --- | --- | --- | --- |
| Q1 · case1_clearance | 3 / 3 / 0 / 0 | 0 / 0 / 0 / 0 | 3 | 0 | 19/19 |
| Q2 · case2_mask | 3 / 1 / 2 / 0 | 1 / 0 / 1 / 0 | 2 | 0 | 19/19 |
| Q3 · case3_baseline | 0 / 0 / 0 / 0 | 0 / 0 / 0 / 0 | 0 | 0 | 4/4 |

三个案例的四个修前数字加上六处违例各五个字段，一共 42/42。完整结构化修复参数只在工具输出里，未逐项转录到最终答复。Q2 和 Q3 的终端执行时间重叠。会话显示的模型标签不足以证明实际路由、收费或许可状态，故只列为终端集成转录。未记录为原生 MCP、独立对话或第五家模型通过。

## 在本分支复现三例

先按 README 安装，然后执行。无需调用在线模型。

```bash
python -m dfm_agent scan --geometry cases/case1_clearance/extracted.json --apply --deterministic --out out/q1 --json
python -m dfm_agent scan --geometry cases/case2_mask/extracted.json --apply --deterministic --out out/q2 --json
python -m dfm_agent scan --geometry cases/case3_baseline/extracted.json --apply --deterministic --out out/q3 --json
python -m pytest tests/test_verify_model_stdio.py tests/test_run_model_trial.py -q
```

历史模型复放只适用于匹配的源码、题面和回执。公开分支提供结果、方法和摘要，原始运行记录与 TRAE 会话不公开。
