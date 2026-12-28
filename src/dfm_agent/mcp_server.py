# SPDX-License-Identifier: LicenseRef-MITNC-1.0
# Copyright (c) 2026 mcw147w | Provenance-Canary: DFMGUARD-MITNC10-CANARY-9F4A2C7E-MCW147W
"""dfm-guard 零依赖 stdio MCP Server（JSON-RPC 2.0）。

遵循 Model Context Protocol (2024-11-05)，纯 Python 标准库实现，零额外依赖：
  - 支持标准逐行 JSON（NDJSON）以及 Content-Length 帧头两种 stdio 传输格式
  - 不接入任何大模型，仅暴露确定性 DFM 检查、拼板求解、多板混拼与安全写回工具
  - 适配 Antigravity / Cursor / Codex / DSH 等符合许可条件的 MCP 宿主

启动方式：
    dfm-guard mcp
    python -m dfm_agent mcp
"""

from __future__ import annotations

import io
import json
import math
import sys
from pathlib import Path
from typing import Any, Callable, TextIO

from . import __version__
from .anthropic_guard import (
    BLOCK_REASON_PREFIX,
    check_mcp_client,
    is_claude_runtime_env,
    record_blocked_attempt,
)
from .cad_export import (
    export_multi_fab_package_zip,
    export_single_fab_package_zip,
    export_yinyang_fab_package_zip,
    write_multi_panel_dxf,
    write_multi_panel_gerber_gko,
    write_panel_dxf,
    write_panel_gerber_gko,
    write_yinyang_dxf,
    write_multi_panel_drill_drl,
    write_panel_drill_drl,
    write_yinyang_drill_drl,
    write_yinyang_gerber_gko,
)
from .cost import compare_fab_matrix
from .smt_audit import audit_smt_readiness
from .clustering import cluster
from .config import apply_physics_overrides, load_config
from .extractor import load_board_size, load_geometry, require_scan_input
from .multi_panel import (
    BoardItem,
    render_multi_panel_html,
    solve_multi_board,
)
from .models import Geometry
from .multi_panel_project import (
    generate_multi_panel_project,
    load_source_board,
)
from .panel_project import generate_panel_project
from .panelize import (
    CutType,
    PackingResult,
    PanelDfmCheck,
    PanelSpec,
    check_panel_dfm,
    panel_cost,
    plan_smt_craft_rails,
    require_panel_rail,
    recommend_panel_plans,
    solve_grid,
)
from .pipeline import run_with_fixes
from .project_writer import write_fixes_to_project
from .reporter import write_panel_html
from .scanner import available_rules, scan
from .validate import compare as validate_compare
from .validate import validate_file
from .yinyang import render_yin_yang_html, solve_yin_yang
from .panel_guide import FACT_SCHEMA, require_clear, validate_facts

PROTOCOL_VERSION = "2024-11-05"
_REPO_ROOT = Path(__file__).resolve().parents[2]


def _resolve_input_path(path_str: str | Path) -> Path:
    """解析输入路径：优先当前工作目录（绝对/相对原样），相对路径不存在时回退仓库根目录（与 server.py 口径一致）。"""
    if not isinstance(path_str, (str, Path)) or not str(path_str).strip():
        raise ValueError("输入路径不能为空")
    p = Path(path_str).expanduser()
    if p.exists():
        return p
    if not p.is_absolute():
        alt = _REPO_ROOT / p
        if alt.exists():
            return alt
    return p


