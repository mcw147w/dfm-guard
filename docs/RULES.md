# 12 条工艺规则详解

本文逐条说明 dfm-guard 的判据公式、边界值取舍、为什么定成这个严重级、以及工艺依据来源。

**所有阈值都在 `config/jlc_default.yaml`，代码里不写死数值。** 本文的数值是配置文件的默认值（JLC v2026.12，抓取日期 2026-12-08）。

---

## 通用约定

### 单位与坐标

- 所有长度单位 **mm**，精度保留三位小数。
- 坐标原点在**板框左下角**，X 向右、Y 向上。
- 焊盘 `x/y` 是**中心点**，`w/h` 是外形尺寸，`rot` 是绕中心旋转角（度）。

### 严重级

| 严重级 | 内部枚举 | 含义 | 判定标准 |
|---|---|---|---|
| `fatal` | `Severity.MORTAL` | 板厂做不出来，或做出来就是坏板 | 违反的是**物理极限 / 设备能力**，没有商量空间 |
| `cost` | `Severity.COST` | 做得出来，但要加价或良率下降 | 违反的是**经济性边界**，钱能解决 |
| `delay` | `Severity.DELAY` | 需人工确认，拖工期 | 无法自动判定，必须人看 |

严重级可由配置覆盖：

```yaml
severity:
  clearance_pad_pad: fatal
  trace_width: cost
  panel_spacing: delay    # 你家产线宽松，降成「拖延」
```

**改严重级不改阈值，改阈值不改代码。** 这是两条独立的旋钮。

### 边界值取向：等于下限算通过

所有「不小于下限」类规则统一用 `实测 >= 限值 → 通过`（带 `1e-12` 浮点容差）。也就是说 **实测 0.150 mm 对下限 0.150 mm 判 PASS**。

理由：板厂工艺表写的是「最小 0.15 mm」，工程含义是「0.15 可以做」。如果写成严格大于，那么刚好 0.15 的设计会报违例，用户改了反而变成 0.16 浪费空间，而且会认为工具「不专业」。浮点容差是为了避免 `0.15 - 0.15 = -5.5e-17` 这类误报。

`tests/test_rules.py` 里钉死了这些边界：

```python
# 环宽边界：(drill, pad) -> 是否报
(0.30, 0.46, True),    # 环宽 0.08 < 0.13
(0.30, 0.56, False),   # 环宽 0.13 == 下限 -> 通过
(0.30, 0.60, False),   # 环宽 0.15
(0.20, 0.40, True),    # 环宽 0.10
```

### 几何计算精度

规则用的是**精确形状距离**（`geometry_engine.py`），不是轴对齐包围盒（AABB）近似。

| 形状 | 用于 |
|---|---|
| `Rect(cx, cy, w, h, rot)` | 矩形焊盘（含旋转）、丝印框 |
| `Circle(cx, cy, r)` | 圆形焊盘、过孔外径/钻孔 |
| `Capsule(p1, p2, r)` | obround 焊盘、走线段 |
| `Polygon(pts)` | 异形焊盘 |

AABB **只用于候选对剪枝**（网格哈希 + 膨胀），不做判定。原因：AABB 对旋转矩形和圆形会高估间距，导致**漏报**——一个「看起来合规」实际会短路的板子，是最危险的输出。

---

## 1. `clearance_pad_pad` · 焊盘间距

**默认严重级：** `fatal`

### 判据

同层、不同网络的两个焊盘，其**边缘到边缘**的最短距离小于下限即违例。

```
d = shape_distance(pad_a, pad_b)          # 精确形状距离，mm
违例条件：d < 0.15 - 1e-12
跳过条件：
  1. pad_a.net == pad_b.net               # 同网络不算间距
  2. pad_a.layer != pad_b.layer           # 跨层不算（不同层铜本来不接触）
```

- **下限：** `min_pad_to_pad_mm = 0.15`
- **d = 0：** 报文改成「重叠/接触」，语义比「间距 0.000」清楚
- **位置：** 取两焊盘中心的中点
- **报文：** `焊盘 A 与 B 间距 0.130 mm < 工艺下限 0.150 mm（网络 VCC/LED_A，层 top）`

### 为什么是 fatal

