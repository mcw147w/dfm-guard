# 技术设计

本文说明 dfm-guard 的数据模型、规则接口、两级提取兜底、修复置信度、稳定性约定，以及为什么这样选。

对应的实现文件在 `src/dfm_agent/`。

---

## 1. 设计目标与约束

### 1.1 要解决的问题

在用户点「下单」之前，判断一块 PCB 会不会被板厂拒单 / 加价 / 拖延，并给出可执行的修复参数。

### 1.2 硬约束

| 约束 | 来源 | 对设计的影响 |
|---|---|---|
| 必须在没有嘉立创EDA客户端的机器上能跑 | CI、演示、评审环境 | 必须有离线路经，且离线路径不是「阉割版」 |
| 结论必须可复现 | 用户信任、回归测试 | 同输入两次扫描结果字节级一致 |
| 阈值不能写死在代码里 | 换板厂、换产线 | 全部外置 YAML，加载时硬校验 |
| 不能用 AABB 近似做最终判定 | 漏报比误报严重得多 | 写精确几何引擎 |
| 单条规则崩了不能拖垮整次扫描 | 鲁棒性 | 规则级 try/except 隔离 |
| 报告必须离线可看 | 评审、发给同事 | 单文件 HTML，零外部资源 |

### 1.3 非目标

- **不做电气仿真（阻抗场、压降、温升分布、信号完整性）**——这需要专业仿真工具，dfm-guard 不碰。**做查表类物理检查**：载流与电压间距按公开标准表格/用户显式配置比对，方法与工艺参数检查相同（实测几何对照可查表的阈值），不估计分布、不拟合曲线以外的模型。表格数据来源与双源对照记录见 `docs/IPC2221_CROSSCHECK.md`。
- **不做自动布线 / 自动布局。** 只做检查。
- **不做 Gerber 格式转换。**
- **不做云端服务。** 纯本地 CLI。

---

## 2. 数据模型

### 2.1 分层

```text
文件/CLI 数据源
    │
    ▼
Geometry（几何中间表示，唯一事实来源）
    │
    ▼
Violation[]（违例，规则产物）
    │
    ▼
Fix[]（修复动作）
    │
    ▼
ScanResult（扫描结果，给 Reporter）
```

关键决策：**规则引擎只认 `Geometry`，不认数据来源。** `extractor.py` 负责把 `.eprj3`（经 CLI）或 `extracted.json` 都归一化成同一个 `Geometry`。这保证了：

- 离线案例和真机扫描走完全相同的规则代码；
- 加新的数据源（比如 KiCad、Altium）只需要写一个新的 `from_xxx()`；
- 单测可以手搓 `Geometry`，不需要任何真实工程文件。

### 2.2 `Geometry`

```python
@dataclass
class Geometry:
    board: Board
    pads: list[Pad] = []
    vias: list[Via] = []
    tracks: list[Track] = []
    silks: list[Silkscreen] = []
    nets: dict[str, int] = {}
```

| 字段 | 含义 | 单位 |
|---|---|---|
| `board` | 板框 + 叠层 | mm |
| `pads` | 焊盘 | mm |
| `vias` | 过孔 | mm |
| `tracks` | 走线（折线） | mm |
| `silks` | 丝印图元 | mm |
| `nets` | 网络名 → 引脚数（统计用，不参与判定） | — |

辅助方法：

```python
def pads_on(self, layer: str) -> list[Pad]     # 取某层焊盘
def stats(self) -> dict[str, int]              # {"pads": 6, "vias": 3, ...}
```

`stats()` 的输出会写进 `violations.json` 的 `geometry` 字段和 CLI 摘要，让用户知道「这次扫了些什么」。

### 2.3 `Board`

```python
@dataclass
class Board:
    width: float
    height: float
    layer_stack: list[str] = ["L1", "L4"]
    is_panel: bool = False
    vcut_enabled: bool = False
    outline: list[Point] | None = None
```

**可选扩展字段**（不在 dataclass 定义里，由 `from_dict` 动态 setattr）：

| 字段 | 用于 | 谁填 |
|---|---|---|
| `unit_spacing: float` | `panel_spacing` | 手工快照 |
| `vcut_lines: list[tuple[str, float]]` | `vcut_margin` | 手工快照 |
| `vcut_tab_widths: list[float]` | `vcut_margin` | 手工快照 |

为什么用动态属性而不是正式字段：这三个数据在标准 PCB 模型里属于「拼板工艺」而非「板子本身」，多数工程没有。放进 dataclass 会让 `Board(...)` 的构造变啰嗦，而规则里用 `getattr(board, "unit_spacing", None)` 更干净。

**代价：** 类型检查器看不到它们，`.eprj3` 直读路径也不产出它们（见 RULES.md §10）。这是已知缺口。

### 2.4 `Pad`