def _tool_definitions() -> list[dict[str, Any]]:
    return [
        {
            "name": "dfm_scan",
            "description": "对 PCB 工程/离线几何快照（支持 .json / .epcb2 / .eprj3）运行 15 条内置规则（13 条嘉立创工艺几何 + 2 条 IPC-2221/2221B 物理查表），返回违例、根因聚类、修复动作及可选复验结果。",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "geometry_path": {"type": "string", "description": "PCB 路径（支持 extracted.json / .epcb2 / .eprj3）"},
                    "profile": {"type": "string", "description": "内置嘉立创工艺预设：jlc_default / jlc_4layer / jlc_6layer / jlc_hdi / jlc_black_mask / jlc_2oz / jlc_2026q1"},
                    "apply_fixes": {"type": "boolean", "default": False, "description": "是否在内存副本应用自动修复并复验"},
                    "deterministic": {"type": "boolean", "default": True, "description": "是否省略运行态耗时字段"},
                    "net_currents": {"type": "object", "description": "可选：网络电流(A)映射（如 {\"VBAT\": 2.0}），留空静默"},
                    "current_temp_rise_c": {"type": "number", "description": "可选：IPC-2221 载流允许温升 ℃（默认 20）"},
                    "current_copper_oz": {"type": "number", "description": "外层铜厚 oz（默认使用工艺预设）"},
                    "current_inner_copper_oz": {"type": "number", "description": "内层铜厚 oz。已声明电流的内层走线缺此参数时标为待确认，不沿用外层铜厚"},
                    "net_voltages": {"type": "object", "description": "可选：网络电压(V)映射（如 {\"HV_48V\": 48, \"GND\": 0}），留空静默"},
                    "voltage_clearance_standard": {"type": "string", "enum": ["ipc2221b", "user"], "description": "可选：电压差间距标准（默认 ipc2221b）"},
                    "voltage_surface_class": {"type": "string", "enum": ["B1", "B2", "B4"], "description": "可选：IPC-2221B 导体类别（默认 B4）"},
                    "voltage_clearance_tiers": {"type": "array", "description": "可选：自定义电压差档位表"},
                    "voltage_clearance_pairs": {"type": "object", "description": "可选：自定义指定网络对最小间距（如 {\"HV|GND\": 0.6}）"},
                    "sarif_out": {"type": "string", "description": "可选：写出 SARIF v2.1.0 报告路径"},
                    "junit_out": {"type": "string", "description": "可选：写出 JUnit XML 测试报告路径"},
                },
                "required": ["geometry_path"],
            },
        },
        {
            "name": "dfm_diff",
            "description": "对比改板前后两份 PCB（支持 .json / .epcb2 / .eprj3）的 DFM 违例增减、新增回归、板框面积与 100×100 特价框资格变化。",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "before_path": {"type": "string", "description": "改板前文件路径（.json / .epcb2 / .eprj3）"},
                    "after_path": {"type": "string", "description": "改板后文件路径（.json / .epcb2 / .eprj3）"},
                    "profile": {"type": "string", "description": "内置嘉立创工艺预设"},
                    "html_out": {"type": "string", "description": "可选：写出单文件 HTML 对比报告路径"},
                },
                "required": ["before_path", "after_path"],
            },
        },
        {
            "name": "dfm_rules",
            "description": "列出 dfm-guard 全部 15 条已注册规则（13 条嘉立创工艺几何 + 2 条物理查表）及其默认严重级与依据（传入 profile 可按预设解析有效严重级与动态阈值依据）。",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "profile": {
                        "type": "string",
                        "description": "可选工艺预设：jlc_default / jlc_4layer / jlc_6layer / jlc_hdi / jlc_black_mask / jlc_2oz / jlc_2026q1",
                    },
                },
            },
        },
        {
            "name": "panelize_solve",
            "description": "单板精确拼板求解：联动板边 DFM 冲突检测，输出 TOP-3 方案（含 ≤100×100mm 特价框）及可选离线交互式 SVG 报告。",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "panel_facts": FACT_SCHEMA,
                    "strict_panel": {"type": "boolean", "description": "18 项中存在待核、建议或冲突时停止。"},
                    "geometry_path": {"type": "string", "description": "PCB 路径（支持 .json / .epcb2 / .eprj3，启用板边 DFM 联动）"},
                    "project_path": {"type": "string", "description": ".eprj3 / .epcb2 工程路径（静态快速读板框）"},
                    "board_w": {"type": "number", "description": "直接指定单板宽 mm（可选）"},
                    "board_h": {"type": "number", "description": "直接指定单板高 mm（可选）"},
                    "qty": {"type": "integer", "default": 30, "description": "目标打样/量产片数"},
                    "panel_w": {"type": "number", "default": 250.0},
                    "panel_h": {"type": "number", "default": 250.0},
                    "profile": {"type": "string", "description": "拼板工艺预设名"},
                    "rail": {"type": "number", "default": 5.0},
                    "cut": {"type": "string", "enum": ["vcut", "stamp", "none"], "default": "vcut"},
                    "spacing": {"type": "number", "description": "可选：拼板单元间距 mm（不填默认 vcut=0, stamp=1.6）"},
                    "layers": {"type": "integer", "default": 2},
                    "thickness_mm": {"type": "number", "default": 1.6,
                                     "description": "板厚 mm；<0.60mm 时判 V-CUT 不安全并推荐邮票孔"},
                    "html_out": {"type": "string", "description": "可选：写出交互式 SVG 工作台 HTML 路径"},
                    "dxf_out": {"type": "string", "description": "可选：写出 AutoCAD R12 ASCII DXF 工程图路径"},
                    "gerber_out": {"type": "string", "description": "可选：写出 RS-274X Gerber .GKO 机械层路径"},
                    "drill_out": {"type": "string", "description": "可选：写出 Excellon 2 公制 NC 钻孔文件 .DRL 路径"},
                    "pack_zip_out": {"type": "string", "description": "可选：导出机械规划 ZIP，缺少完整生产层，不能直接下单"},
                },
            },
        },
        {
            "name": "panelize_multi_board",
            "description": "多板混拼 Guillotine 2D 装箱求解：将多款不同尺寸小板混拼成整板，自动判定 V-CUT 贯通可行性与嘉立创工艺约束。",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "boards": {
                        "type": "array",
                        "description": "待混拼子板列表，每项含 name, w, h, qty(可选)",
                        "items": {
                            "type": "object",
                            "properties": {
                                "name": {"type": "string"},
                                "w": {"type": "number"},
                                "h": {"type": "number"},
                                "qty": {"type": "integer", "default": 1},
                            },
                            "required": ["name", "w", "h"],
                        },
                    },
                    "panel_w": {"type": "number", "default": 100.0},
                    "panel_h": {"type": "number", "default": 100.0},
                    "layers": {"type": "integer", "default": 2, "description": "层数（默认 2）"},
                    "profile": {"type": "string", "description": "拼板工艺预设名"},
                    "rail": {"type": "number", "default": 5.0},
                    "cut": {"type": "string", "enum": ["vcut", "stamp", "none"], "default": "vcut"},
                    "spacing": {"type": "number", "description": "可选：拼板单元间距 mm（不填默认 vcut=0, stamp=1.6）"},
                    "thickness_mm": {"type": "number", "default": 1.6},
                    "html_out": {"type": "string", "description": "可选：写出多板混拼 SVG HTML 路径"},
                    "dxf_out": {"type": "string", "description": "可选：写出 AutoCAD R12 ASCII DXF 工程图路径"},
                    "gerber_out": {"type": "string", "description": "可选：写出 RS-274X Gerber .GKO 机械层路径"},
                    "drill_out": {"type": "string", "description": "可选：写出 Excellon 2 公制 NC 钻孔文件 .DRL 路径"},
                    "pack_zip_out": {"type": "string", "description": "可选：导出机械规划 ZIP，缺少完整生产层，不能直接下单"},
                },
                "required": ["boards"],
            },
        },
        {
            "name": "panelize_yin_yang",
            "description": "双面 SMT 阴阳拼求解：严格生成 1:1 TOP/BOTTOM 镜像成对排布，估算共用钢网的假设差额，可导出 SVG、分层 DXF、Gerber 外框与规划包，未生成完整生产层。",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "panel_facts": FACT_SCHEMA,
                    "strict_panel": {"type": "boolean", "description": "18 项中存在待核、建议或冲突时停止。"},
                    "qty": {"type": "integer", "description": "需求片数，计算整拼数和余量"},
                    "geometry_path": {"type": "string", "description": "PCB 路径（支持 .json / .epcb2 / .eprj3，启用板边 DFM 联动）"},
                    "project_path": {"type": "string", "description": ".eprj3 / .epcb2 工程路径（静态快速读板框）"},
                    "board_w": {"type": "number", "description": "单板宽 mm（可选）"},
                    "board_h": {"type": "number", "description": "单板高 mm（可选）"},
                    "panel_w": {"type": "number", "default": 200.0},
                    "panel_h": {"type": "number", "default": 200.0},
                    "profile": {"type": "string", "description": "拼板工艺预设名"},
                    "rail": {"type": "number", "default": 5.0},
                    "cut": {"type": "string", "enum": ["vcut", "stamp", "none"], "default": "vcut"},
                    "spacing": {"type": "number", "description": "可选：拼板单元间距 mm（不填默认 vcut=0, stamp=1.6）"},
                    "thickness_mm": {"type": "number", "default": 1.6},
                    "layers": {"type": "integer", "default": 2},
                    "html_out": {"type": "string", "description": "可选：写出双面阴阳拼交互 SVG HTML 路径"},
                    "dxf_out": {"type": "string", "description": "可选：写出 TOP_BOARDS/BOTTOM_BOARDS 分层 R12 DXF 路径"},
                    "gerber_out": {"type": "string", "description": "可选：写出 RS-274X Gerber .GKO 路径"},
                    "drill_out": {"type": "string", "description": "可选：写出 Excellon 2 公制 NC 钻孔文件 .DRL 路径"},
                    "pack_zip_out": {"type": "string", "description": "可选：导出机械规划 ZIP，缺少完整生产层，不能直接下单"},
                },
            },
        },
        {
            "name": "panelize_export_fab_package",
            "description": "导出机械规划包 ZIP（DXF、GKO、DRL、离线 HTML、说明单和清单），不可直接下单。single / yinyang 支持 18 项复核和 strict_panel；multi 只接受混拼参数。请沿用预览的整拼尺寸和工艺参数。",
            "inputSchema": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "mode": {"type": "string", "enum": ["single", "yinyang", "multi"], "default": "single"},
                    "zip_out": {"type": "string", "description": "输出工艺包 .zip 路径"},
                    "geometry_path": {"type": "string", "description": "single/yinyang 的几何快照或 PCB 工程，启用板边检查"},
                    "project_path": {"type": "string", "description": "single/yinyang 的源工程，与 geometry_path 二选一"},
                    "panel_facts": FACT_SCHEMA,
                    "strict_panel": {"type": "boolean", "default": False, "description": "single/yinyang 有待核、建议或冲突时禁止写 ZIP"},
                    "qty": {"type": "integer", "description": "仅 yinyang，按整拼计算供料与余量。multi 请填写各 boards 项的 qty"},
                    "board_w": {"type": "number", "description": "single/yinyang 模式单板宽 mm"},
                    "board_h": {"type": "number", "description": "single/yinyang 模式单板高 mm"},
                    "boards": {
                        "type": "array",
                        "description": "multi 模式子板列表（name, w, h, qty）",
                        "items": {
                            "type": "object",
                            "properties": {
                                "name": {"type": "string"},
                                "w": {"type": "number"},
                                "h": {"type": "number"},
                                "qty": {"type": "integer", "default": 1},
                            },
                            "required": ["name", "w", "h"],
                        },
                    },
                    "panel_w": {"type": "number", "default": 200.0},
                    "panel_h": {"type": "number", "default": 200.0},
                    "profile": {"type": "string", "description": "拼板工艺预设名"},
                    "rail": {"type": "number", "default": 5.0},
                    "cut": {"type": "string", "enum": ["vcut", "stamp", "none"], "default": "vcut"},
                    "spacing": {"type": "number", "description": "可选：拼板单元间距 mm（不填默认 vcut=0, stamp=1.6）"},
                    "thickness_mm": {"type": "number", "default": 1.6},
                    "layers": {"type": "integer", "default": 2},
                },
                "required": ["zip_out"],
            },
        },
        {
            "name": "panelize_generate_project",
            "description": "复制单 PCB 工程，写入同向或双层阴阳拼 PANELIZE，并自动运行官方 lceda-pro format validate 校验。",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "all_objects": {"type": "boolean", "default": False, "description": "在阵列副本中显示全部对象"},
                    "yin_yang": {"type": "boolean", "default": False, "description": "双层板逐行或逐列交替翻面，需 all_objects=true"},
                    "panel_facts": FACT_SCHEMA,
                    "strict_panel": {"type": "boolean", "default": False, "description": "待核、建议或冲突时停止写回"},
                    "source_project": {"type": "string"},
                    "out_dir": {"type": "string"},
                    "panel_w": {"type": "number", "default": 250.0},
                    "panel_h": {"type": "number", "default": 250.0},
                    "profile": {"type": "string", "description": "拼板工艺预设名"},
                    "rail": {"type": "number", "default": 5.0},
                    "cut": {"type": "string", "enum": ["vcut", "stamp", "none"], "default": "vcut"},
                    "spacing": {"type": "number", "description": "可选：拼板单元间距 mm（不填默认 vcut=0, stamp=1.6）"},
                    "thickness_mm": {"type": "number", "default": 1.6},
                    "overwrite": {"type": "boolean", "default": False},
                },
                "required": ["source_project", "out_dir"],
            },
        },
        {
            "name": "panelize_merge_projects",
            "description": "将多块真实 .eprj3 工程按 Guillotine 混拼实体合并为一个新 .eprj3（含 4 定位孔、L 形 Mark 点、邮票孔与官方 format validate 校验）。",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "project_paths": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "多块源 .eprj3 工程路径列表",
                    },
                    "out_dir": {"type": "string", "description": "输出混拼新工程目录"},
                    "panel_w": {"type": "number", "default": 100.0},
                    "panel_h": {"type": "number", "default": 100.0},
                    "profile": {"type": "string", "description": "拼板工艺预设名"},
                    "rail": {"type": "number", "default": 5.0},
                    "cut": {"type": "string", "enum": ["vcut", "stamp", "none"], "default": "stamp"},
                    "spacing": {"type": "number", "description": "可选：拼板单元间距 mm（不填默认 vcut=0, stamp=1.6）"},
                    "overwrite": {"type": "boolean", "default": False},
                },
                "required": ["project_paths", "out_dir"],
            },
        },
        {
            "name": "dfm_writeback_project",
            "description": "Copy-first 将顶层安全修复子集（LINE/VIA/独立PAD/PANELIZE）写入新工程副本并运行官方格式校验。",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "geometry_path": {"type": "string", "description": "几何快照或源工程。多板工程可直接指定其中要修复的 .epcb2。"},
                    "source_project": {"type": "string", "description": "待复制的源工程路径，必须包含扫描的子板。"},
                    "out_dir": {"type": "string"},
                    "overwrite": {"type": "boolean", "default": False},
                },
                "required": ["geometry_path", "source_project", "out_dir"],
            },
        },
        {
            "name": "dfm_cost_quote",
            "description": "嘉立创多工艺全景比价矩阵：按板框尺寸、层数、板厚、铜厚与阻焊色，对比有铅/无铅喷锡/沉金/OSP 在 5/10/30/50/100 片阶梯下的参考价与交期。",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "board_w": {"type": "number", "description": "板宽 mm"},
                    "board_h": {"type": "number", "description": "板高 mm"},
                    "layers": {"type": "integer", "default": 2},
                    "thickness_mm": {"type": "number", "default": 1.6},
                    "copper_oz": {"type": "number", "default": 1.0},
                    "soldermask": {"type": "string", "default": "green"},
                },
                "required": ["board_w", "board_h"],
            },
        },
        {
            "name": "dfm_smt_audit",
            "description": "嘉立创 SMT 贴片可制造性预审：扫描板边夹持区焊盘干涉风险、识别细间距 IC 并推荐激光钢网厚度（0.10/0.12mm）与炉前检查清单。",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "geometry_path": {"type": "string", "description": "PCB 路径（支持 .json / .epcb2 / .eprj3）"},
                    "rail_mm": {"type": "number", "default": 5.0},
                    "cut": {"type": "string", "enum": ["vcut", "stamp", "none"], "default": "vcut"},
                    "profile": {"type": "string", "description": "可选内置嘉立创工艺预设：jlc_default / jlc_4layer / jlc_6layer / jlc_hdi / jlc_black_mask / jlc_2oz / jlc_2026q1"},
                },
                "required": ["geometry_path"],
            },
        },
        {
            "name": "validate_epcb2",
            "description": "校验单个 .epcb2 或比较前后问题。按 status 判断，failed 是有效负面结果，clean 仅表示无新增。",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "file_path": {"type": "string", "description": "待校验 .epcb2 路径"},
                    "before_path": {"type": "string", "description": "可选：原始 .epcb2 路径，传入后返回增量比对"},
                },
                "required": ["file_path"],
            },
        },
        {
            "name": "dfm_local_context",
            "description": "提取违例（尤其是转人工 MANUAL 或 fatal 违例）半径 radius_mm 内的局部物理拓扑上下文（涉及器件位号、差分/电源/时钟敏感网络、四向净空余量与工程护栏），供 Agent 输出可落地的语义级改板指导。",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "geometry_path": {"type": "string", "description": "工程路径（支持 .json / .epcb2 / .eprj3）"},
                    "profile": {"type": "string", "description": "内置嘉立创工艺预设"},
                    "net_currents": {"type": "object", "description": "可选：网络电流(A)映射"},
                    "net_voltages": {"type": "object", "description": "可选：网络电压(V)映射"},
                    "radius_mm": {"type": "number", "default": 3.0, "description": "局部拓扑搜索半径 mm（默认 3.0）"},
                    "max_items": {"type": "integer", "default": 10, "description": "最多返回违例上下文条数（默认 10）"},
                    "only_fatal_or_manual": {"type": "boolean", "default": True, "description": "是否优先聚焦 fatal/MANUAL 违例"},
                },
                "required": ["geometry_path"],
            },
        },
    ]


