# P1 分层评测和三方核验

新增未见冻结样本 **0 块**，独立 JLCDFM 桌面终判 **0 块**。要从 47 条旧标注达到 55–60 条，仍缺 **8–13 个**合规未见样本。历史复证只增加证据，不增加样本。评测脚本在本地读取文件，不启动 EDA、调用模型或上传工程。

## 从哪里开始

在有完整历史数据的源码仓库根目录运行，使用项目的 Python 和 PyYAML。PowerShell 示例中的 `$base` 指向保存两批 Dot 原始回执的外部目录，每次选择未占用的输出目录。

```powershell
python scripts/benchmark_dfm.py audit --strict --out out/p1-audit
python scripts/benchmark_dfm.py selftest --strict --out out/p1-check
python scripts/benchmark_dfm.py retest --batch agenteda --evidence "$base/P1_AGENTEDA_OFFICIAL_RETEST" --strict --out out/p1-agenteda
python scripts/benchmark_dfm.py retest --batch specguard --evidence "$base/P1_SPECGUARD_OFFICIAL_RETEST" --strict --out out/p1-specguard
```

| 用途 | 纳入条件 | 可支持的结论 |
|---|---|---|
| `development` 开发 | 已公开或用于排错的板、同族变体。新增计分须独立复核 | 排错和回归，不能用于未见分数 |
| `selftest` 自检 | 合成夹具中显式肯定、否定断言，或新的独立测量 | 检查已知边界。公开答案和旧 holdout 均视为已见 |
| `history` 历史复证 | 旧候选按固定版本和新报告单独复跑，旧标注只盘点 | 同一来源、同一口径下复现差异 |
| `blind` 冻结盲测 | 真实原生板、全新项目和家族、可核实权限、先独立判读再冻结 | 仅公布该批适用且有证据的命中率，保留失败和未知项 |

## 盘点基线

[逐项台账](../data/p1/inventory.csv) 与 [固定摘要](../data/p1/sources.json) 基于 `9867b4b`。`audit` 校验仓内文件和参考证据，列出旧标注来源、适用范围、正例、层数、工艺与重复路径，计分数恒为 0。`sha256_lf` 表示只把 CRLF 转 LF 后的摘要，便于跨 Git 检出核对。`git_blob` 为对应内容的 Git 对象 ID。`candidate_*` 只描述追溯到的候选，空字段表示没有可靠绑定。权利状态沿用 [P0 审计](P0-THIRD-PARTY-AUDIT.md) 和单独取证记录。

- **47 条历史标注**来自 5 条旧合成标记、1 条参考板、39 条开源扩展结果和 2 条人工记录。8 条没有明确的 `covered_fatal_rules`。逐规则正标签仅见 `clearance_track` 5、`clearance_pad_pad` 2、`via_annular_ring` 2、`trace_width` 1、`soldermask_bridge` 1。无法由其余空白推导阴性。历史排除表有 3 份空文档及 1 份过期的 RA6E2 PCB2 扩展证据，后者另有人工记录。
- **当前能定位的 16 条**包含 4 条合成和 12 条真实来源记录。`tp_good_ref` 虽带旧合成标记，25 个焊盘 ID 与 Doctor 格式示例一致，归入同一家族。`cases/official` 和 Prompt Badge 也按同一家族处理。两个快照标记 `derived_hold`，其余 10 个原生路径与第三方表交叠。旧 `python scripts/confusion_matrix.py --strict` 在无额外缓存时得到 TP 4、TN 12、FP/FN 0，跳过 31 条。保留[历史报告](CONFUSION_MATRIX.md)及旧算法的分母处理，禁止把 16 条局部结果与任何复证批合并。
- **31 个历史缓存位置**的旧报告缺原输入字节绑定。固定候选共 27 个，另外 4 个上游 404。4 个历史树未见根许可，23 个候选来自 6 个已核 MIT 原文的仓库。其中 13 个只有根许可信息，7 个 AgentEDA 和 3 个 SpecGuard 有额外本地复核记录。全部 31 个旧输入仍为 `unverified`，即使出现同名缓存也不会自动纳入。`unverified-*` 是保守分组，不代表独立设计数。根许可、`board_hold` 和本地复核标记均不能代替板级再分发证明。
- **第三方 45 条路径**按内容去重为 38 份。其中 20 条真实导出路径只有 13 份唯一内容，含 5 条空文档路径。7vLLL 的 PCB1、PCB2 各有 v1/v2 两份，另有空 CBB1。breath555 的 clean/buggy PCB 相同，格式示例还有一组 5 路径同内容。RA6E2 四个版本算一个家族。其余 25 份 Lens 合成语料分 MCU 8、USB 7、FPC 4、Buck 6。去重后的文件数仍不能代表独立板数。