```python
@dataclass
class Pad:
    id: str
    net: str
    x: float          # 中心 X
    y: float          # 中心 Y
    w: float
    h: float
    shape: str = "rect"      # rect | circle | obround | polygon
    rot: float = 0.0         # 度
    layer: str = "top"
    is_smd: bool = True
    paste: bool = True
    points: list[Point] | None = None     # polygon 顶点
    paste_ratio: float | None = None      # None = 数据未提供 -> 跳过检查
```

两个刻意的设计：

1. **`paste_ratio` 默认 `None` 而不是 `1.0`。** `None` 表示「数据缺失，跳过」，`1.0` 表示「实测开窗比正好 1.0」。混淆这两个会让工具编造结论。规则的写法是 `if ratio is None: continue`。

2. **`shape` 是字符串而不是枚举。** 因为要接受来自 CLI 的任意形状名（`ELLIPSE` / `RECT` / `POLYGON` / 未知值），`_parse_pad_shape` 负责归一化成内部四种，未知值降级为 `rect` 而不是崩掉。

### 2.5 `Via`

```python
@dataclass
class Via:
    id: str
    net: str
    x: float
    y: float
    drill: float      # 成品孔径
    pad: float        # 外径

    @property
    def annular_ring(self) -> float:
        return (self.pad - self.drill) / 2.0
```

`annular_ring` 做成 property 而不是字段：它是派生量，存一份就有不一致风险。规则直接读 `via.annular_ring`。

### 2.6 `Track` / `Silkscreen`

```python
@dataclass
class Track:
    id: str
    net: str
    width: float
    pts: list[Point]
    layer: str = "top"

@dataclass
class Silkscreen:
    id: str
    x: float
    y: float
    w: float
    h: float
    layer: str = "top_silk"
    pts: list[Point] | None = None
    stroke: float = 0.20
```

`Silkscreen` 有双形态：有 `pts` 时按折线处理（`stroke` 是线宽），没有 `pts` 时按矩形 `(x, y, w, h)`。`silk_shapes()` 负责分发。

### 2.7 `Violation`

```python
@dataclass
class Violation:
    rule_id: str
    severity: Severity
    message: str
    objects: list[str]              # 涉事对象 ID
    location: Point | None = None
    measured: float | None = None   # 实测值
    limit: float | None = None      # 工艺限值
    basis: str = ""                 # 工艺依据
    fix_hint: str = ""              # 人读修复方向
```

**`measured` / `limit` 可以是 `None`。** 布尔判定类规则（`silk_on_pad`）没有标量，强制填 0 会误导。下游必须判空（见 RULES.md §8）。

`vid` 是稳定 ID：

```python
@property
def vid(self) -> str:
    key = f"{self.rule_id}::{'|'.join(sorted(self.objects))}"
    return f"V{abs(hash(key)) % 100000:05d}"
```

设计要点：

- **`objects` 排序后拼接**，所以 `[A, B]` 和 `[B, A]` 得到同一个 vid —— 同一条违例不会因为规则内部的遍历顺序变化而换 ID。
- 用 `hash()` 而不是 uuid：同进程内稳定，跨进程受 `PYTHONHASHSEED` 影响。**这是已知限制**：跨机器对比报告时 vid 可能不同。`tests/test_cases.py::test_vid_stable` 只在同进程内验证稳定性。

修复动作通过 `violation_id` 反查违例，报告里靠 vid 把「违例」和「修复」对上。

### 2.8 `Fix`

```python
@dataclass
class Fix:
    violation_id: str
    action: FixAction
    target: str
    params: dict[str, float] = {}
    expect: str = ""         # 「间距 0.130 → 0.160 mm」
    confidence: float = 1.0

class FixAction(str, Enum):
    MOVE_PAD = "move_pad"
    RESIZE_VIA = "resize_via"
    WIDEN_TRACE = "widen_trace"
    NARROW_TRACE = "narrow_trace"
    SHIFT_SILK = "shift_silk"
    ADJUST_PASTE = "adjust_paste"
    MOVE_COMPONENT = "move_component"
    INCREASE_PANEL_SPACING = "increase_panel_spacing"
    MANUAL = "manual"
```

`params` 是**参数化动作**，不是自然语言建议。目的是让修复可机读、可验证、能直接映射到 EDA API 的 `modify()`。

### 2.9 `ScanResult`

```python
@dataclass
class ScanResult:
    geometry_stats: dict[str, int]
    violations: list[Violation] = []
    fixes: list[Fix] = []
    elapsed_ms: int = 0
    config_used: dict[str, Any] = {}

    @property
    def fatal_count(self) -> int: ...
    def by_severity(self) -> dict[str, int]: ...
    def by_rule(self) -> dict[str, int]: ...
    def exit_code(self) -> int:      # 0 = 干净，1 = 有 fatal
    def to_dict(self) -> dict: ...
```

`exit_code()` 是 CI 门禁的唯一入口：有 `fatal` 返回 1，否则 0。`cost` 和 `delay` **不影响退出码**——加价项不该阻断流水线。

---

## 3. 规则接口

### 3.1 基类

