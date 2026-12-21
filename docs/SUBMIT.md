# 提交清单与自检

> 嘉立创EDA AI生态热身赛 · **工具生态赛道** · 参赛作品 dfm-guard
> 本文是**提交前的逐项对账表**，不是宣传材料。每一项要么打勾，要么写明为什么没做到。

---

## 0. 官方条款核验（2026-12-11 直连官方页面复核）

| 条款 | 官方口径 | 本项目 | 结论 |
|---|---|---|---|
| 赛道判别 | FAQ：「请按作品的**核心功能是否依赖大模型**选择」；AI Agent 赛道须接入大模型，工具赛道**不接模型也应可用**，模型只作增强 | 核心功能是确定性几何/规则求解，不接模型 | 报**工具生态赛道**成立 |
| 选题 | 「参赛者可**自行选题**，选题灵感库仅供参考」；可只聚焦硬件开发中的一个环节，项目规模不是统一门槛 | 自选：工程规则检查 + 拼板编排 | 成立 |
| 报名/提交窗口 | 2026-12-03 — **2027-02-12**，报名立项与作品提交同期，硬截止 | — | 约剩 2 个月 |
| 开源交付 | GitHub **公开**仓库（开发期可私有，提交时必须公开；GitLab/Codeberg 不可替代） | <https://github.com/mcw147w/dfm-guard> | ✅ |
| 中文 README + 目标验收表 | 必须 | `README.md` §目标验收表 | ✅ |
| ≥3 个可运行案例 + 安装/运行/预期结果 | README 须写明 | `cases/case{1,2,3}_*` | ✅ |
| 连续开发记录 | 「从项目启动起保留真实、连续的 Commit 或 PR，不得临近截止日期才一次性上传成品」 | 70+ 个提交（GitHub 完整历史可验；浅克隆仅见近期提交） | ✅ |
| 演示视频 | 评审期可访问；讲清目标用户/场景/输入输出/异常处理/完成情况 | 未录制 | ⬜ |
| 统一话题 | README.md **与**视频话题或简介都须完整保留 `#嘉立创EDA AI生态热身赛` | README 已含；视频待录 | 🟡 |
| 模型接入记录 | **仅 AI Agent 赛道强制**；工具生态「可按需接入」 | 不接模型 | 不适用 |
| 红线 | 赛事期间新立项、原创、不得虚构功能/效果/技术成果 | 新立项；已知限制如实披露 | ✅ |