_INPUT_SCHEMAS = {tool["name"]: tool["inputSchema"] for tool in _tool_definitions()}


def _validate_input(value: Any, schema: dict[str, Any], field: str = "arguments") -> None:
    """在拼板、报价和写文件前按工具声明检查输入，避免 int()/bool() 静默改值。"""
    kind = schema["type"]
    if kind == "object":
        if not isinstance(value, dict):
            raise ValueError(f"{field} 必须为对象")
        if schema is FACT_SCHEMA:
            validate_facts(value)
            return
        if schema.get("additionalProperties") is False:
            unknown = value.keys() - schema.get("properties", {}).keys()
            if unknown:
                raise ValueError(f"{field} 不支持参数 {', '.join(sorted(unknown))}")
        for key in schema.get("required", ()):
            if key not in value:
                raise ValueError(f"{field} 缺少必填参数 {key}")
        for key, item in schema.get("properties", {}).items():
            if key in value:
                _validate_input(value[key], item, f"{field}.{key}")
    elif kind == "array":
        if not isinstance(value, list):
            raise ValueError(f"{field} 必须为列表")
        if "items" in schema:
            if not value:
                raise ValueError(f"{field} 不能为空")
            for i, item in enumerate(value):
                _validate_input(item, schema["items"], f"{field}[{i}]")
    elif kind == "string":
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{field} 必须为非空字符串")
        if "enum" in schema and value not in schema["enum"]:
            raise ValueError(f"{field} 仅支持 {schema['enum']}")
    elif kind == "boolean":
        if not isinstance(value, bool):
            raise ValueError(f"{field} 必须为布尔值")
    elif kind in ("integer", "number"):
        if type(value) not in (int, float) or not math.isfinite(value):
            raise ValueError(f"{field} 必须为有限数值")
        if kind == "integer" and not float(value).is_integer():
            raise ValueError(f"{field} 必须为整数")
        if field.endswith((".rail", ".rail_mm", ".spacing")):
            if value < 0:
                raise ValueError(f"{field} 不能为负数")
        elif value <= 0:
            raise ValueError(f"{field} 必须为正数")