```python
class Rule(ABC):
    id: str = ""
    name: str = ""
    default_severity: Severity = Severity.COST
    basis: str = ""
    description: str = ""

    @abstractmethod
    def check(self, geo: Geometry, cfg: dict) -> list[Violation]: ...

    def violate(self, message, objects, cfg, **kw) -> Violation:
        return Violation(
            rule_id=self.id,
            severity=severity_for(cfg, self.id, self.default_severity),
            message=message,
            objects=list(objects),
            basis=self.basis,
            **kw,
        )
```

**关键点：规则不自己决定严重级。** `self.violate()` 内部调 `severity_for(cfg, ...)`，从配置读。这样一个 YAML 改动就能把 `trace_width` 从 `cost` 降成 `delay`，不用碰代码。

### 3.2 注册表

```python
class RuleRegistry:
    def __init__(self): self._rules: dict[str, Rule] = {}
    def register(self, rule) -> Rule: ...      # 类或实例都接受
    def ids(self) -> list[str]: ...
    def all(self) -> list[Rule]: ...
    def run(self, geo, cfg, only=None, skip=None) -> list[Violation]: ...
```

注册靠装饰器：

```python
@register
class ClearancePadPad(Rule):
    id = "clearance_pad_pad"
    ...
```

`rules/__init__.py` 里 import 各模块即完成注册，**import 顺序 = 报告输出顺序**。

### 3.3 规则隔离

```python
def run(self, geo, cfg, only=None, skip=None):
    out = []
    for rule_id, rule in self._rules.items():
        if only_set is not None and rule_id not in only_set: continue
        if rule_id in skip_set: continue
        try:
            out.extend(rule.check(geo, cfg))
        except Exception as exc:
            out.append(Violation(
                rule_id=rule_id,
                severity=Severity.DELAY,
                message=f"规则执行异常，需人工复核: {type(exc).__name__}: {exc}",
                objects=[],
                basis=rule.basis,
            ))
    return out
```

三条设计决定：

1. **单条规则抛异常不中断扫描。** 一条规则因为脏数据崩了，其他 10 条的结果仍然有效。
2. **异常降级成 `delay` 而不是 `fatal`。** 因为我们**不知道**这条规则本会发现什么，报 fatal 会让用户以为板子有致命问题。`delay` = 「需人工看」语义正确。
3. **异常也产出一条 `Violation` 而不是打日志。** 这样它一定会出现在报告里，不会被忽略。`tests/test_cases.py::test_no_rule_crash` 专门断言三案例里不出现这种条目。

### 3.4 新增规则的成本

```python
# 1. 在 rules/ 下任一模块写
@register
class MyRule(Rule):
    id = "my_rule"
    name = "我的规则"
    default_severity = Severity.COST
    basis = "..."
    description = "..."
    def check(self, geo, cfg):
        limit = float(cfg["my_threshold_mm"])
        return [self.violate(...) for ... if ...]

# 2. config 里加阈值（会被 REQUIRED_KEYS 强制检查）
my_threshold_mm: 0.5

# 3. rules/__init__.py 加 import
from .mymodule import MyRule
```

不需要改 scanner / reporter / CLI。`available_rules()` 自动列出。

---

## 4. 两级提取兜底

这是项目能活下去的核心设计。

### 4.1 为什么必须两级

主路径（`.eprj3` 直读）依赖：
- 用户装了桌面客户端
- 客户端在跑
- CLI 版本匹配
- Bridge 连通

四个条件缺一不可。如果只有这一条路，那么：CI 跑不了、评审员没客户端时跑不了、换台机器跑不了。项目就废了。

所以设计成两级，**产物完全一致**：

```text
Level 1: .eprj3 --(lceda-pro invoke + eda.* API)--> raw mil JSON --> from_lceda_payload() --> Geometry
Level 2: extracted.json --(json.load)--------------------------------> from_dict()         --> Geometry
                                                                              │
                                                                              ▼
                                                                    规则引擎（同一套）
```

### 4.2 Level 1 实现

```python
def from_project(project, cli=None) -> Geometry:
    cli = cli or LcedaCli()
    doctor = cli.doctor()
    if doctor.get("connected") is False:
        raise ExtractError("CLI 报告 connected:false。请先打开嘉立创EDA专业版客户端后重试。")

    sid = cli.open_project(p)          # lceda-pro open --path <p>  -> session id
    try:
        payload = cli.invoke(sid, _EXTRACT_JS)   # 在编辑器内执行 JS
    finally:
        cli.close_session(sid)
    return from_lceda_payload(payload)
```

`_EXTRACT_JS` 是内嵌的 JS 脚本，在编辑器内跑：

