# DFM Guard 评审导览

更新于 2026-12-28 · 工具生态赛道 · [源码首页](../README.md) · [许可证 MITNC-1.0](../LICENSE) · [提交清单](SUBMIT.md)

## 从一块真实开源板开始

[工业 I/O 板 A 的回执](P2-REAL-BOARDS-E2E.md)记录了每次改动。扫描发现两处致命风险，工具只收窄了其中一条走线。另一条需要工程师重新布线。再看 B 板，六处致命风险都没有自动修改。评审时可以对照两份记录，检查程序何时停止写入。

## 三条复现路径

| 路径 | 输入与操作 | 看什么 |
| --- | --- | --- |
| [离线体验](OFFLINE-TRIAL.md) | Windows 预发布试用包，运行三个合成案例 | 依次得到 3、3、0 条初始结果。第二例修后仍保留风险 |
| [工艺复核](PANEL-GUIDE.md) | 主分支源码，输入 30 和 31 片，再加入冲突条件 | 比较整拼数、余量和严格模式拒绝导出的原因 |
| [AI 辅助](MODEL-TRIALS.md) | 对照三组公开题面和历史结果 | 模型有时能报对总数却虚构明细。表格保留了失败项 |

[编辑器画布、2D 预览和 CAM](validation/render/README.md)可直接查看。格式校验、编辑器显示和制造复检分别记录。几何对齐尚不足以确认可共用钢网。

## 证据边界