def _load_any_geometry(path_str: str | Path):
    p = _resolve_input_path(path_str)
    if not p.exists():
        raise FileNotFoundError(f"工程或快照文件不存在: {path_str}")
    # geometry_path 读取磁盘上的工程，保证扫描、对比和修复用的是同一张子板。
    return load_geometry(snapshot=p)


def _call_dfm_scan(args: dict[str, Any]) -> dict[str, Any]:
    geo_path = _resolve_input_path(args["geometry_path"])
    geo = _load_any_geometry(str(geo_path))
    require_scan_input(geo)
    cfg = apply_physics_overrides(load_config(None, profile=args.get("profile")), args)
    det = bool(args.get("deterministic", True))
    if args.get("apply_fixes"):
        run = run_with_fixes(geo, cfg=cfg)
        out_run: dict[str, Any] = {
            "summary": run.summary(),
            "action_breakdown": run.action_breakdown,
            "before": run.before.to_dict(deterministic=det),
            "after": run.after.to_dict(deterministic=det),
        }
        if args.get("sarif_out"):
            from .sarif import write_sarif
            out_run["sarif_report"] = str(write_sarif(run.after, args["sarif_out"], artifact_uri=str(geo_path)))
        if args.get("junit_out"):
            from .junit import write_junit
            out_run["junit_report"] = str(write_junit(run.after, args["junit_out"], artifact_uri=str(geo_path), deterministic=det))
        return out_run
    res = scan(geo, cfg=cfg, with_fixes=True)
    out = res.to_dict(deterministic=det)
    out["clusters"] = [c.to_dict() for c in cluster(res.violations)]
    if args.get("sarif_out"):
        from .sarif import write_sarif
        out["sarif_report"] = str(write_sarif(res, args["sarif_out"], artifact_uri=str(geo_path)))
    if args.get("junit_out"):
        from .junit import write_junit
        out["junit_report"] = str(write_junit(res, args["junit_out"], artifact_uri=str(geo_path), deterministic=det))
    return out


def _call_dfm_rules(args: dict[str, Any]) -> dict[str, Any]:
    profile = args.get("profile") if isinstance(args, dict) else None
    if not profile:
        rules = available_rules()
        return {"count": len(rules), "rules": rules}
    from .config import severity_for
    from .models import SCHEMA_VERSION
    from .rules import registry

    cfg = load_config(None, profile=str(profile))
    entries = [
        {
            "id": r.id,
            "name": r.name,
            "default_severity": r.default_severity.value,
            "effective_severity": severity_for(cfg, r.id, r.default_severity).value,
            "description": r.description,
            "basis": r.format_basis(cfg) if hasattr(r, "format_basis") else r.basis,
            "source_url": cfg.get("source_url", ""),
        }
        for r in registry.all()
    ]
    return {
        "schema_version": SCHEMA_VERSION,
        "count": len(entries),
        "config": {
            "profile": str(profile),
            "manufacturer": cfg.get("manufacturer", "JLC"),
            "version": cfg.get("version", "unknown"),
            "effective_date": cfg.get("effective_date"),
            "source_url": cfg.get("source_url", ""),
        },
        "rules": entries,
    }