候选审计据 Dot 的 `P1_CACHE_CANDIDATES.json` 和 `P1_RIGHTS_SCREEN.json` 整理，两者按 LF 的 SHA-256 分别为 `d81cdec6870a7ed6b24caf26f9bdd4747cb5be6763ea0b0dc46cb2e312499664`、`929ce7e3924b9e7e3144884c39bec8f49faabdbe978d30bf0d89dc2fb24e6c2c`。单板来源和许可另存于隔离包。仓内只保留清单与摘要。

## 本轮复现结果

下表每个计数格依次列出 **TP / FP / FN / TN**。开源扩展的两批回执来自 LCEDA Pro `4.1.128.eafc08c8`。`retest` 重新扫描固定输入并读取原始 18 项报告，没有再次启动 LCEDA Pro。

| 批次 | 板数 / 家族 | Dot 原口径 | P1 已判定板 | P1 无法判定板 | P1 致命规则合计 |
|---|---|---|---|---|---|
| 内置合成自检 | 3 / 3 | 无 | 2 / 0 / 0 / 1 | 0 | 4 / 0 / 0 / 14 |
| AgentEDA 真实工程变体 | 7 / 4 | 4 / 0 / 0 / 3 | 4 / 0 / 0 / 1 | 2 | 4 / 0 / 0 / 7 |
| SpecGuard 生成样例 | 3 / 1 | 0 / 0 / 0 / 3 | 0 / 0 / 0 / 3 | 0 | 0 / 0 / 0 / 9 |

自检只读取三份 `expect.json` 的 `expected_must_include` 和 `expected_must_exclude`。黑油案例缺该类逐项断言，只保留在盘点表。

AgentEDA 固定 `fb441236815e7c0d1c26ed79307064250c25a8cc`，分 Type-C、EMC、修订 A/B、签核前后四族。`candidate_agent_typec_555` 没有走线及插件焊盘，三个可映射项均不适用。在扫描前按几何检查同层异网走线与其他走线、焊盘、过孔的接触或重叠，保存对象对 `overlap_pairs`。这一步使用几何基元，不执行待评规则，也不读取回执中的预测。扩展阴性遇到重叠时，间距固定为未知。扩展已有正例时，只允许正间距命中与之比较。`candidate_agent_rev_b` 有 5 对重叠，保留线宽阴性，间距及板级为未知。全批线宽 TN 6、间距 TP 4/TN 1、插件环无适用项。另 4 板出现范围外致命提示，单列保留。

