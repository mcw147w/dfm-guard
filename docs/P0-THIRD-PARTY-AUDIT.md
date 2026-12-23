# P0 第三方语料来源核验（初步证据，2026-12-23）

状态：上游来源与固定版本的内容匹配已核验；授权范围、原始权利人及通知文件的补齐仍待审核。本文件不是法律结论，不修改根 LICENSE、第三方文件或工程。

## 核验结果

以 DFM Guard main 0d919e3（第三方文件最早入库 81e7803，2026-12-10 19:22 +08:00）为本地基线。使用 git ls-tree -r 读取 Git blob 对象 SHA，与 GitHub REST Git Trees 的完整非截断上游树逐文件比对。本表的匹配是“相同 Git blob 在固定上游树出现”，不等同于原始作者身份或再分发授权已确认。

| 本地目录 | 上游仓库与匹配修订 | 匹配数 | 上游根许可及证据 |
|---|---|---:|---|
| third_party/aidileide | [aidileide/eprj3-eco-pilot @ 36db862](https://github.com/aidileide/eprj3-eco-pilot/tree/36db862bd16e7209501471d4823859fefd7dd037) | 55/55 | [MIT LICENSE](https://github.com/aidileide/eprj3-eco-pilot/blob/36db862bd16e7209501471d4823859fefd7dd037/LICENSE) |
| third_party/eprj3-doctor | [naixi000777/eprj3-doctor @ a3b3945](https://github.com/naixi000777/eprj3-doctor/tree/a3b3945dcd7363cc92448234aa00868610990c97)（2026-12-04，早于入库日） | 74/74 | [MIT LICENSE](https://github.com/naixi000777/eprj3-doctor/blob/a3b3945dcd7363cc92448234aa00868610990c97/LICENSE) |
| third_party/7vLLL | [7vLLL/eprj3diff @ e0957e1](https://github.com/7vLLL/eprj3diff/tree/e0957e1d8b5f696def736bba9590f8bab1f1b0b5) | 16/16 | [MIT LICENSE](https://github.com/7vLLL/eprj3diff/blob/e0957e1d8b5f696def736bba9590f8bab1f1b0b5/LICENSE) |
| third_party/whycantiusemyname | [whycantiusemyname/eprj3-lens @ 95e388e](https://github.com/whycantiusemyname/eprj3-lens/tree/95e388e37e5873736ee1fa6f10b605b340d85f24) | 25/25 | [MIT LICENSE](https://github.com/whycantiusemyname/eprj3-lens/blob/95e388e37e5873736ee1fa6f10b605b340d85f24/LICENSE) |
| 合计 | 4 个来源，固定版本 | 170/170 | 四个固定版本根目录有 MIT 原文 |

特别注意：eprj3-doctor 当前主分支 f46f51d 仅 1/74 匹配（匹配的是空文件，不能据此确定来源）。追溯到入库前 2026-12-04 的 a3b3945 后 74/74 匹配；当前上游新增的多个测试夹具 NOTICE 不应盲目复制到旧版本，但可用于追查原始权利人和权利链。其它三个匹配提交是检查时可见的当前版本，并不声称它们就是当初下载的提交。

## 仍需核验 / 交给作者与 Codex

- [ ] 检查原始样板的独立设计来源，尤其是 RA6E2 等由上游再引用的板、库素材及第三方数据，不能假定仓库根 MIT 覆盖所有内容；读取外部原始项目许可/上游 NOTICE 并对照具体样本。
- [ ] 复核 eprj3-doctor 后续 NOTICE 是否追溯适用于旧夹具，检查对应源材料许可，区分软件和数据。
- [ ] 逐一检查另外两个目录（whycan 样板清单、eext-jlc-order-dfm-checker）及仓库内引用的其它外部数据。
- [ ] 在授权范围确认后保留上游版权/许可原文（MIT 通知应随适用复制件保存），纠正 third_party/README.md 的错位内容；原 eprj3-lens-bench 文档应保留归属，不覆盖源许可。
- [ ] 对未明确许可的样本由作者选择获得许可、替换或不分发；若需要改测试或构建依赖，交 Codex 设计并验证，不直接删样本或重写历史。
- [ ] 主项目 MITNC-1.0 是否符合赛事开源要求，询问官方；不因为第三方根 MIT 而改变主项目许可。

复验方法：git ls-tree -r main third_party/<目录>；GitHub API /repos/<owner>/<repo>/git/trees/<固定提交>?recursive=1；对照 type=blob 的 SHA；检查 tree.truncated=false，再打开固定提交 LICENSE。MIT 匹配是有利的来源证据，尚不是 P0-3 完成证明。
