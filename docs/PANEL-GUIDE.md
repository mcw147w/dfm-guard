# 阴阳拼板与 18 项工艺复核

本页对应 `main` 分支上晚于 `v0.8.0-rc.1` 的实现。安装该分支的源码后执行。下列输入是第一方公开样例。

## 从 30 片到 31 片

```bash
python -m dfm_agent panelize --geometry cases/case1_clearance/extracted.json --panel-w 100 --panel-h 100 --rail 5 --yin-yang --qty 30 --html out/yy.html --pack-zip out/yy.zip --json
python -m dfm_agent panelize --geometry cases/case1_clearance/extracted.json --panel-w 100 --panel-h 100 --rail 5 --yin-yang --qty 31 --json
```

40 × 30 mm 的单板在 100 × 100 mm 上限内排出 90 × 100 mm 的整拼。每张 3 对、共 6 片。30 片需 5 张，31 片需 6 张，后者多出 5 片。`quantity` 只计算整拼供料，未计损耗、最低起订数和板厂价格档。

引擎比较同向与整体转 90° 的矩形阵列，每种朝向分别沿水平轴和垂直轴试排。只允许翻转方向的行数或列数为偶数，优先选择符合 V 割尺寸范围的方案，再比较成对产出、面积及朝向。没有可用配对时返回不可行，不把奇数末片计入。几何可行的结果仍可带制造风险，须另看 `dfm_check`。

- `slots` 的 `index` 与 `mate` 从 1 开始，互相指向。`TOP` 与 `BOTTOM` 数量相等。`row` 与 `col` 从 0 开始。
- 坐标单位为 mm，以单板和整拼各自的左下角为原点，Y 轴向上。`transform=[a,b,tx,c,d,ty]` 表示 `X=a*x+b*y+tx`、`Y=c*x+d*y+ty`。镜像轴穿过整拼中心，配对点翻转后重合。
- HTML 显示轴线、方向标记和复核表。ZIP 中的 `manifest.json` 保存板位、配对、输入声明和余量。DXF、GKO、DRL 用于机械规划，缺少完整铜层、阻焊、钢网和贴装层。共用钢网需再核器件干涉、内层映射、回流条件和厂家工艺。费用是带假设的估算。
- 适用范围为矩形刚性 PCB 的规则排布。原生工程支持固定朝向的双层矩形规则阵列。已在公开 C 板上验证逐列翻面六拼、逐行翻面十二拼和同向对照，见[编辑器与 CAM 证据](validation/render/README.md)。异形外轮廓自动避让、FPC 连桥、多层内层映射及完整生产签核不在本次范围内。

## 如何读懂同向拼板的备选方案

普通拼板按行尝试 0° 和 90° 两种朝向，可用更多板位的方案可能有不同列宽。V 割要求各行列线对齐，板间距为零。列线错开时报告保留几何排布，标出刀路风险，图纸不画贯通刀路。候选全部有风险时不标推荐，`--auto-safe` 会停止机械文件和工程导出。可考虑改用同向阵列或预留邮票孔间距。

板位搜索上限为每张 100,000 片。需求数量按整张向上取整。尺寸和面积料费只用于比较，是否能享受特价还要核对厂家计价条件。

## 给检查器补充实测条件

命令行从 `--panel-facts facts.json` 读取对象。MCP 的 `panelize_solve` 与 `panelize_yin_yang` 接受同名含义的 `panel_facts` 对象与布尔值 `strict_panel`。未知条件请省略，所有长度使用 mm。下面只是故意制造冲突的示例，勿作为真实板数据。

```json
{
  "vcut_eligible": true,
  "copper_to_cut_mm": 0.39,
  "component_edge_mm": 5.0,
  "wave_solder": true
}
```

```bash
python -m dfm_agent panelize --geometry cases/case1_clearance/extracted.json --panel-w 100 --panel-h 100 --yin-yang --panel-facts facts.json --json
python -m dfm_agent panelize --geometry cases/case1_clearance/extracted.json --panel-w 100 --panel-h 100 --yin-yang --panel-facts facts.json --strict-panel --pack-zip out/blocked.zip
```

第一次预览中 P06 与 P15 显示冲突。第二次在导出前返回 1。用新的输出路径测试，便于与历史文件区分。缺少事实、存在建议或冲突时，严格模式拒绝导出。参数错误返回 2。结构化结果在 `dfm_check.guide`，每项均有编号、状态和判定说明。`declared` 保留外部提供的值。`pass` 仅表示此次输入满足该项检查。`review`、`advice`、`na` 分别为待核、建议和不适用，均不计入通过。

## 让 AI 导出与预览一致的文件

最省事的方式是在 `panelize_solve` 或 `panelize_yin_yang` 请求中直接给出 `pack_zip_out`。分两次操作时，请把同一份板件、尺寸上限、工艺参数和实测条件传给 `panelize_export_fab_package`。特别注意单板预览默认上限为 250 × 250 mm，独立导出默认 200 × 200 mm，建议始终显式填写。

下例为独立导出的 MCP 参数。铜到切割线只有 0.2 mm，严格模式应返回 `isError: true`，不会新建或覆盖 ZIP。