```javascript
const pads = await eda.pcb_PrimitivePad.getAll();
const vias = await eda.pcb_PrimitiveVia.getAll();
const lines = await eda.pcb_PrimitiveLine.getAll();
return {
  unit: "mil",
  board: boardInfo,
  pads: pads.map(p => ({
    id: p.getState_PrimitiveId(),
    net: p.getState_Net(),
    x: p.getState_X(), y: p.getState_Y(),
    rot: p.getState_Rotation(),
    pad: p.getState_Pad(),        // ["RECT", 60, 30] / ["ELLIPSE", 40, 40] / ["POLYGON", [...]]
    layer: p.getState_Layer(),
  })),
  ...
};
```

每个 getter 包了 `safe()`，单个属性取不到返回 `null` 而不是整个脚本崩掉。

**单位换算：** 嘉立创EDA内部用 mil，`from_lceda_payload` 统一乘 `0.0254` 转 mm。这是最容易出错的地方，`tests/test_extractor.py` 用具体数值钉住（1968.5 mil → 50 mm）。

**形状解析：** `_parse_pad_shape()` 把 CLI 的数组形态转成内部四态：

| CLI 输入 | 内部 shape | 判定逻辑 |
|---|---|---|
| `["ELLIPSE", 40, 40]` | `circle` | w == h |
| `["ELLIPSE", 60, 40]` | `obround` | w != h |
| `["RECT", 60, 30]` | `rect` | — |
| `["POLYGON", [[x,y],...]]` | `polygon` + points | 取包围盒作 w/h |
| 其他 / None | `rect` | 降级，不崩 |

**板框兜底：** 如果 `boardInfo` 没有宽高，用所有焊盘/过孔/走线的包围盒 + 2 mm 边距。

### 4.3 Level 2 实现

```python
def from_dict(data) -> Geometry:
    board = Board(width=float(b["width"]), height=float(b["height"]), ...)
    pads = [Pad(id=..., net=..., x=..., ...) for p in data["pads"]]
    ...
```

只做类型转换和缺省值填充，不做业务判断。缺 `board.width` 直接抛 `ExtractError`（不是给个默认值 50——静默造板框会让板边规则给出错误结论）。

### 4.4 统一入口

```python
def load_geometry(project=None, snapshot=None, exe=None) -> Geometry:
    if snapshot: return from_json_file(snapshot)    # 优先
    if project:  return from_project(project, ...)
    raise ExtractError("必须提供 --project 或 --geometry 之一")
```

CLI 里 `--geometry` 和 `--project` 用 `argparse` 的 `add_mutually_exclusive_group(required=True)` 强制二选一。

### 4.5 失败时的行为

**绝不静默返回空几何。** 三种失败都抛带指引的 `ExtractError`：

| 情况 | 报错 |
|---|---|
| 找不到 CLI | 给出下载链接 + 提示用 `--geometry` |
| `connected: false` | 「请先打开嘉立创EDA专业版客户端后重试」 |
| 返回结构不对 | 打印实际结构的前 400 字符 |

这是刻意的：**DFM 工具最坏的失败是「什么都没报」而用户以为「没问题」。** 宁可报错退出（退出码 3），也不能返回一个空板子让所有规则都通过。

---

## 5. 几何引擎

### 5.1 为什么不用 AABB

AABB（轴对齐包围盒）的问题：

| 场景 | AABB 算出的距离 | 真实距离 | 后果 |
|---|---|---|---|
| 两个 45° 旋转的方形焊盘 | 大 | 小 | **漏报** |
| 两个圆形焊盘，斜对角 | 大 | 小 | **漏报** |
| 一条斜走线旁边一个焊盘 | 大 | 小 | **漏报** |

**DFM 工具漏报的代价远大于误报。** 误报用户会关掉规则，漏报用户会真的做出一块坏板。所以必须精确。

### 5.2 四种形状

```python
@dataclass(frozen=True)
class Rect:       # 可旋转矩形
    cx: float; cy: float; w: float; h: float; rot: float = 0.0

@dataclass(frozen=True)
class Circle:
    cx: float; cy: float; r: float

@dataclass(frozen=True)
class Capsule:    # 胶囊（obround 焊盘、走线段）
    p1: Point; p2: Point; r: float

@dataclass(frozen=True)
class Polygon:
    pts: tuple[Point, ...]
```

### 5.3 距离组合矩阵

`shape_distance(a, b)` 是统一分发入口，支持 10 种组合：

| | Rect | Circle | Capsule | Polygon |
|---|---|---|---|---|
| **Rect** | `rect_rect` (SAT + 4×4 边距离) | `circle_rect` | `capsule_rect` | `polygon_polygon` |
| **Circle** | — | `circle_circle` | `capsule_circle` | `circle_polygon` |
| **Capsule** | — | — | `capsule_capsule` | `capsule_polygon` |
| **Polygon** | — | — | — | `polygon_polygon` |

对称组合内部交换参数复用，代码里只需实现 10 个函数。

`rect_rect` 用 SAT（分离轴定理）判交，相交返回 0；不相交时算 4 条边 × 4 条边的线段距离取最小。

### 5.4 候选对剪枝

精确距离是 O(1) 每对，但 n 个焊盘有 O(n²) 对。5000 焊盘 = 1250 万次，不可接受。

