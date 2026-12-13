# Changelog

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