外层焊盘间距不足，蚀刻时的侧蚀会让两个盘实际连起来，或者阻焊做不进去导致过锡短路。这是**板厂直接拒单**的第一大原因，不是「加钱能做」。

内层（`layer` 为 `inner1` 等）当前也走同一个 0.15 mm 阈值。真实板厂内层间距能力通常更好（能做 0.10~0.12），这是个**偏保守**的设定——后续应该按层分离阈值，v0.1 没有。

### 实测证据（case1）

```
PAD_R1_1 (VCC, y=5.00, h=0.6) → 占 4.70 ~ 5.30
PAD_R1_2 (LED_A, y=4.27, h=0.6) → 占 3.97 ~ 4.57
间隙 = 4.70 - 4.57 = 0.130 mm < 0.150 mm  → fatal
```

修复：`move_pad PAD_R1_2 dx=0.000 dy=-0.030`（置信度 0.9，移位后需复验是否撞到别的对象）。

### 工艺依据

嘉立创板厂工艺：同层异网焊盘最小间距 0.15 mm（外层）。
来源：<https://www.jlc.com/portal/vtechnology.html>

---

## 2. `via_to_pad` · 过孔到焊盘间距

**默认严重级：** `fatal`

### 判据

过孔**焊环外缘**到异网焊盘边缘的最短距离不足即违例。

```
d = shape_distance(Circle(via.x, via.y, via.pad/2), pad_shape)
违例条件：d < 0.20 - 1e-12
跳过条件：via.net == pad.net
```

- **下限：** `min_via_to_pad_mm = 0.20`
- 注意用的是 `via.pad / 2`（**外径**的一半），不是 `drill / 2`
- 不看层：过孔是通孔，对所有层都成立（当前实现按此处理）

### 为什么是 fatal

钻孔有位置公差（典型 ±0.075 mm）。过孔离异网焊盘太近时，钻偏一点就钻掉了焊盘边缘的铜，形成缺口或短路。这是**加工后才发现**的问题，无法返修，只能报废重做。

阈值 0.20 mm 比焊盘间距 0.15 mm 更大，就是因为钻孔还有额外的位置公差叠加。

### 工艺依据

嘉立创板厂工艺：过孔边缘到异网焊盘边缘最小 0.20 mm。
来源：<https://www.jlc.com/portal/vtechnology.html>

---

## 3. `drill_to_copper` · 孔到铜距离

**默认严重级：** `fatal`

### 判据

钻孔**孔壁**到异网铜（焊盘或走线）的距离不足即违例。

```
drill_shape = Circle(via.x, via.y, via.drill/2)

# 对每个异网焊盘
d_pad = shape_distance(drill_shape, pad_shape)

# 对每条异网走线（折线拆成多段胶囊，取最小值）
d_track = min(shape_distance(drill_shape, cap) for cap in track_shapes(track))

违例条件：min(d_pad, d_track) < 0.20 - 1e-12
```

- **下限：** `min_drill_to_copper_mm = 0.20`
- 用 `drill / 2`（**孔径**一半），与规则 2（用外径）刻意区分
- 走线按折线拆段、每段一个 `Capsule`，取最小距离

### 为什么和规则 2 分开

规则 2 查的是「过孔外环离焊盘」，规则 3 查的是「钻孔离任何异网铜」。

两者约束的是不同的物理过程：

- 规则 2：过孔和焊盘的**间距**，防短路
- 规则 3：钻孔的**层偏**容忍度，防破孔后铜屑搭接

一个过孔的外环可能够远（规则 2 通过），但钻孔离某条内层走线很近（规则 3 违例）。合并成一条会丢失诊断信息。

### 工艺依据

嘉立创板厂工艺：孔壁到异网铜皮最小 0.20 mm。
来源：<https://www.jlc.com/portal/vtechnology.html>

---

## 4. `via_annular_ring` · 过孔环宽

**默认严重级：** `fatal`

### 判据

```
ring = (via.pad - via.drill) / 2           # 单边环宽，mm
违例条件：ring < 0.10
即：ring >= 0.10 → 通过（等于下限算通过）
```

- **下限：** `min_annular_ring_mm = 0.10`
- 报文里同时给出外径和孔径，方便直接算修法：
  `过孔 VIA_1 环宽 0.080 mm < 下限 0.100 mm（外径 0.460 / 孔径 0.300）`

### 修复方式（两条路，报文都给）