```python
def candidate_pairs(items, reach):
    cell = max(reach * 2.0, 1.0)          # 网格边长
    grid = {}
    for key, box in items:
        expanded = (x0-reach, y0-reach, x1+reach, y1+reach)
        for c in cells_of(expanded):
            grid.setdefault(c, []).append(key)
    for key, box in items:
        for c in cells_of(box):
            for other in grid.get(c, []):
                if aabb_distance(box, boxes[other]) <= reach + EPS:
                    yield pair
```

两步剪枝：

1. **网格哈希**：每个对象只和「膨胀 reach 后的包围盒」覆盖的格子里的对象配对。
2. **AABB 二次判定**：`aabb_distance <= reach` 才交给精确计算。

AABB 在这里是**安全的**，因为它是「宽松下界」——AABB 距离 ≤ 真实距离。所以 AABB 距离 > reach 时，真实距离必然 > reach，剪掉不丢信息。

**注意：** 剪枝只对「距离类」规则生效（`clearance_pad_pad`、`soldermask_bridge`）。`via_to_pad`、`drill_to_copper` 目前是 O(vias × pads) 全量计算——因为过孔数量通常远小于焊盘，暂未优化。这是可改进点。

### 5.5 板边距离

```python
def board_edges(board) -> list[tuple[Point, Point]]:
    # 返回矩形四条边

def shape_to_board_edge(shape, board) -> float:
    return min(shape_to_segment(shape, a, b) for a, b in board_edges(board))
```

**非矩形板框未支持**：`board.outline` 存在但不参与计算，一律按矩形处理。已列入已知限制。

---

## 6. 修复与复验

### 6.1 修复生成原则

```python
def generate_fixes(violations, geo, cfg) -> list[Fix]:
    for v in violations:
        fix = _fix_one(v, ...)
        if fix is not None: fixes.append(fix)
```

三条原则（写在 `fixer.py` 模块 docstring）：

1. **只给参数明确的动作。** 模糊的落到 `MANUAL`，不给「建议增大间距」这种废话。
2. **带 `expect` 描述。** 供复验对比器核对「改完是不是真的到了这个值」。
3. **`confidence < 1` 的要标「需人工确认」。**

### 6.2 置信度语义

| 值 | 场景 | 依据 |
|---|---|---|
| `1.0` | 只改一个参数，且不会影响其他对象 | `widen_trace`（加宽走线）、`resize_via`（扩大外径） |
| `0.9` | 移动对象，可能撞到邻近对象 | `move_pad`、`shift_silk` |
| `0.85` | 移动对象，且涉及钻孔/多层 | `via_to_pad`、`drill_to_copper` 的移动 |
| `0.8` | 移动方向靠推断（板边取最近边） | `board_edge_margin` |
| `0.0` | 无法自动修 | `paste_aperture`、`vcut_margin` |

为什么 `move_pad` 只有 0.9：把焊盘移开 0.03 mm 解决间距问题，但它可能撞上另一个焊盘、或者让阻焊桥变窄、或者超出板边。所以**必须复验**。

### 6.3 位移量算法

统一用「补足到限值 + 0.01 mm 余量」：

```python
need = max(0.0, limit - (v.measured or 0.0)) + 0.01
```

加 0.01 是为了跨过浮点边界。如果 `need = limit - measured` 恰好等于 0（浮点误差），改完之后复验可能仍差 1e-16 而再次报错。0.01 mm 的余量远大于制造公差，也远小于焊盘尺寸，是安全的。

方向取两对象中心连线：

```python
dx, dy = p2.x - p1.x, p2.y - p1.y
dist = hypot(dx, dy)
ux, uy = (1.0, 0.0) if dist < 1e-9 else (dx/dist, dy/dist)
params = {"dx": ux * need, "dy": uy * need}
```

完全重合时（`dist < 1e-9`）沿 X 轴退开，避免除零。

### 6.4 应用修复

```python
def apply_fixes(geo, fixes) -> tuple[Geometry, list[Fix], list[Fix]]:
    new = copy.deepcopy(geo)          # 关键：改副本
    ...
    return new, applied, skipped
```

**`deepcopy` 是硬要求。** 原 `Geometry` 不能被改，因为：

1. `before` 结果需要保留用于对比；
2. 用户可能想「试试修复但不接受」，原对象必须完好；
3. 复验要拿同一份原始数据重扫。

不可执行的动作进 `skipped`：

```python
if f.action == FixAction.MANUAL:
    skipped.append(f); continue
if f.action == FixAction.MOVE_PAD:
    obj = pads.get(f.target)
    if obj is None:
        skipped.append(f); continue       # target 不存在也跳过
    obj.x += float(f.params.get("dx", 0.0))
```

### 6.5 复验流水线