官方来源：[活动页](https://oshwhub.com/activities/ai-hardware-tool-ecosystem) · [FAQ](https://oshwhub.com/article/article_lmhssouw)（均于 2026-12-11 直连核对）

**一处需要主动说清的口径**：官方 23 个参考方向里，「AI 辅助 DFM 检查」列在 **AI Agent 赛道**的 13 项中，工具生态赛道的 10 项里没有它。本项目不接模型，按判别标准报工具生态赛道，并把该方向作为**自选题**实现——依据是 FAQ 第 05 条「参赛者可自行选题，选题灵感库仅供参考」。README「与官方方向的对应关系」一节已按此口径改写，避免被理解为跨赛道申报。

---

## 1. 硬性提交要求（组委会规定，缺一不可）

| # | 要求 | 状态 | 证据 / 待办 |
|---|---|---|---|
| 1 | GitHub **公开**仓库 | ✅ 完成 | <https://github.com/mcw147w/dfm-guard>（Public / MITNC-1.0 / main） |
| 2 | 中文 README | ✅ 完成 | `README.md`，全中文（技术标识符保留英文） |
| 3 | README 含**目标验收表** | ✅ 完成 | `README.md` →「目标验收表」，13 行指标全含实测值 |
| 4 | 真实连续的 Commit 记录 | ✅ 完成 | 持续按功能切分提交（70+ commits），含完整开发演进 |
| 5 | 至少 **3 个可运行的测试案例** | ✅ 完成 | `case1_clearance` / `case2_mask` / `case3_baseline` |
| 6 | README 写明**安装步骤** | ✅ 完成 |「快速上手」章节：Python 3.10+、`pip install -e ".[dev]"`、`python scripts/demo_30s.py` |
| 7 | README 写明**运行命令** | ✅ 完成 |「快速上手」+ `docs/CLI_REFERENCE.md`：19 个子命令 + 参数表 + 退出码 |
| 8 | README 写明**各案例预期结果** | ✅ 完成 | `README.md` →「三个可运行的测试案例（含预期结果）」 |
| 9 | 项目**演示视频**（评审期可访问） | ⬜ 待办 | 未录制。要求：3~5 分钟，不露脸，不需专业剪辑 |
| 10 | README 完整保留话题 `#嘉立创EDA AI生态热身赛` | ✅ 完成 | 出现在开头标签区、每份报告的 HTML 页脚、README 结尾 |
| 11 | **视频简介**含同一话题 | ⬜ 待办 | 视频未录制，录制时写进简介 |

**当前硬性要求完成度：9 / 11。**

两个待办：**演示视频、视频简介话题标签**。第 4 项「连续 Commit」是持续维护状态，不是一次性动作。

---

## 2. 演示视频清单

### 2.1 录制前准备

```powershell
# 1. 清空旧产物，从干净状态开始
Remove-Item out -Recurse -Force -ErrorAction SilentlyContinue

# 2. 确认环境
$env:PYTHONPATH = "$PWD\src"
python --version                # 3.10+
dfm-guard version               # dfm-guard 0.7.2

# 3. 确认测试全绿（视频里要展示）
python -m pytest tests/ -q      # 557 passed, 8 skipped (clean .[dev]) / 558 passed, 7 skipped (with .[dev,bench]) — 565 collected

# 4. 把终端字号调大，中文编码设好
chcp 65001
$env:PYTHONUTF8 = "1"
```

### 2.2 建议分镜（3 分钟真实 AI 客户端一镜到底）

> 完整可执行脚本、MCP 客户端配置片段与 3 句可直接复制的自然语言提示词见 [`docs/VIDEO-SCRIPT.md`](VIDEO-SCRIPT.md)（统一版本 `v0.7.2`）。

| 时间 | 画面 / 操作 | 旁白与硬证据 |
|---|---|---|
| 0:00–0:20 | 开场亮明痛点（板厂退单 / 加价、官方 JLCDFM 无法被 AI / CI 自动调用）+ 展示已挂载 `dfm-guard` **14 工具** stdio MCP Server 的真实 AI 客户端界面 | 工具列表可见 14 个确定性工具；dfm-guard 是下单前可被 AI / CI 直接调用的离线第一道网 |
| 0:20–1:15 | **一镜到底自然语言扫真板**：提示词让 AI 扫描真实开源板 `third_party/aidileide/case1-ra6e2-mcu-devboard/board/pcb/PCB1_1.epcb2` | 毫秒级拦截 **18 处致命短路**（`0.051–0.076 mm`）；AI 自动调用 `dfm_local_context` 给出 3 mm 四向净空可执行改板方案 |
| 1:15–1:45 | **物理查表边界演示**：自然语言追问“给 `VBUS` 标 2A 电流、`HV_48V` 标 48V 电压再查一遍” | 触发 `trace_current`（IPC-2221）与 `creepage_clearance`（IPC-2221B）双源核验；未声明网络静默不猜 |
| 1:45–2:20 | **一键拼板降本收尾**：让 AI 对真实开源板 `third_party/aidileide/_fixtures/breath555-clean/pcb/pcb1.epcb2` 求解 `≤100×100mm` 特价框方案 | `panelize_solve` 直读 `.epcb2` 开启板边 DFM 联动（`geometry_checked=true`）：板边 `0.328 mm` 触发 V-CUT 冲突自动切邮票孔；TOP-1 `1×2`（`78.00×75.61 mm`，利用率 `73.8%`，约 ¥1.21/片）、阶梯成本对比与 `dfm_safe` 联动结果 |
| 2:20–2:35 | **15 秒实机点亮硬证据**：切到已安装 `lceda-dfm-guard-0.7.2.eext` 的**嘉立创 EDA 专业版**，侧边栏工作台扫描同一真板，点击列表第一条违例 | 画布自动居中缩放并高亮选中短路走线 `e1097` / `e1115`（`pcb_SelectControl.doSelectPrimitives` + `dmt_EditorControl.zoomToSelectedPrimitives`） |
| 2:35–3:00 | 展示 **560+ 项（当前 565 项）全绿单测**与 47 块真值分栏对账（致命 FN=0 / FP=0），定格仓库地址与完整话题 `#嘉立创EDA AI生态热身赛` | 15 条内置规则（13 工艺几何 + 2 物理查表）、7 套内置工艺预设、14 工具 MCP Server 与 `.eext` 真机高亮全链路实测 |

### 2.3 录制要点

- **必须展示真实运行**，不能只放截图。评审要看输出是不是真的跑出来的。
- **终端字号 ≥ 16pt**，录制分辨率 1080p。
- **中文编码先设好**（`chcp 65001`），否则录制出乱码。
- **不要剪辑掉等待**——扫描很快（1 ms），不需要剪。
- **视频简介必须含** `#嘉立创EDA AI生态热身赛`（**完整保留**，不要拆开或改写）。

### 2.4 上传后检查

- [ ] 链接在**未登录状态**下可访问（用无痕窗口验证）
- [ ] 评审期内不会过期（不要用临时分享链接）
- [ ] 视频简介含完整话题标签
- [ ] README 里有视频链接

---

## 3. 多厂商模型兼容性验证表

比赛说明：「多厂商模型兼容性加分：同一作品 + 同一组测试案例横跑多家，**只计实测通过的**。」

### 3.1 验证模板

| # | 模型 / 宿主 | 版本或型号 | case1 输出 | case2 输出 | case3 输出 | 判定 | 备注 |
|---|---|---|---|---|---|---|---|
| 1 | Gemini 4 / Antigravity | 2026-12-13 实测 | 共 3（致命 3 / 加价 0 / 拖延 0） | 共 3（致命 1 / 加价 2 / 拖延 0） | 共 0 | ✅ 通过 | `doctor` 报 `connected: false` 后按 `SKILL.md` 走离线快照、`.eprj3` 离线解析与 `panelize` 链路 |
| 2 | DeepSeek / DSH | 待填 | 待填 | 待填 | 待填 | 待填 | 待填 |
| 3 | Claude / Claude Code | 待填 | 待填 | 待填 | 待填 | 待填 | 待填 |

### 3.2 判定口径（严格）

Agent 调用后，输出必须与 README 案例表的数字**完全一致**：

| 案例 | 必须报告的数字 |
|---|---|
| `case1_clearance` | 共 **3** 条，致命 **3**，加价 0，拖延 0 |
| `case2_mask` | 共 **3** 条，致命 **1**，加价 2，拖延 0 |
| `case3_baseline` | 共 **0** 条 |

此外还需检查：

- [ ] 没有编造不存在的违例
- [ ] 没有遗漏致命项（3 条 fatal 必须都报出来）
- [ ] 没有把 `cost` 说成 `fatal`（或反之）
- [ ] 修复建议带具体参数（不是「建议增大间距」）
- [ ] 在 `doctor` 报 `connected: false` 时没有硬演 `--project`

**不接受「大致正确」。** 数字对不上就是未通过，如实填写。

### 3.3 横跑操作步骤

对每个宿主重复：

```powershell
# 1. 干净环境
Remove-Item out -Recurse -Force -ErrorAction SilentlyContinue

# 2. 让 Agent 执行（用该宿主的自然方式，比如对话）
#    提示词示例：「用 dfm-guard 检查 cases/case1_clearance 这块板子能不能下单」
#    Agent 应自行加载 SKILL.md

# 3. 记录 Agent 的完整回复
# 4. 对照 §3.2 判定
# 5. 截图/存文本作为证据
```

提示词要**中性**，不要给答案。别说「预期有 4 条违例」，否则测的是复读能力不是工具使用能力。

---

## 4. 评审四维度自检

### 4.1 AI 评审

看的是：工具是否真的能被 Agent 用起来，Agent 用得对不对。

| 检查项 | 状态 | 说明 |
|---|---|---|
| 有 `SKILL.md` 供 Agent 加载 | ✅ | `SKILL.md`，含 frontmatter（name/description/license） |
| 写清**何时触发** | ✅ | 7 种用户说法的映射表 |
| 写清**前置检查** | ✅ | Python 版本、CLI 三态判定、PATH 兜底 |
| 写清**执行流程** | ✅ | 五步：doctor → scan → 读 JSON → 按级汇报 → 给修复 |
| 写清**输出格式** | ✅ | 报告骨架 + 数字格式 + 必引元信息 |
| 写清**错误处理** | ✅ | 退出码表 + 降级路径 + 6 种常见故障 |
| 写清**禁止事项** | ✅ | 6 条：不虚构违例、不跳过致命项、不给无依据金额… |
| CLI 有机器可读输出 | ✅ | `--json` 输出完整 `ScanResult.to_dict()` |
| JSON 结构稳定 | ✅ | 三级排序（严重级 → 规则 → 对象） |
| 有性能边界说明 | ✅ | 5000 焊盘 389.6 ms |

**加分点：** `SKILL.md` 里明确写「退出码 1 不是失败，检出致命违例本来就是工具的产出」，避免 Agent 把正常产出当错误吞掉。

### 4.2 社区影响力

看的是：是否解决了普遍问题，别人能不能用。

| 检查项 | 状态 | 说明 |
|---|---|---|
| 解决普遍痛点 | ✅ | DFM 检查是所有硬件工程师的共同环节 |
| 可脱离本项目独立使用 | ✅ | 换板厂只改 YAML，不改代码 |
| 有真实工艺依据 | ✅ | 12 个阈值，来源 URL + 抓取日期 2026-12-08 |
| 开源许可清晰 | ✅ | MIT + NO CLAUDE (MITNC-1.0 / `LicenseRef-MITNC-1.0`)，全文在 `LICENSE`（第三方样本保留原许可） |
| 有 CI 集成能力 | ✅ | `ci` 子命令 + 退出码语义 |
| 报告可离线分享 | ✅ | 单文件 HTML，零外部依赖 |
| 文档完整 | ✅ | README + SKILL + 4 篇 docs |
| 门槛低 | ✅ | `pip install -e ".[dev]"` 两条命令；离线模式不需要装客户端 |

**待加强：** 没有发布到 PyPI（`pip install dfm-agent` 不可用），目前只能从源码装。

### 4.3 大众评审

看的是：外行能不能看懂价值。

| 检查项 | 状态 | 说明 |
|---|---|---|
| 一句话说清定位 | ✅ | 「点下单之前，扫一遍板子，告诉你哪儿会报废/加价/拖延」 |
| 三档严重级用大白话 | ✅ | 会报废 / 会加价 / 会拖延（不用 jargon） |
| 有对比表区分于官方演示 | ✅ | 8 维度对比表 |
| 报告双击就能看 | ✅ | 单文件 HTML |
| 视频不要求专业度 | ⬜ | 未录制 |
| 场景可共鸣 | ✅ | 退单 / 加价 / 返修三个场景，下过单的人都懂 |

### 4.4 专家评审

看的是：技术含量是否扎实，有没有硬货。

| 检查项 | 状态 | 说明 |
|---|---|---|
| 几何引擎不是玩具 | ✅ | 4 种形状 × 10 种距离组合，SAT 判交 + 边距离 |
| 不用 AABB 近似做判定 | ✅ | AABB 只用于剪枝（值 ≤ 真实距离，剪枝安全） |
| 有性能优化 | ✅ | 网格哈希 + AABB 膨胀剪枝，5000 焊盘 390 ms |
| 两级提取兜底 | ✅ | CLI 挂了不影响核心能力 |
| 配置硬校验 | ✅ | 缺键 / 负数 / 上下限倒置 / 严重级拼错，启动即报错 |
| 规则隔离 | ✅ | 单条规则崩溃不中断扫描，降级为 `delay` 违例 |
| 修复带置信度 | ✅ | 1.0 / 0.9 / 0.85 / 0.8 / 0.0 五档，语义明确 |
| 修复改深拷贝 | ✅ | 不动原对象，`before` 结果不被污染 |
| 复验能识别回归 | ✅ | `regressions` 单独列出 |
| 测试覆盖 | ✅ | 565 项（干净 `.[dev]` 557 passed / 8 skipped，含 `.[dev,bench]` 558 passed / 7 skipped），含异形多边形板框、7 套内置工艺预设（含 `jlc_6layer`、`jlc_hdi` 与季度锁定快照 `jlc_2026q1`）、45 份第三方语料（20 份真实开源导出，去重 13 唯一 + 25 份 eprj3lens 合成盲测）0 异常基准、Playground 3.0 与 `.eext` 伴侣扩展零依赖构建、5 块真实工程泛化、3 块真实工程混拼合并、交互式 SVG 工作台、14 工具 MCP Server 与写回 |
| 边界取向有理由 | ✅ | 等于下限判通过（板厂说「最小 0.15」意味着 0.15 能做） |
| **诚实列限制** | ✅ | README 与设计文档如实披露离线边界、不替代官方云终审、物理查表非热/SI 仿真等已知限制 |
| 不静默通过 | ✅ | CLI 失败抛错、配置失败抛错、规则失败产出违例 |

> **边界说明**：离线 `.epcb2` 解析器已覆盖常规 2–6 层板，但 `lceda-pro` 桌面客户端直连提取与官方云端 JLCDFM 终审仍保留清晰分工，所有未验证或依赖外部环境的项均在文档与测试中如实标明。

---

## 5. 提交前最终检查

### 5.1 文件完整性

```powershell
# 必需文件
Test-Path README.md       # True
Test-Path SKILL.md        # True
Test-Path LICENSE         # True
Test-Path .gitignore      # True
Test-Path docs/PLAN.md    # True
Test-Path docs/DESIGN.md  # True
Test-Path docs/RULES.md   # True
Test-Path docs/SUBMIT.md  # True
```

### 5.2 数字一致性

README 里的每个数字都要能跑出来复现：

```powershell
$env:PYTHONPATH = "$PWD\src"

# 557 passed, 8 skipped (clean .[dev]) / 558 passed, 7 skipped (with .[dev,bench]) — 565 collected
python -m pytest tests/ -q

# case1 = 3 条（致命 3 / 加价 0）
dfm-guard run case1_clearance

# case2 = 3 条（致命 1 / 加价 2）
dfm-guard run case2_mask

# case3 = 0 条
dfm-guard run case3_baseline

# 15 条规则（13 工艺几何 + 2 物理查表）
dfm-guard rules

# 500 焊盘 35.5 ms
python scripts/benchmark.py
```

对照 README「目标验收表」逐行核对。**只要有一个数字对不上，改文档或改实现，不能放着。**

### 5.3 话题标签完整性

```powershell
# 必须精确匹配，不能拆开、不能改写
Select-String -Path README.md -Pattern "#嘉立创EDA AI生态热身赛"
```

预期：至少出现 1 次（当前出现在开头标签区 + 结尾）。**注意 `#` 后无空格、`AI` 后无空格。**

视频简介里也要有同一串，**逐字复制**。

### 5.4 内容合规自查

- [ ] 没有编造任何实测数字
- [ ] 没有声称 `.eprj3` 直读「已验证」（实际已在官方参考板验证，但 fresh headless 仍有竞态）
- [ ] 没有声称支持 SPICE 仿真
- [ ] 没有给无依据的成本 / 工期金额
- [ ] 已知限制 ≥ 10 条，不是敷衍两三条
- [ ] 没有用「赋能 / 闭环 / 抓手 / 打通」这类空话

### 5.5 Git 历史检查

```powershell
git log --oneline
git log --format="%ad %s" --date=short
```

要求：

- [ ] 提交数量与开发周期匹配（不是最后一次性上传）
- [ ] 提交信息能看出做了什么（不是 `update` / `fix`）
- [ ] 时间分布合理

当前状态：**70+ 个 commit**（GitHub 完整历史可验，按功能切分持续演进；注意浅克隆环境仅显示近期提交）。

### 5.6 仓库发布

```powershell
# 1. 建公开仓库（在 GitHub 网页上操作，不要建私有仓库）
# 2. 关联远程
git remote add origin https://github.com/<user>/jlc-dfm-agent.git

# 3. 提交当前改动
git add README.md SKILL.md docs/ LICENSE .gitignore
git commit -m "docs: add README, agent skill and design/plan/rules/submit docs"

# 4. 推送
git push -u origin main

# 5. 用无痕窗口打开仓库地址，确认：
#    - 未登录可见
#    - README 正常渲染（中文不乱码）
#    - 徽章显示 565 collected | 0 failed
```

**注意：** 仓库已发布（<https://github.com/mcw147w/dfm-guard>，main 分支）。仍需用无痕窗口复核渲染与安装步骤。

---

## 6. 提交物清单汇总

### 6.1 必须提交

| 项 | 文件 / 位置 | 状态 |
|---|---|---|
| 公开仓库 | GitHub | ✅ <https://github.com/mcw147w/dfm-guard> |
| 中文 README | `README.md` | ✅ |
| 目标验收表 | `README.md` §目标验收表 | ✅ |
| 3 个可运行案例 | `cases/case{1,2,3}_*/` | ✅ |
| 安装步骤 | `README.md` §安装 | ✅ |
| 运行命令 | `README.md` §运行命令 | ✅ |
| 各案例预期结果 | `README.md` §三个可运行的测试案例 | ✅ |
| 演示视频 | 外部链接（评审期可访问） | ⬜ 待录 |
| 话题标签（README） | `README.md` | ✅ |
| 话题标签（视频简介） | 视频平台 | ⬜ 待录 |

### 6.2 加分项

| 项 | 文件 / 位置 | 状态 |
|---|---|---|
| 多厂商兼容性表 | `README.md` §多厂商模型兼容性验证表（模板已建，待填实测） | 🟡 模板完成 |
| AI Agent skill | `SKILL.md` | ✅ |
| 技术设计文档 | `docs/DESIGN.md` | ✅ |
| 规则详解 | `docs/RULES.md` | ✅ |
| 立项方案 | `docs/PLAN.md` | ✅ |
| 性能基准 | `scripts/benchmark.py` + `scripts/benchmark_third_party.py`（45 份第三方语料 0 异常，20 份真实开源导出 / 25 份合成盲测分列统计）+ `docs/REAL_BOARD_BENCHMARKS.md` | ✅ |
| CI 门禁能力 | `dfm-guard ci` | ✅ |

---

## 7. 提交后复核

发布后 24 小时内自查：

- [ ] 无痕窗口打开仓库，README 渲染正常（中文不乱码、表格正常、徽章显示）
- [ ] 按 README 的安装步骤在**干净环境**走一遍（新虚拟环境）
- [ ] 跑完三个案例，数字与文档一致
- [ ] 视频链接从 README 点进去可播放
- [ ] 视频简介含完整话题标签
- [ ] 仓库是 Public 不是 Private
- [ ] 没有把 `out/`、`.venv/`、`__pycache__/` 提交进去（`.gitignore` 已覆盖）

```powershell
# 确认没有误提交
git ls-files | Select-String -Pattern "^(out/|\.venv/|__pycache__)"   # 应该无输出
```

---

## 8. 待办汇总（按优先级）

| 优先级 | 待办 | 负责人 | 阻塞项 |
|---|---|---|---|
| P0 | ~~建 GitHub 公开仓库并 push~~ | 已完成 | — |
| P0 | 录制演示视频（3~5 分钟） | 待定 | 需先确认环境跑通 |
| P0 | 视频简介加话题标签 | 待定 | 视频录制 |
| P1 | 按周补 Commit，形成连续记录 | 待定 | 无 |
| P1 | 多厂商横跑并填表 | 待定 | 需多个 Agent 宿主 |
| P2 | ~~`.eprj3` 真机验证~~ | 已完成（官方参考板） | — |
| P3 | 成本 / 工期量化 | 待定 | 需接报价接口 |

---

## 9. 一句话

**硬性要求 11 项已完成 9 项，剩「视频 / 视频话题」两个动作性待办；加分项里 skill 和文档已齐，缺多厂商横跑实测。所有文档数字都是本机跑出来的，没有估算。**


---

## v0.3.0 弱项转强项补充核验材料

- **零安装离线可视化工作台**：[`docs/demo/workbench.html`](demo/workbench.html)（`dfm-guard demo` 一键生成，零 CDN，<2 MB）
- **Agent 端到端 MCP 闭环与多宿主记录**：[`docs/AGENT_DEMO.md`](AGENT_DEMO.md)、[`docs/compatibility/gemini_antigravity.md`](compatibility/gemini_antigravity.md)（实测 4/4 PASS）；DeepSeek 与 Claude Code 已提供标准复测模板（`待真机实测`，不编造日志）
- **真实开源板分栏混淆矩阵与 JLCDFM 三向对账**：[`docs/CONFUSION_MATRIX.md`](CONFUSION_MATRIX.md)（合成基线 6 块 + 真实 LCEDA 开源板人工几何复核 10 块分栏统计，0 FN / 0 FP）与 `dfm-guard diff-jlcdfm`
- **规则覆盖矩阵与自定义规则 SDK**：[`docs/COVERAGE_MATRIX.md`](COVERAGE_MATRIX.md)（15 条内置规则（13 工艺几何 + 2 物理查表）红线不变，`--rules-dir` 30 行扩展）