```
扩外径：new_pad = drill + 2 * limit = 0.300 + 0.200 = 0.500 mm
缩孔径：new_drill = pad - 2 * limit = 0.460 - 0.200 = 0.260 mm
```

`fixer.py` 默认走「扩外径」（`resize_via`，置信度 1.0），因为它不改电气参数。缩孔径会改变过流能力和阻抗，不能自动做。

### 为什么是 fatal

环宽不足在钻孔偏移或板料热膨胀时会**破环**——孔壁和焊盘铜之间断开，等于这个过孔不存在。多层板的内层连接全靠环，破了就是开路。做出来全废。

0.10 mm 是本项目的默认下限。依据：官方 DFM 扩展 `standards.ts` 对 FR4 ≥2 层只约束过孔孔径 ≥0.15 mm、外径 ≥0.25 mm，**没有固定环宽要求**；官方参考板 380 个过孔全部为 0.305/0.523 mm（环宽 0.109 mm），属官方可制造设计。取 0.10 比官方硬约束（理论环宽 0.05）更稳，又不会对官方板误报。注意这是**单边**环宽，不是总宽。

### 实测证据（case1）

```
VIA_1: pad=0.46, drill=0.30
ring = (0.46 - 0.30) / 2 = 0.080 mm < 0.100 mm  → fatal
修复：外径 0.460 → 0.500 mm
```

### 工艺依据

嘉立创板厂工艺：过孔最小单边环宽 0.13 mm。
来源：<https://www.jlc.com/portal/vtechnology.html>

---

## 5. `soldermask_bridge` · 阻焊桥宽度

**默认严重级：** `fatal`

### 判据

相邻异网焊盘的**阻焊开窗**之间剩余的阻焊宽度不足即违例。

```
mask_shape(pad) = pad 向外扩 MASK_EXPANSION        # 单边 0.05 mm
d = shape_distance(mask_a, mask_b)                  # 两个开窗之间的剩余宽度 = 阻焊桥宽
违例条件：d < 0.10 - 1e-12
跳过条件：pad_a.net == pad_b.net
```

- **下限：** `min_soldermask_bridge_mm = 0.10`
- **开窗补偿：** `soldermask_expansion_mm = 0.05`（单边），**已外置到 YAML**，属 `config.py` 的 `REQUIRED_KEYS`，缺了直接报错
- 实现：`exp = float(cfg.get("soldermask_expansion_mm", self.MASK_EXPANSION))`，其中 `MASK_EXPANSION = 0.05` 只是类常量兜底值
- 算式等价于：`桥宽 = 焊盘间隙 - 2 × soldermask_expansion_mm`

### 为什么是 fatal 而不是 cost

阻焊桥塌了 → 两个焊盘之间没有绿油隔开 → 回流焊时焊锡直接连过去。这是**功能失效**，不是外观问题，也不是「加钱能修」——板子已经废了。

严重级定 fatal 的另一个理由：这块板子**在板厂能通过 DRC**（很多板厂只查焊盘间距不查开窗间距），但实际生产出来是坏的。dfm-guard 的价值就在这里——比板厂的检查更靠前一步。

### 开窗补偿已外置，但仍有两个限制

`soldermask_expansion_mm: 0.05` 现在在 YAML 里（`config.py` 的 `REQUIRED_KEYS` 包含它，缺键直接抛 `ConfigError`），换板厂改配置即可，不用动代码。`rules/soldermask.py::SoldermaskBridge.MASK_EXPANSION = 0.05` 已降级为**兜底值**，仅在配置里读不到时使用。

这个值直接决定阻焊桥的判定口径：

```
桥宽 = 焊盘间隙 - 2 × soldermask_expansion_mm
```

例：焊盘间隙 0.180 mm、补偿 0.05 → 桥宽 = 0.180 − 2×0.05 = **0.080 mm** < 0.100 → 报 fatal。
若补偿改成 0.075 → 桥宽 = 0.180 − 0.15 = **0.030 mm**，报得更狠。

两个仍存在的限制：

1. **只有单一全局值。** 真实板厂对不同封装尺寸、不同阻焊油墨可能用不同补偿（常见 0.05~0.075，也有非均匀补偿）。无法按焊盘尺寸分别设值。
2. **补偿偏小会导致漏报。** 如果板厂实际用 0.075 而配置按 0.05 算，工具算出的桥宽偏大（乐观），可能漏掉真实会连锡的板。**宁可把补偿值设得比板厂标称大一点**，让判定偏严。