```python
def run_with_fixes(geo, cfg=None, only=None, skip=None) -> FixRun:
    before = scan(geo, cfg=cfg, only=only, skip=skip, with_fixes=True)
    new_geo, applied, skipped = apply_fixes(geo, before.fixes)
    after = scan(new_geo, cfg=cfg, only=only, skip=skip, with_fixes=False)
    return FixRun(before=before, after=after, applied=applied, skipped=skipped)
```

`FixRun` 的四个关键指标：

```python
@property
def resolved(self) -> list[Violation]:
    """修复前有、修复后没有 —— 真的解决了"""
    after_keys = {_key(v) for v in self.after.violations}
    return [v for v in self.before.violations if _key(v) not in after_keys]

@property
def remaining(self) -> list[Violation]:
    """修复后仍存在"""
    return list(self.after.violations)

@property
def regressions(self) -> list[Violation]:
    """修复后新增 —— 修复引入的新问题，最重要的告警"""
    before_keys = {_key(v) for v in self.before.violations}
    return [v for v in self.after.violations if _key(v) not in before_keys]

@property
def clean(self) -> bool:
    """修复后 fatal 是否为 0"""
    return self.after.fatal_count == 0
```

违例的同一性判定用 `_key(v) = (v.rule_id, tuple(sorted(v.objects)))`，**不用 vid**（vid 是 hash，跨进程不稳）。这保证 `resolved` / `regressions` 的判定在跨机器时也一致。

**`regressions` 是整个闭环里最有价值的输出。** 它回答了「你把间距改好了，但你是不是把别的地方弄坏了」。没有这个，自动修复就是不负责任的。

### 6.6 接真实工程时的替换点

`pipeline.py` 的 docstring 写明了：

```text
接 `.eprj3` 时：
  第 2 步 apply_fixes 换成官方 API 写回
  （PCB_PrimitivePad.modify() / PCB_PrimitiveVia.modify() / PCB_PrimitiveString.modify()）
  第 3 步 scan 换成官方 DFM + PCB_Drc
  对比逻辑不变
```

`FixAction` 的每个枚举值都能映射到一个官方 API 调用，这就是为什么 `params` 必须是结构化数值而不是字符串建议。

---

## 7. 稳定性约定

### 7.1 输出顺序稳定

```python
# scanner.py
sev_order = {"fatal": 0, "cost": 1, "delay": 2}
violations.sort(key=lambda v: (sev_order[v.severity.value], v.rule_id, v.objects))
```

排序键三级：严重级 → 规则 ID → 对象列表。完全确定性，不受规则注册顺序或字典遍历顺序影响。

规则本身也按注册顺序执行（`dict` 在 Python 3.7+ 保序），但最终排序保证了即使注册顺序变了，输出也不变。

### 7.2 违例 ID 稳定

`vid` 由 `(rule_id, sorted(objects))` 的 hash 决定。同一条违例在同进程内永远是同一个 vid，与：

- 规则遍历顺序无关
- 焊盘在列表里的位置无关
- 扫描次数无关

`tests/test_cases.py` 有两条测试守这个：

```python
def test_deterministic(self, cfg):
    a = _scan("case1_clearance", cfg)
    b = _scan("case1_clearance", cfg)
    assert [v.vid for v in a.violations] == [v.vid for v in b.violations]
    assert a.by_rule() == b.by_rule()

def test_vid_stable(self, cfg):
    a = _scan("case2_mask", cfg)
    b = _scan("case2_mask", cfg)
    assert {v.vid for v in a.violations} == {v.vid for v in b.violations}
```

**已知限制：** `hash()` 受 `PYTHONHASHSEED` 影响，跨进程可能不同。如果需要跨机器对比（比如 CI 与本地报告 diff），应该改成 `hashlib.sha1`。v0.1 没做。

### 7.3 配置硬校验

```python
REQUIRED_KEYS = (
    "min_pad_to_pad_mm", "min_via_to_pad_mm", "min_annular_ring_mm",
    "min_drill_to_copper_mm", "min_soldermask_bridge_mm", "min_trace_width_mm",
    "min_board_edge_margin_mm", "paste_aperture_ratio_min", "paste_aperture_ratio_max",
    "min_panel_spacing_mm", "vcut_min_tab_mm", "vcut_clearance_mm",
)

missing = [k for k in REQUIRED_KEYS if k not in cfg]
if missing: raise ConfigError(f"配置缺少必需键: {', '.join(missing)}")

for k in REQUIRED_KEYS:
    if not isinstance(cfg[k], (int, float)): raise ConfigError(...)
    if cfg[k] < 0: raise ConfigError(...)

if cfg["paste_aperture_ratio_min"] > cfg["paste_aperture_ratio_max"]:
    raise ConfigError("paste_aperture_ratio_min 不应大于 max")

for rule_id, raw in (cfg.get("severity") or {}).items():
    Severity.parse(raw)        # 提前炸，别等扫描时才炸
```

校验的哲学：**配置是唯一的事实来源，它错了整个工具就错了。** 所以宁可启动时报错退出（退出码 2），也不能带着半套阈值跑出一个「看起来正常」的报告。