```json
{
  "mode": "yinyang",
  "geometry_path": "cases/case1_clearance/extracted.json",
  "panel_w": 100, "panel_h": 100, "rail": 5, "cut": "vcut", "qty": 31,
  "panel_facts": {"copper_to_cut_mm": 0.2},
  "strict_panel": true,
  "zip_out": "out/review-only.zip"
}
```

单板与阴阳拼导出都返回 `dfm_check`。解压后看 `FAB_README.txt` 的待核明细，或读 `manifest.json` 中的 `dfm_check`（单板）和 `result.dfm_check`（阴阳拼）。只给宽高时没有源板几何检查。多板混拼暂不支持这套逐项复核，传入 `strict_panel: true` 或 `panel_facts` 会停止操作。请勿把 ZIP 生成成功当作生产签核。

## 18 项怎样核对

编号沿用[嘉立创拼板指南](https://www.jlc.com/portal/server_guide_4069.html)。分板间隙、板厚与光点距边另参考 [V 割工艺说明](https://www.jlc.com/portal/q7i50227.html)。正反翻面参考[阴阳拼版教程](https://www.jlc.com/portal/server_guide_51482.html)。下表是本项目的判断方法，不能代表厂商签收。

| 编号 | 关注点 | 判断依据或需要补充的字段 |
| --- | --- | --- |
| P01 | 小板装夹 | 短边不足 30 mm 时检查是否已经拼板 |
| P02 | 分板方式 | `vcut_eligible` 声明能否连续 V 割，能割时建议优先考虑 |
| P03 | 机台与刀路 | 以落位后的外框核对两边 70–475 mm、板厚至少 0.6 mm、行列贯通。仍需核实实际刀路 |
| P04 | 金手指 | `bevel`、`bevel_outward`、`bevel_clear_of_rails`、`bevel_length_mm`。50–330 mm 为常规范围，超长需确认工厂 |
| P05 | 间距 | V 割按零间隙，邮票孔常用 1.6 或 2 mm |
| P06 | 铜与分板线 | `copper_to_cut_mm` 按 V 割中心线或邮票孔边实测，下限分别为 0.4、0.2。已解析图元有冲突时不能用声明覆盖，纯板框不能证明全部铺铜安全 |
| P07 | 孔槽安全距离 | `has_holes_or_slots`、`hole_to_cut_mm`，建议至少 1 mm |
| P08 | 方向 | 比较实际朝向。阴阳拼或 `orientation_exception` 作为例外 |
| P09 | 翘曲风险 | 常规建议在 150 × 200 mm 内，另核板厚、器件重量 |
| P10 | 外框 | `frame_closed` 确认实际机械层闭合 |
| P11 | USB | `usb_overhang`、`usb_clear` 确认接口外伸后有足够空间 |
| P12 | 工艺边、定位孔和光点 | 最小 3 mm，常用 5 mm。`tooling_count`、`tooling_diameter_mm`、`holes_unplated` 核对 4 个 Ø2 无铜孔。`top_marks`、`bottom_marks` 各 2–4 个。`mark_diameter_mm`、`mark_opening_mm`、`mark_edge_mm` 分别核对 Ø1、Ø2、中心到边至少 3.85 |
| P13 | 异形板 | `irregular` 为真时核对双侧工艺边 |
| P14 | 板边元件 | `component_edge_mm` 小于 3 时检查工艺边 |
| P15 | 波峰焊 | `wave_solder` 为真时元件边距必须大于 5，恰好 5 仍冲突 |
| P16 | 特殊连接器 | `special_connector`、`connector_rail_ok` 核实是否需加宽 |
| P17 | 装配干涉 | `interference`、`support_rail_ok` 核对可拆辅助边和避让 |
| P18 | 大面积开口 | `large_opening`、`opening_bridged` 核对临时支撑与拆除 |

## 原生工程副本

同向阵列执行 `--project <源工程> --generate <新目录>`，默认只显示外框，`--all-objects` 可显示全部对象。阴阳拼写回须同时指定 `--yin-yang --generate <新目录> --all-objects` 和源工程。普通预览可以整板旋转，写回使用原板朝向。

- 求解器仅对双层、单 PCB、规则阵列启用原生翻面。竖轴方案翻偶数列，横轴方案翻偶数行，对应方向的板位数须为偶数。先核实工艺边与板边，写入副本，再检查 `generated_validation`。预览成功不保证可写回。
- MCP 的 `panelize_generate_project` 接受 `yin_yang: true`、`all_objects: true`。本地 HTTP 桥在明确行列数时用 `mirror_axis` 指定 `vertical` 或 `horizontal`，另传 `all_objects: true`。两处采用的参数名不同。
- `--strict-panel` 在工艺信息不完整时停止导出。演示中的 C 板生成使用普通检查，以便保留待核项并验证副本。默认检查通过的副本仍需核对钢网、干涉和制造要求。

自动化检查见 [test_panel_guide.py](../tests/test_panel_guide.py)。配对测试跨两条轴、两种朝向、V 割和邮票孔验证 144 个布局，逐位核对坐标与反向索引。