### 实测证据

**case1（焊盘间隙 0.13）：**
```
PAD_R1_1 / PAD_R1_2 间隙 = 0.130 mm
桥宽 = 0.130 - 2×0.05 = 0.030 mm < 0.100 mm  → fatal
```

**case2（焊盘间隙 0.18）：**
```
PAD_C1_1 (y=10.00, h=0.5) → 9.75 ~ 10.25
PAD_C1_2 (y=10.68, h=0.5) → 10.43 ~ 10.93
间隙 = 10.43 - 10.25 = 0.180 mm
桥宽 = 0.180 - 0.100 = 0.080 mm < 0.100 mm  → fatal
```

注意 case2 里这两个焊盘的中心距是 0.68 mm，看起来不算近，但开窗之后只剩 0.08 mm 桥——这正是「板厂 DRC 不报但实际连锡」的典型场景。

### 工艺依据

嘉立创板厂工艺：焊盘间阻焊桥最小 0.10 mm（绿油桥）。
来源：<https://www.jlc.com/portal/vtechnology.html>

---

## 6. `board_edge_margin` · 板边安全距离

**默认严重级：** `fatal`

### 判据

铜（焊盘 / 过孔 / 走线）到最近板框边线的距离不足即违例。

```
# 焊盘
d = shape_to_board_edge(pad_shape(pad), board)

# 过孔（用外径，不是孔径）
d = shape_to_board_edge(via_pad_shape(via), board)

# 走线（取所有段的最小值）
d = min(shape_to_board_edge(cap, board) for cap in track_shapes(track))

违例条件：d < 0.30 - 1e-12
```

- **下限：** `min_board_edge_margin_mm = 0.30`
- 三类对象分别检查，报文里区分「焊盘 / 过孔 / 走线」

### 为什么是 fatal

铣板（routing）有刀具半径和位置公差。铜离板边太近时：

1. 铣刀切进去露铜 → 后续电镀/喷锡时边缘氧化，或者测试时短路
2. 板边毛刺导致 V-CUT / 分板时铜屑搭接
3. 过孔离边太近，铣边时把孔壁削掉一半

这三种都是**做出来才发现、无法返修**的问题。

### 非矩形板框是已知限制

`Board.outline` 字段存在但当前**未参与计算**——`board_edges()` 一律按矩形 `(0,0)-(width,height)` 处理。异形板（圆形、L 形、带槽）的板边判定会偏保守（把凹进去的部分当成实的）。

### 工艺依据

嘉立创板厂工艺：铜/孔到板框最小 0.30 mm（铣边公差）。
来源：<https://www.jlc.com/portal/vtechnology.html>

---

## 7. `paste_aperture` · 钢网开窗比

**默认严重级：** `cost`

### 判据

焊盘的钢网开窗面积比（实际开窗面积 / 焊盘面积）落在区间外即违例。

```
ratio = pad.paste_ratio
违例条件：ratio < 0.90 或 ratio > 1.10
跳过条件：
  1. pad.paste == False        # 没有钢网开窗（如通孔元件）
  2. pad.is_smd == False       # 非 SMD
  3. pad.paste_ratio is None   # 数据未提供 —— 跳过，不猜
```

- **区间：** `[paste_aperture_ratio_min, paste_aperture_ratio_max] = [0.90, 1.10]`
- 区间是**闭区间**：正好 0.90 或 1.10 都通过
- 报文区分方向：`过大（锡珠/桥连风险）` / `过小（少锡/虚焊风险）`

### 为什么是 cost

开窗比偏了不会让板子报废，但会：

- **偏大**（>1.10）：锡膏量过多 → 回流时锡珠飞溅、相邻焊盘桥连 → 返修率上升
- **偏小**（<0.90）：锡膏量不足 → 虚焊、少锡 → 功能不稳定

这两个都是**良率问题**，表现为「这批良率只有 92%，要不要全检」——加钱能解决（全检、返修）。

### 为什么必须由数据提供，工具不猜

开窗比的真实值取决于：