具体的坑都堵了：缺键、负数、非数值、上下限倒置、严重级拼错（`fatall` / `warnning`）。

### 7.4 规则隔离

见 §3.3。核心：单条规则异常降级成 `delay` 违例，不中断扫描，不出现在「无违例」的假象里。

### 7.5 不静默通过

这是贯穿整个设计的原则：

| 场景 | 做法 |
|---|---|
| CLI 连不上 | 抛错退出码 3，不返回空 Geometry |
| 配置缺键 | 抛错退出码 2 |
| 规则抛异常 | 产出 `delay` 违例，进报告 |
| `paste_ratio` 缺失 | 跳过检查（但规则不触发 ≠ 通过，文档强调） |
| 多边形阻焊外扩用 AABB | 报告里保留说明，不静默 PASS |
| 板框非矩形 | `outline` 不参与计算，但用矩形保守近似（偏严，不会漏报） |

最后一条值得展开：保守近似导致**多报**（把凹进去的部分当实的，间距算小了）比**漏报**安全。设计上一律选择偏严的一侧。

---

## 8. 报告层

### 8.1 三种产物

| 文件 | 何时产生 | 用途 |
|---|---|---|
| `violations.json` | 总是 | 机器消费、CI、上层 Agent |
| `report.html` | 总是 | 人看，单文件离线 |
| `after.json` | 仅 `--apply` | 修复后复验结果 |
| `fix_plan.json` | 仅 `--apply` | 已应用 / 转人工的修复动作 + summary |

### 8.2 HTML 设计

- **单文件，零外部资源。** 没有 CDN、没有外链 CSS/JS、没有字体下载。断网、发邮件、评审打开都能看。
- **两种模板：** `render_html()`（只扫描）和 `render_fix_html()`（修复对比）。
- **严重级配色固定：** fatal `#d32f2f`（红）、cost `#f57c00`（橙）、delay `#1976d2`（蓝）。
- **页脚必带话题标签** `#嘉立创EDA AI生态热身赛` 和「工艺阈值以板厂最新工艺文件为准」。

修复对比模板的 8 张指标卡：修复前 / 修复前 fatal / 修复后 / 修复后 fatal / 已应用 / 已解决 / 新增回归 / 转人工。三个 section：已解决、仍剩余、新增回归。

### 8.3 JSON 结构

```json
{
  "geometry": {"pads": 6, "vias": 3, "tracks": 4, "silks": 2, "nets": 4},
  "summary": {
    "total": 4, "fatal": 3, "cost": 1, "delay": 0,
    "by_rule": {"clearance_pad_pad": 1, ...},
    "elapsed_ms": 1
  },
  "violations": [ {...} ],
  "fixes": [ {...} ],
  "config": {
    "manufacturer": "JLC",
    "version": "2026.12",
    "source_url": "https://www.jlc.com/portal/vtechnology.html"
  }
}
```

`config` 字段是刻意放的：让消费方能知道「这份报告基于哪套阈值」，避免「同一个板子两份报告数字不同」的困惑。

---

## 9. CLI 设计

### 9.1 子命令

| 命令 | 职责 | 退出码 |
|---|---|---|
| `scan` | 主力：扫描（可带 `--apply`） | 0/1/2/3 |
| `run` | 案例快捷方式 | 同 scan |
| `ci` | 门禁（精简输出） | 0/1/2/3 |
| `rules` | 列出规则 | 0 |
| `explain <id>` | 单条规则详情 | 0/2 |
| `doctor` | 环境自检 | 0/3/4 |
| `version` | 版本 | 0 |

### 9.2 退出码设计

| 码 | 含义 | 设计理由 |
|---|---|---|
| `0` | 无 fatal | CI 放行 |
| `1` | 有 fatal | CI 阻断；**这也是正常产出**，不是错误 |
| `2` | 配置错误 | 与「板子有问题」区分开 |
| `3` | 几何提取失败 | 与环境问题区分开 |
| `4` | doctor 失败 | 探测层失败 |

分开的理由：CI 里需要区分「板子有致命问题」（该阻断，通知设计师）和「工具跑不起来」（该修环境，通知运维）。混成一个非零码会让告警路由出错。

### 9.3 `run` 的实现细节

```python
def cmd_run(args):
    root = Path(__file__).resolve().parents[2]     # 项目根
    case_path = Path(args.case)
    if case_path.exists():
        base = case_path; name = case_path.name     # 传的是路径
    else:
        base = root / "cases" / args.case           # 传的是案例名
        name = args.case
    snapshot = base / "extracted.json" if base.is_dir() else base
    if not snapshot.exists():
        # 列出可用案例
        return 2
```

支持两种调用：`run case1_clearance`（案例名）和 `run path/to/dir`（路径）。找不到时列出所有可用案例，而不是只说「不存在」。

---

## 10. 测试策略

278 项测试，分七层。

