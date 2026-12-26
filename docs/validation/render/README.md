# C 板原生阴阳拼实测

2026-12-26，在嘉立创 EDA 专业版 `4.1.140.8cc86230` 离线环境中，对固定的双层电源板生成三份独立工程副本。每份工程只改动 `PCB1.epcb2` 的一条 `PANELIZE` 记录。每份原始与生成文件均为 884 行。原 PCB 的 SHA-256 为 `7e287a5a0f6f369947f80c184c79354510f2ae82f46316ca49a19828fdc5213e`。

| 方案 | 板位 | 外框 mm | CAM 中各单元的顶层焊盘闪绘数 | 18 项检查 |
| --- | --- | --- | --- | --- |
| 同向对照 | 2 列 × 3 行 | 84.168 × 95.344 | 每个单元 44 | 5 符合、13 待核 |
| 竖轴翻面 | 2 列 × 3 行 | 84.168 × 95.344 | 每行依次 44、14，底层顺序相反 | 4 符合、13 待核、1 不适用 |
| 横轴翻面 | 3 列 × 4 行 | 121.252 × 123.792 | 自上而下按行 14、44、14、44，底层顺序相反 | 4 符合、13 待核、1 不适用 |

`lceda-pro format validate` 对三个方案给出的前后结果相同，均为 0 错误、0 警告、1 条 `REF_UNVERIFIABLE` 信息。翻面方案的原生光点中心距外框 3.9 mm。CAM 测得的顶底层铜图形镜像对称差面积分别约 0.000003466 mm² 和 0 mm²，数值取决于导出精度与图形解析方法。原生光点和定位孔的镜像配对坐标误差在记录精度内均为零。

**仍须复核钢网。** GTP、GBP 中可见光点闪绘，制板前应与贴片厂确认相关开口是否需要去除。几何图形能对齐，不能据此断定某张钢网可以共用。这里也没有覆盖元件碰撞、热工艺、实际电测、六拼正式报价或实物验收。

[机器可读证据](cam-evidence.json)保留三组 PCB、编辑器画布、2D 预览及 CAM ZIP 的 SHA-256 和分单元统计。图像为编辑器原图，未经改绘。当前展示的六张图逐份匹配这份清单。截图与复核工作由工具完成，未取得第三方人工签收。

## 竖轴翻面六拼

同一行左侧正面、右侧反面。交替位置可直接对照走线方向和丝印。演示客户端用新生成的 PCB 哈希匹配已归档的画布，不需要把原始 CAM 文件公开。

[编辑画布原图](c100-canvas.png) · [2D 预览原图](c100-preview.png)

![六拼编辑画布](c100-canvas.png)

## 横轴翻面十二拼

上限改到 130 mm 后，保留原单板朝向，3 列 × 4 行。按行交替翻面。

[编辑画布原图](c130-canvas.png) · [2D 预览原图](c130-preview.png)

![十二拼编辑画布](c130-canvas.png)

## 同向六拼对照

[编辑画布原图](canvas.png) · [2D 预览原图](preview.png)

## 复现

1. 在[固定工程版本](https://github.com/downsslowly/SpecGuard-EDA/tree/29d50728555ffae131528e47f31fc060efbf5d3a/cases/Case1_Industrial_DualLDO_Board)获取完整目录，保留许可。原板 37.084 × 28.448 mm。安装本分支和官方 CLI。
2. 在工程目录运行下列命令，输出目录选在原工程之外。保留 `generated_validation` 的前后明细。

```bash
python -m dfm_agent panelize --project Case1_Industrial_DualLDO_Board.eprj3 --panel-w 100 --panel-h 100 --rail 5 --qty 30 --yin-yang --generate ../c100 --all-objects --json
python -m dfm_agent panelize --project Case1_Industrial_DualLDO_Board.eprj3 --panel-w 130 --panel-h 130 --rail 5 --qty 30 --yin-yang --generate ../c130 --all-objects --json
python -m dfm_agent panelize --project Case1_Industrial_DualLDO_Board.eprj3 --panel-w 100 --panel-h 100 --rail 5 --qty 30 --generate ../same --all-objects --json
```

3. 打开各副本的 PCB1，分开查看编辑画布和 2D 预览。该安装版本的 `eda.dmt_EditorControl` 提供 `openDocument`、`waitForDocumentReady`、`zoomToAllPrimitives`、`openPcb2DPreview` 和 `getCurrentRenderedAreaImage`。截图接口标为 beta。窗口大小、缩放与版本会影响重拍的图像哈希。
4. 核对分层导出的 CAM。将顶底铜图形按相应轴反射后比较，检查钻孔、光点、板框、焊盘方向，并请板厂确认贴片工艺。[完整检查项与命令](../../PANEL-GUIDE.md)。

样板来自 SpecGuard-EDA，固定版本 `29d50728555ffae131528e47f31fc060efbf5d3a`，Copyright (c) 2026 Xuanwei Dong (SpecGuard-EDA Contributors)。[原 MIT 许可](SpecGuard-MIT.txt)。公开开发样例未计入独立盲测。