SpecGuard 固定 `29d50728555ffae131528e47f31fc060efbf5d3a`。据 Dot 核验的[生成脚本](https://github.com/downsslowly/SpecGuard-EDA/blob/29d50728555ffae131528e47f31fc060efbf5d3a/scripts/build_showcase_boards.py)保守归入一个合成家族。每板另有 2 项扩展 error，分别为无铜孔 0 mm 和丝印字符，不计入三条致命映射。没有阳性或预测阳性，精确率、召回率、F1 均为 N/A。

每批要求 `DOT_RETEST_COMPARISON.json`、`project_inputs.json`、`manifest.yaml`、`LICENSE` 与固定摘要一致。核对完整工程文件集合（35、15）、SHA-256、上游 blob，以及报告摘要、输入标识、时间、层数、焊盘数、材料、厚度、预设和 18 项完整性。由原报告 `official` 重新映射真值。回执中的模型预测只用于 `legacy_projection` 和 `receipt_matches` 对账。以后新跑的报告应另建批次并审核来源，禁止替换旧回执。

## 新批次和冻结步骤

复制 [manifest 模板](../data/p1/manifest.example.json) 和 [逐板复核模板](../data/p1/review.example.json) 到仓库外隔离目录。新批次配套使用 `dfm-benchmark/2` 和 `dfm-review/2`。模板里的占位符和演示条目不能直接计分。按证据替换或删除可选项，禁止重复键、额外字段和非有限数。原有 v1 配对格式保留读取能力。旧指纹不跨版本通用，原冻结批次用原代码复查，不改写摘要。

1. **独立保管人**先为工程分配稳定的 `project` 和 `family`。工程、派生快照、改名、同版复刻、修复前后、同生成器近似变体都留在同一集合。一个项目在同一批只允许一个家族。上游多项目仓库用稳定子项目 ID，并登记仓库、固定 revision、来源路径与历史别名。禁止为通过检查而改名。每批只取一种 `split`、`kind`（`real` 或 `synthetic`）、`source`。同族多板按板计分，另报家族和数量。
2. **独立核验者**在查看本工具输出前，记录输入与许可文件原始 SHA-256、使用授权范围、方法及版本、审核者、带时区时间、实际层数、材料、板厚、预设和证据位置。`independent_review` 用独立测量表或手工复核原件（txt、md、csv 或 PDF），`gerber` 为 `null`。`desktop_jlcdfm` 要求原始 PDF 和非空 Gerber ZIP。不得从本工具报告、差分输出或生成的修复结果反推真值。授权、独立复核和未见事实必须能提供原始记录。
3. 按板填写 `rules`，键为下表规则 ID。每项必须有 `state` 和 `locator`（页码或对象、数值、单位、适用条件及依据）。`fail` 表示有相应缺陷，`pass` 表示按同一口径明确检查且无缺陷，`unknown` 表示无法判断，`na` 表示不适用。省略项属于 `uncovered`。每板至少一条已判真值。缺数据、规则不匹配、仅有总数或漏检可能未排除时不可写 `pass`。仅 `fail` 可填 `severity`，按同规则最重的独立结论填 `fatal` 或 `cost`，未分级填 `unknown` 或省略，不能从扫描结果反推。
4. 全部引用使用相对于清单目录的正斜杠路径，禁止越界或使用 `..`。输入允许原生 `.epcb2` 或几何 JSON，盲测限前者。按原始字节先固定输入、权限、报告和 Gerber，再固定复核 JSON，最后固定 manifest。ID 用 ASCII 字母或数字起始，可含 `._/-`，摘要用小写。`reviewed_at ≤ frozen_at ≤ 当前时间`，建议 UTC。板级复核和清单的 ID、摘要、来源、类别和集合须一致。
5. 在 `prior` 列出仓内台账之外曾用于开发、复证或其他测试的记录，每项为 `{"project":"项目ID","family":"家族ID","sha256_lf":"64位小写摘要"}`。没有额外记录才留空。脚本拒绝同批重复输入、与已登记家族跨集合、重用旧批项目或内容。盲测额外排除整个已知项目、家族、已见文件及候选 blob。盲测保管人须人工排查重画、变更元数据、别名与缺失登记。仅凭哈希无法证明未见性或许可真实性。
6. 选取 8–13 个全新真实样本，优先不同家族、层数和密度。按尺寸、焊盘数、焊盘数/cm² 和工艺分层，提前确定目标规则、正负支持和匹配容差。`fingerprint` 输出当前代码、配置、规范和清单指纹，填入 `engine_sha256`。CLI 优先导入当前检出目录的源码，核对已加载的项目模块、预设和规范路径。如果进程已导入其他副本，请从新进程运行。保管人记录 Git 提交、环境、命令和版本。`prepare` 校验证据、几何和参数，不执行预测。保管人将打印的清单摘要另存到独立只读记录，评分时必须使用该原值。

```powershell
python scripts/benchmark_dfm.py fingerprint
python scripts/benchmark_dfm.py prepare --manifest "$batch/manifest.json"
python scripts/benchmark_dfm.py score --manifest "$batch/manifest.json" --sha256 $archivedDigest --strict --out out/p1-frozen
```

原始证据和冻结摘要由不同角色保管。保管人运行评分再揭盲。若标签有误、改规则或调参，保留旧批所有结果并标注影响，另取新家族重新冻结。禁止当场重算摘要覆盖旧记录。工具校验内容绑定和格式，无法替代审核人核实报告真伪、Gerber 与输入的对应、阈值及实际权限。

## 15 条规则的证据边界

下表是可接收证据的要求。除有适用项的开源扩展映射和自检断言外，独立证据仍待采集。桌面项目必须核实该版本的检查范围和阈值后逐项转换。

| 规则 | 可接受的参考来源与边界 |
|---|---|
| `trace_width` | 扩展 #12 或同铜厚、同层别的独立线宽测量。没有走线记 `na` |
| `clearance_track` | 扩展 #13、#14 的可测线距、线到盘/孔间距，或异网同层独立测量。纯重叠不据扩展判阴性 |
| `via_annular_ring` | 扩展 #15、#16 仅对照适用类型的插件焊环。有铜与无铜插件孔的命中不能互相替代。无插件盘记 `na`，纯机械无铜孔环宽 ≤0.001 mm 时排除。镀层、槽孔命中类别或对象 ID 无法区分时保留未知。过孔不参加此项，范围外对象见 `excluded_ring_objects` |
| `clearance_pad_pad`、`via_to_pad`、`clearance_via_via`、`drill_to_copper` | 逐对测量同层铜边距或孔边距，记录对象、孔类、网络和豁免条件。#14 不能证明孔到盘规则 |
| `soldermask_bridge`、`paste_aperture`、`silk_on_pad` | 独立核对阻焊开窗后桥宽、钢网开口比例、丝印与实际焊盘相交。#18 字符检查不证明压盘 |
| `board_edge_margin`、`panel_spacing`、`vcut_margin` | 由外形、拼板与 V 割图测边距、板距和避让，缺图或导入丢失要列明 |
| `trace_current`、`creepage_clearance` | 独立复核设计条件和查表过程，按下节冻结参数。桌面报告不得用于推断电气条件 |

### 电气口径

`electrical` 始终保留 `net_currents` 与 `net_voltages` 两个映射。不评某项时，该映射填 `{}`，删除对应的可选参数组。数值必须有限，不得凭材料、板厚或预设猜条件。

- 载流按 IPC-2221 经验式。仅为实际铜走线网络声明正电流 A。冻结温升 `current_temp_rise_c`（℃）和外层铜厚 `current_copper_oz`（oz）。仅当声明电流的网络有内层铜走线时，才须单独记录 `current_inner_copper_oz`（oz），即使内外层等厚也要明示。各值须为正数。缺少必需的内层铜厚时，该板的载流规则记 `unknown`，不计入混淆矩阵。只涉及外层的声明仍可评分。
- 电压间距至少需要两个实际网络有不同电位 V。冻结 `voltage_clearance_standard`（`ipc2221b` 或 `user`）、`voltage_surface_class`（B1/B2/B4，内层按 B1）、`voltage_clearance_tiers` 和 `voltage_clearance_pairs`。无覆盖时显式填 `[]` 和 `{}`。网络对优先于档位，档位非空时不再回退 IPC 表。档位示例为 `[{"min_delta_v":40,"min_clearance_mm":0.5}]`，网络对示例为 `{"HV|GND":0.6}`。网络对必须已声明且不重复。
- 报告分别保留 `declared_states`、可计分的 `states`、原始 `electrical` 及实际 `effective_electrical`。参数组缺项、v1 只有网络声明或自定义表未覆盖电位差时，相关规则记 `unknown`，原因见 `physics_unknown`，关闭对应网络输入。非法数值、虚构网络、声称已判但缺少网络声明、冻结后改动和实际生效配置不符均拒绝计分。

### 计数和门禁

`report.json` 是完整记录。`rows.csv` 给出逐板逐规则状态、证据定位和摘要，`metrics.csv` 汇总已计分集合，`report.html` 用于离线复核。审计只输出盘点记录和摘要，无指标 CSV。报告中可能有对象名和电气参数，只在授权范围保留。

- 每个板×规则至多计一次。主指标 `rules`、`boards`、`fatal_micro` 和严格门禁采用全量扫描去重后的可见规则 ID。另列 `raw_rules`、`raw_outcomes` 和指标表的 `raw/` 行。后者保留规则豁免，单独运行受跨规则去重影响的 `soldermask_bridge` 与 `vcut_margin`。例如同一焊盘对只显示盘距告警时，阻焊桥可见 FN 和底层 TP 会同时保留，两组结果不相加。
- 逐规则检出只看是否有相应 `fatal` 或 `cost` 提示，另记最高严重级与 `severity_mismatches`。致命项在 `fatal_outcomes` 单独判定。参考为致命而只提示成本时，检出为 TP，致命为 FN。成本类正例不计入致命分母。未分级正例的致命结论为未知。仅旧 v1 合成自检的固定级别条目兼容原预设等级，内置夹具使用原 `expect_severity`，扩展只用已映射的致命项。
- 板级比较已知致命范围内是否存在致命缺陷和致命提示。阴性按配置中的致命规则及已启用 V 割的硬性限制计。存在未知致命项或没有可判致命项时整板无法判定。各自口径的未知、不适用及未覆盖项不参与混淆矩阵。范围外致命提示和失败定位单列。正负支持数分别为 `support = TP + FN` 和 `negative_support = TN + FP`。精确率、召回率与 F1 分别按 `TP/(TP+FP)`、`TP/(TP+FN)`、`2TP/(2TP+FP+FN)` 计算。零分母用 `null` 或 N/A。
- 退出码 2 表示输入、冻结摘要、证据、运行来源或输出路径无效，也包括规则执行异常、非有限几何或测量值。整批停止且不写评分报告。需人工确认的对象级 `delay` 单独保留，只有此类提示时该格未判。`--strict` 返回 1 表示报告已生成但未通过门禁。已判真值遇到未决提示或电气条件不全时严格门禁失败。盲测至少 8 板，板级与致命规则合计的精确率、召回率均需有定义且 ≥95%，无未判板。其他计分批要求无已判误报、漏报或严重级不符，复证另核原回执一致性。通过门禁不能证明已覆盖全部 15 项或已有足够负例。

## Dot 取证清单与三方对照

先用 **2 块**已授权、适合演练的板确认导出格式与匹配，再扩至 **10–15 块**。使用明确获准的独立测试环境和工程副本。若需上传、付费、接管作者桌面或改变授权范围则暂停该环节，由作者决定。演练中见过的板不能再进入盲测。

| 来源 | 操作与留痕 |
|---|---|
| D · JLCDFM 桌面客户端 4.3.8 | 核实安装版本和可用入口。保存同一 PCB 导出的 Gerber、钻孔、层映射、原点、坐标单位、工艺选项及逐文件 SHA-256。人工导入并核对轮廓和层别，分析后导出原始 PDF，保留时间、报告号、页码、截图和未覆盖项。由另一人核对转录的 CSV/JSON，保留原报告 |
| E · 官方开源扩展 18 项 | 记录 LCEDA Pro 完整版本、扩展 `a384a0f` 与脚本摘要、工程全文件哈希、目标 PCB/层数、材料、厚度、18 项原 JSON 和错误数。用隔离工程和新结果目录，前后重新计算输入哈希，关闭测试会话 |
| G · DFM Guard | 固定 Git 版本、输入、预设、环境和命令。先封存 D 或独立真值再扫描。保存本地原输出、差分及 P1 报告，不覆盖输入 |

仓内[现有入口记录](OFFICIAL_PARITY.md)只确认桌面手工流程。[LCEDA Pro 的 PCB_Dfm API 说明](https://prodocs.lceda.cn/en/api/reference/pro-api.pcb_dfm.html)标注为私有构建可用，不能据此证明公开 CLI 能执行独立桌面终判。未取得桌面原件时 D 列留空。

```powershell
python scripts/official_open_source_dfm.py run --manifest "$batch/extension.yaml" --cache-root "$batch/copy" --results-dir "$batch/extension-results"
dfm-guard scan --geometry "$batch/input/board.epcb2" --profile $profile --deterministic --out "$batch/guard"
dfm-guard diff-jlcdfm --geometry "$batch/input/board.epcb2" --profile $profile --jlcdfm "$batch/desktop.csv" --out "$batch/diff.html" --json-out "$batch/diff.json"
```

`extension.yaml` 沿用 [扩展清单格式](../data/official_dfm_manifest.yaml)，外置工程使用 `in_repo: false`。`diff-jlcdfm` 只读已转换的 CSV/JSON 用于人工排查，不执行桌面分析。P1 以冻结的逐项复核为准。

每行对照保存 `board_id / revision / input_sha256 / profile / layer / object / rule / severity / D / E / G / locator / reason`。先核对同一版板和工艺、坐标系与单位，再审查严重级别、匹配对象和预先约定的误差。点位不明确时只做能证实的板×规则比较。分别输出 D↔G、E↔G，能同口径时另列 D↔E 分歧。区分双方命中、仅参考端、仅本工具、明确双阴性和无法判定。缺项不得补零。对分歧保留原测量、截图、复核人、结论与适用边界，再交作者决定后续规则调整。

### 用审签草稿分别核对 D、E 与 G

在已授权的隔离目录内准备原始 PCB、同版 Gerber ZIP、桌面原始 PDF 和事先复核的转录表。使用独立留存的摘要，核实层映射、板厚、工艺和文件对应关系。文件头和摘要无法证明报告内容或导出关系。

```sh
python scripts/jlcdfm_reconcile.py --board-id board01 --profile jlc_default \
  --pcb input/board.epcb2 --pcb-sha256 "$PCB_SHA" \
  --gerber proof/gerber.zip --gerber-sha256 "$ZIP_SHA" \
  --pdf proof/desktop.pdf --pdf-sha256 "$PDF_SHA" \
  --transcript desktop.csv --material FR4 --thickness-mm 1.6 --out "$NEW_DIR"
```

CSV 表头为 `board_id,jlcdfm_version,profile,rule_id,state,measured,limit,locator`，也接受同字段的 JSON 数组。版本填 4.3.8，同一规则人工汇总为一行。测量值、阈值和原始页码或对象定位都需可核对，保留单位。缺项、未覆盖、未确认、无适用几何和两条电气规则均不计双阴性。D 只使用转录，不能根据 G 修订标签。状态仅用 pass、fail、unknown、na。

可追加 `--extension report.json --extension-sha256 "$EXT_SHA" --extension-input-sha256 "$BOUND_PCB_SHA"`。第三项须取自独立的工程与报告绑定记录，原件已含该摘要时可省略。仅对照 #12–16 的三条可映射规则，保留异网重叠、孔类和层数的不确定性。层数不一致时 E 全部待核。#18 不能证明丝印压盘。reconciliation.json 分别列 D_vs_G 与 E_vs_G 的五类规则 ID。两组的 jlcdfm_only 均指各自参考端单方命中，E 列仅表示开源扩展。无扩展输入时 E 全部未知。G 使用用户可见的去重告警。

输出不复制原件。review.draft.json 使用 dfm-review/2，manifest.draft.json 使用 dfm-benchmark/2。按相对路径在获准的外部目录核齐原件、许可与历史暴露记录，独立复核后另存审签版并重新计算摘要。占位字段不能直接计分，公开或历史板不得转为未见样本。若历史清单将候选登记为 unverified，应先单独解决资格与绑定，保持原门禁。任何比较均不能代替真实 JLCDFM 操作。