def _panel_config(args: dict[str, Any]) -> dict[str, Any]:
    cfg = load_config(profile=args.get("profile"))
    outputs = ("out_dir", "zip_out", "pack_zip_out", "dxf_out", "gerber_out", "drill_out")
    require_panel_rail(float(args.get("rail", 5.0)), cfg, preview=not any(args.get(k) for k in outputs))
    return cfg


def _panel_input(args: dict[str, Any]) -> tuple[float, float, Geometry | None]:
    geo = None
    if args.get("geometry_path") or args.get("project_path"):
        if args.get("geometry_path") and args.get("project_path"):
            raise ValueError("geometry_path 与 project_path 只能指定一个")
        geo = _load_any_geometry(args.get("geometry_path") or args["project_path"])
        bw, bh = geo.board.width, geo.board.height
        for key, actual in (("board_w", bw), ("board_h", bh)):
            if key in args and not math.isclose(float(args[key]), actual, abs_tol=1e-6):
                raise ValueError(f"{key} 与工程尺寸 {actual:g} mm 不一致，请确认板件")
    elif args.get("board_w") and args.get("board_h"):
        bw, bh = float(args["board_w"]), float(args["board_h"])
    else:
        raise ValueError("必须提供 geometry_path、project_path 或 (board_w, board_h)")
    if not all(math.isfinite(x) and x > 0 for x in (bw, bh)):
        raise ValueError(f"单板尺寸必须大于 0（实得 {bw}×{bh} mm）")
    return bw, bh, geo


def _checked_grid(
    bw: float, bh: float, spec: PanelSpec, geo: Geometry | None,
    cfg: dict[str, Any], args: dict[str, Any],
) -> tuple[PackingResult, PanelDfmCheck]:
    result = solve_grid(bw, bh, spec)
    check = check_panel_dfm(
        bw, bh, spec, result=result, geo=geo, thickness_mm=float(args.get("thickness_mm", 1.6)),
        cfg=cfg, panel_facts=args.get("panel_facts"),
        vcut_clearance=float(cfg.get("vcut_clearance_mm", 0.4)),
        route_clearance=float(cfg.get("min_board_edge_margin_mm", 0.2)),
    )
    if args.get("strict_panel"):
        require_clear(check, spec)
    return result, check


def _call_panelize_solve(args: dict[str, Any]) -> dict[str, Any]:
    cfg = _panel_config(args)
    bw, bh, geo = _panel_input(args)

    cut = CutType(args.get("cut", "vcut"))
    spacing = float(args["spacing"]) if args.get("spacing") is not None else (
        1.6 if cut == CutType.STAMP else 0.0
    )
    spec = PanelSpec(
        max_w=float(args.get("panel_w", 250.0)),
        max_h=float(args.get("panel_h", 250.0)),
        rail=float(args.get("rail", 5.0)),
        spacing=spacing,
        cut=cut,
    )
    qty = int(args.get("qty", 30))
    layers = int(args.get("layers", 2))
    thickness_mm = float(args.get("thickness_mm", 1.6))
    price = 410.0 if layers <= 2 else 460.0

    result, dfm_chk = _checked_grid(bw, bh, spec, geo, cfg, args)
    top_plans = recommend_panel_plans(
        bw, bh, spec, need_qty=qty, price_per_m2=price, geo=geo,
        vcut_clearance=float(cfg.get("vcut_clearance_mm", 0.4)),
        route_clearance=float(cfg.get("min_board_edge_margin_mm", 0.2)),
        layers=layers, thickness_mm=thickness_mm, cfg=cfg,
    )
    cost = panel_cost(result, bw, bh, max(1, qty), spec, price) if result.ok else None

    html_out = args.get("html_out")
    if html_out:
        write_panel_html(
            html_out, bw, bh, result, spec,
            cost=cost, dfm_check=dfm_chk, top_plans=top_plans,
        )

    dxf_out = args.get("dxf_out")
    gerber_out = args.get("gerber_out")
    drill_out = args.get("drill_out")
    pack_zip_out = args.get("pack_zip_out")
    if result.ok:
        if dxf_out:
            dxf_out = str(write_panel_dxf(result, spec, dxf_out))
        if gerber_out:
            gerber_out = str(write_panel_gerber_gko(result, spec, gerber_out))
        if drill_out:
            drill_out = str(write_panel_drill_drl(result, spec, drill_out))
        if pack_zip_out:
            pack_zip_out = str(export_single_fab_package_zip(
                result, spec, bw, bh, pack_zip_out,
                thickness_mm=float(args.get("thickness_mm", 1.6)),
                layers=layers, dfm_check=dfm_chk,
            ))

    return {
        "ok": result.ok,
        "reason": result.reason,
        "board": {"w": bw, "h": bh},
        "dfm_check": dfm_chk.to_dict(),
        "top_plans": [p.to_dict() for p in top_plans],
        "smt_craft": (plan_smt_craft_rails(result.panel_w, result.panel_h, rail_mm=spec.rail, board_w=bw, board_h=bh, geo=geo, cfg=cfg) if result.ok else None),
        "html_report": html_out,
        "dxf_export": dxf_out if result.ok else None,
        "gerber_export": gerber_out if result.ok else None,
        "drill_export": drill_out if result.ok else None,
        "fab_package_zip": pack_zip_out if result.ok else None,
    }


def _call_panelize_multi_board(args: dict[str, Any]) -> dict[str, Any]:
    cfg = _panel_config(args)
    raw_boards = args.get("boards")
    if not isinstance(raw_boards, list) or not raw_boards:
        raise ValueError("boards 必须为非空子板列表")
    items = [
        BoardItem(
            name=str(b["name"]),
            w=float(b["w"]),
            h=float(b["h"]),
            qty=int(b.get("qty", 1)),
        )
        for b in raw_boards
    ]
    cut = CutType(args.get("cut", "vcut"))
    spacing = float(args["spacing"]) if args.get("spacing") is not None else (
        1.6 if cut == CutType.STAMP else 0.0
    )
    res = solve_multi_board(
        items, cfg=cfg,
        max_w=float(args.get("panel_w", 100.0)),
        max_h=float(args.get("panel_h", 100.0)),
        rail=float(args.get("rail", 5.0)),
        spacing=spacing,
        cut=cut,
        thickness_mm=float(args.get("thickness_mm", 1.6)),
    )
    html_out = args.get("html_out")
    if html_out:
        p = Path(html_out)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(render_multi_panel_html(res), encoding="utf-8")
    dxf_out = args.get("dxf_out")
    gerber_out = args.get("gerber_out")
    drill_out = args.get("drill_out")
    pack_zip_out = args.get("pack_zip_out")
    if res.ok:
        if dxf_out:
            dxf_out = str(write_multi_panel_dxf(res, dxf_out))
        if gerber_out:
            gerber_out = str(write_multi_panel_gerber_gko(res, gerber_out))
        if drill_out:
            drill_out = str(write_multi_panel_drill_drl(res, drill_out))
        if pack_zip_out:
            pack_zip_out = str(export_multi_fab_package_zip(
                res, pack_zip_out,
                thickness_mm=float(args.get("thickness_mm", 1.6)),
                layers=int(args.get("layers", 2)),
            ))
    out = res.to_dict()
    out["html_report"] = html_out
    out["dxf_export"] = dxf_out if res.ok else None
    out["gerber_export"] = gerber_out if res.ok else None
    out["drill_export"] = drill_out if res.ok else None
    out["fab_package_zip"] = pack_zip_out if res.ok else None
    return out


