# P0-3 第三方权利链与发行检查

**2026-12-23 · 结论为部分完成。** 固定来源及通知已补，旧板再分发仍有阻断项。保留原始数据与历史，暂停对外提供含待核项的新增副本，包括整库快照、可还原几何的网页及录像。当前公开仓库的既有副本和历史风险仍在。主项目 MITNC-1.0 的参赛资格另由作者向组委会确认，本文不作法律裁定。

## 1. 可复验的来源

本次从本地 `6764fb6` 开始，`main` 为 `0d919e3`，最早第三方入库 `81e7803`。独立获取固定修订的 Git 树并逐路径比对，保留 [来源索引](../third_party/README.md) 和 [185 行明细](../third_party/SOURCES.tsv)。每条明细给出仓库、完整修订、原路径、Git blob 与 SHA-256。对应文件可能在多个提交相同，匹配版本不代表最初下载时间。空文件仅用路径归属。

| 固定版本 | 对应路径 | 本地匹配 | 说明 |
|---|---|---:|---|
| [ECO Pilot 36db862](https://github.com/aidileide/eprj3-eco-pilot/tree/36db862bd16e7209501471d4823859fefd7dd037) | `examples/` | 55/55 | 7 组工程，11 份 PCB |
| [Doctor a3b3945](https://github.com/naixi000777/eprj3-doctor/tree/a3b3945dcd7363cc92448234aa00868610990c97) | `tests/fixtures/` | 74/74 | 5 个工程及脚本、期望值和占位文件，版本日期 12-04 |
| [Diff e0957e1](https://github.com/7vLLL/eprj3diff/tree/e0957e1d8b5f696def736bba9590f8bab1f1b0b5) | `examples/real-case/` | 16/16 | 两个版本，4 份 PCB |
| [Lens 95e388e](https://github.com/whycantiusemyname/eprj3-lens/tree/95e388e37e5873736ee1fa6f10b605b340d85f24) | `benchmarks/boards/` 内的扁平化 PCB | 25/25 | 4 个合成基板和 21 个变体文件，逐一匹配原嵌套路径 |

这 170 个文件及四份根 MIT、Lens 的 8 份清单/答案副本和 1 份旧 README、两个 Apache-2.0 原文共 185 路径、107 个不同 blob。原首页匹配 [Lens ebc8277](https://github.com/whycantiusemyname/eprj3-lens/blob/ebc8277513525728c5aee757ead762f8c3fa454f/benchmarks/README.md) 的 `a82dc1931196128d42aa21b99ec122776422bdd3`，已按原 blob 留在 [README.bench.md](../third_party/whycantiusemyname/README.bench.md)。构建产生的官方 DFM JS 及六份通知另有 [摘要](../third_party/eext-jlc-order-dfm-checker/SHA256SUMS)。

在仓库根目录运行 `python scripts/third_party_samples.py`。复验远端时，在独立目录对清单指定仓库和提交执行 `git ls-tree -r <commit>`，按路径取 blob，再用 `git cat-file blob <oid>` 的原始字节核对 SHA-256。Windows 检出仅允许 CRLF 还原 LF，联网取回严格比原字节。内容相同只能证明来源线索。

## 2. 板级权利链

### 地奇星 RA6E2 · 暂缓

- [上游 case_spec](https://github.com/aidileide/eprj3-eco-pilot/blob/36db862bd16e7209501471d4823859fefd7dd037/examples/case1-ra6e2-mcu-devboard/case_spec.json) 指向地奇星。`PCB1_1.epcb2` 内有 `LCKFB-DQX` 板名及 `[V1.2]` 字样。`RA6E2.eprj3` 的图片引用 `c6ca641087124fbc89b0d1910dfb4c4d.jpg` 与 [立创开发板文档第 2 节](https://wiki.lckfb.com/zh-hans/a6e2/) 指向的 [立创开发板原项目](https://oshwhub.com/li-chuang-kai-fa-ban/di-qi-xing-ra6e20-kai-fa-ban) 一致。
- 原项目显示 GPL 3.0，页面同时有学习研究、非商业用途提示。保留两条事实，未判断平台提示与项目协议的适用优先级。没有核到作者原始包与这 14 个文件逐件相同的证据，也未确认四份 PCB 的修改者、修改记录、图库和图片许可。`PCB1_1` 上的 18 个命中不能归于原作者正式板。
- 如需分发，应先确定目标版本、取得原包及修改记录，核查完整源文件、版权和通知、附加限制与素材权限。[GPLv3 第 4、5、7、10 节](https://opensource.org/license/gpl-3-0) 涉及复制、修改和附加限制，不能把项目对特定主体的限制直接加到这份材料上。未据此重许可，也未将某个版本的 GPL 文本冒充样板自带通知。
- 连带复核 `docs/demo/ra6e2_real_board_workbench.html`（包含图形与定位 ID）、`docs/demo/index.html` 的入口、真板 MCP 演示、录屏和结果截图。`playground.html` 中的预设含板名和尺寸，单列审查。可用自绘两网近距板替代演示，需重新测量违例数、图元 ID 和定位效果。

### 官方格式示例及 Doctor 旧夹具 · 暂缓

直接来源为 [EasyEDA 格式示例 211ebee](https://github.com/easyeda/easyeda-eprj3-format/tree/211ebee8cb269a7c7b05950e4f9f1d443b293859/example/eprj3-example)。固定树仅有 README 和 13 个工程文件，未发现 LICENSE、NOTICE 或独立再分发说明。交叉查阅 [Doctor 来源清单](https://github.com/naixi000777/eprj3-doctor/blob/f46f51dfb4dac608484ac24ae4cdbab8d750a342/docs/real-projects-manifest.json) 校正旧记录的仓库简称，再按路径对比，并与 [旧夹具 SHA-256 表](https://github.com/naixi000777/eprj3-doctor/blob/f46f51dfb4dac608484ac24ae4cdbab8d750a342/evidence/license_legacy_blocklist.json) 交叉校验。

| 本地工程 | 与官方原文件相同 | 与 Doctor 历史表相同 | 差异 |
|---|---:|---:|---|
| ECO Pilot `case2-official-eprj3-rollback/board` | 12/12 | 11/12 | 未拷入官方介绍文档，配置与官方相同 |
| Doctor `eprj3-example`、`good-board/project` | 各 12/13 | 各 13/13 | `sch/Schematic1/schematic1.ecfg` 不同于官方 |
| `dup-refdes/project`、`floating-net/project` | 各 11/13 | 各 12/13 | 上述配置和 `P1.esch2` |
| `silk-over-pad/project` | 11/13 | 12/13 | 上述配置和 `pcb/PCB1.epcb2` |

与 Doctor [f46f51d](https://github.com/naixi000777/eprj3-doctor/tree/f46f51dfb4dac608484ac24ae4cdbab8d750a342/tests/fixtures) 仅共享空文件。其 [good-board NOTICE](https://github.com/naixi000777/eprj3-doctor/blob/f46f51dfb4dac608484ac24ae4cdbab8d750a342/tests/fixtures/good-board/NOTICE.md) 和同版三个故障夹具的 NOTICE 说明 v0.2.2 重新派生于 [Jeason Liu 的 Type-C 555 工程](https://github.com/linxi27667/agent-eda-flow/tree/fb441236815e7c0d1c26ed79307064250c25a8cc/examples/case1-555-typec-breath-led/board_eprj3)。该固定树未命中本地旧板非空 blob。新 NOTICE 不追溯粘贴。仅为旧版软件贡献保留 Doctor MIT。

`third_party/tp_good_raw.json` 的 25 个焊盘 ID 都在旧 good-board PCB 中，`cases/tp_good/extracted.json` 自述由该结果提取。多板共用这些 ID，无法唯一确定导出路径。两者一并暂缓。如换用新版，须连同对应 NOTICE 和变更记录重新审查、重提几何与真值；不要把同名目录当成兼容输入。

### ECO Pilot 其余工程及 Diff

- **KiCad 迁移例，9/9**。逐路径命中 [easyeda/kicad-to-easyeda-eprj3 c9ee416](https://github.com/easyeda/kicad-to-easyeda-eprj3/tree/c9ee416a8cf52bae403d70e8fabe6d6b08e52ddd/example/easyeda/easyeda-eprj3-project)。保留了该版 [原始 Apache-2.0](../third_party/aidileide/LICENSE.kicad)。固定树未见 NOTICE。[上游说明](https://github.com/easyeda/kicad-to-easyeda-eprj3/blob/c9ee416a8cf52bae403d70e8fabe6d6b08e52ddd/README.zh-CN.md) 的 MIT 组件指向转换器源码，未随九个工程文件复制转换器或独立库包。需再核设计文件授权范围以及内嵌符号、封装和图框。
- **Prompt Badge，5 文件**。与 [EasyEDA rev3-4layer 84560a0](https://github.com/easyeda/using-easyeda-cli-to-design-pcb-with-ai/tree/84560a02a06ae3804fc7fb548f816f890463e947/board/rev3-4layer) 的 panel、原理图和配置 3/5 同 blob。工程索引解析后仅 `profile` 不同。原 `PCB1.epcb2` 与本地 `pcb1.epcb2` 分行去重后各 27,980 行，共有 27,977 行，非同一 blob。固定根树未见 LICENSE/NOTICE，说明未找到独立授权。`cases/official/extracted.json` 明示源于该板，含 719 焊盘、380 过孔、2,475 走线。连同结果和对外演示暂缓；影响性能参照、SMT 预审和官方样例，不变更 `benchmark.py`。
- **BREATH-555 原板和故障板各 5 文件、Blink 5 文件**。可回溯到 [呼吸灯基线 b389f6e](https://github.com/aidileide/eprj3-eco-pilot/tree/b389f6e7ded9a6885e45ce953a915a346bd07c7e/examples)、[故障注入 c1dcbd1](https://github.com/aidileide/eprj3-eco-pilot/tree/c1dcbd1023a06ebf0e527bda1e75b4c116be6ab2/examples) 和 [Blink 8dca51e](https://github.com/aidileide/eprj3-eco-pilot/tree/8dca51e3a22d07e1235c4c71e2447d6a1c74c1d6/examples)。未核实更早底板与元件授权。与上文 Type-C 555 以及 [EasyEDA 历史同名 Blink](https://github.com/easyeda/easyeda-eprj3-skill/tree/42200abfa16646d060d49828ba40bab91f6c3081/examples/blink) 未找到相同的非空工程 blob，不套用同名样板许可。若换板，重新核对边距和拼板报价。
- **DiffDemo**。[作者数据清单](https://github.com/7vLLL/eprj3diff/blob/e0957e1d8b5f696def736bba9590f8bab1f1b0b5/数据清单.md) 记录本人用 4.1.78 客户端生成 v1/v2 的过程。作者层有 MIT 依据，未据此放行工程内实际元件资产。需要纯测试输入时可自行生成两份最小几何差异样本。

## 3. Lens、whycan 及外部结果

[Lens 基准说明](https://github.com/whycantiusemyname/eprj3-lens/blob/95e388e37e5873736ee1fa6f10b605b340d85f24/benchmarks/README.md) 将合成自检和外部真板分开。`benchmarks/board_builder.py` 和 `mutate_board.py` 提供生成、变体线索。保留作者合成材料和说明的 MIT 通知，未独立重建所有变体。`whycan/` 和顶层的同名三份 JSON 一一同 blob，另外两份为 `v2_hard`、`v3_extreme` 答案。`evaluable_cases.json` 有 9 条派生评分记录，不具备独立真值证明。清单中的五个项目页于 12-23 逐个核对了显示标签：

| 编号 | 项目 | 页面标签 |
|---|---|---|
| A1 | [ColorEasyPico2](https://oshwhub.com/li-chuang-kai-fa-ban/li-chuang-coloreasypico2-kai-fa-ban) | GPL 3.0 |
| B1 | [USB3.0 PDHUB](https://oshwhub.com/fikasgroup/usb3-0-pdhub-ch634w6g) | Public Domain |
| B2 | [USB3.0 逻辑分析仪](https://oshwhub.com/q2h2/project_bszkxrnf) | GPL 3.0 |
| C1 | [200W 数字升降压电源](https://oshwhub.com/eda_ydaolrocl/200w-digital-buck-boost-power-su) | GPL 3.0 |
| D1 | [黄山派 SF32LB52](https://oshwhub.com/li-chuang-kai-fa-ban/li-chuang-huang-shan-pai-sf32lb52-kai-fa-ban-v1-2) | GPL 3.0 |

未下载这五个原包，未比对原包版本及清单摘要，不能把页面标签扩展至器件库、Gerber 或衍生答案。已有使用权时按 [清单](../third_party/boards_manifest.json) 在库外核验，保留下载日期、版本、授权和原始摘要。不得将未核实的缓存、答案或整包纳入交付。

另有 [官方规则实测清单](../data/official_dfm_manifest.yaml) 的 40 项来自 9 个仓库，其中 8 项在库可用、1 项在库隔离、31 项依赖外部缓存。外部 31 项仅记录项目入口和路径，未锁齐修订和权利依据；不计入本轮新实测。`data/official_dfm/`、清洗报告、回归摘要、YAML 标签包含来源路径、测量或定位数据。发布前须独立审阅数据粒度及本机路径。实测脚本会调用客户端打开输入工程，复跑应使用独立工程副本和单独的结果目录，勿指向原件。此次未批量重开工程。

## 4. 分发边界与后续工作

1. **保留现状的本地核对**。见[取样说明](../third_party/README.md)。默认不联网、不覆写。旧版工具直接拉取浮动分支并写原路径，可能混合两代 Doctor。现按完整提交取回到忽略目录 `out/`，写入前核对 Git blob 和 SHA-256，失败缓存无效。首次获取授权不明的工程前仍需作者确认相应权利。
2. **包的范围**。项目 wheel、sdist 和扩展均需携带完整根许可。构建后的检查命令如下，传入同一次本地构建的文件。命令只校验包成员、源码一致性和主许可，不裁定成员本身的法律状态。`_bundled` 包含三个自制案例的 `extracted.json`、工艺预设、面板和 `jlc_spec_2026.json`，内置参数及 IPC 对照见 [工艺表](RULE-TO-JLC-SPEC.md)、[载流核对](IPC2221_CROSSCHECK.md)、[间距表核对](IPC2221B_CLEARANCE_CROSSCHECK.md)。公开来源与数值核对不能代替对引用文本、整表和品牌素材的授权复核。
3. **官方 DFM JS 单独核查**。详见[重建证据和组件通知](../third_party/eext-jlc-order-dfm-checker/README.md)。官方扩展与本项目 `.eext` 无打包依赖。源码快照、Git 历史、独立站点、npm 包及媒体不在三种包的校验范围内。`git clone` 与默认 `git archive` 仍含旧板，严禁把三包通过写成整库已清权。
4. **作者决策**。逐组取得包含具体修订、衍生物、库资源和允许用途的许可，或批准改为库外按需取样、用自绘样板替代。批准后先映射受影响的脚本、CI、文档、UI 预设和 ID，建立有版本的新基线，再单独处置旧副本及既有公开历史。禁止直接替换同名板并沿用旧指标。没有改主协议、模型政策或原始板，没有代表组委会作出判断。
5. **P1 独立建议**。45 个 PCB 路径仅 38 个不同 blob，且有多个同源变体。按设计家族分组、防止答案泄漏，区分合成自检、真实输入及独立验证，单列缺缓存和隔离项。此次不改评分、核心规则或性能基准。

```powershell
python scripts/third_party_samples.py
python scripts/check_distribution.py dist/dfm_agent-0.7.2-py3-none-any.whl dist/dfm_agent-0.7.2.tar.gz extensions/lceda-dfm-guard/dist/lceda-dfm-guard-0.7.2.eext
```

通知范围参考 [MIT 原文](https://opensource.org/license/mit)、[Apache-2.0 第 4 节](https://www.apache.org/licenses/LICENSE-2.0#redistribution)、[GitHub 对未声明许可的说明](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/customizing-your-repository/licensing-a-repository)。

## 5. 本地验收与交接（2026-12-23）

Windows、Python 3.12.10。所有会写输出、补依赖或打开测试工程的步骤均在隔离副本中运行。LCEDA 仅用于命令行格式校验，未操作桌面、重装扩展或发起发布。

| 入口 | 结果与范围 |
|---|---|
| `python -m pytest tests/ -q -rs` | 常规环境 593 通过、2 跳过。隔离补齐 Shapely 2.2.0、混拼样本及各自通知，完整复跑 **595 通过，0 跳过，0 失败**。 |
| 三案例 | 初次普通安装时 `run` 错去安装目录找案例，三条均退出 2。修复后可编辑安装、wheel 安装、无源码空目录三种入口均退出 0。`case1_clearance --apply` 修复 3/3，`case2_mask --apply` 修复 2/3，剩钢网开窗一项转人工，均零致命、零新增回归。`case3_baseline` 零命中。 |
| 包检查 | wheel 66 文件、sdist 136 文件、`.eext` 5 文件，根许可逐字节一致。npm 仅做离线打包预览，已含 LICENSE。相同输入复建 `.eext` 摘要一致；不同换行符的检出副本保留各自原字节，不能共用包摘要。历史 4 文件实机记录不适用于此次 5 文件新包。 |
| 来源与异常 | Lens 单个合成板及许可实际取回成功。另以隔离输入验证路径越界、摘要不符、再次下载、漏许可、许可漂移、夹带板或几何、缺内置案例等情况。未批量下载授权待核材料。 |
| 既有门禁 | 来源证明、文档一致性、链接、自审、30 秒演示、五幕演练、真板 MCP 四步、基准提取均通过。第三方 45 份 PCB 零异常。严格混淆矩阵仅实评 **16** 块（TP=4、TN=12、FP=0、FN=0），另有 **31** 块缺缓存、**4** 块排除。 |

补测仅在临时副本的 `.cowork-temp/real_boards/` 下放置 [SpecGuard-EDA 57289cd 的 Case1](https://github.com/downsslowly/SpecGuard-EDA/tree/57289cd9c722d93c6aa1ad6a5040db2730f0ae57/cases/Case1_Industrial_DualLDO_Board)（`industrial_dualldo`）及 ECO Pilot 36db862 的 `case1-blink-baseline`（`blink_baseline`）。两份均保留固定版本的根 MIT。此项只补混拼验收，未回填混淆矩阵缓存，不证明与历史样本逐字节一致。

**Dot 交接**

按清单复算 185 项与官方 JS 包，存档固定链接、原项目页面日期及许可提示。分别记录默认环境与补齐环境，逐包核对成员、摘要和许可。单独登记原始素材、网页、录屏及历史发行项，等待作者的分组处置决定。尚未核验本地新提交的远端 CI、跨系统构建或新包在 LCEDA 的导入和 GUI 路径。
