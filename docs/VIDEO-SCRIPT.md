# dfm-guard v0.8.0-rc.1 内部候选演示脚本草案（3 分钟真实 AI 客户端一镜到底）

> **参赛话题（视频标题或简介必须完整保留）**：`#嘉立创EDA AI生态热身赛`
> **赛道**：工具生态赛道 · **包内版本** `0.8.0`（待验收） · **录制要求**：1080p、终端字号 ≥ 16pt、全程真实运行不剪掉等待、不虚构未跑结果。

## 一、录制前 30 秒环境检查

Windows Python 3.12.10 实测 **996 collected**，**994 passed, 2 skipped**。两项跳过分别因未安装 Shapely、缺少外部多板工程样本。 录制时以实际输出为准，收集数和通过数应分别说明。

```bash
dfm-guard version                                # 预期 dfm-guard 0.8.0
dfm-guard rules                                  # 15 条已注册内置规则（13 条工艺几何 + 2 条物理查表）
pytest tests/ -q                                 # 展示时以实际运行结果为准
node extensions/lceda-dfm-guard/scripts/build_eext.mjs   # 生成 dist/lceda-dfm-guard-0.8.0.eext
dfm-guard serve                                  # 本地轻桥 127.0.0.1:18765（配合嘉立创 EDA 侧边栏）
```

## 二、MCP 客户端配置片段（直接复制，录制零卡壳）

把下面片段粘贴进项目 [LICENSE](../LICENSE) 允许且支持 stdio MCP 的 AI 客户端（例如 Antigravity / Codex / DSH）：

```json
{
  "mcpServers": {
    "dfm-guard": {
      "command": "python",
      "args": ["-m", "dfm_agent", "mcp"]
    }
  }
}
```

> 等价命令行：`dfm-guard mcp` 或 `python -m dfm_agent mcp`。挂载成功后客户端应看到 **14 工具**（含 `dfm_scan` / `dfm_rules` / `dfm_local_context` / `panelize_solve` 等），全部为确定性 JSON-RPC 2.0 工具。
> **工作目录说明**：MCP Server 已内置仓库根目录回退解析，支持从任意工作目录启动并直接识别仓库相对路径（如 `third_party/...`）；若客户端使用未执行 `pip install -e .` 的隔离 Python，请把 `command` 填为绝对 Python 路径，并将 `cwd` 设为 dfm-guard 仓库目录。

## 三、3 句可直接复制的自然语言提示词

1. **第一方案例扫描与定位建议**
> 请用 dfm-guard 扫描第一方 `cases/case1_clearance/extracted.json`，返回实际 Fatal/Cost/Delay、测量值与规则阈值；对最严重违例给出有证据的修复建议。
2. **三例边界与零违例**
> 扫描 `cases/case2_mask/extracted.json` 与 `cases/case3_baseline/extracted.json`；对比各自预期和实际结果，不把未声明物理参数当作已验证。
3. **一键拼板与成本估算（≤100×100mm 特价框）**
> 用 `cases/case1_clearance/extracted.json` 求解目标 30 片拼板方案，返回真实布局、工艺限制和估算费用；没有同口径官网报价时不宣称净降本。

> **可复现口径（第一方案例；现场展示实际输出）**：
> - case1：3 项 Fatal（焊盘间距、过孔环宽、线宽），当前 R1 已实机扫描；历史 P3-1 仅验证本案例的内存修复预演。
> - case2：3 项（Fatal 1 / Cost 2 / Delay 0）；case3：0 项。物理参数缺失时不能将未评估情况称作通过，查表不是仿真。
> - 拼板只展示实际求解值与约束。理论估算、官网报价、实际制造收费分别标明；未清权第三方板及素材不得进入演示。

## 四、3 分钟一镜到底分镜表

| 时间段 | 画面 / 现场操作 | 旁白与硬证据 |
|---|---|---|
| **0:00–0:20** | 开场：展示板厂退单 / 加价 / 返修三个真实痛点，切到已挂载 `dfm-guard` **14 工具** stdio MCP Server 的真实 AI 客户端界面（工具列表可见 14 个确定性工具） | 官方免费 JLCDFM 擅长云端终审与 GUI，但无法被 AI Agent / CI 无人离线直调；dfm-guard 是下单前的确定性离线第一道网，AI 客户端挂上就能直接调用。 |
| **0:20–1:15** | **自然语言扫描**：扫描 `cases/case1_clearance/extracted.json` 并展示实际返回与修复建议 | 预期 3 项 Fatal，展示规则、测量、阈值。只有现场实跑的工具才计入演示。 |
| **1:15–1:45** | **扫描边界**：依次扫描第一方 case2 与 case3 | 预期 3 项（Fatal 1 / Cost 2）及 0 项；物理参数未声明不能称已验证。 |
| **1:45–2:20** | **一键拼板**：使用第一方 case1 生成 30 片目标拼板 | 显示实际布局、工程边界、估算与真实报价的区别，不声称未验证的降本。 |
| **2:20–2:35** | **历史实机证据**：LCEDA Pro 中展示 v0.7.3 R1 候选、第一方案例扫描或断桥重连 | R1 三例与断桥恢复已观察。复杂并发为模拟证据；如需真实图元定位，必须另用已清权样本现场验证。 |
| **2:35–3:00** | **收尾定格**：只展示与候选同提交的 CI 结果（待补），历史标注 47 条（复算 16，缺缓存 31；FN/FP 仅复算范围），仓库与赛事话题 | 15 条内置规则（13 工艺几何 + 2 物理查表）、7 套内置工艺预设、14 工具 MCP Server；[历史 CI #49](https://github.com/mcw147w/dfm-guard/actions/runs/51695209235) 9/9，真实制造终审仍由官方负责。<https://github.com/mcw147w/dfm-guard> · `#嘉立创EDA AI生态热身赛` |

## 五、录制要点

- **必须展示真实运行**：AI 客户端调用、JSON 结果和已清权素材的 GUI 操作现场触发；不得把截图、历史定位或模拟当成本次目标实机通过。
- **AI 客户端先挂好 MCP**：录制前用 §二 的配置片段确认 `tools/list` 返回 14 个工具，避免现场配置卡壳。
- **终端字号 ≥ 16pt**，分辨率 1080p；中文编码先设好 `chcp 65001`、`$env:PYTHONUTF8 = "1"`。
- **不要剪辑掉等待**：扫描本身是毫秒级，真实等待比剪接更有说服力。
- **视频简介必须含** `#嘉立创EDA AI生态热身赛`（完整保留，不要拆开或改写）。