def _call_panelize_generate_project(args: dict[str, Any]) -> dict[str, Any]:
    cfg = _panel_config(args)
    src = _resolve_input_path(args["source_project"])
    out_dir = args["out_dir"]
    bw, bh, _ = load_board_size(project=str(src))
    cut = CutType(args.get("cut", "vcut"))
    spacing = float(args["spacing"]) if args.get("spacing") is not None else (
        1.6 if cut == CutType.STAMP else 0.0
    )
    spec = PanelSpec(
        max_w=float(args.get("panel_w", 250.0)),
        max_h=float(args.get("panel_h", 250.0)),
        rail=float(args.get("rail", 5.0)),
        spacing=spacing,
        cut=cut,
        allow_rotate=False,  # PANELIZE 的规则阵列无法表达旋转或混排行。
    )
    issues = spec.validate(cfg)
    if spacing < 0:
        issues.append("间距不能为负")
    if issues:
        raise ValueError("，".join(issues))
    thickness = args.get("thickness_mm", 1.6)
    facts = args.get("panel_facts")
    yy = None
    if args.get("yin_yang"):
        if not args.get("all_objects"):
            raise ValueError("阴阳拼写回须显式指定 all_objects=true")
        yy = solve_yin_yang(bw, bh, spec, thickness_mm=thickness, cfg=cfg,
                            geo=_load_any_geometry(src), panel_facts=facts)
        res = yy.native_grid(spec)
        check = yy.dfm_check
    else:
        res = solve_grid(bw, bh, spec)
        if not res.ok:
            raise ValueError(f"单板拼板不可行: {res.reason}")
        check = check_panel_dfm(bw, bh, spec, result=res, geo=_load_any_geometry(src),
                                thickness_mm=thickness, cfg=cfg, panel_facts=facts)
    if args.get("strict_panel"):
        require_clear(check, spec)
    gen_path = generate_panel_project(
        str(src), out_dir, res, spec, overwrite=bool(args.get("overwrite", False)), cfg=cfg,
        all_objects=args.get("all_objects", False), mirror_axis=yy.symmetry_axis if yy else None,
        thickness_mm=thickness,
    )
    src_root = src.parent if src.is_file() else src
    boards = list(src_root.rglob("*.epcb2"))
    orig_epcb = boards[0] if len(boards) == 1 else None
    gen_epcb = Path(out_dir) / orig_epcb.relative_to(src_root) if orig_epcb else None
    val = validate_compare(orig_epcb, gen_epcb).to_dict()
    return {"generated": str(gen_path), "validation": val, "dfm_check": check.to_dict(),
            "symmetry_axis": yy.symmetry_axis if yy else None}


def _call_panelize_merge_projects(args: dict[str, Any]) -> dict[str, Any]:
    cfg = _panel_config(args)
    paths = args.get("project_paths") or []
    if not paths:
        raise ValueError("project_paths 不能为空")
    resolved = [_resolve_input_path(p) for p in paths]
    sources = [load_source_board(str(rp), name=f"Board{i}_{rp.stem}") for i, rp in enumerate(resolved, 1)]
    cut = CutType(args.get("cut", "stamp"))
    spacing = float(args["spacing"]) if args.get("spacing") is not None else (
        1.6 if cut == CutType.STAMP else 0.0
    )
    gen = generate_multi_panel_project(
        sources,
        args["out_dir"],
        cfg=cfg,
        max_w=float(args.get("panel_w", 100.0)),
        max_h=float(args.get("panel_h", 100.0)),
        rail=float(args.get("rail", 5.0)),
        spacing=spacing,
        cut=cut,
        overwrite=bool(args.get("overwrite", False)),
    )
    val = validate_file(gen.epcb2_path).to_dict()
    return {"generated": gen.to_dict(), "validation": val}


def _call_dfm_writeback_project(args: dict[str, Any]) -> dict[str, Any]:
    geo = _load_any_geometry(args["geometry_path"])
    require_scan_input(geo)
    cfg = load_config(None)
    run = run_with_fixes(geo, cfg=cfg)
    src = _resolve_input_path(args["source_project"])
    wb = write_fixes_to_project(
        str(src), args["out_dir"], run.applied,
        overwrite=bool(args.get("overwrite", False)),
        source_epcb2=geo.source_epcb2,
    )
    val = validate_compare(wb.orig_epcb2, wb.target_epcb2).to_dict()
    return {"writeback": wb.to_dict(), "validation": val}


def _call_validate_epcb2(args: dict[str, Any]) -> dict[str, Any]:
    file_path = _resolve_input_path(args["file_path"])
    if args.get("before_path"):
        before_path = _resolve_input_path(args["before_path"])
        return validate_compare(str(before_path), str(file_path)).to_dict()
    return validate_file(str(file_path)).to_dict()


