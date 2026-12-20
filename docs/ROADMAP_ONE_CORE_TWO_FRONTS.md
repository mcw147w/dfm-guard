# dfm-guard 演进路线图：一个内核、两条战线（12 周可执行蓝图）

> **一句话定位**：AI 时代的确定性 DFM pre-flight 门禁——CLI 退出码管 CI，MCP 管 AI Agent，SARIF / JUnit 管代码扫描，安全修复管落地。
> **明确不做**：不做又一个 DFM GUI，**不替代**嘉立创官方 JLCDFM 与工厂 CAM 最终审核，不做在线托管服务。

---

## 一、生产端三层身份与边界

1. **设计侧 CI 门禁**（已就绪）：在 `git commit` / PR / 流水线里跑确定性扫描，通过退出码、基线抑制（`--baseline`）、SARIF v2.1.0 与 JUnit XML 拦住新增致命工艺问题。
2. **下单前预检**（已就绪）：15 条内置规则（13 条工艺几何 + 2 条物理查表）+ SMT 贴片预审 + 拼板安全校验 + 离线单文件 HTML / 交互式浏览器体验页。
3. **SMT / 拼板备料预审**（持续补齐）：Mark 点、钢网厚度、6 层免费盘中孔邻近插件孔、半孔 × V-CUT 边级冲突校验；工厂 CAM 最终口径只做透明对账，**永不越位**。

---

## 二、共用内核（两条战线的共同地基）

| 核心资产 | 当前状态 | 交付物与门禁 |
|---|---|---|
| **规则对账表（15 条内置规则：13 条工艺几何 + 2 条物理查表，另含 SMT + 拼板）** | ✅ 已建表 | `docs/RULE-TO-JLC-SPEC.md`：每条规则映射嘉立创官方工艺页原文、URL 与生效日期；4 项待官方核实口径透明单列，不靠猜测上线 |
| **标注语料库与混淆矩阵门禁** | ✅ 47 块已标注（39 块官方开源 DFM 扩展实测 + 人工复核 / 合成基线），继续向 50–100 板扩充 | `data/jlcdfm_ground_truth_template.yaml` + `scripts/confusion_matrix.py --strict` + `docs/CONFUSION_MATRIX.md`；**验收红线：致命漏报 FN = 0，致命误报 FP < 5%** |
| **确定性 CI / IDE 交付** | ✅ 已落地 | `--deterministic` 逐字节稳定输出、SARIF v2.1.0、JUnit XML（`--junit`）、`.pre-commit-hooks.yaml`、3 OS × Python 3.10–3.12 矩阵 CI |
| **修复动作分级与事务回滚** | ✅ 已落地 | `safe`（走线加宽/过孔环宽等，copy-first 写回 + 事务回滚 + 官方 `format validate` 校验）vs `review`（移动贴片焊盘/丝印改写，降级转人工）；`FixRun.action_breakdown` 透明披露自动/人工占比 |

已固化为自动化回归测试的嘉立创关键官方口径（见 `tests/test_production_gate_v10.py`）：
- 过孔外径减内径 `0.10 mm` 为**直径差**（单边环宽 `0.05 mm`，最小 `0.15/0.25 mm` 合规）；
- 2025-06 起 LDI 1:1 阻焊开窗，**扩张补偿为 `0.00 mm`**；
- 1oz 常规彩色油墨阻焊桥按**焊盘间距 ≥ `0.10 mm`** 判定（黑白油墨 `0.13 mm`，2oz `0.20 mm`）；
- 过孔孔边到孔边 `0.20 mm`；外层孔到铜 `0.20 mm`（6 层板内层 `0.17 mm`）；
- V-CUT 连接筋 `2.00 mm`、铜到 V-CUT 线 `0.40 mm`；邮票孔单元间距 `1.60 mm`。

---

## 三、双线推进计划（W1–W12）

### 战线 A · 生产端（拿信任）

- **Phase 0 · 清零跨平台阻塞（已完成）**：全仓库 `subprocess` UTF-8 显式解码与 `PYTHONUTF8=1`，消除 Windows GBK/cp1252 测试乱码；`shapely` 严格归入可选 `[bench]` 依赖，保证运行时零重依赖。
- **Phase 1 · 规则对账与混淆矩阵（基线 + 40 板官方开源扩展实测已完成，持续扩充）**：
  - 已用官方开源 DFM 规则扩展（`eext-jlc-order-dfm-checker`）在 LCEDA Pro 无头命令空间内跑完 40 块真实/开源板，39 条有效真值写入 `data/jlcdfm_ground_truth_template.yaml`（证据 `data/official_dfm/results/`）；
  - 继续扩充至 50–100 块真实双面/四层/六层板，每次发版在 CI 中自动执行 `python scripts/confusion_matrix.py --strict` 并刷新 `docs/CONFUSION_MATRIX.md`。
- **Phase 2 · 生产门禁 MVP（已落地）**：
  - CLI 支持 `--sarif`、`--junit`、`--baseline`、`--fail-on fatal|new|new-fatal|all`、`--deterministic`；
  - 提供 `.pre-commit-hooks.yaml`（`dfm-guard-precommit`）开箱即用提交前拦截；
  - 性能预算门禁纳入回归测试。
- **Phase 3 · 试点验证与季度工艺预设维护（W9–W12）**：
  - 联合 5–10 位高频嘉立创打板开发者做下单前双轨对照（`dfm-guard` vs 官方 JLCDFM），按季度归档预设快照（如 `jlc_2026q1.yaml`），避免板厂工艺升级导致隐式漂移。

### 战线 B · 社区端（拿影响力）

- **开源贡献闭环**：通过 `.github/ISSUE_TEMPLATE/false_positive_or_board_donation.yml` 建立「误报/漏报工单 + 捐板换署名」机制，把每一条社区实板反馈沉淀为受 CI 保护的回归用例。
- **AI Agent / MCP 生态分发**：保持零依赖 stdio MCP Server（`dfm-guard mcp`）与 `SKILL.md` 契约稳定，覆盖 Claude Code / Cursor / Codex / EasyEDA Pro `.eext` 伴侣脚手架。
- **可复现证据叙事**：所有对外 README、评审文档与演示脚本严格区分 `.[dev]` 与 `.[dev,bench]` 实测测试数，用「0 致命漏报 + 真实 45 板 0 异常 + 毫秒级离线扫描」替代空泛宣传。

---

## 四、关键红线与发版门禁

| 门禁指标 | 红线要求 | 验证方式 |
|---|---|---|
| 致命漏报（Mortal FN） | **必须 = 0** | `python scripts/confusion_matrix.py --strict` |
| 致命误报率（Mortal FP Rate） | **< 5.0%**（每条误报附归因） | `python scripts/confusion_matrix.py --strict` |
| 规则引擎契约 | 15 条内置规则（13 条工艺几何 + 2 条物理查表）、全配置驱动、零重依赖 | `python scripts/doc_consistency_audit.py` |
| 跨平台矩阵 CI | Linux / Windows / macOS × Python 3.10–3.12 全绿 | `.github/workflows/ci.yml` |
| 单板扫描性能预算 | 基准板 `< 2.0 s`（实测 45 份第三方语料（20 份真实开源导出 + 25 份合成盲测） p95 = 60.43 ms） | `tests/test_production_gate_v10.py` |