- 钢网厚度（0.10 / 0.12 / 0.15 mm）
- 开窗形状（1:1 / 内缩 / 分格）
- 面积比 vs 宽厚比（两个不同的工艺指标）

工具**没有任何办法**从焊盘几何推出实际钢网开窗。所以 `paste_ratio` 缺失时直接跳过，而不是给个默认值 1.0 假装检查过。

**这是容易误解的地方：** `paste_aperture` 不触发 ≠ 开窗比合格。可能只是数据没提供。报告里必须明确这一点。

### 修复转人工的原因

`fixer.py` 对这条返回 `action=manual, confidence=0.0`，`expect` 写「钢网开窗需按实际 stencil 参数调整」。因为正确的开窗比要结合钢网厚度和印刷参数算，硬给一个「调到 1.10」的建议是错的——可能原本 1.35 是对的（大焊盘散热），而 1.10 会少锡。

### 实测证据（case2）

```
PAD_U2_1 (SDA, 0.4×0.6 mm) 显式标注 paste_ratio: 1.35
1.35 > 1.10  → cost（锡珠/桥连风险）
```

几何快照里如果没有 `"paste_ratio": 1.35` 这个字段，这条就不会被检出。

### 工艺依据

SMT 工艺：钢网开窗面积比宜在 0.90～1.10，超出易锡珠 / 少锡。
来源：<https://www.jlcsmt.com/>

---

## 8. `silk_on_pad` · 丝印压焊盘

**默认严重级：** `cost`

### 判据

丝印图元与焊盘**相交**即违例。这是布尔判定，没有标量距离。

```
for silk in silks:
    for sshape in silk_shapes(silk):        # 矩形 或 折线（stroke 线宽）
        for pad in pads:
            if shape_intersects(sshape, pad_shape(pad)):
                → 违例
```

- 无阈值可配（相交就是相交）
- `measured` 和 `limit` 都是 **`null`**
- 报文：`丝印 SILK_BAD 与焊盘 PAD_R5_1 相交（层 top_silk）`

### 为什么是 cost 而不是 fatal

丝印压住焊盘不会让板子做不出来，也不一定坏：

- 丝印是油墨，焊接时会被焊锡推开一部分
- 实际操作中会**上锡不良**（油墨阻碍润湿）或**字符缺失**（被焊盘盖掉）

结果是良率下降 / 外观不良，不是功能报废。定 cost 合理。

### `measured = null` 的影响

下游消费 JSON 时必须处理这个 null：

```python
# 错误写法：会崩或打出 "None"
f"实测 {v['measured']:.3f} mm"

# 正确写法
measured = v['measured']
txt = f"{measured:.3f} mm" if measured is not None else "相交（无标量）"
```

HTML 报告里这条的「实测/限值」列是 `—`。

### 修复

`shift_silk`，`confidence 0.9`。算法是四个方向（左/右/下/上）各算一个最小位移量，取绝对值最小的那个：

```python
options = [
    (px0 - sx1 - margin, 0.0),   # 左移
    (px1 + margin - sx0, 0.0),   # 右移
    (0.0, py0 - sy1 - margin),   # 下移
    (0.0, py1 + margin - sy0),   # 上移
]
dx, dy = min(options, key=lambda t: abs(t[0]) + abs(t[1]))
```

`margin = 0.10` mm。缺陷：只保证「移开」，不保证**移开之后仍然可读**（可能移到别的元件上或移出板框）。所以置信度是 0.9 不是 1.0，报文写「保持可读」是要求人工看一眼。

### 实测证据（case2）

```
SILK_BAD (x=34.7, y=29.9, w=1.6, h=0.25) → 占 34.7~36.3, 29.9~30.15
PAD_R5_1 (x=35.0, y=30.0, w=1.0, h=0.6)  → 占 34.5~35.5, 29.7~30.3
两者重叠  → cost
修复：丝印 y += 0.5 mm
```

### 工艺依据

装配工艺：丝印压住焊盘会导致上锡不良 / 字符缺失。
来源：PCB 装配通用工艺规范（本条为行业通行规则，非某一家板厂专有参数）。

---

## 9. `trace_width` · 走线线宽

**默认严重级：** `cost`

### 判据

```
违例条件：track.width < 0.10
即：width >= 0.10 → 通过
```