| 文件 | 项数 | 测什么 | 为什么需要 |
|---|---|---|---|
| `test_geometry.py` | 20 | 形状距离、板边、候选对 | 几何错了所有规则都错 |
| `test_rules.py` | 26 | 13 条工艺几何规则的边界值（2 条物理查表规则边界值见 `tests/test_v060_physics_rules.py`，内置规则共 15 条 = 13 工艺几何 + 2 物理查表） | 等于下限必须通过，差一点必须报 |
| `test_cases.py` | 15 | 三案例端到端 + 可复现性 | 真实数据的整体行为 |
| `test_expectations.py` | 6 | `expect.json` 与实测对齐 | 文档里的数字不能漂 |
| `test_extractor.py` | 9 | mil→mm、形状解析、session id | 单位换算是重灾区 |
| `test_pipeline.py` | 3 | 修复 → 复验 | 闭环正确性 |
| `test_cli.py` | 7 | 命令输出与退出码 | CI 依赖退出码 |

### 10.1 边界值测试

```python
@pytest.mark.parametrize("drill,pad,expect_hit", [
    (0.30, 0.46, True),    # 环宽 0.08 < 0.10
    (0.30, 0.50, False),   # 环宽 0.10 == 下限 -> 通过
    (0.30, 0.60, False),   # 环宽 0.15
    (0.20, 0.38, True),    # 环宽 0.09 < 0.10
])
```

参数化覆盖「刚好等于」「差一点」「远超」三档。这类测试的价值在于**把边界取向钉死**——以后有人改成 `>` 而不是 `>=`，测试立刻红。

### 10.2 `expect.json` 双向约束

```python
@pytest.mark.parametrize("case", CASE_NAMES)
def test_expect_scan(case, cfg):
    expect = json.loads(...)
    result = scan(geo, cfg=cfg)
    assert len(result.violations) == expect["expected_total"]
    assert result.by_severity()["fatal"] == expect["expected_fatal"]
    assert set(result.by_rule()) == set(expect["expected_rules"])

def test_expect_after_apply(case, cfg):
    run = run_with_fixes(geo, cfg=cfg)
    after = expect["expected_after_apply"]
    assert len(run.after.violations) == after["total"]
    assert run.after.fatal_count == after["fatal"]
    assert len(run.applied) == after["applied"]
    assert len(run.skipped) == after["skipped"]
    assert len(run.regressions) == after["regressions"]
```

这组测试的作用：**README 里写的数字不能骗人。** 如果有人改了规则导致 case1 从 4 条变 5 条，测试红，必须同时更新 `expect.json` 和 README——强制文档与实现同步。

### 10.3 确定性测试

```python
def test_deterministic(self, cfg):
    a = _scan("case1_clearance", cfg)
    b = _scan("case1_clearance", cfg)
    assert [v.vid for v in a.violations] == [v.vid for v in b.violations]
```

守住「同输入同输出」。这是用户信任的基础——如果同一个板子扫两次数字不同，工具就没有价值。

---

## 11. 已知技术债

按优先级排列，供后续迭代。

| # | 问题 | 影响 | 建议修法 |
|---|---|---|---|
| 1 | `from_project` 未在真实客户端验证（实测 `connected: false`） | 主路径未验证 | 在装了客户端并启动的环境跑一次端到端 |
| 2 | `MASK_EXPANSION` 未外置到 YAML | 阻焊桥判定可能与实际板厂不符 | 移到 config，加 `soldermask_expansion_mm` 键 |
| 3 | `vid` 用 `hash()` 受 PYTHONHASHSEED 影响 | 跨机器报告 diff 失效 | 改用 `hashlib.sha1(...).hexdigest()[:8]` |
| 4 | `max_trace_width_mm` 配置项无人使用 | 配置与实现不一致 | 要么实现规则，要么删键 |
| 5 | 内层间距用外层阈值 | 内层偏保守，会多报 | 按 layer 分阈值 |
| 6 | `via_to_pad` / `drill_to_copper` 是 O(n×m) 全量 | 大板可能慢 | 复用 `candidate_pairs` |
| 7 | 非矩形板框按矩形处理 | 异形板偏保守 | 用 `board.outline` 做真实多边形 |
| 8 | 多边形阻焊外扩用 AABB | 异形焊盘阻焊桥判定偏保守 | 实现多边形外扩（Minkowski） |
| 9 | `--apply` 不写回 `.eprj3` | 修复需人工重做 | 映射 `FixAction` 到官方 `modify()` |
| 10 | 无性能基准 | 真实板子耗时未知 | 造一块 3000 焊盘的板子做基准 |

---

## 12. 一句话总结

**把「板厂工艺边界」变成一组可配置的数值阈值，把「板子几何」变成统一的中间表示，然后用精确几何去比对，用参数化动作去修，修完再比一遍。**

三段都可独立测试：几何引擎不需要真实板子（手搓 `Geometry`）、规则不需要 CLI（离线快照）、修复闭环不需要客户端（改内存副本）。这就是 278 项测试能在约 20 秒内跑完的原因（含端到端与官方校验器用例）。
