# DFM Guard 第三方来源与使用边界

2026-12-23 核对。此目录保存的是评测输入、上游参考实现和历史结果。**暂停打包完整语料、仓库快照和未清权的派生展示材料。** 原件保留供本地核查。根 [MITNC-1.0](../LICENSE) 仅就项目有权许可的部分授权，各上游通知独立保留。下表的 MIT、Apache-2.0 均指相应修订的仓库许可，不能据此认定板图、图库、商标或外部项目一并获授权。

逐文件记录见 [SOURCES.tsv](SOURCES.tsv)，包含本地相对路径、上游仓库/完整提交/原路径、Git blob 和原始字节 SHA-256。详见 [权利链、派生数据和处置建议](../docs/P0-THIRD-PARTY-AUDIT.md)。

| 本地副本 | 固定来源与原始通知 | 已核实的范围和仍需处理的内容 |
|---|---|---|
| `aidileide/`，55 文件 | [eprj3-eco-pilot · 36db862](https://github.com/aidileide/eprj3-eco-pilot/tree/36db862bd16e7209501471d4823859fefd7dd037/examples) · [MIT，2026 aidileide](aidileide/LICENSE) | 7 组工程逐组核查。地奇星、官方示例、徽章、呼吸灯和 Blink 暂缓。KiCad 迁移例另存 [Apache-2.0](aidileide/LICENSE.kicad)，其库素材仍待核实。 |
| `eprj3-doctor/`，74 文件 | [eprj3-doctor · a3b3945](https://github.com/naixi000777/eprj3-doctor/tree/a3b3945dcd7363cc92448234aa00868610990c97/tests/fixtures) · [MIT，2026 eprj3-doctor contributors](eprj3-doctor/LICENSE) | 保留上游脚本、测试说明等贡献的通知。旧工程来自无独立许可证的官方格式示例。后续版本换了样板，禁止用其新 NOTICE 补旧板。 |
| `7vLLL/real-case/`，16 文件 | [eprj3diff · e0957e1](https://github.com/7vLLL/eprj3diff/tree/e0957e1d8b5f696def736bba9590f8bab1f1b0b5/examples/real-case) · [MIT，2026 eprj3diff contributors](7vLLL/LICENSE) | 作者记录了 v1/v2 的创建过程。工程内实际元件、图框和库资源另核。 |
| `whycantiusemyname/`，25 份 `.epcb2` | [eprj3-lens · 95e388e](https://github.com/whycantiusemyname/eprj3-lens/tree/95e388e37e5873736ee1fa6f10b605b340d85f24/benchmarks) · [MIT，2026 eprj3-lens Contributors](whycantiusemyname/LICENSE) | 4 个合成基板、21 个变体文件，用于自检。已有公开答案，独立盲测请另建集合。 |
| `whycan/` 的 5 个 JSON 和本层 `boards_manifest.json`、`ground_truth.json`、`real_ground_truth.json` | 同一 [Lens benchmarks](https://github.com/whycantiusemyname/eprj3-lens/tree/95e388e37e5873736ee1fa6f10b605b340d85f24/benchmarks) 与 [MIT 通知](whycantiusemyname/LICENSE) | 8 个路径、5 个独立文件。清单中的 5 个 OSHWHub 项目有各自声明，原工程包未随清单入库。真板衍生答案单独复核。 |
| [原 Lens 基准说明](whycantiusemyname/README.bench.md) | [原始文档 · ebc8277](https://github.com/whycantiusemyname/eprj3-lens/blob/ebc8277513525728c5aee757ead762f8c3fa454f/benchmarks/README.md) · [MIT 通知](whycantiusemyname/LICENSE) | 原目录首页完整留存。内部相对链接、模型示例和命令属于上游环境，不代表本项目访问政策。 |
| `evaluable_cases.json`、`tp_good_raw.json` | 前者引用 Lens 评分键，后者与 Doctor 旧样板共享 25 个焊盘 ID | 历史派生数据，生成记录不完整，不作为独立真值。后者含可重建几何。 |
| [eext-jlc-order-dfm-checker](eext-jlc-order-dfm-checker/README.md) | [EasyEDA · a384a0f](https://github.com/easyeda/eext-jlc-order-dfm-checker/tree/a384a0f42dcd9a2305ca348106b9cf03fba3ae67) · [Apache-2.0](eext-jlc-order-dfm-checker/LICENSE) · [内嵌组件通知](eext-jlc-order-dfm-checker/licenses/) | 官方规则扩展的本地构建，仅供复核。与本项目发行的 `.eext` 分开。复制此 JS 时保留说明、许可、通知和包尾注释。 |

## 复核与按需取得

在仓库根目录执行。前两条沿用原脚本名，默认离线、只读，缺失或内容不一致会报错退出。第三条覆盖全部 185 个来源路径和官方 JS 包的独立校验清单。

```powershell
python scripts/fetch_boards.py
python scripts/fetch_third_party.py
python scripts/third_party_samples.py
```

已确认有权在本地使用时，可按清单选择单个文件或工程子目录。以下示例只取一份合成板及其通知。

```powershell
python scripts/fetch_boards.py --fetch-authorized whycantiusemyname/holdout_2l_mcu.epcb2
```

Doctor 用 `fetch_third_party.py` 的同名选项。下载锁定提交，在新建的 `out/samples-*/` 内保存逐件校验过的文件，不跟随上游分支，不合并到 `third_party/`。失败时不使用部分缓存。选项不授予权利，禁止据此发布缓存或运行外来脚本。需要使用旧路径的回归应在**独立副本**中还原指定版本，避免在工作树内试换样本。