- **下限：** `min_trace_width_mm = 0.10`
- 逐条走线检查，不看长度、不看电流
- 配置里还有 `max_trace_width_mm = 6.00`，但**当前没有规则使用它**（见下方说明）

### 为什么是 cost 而不是 fatal

0.10 mm 是嘉立创的**常规工艺下限**。低于它：

- 0.08~0.10 mm：能做，归入「精细线路」，**加价** + 良率下降
- 低于 0.075 mm：多数板厂拒单

所以 0.10 这条线划的是「标准价 / 加价」的分界，不是「能做 / 不能做」的分界。定 cost 准确。

如果你们产线的实际能力是 0.075 mm，把 `min_trace_width_mm` 改成 0.075 即可，不用改代码。

### 不查电气

这条规则**只查板厂能不能做**，不查：

- 阻抗控制（50 Ω 微带线该多宽）
- 压降与热场温升分布

这些需要叠层介电常数与三维热/电磁场仿真，dfm-guard 不做电气仿真。需要校验电源线宽载流查表请使用内置规则 `trace_current`（基于 IPC-2221 经验式，双源对照见 `docs/IPC2221_CROSSCHECK.md`）。

### `max_trace_width_mm` 未使用

配置里有这个键（值 6.00），但没有任何规则读它。理论上应该有一条「走线过宽，蚀刻困难/易短路」的检查。**v0.1 没实现，这是配置与实现不一致的地方。**

### 实测证据（case1）

```
TRK_4 (LED_A, top) 线宽 0.080 mm < 0.100 mm  → cost
修复：widen_trace TRK_4 0.080 → 0.100 mm（置信度 1.0）
```

### 工艺依据

嘉立创板厂工艺：最小线宽 0.10 mm（更细需加价并降低良率）。
来源：<https://www.jlc.com/portal/vtechnology.html>

---

## 10. `panel_spacing` · 拼板间距

**默认严重级：** `cost`

### 判据

```
前置条件：board.is_panel == True           # 不是拼板就直接返回空
spacing = board.unit_spacing               # 单元间距
前置条件：spacing is not None              # 没给数据就返回空
违例条件：spacing < 1.60
```

- **下限：** `min_panel_spacing_mm = 1.60`
- `objects` 固定为 `["BOARD"]`（针对整板，不是具体元件）
- 位置取板中心

### 为什么是 cost

拼板间距不足时铣槽会切到邻近单元，但有两种处理：

1. 改拼板方式（加间距、改邮票孔）→ 需要重排，但能做
2. 板厂按经验强行做 → 良率下降 / 边缘崩裂

两种情况都不至于「绝对做不出来」，所以 cost。

### 需要额外字段，而 CLI 路径不填

这条规则依赖 `board.is_panel` 和 `board.unit_spacing`，这两个字段：

- 在 `extracted.json` 里可以手工写（`extractor.py::from_dict` 支持）
- **`.eprj3` 直读路径不产出**（`from_lceda_payload` 只产出 board/pads/vias/tracks，`is_panel` 恒为 `False`）

所以走 `--project` 时这条**永远不触发**。想用它必须在快照里补字段：

```json
"board": {
  "width": 100.0, "height": 80.0,
  "is_panel": true,
  "unit_spacing": 1.2
}
```

### 「不触发」≠「通过」

`is_panel = false` 时返回空列表——意思是「这条规则不适用于这块板」，不是「拼板间距合格」。报告里不要把它算成通过项。

### 工艺依据

拼板工艺：铣槽拼板单元间距最小 1.60 mm（含铣刀直径与公差）。
来源：<https://www.jlc.com/portal/vtechnology.html>（拼板工艺章节）

---

## 11. `vcut_margin` · V-CUT 余量

**默认严重级：** `cost`

### 判据

两件事，任一违例都报。

**（a）铜/器件到 V-CUT 线的距离**

```
前置条件：board.vcut_enabled == True
clearance = vcut_clearance_mm = 0.50

for (orient, pos) in board.vcut_lines:
    若 orient == "h": 线为 (0, pos) → (width, pos)
    若 orient == "o": 线为 (pos, 0) → (pos, height)

    for pad in pads:
        d = shape_to_segment(pad_shape(pad), line_start, line_end)
        违例条件：d < 0.50
```

**（b）连接筋（tab）宽度**

```
for idx, tw in enumerate(board.vcut_tab_widths):
    违例条件：tw < vcut_min_tab_mm = 3.00
```