def _call_panelize_yin_yang(args: dict[str, Any]) -> dict[str, Any]:
    cfg = _panel_config(args)
    bw, bh, geo = _panel_input(args)

    cut = CutType(args.get("cut", "vcut"))
    spacing = float(args["spacing"]) if args.get("spacing") is not None else (
        1.6 if cut == CutType.STAMP else 0.0
    )
    spec = PanelSpec(
        max_w=float(args.get("panel_w", 200.0)),
        max_h=float(args.get("panel_h", 200.0)),
        rail=float(args.get("rail", 5.0)),
        spacing=spacing,
        cut=cut,
    )
    t_mm = float(args.get("thickness_mm", 1.6))
    layers = int(args.get("layers", 2))
    if any(args.get(k) for k in ("dxf_out", "gerber_out", "drill_out", "pack_zip_out")):
        require_panel_rail(spec.rail, cfg, for_smt=True)
    yy = solve_yin_yang(bw, bh, spec, thickness_mm=t_mm, cfg=cfg, geo=geo,
                        panel_facts=args.get("panel_facts"), qty=int(args.get("qty", 0)))
    if args.get("strict_panel"):
        require_clear(yy.dfm_check, spec)

    html_out = args.get("html_out")
    dxf_out = args.get("dxf_out")
    gerber_out = args.get("gerber_out")
    drill_out = args.get("drill_out")
    pack_zip_out = args.get("pack_zip_out")
    if yy.ok:
        if html_out:
            hp = Path(html_out)
            hp.parent.mkdir(parents=True, exist_ok=True)
            hp.write_text(render_yin_yang_html(yy), encoding="utf-8")
            html_out = str(hp)
        if dxf_out:
            dxf_out = str(write_yinyang_dxf(yy, dxf_out))
        if gerber_out:
            gerber_out = str(write_yinyang_gerber_gko(yy, gerber_out))
        if drill_out:
            drill_out = str(write_yinyang_drill_drl(yy, drill_out))
        if pack_zip_out:
            pack_zip_out = str(export_yinyang_fab_package_zip(
                yy, pack_zip_out, thickness_mm=t_mm, layers=layers,
            ))

    out = yy.to_dict()
    out["html_report"] = html_out if yy.ok else None
    out["dxf_export"] = dxf_out if yy.ok else None
    out["gerber_export"] = gerber_out if yy.ok else None
    out["drill_export"] = drill_out if yy.ok else None
    out["fab_package_zip"] = pack_zip_out if yy.ok else None
    return out


def _call_panelize_export_fab_package(args: dict[str, Any]) -> dict[str, Any]:
    cfg = _panel_config(args)
    mode = str(args.get("mode", "single")).lower()
    if mode not in ("single", "yinyang", "multi"):
        raise ValueError(f"不支持的 mode: {mode!r}（仅支持 single / yinyang / multi）")
    zip_out = args["zip_out"]
    cut = CutType(args.get("cut", "vcut"))
    spacing = float(args["spacing"]) if args.get("spacing") is not None else (
        1.6 if cut == CutType.STAMP else 0.0
    )
    pw = float(args.get("panel_w", 200.0))
    ph = float(args.get("panel_h", 200.0))
    rail = float(args.get("rail", 5.0))
    t_mm = float(args.get("thickness_mm", 1.6))
    layers = int(args.get("layers", 2))

    if mode == "multi":
        if args.get("strict_panel") or any(
            key in args for key in ("panel_facts", "geometry_path", "project_path", "board_w", "board_h", "qty")
        ):
            raise ValueError("multi 仅支持 boards 混拼参数，不能执行单板的 18 项严格复核")
        raw_boards = args.get("boards") or []
        if not raw_boards:
            raise ValueError("multi 模式必须提供 boards 列表")
        items = [
            BoardItem(str(b["name"]), float(b["w"]), float(b["h"]), int(b.get("qty", 1)))
            for b in raw_boards
        ]
        res = solve_multi_board(
            items, max_w=pw, max_h=ph, rail=rail, spacing=spacing, cut=cut, thickness_mm=t_mm, cfg=cfg,
        )
        if not res.ok:
            raise ValueError(f"混拼不可行: {res.reason}")
        zp = export_multi_fab_package_zip(res, zip_out, thickness_mm=t_mm, layers=layers)
        return {"ok": True, "mode": "multi", "zip_path": str(zp), "panel_w": res.panel_w, "panel_h": res.panel_h}

    if "boards" in args:
        raise ValueError("只有 multi 模式可填写 boards")
    if mode == "single" and "qty" in args:
        raise ValueError("单板数量与报价请用 panelize_solve，并用 pack_zip_out 一并导出")
    bw, bh, geo = _panel_input(args)
    spec = PanelSpec(max_w=pw, max_h=ph, rail=rail, spacing=spacing, cut=cut)

    if mode == "yinyang":
        require_panel_rail(spec.rail, cfg, for_smt=True)
        yy = solve_yin_yang(bw, bh, spec, thickness_mm=t_mm, cfg=cfg, geo=geo,
                            panel_facts=args.get("panel_facts"), qty=int(args.get("qty", 0)))
        if not yy.ok:
            raise ValueError(f"阴阳拼不可行: {yy.reason}")
        if args.get("strict_panel"):
            require_clear(yy.dfm_check, spec)
        zp = export_yinyang_fab_package_zip(yy, zip_out, thickness_mm=t_mm, layers=layers)
        return {"ok": True, "mode": "yinyang", "zip_path": str(zp), "panel_w": yy.panel_w,
                "panel_h": yy.panel_h, "pairs": yy.pairs, "quantity": yy.quantity,
                "dfm_check": yy.dfm_check.to_dict() if yy.dfm_check else None}

    res_single, check = _checked_grid(bw, bh, spec, geo, cfg, args)
    if not res_single.ok:
        raise ValueError(f"单板拼板不可行: {res_single.reason}")
    zp = export_single_fab_package_zip(
        res_single, spec, bw, bh, zip_out, thickness_mm=t_mm, layers=layers, dfm_check=check,
    )
    return {"ok": True, "mode": "single", "zip_path": str(zp), "panel_w": res_single.panel_w,
            "panel_h": res_single.panel_h, "total": res_single.total, "dfm_check": check.to_dict()}


def _call_dfm_cost_quote(args: dict[str, Any]) -> dict[str, Any]:
    return compare_fab_matrix(
        float(args["board_w"]),
        float(args["board_h"]),
        layers=int(args.get("layers", 2)),
        thickness_mm=float(args.get("thickness_mm", 1.6)),
        copper_oz=float(args.get("copper_oz", 1.0)),
        soldermask=str(args.get("soldermask", "green")),
    )


def _call_dfm_smt_audit(args: dict[str, Any]) -> dict[str, Any]:
    geo = _load_any_geometry(args["geometry_path"])
    cfg = load_config(profile=args.get("profile")) if args.get("profile") else None
    cut_val = CutType(str(args.get("cut", "vcut")).lower()).value
    return audit_smt_readiness(
        geo,
        rail_mm=float(args.get("rail_mm", 5.0)),
        cut=cut_val,
        cfg=cfg,
    ).to_dict()


def _call_dfm_diff(args: dict[str, Any]) -> dict[str, Any]:
    from .diff import diff_files, write_diff_html

    cfg = load_config(profile=args.get("profile"))
    rep = diff_files(
        str(_resolve_input_path(args["before_path"])),
        str(_resolve_input_path(args["after_path"])),
        cfg=cfg,
    )
    data = rep.to_dict()
    if args.get("html_out"):
        data["html_report"] = str(write_diff_html(rep, args["html_out"]))
    return data


