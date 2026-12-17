# IPC-2221 线宽载流公式双源对照验证表

> **验收红线**：`trace_current` 规则上线前置条件——将 `dfm_agent.rules.physics.ipc2221_required_width_mm()` 的输出与**两个独立公开的 IPC-2221 线宽载流计算器**在同一组输入（电流、温升、铜厚、外/内层）下逐项核验，误差超过工程容差一律不上线。

## 一、实现公式与常量来源

- **标准依据**：IPC-2221 Generic Standard on Printed Board Design（图表经验拟合式，非热场仿真）：
  $$I = k \cdot \Delta T^{0.44} \cdot A^{0.725}$$
  反算最小铜截面积 $A = \left(\frac{I}{k \cdot \Delta T^{0.44}}\right)^{1/0.725}$（单位 $\text{mil}^2$），再除以铜厚 $t = \text{oz} \times 1.37\ \text{mil}$ 得到最小线宽（换算 $1\ \text{mil} = 0.0254\ \text{mm}$）。
- **常量**：
  - 外层（External）：$k = 0.048$
  - 内层（Internal）：$k = 0.024$
  - 铜厚换算：$1\ \text{oz/ft}^2 \approx 34.8\ \mu\text{m} \approx 1.370\ \text{mil}$（部分在线计算器取 $35\ \mu\text{m} = 1.378\ \text{mil}$，两者系统差异固定为 $0.58\%$，属单位取整口径差异而非公式分歧）。

## 二、双源公开计算器逐项对照表

- **对照源 A**：[TraceWidthCalculator.com (IPC-2221 Reference Table)](https://tracewidthcalculator.com/)（采用 `1.37 mil/oz`）
- **对照源 B**：[CalcFormula.com](https://calcformula.com/pcb-trace-width-calculator/) / [WiredWhite.com](https://wiredwhite.com/calcs/pcb-trace-width-calculator-ipc-2221-ipc-2152/) / [AtlasPCB](https://www.atlaspcb.com/tools/trace-width-calculator/)（采用 `1.378 mil/oz`）

| 工况（电流 / 温升 / 铜厚 / 层） | `dfm-guard` 计算值 | 对照源 A（TraceWidthCalculator） | 对照源 B（独立公开计算器） | 偏差与结论 |
|---|---:|---:|---:|---|
| 0.5 A / ΔT 10℃ / 1 oz / 外层 | **4.6 mil (0.116 mm)** | 4.6 mil (0.12 mm) | — | 误差 0.004 mm，**PASS** |
| 1.0 A / ΔT 10℃ / 1 oz / 外层 | **11.9 mil (0.302 mm)** | 11.9 mil (0.30 mm) | 11.8 mil (0.30 mm, AtlasPCB) | 误差 ≤0.002 mm，**PASS** |
| 2.0 A / ΔT 10℃ / 1 oz / 外层 | **30.9 mil (0.786 mm)** | 30.9 mil (0.79 mm) | — | 误差 0.004 mm，**PASS** |
| 3.0 A / ΔT 10℃ / 1 oz / 外层 | **54.1 mil (1.375 mm)** | 54.1 mil (1.37 mm) | 53.82 mil (1.367 mm, CalcFormula) | 误差 ≤0.008 mm (0.58%)，**PASS** |
| 5.0 A / ΔT 10℃ / 1 oz / 外层 | **109.5 mil (2.782 mm)** | 109.5 mil (2.78 mm) | — | 误差 0.002 mm，**PASS** |
| 10.0 A / ΔT 10℃ / 1 oz / 外层 | **284.9 mil (7.236 mm)** | 284.9 mil (7.24 mm) | — | 误差 0.004 mm，**PASS** |
| 1.0 A / ΔT 10℃ / 1 oz / 内层 | **30.9 mil (0.786 mm)** | 30.9 mil (0.79 mm) | — | 误差 0.004 mm，**PASS** |
| 2.0 A / ΔT 10℃ / 1 oz / 内层 | **80.5 mil (2.045 mm)** | 80.5 mil (2.04 mm) | — | 误差 0.005 mm，**PASS** |
| 2.0 A / ΔT 10℃ / 2 oz / 外层 | **15.5 mil (0.393 mm)** | 15.5 mil (0.39 mm) | — | 误差 0.003 mm，**PASS** |
| 6.0 A / ΔT 20℃ / 1 oz / 外层 | **92.5 mil (2.349 mm)** | — | 2.34 mm (WiredWhite) | 误差 0.009 mm (0.38%)，**PASS** |
| 2.0 A / ΔT 20℃ / 1 oz / 外层 | **20.3 mil (0.516 mm)** | 20.3 mil (0.52 mm) | 20.2 mil (0.513 mm) | 误差 ≤0.003 mm，**PASS** |

## 三、自动化回归门禁

上述 11 组对照点已固化至 `tests/test_v060_physics_rules.py::test_v060_ipc2221_dual_source_crosscheck`，每次 CI 运行自动校验公式输出与公开对照值误差。

## 四、适用边界声明

- IPC-2221 为公开图表经验拟合式，不考虑相邻铜皮散热耦合、过孔热阻、板材厚度与强制风冷（如需热场/压降/阻抗仿真，请使用专业仿真工具或 IPC-2152 求解器）。
- 未在配置 `net_currents` 中显式声明电流的网络一律保持**静默（不报不猜）**。