- **下限 1：** `vcut_clearance_mm = 0.50`（到切割线的距离）
- **下限 2：** `vcut_min_tab_mm = 3.00`（连接筋宽度）
- 前置：`board.vcut_enabled == True`，否则整条规则返回空

### 为什么是 cost

V-CUT 是**部分切割**（留下 1/3 板厚），余量不足的后果：

- 器件离切割线太近 → 分板应力/刀具切伤元件 → 局部不良
- 连接筋太窄 → 过波峰焊时断裂 → 掉板 → 停线

两个都是良率/工艺问题，改一下拼板设计或改成分板方式（邮票孔）能解决。定 cost。

虽然「掉板停线」听起来很严重，但它发生在**生产阶段且可恢复**，不像焊盘间距那样整批报废。严重级按「后果能否用钱和时间挽回」划分，这条能挽回。

### 需要额外字段（同规则 10）

依赖 `board.vcut_enabled` / `vcut_lines` / `vcut_tab_widths`，`.eprj3` 直读路径不填。手工快照样例：

```json
"board": {
  "width": 50.0, "height": 40.0,
  "vcut_enabled": true,
  "vcut_lines": [["h", 30.0]],
  "vcut_tab_widths": [1.5, 3.5]
}
```

`vcut_lines` 格式：`[[朝向, 位置], ...]`，朝向 `"h"` 为水平线（固定 y），`"o"` 为垂直线（固定 x）。

### 报文示例

```
焊盘 PAD_X 距 V-CUT#1(h@30.00) 仅 0.350 mm < 下限 0.500 mm
V-CUT 第 1 处连接筋 1.500 mm < 下限 3.000 mm
```

### 工艺依据

V-CUT 工艺：连接筋最小 3.00 mm；器件/铜到 V-CUT 线最小 0.50 mm。
来源：<https://www.jlc.com/portal/vtechnology.html>（V-CUT 工艺章节）

---

## 汇总表

| # | ID | 默认级 | 判据 | 阈值键 | 自动修复 |
|---|---|---|---|---|---|
| 1 | `clearance_pad_pad` | fatal | 同层异网焊盘边缘距离 | `min_pad_to_pad_mm: 0.15` | `move_pad`（0.9） |
| 2 | `via_to_pad` | fatal | 过孔外环到异网焊盘 | `min_via_to_pad_mm: 0.20` | `move_component`（0.85） |
| 3 | `drill_to_copper` | fatal | 孔壁到异网铜 | `min_drill_to_copper_mm: 0.20` | `move_component`（0.85） |
| 4 | `via_annular_ring` | fatal | (外径−孔径)/2 | `min_annular_ring_mm: 0.13` | `resize_via`（1.0） |
| 5 | `soldermask_bridge` | fatal | 两开窗间剩余宽度 | `min_soldermask_bridge_mm: 0.10`（开窗口径由 `soldermask_expansion_mm: 0.05` 决定） | `move_pad`（0.9） |
| 6 | `board_edge_margin` | fatal | 铜到板框 | `min_board_edge_margin_mm: 0.30` | `move_pad` / `move_component`（0.8） |
| 7 | `paste_aperture` | cost | 开窗比 ∈ [0.90, 1.10] | `paste_aperture_ratio_min/max` | **manual**（0.0） |
| 8 | `silk_on_pad` | cost | 丝印与焊盘相交 | （无，布尔） | `shift_silk`（0.9） |
| 9 | `trace_width` | cost | 线宽 | `min_trace_width_mm: 0.10` | `widen_trace`（1.0） |
| 10 | `panel_spacing` | cost | 拼板单元间距 | `min_panel_spacing_mm: 1.60` | `increase_panel_spacing`（1.0） |
| 11 | `vcut_margin` | cost | 到 V-CUT 线 / 连接筋 | `vcut_clearance_mm: 0.50` / `vcut_min_tab_mm: 3.00` | **manual**（0.0） |

**置信度含义：**

| confidence | 含义 | Agent 该怎么汇报 |
|---|---|---|
| `1.0` | 参数确定，改完必然合规 | 「已自动修复」 |
| `0.85 ~ 0.9` | 参数正确但可能引入新冲突 | 「建议这样改，**改完要复验**」 |
| `0.0` | 无法自动修 | 「需要人工处理，原因：<expect>」 |