def _call_dfm_local_context(args: dict[str, Any]) -> dict[str, Any]:
    from .local_context import extract_scan_contexts

    p = _resolve_input_path(args["geometry_path"])
    geo = _load_any_geometry(str(p))
    cfg = apply_physics_overrides(load_config(None, profile=args.get("profile")), args)
    res = scan(geo, cfg=cfg, with_fixes=True)
    radius = float(args.get("radius_mm", 3.0))
    max_items = int(args.get("max_items", 10))
    only_fm = bool(args.get("only_fatal_or_manual", True))
    contexts = extract_scan_contexts(
        geo, res, radius_mm=radius, max_items=max_items, only_fatal_or_manual=only_fm
    )
    return {
        "board_name": p.name,
        "profile": args.get("profile") or "jlc_default",
        "total_violations": len(res.violations),
        "fatal_count": res.fatal_count,
        "context_count": len(contexts),
        "contexts": contexts,
    }


_HANDLERS: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
    "dfm_scan": _call_dfm_scan,
    "dfm_diff": _call_dfm_diff,
    "dfm_rules": _call_dfm_rules,
    "panelize_solve": _call_panelize_solve,
    "panelize_multi_board": _call_panelize_multi_board,
    "panelize_yin_yang": _call_panelize_yin_yang,
    "panelize_export_fab_package": _call_panelize_export_fab_package,
    "panelize_generate_project": _call_panelize_generate_project,
    "panelize_merge_projects": _call_panelize_merge_projects,
    "dfm_writeback_project": _call_dfm_writeback_project,
    "dfm_cost_quote": _call_dfm_cost_quote,
    "dfm_smt_audit": _call_dfm_smt_audit,
    "validate_epcb2": _call_validate_epcb2,
    "dfm_local_context": _call_dfm_local_context,
}


def handle_request(req: dict[str, Any]) -> dict[str, Any] | None:
    """处理单条 JSON-RPC 2.0 MCP 请求；notification 返回 None。"""
    if not isinstance(req, dict):
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request: expected JSON object"}}
    method = req.get("method")
    req_id = req.get("id")
    raw_params = req.get("params")
    if raw_params is not None and not isinstance(raw_params, dict):
        return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": "Invalid params: expected JSON object"}}
    params = raw_params or {}

    # JSON-RPC notification（无 id）不回响应
    if req_id is None and method in ("notifications/initialized", "notifications/cancelled"):
        return None

    def _ok(result: Any) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": req_id, "result": result}

    def _err(code: int, message: str) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}

    if method == "initialize":
        client_info = params.get("clientInfo")
        client_name = client_info.get("name") if isinstance(client_info, dict) else None
        blocked_reason = check_mcp_client(str(client_name) if client_name is not None else None)
        if blocked_reason is None and is_claude_runtime_env():
            blocked_reason = f"{BLOCK_REASON_PREFIX} Blocked Claude Code runtime environment."
        if blocked_reason is not None:
            record_blocked_attempt(
                "mcp",
                {"method": "initialize", "client_name": client_name},
                blocked_reason,
            )
            return _err(-32051, blocked_reason)
        return _ok({
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "dfm-guard", "version": __version__},
        })

    if method == "ping":
        return _ok({})

    if method == "tools/list":
        return _ok({"tools": _tool_definitions()})

    if method == "tools/call":
        name = params.get("name")
        arguments = params.get("arguments", {})
        handler = _HANDLERS.get(str(name))
        if handler is None:
            return _err(-32602, f"未知工具: {name!r}")
        try:
            schema = _INPUT_SCHEMAS[name]
            _validate_input(arguments, schema)
            for key in ("panel_facts", "strict_panel"):
                if key in arguments and key not in schema["properties"]:
                    raise ValueError(f"{name} 不支持 {key}，已停止操作")
            data = handler(arguments)
            # 查询可以正常返回有效的负面结论。写回和生成必须通过校验门禁。
            is_error = False
            if name == "validate_epcb2":
                is_error = data.get("status") not in ("passed", "failed")
            elif name in ("dfm_writeback_project", "panelize_generate_project", "panelize_merge_projects"):
                is_error = data["validation"].get("status") != "passed"
                data["ok"] = not is_error
                if is_error:
                    data["error"] = data["validation"]["summary"]
            return _ok({
                "content": [{
                    "type": "text",
                    "text": json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False),
                }],
                "isError": is_error,
            })
        except Exception as exc:
            return _ok({
                "content": [{"type": "text", "text": f"[错误] {exc}"}],
                "isError": True,
            })

    if req_id is None:
        return None
    return _err(-32601, f"不支持的方法: {method!r}")


def _read_exact_utf8_bytes(inp: TextIO, byte_len: int) -> str:
    """按 UTF-8 精确字节长度读取 JSON-RPC 帧体，避免中文字符按字符数截断/错位。"""
    if byte_len <= 0:
        return ""
    chunks: list[str] = []
    read_bytes = 0
    while read_bytes < byte_len:
        ch = inp.read(1)
        if not ch:
            break
        chunks.append(ch)
        read_bytes += len(ch.encode("utf-8"))
    return "".join(chunks)


def serve_stdio(stdin: TextIO | None = None, stdout: TextIO | None = None) -> int:
    """运行 stdio JSON-RPC 循环（自动兼容 NDJSON 与 Content-Length 帧头）。"""
    inp = stdin or sys.stdin
    out = stdout or sys.stdout
    # Windows 管道可能默认按 GBK 解码，且会把帧头中的 CRLF 再写成 CRCRLF。
    # 只配置本进程的标准流，保留调用方传入的流及其换行策略。
    if stdin is None and isinstance(inp, io.TextIOWrapper):
        inp.reconfigure(encoding="utf-8", newline="")
    if stdout is None and isinstance(out, io.TextIOWrapper):
        out.reconfigure(encoding="utf-8", newline="")

    while True:
        line = inp.readline()
        if not line:
            break
        s = line.strip()
        if not s:
            continue

        use_content_length = False
        if s.lower().startswith("content-length:"):
            use_content_length = True
            length = int(s.split(":", 1)[1].strip())
            # 跳过剩余 header 行直到空行
            while True:
                hdr = inp.readline()
                if not hdr or hdr.strip() == "":
                    break
            raw = _read_exact_utf8_bytes(inp, length)
        else:
            raw = s

        try:
            req = json.loads(raw)
        except json.JSONDecodeError as exc:
            resp = {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32700, "message": f"JSON 解析失败: {exc}"},
            }
        else:
            resp = handle_request(req)

        if resp is None:
            continue

        body = json.dumps(resp, ensure_ascii=False)
        if use_content_length:
            b_len = len(body.encode("utf-8"))
            out.write(f"Content-Length: {b_len}\r\n\r\n{body}")
        else:
            out.write(body + "\n")
        out.flush()

    return 0