- [四个公开工程案例](P2-REAL-BOARDS-E2E.md)曾参与开发，不计入独立真板盲测。
- [制造复检与报价任务单](validation/README.md)列出修后对象对照、飞针全测与交付片数等条件。没有正式报价前不声称已节省具体金额。
- 原生阴阳拼与 18 项复核需使用主分支。历史 [v0.8.0-rc.1](https://github.com/mcw147w/dfm-guard/releases/tag/v0.8.0-rc.1) 及其离线包不含这些后续功能。
- [当前 CI 记录](https://github.com/mcw147w/dfm-guard/actions/workflows/ci.yml?query=branch%3Amain)按提交查看。第三方许可、立项时间和参赛资格按主办方书面答复确认。

---

<details>
<summary>早期立项与开发记录（历史快照，数字、许可和待办不代表当前状态）</summary>

# 嘉立创 AI 大赛 · 整理

> 更新时间：2026-12-26
> 作品仓库：<https://github.com/mcw147w/dfm-guard>（Public / 许可见仓库 LICENSE / main）

---

## 一、赛事基本信息

| 项 | 内容 |
|---|---|
| 赛事名称 | 嘉立创EDA AI 驱动硬件开发工具生态热身赛 |
| 赛道 | **工具生态赛道**（EDA 插件 / CLI·SDK·MCP / CI 脚本 / 转换器） |
| 另一赛道 | AI Agent 赛道（须接入大模型 + 可复现运行记录） |
| 报名 / 提交 | 2026-12-03 — **2027-02-12**（硬截止） |
| 评审公示 | 2027-03-01 — 2027-03-08 |
| 统一话题 | `#嘉立创EDA AI生态热身赛`（README 与视频简介都要有） |
| 官方活动页 | <https://oshwhub.com/activities/ai-hardware-tool-ecosystem> |
| 官方 FAQ | <https://oshwhub.com/article/article_lmhssouw> |

### 赛道判别标准（FAQ 原文）

> 「请按作品的**核心功能是否依赖大模型**选择」

- AI Agent 赛道：必须接入模型，提交模型名称/版本/测试样例/运行命令/多厂商记录
- 工具生态赛道：**不接模型也应可用**，重在精确度、性能边界、行业复用价值

### 官方硬性要求（11 项）

| # | 要求 | 状态 |
|---|---|---|
| 1 | GitHub 公开仓库 | ✅ |
| 2 | 中文 README | ✅ |
| 3 | 目标验收表 | ✅ |
| 4 | 真实连续的 Commit 记录 | ✅（63 commits，12-08 → 12-12） |
| 5 | ≥3 个可运行测试案例 | ✅ |
| 6 | 安装步骤 | ✅ |
| 7 | 运行命令 | ✅ |
| 8 | 各案例预期结果 | ✅ |
| 9 | **演示视频** | ❌ 未录 |
| 10 | README 话题标签 | ✅ |
| 11 | **视频简介话题标签** | ❌ 随视频 |

**完成度 9/11。剩的 2 项都是同一个动作：录视频。**

---

## 二、我们选的方向

### 作品：dfm-guard

> **在点「下单」之前，用嘉立创真实板厂工艺边界扫一遍板子，告诉你哪儿会报废、哪儿会加价、哪儿会拖延，并给出可落地的修复参数。**

### 为什么报「工具生态赛道」

| 判断依据 | 说明 |
|---|---|
| 核心功能 | 确定性几何 / 规则求解，**零模型调用** |
| 可复现性 | 同输入两次扫描 `violations.json` 逐字节一致 |
| 官方判别标准 | 「核心功能是否依赖大模型」→ 不依赖，报工具生态成立 |
| 诚实性 | 硬报 Agent 赛道会撞「不得虚构功能/使用效果」红线 |

### 官方方向对应

- 「AI 辅助 DFM 检查」在官方 23 个参考方向里属 **Agent 赛道**（第 6 项）
- 工具生态 10 个方向里**没有**它
- 依据 FAQ「参赛者可自行选题，选题灵感库仅供参考」→ **按自选题实现**
- 自选方向：**拼板与 V-CUT 优化求解**（调研 71 个竞品仓库，**零覆盖**）

---

## 三、已完成的工作

### 1. 代码

| 项 | 数值 |
|---|---|
| `src/dfm_agent/` | **35 个 py 文件，约 13000 行** |
| `tests/` | **35 个测试文件，313 项测试**（离线 306 passed / 7 skipped 需桌面端） |
| 提交数 | **63 commits**（2026-12-08 → 2026-12-12） |

### 2. CLI 子命令（16 个）

```
scan       扫描工程并生成违例清单与报告
run        跑一个内置案例
ci         CI 门禁（有 fatal 返回 1）
fix        无人闭环一键修复：扫描→事务安全修复→copy-first 写回→官方校验→复扫
diff       改板前后对比（违例增减、回归、100×100 特价框变化）
rules      列出全部规则（13 条）
explain    解释一条规则
coverage   披露输入能吃满多少条规则
doctor     环境自检
group      告警聚类
cost       成本估算
baseline   基线快照与回归告警
panelize   单板最优排布求解
mix-panel  多板混拼 Guillotine 求解
mcp        零依赖 stdio MCP Server
version    版本
```

### 3. 核心能力

- **13 条嘉立创工艺规则**（焊盘间距 / 环宽 / 阻焊桥 / 走线间距 / 板边距 / V-CUT 等）
- **官方校验器接入**：`lceda-pro format validate` 作为 CI 门禁
- **零依赖 stdio MCP Server**（实测 13 个工具：dfm_scan/dfm_diff/dfm_rules/panelize_solve/panelize_multi_board/panelize_yin_yang/panelize_export_fab_package/panelize_generate_project/panelize_merge_projects/dfm_writeback_project/dfm_cost_quote/dfm_smt_audit/validate_epcb2）
- **离线交互式 SVG 工作台 + 2.5D 拼板预览**
- **多板混拼 Guillotine 求解** + `≤100×100mm` 特价框优化
- **4 套官方工艺预设**（`jlc_default` / `jlc_4layer` / `jlc_black_mask` / `jlc_2oz`）
- **GitHub Action + SARIF v2.1.0**

### 4. 关键实测数字

| 指标 | 实测 |
|---|---|
| 500 焊盘扫描 | **34.4 ms** |
| 5000 焊盘扫描 | **389.3 ms** |
| 官方参考板（719 焊盘）scan --smt-audit | **119 ms** |
| Intel H610 主板（36MB / 6485 焊盘） | **4.14 s** |
| 拼板省钱 | **28.33%**（40×30 做 100 片：48/板×3 剩44 vs 25/板×4 刚好） |
| 官方格式校验 | 原始 20 问题 → 生成 20 问题，**增量 +0** |
| 竞品空覆盖率 | 71 个参赛仓库中拼板覆盖 **0** |

### 5. 文档（12 份）

| 文件 | 作用 |
|---|---|
| `README.md`（74KB） | 中文主文档 + 目标验收表 |
| `SKILL.md`（19KB） | Agent 可加载的操作说明 |
| `docs/SUBMIT.md` | 提交对账表 + 官方条款核验 |
| `docs/DIFFERENTIATION.md` | 与官方 DFM/拼板的差异定位 |
| `docs/PLAN.md` | 立项方案 |
| `docs/DESIGN.md` | 架构设计 |
| `docs/RULES.md` | 13 条规则工艺依据 |
| `docs/COMPETITOR-REPORT.md` | 71 个竞品调研 |
| `docs/OFFICIAL_PARITY.md` | 与官方能力对齐表 |
| `docs/BENCHMARKS.md` | 性能基准 |
| `docs/REAL_BOARD_FEEDBACK.md` | 真实板实测反馈 |
| `docs/VIDEO-SCRIPT.md` | 演示视频脚本（8 拍） |
| `docs/SESSION-SUMMARY.md` | 会话总结（**已过期，数字是 215 测试**） |

### 6. 竞品调研结论

71 个参赛仓库 2026-12-10 实查：

| 方向 | 竞争情况 |
|---|---|
| DFM 检查 | 多家（eprj3-doctor / 官方扩展 / easyeda-pro-gemini…） |
| 基线回归 | `zyx781/copperledger`（43 提交）已占 |
| Gerber 等价核验 | copperledger + `linxi27667/agent-eda-flow` 已占 |
| 引脚契约 | 3 家在抢 |
| 语义 diff | `boarddiff` / `eda-diff-mcp`（32⭐）饱和 |
| **拼板与 V-CUT 编排** | **零覆盖** ← 我们选的方向 |

---

## 四、当前缺口

| 缺口 | 严重度 | 说明 |
|---|---|---|
| **演示视频未录制** | **硬性** | 官方明确要求；脚本 8 拍已跑通 |
| **视频简介缺话题** | **硬性** | 必须完整保留 `#嘉立创EDA AI生态热身赛` |
| 多厂商横跑未填 | 加分项 | 已实测 1 家（Gemini 4 / Antigravity），其余待补 |
| 文档数字部分过期 | 低 | `SESSION-SUMMARY.md` 还写 215 测试 / 27 commits |
| 未发 PyPI | 低 | 目前只能从源码装 |

---

## 五、必须注意的坑

1. **`SESSION-SUMMARY.md` 是 12-11 写的**，里面写「215 测试 / 27 commits / 12 条规则」——**全部过期**，当前是 313 / 63 / 13。
2. **话题标签不能拆**：`#嘉立创EDA AI生态热身赛`，`#` 后无空格，`AI` 后无空格。视频简介要**逐字复制**。
3. **视频必须展示真实运行**，不能只放截图。
4. **视频简介和 README 都要有话题**。
5. **工具生态赛道不需要接模型**，不要画蛇添足去接。
6. 截止 **2027-02-12**，还有约 **7 周**。

---

## 六、下一步（按优先级）

| 优先级 | 动作 | 预计 |
|---|---|---|
| **P0** | **录演示视频**（3~5 分钟，脚本在 `docs/VIDEO-SCRIPT.md`） | 1 小时 |
| **P0** | 视频简介写 `#嘉立创EDA AI生态热身赛` | 1 分钟 |
| **P0** | 把视频链接加进 README | 1 分钟 |
| P1 | 填多厂商横跑表（DeepSeek / Claude） | 1 小时 |
| P1 | 更新 `SESSION-SUMMARY.md` 过期数字 | 10 分钟 |
| P1 | 往仓库补 1-2 个 commit（保持活跃） | — |
| P2 | 发布 PyPI（可选加分） | 1 小时 |

---

## 七、一句话

**代码、测试、文档、仓库都齐了（313 测试 / 13 规则 / 63 commits / 71 竞品调研），官方硬性要求 11 项完成了 9 项——只差「录视频 + 视频里带话题」。**

---

*整理依据：`docs/SUBMIT.md`（官方条款核验 2026-12-11）、`README.md`、`docs/DIFFERENTIATION.md`、`docs/PLAN.md`、git 实测。*

> **本会话做了什么**（按时间顺序的完整记录）→ [`docs/SESSION-CONTENT.md`](SESSION-CONTENT.md)

</details>