---

## 配置与实现的两处不一致（已知问题）

诚实记录，供后续修正：

1. **`max_trace_width_mm` 无人使用。** 配置里有 `6.00`，没有规则读它，属于预留但未实现的键。要么补一条「走线过宽，蚀刻困难/易短路」的检查，要么把这个键删掉。
2. **内层间距用外层阈值。** `clearance_pad_pad` 对所有层用同一个 0.15 mm，内层实际能力更好（0.10~0.12），当前偏保守（会多报）。

> 已修复：`soldermask_expansion_mm` 已外置到 YAML（原为 `soldermask.py` 里的类常量 `MASK_EXPANSION`），并加入 `config.py` 的 `REQUIRED_KEYS` 防止配置漂移静默跳过。

---

## `measured` / `limit` 为 `null` 的情况

**布尔相交判定类规则没有可比度量值，因此 `measured` 和 `limit` 都是 `null`。**

当前明确属于这种情况的规则：

| 规则 | `measured` | `limit` | 原因 |
|---|---|---|---|
| `silk_on_pad` | `null` | `null` | 判据是「丝印与焊盘是否相交」，只有布尔结论，没有标量距离 |

**下游消费 `violations.json` 时必须做 `None` 判断：**

```python
# 错误：TypeError 或打出 "None"
f"实测 {v['measured']:.3f} mm"

# 正确
m = v["measured"]
txt = f"{m:.3f} mm" if m is not None else "相交（无标量）"
```

同时注意区分：`paste_aperture` **有**标量（`measured` = 实际开窗比，如 `1.35`），只是它的修复动作转人工（`action = "manual"`）。别把「有值但转人工」和「无值」两种情况混为一谈。

规则设计上，凡是「相交 / 覆盖 / 包含 / 重叠」这类几何关系判定，都只可能给布尔结论。将来新增这类规则时同样适用本约定。

---

## 依据来源汇总

| 类别 | 来源 URL | 抓取日期 |
|---|---|---|
| 板厂工艺参数（规则 1~6、9~11） | <https://www.jlc.com/portal/vtechnology.html> | 2026-12-08 |
| SMT 工艺能力（规则 7） | <https://www.jlcsmt.com/> | 2026-12-08 |
| 装配工艺（规则 8） | 行业通用规范（丝印不压焊盘） | — |

配置文件头部记录了 `source_url` 与抓取日期，扫描报告页脚也会带出来。板厂工艺会更新，建议每季度核对一次。

> 数值为「默认保守值」。量产前请以板厂最新工艺文件为准。

---

## 14. `trace_current`（线宽载流查表 · IPC-2221）

- **定位**：物理查表规则（非热场仿真）。仅对配置 `net_currents` 中显式声明电流的网络生效；未声明网络保持**静默（不报不猜）**。
- **公式**：IPC-2221 公开图表经验拟合式 $I = k \cdot \Delta T^{0.44} \cdot A^{0.725}$（外层 $k=0.048$，内层 $k=0.024$，1 oz 铜厚按 $1.37\ \text{mil}$），双源公开计算器逐点核验见 `docs/IPC2221_CROSSCHECK.md`。
- 外层按 `current_copper_oz` 计算。声明电流的内层走线需另给 `current_inner_copper_oz`。缺少内层铜厚时，该段标记 `delay` 待确认，保留实测宽度，不生成目标宽度或自动加宽建议。同网外层仍正常计算。
- 实测线宽不足需求值的 50% 判 `fatal`，其余不足判 `cost`。

## 15. `creepage_clearance`（电压差间距查表 · IPC-2221B 或用户配置）

声明 `net_voltages` 后，默认按 [IPC-2221B Table 6-1](IPC2221B_CLEARANCE_CROSSCHECK.md) 核对异网铜间距。外层默认 B4，可选 B1 或 B2。内层按 B1 查表。

配置 `voltage_clearance_tiers` 后仅应用匹配的自定义压差档位。`voltage_clearance_pairs` 的优先级最高，例如 `{"HV|GND": 0.6}` 可直接指定 0.6 mm 间距，无需再声明两个网络的电压。将 `voltage_clearance_standard` 设为 `user` 可关闭内置表。未声明电压且未指定间距的网络对保持静默。
