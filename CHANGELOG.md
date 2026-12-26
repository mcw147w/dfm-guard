# Changelog

## [0.8.0] 内部候选 v0.8.0-rc.1（未发布）

- 拼板生产入口使用配置中的 `min_panel_rail_mm` 和 `min_panel_rail_smt_mm`。七套预设保留普通 3 mm、SMT 5 mm，扫描仍为 15 条规则。
- 已声明电流的内层走线缺少 `current_inner_copper_oz` 时，提示 Delay 并要求人工补参。外层仍按已知外铜厚计算。

## [0.7.3] 开发阶段补记

- 修改目标片数后，单板旧方案失效，需手动重算。后续 R1 改进了断桥提示、手动恢复与过期响应处理。

## [0.7.2] - 2026-12-17

### Added
- **官方开源 DFM 规则扩展 40 板实跑对账**：vendor 官方 Apache-2.0 扩展 [`easyeda/eext-jlc-order-dfm-checker`](https://github.com/easyeda/eext-jlc-order-dfm-checker)（commit `a384a0f`）到 `third_party/eext-jlc-order-dfm-checker/`，新增 `scripts/official_open_source_dfm.py`（`run` / `summarize` / `map` 三个子命令）与实测清单 `data/official_dfm_manifest.yaml`，在 LCEDA Pro 无头命令空间内跑完 **40 块真实/开源 EDA 导出板**的 18 项板级 DFM 标准，原始证据落盘 `data/official_dfm/results/*.json`（39 份有效 + 1 份隔离）。
- **真值清单扩容至 47 块**：`data/jlcdfm_ground_truth_template.yaml` 新增 39 条 `official_open_source_dfm_extension` 真值（8 条原地升级仓库内板 + 31 条仓库外开源板），新增 `covered_fatal_rules` 与 `official_dfm_evidence` 字段，并新增 `excluded_samples` 段。
- **`scripts/confusion_matrix.py` 支持 `@cache/` 仓库外板**：`DFM_CACHE` 环变量（默认 `~/.cache/dfm-guard-boards`）解析缓存路径，缓存缺失计入 `skipped_missing`（绝不当 TN）；按 `covered_fatal_rules` 限定参与比对的规则子集，范围外检出单独列示；报告新增「口径与覆盖范围」「未纳入评测的样本」两节与逐板范围外检出列。

### Fixed
- **无铜插件焊盘焊环误判 fatal**：官方扩展对纯 NPTH 孔报 `0.000mm` 环宽（官方标准本身只是「建议 ≥0.45mm」），原映射会把 `specguard_*` 三块好板凭空算成 3 条漏报；现按实测环宽 ≤`0.001mm` 视为合法机械孔，不计 fatal。
- **`ra6e2_pcb2` 官方结果污染**：该 PCB 在 LCEDA 工程内为空文档（编辑器实测 0 焊盘 / 0 走线），文件侧 175 焊盘未被工程引用，实跑结果与上一块 `PCB1_1` 的 18 处 `0.036mm` 线距逐字相同；原始 JSON 移入 `data/official_dfm/quarantine/`，清单标记 `quarantined: true`，真值回退人工几何复核，不再制造假 FN。
- **3 块 `pending_jlcdfm_label` 空文档样本**：实测仅 `DOCHEAD+META`（301–304 B、0 焊盘 / 0 走线），任何官方通道都无法分析，移入 `excluded_samples`（`excluded_empty_document`），不再占用待标注队列。

### Changed
- 混淆矩阵统计口径改为「真值来源可判定的规则子集」：官方 18 项可映射 3 条 fatal（`trace_width` / `clearance_track` / `via_annular_ring`），`via_to_pad` 因官方无「过孔↔焊盘」项不再纳入；官方对铜距 ≤0（重叠/短路）显式跳过的 2 块板（`agent_rev_b` / `phys_case2`）单列，不计 FP（若强计 FP，FP Rate 为 5.26%）。
- `docs/CONFUSION_MATRIX.md` 重新生成（47 块已标注 / 0 待标注 / 4 块明确排除：板级 TP=9 FN=0 FP=0 TN=38）；`docs/OFFICIAL_PARITY.md` 新增第五节「官方开源 DFM 规则扩展 40 板实跑对账」（`NOT_PRIVATE` 证据、映射口径、结果归因、隔离记录）。
- 版本统一升级至 **v0.7.2**（`pyproject.toml` / `dfm_agent.__version__` / 扩展 `extension.json` / `package.json` / 文档 / 预生成演示页）。

## [0.7.1] - 2026-12-17

### Added
- **本地轻桥 Web 工作台 `/panel` 与真板自动发现**：`dfm-guard serve` 新增 `GET /panel`（零 CDN 交互面板）与 `GET /api/boards`（自动列出 `third_party/` 真板与 `cases/` 案例），面板支持下拉切换工程、四向净空查看、单板/多板混拼与 SMT 预审；`POST /api/scan` 新增 `apply_fixes` 选项，可基于修复后状态返回局部拓扑上下文。
- **立创 EDA 扩展离线 `.eext` 一键打包**：`extensions/lceda-dfm-guard/scripts/build_eext.mjs` 新增 `validateManifest()` 与零依赖 ZIP writer，`npm run build:offline` 一条命令完成「面板 JS 语法校验 → 编译 `dist/index.js` → 宿主 API 冒烟 → 清单校验 → 打包 `.eext`」。
- **扩展图标资产 `extensions/lceda-dfm-guard/images/logo.png`**（256×256，深色 PCB 走线 + 绿色对勾），修复导入 `.eext` 时 `images.logo` 缺失报错。
- **`scripts/check_links.py` 死链自动检查**：扫描第一方 Markdown 相对链接与 `extension.json` 的 `images.*` 资产，并拦截 `docs/` 内再写 `docs/...` 前缀；已接入 `scripts/doc_consistency_audit.py` 第 J 节与 GitHub Actions。
- **物理查表规则接入修复路由（`src/dfm_agent/fixer.py`）**：`trace_current` 输出带 IPC-2221 精确目标线宽的 `WIDEN_TRACE`（由 `pipeline.py` 单步事务回滚门禁复验线距/短路后再落盘）；`creepage_clearance` 明确转 `MANUAL` 并附「拉距 ≥X mm 或高压侧开槽 ≥1.0 mm」精确阈值，禁止以收窄载流线宽规避。
- **工作台违例卡片新增 3 mm 四向净空徽章**：`±X / ±Y` 净空按 `≥0.30 / ≥0.15 / <0.15 mm` 三色直观展示。
- **真板 MCP 端到端演练脚本**：`scripts/demo_real_board_mcp.py` 演示离线直读 RA6E2 `.epcb2` 拦截 18 处 0.051 mm 致命短路、`dfm_local_context` 四向净空指引与 100×100 特价框拼板闭环。
- **回归测试**：新增物理查表修复路由、扩展清单契约、非可编辑 wheel 打包资源回退、`extractor` 工程快照兼容与 `action.yml`/`precommit` 回归测试（`tests/test_v071_physics_security_and_mcp_parity.py`），全量 **560 collected**（干净 `.[dev]` 实测 **552 passed / 8 skipped**）。

### Fixed
- **立创 EDA 网页版面板请求 404**：`iframe/panel.html` 的轻桥地址改为仅当宿主为 `127.0.0.1` / `localhost` / `::1` 时复用同源，其余宿主（含 `https://pro.lceda.cn`）一律回落 `http://127.0.0.1:18765`，不再把 `/api/scan` 打到远端站点。
- **`extension.json` 空 `uuid`** 补为合法 32 位十六进制 `f8427e0874b450ef9bfdd3e588d401e6`。
- **`docs/CLI_REFERENCE.md` 8 处 404 死链**（`docs/docs/...` 与根目录 `LICENSE`）全部改为相对 `docs/` 的正确路径，并把文中过期数字（393 项 / 13 条规则 / v0.1.0）同步至 557 项 / 15 条规则 / v0.7.1。
- **预生成演示页过时**：用当前代码重新生成 `docs/demo/workbench.html`（case1：3 fatal → 0）与 `docs/demo/ra6e2_real_board_workbench.html`（RA6E2：18 fatal），内嵌 3 / 28 处 `"headroom": {}` 全部替换为真实四向净空。
- **非可编辑安装（wheel / `action.yml` / `pre-commit`）缺失配置必崩**：在 `src/dfm_agent/_bundled/` 内置 7 套工艺 YAML、`jlc_spec_2026.json` 与 `panel.html` 并配置 `[tool.setuptools.package-data]`，`config.py`/`server.py` 优先使用仓库根目录并自动无缝回退包内资产（含逐字节防漂移单测）。
- **`action.yml` 与 `extractor.load_geometry(snapshot=...)` 传入 `.epcb2`/`.eprj3` 崩溃**：`load_geometry`/`load_board_size` 自动兼容 `.epcb2`/`.eprj3`；`action.yml` 改为通过 `env:` 传参杜绝 Shell 注入、按后缀自动切换 `--project`/`--geometry` 并新增物理查表参数透传；`precommit.py` 同步补齐 `jlc_hdi` 与物理查表参数。

### Changed
- 版本统一升级至 **v0.7.1**（`pyproject.toml` / `dfm_agent.__version__` / 扩展 `extension.json` / `package.json` / 文档）。
- `docs/CLI_REFERENCE.md` 规则章节升级为 15 条（新增 `trace_current` / `creepage_clearance` 两行与依赖字段说明），并补充物理查表静默口径。

## [0.7.0] - 2026-12-16

### Added
- **`creepage_clearance` 第二阶段：IPC-2221B Table 6-1 双源核验数字化上线**：
  - 新增双源对照验证文档 `docs/IPC2221B_CLEARANCE_CROSSCHECK.md`（SMPSPowerSupply 与 Summonmade 双源逐行 100% 一致，覆盖 B1 内层 / B2 裸铜外层 / B4 阻焊外层 0–500 V 与 >500 V 线性斜率）。
  - `src/dfm_agent/rules/physics.py` 接入 `ipc2221b_required_clearance_mm()` 与 `voltage_clearance_standard`（默认 `ipc2221b`）/ `voltage_surface_class`（默认 `B4`，内层导体自动切换 `B1`），仍严守未声明 `net_voltages` 时静默不报不猜。
  - `docs/RULE-TO-JLC-SPEC.md` 新增两条物理查表规则对账行；`scripts/doc_consistency_audit.py` 新增 `IPC2221B_CLEARANCE_CROSSCHECK.md` 存在门禁。
- **本地 HTTP 轻桥与嘉立创 EDA 专业版侧边栏升级至 `v0.7.0`**：
  - `POST /api/scan` 支持透传可选的 `net_currents` / `net_voltages` / `current_temp_rise_c` / `voltage_surface_class` 物理查表覆写参数（内存生效，不改磁盘配置）。
  - `extensions/lceda-dfm-guard/iframe/panel.html` 新增可折叠「物理查表声明（可选：载流 / 电压间距）」输入区，支持在 EDA 侧边栏直接输入 `VBAT=2.0` 或 `HV_48V=48, GND=0` 一键扫板并定位坐标。
- **回归测试扩充**：新增 `tests/test_v070_ipc2221b_and_bridge_physics.py`（14 项），全量测试扩展至 **546 collected**（`539 passed, 7 skipped` 含 `[bench]` / `538 passed, 8 skipped` 纯 `.[dev]`）。

## [0.6.0] - 2026-12-16

### Added
- **边界重构（「不做仿真，做查表」）：内置规则升级为 15 条（13 条工艺几何 + 2 条物理查表）**：
  - 新增 `trace_current`（线宽载流查表，`src/dfm_agent/rules/physics.py`）：按 IPC-2221 公开经验式（外层 `k=0.048` / 内层 `k=0.024`，1 oz = `1.37 mil`）反算最小需求线宽，缺口 >50% 判 `fatal`、其余判 `cost`；严守静默品格，未在 `net_currents` 声明电流的网络一律不报不猜。
  - 新增 `creepage_clearance`（电压差间距查表，第一阶段严格按用户显式配置 `net_voltages` + `voltage_clearance_tiers/pairs` 核对，出处标注“用户配置”，不臆造内置标准值；未声明网络对静默）。
  - 新增双源公开计算器对照验证表 `docs/IPC2221_CROSSCHECK.md`（11 组工况逐点核验误差 ≤0.015 mm，并固化为自动化 CI 测试）。
  - 抽离共享电源/敏感网络词表模块 `src/dfm_agent/net_classify.py`，供 `fixer.py` 与物理规则复用。
  - 新增 `cases/case4_physics_current/` 与 `cases/case5_physics_creepage/` 两个已知答案案例，以及 `tests/test_v060_physics_rules.py`（15 项测试，全量测试扩展至 **532 collected**）。
- **契约与文档全量同步**：同步更新 `README.md`（差异化段落 + 评审 FAQ + YAML 阈值块）、`docs/DESIGN.md`、`docs/RULES.md`、`docs/CLI_REFERENCE.md`、`docs/COVERAGE_MATRIX.md`、`docs/VIDEO-SCRIPT.md`（新增 25 秒载流查表分镜）、`SKILL.md` 与 `scripts/doc_consistency_audit.py`（规则数断言升级至 15 并校验 `IPC2221_CROSSCHECK.md`）。

## [0.5.0] - 2026-12-15

### Added
- **本地 HTTP 轻桥扩展至 8 个端点（`src/dfm_agent/server.py`）**：新增 `POST /api/multi-panel`（多板 Guillotine 混拼求解 + 单独下单 vs 混拼省钱对比 + 矢量 SVG）与 `POST /api/smt-audit`（SMT 准备度评分、钢网厚度建议、Mark 点与夹边/盘中孔/微孔预审）。
- **离线工作台升级（`src/dfm_agent/workbench.py`）**：支持直接读取 `.eprj3`/工程目录，为违例内嵌 3 mm 局部物理拓扑护栏（`net_sensitivities`、位号、`±X/±Y` 净空余量与改板建议）；同步交付真实开源嘉立创 EDA 板演示页 `docs/demo/ra6e2_real_board_workbench.html`（直读 `RA6E2 PCB1_1.epcb2`，18 处 0.051 mm 致命短路 + TOP-3 拼板）。
- **嘉立创 EDA 专业版扩展升级至 `v0.5.0`**：`extensions/lceda-dfm-guard/iframe/panel.html` 升级为 4 标签伴侣工作台（DFM 违例 / 单板拼板 / 多板混拼 / SMT 预审）。
- **演示视频分镜升级至 `v0.5.0`**：`docs/VIDEO-SCRIPT.md` 新增 90 秒冲金「一镜到底」精华版分镜与更新版 5 分钟评委完整演练脚本。
- **回归测试扩充**：新增 `tests/test_v050_multi_panel_and_workbench.py`（4 项），全量测试扩展至 **517 collected**（`510 passed, 7 skipped` 含 `[bench]` / `509 passed, 8 skipped` 纯 `.[dev]`）。

## [0.4.0] - 2026-12-15 (零依赖本地轻桥 `dfm-guard serve` + 立创 EDA 伴侣扩展交互面板 + CI Windows 路径门禁)

### Added
- **零依赖本地 HTTP 轻桥（`src/dfm_agent/server.py` + `dfm-guard serve`）**：纯 Python 标准库 `ThreadingHTTPServer`，默认仅监听 `127.0.0.1:18765`（含 CORS 预检），提供 `/api/health`、`/api/scan`（附 `local_contexts`）、`/api/local-context`、`/api/panelize`（含 TOP-3 SVG 缩略图与 `≤100×100` 特价框）、`/api/workbench`（单文件离线 HTML）与 `/api/panel-project` 接口；CLI 扩充至 19 个子命令。
- **立创 EDA 专业版伴侣扩展升级至 `v0.4.0`（`extensions/lceda-dfm-guard/`）**：新增零 CDN 内嵌交互侧边栏 `iframe/panel.html`；`src/index.ts` 接入本地轻桥健康探测、`eda.sys_IFrame.openIFrame` 面板打开与 `eda.pcb_Document.zoomToRegion` 点击违例坐标定位，本地轻桥未启动时优雅降级为 CLI 命令指引；`extension.json` / `package.json` 版本号统一对齐 `0.4.0`。
- **CI 原生 Windows `MAX_PATH` 防回归门禁**：`.github/workflows/ci.yml` 全矩阵新增相对路径 ≤ 120 字符硬校验；新增 `tests/test_v040_serve_and_extension.py`（4 项实测，全量 **513 collected**）。

## [0.3.2] - 2026-12-15 (局部物理拓扑上下文 MCP + 真实开源板避坑降本战绩表)

### Added
- **违例局部物理拓扑上下文引擎（`src/dfm_agent/local_context.py`）与 MCP 工具 `dfm_local_context`**：纯确定性几何计算（零大模型依赖），为任意 `MANUAL` / `fatal` 违例提取半径 `3 mm` 内的器件位号、差分/电源/时钟敏感网络类别、周边相邻元件与四向（±X / ±Y）净空余量，生成工程护栏与单句改板摘要，让任意 Agent 能输出“向哪边移多少、为何不能收窄线宽”的语义级改板指导（MCP 暴露工具扩充至 14 个）。
- **新增 2 项拓扑上下文与 MCP 端到端测试**：全量测试扩充至 **509 collected**（干净 `.[dev]` 501 passed / 8 skipped；含 `.[dev,bench]` 502 passed / 7 skipped）。

### Changed
- **README 主推案例升级为真实开源板避坑与拼板降本战绩表**：以仓库内 5 块可直接复跑的真实 LCEDA 开源板（含 RA6E2 改版拦截 18 处 `0.051 mm` 走线短路风险、294 器件 4 层板 1×2 卡进特价框、555 呼吸灯 1×3 特价框等）取代主屏 Intel H610 压测表，将 36 MB 6 层主板压测归档至 `docs/BENCHMARKS.md`。

## [0.3.1] - 2026-12-14 (Windows 跨平台 `git clone` 路径修复 + README 减法瘦身)

### Fixed
- **彻底修复 Windows 默认 `git clone` 260 字符 `Filename too long` 报错**：将 `third_party/whycantiusemyname/` 中四层套娃目录（原最长相对路径 189 字符）与未使用的 `.esch2` 原理图压平为 `third_party/whycantiusemyname/<name>.epcb2`，全仓最长相对路径从 **189 字符降至 94 字符**，同时保留全部 25 份合成 `.epcb2` 语料供基准脚本正常扫描。
- **新增路径长度防回归门禁**：`tests/test_v030_weakness_to_strength.py` 新增 `test_v031_windows_max_path_git_clone_safe`（强制全仓相对路径 ≤ 120 字符，全量 507 collected）。

### Changed
- **README 减法与克制定位**：移除目标验收表中易显凑数的“已实测 1 家模型”行，明确默认定位为**下单前只读离线 Linter 门禁**（`--apply` 为高置信度简单项可选 `copy-first` 辅助微调），补充 2–4 层常规板 vs 超复杂 6 层主板适用边界说明，并修复页脚延伸文档链接格式。

## [0.3.0] - 2026-12-13 (弱项转强项：离线可视化工作台 + Agent MCP 闭环 + 真板分栏真值 + 自定义规则 SDK)

### Added
- **WP1 零安装单文件离线可视化工作台**：新增 `src/dfm_agent/workbench.py` 与 `dfm-guard demo --geometry <file> --out <html_path>`；单文件零 CDN / 零网络请求（<2 MB），内嵌扫描 JSON、左侧交互式板图 SVG 与可点击违例热点、右侧违例明细（实测/阈值/依据/修复建议）、顶部一键切换「修复前 / 修复后」与底部拼板 TOP-3 卡片（含面积估算免责声明）；随仓库预生成 `docs/demo/workbench.html`。
- **WP2 Agent 端到端 MCP 闭环与诚实兼容记录**：新增 `scripts/agent_demo.py`（真实 stdio JSON-RPC 2.0 固定 4 步：`dfm_scan` 3 fatal → `apply_fixes` 3/3 → 复验 0 fatal → `panelize_solve` TOP-3）、`docs/AGENT_DEMO.md`、实测记录 `docs/compatibility/gemini_antigravity.md`，以及诚实标注 `待真机实测` 的 `deepseek_template.md` / `claude_code_template.md`；`SKILL.md` 新增四步制造门禁 MCP 工作流。
- **WP3 官方 JLCDFM 三向对账与真板分栏混淆矩阵**：新增 `src/dfm_agent/jlcdfm_diff.py`、`scripts/jlcdfm_diff.py`、`dfm-guard diff-jlcdfm` 子命令与示例报告 `data/sample_jlcdfm_report.json`，支持 CSV/JSON 导入并输出零 CDN 三栏离线 HTML（`both` / `official_only` / `dfm_guard_only`）；`data/jlcdfm_ground_truth_template.yaml` 扩充 10 块 MD5 去重真实 LCEDA 导出板人工几何复核（`manual_senior_review`，不冒充官方 JLCDFM）并保留 3 块 `pending_jlcdfm_label` 真板队列；`scripts/confusion_matrix.py` 升级为合成基线（6 块）与真实开源板抽检（10 块）双栏分列统计。
- **WP4 规则覆盖矩阵与自定义规则 SDK（保持 13 条内置规则红线不变）**：新增 `src/dfm_agent/rules/custom.py`，为 `scan` / `ci` / `rules` 新增 `--rules-dir` 动态加载本地 `Rule` 子类且严格隔离不污染全局 13 条内置规则；新增 `docs/COVERAGE_MATRIX.md`（JLCDFM 15 大类覆盖映射 + 30 行自定义规则示例）。
- **WP5/WP6 文档同步与验收门禁**：新增 `tests/test_v030_weakness_to_strength.py`（6 项端到端测试，全量 506 collected / 499 passed / 7 skipped），统一升级版本至 `0.3.0` 并更新 `README.md`、`docs/VIDEO-SCRIPT.md`、`docs/SUBMIT.md`。

## [0.2.1] - 2026-12-13 (技术冻结版)

### 工艺口径显式拆分与版本冻结
- **6L / HDI 内层孔到铜保守取值显式配置化**：`config/jlc_6layer.yaml` 与 `config/jlc_hdi.yaml` 显式拆分 `min_drill_to_copper_inner_track_mm: 0.17` 与 `min_drill_to_copper_inner_pad_mm: 0.20`（铺铜同 `0.20`，保留 `min_drill_to_copper_inner_mm` 向后兼容回退），并在 `docs/RULE-TO-JLC-SPEC.md` 标注为保守取值。
- **版本号统一冻结**：`pyproject.toml`、`src/dfm_agent/__init__.py`、`README.md` 统一升级至 **`0.2.1`**，后续仅做参赛材料/演示视频与文档完善。
- **实测基线归档**：同步更新 `docs/BENCHMARKS.md`（官方 4L 参考板、4.7 MB `.epcb2` 真板 `0 fatal / 52 cost`、1 万焊盘带修复与 8k 连通性门禁）与 `docs/VIDEO-SCRIPT.md`（5 分钟可执行录屏分镜清单）。

## [0.2.0] - 2026-12-13 (v19 严格审计修复 WP1–WP6)

### 工程漏报与误报修复（保持 13 条注册规则不变）
- **空网铜按异网检查（WP1）**：新增独立 `copper_relation(a, b)`（不改 `net_relation` 全局语义），`ClearancePadPad` / `ViaToPad` / `ClearanceViaVia` / `DrillToCopper` / `SoldermaskBridge` 对“一方有网、一方空网”强制执行安全间距检查并标注 `（网络未分配，按异网检查）`；`geometry_stats` 新增 `unassigned_net_copper_checked`；同步修复 `epcb2.py` 在存在 `POURED` 时未灌铜 `POUR` 轮廓误回退为实心铜的问题。
- **NPTH 镀层三态化（WP2）**：`Pad` 新增 `plating_unknown` 字段；`Rule.violate()` 支持显式 `severity` 覆盖；EDA 未返回镀层字段且零环宽时降级为 `delay` 人工确认，显式 `plated=True` 或过窄焊环仍判 `fatal`。
- **4L / 6L 间距口径统一（WP3）**：`jlc_4layer.yaml` 与 `jlc_6layer.yaml` 的焊盘/过孔间距回到 `0.10 mm`（仅保留线宽/线距 `0.09 mm`）。
- **特征识别豁免生效与 NPTH 孔距修正（WP4）**：新增 `get_feature_report(geo)` 缓存，`RuleRegistry.run` 对 `board_edge_margin` / `via_annular_ring` / `clearance_via_via` / `vcut_margin` 应用特征豁免（保留混合违例与半孔专项红线）；`ClearanceViaVia` 不再对 NPTH-NPTH 套用 `0.45 mm` PTH 规则；`DrillToCopper` 跳过无铜 NPTH 作为铜皮目标。
- **连通性门禁升级按焊盘分区（WP5）**：`connectivity.py` 新增 `_pad_partitions` 并在 `find_broken_nets` 中捕获分量数 `2→2` 不变但焊盘组被拆断的隐蔽开路。
- **阈值外置、HDI 预设与 6L 内层拆细（WP6）**：新增 7 项 `REQUIRED_KEYS` 外置配置键并同步全套 `config/jlc_*.yaml` 与 `README.md`；新增 `config/jlc_hdi.yaml`（激光微孔 `0.075/0.20 mm`）；6L 内层 `0.17 mm` 仅作用于内层走线（内层焊盘与铺铜保持 `0.20 mm`）；半孔 `1.0 mm` 邻铜检查覆盖铺铜 `Zone` 并加 AABB 预过滤；新增 `tests/test_jlc_senior_audit_v2.py` 12 项核心回归探针（500 项测试全绿）。

## [0.2.0] - 2026-12-13 — Production Gate & Dual-Metric Trust Closure (v10–v18)

### Added
- **完整 CI / 本地门禁交付**：新增 `junit.py`（JUnit XML + XML 1.0 非法控制字符清洗）、`precommit.py` + `.pre-commit-hooks.yaml`、`action.yml`（支持 `jlc_default / jlc_4layer / jlc_6layer / jlc_black_mask / jlc_2oz`）、`--deterministic` 逐字节确定性输出与 `--fail-on fatal|new|new-fatal|all` 退出码策略。
- **官方口径对账与双口径混淆矩阵**：新增 `docs/RULE-TO-JLC-SPEC.md`、`config/jlc_2026q1.yaml`、`scripts/confusion_matrix.py`（板级门禁 + 规则级 Precision/Recall 双口径严格校验）、`cases/case4_black_mask_bridge`（黑油阻焊桥专用真值板）及 `docs/JLCDFM_LABELING_CHECKLIST.md`（7 块真板 JLCDFM 人工复核速填表）。
- **大板性能预算与矩形板框 O(1) 解析解**：`geometry_engine.shape_to_board_edge` 矩形板框精确 O(1) 优化，千级图元大合成板与官方 4 层参考板纳入性能预算回归门禁（`tests/test_production_gate_v16.py`）。
- **基准环境可复现标识 & 文档闭合防漂移**：`scripts/benchmark_third_party.py` 自动记录 OS / Python / CPU 测量环境；`scripts/doc_consistency_audit.py` 强制校验 README 徽章、表格、`passed + skipped == collected`（覆盖 `README.md` 与 `docs/SUBMIT.md`）及 `SHOWCASE_DATA.md` 案例实测数。
- **社区与试点资产**：新增 `docs/ROADMAP_ONE_CORE_TWO_FRONTS.md`、`.github/ISSUE_TEMPLATE/`（误报与捐板模板）与 7 份生产门禁回归测试套件（`test_production_gate_v10.py` – `v16.py`，共 484 项测试）。

### Fixed
- **竖直槽孔焊环零误报与真板队列提纯（v18）**：修复 `annular.py` 与 `geometry_engine.py` 竖直槽孔（`pad.h > pad.w` 且 `hole_angle == 0`）沿长轴对齐，消除 3 块真实开源板（`ra6e2_pcb1` / `prompt_badge_4layer` / `breath555_clean`）全部 6 条槽孔误报并修正 `fix_hint`；`REAL_BOARD_BENCHMARKS.md` 与文档诚实分列 20 份真实开源导出（去重 13 唯一）与 25 份 `eprj3lens` 合成语料，真板标注队列剔除全部合成夹具并纳入 `doc_consistency_audit.py` 自动防混入断言。
- **CAM 几何与 `.epcb2` 解析**：修复零孔径 `hole` 字典将 SMD 误判为通孔、旋转 `ATTR` 锚点偏移、`VcutMargin` 补齐 NPTH 与 `Zone`、任意角度槽孔局部坐标解析焊环、长走线 vs 矩形焊盘解析间距、通孔跨层阻焊桥与统一 `1e-4` 浮点容差。
- **自动修复、写回与 MCP 协议**：修复多板工程回写精确记录 `orig_epcb2` / `target_epcb2`、`serve_stdio` 按 UTF-8 精确字节读取 `Content-Length`、`dfm_scan(apply_fixes=True)` 支持 `sarif_out`/`junit_out`、增量修复最终全板复扫回滚守护、CLI `group`/`baseline` 补齐 `--profile`。
- **SMT、拼板与 CAD 导出**：修复 STAMP 模式 DXF 禁出 `VCUT_THROUGH`/`VCUT_BLOCKED`、Mark 点 3.0mm 禁布区补齐走线/过孔/通孔焊盘、盘中孔按焊盘完整 AABB 建索引（消除 D2PAK 大焊盘边缘漏检）、`check_panel_dfm` 接入板厚-最大拼板尺寸表及 `0 < rail < 3.0mm` 硬拦。
- **Windows GBK 与可选依赖隔离**：修复子进程 UTF-8 解码兼容，将 `shapely>=2.0` 独立归入 `[bench]` extra，运行时保持纯 Python + `PyYAML>=6.0`。

## [Unreleased] - S-Tier Deep Engineering & R3 Spec Audit Closure

### Added
- **铺铜（Copper Pour / Zone / Fill）全链路支持**：`models.Zone`、`epcb2.py` 离线解析铜层 `POUR` / `FILL` / `COPPERAREA` 多边形（含弧段离散），并在 `clearance_pad_pad` 中执行铺铜到同层异网焊盘/过孔/走线铜距检查（同网铺铜 0 误报）。
- **孔到孔全形态 2×2 矩阵**：`clearance_via_via` 补齐 `Via ↔ PTH/槽孔`、`PTH/槽孔 ↔ PTH/槽孔` 机械孔边距检测（≥0.20 mm），支持圆孔与旋转胶囊槽孔精确距离。
- **无人闭环一键修复命令 `dfm-guard fix --project <eprj3> --out <dir>`**：一条命令串联离线加载 → 事务安全修复 → copy-first 写回 `run.applied` → `lceda-pro format validate` 校验 → 磁盘复扫 `diff.html` + `fix_summary.json`。
- **改板前后对比 `dfm-guard diff <before> <after>` & MCP `dfm_diff`**：通吃 `.json` / `.epcb2` / `.eprj3`，输出单文件 HTML 与回归门禁退出码（新增 fatal 返回 `1`）。
- **SMT 产线工艺边规划 `plan_smt_craft_rails`**：5 mm 工艺边自动生成 3 枚非对称光学 Mark 点、4 枚 2.0 mm NPTH 定位孔及四边邮票孔避铜安全区间。
- **GitHub Action & 3×3 CI 矩阵**：新增 `action.yml`、`.github/workflows/ci.yml`（Ubuntu/Windows/macOS × Python 3.10/3.11/3.12）、`docs/DIFFERENTIATION.md`、`docs/OFFICIAL_PARITY.md` 与 `scripts/run_judge_demo.py`。

### Fixed
- **P0 嘉立创官方工艺口径重构**：单边过孔环宽 `0.10 → 0.050 mm`（官网最小 `0.15/0.25` 与推荐 `0.30/0.45` 均 0 误报）；阻焊桥对齐 2025-06 LDI 1:1 开窗（`expansion=0.00 mm`，官方 4 层参考板 0 误报）；`trace_width` 升为 `fatal`；全部 13 条规则 `format_basis(cfg)` 单一真源动态渲染。
- **事务安全门防短路 & 防已有违例恶化**：`pipeline.py` 逐条试跑复扫，新增违例、已有违例 `measured` 恶化或 fatal 上升均立即回滚为 `MANUAL`；`--write-project` 修正为仅写回 `run.applied`。
- **Windows GBK 编码兼容性**：`run_judge_demo.py` 与测试子进程统一显式指定 UTF-8 编码，彻底消除标准中文 Windows 控制台解码崩溃。
- **文档与代码一致性审计**：收紧 `scripts/doc_consistency_audit.py`，清理 `README.md`、`SKILL.md`、`SHOWCASE_DATA.md`、`case1` 注释中的全部过期数字。

## [0.1.0] - 2026-12-08
- 初始参赛版本：DFM 预检引擎、单板/多板混拼 Guillotine 求解器、交互式 SVG 报告、CAD/CAM 导出与 stdio MCP Server。
