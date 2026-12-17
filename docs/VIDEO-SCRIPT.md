# dfm-guard v0.7.0 演示视频可执行分镜脚本（90 秒冲金精华版 + 5 分钟完整版）

> **参赛话题（视频标题或简介必须完整保留）**：`#嘉立创EDA AI生态热身赛`
> **赛道**：工具生态赛道 · **版本**：`v0.7.0` · **录制要求**：1080p、终端字号 ≥ 16pt、全程真实运行不剪掉等待、不虚构未跑结果。

## 录制前 30 秒环境检查

```bash
dfm-guard version                                # dfm-guard 0.7.0
dfm-guard rules                                  # 15 条已注册内置规则（13 条工艺几何 + 2 条物理查表）
pytest tests/ -q                                 # 539 passed, 7 skipped (546 collected, 含 [bench])
```

## 一、90 秒冲金「一镜到底」精华版（建议置顶在 README 与参赛贴首屏）

| 时间段 | 画面内容 | 现场操作 / 命令 | 旁白核心要点（直奔“避坑 + 省钱”王牌） |
|---|---|---|---|
| **0:00–0:20** | **真实开源板秒级抓出 18 处致命短路** | 浏览器打开 `docs/demo/ra6e2_real_board_workbench.html`（或运行 `dfm-guard demo --geometry third_party/aidileide/case1-ra6e2-mcu-devboard/board/pcb/PCB1_1.epcb2 --out out/ra6e2.html`） | 不装桌面端、零网络直读立创开源板 `RA6E2 PCB1_1.epcb2`，~156ms 检出 **18 处 0.051 mm 异网短路**（低于嘉立创 0.127 mm 下限）；点击热点右侧直接给出 **3mm 局部物理拓扑护栏**（网络敏感度、±X/±Y 净空余量、禁改红线），让 AI 与工程师知道往哪边挪最安全。 |
| **0:20–0:45** | **EDA 专业版伴侣侧边栏：一键扫描 + 坐标定位 + SMT 预审** | 终端运行 `dfm-guard serve`，在立创 EDA 专业版打开 `dfm-guard 伴侣工作台 v0.7.0` 侧边栏（4 标签：DFM 违例 / 单板拼板 / 多板混拼 / SMT 预审） | 点击违例直接定位板面坐标；切到 **SMT 预审** 立即给出钢网厚度建议、Mark 点检查、夹边风险与盘中孔提示。 |
| **0:45–1:15** | **全赛道独家王牌：多板混拼省钱 + `.eprj3` 原生拼板** | 在侧边栏切到 **多板混拼**，输入 `MCU:45x30:2 / PWR:35x20:2 / KEY:30x18:2` 点击求解（或终端运行 `dfm-guard multi-panel`） | 把多块打样小板自动排入 `≤100×100mm` 特价框，同步输出通切 V-CUT 可行性、板材面积参考省钱对比，并支持原生写回可打开的 `.eprj3` 拼板工程。 |
| **1:05–1:30** | **物理查表规则插入段（25 秒）：线宽载流查表** | 打开配置声明 `VBAT: 2.0` → 运行 `dfm-guard scan --geometry cases/case4_physics_current/extracted.json` → 高亮 `T_VBAT_THIN` 违例（实测 0.20 mm，2 A / ΔT20℃ 1oz 外层需 0.516 mm，依据 IPC-2221 查表，双源对照见 `docs/IPC2221_CROSSCHECK.md`） | “工艺查得出来，电流也算得出来，都是查表，出处写进每条报告；未声明电流的网络一律静默，不报不猜。” |
| **1:15–1:30** | **Agent 4 步 MCP 闭环与工程红线收尾** | 终端运行 `python scripts/agent_demo.py`（4/4 PASS）与 `python scripts/ci.py`（4 PASS / 1 SKIP） | 零依赖 stdio MCP（14 工具）让任意 AI 画板 Agent 拥有确定性制造后端；15 条内置规则（13 条工艺几何 + 2 条物理查表）严格对齐嘉立创工艺页、546 项测试门禁全绿，诚实定位为官方 JLCDFM 下单前的离线第一道网。 |

## 二、5 分钟评委完整技术演练分镜

| 时间段 | 镜头主题 | 现场执行命令 / 画面操作 | 旁白核心要点 |
|---|---|---|---|
| **0:00–0:50** | **零安装离线可视化工作台（合成修复闭环 + 真实开源板）** | 双击打开 `docs/demo/workbench.html` 与 `docs/demo/ra6e2_real_board_workbench.html` | 单文件零 CDN 离线打开：左侧板图 SVG 热点联动右侧违例、3mm 局部物理拓扑护栏、修复前后一键切换（3 fatal → 0 fatal）及底部拼板 TOP-3 卡片。 |
| **0:50–2:00** | **立创 EDA 专业版侧边栏 + 零依赖本地轻桥 `dfm-guard serve`** | `dfm-guard serve` + 展示 `extensions/lceda-dfm-guard/iframe/panel.html` 四个标签页（DFM 扫描 / 单板拼板 / 多板混拼 / SMT 预审） | 纯 Python 标准库本地轻桥（`127.0.0.1:18765`），零外网暴露；在 EDA 侧边栏直接完成扫板定位、多板混拼省钱与 SMT 贴片预审。 |
| **2:00–3:10** | **AI 的制造门禁后端：14 个 MCP 工具 + `dfm_local_context`** | `python scripts/agent_demo.py` 并展示 `docs/compatibility/gemini_antigravity.md` | 4 步 stdio MCP 闭环（扫描 → 事务安全修复 + 防断网门禁 → 复验 0 fatal → 拼板 TOP-3），配合 `dfm_local_context` 为 `MANUAL` 违例提供确定性物理拓扑上下文。 |
| **3:10–4:20** | **与官方 JLCDFM 互补：三向对账 + 真板混淆矩阵 + 自定义规则 SDK** | 1. `dfm-guard diff-jlcdfm --geometry cases/case1_clearance/extracted.json --jlcdfm data/sample_jlcdfm_report.json --out out/diff.html`<br>2. 展示 `docs/CONFUSION_MATRIX.md` 与 `docs/COVERAGE_MATRIX.md` | 官方 JLCDFM 是下单终判，`dfm-guard` 是可进 CI/MCP 的离线第一道网；混淆矩阵分栏统计内置基线与 10 块真实开源 LCEDA 板（均 0 FN / 0 FP），支持 `--rules-dir` 30 行扩展自定义规则。 |
| **4:20–5:00** | **工程质量与诚实边界收尾** | 运行 `python scripts/ci.py`、`python scripts/doc_consistency_audit.py`、`python scripts/run_judge_demo.py` | 13 条工艺几何 + 2 条物理查表规则不替代官方阻抗/3D/电镀终审；Windows 默认 `git clone` 零报错（最长路径 94 字符，CI 门禁 `≤120` 字符）；546 项测试与文档代码级防漂移全绿。视频简介附 `#嘉立创EDA AI生态热身赛`。 |