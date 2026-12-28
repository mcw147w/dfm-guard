"""dfm-guard 命令行入口。

用法：
  dfm-guard scan --geometry cases/case1_clearance/extracted.json --out out/case1
  dfm-guard scan --geometry ... --apply --out out/case1
  dfm-guard run case1_clearance --apply --out out/case1
  dfm-guard ci --geometry ... --out out/ci
  dfm-guard rules
  dfm-guard explain clearance_pad_pad
  dfm-guard doctor
  dfm-guard version
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .config import ConfigError, apply_physics_overrides, load_config, parse_net_value_pairs
from .extractor import ExtractError, LcedaCli, load_geometry, require_scan_input
from .pipeline import run_with_fixes
from .reporter import write_fix_run, write_html, write_json
from .scanner import available_rules, scan


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="dfm-guard",
        description="嘉立创产线工艺边界的板级可制造性（DFM）预检",
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    # ---- scan ----
    s = sub.add_parser("scan", help="扫描工程并生成违例清单与报告")
    src = s.add_mutually_exclusive_group(required=True)
    src.add_argument("--geometry", metavar="JSON", help="离线几何快照（extracted.json）")
    src.add_argument("--project", metavar="EPRJ3", help=".eprj3 工程路径（需装桌面客户端）")
    s.add_argument("--config", default=None, help="工艺配置文件（默认 config/jlc_default.yaml）")
    s.add_argument("--profile", default=None,
                   help="内置嘉立创工艺预设：jlc_default / jlc_4layer / jlc_6layer / jlc_hdi / jlc_black_mask / jlc_2oz")
    s.add_argument("--out", default="out", help="输出目录（默认 out/）")
    s.add_argument("--only", default=None, help="只跑这些规则，逗号分隔")
    s.add_argument("--skip", default=None, help="跳过这些规则，逗号分隔")
    s.add_argument("--no-fix", action="store_true", help="不生成修复方案")
    s.add_argument("--apply", action="store_true", help="应用可自动修复项并复验（before/after）")
    s.add_argument("--dry-run", action="store_true", help="配合 --apply 使用：仅预览每条修复的变更量与安全回滚结果，禁止 --write-project 落盘")
    s.add_argument(
        "--source-project", metavar="EPRJ3", default=None,
        help="配合 --geometry --apply --write-project 使用，指定被复制的源 .eprj3 工程",
    )
    s.add_argument(
        "--write-project", metavar="DIR", default=None,
        help="将安全修复子集（走线宽/过孔外径与位移/独立焊盘/拼板间距）copy-first 写回新工程目录",
    )
    s.add_argument(
        "--overwrite", action="store_true",
        help="允许覆盖已存在的 --write-project 输出工程目录",
    )
    s.add_argument("--json", action="store_true", help="把机器可读结果打印到 stdout")
    s.add_argument("--quiet", action="store_true", help="不打印摘要")
    s.add_argument(
        "--ui", action="store_true",
        help="以终端仪表盘形式输出（含聚类与成本），需要 TTY 才能上色",
    )
    s.add_argument(
        "--no-color", action="store_true", help="禁用 ANSI 颜色",
    )
    s.add_argument(
        "--deterministic", action="store_true",
        help="确定性输出：省略耗时等运行态字段，同一输入两次扫描产出逐字节相同的 JSON",
    )
    s.add_argument("--sarif", metavar="SARIF", default=None, help="导出行业标准 SARIF v2.1.0 报告（原生接入 GitHub Code Scanning）")
    s.add_argument("--junit", metavar="XML", default=None, help="导出 JUnit XML 报告（原生接入 GitLab CI / Jenkins / GitHub Actions）")
    s.add_argument("--baseline", metavar="JSON", default=None, help="指定基线快照文件（.dfm-baseline.json），抑制存量违例并仅门禁新增问题")
    s.add_argument("--fail-on", choices=["fatal", "new", "new-fatal", "all"], default="fatal", help="退出码门禁策略：fatal(默认) | new(有新增违例即红) | new-fatal(仅新增致命红) | all")
    s.add_argument("--smt-audit", action="store_true", help="附加嘉立创 SMT 贴片可制造性预审（夹持区避让、细间距钢网厚度推荐与炉前清单）")
    s.add_argument("--rules-dir", metavar="DIR", default=None, help="可选：动态加载本地自定义 Rule 子类目录（不修改内置 15 条规则）")
    s.add_argument("--net-current", action="append", default=None, metavar="NET=A", help="可选：声明网络电流(A)触发 IPC-2221 载流查表，如 VBAT=2.0,5V=1.5（可多次指定）")
    s.add_argument("--net-voltage", action="append", default=None, metavar="NET=V", help="可选：声明网络电压(V)触发 IPC-2221B 电压间距查表，如 HV_48V=48,GND=0（可多次指定）")
    s.add_argument("--temp-rise", type=float, default=None, metavar="C", help="可选：IPC-2221 载流允许温升 ℃（覆盖配置默认值）")
    s.add_argument("--surface-class", choices=["B1", "B2", "B4"], default=None, help="可选：IPC-2221B 导体类别（B4 阻焊外层 / B2 裸铜外层 / B1 内层）")
    s.add_argument("--exe", default=None, help="lceda-pro 可执行文件路径")

    # ---- run（案例快捷方式）----
    r = sub.add_parser("run", help="跑一个内置案例：run <case> [--apply]")
    r.add_argument("case", help="case 名称或路径，如 case1_clearance")
    r.add_argument("--config", default=None)
    r.add_argument("--out", default=None, help="默认 out/<case>")
    r.add_argument("--only", default=None)
    r.add_argument("--skip", default=None)
    r.add_argument("--no-fix", action="store_true")
    r.add_argument("--apply", action="store_true")
    r.add_argument("--json", action="store_true")
    r.add_argument("--quiet", action="store_true")
    r.add_argument(
        "--deterministic", action="store_true",
        help="确定性输出：省略耗时等运行态字段（CI 回归 diff 用）",
    )

    # ---- ci ----
    c = sub.add_parser("ci", help="CI 门禁：有 fatal 时返回 1")
    csrc = c.add_mutually_exclusive_group(required=True)
    csrc.add_argument("--geometry", metavar="JSON")
    csrc.add_argument("--project", metavar="EPRJ3")
    c.add_argument("--config", default=None)
    c.add_argument("--profile", default=None,
                   help="内置嘉立创工艺预设：jlc_default / jlc_4layer / jlc_6layer / jlc_hdi / jlc_black_mask / jlc_2oz")
    c.add_argument("--out", default="out/ci")
    c.add_argument("--only", default=None)
    c.add_argument("--skip", default=None)
    c.add_argument("--json", action="store_true")
    c.add_argument(
        "--deterministic", action="store_true",
        help="确定性输出：省略耗时等运行态字段（CI 回归 diff 用）",
    )
    c.add_argument("--sarif", metavar="SARIF", default=None, help="导出 SARIF v2.1.0 报告供 GitHub Code Scanning 展示")
    c.add_argument("--junit", metavar="XML", default=None, help="导出 JUnit XML 报告供 GitLab CI / Jenkins / GitHub Actions 展示")
    c.add_argument("--baseline", metavar="JSON", default=None, help="指定基线快照文件抑制存量违例")
    c.add_argument("--fail-on", choices=["fatal", "new", "new-fatal", "all"], default="fatal", help="退出码门禁策略")
    c.add_argument("--rules-dir", metavar="DIR", default=None, help="可选：动态加载本地自定义 Rule 子类目录（不修改内置 15 条规则）")
    c.add_argument("--net-current", action="append", default=None, metavar="NET=A", help="可选：声明网络电流(A)触发 IPC-2221 载流查表")
    c.add_argument("--net-voltage", action="append", default=None, metavar="NET=V", help="可选：声明网络电压(V)触发 IPC-2221B 电压间距查表")
    c.add_argument("--temp-rise", type=float, default=None, metavar="C", help="可选：IPC-2221 载流允许温升 ℃")
    c.add_argument("--surface-class", choices=["B1", "B2", "B4"], default=None, help="可选：IPC-2221B 导体类别（B1/B2/B4）")
    c.add_argument("--exe", default=None)

    # ---- fix（无人闭环：扫描 -> 事务安全修复 -> 写回副本 -> 官方校验 -> 复扫对比）----
    fx = sub.add_parser("fix", help="无人闭环一键修复：扫描 -> 事务安全修复 -> copy-first 写回 -> 官方格式校验 -> 磁盘复扫 diff")
    fx.add_argument("--project", required=True, metavar="EPRJ3", help="源 .eprj3 工程路径")
    fx.add_argument("--geometry", default=None, metavar="JSON", help="可选：覆盖离线几何快照路径（默认离线解析源工程 .epcb2）")
    fx.add_argument("--out", required=True, metavar="DIR", help="输出目录（生成 fixed_project/ + diff.html + fix_summary.json）")
    fx.add_argument("--config", default=None, help="工艺配置文件")
    fx.add_argument("--profile", default=None, help="内置嘉立创工艺预设")
    fx.add_argument("--overwrite", action="store_true", help="允许覆盖已存在的输出工程目录")
    fx.add_argument("--json", action="store_true", help="输出结构化 JSON")
    fx.add_argument("--exe", default=None, help="官方格式校验器路径（优先于 LCEDA_EXE）")
    fx.add_argument("--quiet", action="store_true", help="静默模式")

    # ---- diff（改板前后对比）----
    df = sub.add_parser("diff", help="对比改板前后的 DFM 违例增减、回归与 100×100 特价框变化（支持 .json/.epcb2/.eprj3）")
    df.add_argument("before", help="改板前文件（.json / .epcb2 / .eprj3）")
    df.add_argument("after", help="改板后文件（.json / .epcb2 / .eprj3）")
    df.add_argument("--config", default=None, help="工艺配置文件")
    df.add_argument("--profile", default=None, help="内置嘉立创工艺预设")
    df.add_argument("--only", default=None, help="只跑这些规则，逗号分隔")
    df.add_argument("--skip", default=None, help="跳过这些规则，逗号分隔")
    df.add_argument("--html", metavar="HTML", default=None, help="写出独立单文件 HTML 对比报告")
    df.add_argument("--json", action="store_true", help="输出结构化 JSON")
    df.add_argument("--quiet", action="store_true", help="静默模式（仅返回退出码）")

    # ---- rules / explain ----
    rl = sub.add_parser("rules", help="列出全部已注册规则（支持 --profile 与 --json 导出规则注册表）")
    rl.add_argument("--config", default=None, help="工艺配置文件")
    rl.add_argument("--profile", default=None, help="内置嘉立创工艺预设")
    rl.add_argument("--rules-dir", metavar="DIR", default=None, help="可选：附带列出本地自定义规则目录中的扩展规则")
    rl.add_argument("--json", action="store_true", help="输出机器可读 JSON 规则注册表")
    e = sub.add_parser("explain", help="解释一条规则")
    e.add_argument("rule_id")

    # ---- coverage ----
    cov = sub.add_parser(
        "coverage", help="披露本次输入能吃满多少条规则（缺字段的规则不会触发）"
    )
    vsrc = cov.add_mutually_exclusive_group(required=True)
    vsrc.add_argument("--geometry", metavar="JSON")
    vsrc.add_argument("--project", metavar="EPRJ3")
    cov.add_argument("--exe", default=None)

    # ---- doctor / version ----
    d = sub.add_parser("doctor", help="环境自检（CLI 是否可用）")
    d.add_argument("--exe", default=None)

    # ---- group（告警聚类）----
    g = sub.add_parser(
        "group", help="把成堆违例聚成几组，告诉你「改一处能解几片」"
    )
    gsrc = g.add_mutually_exclusive_group(required=True)
    gsrc.add_argument("--geometry", metavar="JSON")
    gsrc.add_argument("--project", metavar="EPRJ3")
    g.add_argument("--config", default=None)
    g.add_argument("--profile", default=None, help="内置嘉立创工艺预设")
    g.add_argument("--radius", type=float, default=None,
                   help="同根因判定半径 mm（默认 4.0）")
    g.add_argument("--json", action="store_true")
    g.add_argument("--exe", default=None)

    # ---- cost（成本估算）----
    cst = sub.add_parser("cost", help="按板框与层数估算下单成本，并对比表面处理")
    csrc = cst.add_mutually_exclusive_group(required=True)
    csrc.add_argument("--geometry", metavar="JSON")
    csrc.add_argument("--project", metavar="EPRJ3")
    cst.add_argument("--layers", type=int, default=2, help="层数（默认 2）")
    cst.add_argument("--qty", type=int, default=5, help="片数（默认 5）")
    cst.add_argument("--finish", default="osp",
                     choices=["osp", "hasl_leadfree", "enig"],
                     help="表面处理（默认 osp）")
    cst.add_argument("--matrix", action="store_true", help="输出嘉立创全表面处理 × 5/10/30/50/100 片阶梯全景比价矩阵")
    cst.add_argument("--copper", type=float, default=1.0, help="铜厚 oz（默认 1.0，支持 2.0）")
    cst.add_argument(
        "--region",
        choices=("cn", "intl"),
        default="cn",
        help="计价口径：cn（嘉立创国内站 RMB，默认）或 intl（海外站 USD）",
    )
    cst.add_argument("--soldermask", default="green", help="阻焊色：green/black/white/matte_black/blue/red")
    cst.add_argument("--thickness", type=float, default=1.6, help="板厚 mm（默认 1.6）")
    cst.add_argument("--json", action="store_true")
    cst.add_argument("--exe", default=None)

    # ---- baseline（基线快照与回归告警）----
    bl = sub.add_parser(
        "baseline",
        help="基线快照与回归告警：save 存基线，diff 对比「这次改动改坏了什么」",
    )
    blsub = bl.add_subparsers(dest="bl_cmd", required=True)

    bsave = blsub.add_parser("save", help="保存当前状态为基线")
    bssrc = bsave.add_mutually_exclusive_group(required=True)
    bssrc.add_argument("--geometry", metavar="JSON")
    bssrc.add_argument("--project", metavar="EPRJ3")
    bsave.add_argument("--config", default=None)
    bsave.add_argument("--profile", default=None, help="内置嘉立创工艺预设")
    bsave.add_argument("--out", default=".dfm-baseline.json",
                       help="基线文件路径（默认 .dfm-baseline.json）")
    bsave.add_argument("--note", default="", help="备注，便于区分基线用途")
    bsave.add_argument("--exe", default=None)

    bdiff = blsub.add_parser("diff", help="与基线对比，报告退化/改善")
    bdsrc = bdiff.add_mutually_exclusive_group(required=True)
    bdsrc.add_argument("--geometry", metavar="JSON")
    bdsrc.add_argument("--project", metavar="EPRJ3")
    bdiff.add_argument("--config", default=None)
    bdiff.add_argument("--profile", default=None, help="内置嘉立创工艺预设")
    bdiff.add_argument("--base", default=".dfm-baseline.json",
                       help="基线文件路径（默认 .dfm-baseline.json）")
    bdiff.add_argument("--json", action="store_true")
    bdiff.add_argument("--exe", default=None)

    # ---- panelize（拼板编排）----
    pz = sub.add_parser(
        "panelize",
        help="拼板编排：给单板尺寸求最优排布，算材料利用率与省钱额度",
    )
    pzsrc = pz.add_mutually_exclusive_group(required=True)
    pzsrc.add_argument("--geometry", metavar="JSON")
    pzsrc.add_argument("--project", metavar="EPRJ3")
    pz.add_argument("--panel-w", type=float, default=250.0,
                    help="拼板最大宽 mm（默认 250 保守求解；1.6mm 板可显式设到 300）")
    pz.add_argument("--panel-h", type=float, default=250.0,
                    help="拼板最大高 mm（默认 250 保守求解；1.6mm 板可显式设到 300）")
    pz.add_argument("--config", help="工艺配置 YAML（优先于 --profile）")
    pz.add_argument("--profile", help="内置嘉立创工艺预设")
    pz.add_argument("--rail", type=float, default=5.0,
                    help="工艺边宽度 mm（默认 5，SMT 需 5，普通 3）")
    pz.add_argument("--spacing", type=float, default=None,
                    help="单元间距 mm（不填则按切法取默认：vcut=0, stamp=1.6）")
    pz.add_argument("--cut", default="vcut", choices=["vcut", "stamp", "none"],
                    help="分离方式（默认 vcut）")
    pz.add_argument("--layer", type=int, default=2, help="层数（默认 2）")
    pz.add_argument("--thickness", type=float, default=1.6,
                    help="板厚 mm（默认 1.6；0.6mm 上限 100×100，0.8~1.2mm 上限 200×200，1.6mm 上限 300×300）")
    pz.add_argument("--qty", type=int, default=0,
                    help="订单数量；给了就会算「按量最省料」方案")
    pz.add_argument("--price", type=float, default=None,
                    help="板材单价 元/㎡（默认按层数取官网价）")
    pz.add_argument("--auto-safe", action="store_true",
                    help="当检测到 V-CUT 冲突或按量更优时，自动采用 TOP-1 安全推荐方案")
    pz.add_argument("--panel-facts", metavar="JSON", help="拼板实测条件 JSON 文件，未知项目留空不填")
    pz.add_argument("--strict-panel", action="store_true", help="18 项含待核、建议或冲突时停止导出，返回 1")
    pz.add_argument("--yin-yang", action="store_true",
                    help="双面 SMT 阴阳拼，逐位镜像配对。双层工程可用 --generate 与 --all-objects 写入副本")
    pz.add_argument("--generate", metavar="DIR", default=None,
                    help="生成拼板工程到 DIR（会复制原工程，不改原作）")
    pz.add_argument("--all-objects", action="store_true",
                    help="仅与 --generate 同用，在阵列副本中显示全部对象（默认仅显示外框）")
    pz.add_argument("--overwrite", action="store_true",
                    help="生成前是否允许覆盖已存在的输出目录")
    pz.add_argument("--no-validate", action="store_true",
                    help="生成后跳过官方 format validate 校验（默认会校验）")
    pz.add_argument("--html", metavar="HTML", default=None,
                    help="写出单文件拼板 HTML 报告（内联 SVG 工程图 + TOP-3 方案对比）")
    pz.add_argument("--dxf", metavar="DXF", default=None,
                    help="导出标准 AutoCAD R12 ASCII DXF 分层拼板工程图（单位 mm，兼容阴阳拼分层）")
    pz.add_argument("--gerber", metavar="GKO", default=None,
                    help="导出标准 RS-274X Gerber .GKO 机械边框层（单位 mm）")
    pz.add_argument("--drill", metavar="DRL", default=None,
                    help="导出标准 Excellon 2 公制 NC 钻孔文件（Ø2.0mm 定位孔 + STAMP 邮票孔）")
    pz.add_argument("--pack-zip", metavar="ZIP", default=None,
                    help="打包工艺参考包 ZIP（DXF + GKO 机械边框 + DRL 钻孔 + 交互 HTML + SHA-256 校验清单，不含铜层 Gerber）")
    pz.add_argument("--json", action="store_true")
    pz.add_argument("--exe", default=None)

    # ---- mix-panel（多板混拼 Guillotine 求解 + 实体工程合并）----
    mp = sub.add_parser(
        "mix-panel",
        help="多板混拼求解：把多款不同尺寸小板混拼进一张整板（支持真实 .eprj3 实体合并导出）",
    )
    mp.add_argument(
        "--board", action="append", default=None, metavar="NAME:WxH[:QTY]",
        help="纯尺寸子板规格，可重复指定，如 --board MCU:50x40:1 --board Key:35x20:2",
    )
    mp.add_argument(
        "--project-board", action="append", default=None, metavar="EPRJ3[:QTY]",
        help="真实 .eprj3 源工程（自动读板框，配合 --generate 实体合并导出新 .eprj3）",
    )
    mp.add_argument("--panel-w", type=float, default=200.0, help="混拼最大宽 mm（默认 200）")
    mp.add_argument("--panel-h", type=float, default=200.0, help="混拼最大高 mm（默认 200）")
    mp.add_argument("--config", help="工艺配置 YAML（优先于 --profile）")
    mp.add_argument("--profile", help="内置嘉立创工艺预设")
    mp.add_argument("--rail", type=float, default=5.0, help="工艺边宽度 mm（默认 5）")
    mp.add_argument("--spacing", type=float, default=None, help="子板间距 mm（默认 vcut=0, stamp=1.6）")
    mp.add_argument("--cut", default="vcut", choices=["vcut", "stamp", "none"])
    mp.add_argument("--thickness", type=float, default=1.6, help="板厚 mm（默认 1.6）")
    mp.add_argument("--layer", type=int, default=2, help="层数（默认 2）")
    mp.add_argument("--generate", metavar="DIR", default=None,
                    help="将 --project-board 指定的真实 .eprj3 实体合并输出到新工程目录 DIR")
    mp.add_argument("--overwrite", action="store_true", help="允许覆盖已存在的 --generate 目录")
    mp.add_argument("--html", metavar="HTML", default=None, help="写出单文件多板混拼 SVG HTML 报告")
    mp.add_argument("--dxf", metavar="DXF", default=None, help="导出标准 R12 ASCII DXF 分层拼板工程图（单位 mm）")
    mp.add_argument("--gerber", metavar="GKO", default=None, help="导出标准 RS-274X Gerber .GKO 机械边框层（单位 mm）")
    mp.add_argument("--drill", metavar="DRL", default=None, help="导出标准 Excellon 2 公制 NC 钻孔文件（定位孔 + STAMP 邮票孔）")
    mp.add_argument("--pack-zip", metavar="ZIP", default=None, help="打包工艺参考包 ZIP（DXF + GKO 机械边框 + DRL 钻孔 + 交互 HTML + SHA-256 校验清单，不含铜层 Gerber）")
    mp.add_argument("--json", action="store_true")
    mp.add_argument("--exe", default=None, help="官方格式校验器路径（优先于 LCEDA_EXE）")

    # ---- mcp（零依赖 stdio MCP Server）----
    sub.add_parser(
        "mcp",
        help="启动零依赖 stdio MCP Server（暴露 DFM 扫描、拼板求解、多板混拼与安全写回工具）",
    )

    # ---- demo（零安装单文件离线可视化工作台）----
    dm = sub.add_parser("demo", help="生成零安装单文件离线 HTML 可视化工作台（板图热点 + 修复前后对比 + 拼板 TOP-3）")
    dm.add_argument("--geometry", required=True, metavar="FILE", help="离线几何快照（.json 或 .epcb2）")
    dm.add_argument("--out", default="out/workbench.html", metavar="HTML", help="输出单文件 HTML 路径（默认 out/workbench.html）")
    dm.add_argument("--profile", default=None, help="内置嘉立创工艺预设")
    dm.add_argument("--qty", type=int, default=30, help="拼板目标数量（默认 30）")
    dm.add_argument("--cut", choices=["vcut", "stamp", "none"], default="vcut", help="拼板分板工艺（默认 vcut）")
    dm.add_argument("--thickness", type=float, default=1.6, help="板厚 mm（默认 1.6）")
    dm.add_argument("--json", action="store_true", help="打印摘要 JSON 到 stdout")

    # ---- diff-jlcdfm（官方 JLCDFM 结果三向差分对账）----
    dj = sub.add_parser("diff-jlcdfm", help="将 dfm-guard 扫描结果与官方 JLCDFM 导出（CSV/JSON）做三向对账并输出三栏离线 HTML")
    dj.add_argument("--geometry", required=True, metavar="FILE", help="工程几何快照（.json 或 .epcb2）")
    dj.add_argument("--jlcdfm", required=True, metavar="FILE", help="官方 JLCDFM 导出报告（.csv 或 .json）")
    dj.add_argument("--out", default="out/jlcdfm_diff.html", metavar="HTML", help="输出三栏离线 HTML 路径")
    dj.add_argument("--json-out", default=None, metavar="JSON", help="可选：写出结构化差分 JSON 路径")
    dj.add_argument("--profile", default=None, help="内置嘉立创工艺预设")
    dj.add_argument("--rules-dir", metavar="DIR", default=None, help="可选：附加自定义规则目录")
    dj.add_argument("--json", action="store_true", help="打印差分 JSON 到 stdout")

    # ---- serve（零依赖本地 HTTP 轻桥，供立创 EDA 伴侣扩展连接）----
    sv = sub.add_parser("serve", help="启动零依赖本地 HTTP 轻桥服务（默认 127.0.0.1:18765，供立创 EDA 扩展面板直连）")
    sv.add_argument("--host", default="127.0.0.1", help="监听地址（默认 127.0.0.1，仅限本机）")
    sv.add_argument("--port", type=int, default=18765, help="监听端口（默认 18765）")

    sub.add_parser("version", help="打印版本")

    return p


def _split(s: str | None) -> list[str] | None:
    if not s:
        return None
    return [x.strip() for x in s.split(",") if x.strip()]


def _print_scan(result, json_path: Path, html_path: Path,
                quiet: bool, as_json: bool, deterministic: bool = False) -> None:
    if as_json:
        print(json.dumps(
            result.to_dict(deterministic=deterministic),
            ensure_ascii=False, indent=2,
        ))
        return
    if quiet:
        return
    s = result.by_severity()
    print(f"几何  : {result.geometry_stats}")
    print(f"违例  : 共 {len(result.violations)} 条 "
          f"(致命 {s['fatal']} / 加价 {s['cost']} / 拖延 {s['delay']})")
    print(f"修复  : {len(result.fixes)} 条方案")
    print(f"耗时  : {result.elapsed_ms} ms")
    print(f"输出  : {json_path}")
    print(f"        {html_path}")
    if result.fatal_count:
        print(f"\n⚠ 存在 {result.fatal_count} 条致命违例，不建议直接下单。")
    elif result.violations:
        print(f"\n已检查项无致命违例；另有 {len(result.violations)} 条加价/拖延项待确认。")
    else:
        # 不能写「可直接下单」：这只代表**已检查的规则**没发现问题，
        # 不代表电气/阻抗/热/装配等未覆盖维度合格，更不代表板厂一定收。
        print("\n本次已检查的规则未发现违例。")
    print(
        "\n【结论范围】以上仅覆盖 dfm-guard 已实现的几何工艺规则；"
        "不含电气、阻抗、载流、热与装配等检查。下单前仍需人工复核。"
    )


def _merge_cli_physics(cfg: dict, args: argparse.Namespace) -> dict:
    overrides: dict = {}
    if getattr(args, "net_current", None):
        overrides["net_currents"] = parse_net_value_pairs(args.net_current, label="--net-current")
    if getattr(args, "net_voltage", None):
        overrides["net_voltages"] = parse_net_value_pairs(args.net_voltage, label="--net-voltage")
    if getattr(args, "temp_rise", None) is not None:
        overrides["current_temp_rise_c"] = args.temp_rise
    if getattr(args, "surface_class", None):
        overrides["voltage_surface_class"] = args.surface_class
    return apply_physics_overrides(cfg, overrides) if overrides else cfg


def cmd_scan(args: argparse.Namespace) -> int:
    if getattr(args, "write_project", None) and not getattr(args, "apply", False):
        print("[参数错误] --write-project 必须配合 --apply", file=sys.stderr)
        return 2
    try:
        cfg = _merge_cli_physics(
            load_config(args.config, profile=getattr(args, "profile", None)),
            args,
        )
    except ConfigError as exc:
        print(f"[配置错误] {exc}", file=sys.stderr)
        return 2

    try:
        geo = load_geometry(project=args.project, snapshot=args.geometry, exe=args.exe)
        require_scan_input(geo)
    except ExtractError as exc:
        print(f"[提取失败] {exc}", file=sys.stderr)
        return 3

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    if getattr(args, "apply", False):
        run = run_with_fixes(
            geo, cfg=cfg, only=_split(args.only), skip=_split(args.skip)
        )
        paths = write_fix_run(
            run, out_dir,
            deterministic=getattr(args, "deterministic", False),
        )

        wb_res = None
        wb_check = None
        dry_run = bool(getattr(args, "dry_run", False))
        wb_target_dir = getattr(args, "write_project", None)
        if wb_target_dir and not dry_run:
            src_proj = getattr(args, "source_project", None) or getattr(args, "project", None)
            if not src_proj:
                print(
                    "[写回需源工程] --write-project 需要 --project 或 --source-project 指定源 .eprj3",
                    file=sys.stderr,
                )
                return 2
            from .project_writer import ProjectWriteError, write_fixes_to_project
            try:
                # 仅落盘通过事务安全门校验的 run.applied，绝不写回被回滚的破坏性修复
                wb_res = write_fixes_to_project(
                    src_proj, wb_target_dir, run.applied,
                    overwrite=getattr(args, "overwrite", False),
                    source_epcb2=geo.source_epcb2,
                )
            except ProjectWriteError as exc:
                print(f"[写回失败] {exc}", file=sys.stderr)
                return 4

            from .validate import compare
            wb_check = compare(wb_res.orig_epcb2, wb_res.target_epcb2, exe=args.exe)

        det_apply = bool(getattr(args, "deterministic", False))
        fail_on_apply = getattr(args, "fail_on", "fatal") or "fatal"
        baseline_arg_apply = getattr(args, "baseline", None)
        try:
            apply_baseline_gate, apply_suppressed_keys, apply_gate_rc = _eval_baseline_gate(
                run.after, baseline_arg_apply, fail_on_apply
            )
        except Exception as exc:
            print(f"[基线加载失败] {exc}", file=sys.stderr)
            return 2

        apply_sarif_path = None
        if getattr(args, "sarif", None):
            from .sarif import write_sarif
            apply_sarif_path = write_sarif(
                run.after,
                args.sarif,
                artifact_uri=str(args.project or args.geometry or "board.epcb2"),
                suppressed_keys=apply_suppressed_keys or None,
            )
        apply_junit_path = None
        if getattr(args, "junit", None):
            from .junit import write_junit
            apply_junit_path = write_junit(
                run.after,
                args.junit,
                artifact_uri=str(args.project or args.geometry or "board.epcb2"),
                suppressed_keys=apply_suppressed_keys or None,
                deterministic=det_apply,
            )
        apply_smt_res = None
        if getattr(args, "smt_audit", False):
            from .smt_audit import audit_smt_readiness
            apply_smt_res = audit_smt_readiness(geo, cfg=cfg)

        if getattr(args, "json", False):
            payload = {
                "dry_run": dry_run,
                "summary": run.summary(),
                "action_breakdown": run.action_breakdown,
                "applied_fixes": [f.to_dict() for f in run.applied],
                "skipped_fixes": [f.to_dict() for f in run.skipped],
                "before": run.before.to_dict(deterministic=det_apply),
                "after": run.after.to_dict(deterministic=det_apply),
            }
            if apply_sarif_path:
                payload["sarif_report"] = str(apply_sarif_path)
            if apply_junit_path:
                payload["junit_report"] = str(apply_junit_path)
            if apply_smt_res:
                payload["smt_audit"] = apply_smt_res.to_dict()
            if apply_baseline_gate:
                payload["baseline_gate"] = apply_baseline_gate
            if wb_res is not None:
                payload["writeback"] = wb_res.to_dict()
                payload["writeback_validation"] = wb_check.to_dict()
                payload["ok"] = wb_check.passed and apply_gate_rc == 0
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        elif not getattr(args, "quiet", False):
            s = run.summary()
            print(f"修复前: 共 {s['before']['total']} 条 "
                  f"(致命 {s['before']['fatal']} / 加价 {s['before']['cost']} / 拖延 {s['before']['delay']})")
            print(f"已应用: {s['applied']} 条；转人工: {s['skipped']} 条")
            print(f"已解决: {s['resolved']} 条；新增回归: {s['regressions']} 条")
            print(f"修复后: 共 {s['after']['total']} 条 "
                  f"(致命 {s['after']['fatal']} / 加价 {s['after']['cost']} / 拖延 {s['after']['delay']})")
            if dry_run:
                print("模式  : DRY-RUN 预演（未修改任何源工程或磁盘写回目录）")
                for fx in run.applied:
                    print(f"  [将应用] {fx.action.value} -> {fx.target} {fx.params} ({fx.expect})")
                for fx in run.skipped:
                    print(f"  [转人工/回滚] {fx.target}: {fx.expect}")
            print(f"输出  : {paths['html']}")
            print(f"        {paths['before_json']}")
            print(f"        {paths['after_json']}")
            print(f"        {paths['fix_plan']}")
            if wb_res is not None:
                print(f"\n【工程写回（copy-first，原工程未改动）】")
                print(f"  新工程  : {wb_res.project_path}")
                print(f"  已落盘  : {len(wb_res.written)} 条（顶层 LINE/VIA/独立PAD/PANELIZE）")
                print(f"  待人工  : {len(wb_res.deferred)} 条（封装库内部焊盘或人工确认项）")
                print(f"  官方格式校验: {wb_check.summary()}")
            else:
                _print_scope_notice()
            if wb_check is not None and not wb_check.passed:
                print("写回副本未通过校验门禁，请勿用于生产。")
            elif run.clean:
                print("\n✅ 修复后无致命违例，可进入下单前人工复核。")
            else:
                print(f"\n⚠ 仍有 {run.after.fatal_count} 条致命违例，需人工处理。")
        if wb_check is not None and not wb_check.passed:
            return 1
        return apply_gate_rc

    extra_rules = None
    if getattr(args, "rules_dir", None):
        from .rules.custom import load_custom_rules
        try:
            extra_rules = load_custom_rules(args.rules_dir)
        except Exception as exc:
            print(f"[自定义规则加载失败] {exc}", file=sys.stderr)
            return 2

    result = scan(
        geo, cfg=cfg, only=_split(args.only), skip=_split(args.skip),
        with_fixes=not args.no_fix,
        extra_rules=extra_rules,
    )
    det = getattr(args, "deterministic", False)
    json_path = write_json(result, out_dir / "violations.json", deterministic=det)
    html_path = write_html(result, out_dir / "report.html")
    fail_on = getattr(args, "fail_on", "fatal") or "fatal"
    baseline_arg = getattr(args, "baseline", None)
    try:
        baseline_gate, suppressed_keys, gate_exit_code = _eval_baseline_gate(
            result, baseline_arg, fail_on
        )
    except Exception as exc:
        print(f"[基线加载失败] {exc}", file=sys.stderr)
        return 2

    def _compute_exit_code() -> int:
        return gate_exit_code

    sarif_path = None
    if getattr(args, "sarif", None):
        from .sarif import write_sarif
        sarif_path = write_sarif(
            result,
            args.sarif,
            artifact_uri=str(args.project or args.geometry or "board.epcb2"),
            suppressed_keys=suppressed_keys or None,
        )
    junit_path = None
    if getattr(args, "junit", None):
        from .junit import write_junit
        junit_path = write_junit(
            result,
            args.junit,
            artifact_uri=str(args.project or args.geometry or "board.epcb2"),
            suppressed_keys=suppressed_keys or None,
            deterministic=det,
        )
    smt_res = None
    if getattr(args, "smt_audit", False):
        from .smt_audit import audit_smt_readiness
        smt_res = audit_smt_readiness(geo, cfg=cfg)

    # --ui: 终端仪表盘（含聚类 + 成本），优先于普通摘要
    if getattr(args, "ui", False):
        from .clustering import cluster as do_cluster
        from .cost import estimate
        from .terminal_ui import Term, render_dashboard

        term = Term(color=not getattr(args, "no_color", False))
        clusters = do_cluster(result.violations)
        b = geo.board
        cost = estimate(
            width_mm=b.width, height_mm=b.height,
            layers=cfg.get("profile_layers", 2) if isinstance(cfg, dict) else 2,
            qty=5, finish="osp", fatal_count=result.fatal_count,
        )
        print(render_dashboard(result, clusters=clusters, cost=cost, term=term))
        if not args.quiet:
            print(f"  报告: {html_path}")
            print(f"    JSON: {json_path}")
        return _compute_exit_code()

    if getattr(args, "json", False) and (sarif_path or junit_path or smt_res or baseline_gate):
        data = result.to_dict(deterministic=det)
        if sarif_path:
            data["sarif_report"] = str(sarif_path)
        if junit_path:
            data["junit_report"] = str(junit_path)
        if smt_res:
            data["smt_audit"] = smt_res.to_dict()
        if baseline_gate:
            data["baseline_gate"] = baseline_gate
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return _compute_exit_code()
    _print_scan(result, json_path, html_path, args.quiet,
                getattr(args, "json", False), deterministic=det)
    if not args.quiet:
        if baseline_gate:
            print(
                f"基线门禁: 抑制存量 {baseline_gate['suppressed']} 条 | "
                f"新增 {baseline_gate['new_total']} 条 (致命 {baseline_gate['new_fatal']}) | "
                f"策略={baseline_gate['fail_on']}"
            )
        if sarif_path:
            print(f"SARIF : {sarif_path}")
        if junit_path:
            print(f"JUnit : {junit_path}")
        if smt_res:
            print(
                f"SMT 贴片预审得分: {smt_res.readiness_score}/100  |  推荐钢网: {smt_res.recommended_stencil_mm:.2f} mm"
                f"  |  Mark点: {smt_res.fiducial_count} 个"
                + (f"  |  盘中孔邻近插件孔: {len(smt_res.pofv_to_pth_violations)} 处" if smt_res.pofv_to_pth_violations else "")
            )
            for w in smt_res.warnings:
                print(f"  ⚠ {w}")
    return _compute_exit_code()


def _print_scope_notice() -> None:
    """声明修复的作用范围：只改内存几何，不写回 .eprj3。

    不声明这一点，用户会以为工程文件已被改动——演示现场一问就穿。
    """
    print(
        "\n"
        "【作用范围声明】\n"
        "  本节所有修复只作用于**内存中的几何对象**，用于计算「改完会变成什么样」。\n"
        "  原始 `.eprj3` 工程文件**未被修改**（本命令为内存沙盒预演）。\n"
        "  如需安全写回副本 `.epcb2`，请使用 `dfm-guard fix --project <工程> --out <目录>`\n"
        "  或 `dfm-guard scan --apply --write-project <副本目录>`。\n"
    )


def cmd_run(args: argparse.Namespace) -> int:
    package = Path(__file__).resolve().parent
    root = package.parents[1]
    # 源码检出保留原案例与输出路径。普通安装只附带三个自制案例，输出留在工作目录。
    checkout = package == root / "src" / "dfm_agent" and (root / "cases").is_dir()
    cases = root / "cases" if checkout else package / "_bundled" / "cases"
    case_path = Path(args.case)
    if case_path.exists():
        base = case_path
        name = case_path.name
    else:
        base = cases / args.case
        name = args.case
    snapshot = base / "extracted.json" if base.is_dir() else base
    if not snapshot.exists():
        print(f"[案例不存在] {snapshot}", file=sys.stderr)
        print("可用案例：", file=sys.stderr)
        for p in sorted(cases.glob("*/extracted.json")):
            print(f"  - {p.parent.name}", file=sys.stderr)
        return 2
    ns = argparse.Namespace(
        geometry=str(snapshot), project=None, config=args.config,
        out=args.out or str((root if checkout else Path.cwd()) / "out" / name),
        only=args.only, skip=args.skip, no_fix=args.no_fix, apply=args.apply,
        json=args.json, quiet=args.quiet, exe=None,
        deterministic=getattr(args, "deterministic", False),
    )
    if not ns.quiet:
        print(f"案例: {name}")
    return cmd_scan(ns)


def _eval_baseline_gate(
    result,
    baseline_arg: str | None,
    fail_on: str,
) -> tuple[dict | None, set[tuple[str, tuple[str, ...]]], int]:
    """计算基线抑制集、门禁摘要与退出码（scan / ci 共用）。"""
    suppressed_keys: set[tuple[str, tuple[str, ...]]] = set()
    baseline_gate = None
    if baseline_arg:
        from .baseline import load_baseline
        bdata = load_baseline(baseline_arg)
        _sev_rank = {"delay": 1, "cost": 2, "fatal": 3}
        base_sev: dict[tuple[str, tuple[str, ...]], int] = {}
        for it in (bdata.get("items") or []):
            k = (str(it.get("rule", "")), tuple(sorted(it.get("objects") or [])))
            r = _sev_rank.get(str(it.get("sev", "")).lower(), 3)
            base_sev[k] = max(base_sev.get(k, 0), r)
        new_vs = []
        for v in result.violations:
            k = (v.rule_id, tuple(sorted(v.objects)))
            cur_r = _sev_rank.get(v.severity.value, 3)
            if k in base_sev and cur_r <= base_sev[k]:
                suppressed_keys.add(k)
            else:
                new_vs.append(v)
        sup_count = len(result.violations) - len(new_vs)
        new_fatal = sum(1 for v in new_vs if v.severity.value == "fatal")
        baseline_gate = {
            "baseline_file": str(baseline_arg),
            "fail_on": fail_on,
            "suppressed": sup_count,
            "new_total": len(new_vs),
            "new_fatal": new_fatal,
        }

    if fail_on == "all":
        rc = 1 if len(result.violations) > 0 else 0
    elif fail_on == "new":
        rc = (1 if baseline_gate["new_total"] > 0 else 0) if baseline_gate is not None else (1 if len(result.violations) > 0 else 0)
    elif fail_on == "new-fatal":
        rc = (1 if baseline_gate["new_fatal"] > 0 else 0) if baseline_gate is not None else result.exit_code()
    else:
        rc = result.exit_code()
    return baseline_gate, suppressed_keys, rc


def cmd_ci(args: argparse.Namespace) -> int:
    try:
        cfg = _merge_cli_physics(
            load_config(args.config, profile=getattr(args, "profile", None)),
            args,
        )
    except ConfigError as exc:
        print(f"[配置错误] {exc}", file=sys.stderr)
        return 2
    try:
        geo = load_geometry(project=args.project, snapshot=args.geometry, exe=args.exe)
        require_scan_input(geo)
    except ExtractError as exc:
        print(f"[提取失败] {exc}", file=sys.stderr)
        return 3
    extra_rules = None
    if getattr(args, "rules_dir", None):
        from .rules.custom import load_custom_rules
        try:
            extra_rules = load_custom_rules(args.rules_dir)
        except Exception as exc:
            print(f"[自定义规则加载失败] {exc}", file=sys.stderr)
            return 2
    result = scan(geo, cfg=cfg, only=_split(args.only), skip=_split(args.skip), extra_rules=extra_rules)
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    det_ci = getattr(args, "deterministic", False)
    fail_on = getattr(args, "fail_on", "fatal") or "fatal"
    baseline_arg = getattr(args, "baseline", None)
    try:
        baseline_gate, suppressed_keys, rc = _eval_baseline_gate(result, baseline_arg, fail_on)
    except Exception as exc:
        print(f"[基线加载失败] {exc}", file=sys.stderr)
        return 2

    json_path = write_json(result, out_dir / "violations.json", deterministic=det_ci)
    html_path = write_html(result, out_dir / "report.html")
    sarif_path = None
    if getattr(args, "sarif", None):
        from .sarif import write_sarif
        sarif_path = write_sarif(
            result,
            args.sarif,
            artifact_uri=str(args.project or args.geometry or "board.epcb2"),
            suppressed_keys=suppressed_keys or None,
        )
    junit_path = None
    if getattr(args, "junit", None):
        from .junit import write_junit
        junit_path = write_junit(
            result,
            args.junit,
            artifact_uri=str(args.project or args.geometry or "board.epcb2"),
            suppressed_keys=suppressed_keys or None,
            deterministic=det_ci,
        )
    digest = result.deterministic_sha256() if det_ci else None
    if args.json:
        payload = result.to_dict(deterministic=det_ci)
        if sarif_path:
            payload["sarif_report"] = str(sarif_path)
        if junit_path:
            payload["junit_report"] = str(junit_path)
        if baseline_gate:
            payload["baseline_gate"] = baseline_gate
        if digest:
            payload["deterministic_sha256"] = digest
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        s = result.by_severity()
        print(f"CI: total={len(result.violations)} fatal={s['fatal']} "
              f"cost={s['cost']} delay={s['delay']}")
        if baseline_gate:
            print(
                f"baseline: suppressed={baseline_gate['suppressed']} "
                f"new_total={baseline_gate['new_total']} new_fatal={baseline_gate['new_fatal']} "
                f"fail_on={baseline_gate['fail_on']}"
            )
        print(f"report: {html_path}")
        print(f"json:   {json_path}")
        if sarif_path:
            print(f"sarif:  {sarif_path}")
        if junit_path:
            print(f"junit:  {junit_path}")
        if digest:
            print(f"sha256: {digest}")
    return rc


def cmd_group(args: argparse.Namespace) -> int:
    """告警聚类：把 N 条违例压成 M 组，给出「一改解一片」的动作。"""
    from .clustering import cluster as do_cluster

    try:
        cfg = load_config(args.config, profile=getattr(args, "profile", None))
    except ConfigError as exc:
        print(f"[配置错误] {exc}", file=sys.stderr)
        return 2
    try:
        geo = load_geometry(project=args.project, snapshot=args.geometry, exe=args.exe)
    except ExtractError as exc:
        print(f"[提取失败] {exc}", file=sys.stderr)
        return 3

    result = scan(geo, cfg=cfg)
    kwargs = {}
    if args.radius is not None:
        kwargs["adjacent_radius"] = args.radius
    clusters = do_cluster(result.violations, **kwargs)

    if args.json:
        print(json.dumps(
            {
                "total_violations": len(result.violations),
                "total_groups": len(clusters),
                "compression": (
                    f"{len(result.violations)} -> {len(clusters)}"
                ),
                "groups": [c.to_dict() for c in clusters],
            },
            ensure_ascii=False, indent=2,
        ))
        return result.exit_code()

    n = len(result.violations)
    m = len(clusters)
    print(f"原始违例: {n} 条")
    print(f"聚类后  : {m} 组")
    if n and m:
        print(f"压缩比  : {n/m:.1f} : 1  —— 工程师需处理 {m} 件事，而不是 {n} 件")
    print()

    for i, c in enumerate(clusters, 1):
        print(f"[{i}] {c.rule_id}  ×{c.count}  ({c.severity})  实测 {c.measured_span}")
        print(f"    → {c.action}")
        if c.bbox:
            x0, y0, x1, y1 = c.bbox
            print(f"    位置 x[{x0:.1f},{x1:.1f}] y[{y0:.1f},{y1:.1f}]"
                  f"  ({c.basis})")
        print()
    return result.exit_code()


def cmd_cost(args: argparse.Namespace) -> int:
    """按板框 + 层数估算成本，并对比表面处理。"""
    from .cost import compare_finish, estimate

    try:
        geo = load_geometry(project=args.project, snapshot=args.geometry, exe=args.exe)
    except ExtractError as exc:
        print(f"[提取失败] {exc}", file=sys.stderr)
        return 3

    try:
        cfg = load_config(None)
    except ConfigError:
        cfg = {}
    result = scan(geo, cfg=cfg) if cfg else None
    fatal = result.fatal_count if result else 0

    b = geo.board
    if getattr(args, "matrix", False):
        from .cost import compare_fab_matrix
        mx = compare_fab_matrix(
            b.width, b.height,
            layers=args.layers,
            thickness_mm=getattr(args, "thickness", 1.6),
            copper_oz=getattr(args, "copper", 1.0),
            soldermask=getattr(args, "soldermask", "green"),
            region=getattr(args, "region", "cn"),
        )
        if args.json:
            print(json.dumps(mx, ensure_ascii=False, indent=2))
            return 0
        sp = mx["spec"]
        print(f"嘉立创多工艺全景比价矩阵：{b.width:.1f}×{b.height:.1f}mm | {sp['layers']}L | {sp['thickness_mm']:g}mm | {sp['copper_oz']:g}oz | {sp['soldermask_name']}")
        for fin in mx["finishes"]:
            tier_str = "  ".join(f"{t['qty']}片:¥{t['total_cny']:.0f}" for t in fin["tiers"])
            print(f"  - {fin['name']:<24} (约{fin['lead_days']}天)  {tier_str}")
        for w in mx["warnings"]:
            print(f"  ⚠ {w}")
        return 0

    est = estimate(
        width_mm=b.width, height_mm=b.height,
        layers=args.layers, qty=args.qty,
        finish=args.finish, fatal_count=fatal,
    )
    rows = compare_finish(b.width, b.height, args.layers, args.qty)

    if args.json:
        print(json.dumps(
            {"board": {"w": b.width, "h": b.height},
             "estimate": est.to_dict(),
             "finish_compare": rows},
            ensure_ascii=False, indent=2,
        ))
        return 0

    print(f"板框  : {b.width:.2f} × {b.height:.2f} mm  "
          f"({est.area_m2*1e4:.2f} cm²)")
    print(f"数量  : {args.qty} 片   层数: {args.layers}")
    print(f"板费  : ¥{est.board_cost_cny:.2f}")
    print(f"表面处理: {est.finish}  ¥{est.finish_cost_cny:.2f}")
    print(f"合计  : ¥{est.total_cny:.2f}")
    if est.avoidable_rework_cny:
        print(f"⚠ 返工风险: 存在 {fatal} 条致命项，"
              f"一次改版返工约 ¥{est.avoidable_rework_cny:.0f}（远超板费）")
    print("\n表面处理对比:")
    for r in rows:
        extra = f"  省 ¥{r['saving_vs_hasl_cny']:.2f}" if "saving_vs_hasl_cny" in r else ""
        print(f"  {r['finish']:<16} ¥{r['total_cny']:.2f}{extra}")
    print("\n说明: 以上为公开单价量级估算，实际以嘉立创下单系统报价为准。")
    for note in est.notes:
        print(f"  · {note}")
    return 0


def cmd_baseline_save(args: argparse.Namespace) -> int:
    """把当前扫描结果存为基线快照。"""
    from .baseline import make_snapshot, save_baseline
    from . import __version__

    try:
        cfg = load_config(args.config, profile=getattr(args, "profile", None))
    except ConfigError as exc:
        print(f"[配置错误] {exc}", file=sys.stderr)
        return 2
    try:
        geo = load_geometry(project=args.project, snapshot=args.geometry,
                            exe=args.exe)
    except ExtractError as exc:
        print(f"[提取失败] {exc}", file=sys.stderr)
        return 3

    result = scan(geo, cfg=cfg)
    # 板框尺寸带进 config_used，便于快照记录
    result.config_used["_board_w"] = geo.board.width
    result.config_used["_board_h"] = geo.board.height

    src = args.project or args.geometry or ""
    snap = make_snapshot(result, source=src, tool_version=__version__)
    if args.note:
        snap["meta"]["note"] = args.note

    path = save_baseline(snap, args.out)
    s = result.by_severity()
    print(f"基线已保存: {path}")
    print(f"  违例 {len(result.violations)} 条"
          f"（致命 {s['fatal']} / 加价 {s['cost']} / 拖延 {s['delay']}）")
    print(f"  板框 {geo.board.width:.2f} × {geo.board.height:.2f} mm")
    if args.note:
        print(f"  备注: {args.note}")
    print("\n下次改完后运行: dfm-guard baseline diff --project <同一工程>")
    return 0


def cmd_baseline_diff(args: argparse.Namespace) -> int:
    """与基线对比，报告退化/改善/新增/消失。"""
    from .baseline import compare, load_baseline

    try:
        cfg = load_config(args.config, profile=getattr(args, "profile", None))
    except ConfigError as exc:
        print(f"[配置错误] {exc}", file=sys.stderr)
        return 2
    try:
        base = load_baseline(args.base)
    except FileNotFoundError:
        print(f"[基线不存在] {args.base}", file=sys.stderr)
        print("先运行: dfm-guard baseline save --project <工程>", file=sys.stderr)
        return 4
    except ValueError as exc:
        print(f"[基线无法读取] {exc}", file=sys.stderr)
        return 4

    try:
        geo = load_geometry(project=args.project, snapshot=args.geometry,
                            exe=args.exe)
    except ExtractError as exc:
        print(f"[提取失败] {exc}", file=sys.stderr)
        return 3

    result = scan(geo, cfg=cfg)
    result.config_used["_board_w"] = geo.board.width
    result.config_used["_board_h"] = geo.board.height
    delta = compare(base, result)

    if args.json:
        print(json.dumps(delta.to_dict(), ensure_ascii=False, indent=2))
        return delta.exit_code()

    def fmt_item(it: dict) -> str:
        loc = ""
        if it.get("x") is not None:
            loc = f" @({it['x']:.1f},{it['y']:.1f})"
        m = f" {it['measured']:.4f}mm" if it.get("measured") is not None else ""
        return f"{it['rule']}{m}{loc}"

    print(f"基线时间: {delta.base_meta.get('created_at', '?')}")
    print(f"基线违例: {delta.base_meta.get('violations', '?')} 条")
    print(f"当前违例: {len(result.violations)} 条")
    print()

    if delta.worse == 0 and delta.better == 0:
        print("✅ 无变化：与基线一致")
        return 0

    if delta.regressed:
        print(f"📉 退化 {len(delta.regressed)} 处（同一对象变得更差）:")
        for x in delta.regressed:
            b, a = x["before"], x["after"]
            bm = b.get("measured")
            am = a.get("measured")
            arrow = ""
            if bm is not None and am is not None:
                arrow = f"  {bm:.4f} → {am:.4f} mm"
            print(f"    - {a['rule']} {','.join(a['objects'])}{arrow}")
        print()

    if delta.added:
        print(f"🆕 新增 {len(delta.added)} 处（原本没有）:")
        for it in delta.added:
            print(f"    + {fmt_item(it)}")
        print()

    if delta.fixed:
        print(f"📈 改善 {len(delta.fixed)} 处（同一对象变好）:")
        for x in delta.fixed:
            b, a = x["before"], x["after"]
            bm, am = b.get("measured"), a.get("measured")
            arrow = f"  {bm:.4f} → {am:.4f} mm" if bm is not None and am is not None else ""
            print(f"    + {a['rule']} {','.join(a['objects'])}{arrow}")
        print()

    if delta.removed:
        print(f"🗑 消失 {len(delta.removed)} 处（违例不再存在）:")
        for it in delta.removed:
            print(f"    - {fmt_item(it)}")
        print()

    print(f"未变: {delta.unchanged} 处")
    print(f"结论: {delta.verdict()}")
    if delta.exit_code():
        print("⚠ 存在退化，建议先修复新增/恶化项再提交。")
    return delta.exit_code()


def cmd_coverage(args: argparse.Namespace) -> int:
    """披露规则引擎支持范围 vs 特定输入源的覆盖范围。

    规则"注册了"不等于"这条数据源能喂饱它"。CLI 直读 .eprj3 时缺 4 类字段，
    对应规则会静默不触发——必须显式告诉用户，否则会被当成"检查过且通过"。
    """
    try:
        geo = load_geometry(project=args.project, snapshot=args.geometry, exe=args.exe)
    except ExtractError as exc:
        print(f"[提取失败] {exc}", file=sys.stderr)
        return 3

    # 每类规则的输入依赖。
    # 判据必须查「真数据是否存在」，不能只看标志位：
    #   is_panel=True 但没有 unit_spacing 时，panel_spacing 规则会静默返回空；
    #   vcut_enabled=True 但没有 vcut_lines 时，vcut_margin 同样静默返回空。
    # 只看标志位会把这些情况误报成「可覆盖」。
    def _has_panel_data(g):
        if not bool(getattr(g.board, "is_panel", False)):
            return False, "is_panel"
        if getattr(g.board, "unit_spacing", None) is None:
            return False, "is_panel=True 但缺 unit_spacing"
        return True, ""

    def _has_vcut_data(g):
        if not bool(getattr(g.board, "vcut_enabled", False)):
            return False, "vcut_enabled"
        has_lines = bool(getattr(g.board, "vcut_lines", None))
        has_tabs = bool(getattr(g.board, "vcut_tab_widths", None))
        if not (has_lines or has_tabs):
            return False, "vcut_enabled=True 但缺 vcut_lines / vcut_tab_widths"
        return True, ""

    def _has_silk(g):
        return (len(g.silks) > 0), "silks"

    def _has_paste(g):
        ok = any(
            getattr(p, "paste_ratio", None) is not None
            for p in g.pads if getattr(p, "is_smd", True) and getattr(p, "paste", True)
        )
        return ok, "pads[].paste_ratio（且 is_smd/paste 为真）"

    deps = {
        "silk_on_pad": ("丝印图元", _has_silk),
        "paste_aperture": ("钢网开窗比", _has_paste),
        "panel_spacing": ("拼板状态 + 单元间距", _has_panel_data),
        "vcut_margin": ("V-CUT 状态 + 切割线/连接筋", _has_vcut_data),
    }

    all_ids = [r["id"] for r in available_rules()]
    blocked: dict[str, tuple[str, str]] = {}
    for rid, (desc, probe) in deps.items():
        ok, reason = probe(geo)
        if not ok:
            blocked[rid] = (reason, desc)

    covered = [rid for rid in all_ids if rid not in blocked]

    print(f"规则引擎共 {len(all_ids)} 条\n")
    print(f"本次输入可覆盖 {len(covered)} 条：")
    for rid in covered:
        print(f"  ✓ {rid}")
    if blocked:
        print(f"\n本次输入**缺依赖数据**，以下 {len(blocked)} 条不会触发（不是通过，是没查）：")
        for rid, (reason, desc) in blocked.items():
            print(f"  ✗ {rid:<20} 需要 `{reason}`（{desc}）")
        print(
            "\n说明：CLI 直读 .eprj3 目前只产出 board/pads/vias/tracks，"
            "不提取丝印、钢网开窗比、拼板与 V-CUT 状态。\n"
            "要用这 4 条规则，请用 --geometry 提供含对应字段的 extracted.json。"
        )
    return 0


def cmd_rules(args: argparse.Namespace) -> int:
    from .config import severity_for
    from .models import SCHEMA_VERSION
    from .rules import registry

    cfg_path = getattr(args, "config", None)
    profile = getattr(args, "profile", None)
    as_json = bool(getattr(args, "json", False))
    rules_dir = getattr(args, "rules_dir", None)
    extra_rules = []
    if rules_dir:
        from .rules.custom import load_custom_rules
        try:
            extra_rules = load_custom_rules(rules_dir)
        except Exception as exc:
            print(f"[自定义规则加载失败] {exc}", file=sys.stderr)
            return 2
    cfg = None
    if cfg_path or profile or as_json:
        try:
            cfg = load_config(cfg_path, profile=profile)
        except ConfigError as exc:
            print(f"[配置错误] {exc}", file=sys.stderr)
            return 2

    if as_json:
        entries = []
        for r in list(registry.all()) + list(extra_rules):
            eff_sev = severity_for(cfg, r.id, r.default_severity).value if cfg else r.default_severity.value
            basis_txt = r.format_basis(cfg) if hasattr(r, "format_basis") else r.basis
            entries.append({
                "id": r.id,
                "name": r.name,
                "default_severity": r.default_severity.value,
                "effective_severity": eff_sev,
                "description": r.description,
                "basis": basis_txt,
                "source_url": cfg.get("source_url", "") if cfg else "",
            })
        payload = {
            "schema_version": SCHEMA_VERSION,
            "count": len(entries),
            "config": {
                "profile": profile or "jlc_default",
                "manufacturer": cfg.get("manufacturer") if cfg else "JLC",
                "version": cfg.get("version") if cfg else "unknown",
                "effective_date": cfg.get("effective_date") if cfg else None,
                "source_url": cfg.get("source_url", "") if cfg else "",
            },
            "rules": entries,
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    if cfg is not None or extra_rules:
        eff_cfg = cfg if cfg is not None else load_config()
        all_r = list(registry.all()) + list(extra_rules)
        extra_note = f"（含 {len(extra_rules)} 条自定义规则）" if extra_rules else ""
        print(f"已注册规则 {len(all_r)} 条{extra_note}（预设: {profile or 'jlc_default'}）\n")
        for r in all_r:
            sev = severity_for(eff_cfg, r.id, r.default_severity).value
            basis = r.format_basis(eff_cfg) if hasattr(r, "format_basis") else r.basis
            print(f"  {r.id:<22} [{sev:<5}] {r.name}")
            print(f"    依据: {basis}")
        return 0
    rules = available_rules()
    print(f"已注册规则 {len(rules)} 条\n")
    for r in rules:
        print(f"  {r['id']:<22} [{r['default_severity']:<5}] {r['name']}")
        print(f"    依据: {r['basis']}")
    return 0


def cmd_explain(args: argparse.Namespace) -> int:
    for r in available_rules():
        if r["id"] == args.rule_id:
            print(f"{r['id']} · {r['name']}")
            print(f"默认严重级: {r['default_severity']}")
            print(f"检查内容  : {r['description']}")
            print(f"工艺依据  : {r['basis']}")
            return 0
    print(f"未知规则: {args.rule_id}", file=sys.stderr)
    print("可用规则: " + ", ".join(r["id"] for r in available_rules()), file=sys.stderr)
    return 2


def cmd_doctor(args: argparse.Namespace) -> int:
    try:
        cli = LcedaCli(exe=args.exe)
    except ExtractError as exc:
        print(f"[未就绪] {exc}", file=sys.stderr)
        return 3
    print(f"CLI 可执行: {cli.exe}")
    try:
        info = cli.doctor()
        print("doctor   :", json.dumps(info, ensure_ascii=False)[:500])
    except ExtractError as exc:
        print(f"doctor 失败: {exc}", file=sys.stderr)
        return 4

    # 编辑器端点未连上时不能谎称就绪：--project 模式会直接失败
    if isinstance(info, dict) and info.get("connected") is False:
        print(
            "\n[未就绪] CLI 找到了，但编辑器端点未连上（connected=false）。\n"
            "  请先打开嘉立创EDA专业版客户端，或运行 `lceda-pro open` 后再试。\n"
            "  当前可用替代：--geometry 离线快照模式（不需要编辑器）。",
            file=sys.stderr,
        )
        return 5

    print("\n环境就绪，可以跑 --project 模式。")
    return 0


def cmd_version(_: argparse.Namespace) -> int:
    print(f"dfm-guard {__version__}")
    return 0


def _panel_config(args: argparse.Namespace) -> dict:
    from yaml import YAMLError
    from .panelize import require_panel_rail

    try:
        cfg = load_config(args.config, profile=args.profile)
    except (OSError, YAMLError) as exc:
        raise ConfigError(f"无法读取拼板配置: {exc}") from exc
    export = any((args.generate, args.dxf, args.gerber, args.drill, args.pack_zip))
    require_panel_rail(args.rail, cfg, preview=not export)
    return cfg


def cmd_panelize(args: argparse.Namespace) -> int:
    """拼板编排：求解最优排布、联动板边 DFM 预检、输出 TOP-3 方案、可选生成拼板工程。"""
    from .panelize import (
        CutType,
        PanelSpec,
        check_panel_dfm,
        compare_max_vs_qty,
        panel_cost,
        recommend_panel_plans,
        solve_grid,
    )

    try:
        cfg = _panel_config(args)
    except ValueError as exc:
        print(f"[参数错误] {exc}", file=sys.stderr)
        return 2
    from .panel_guide import require_clear, summary, validate_facts
    import math
    try:
        facts = validate_facts(json.loads(Path(args.panel_facts).read_text(encoding="utf-8-sig"))) if args.panel_facts else {}
        if not all(math.isfinite(x) and x > 0 for x in (args.panel_w, args.panel_h, args.thickness)):
            raise ValueError("拼板尺寸和板厚须为有限正数")
        if args.spacing is not None and (not math.isfinite(args.spacing) or args.spacing < 0):
            raise ValueError("间距须为有限非负数")
        if args.qty < 0:
            raise ValueError("需求数量不能为负")
        if args.yin_yang and any((args.dxf, args.gerber, args.drill, args.pack_zip)):
            from .panelize import require_panel_rail
            require_panel_rail(args.rail, cfg, for_smt=True)
    except (OSError, ValueError) as exc:
        print(f"[参数错误] {exc}", file=sys.stderr)
        return 2
    if args.all_objects and not args.generate:
        print("[参数错误] --all-objects 必须与 --generate 同用", file=sys.stderr)
        return 2
    if args.generate and args.yin_yang and not args.all_objects:
        print("[参数错误] 阴阳拼工程须显式指定 --project、--generate 和 --all-objects", file=sys.stderr)
        return 2
    if args.generate and not args.project:
        print("[参数错误] --generate 仅支持 --project 的规则阵列", file=sys.stderr)
        return 2
    geo = None
    # Use the same offline-first geometry for projects and snapshots. Reading
    # only the envelope here would hide a measured edge conflict in strict mode.
    try:
        from .extractor import load_geometry
        geo = load_geometry(snapshot=args.geometry or args.project, exe=args.exe)
        bw, bh = geo.board.width, geo.board.height
    except ExtractError as exc:
        print(f"[提取失败] {exc}", file=sys.stderr)
        return 3
    except Exception as exc:
        print(f"[读取板框失败] {exc}", file=sys.stderr)
        return 3
    if bw <= 0 or bh <= 0:
        print(f"[尺寸无效] 板框为 {bw}×{bh}，无法拼板", file=sys.stderr)
        return 3

    vcut_clr = float(cfg.get("vcut_clearance_mm", 0.40))
    route_clr = float(cfg.get("min_board_edge_margin_mm", 0.20))

    cut = CutType(args.cut)
    spacing = args.spacing
    if spacing is None:
        spacing = 1.6 if cut == CutType.STAMP else 0.0

    spec = PanelSpec(
        max_w=args.panel_w, max_h=args.panel_h,
        rail=args.rail, spacing=spacing, cut=cut,
        allow_rotate=not args.generate,  # PANELIZE 按源板朝向重复，不旋转源板图元。
    )

    if args.generate:
        if (not all(math.isfinite(x) for x in (spec.max_w, spec.max_h, spec.rail, spec.spacing, args.thickness))
                or args.thickness <= 0 or spec.spacing < 0 or spec.validate(cfg)):
            print("[参数错误] 写回尺寸、间距、工艺边或板厚无效", file=sys.stderr)
            return 2

    if getattr(args, "yin_yang", False):
        from .yinyang import render_yin_yang_html, solve_yin_yang
        t_mm = float(getattr(args, "thickness", 1.6) or 1.6)
        yy = solve_yin_yang(bw, bh, spec, thickness_mm=t_mm, cfg=cfg, geo=geo,
                            panel_facts=facts, qty=args.qty)
        if args.strict_panel:
            try:
                require_clear(yy.dfm_check, spec)
            except ValueError as exc:
                print(str(exc), file=sys.stderr)
                return 1
        yy_html = None
        yy_dxf = None
        yy_gerber = None
        yy_drill = None
        yy_zip = None
        generated = validation = None
        if yy.ok and args.generate:
            from .panel_project import PanelGenError, generate_panel_project
            from .validate import compare
            source = Path(args.project)
            try:
                generated = generate_panel_project(
                    source, args.generate, yy.native_grid(spec), spec, all_objects=True,
                    mirror_axis=yy.symmetry_axis, thickness_mm=t_mm, cfg=cfg, overwrite=args.overwrite,
                )
            except (PanelGenError, ValueError, OSError) as exc:
                print(f"[阴阳拼工程生成失败] {exc}", file=sys.stderr)
                return 1
            if not args.no_validate:
                root = source.parent if source.is_file() else source
                original = next(root.rglob("*.epcb2"))
                validation = compare(original, Path(args.generate) / original.relative_to(root), exe=args.exe)
        valid = validation is None or validation.passed
        if yy.ok and valid:
            if getattr(args, "html", None):
                hp = Path(args.html)
                hp.parent.mkdir(parents=True, exist_ok=True)
                hp.write_text(render_yin_yang_html(yy), encoding="utf-8", newline="\n")
                yy_html = str(hp)
            if getattr(args, "dxf", None):
                from .cad_export import write_yinyang_dxf
                yy_dxf = str(write_yinyang_dxf(yy, args.dxf))
            if getattr(args, "gerber", None):
                from .cad_export import write_yinyang_gerber_gko
                yy_gerber = str(write_yinyang_gerber_gko(yy, args.gerber))
            if getattr(args, "drill", None):
                from .cad_export import write_yinyang_drill_drl
                yy_drill = str(write_yinyang_drill_drl(yy, args.drill))
            if getattr(args, "pack_zip", None):
                from .cad_export import export_yinyang_fab_package_zip
                yy_zip = str(export_yinyang_fab_package_zip(
                    yy, args.pack_zip, thickness_mm=t_mm, layers=int(getattr(args, "layer", 2) or 2),
                ))
        if args.json:
            payload = yy.to_dict()
            payload["html_report"] = yy_html
            payload["dxf_export"] = yy_dxf
            payload["gerber_export"] = yy_gerber
            payload["drill_export"] = yy_drill
            payload["fab_package_zip"] = yy_zip
            if args.generate:
                payload.update(ok=yy.ok and valid, generated=str(generated) if generated else None,
                               validation_skipped=bool(generated and args.no_validate),
                               generated_validation=validation.to_dict() if validation else None)
            print(json.dumps(payload, ensure_ascii=False, indent=2))
            return 0 if yy.ok and valid else 1
        if not yy.ok:
            print(f"[阴阳拼失败] {yy.reason}", file=sys.stderr)
            return 1
        if generated:
            print(f"  阴阳拼工程副本 {generated}")
            print("  " + (validation.summary() if validation else "未校验"))
            if not valid:
                return 1
        sv = yy.smt_savings
        print(f"双面 SMT 阴阳拼结果: {yy.panel_w:.1f} × {yy.panel_h:.1f} mm ({yy.pairs} 对 / {yy.total_units} 片)")
        print(f"  整板利用率: {yy.utilization * 100:.1f}%  |  对称翻转轴: {yy.symmetry_axis}")
        print(f"  共用钢网的假设差额 ¥{sv['saving_cny']:.0f}，以厂方复核与实际报价为准")
        if yy.quantity:
            print(f"  需求 {args.qty} 片，整拼 {yy.quantity['panels']} 张，合计 {yy.quantity['delivered']} 片")
        print("  " + summary(yy.dfm_check.guide))
        for w in yy.warnings:
            print(f"  ⚠ {w}")
        if yy_html:
            print(f"  📊 阴阳拼 SVG 报告: {yy_html}")
        if yy_dxf:
            print(f"  📐 AutoCAD R12 DXF 工程图 (TOP/BOTTOM分层): {yy_dxf}")
        if yy_gerber:
            print(f"  🏭 RS-274X Gerber 边框层: {yy_gerber}")
        if yy_drill:
            print(f"  🔩 Excellon NC 钻孔文件: {yy_drill}")
        if yy_zip:
            print(f"  📦 阴阳拼机械规划包（非完整生产文件）: {yy_zip}")
        return 0

    price = args.price
    if price is None:
        price = 410.0 if args.layer <= 2 else 460.0

    top_plans = recommend_panel_plans(
        bw, bh, spec,
        need_qty=args.qty or 0,
        price_per_m2=price,
        geo=geo,
        vcut_clearance=vcut_clr,
        route_clearance=route_clr,
        cfg=cfg,
        layers=int(getattr(args, "layer", 2) or 2),
        thickness_mm=float(getattr(args, "thickness", 1.6) or 1.6),
    )

    if getattr(args, "auto_safe", False) and top_plans:
        top1 = top_plans[0]
        if not top1.dfm_safe and any(getattr(args, key, None)
                                     for key in ("dxf", "gerber", "drill", "pack_zip", "generate")):
            print("未找到通过拼板安全检查的候选，已停止导出。请先查看预览和工艺风险。", file=sys.stderr)
            return 1
        if top1.packing is not None and top1.spec is not None:
            spec = top1.spec
            result = top1.packing
        else:
            result = solve_grid(bw, bh, spec)
    else:
        result = solve_grid(bw, bh, spec)

    problems = spec.validate(cfg)
    thickness_mm = float(getattr(args, "thickness", 1.6) or 1.6)
    if result.ok:
        from .multi_panel import thickness_panel_limit_warnings
        problems.extend(
            thickness_panel_limit_warnings(result.panel_w, result.panel_h, thickness_mm)
        )
    dfm_check = check_panel_dfm(
        bw, bh, spec, result=result, geo=geo,
        vcut_clearance=vcut_clr, route_clearance=route_clr, cfg=cfg,
        thickness_mm=thickness_mm, panel_facts=facts,
    )
    if args.strict_panel:
        try:
            require_clear(dfm_check, spec)
        except ValueError as exc:
            print(str(exc), file=sys.stderr)
            return 1

    cost = panel_cost(result, bw, bh, max(1, args.qty or 1), spec, price) if result.ok else None
    qty_cmp = None
    if args.qty and args.qty > 0 and result.ok:
        qty_cmp = compare_max_vs_qty(bw, bh, args.qty, spec, price)

    gen_path = None
    gen_check = None
    html_report_path = None
    if getattr(args, "html", None):
        from .reporter import write_panel_html
        html_report_path = write_panel_html(
            args.html, bw, bh, result, spec,
            cost=cost, dfm_check=dfm_check, top_plans=top_plans,
        )

    dxf_export_path = None
    gerber_export_path = None
    drill_export_path = None
    fab_zip_path = None
    if result.ok:
        if getattr(args, "dxf", None):
            from .cad_export import write_panel_dxf
            dxf_export_path = str(write_panel_dxf(result, spec, args.dxf))
        if getattr(args, "gerber", None):
            from .cad_export import write_panel_gerber_gko
            gerber_export_path = str(write_panel_gerber_gko(result, spec, args.gerber))
        if getattr(args, "drill", None):
            from .cad_export import write_panel_drill_drl
            drill_export_path = str(write_panel_drill_drl(result, spec, args.drill))
        if getattr(args, "pack_zip", None):
            from .cad_export import export_single_fab_package_zip
            from .reporter import render_panel_html
            h_txt = render_panel_html(bw, bh, result, spec, cost=cost, dfm_check=dfm_check, top_plans=top_plans)
            fab_zip_path = str(export_single_fab_package_zip(
                result, spec, bw, bh, args.pack_zip,
                thickness_mm=thickness_mm, layers=args.layer,
                warnings=problems, html_text=h_txt, dfm_check=dfm_check,
            ))

    if args.generate and result.ok:
        from .panel_project import PanelGenError, generate_panel_project
        src = Path(args.project)
        try:
            gen_path = generate_panel_project(
                src, args.generate, result, spec, thickness_mm=args.thickness, cfg=cfg,
                all_objects=args.all_objects,
                overwrite=getattr(args, "overwrite", False),
            )
        except PanelGenError as exc:
            print(f"[生成失败] {exc}", file=sys.stderr)
        if gen_path and not args.no_validate:
            from .validate import compare
            src_root = src.parent if src.is_file() else src
            boards = list(src_root.rglob("*.epcb2"))
            orig = boards[0] if len(boards) == 1 else None
            dest = Path(args.generate) / orig.relative_to(src_root) if orig else None
            gen_check = compare(orig, dest, exe=args.exe)

    skipped = bool(gen_path and args.no_validate)
    ok = result.ok
    if args.generate:
        ok = ok and bool(gen_path) and (skipped or (gen_check is not None and gen_check.passed))

    # ---- JSON 输出 ----
    if args.json:
        payload = {
            "board": {"w": bw, "h": bh},
            "spec": {
                "max_w": spec.max_w, "max_h": spec.max_h, "rail": spec.rail,
                "spacing": spec.spacing, "cut": spec.cut.value,
            },
            "warnings": problems,
            "packing": (
                {
                    "ok": result.ok, "total": result.total,
                    "rows": result.row_count, "cols": result.max_cols,
                    "panel_w": result.panel_w, "panel_h": result.panel_h,
                    "utilization": result.utilization,
                    "usable_utilization": result.usable_utilization,
                    "layout": [
                        {"rotated": r.rotated, "count": r.count}
                        for r in result.rows
                    ],
                } if result.ok else {"ok": False, "reason": result.reason}
            ),
            "cost": cost,
            "qty_compare": qty_cmp,
            "dfm_check": dfm_check.to_dict(),
            "top_plans": [p.to_dict() for p in top_plans],
            "html_report": str(html_report_path) if html_report_path else None,
            "dxf_export": dxf_export_path,
            "gerber_export": gerber_export_path,
            "drill_export": drill_export_path,
            "fab_package_zip": fab_zip_path,
            "ok": ok,
            "validation_skipped": skipped,
            "generated": str(gen_path) if gen_path else None,
            "generated_validation": gen_check.to_dict() if gen_check else None,
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0 if ok else 1

    # ---- 终端输出 ----
    from .terminal_ui import Term, render_panel_plan

    term = Term(color=True)
    print(render_panel_plan(bw, bh, result, spec, cost=cost, qty_cmp=qty_cmp,
                            dfm_check=dfm_check, top_plans=top_plans,
                            term=term))

    if dfm_check.guide:
        print("  " + summary(dfm_check.guide))
    if problems:
        for p in problems:
            print(f"  ⚠ 规格问题: {p}")
        print()

    if html_report_path:
        print(f"  📊 拼板 SVG 可视化报告已写出: {html_report_path}")
    if dxf_export_path:
        print(f"  📐 AutoCAD R12 DXF 工程图: {dxf_export_path}")
    if gerber_export_path:
        print(f"  🏭 RS-274X Gerber 边框层: {gerber_export_path}")
    if drill_export_path:
        print(f"  🔩 Excellon NC 钻孔文件: {drill_export_path}")
    if fab_zip_path:
        print(f"  📦 一键板厂下单工艺包 ZIP: {fab_zip_path}")
    if any([html_report_path, dxf_export_path, gerber_export_path, fab_zip_path]):
        print()

    if gen_path:
        print(f"  拼板工程副本: {gen_path}")
        if skipped:
            print("  官方格式未校验（--no-validate）")
        elif gen_check is not None:
            print(f"  官方格式校验: {gen_check.summary()}")
    elif args.generate:
        print("  未生成拼板工程（见上方错误）")
    return 0 if ok else 1


def cmd_mix_panel(args: argparse.Namespace) -> int:
    """多板混拼 Guillotine 求解、V-CUT 贯通校验与可选真实 .eprj3 实体合并。"""
    from .multi_panel import (
        parse_board_spec,
        render_multi_panel_html,
        solve_multi_board,
    )
    from .panelize import CutType

    try:
        cfg = _panel_config(args)
    except ValueError as exc:
        print(f"[参数错误] {exc}", file=sys.stderr)
        return 2
    cut = CutType(args.cut)
    spacing = args.spacing
    if spacing is None:
        spacing = 1.6 if cut == CutType.STAMP else 0.0
    price = 410.0 if args.layer <= 2 else 460.0

    proj_specs = getattr(args, "project_board", None) or []
    dim_specs = getattr(args, "board", None) or []
    if dim_specs and (proj_specs or args.generate):
        print("[参数错误] --board 不能与 --project-board 或 --generate 混用", file=sys.stderr)
        return 2
    if not proj_specs and not dim_specs:
        print("[参数错误] 必须提供至少一个 --board 或 --project-board", file=sys.stderr)
        return 2

    gen_res = None
    gen_val = None
    if proj_specs:
        from .multi_panel_project import (
            MultiPanelGenError,
            generate_multi_panel_project,
            load_source_board,
        )
        from .validate import validate_file

        sources = []
        for idx, raw in enumerate(proj_specs, 1):
            # 兼容 Windows 盘符路径如 D:\a\b.eprj3:2
            qty = 1
            path_str = raw
            if ":" in raw and raw.rsplit(":", 1)[1].isdigit():
                cand_path, cand_qty = raw.rsplit(":", 1)
                if Path(cand_path).exists():
                    path_str, qty = cand_path, int(cand_qty)
            try:
                sources.append(load_source_board(path_str, name=f"Board{idx}_{Path(path_str).stem}", qty=qty))
            except MultiPanelGenError as exc:
                print(f"[加载源工程失败] {exc}", file=sys.stderr)
                return 3

        if getattr(args, "generate", None):
            try:
                gen_res = generate_multi_panel_project(
                    sources,
                    args.generate,
                    max_w=args.panel_w,
                    max_h=args.panel_h,
                    rail=args.rail, cfg=cfg,
                    spacing=spacing,
                    cut=cut,
                    thickness_mm=args.thickness,
                    price_per_m2=price,
                    overwrite=getattr(args, "overwrite", False),
                )
            except MultiPanelGenError as exc:
                print(f"[混拼工程生成失败] {exc}", file=sys.stderr)
                return 4
            res = gen_res.packing
            gen_val = validate_file(gen_res.epcb2_path, exe=args.exe)
        else:
            from .multi_panel import BoardItem
            from .multi_panel_project import attach_multi_panel_edge_dfm
            items = [BoardItem(s.name, s.width_mm, s.height_mm, s.qty) for s in sources]
            res = solve_multi_board(
                items, max_w=args.panel_w, max_h=args.panel_h, rail=args.rail, cfg=cfg,
                spacing=spacing, cut=cut, thickness_mm=args.thickness, price_per_m2=price,
            )
            attach_multi_panel_edge_dfm(res, sources, cfg=cfg)
    else:
        try:
            items = [parse_board_spec(b) for b in dim_specs]
        except ValueError as exc:
            print(f"[参数错误] {exc}", file=sys.stderr)
            return 2

        res = solve_multi_board(
            items,
            max_w=args.panel_w,
            max_h=args.panel_h,
            rail=args.rail, cfg=cfg,
            spacing=spacing,
            cut=cut,
            thickness_mm=args.thickness,
            price_per_m2=price,
        )

    html_path = None
    if args.html:
        p = Path(args.html)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(render_multi_panel_html(res), encoding="utf-8", newline="\n")
        html_path = str(p)

    dxf_path = None
    gerber_path = None
    drill_path = None
    fab_zip_path = None
    if res.ok and getattr(args, "dxf", None):
        from .cad_export import write_multi_panel_dxf
        dxf_path = str(write_multi_panel_dxf(res, args.dxf))
    if res.ok and getattr(args, "gerber", None):
        from .cad_export import write_multi_panel_gerber_gko
        gerber_path = str(write_multi_panel_gerber_gko(res, args.gerber))
    if res.ok and getattr(args, "drill", None):
        from .cad_export import write_multi_panel_drill_drl
        drill_path = str(write_multi_panel_drill_drl(res, args.drill))
    if res.ok and getattr(args, "pack_zip", None):
        from .cad_export import export_multi_fab_package_zip
        fab_zip_path = str(export_multi_fab_package_zip(
            res, args.pack_zip, thickness_mm=args.thickness, layers=args.layer,
        ))

    if args.json:
        payload = res.to_dict()
        payload["html_report"] = html_path
        payload["dxf_export"] = dxf_path
        payload["gerber_export"] = gerber_path
        payload["drill_export"] = drill_path
        payload["fab_package_zip"] = fab_zip_path
        if gen_res is not None:
            payload["generated_project"] = gen_res.to_dict()
            payload["packing_ok"] = res.ok
            payload["ok"] = res.ok and gen_val.passed
            payload["generated_validation"] = gen_val.to_dict()
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0 if payload["ok"] else 1

    if not res.ok:
        print(f"[混拼失败] {res.reason}", file=sys.stderr)
        return 1

    cc = res.cost_comparison
    box_tag = " [≤100×100 特价框]" if res.within_100x100 else ""
    print(f"多板混拼结果: {res.panel_w:.1f} × {res.panel_h:.1f} mm{box_tag}")
    print(f"  整板利用率: {res.utilization * 100:.1f}%  |  较分批单出省板材面积: {cc.get('area_saving_pct', 0):.1f}%")
    print(f"  全板贯通 V-CUT: {'✅ 可行' if res.full_vcut_feasible else '⚠ 受阻'}  |  推荐工艺: {res.recommended_cut.upper()}")
    for p in res.placements:
        rot = " (旋转90°)" if p.rotated else ""
        print(f"  - {p.name}#{p.instance}: ({p.x:.1f}, {p.y:.1f})  {p.w:.1f}×{p.h:.1f} mm{rot}")
    for w in res.warnings:
        print(f"  ⚠ {w}")
    if len({pl.name for pl in res.placements}) >= 2:
        print("  ⚠ 嘉立创国内站提示：多款不同设计混拼通常触发多款拼板工程费，不享受 100×100mm 5元/免费单款特价，实际以下单系统报价为准。")
    if gen_res is not None:
        print(f"  多板混拼实体工程副本: {gen_res.project_path}")
        print(f"     合并子板 {gen_res.merged_boards} 块 | 去重内嵌封装/符号文档 {gen_res.embedded_docs_count} 个")
        print(f"  官方格式校验: {gen_val.summary()}")
    if html_path:
        print(f"  📊 多板混拼 SVG 报告: {html_path}")
    if dxf_path:
        print(f"  📐 AutoCAD R12 DXF 工程图: {dxf_path}")
    if gerber_path:
        print(f"  🏭 RS-274X Gerber 边框层: {gerber_path}")
    if drill_path:
        print(f"  🔩 Excellon NC 钻孔文件: {drill_path}")
    if fab_zip_path:
        print(f"  📦 一键板厂下单工艺包 ZIP: {fab_zip_path}")
    if gen_val is not None and not gen_val.passed:
        return 1
    return 0


def cmd_fix(args: argparse.Namespace) -> int:
    """无人闭环修复：离线加载 -> 事务安全修复 -> 仅写回 run.applied -> 官方校验 -> 落盘复扫 diff。"""
    from .diff import diff_files, load_board_any, write_diff_html
    from .project_writer import ProjectWriteError, write_fixes_to_project
    from .validate import compare as validate_compare

    try:
        cfg = load_config(args.config, profile=getattr(args, "profile", None))
    except ConfigError as exc:
        print(f"[配置错误] {exc}", file=sys.stderr)
        return 2

    src_proj = Path(args.project)
    out_root = Path(args.out)
    out_root.mkdir(parents=True, exist_ok=True)
    fixed_dir = out_root / "fixed_project"

    try:
        geo = load_board_any(args.geometry) if args.geometry else load_board_any(src_proj)
        require_scan_input(geo)
    except (FileNotFoundError, ValueError, ExtractError) as exc:
        print(f"[加载失败] {exc}", file=sys.stderr)
        return 3

    run = run_with_fixes(geo, cfg=cfg)
    try:
        wb_res = write_fixes_to_project(
            src_proj, fixed_dir, run.applied, overwrite=getattr(args, "overwrite", False),
            source_epcb2=geo.source_epcb2,
        )
    except ProjectWriteError as exc:
        print(f"[写回失败] {exc}", file=sys.stderr)
        return 4

    # 官方格式校验（严格比对被写回的目标板 orig_epcb2 vs target_epcb2，防止多板工程跨板错位）
    wb_check = validate_compare(wb_res.orig_epcb2, wb_res.target_epcb2, exe=args.exe)

    # 生成可交互板面定位与修复明细报告 fix_report.html
    from .fix_report import write_fix_report_html
    fix_report_html = write_fix_report_html(geo, run, out_root / "fix_report.html", writeback=wb_res)

    # 对写回后的目标 .epcb2 直接再扫并生成 before/after diff HTML
    diff_before_target = wb_res.orig_epcb2 if wb_res.orig_epcb2 is not None else src_proj
    diff_after_target = wb_res.target_epcb2 if wb_res.target_epcb2 is not None else fixed_dir
    disk_diff = diff_files(diff_before_target, diff_after_target, cfg=cfg)
    diff_html = write_diff_html(disk_diff, out_root / "diff.html")

    payload = {
        "source_project": str(src_proj),
        "fixed_project": str(wb_res.project_path),
        "fix_report_html": str(fix_report_html),
        "diff_html": str(diff_html),
        "fix_run": run.summary(),
        "action_breakdown": run.action_breakdown,
        "writeback": wb_res.to_dict(),
        "ok": wb_check.passed and disk_diff.introduced_fatal == 0,
        "official_validate": wb_check.to_dict(),
        "disk_rescan_diff": disk_diff.to_dict(),
    }
    summary_path = out_root / "fix_summary.json"
    summary_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8", newline="\n")

    if getattr(args, "json", False):
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    elif not getattr(args, "quiet", False):
        s = run.summary()
        print(f"修复副本: {src_proj} -> {wb_res.project_path}")
        print(f"  事务修复  : 应用 {s['applied']} 条 / 回滚转人工 {s['skipped']} 条 / 新增回归 {s['regressions']} 条")
        print(f"  工程写回  : 落盘 {len(wb_res.written)} 条 / 待人工 {len(wb_res.deferred)} 条")
        print(f"  官方格式校验: {wb_check.summary()}")
        print(f"  磁盘复扫  : verdict={disk_diff.verdict} (已解决 -{len(disk_diff.resolved)} / 新增 +{len(disk_diff.introduced)})")
        print(f"  双报告输出: {diff_html} | {summary_path}")

    return 0 if payload["ok"] else 1


def cmd_diff(args: argparse.Namespace) -> int:
    from .diff import diff_files, write_diff_html

    try:
        cfg = load_config(args.config, profile=getattr(args, "profile", None))
    except ConfigError as exc:
        print(f"[配置错误] {exc}", file=sys.stderr)
        return 2
    try:
        rep = diff_files(
            args.before,
            args.after,
            cfg=cfg,
            only=_split(args.only),
            skip=_split(args.skip),
        )
    except (FileNotFoundError, ValueError, ExtractError) as exc:
        print(f"[对比失败] {exc}", file=sys.stderr)
        return 3

    html_path = write_diff_html(rep, args.html) if getattr(args, "html", None) else None
    if getattr(args, "json", False):
        data = rep.to_dict()
        if html_path:
            data["html_report"] = str(html_path)
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return rep.exit_code()

    if not getattr(args, "quiet", False):
        d = rep.to_dict()
        s = d["summary"]
        print(f"改板前: {args.before}  ({d['board']['before']['width_mm']}×{d['board']['before']['height_mm']} mm)")
        print(f"改板后: {args.after}  ({d['board']['after']['width_mm']}×{d['board']['after']['height_mm']} mm)")
        print(
            f"违例对比: {s['before']['total']} (致命 {s['before']['fatal']}) -> "
            f"{s['after']['total']} (致命 {s['after']['fatal']})  "
            f"| 已解决 -{s['resolved_count']} / 新增回归 +{s['introduced_count']} (致命 {s['introduced_fatal_count']})"
        )
        print(f"综合结论: {rep.verdict}")
        if html_path:
            print(f"HTML报告: {html_path}")
    return rep.exit_code()


def cmd_demo(args: argparse.Namespace) -> int:
    from .workbench import write_workbench_html

    try:
        out_path, data = write_workbench_html(
            args.geometry,
            args.out,
            profile=getattr(args, "profile", None),
            qty=int(getattr(args, "qty", 30)),
            cut=getattr(args, "cut", "vcut"),
            thickness_mm=float(getattr(args, "thickness", 1.6)),
        )
    except Exception as exc:
        print(f"[工作台生成失败] {exc}", file=sys.stderr)
        return 2

    if getattr(args, "json", False):
        print(json.dumps({
            "html": str(out_path),
            "size_bytes": out_path.stat().st_size,
            "board_name": data["board_name"],
            "profile": data["profile"],
            "before": data["before"]["summary"],
            "after": data["after"]["summary"],
            "applied_fixes_count": data["applied_fixes_count"],
            "panel_plans_count": len(data["panel_plans"]),
        }, ensure_ascii=False, indent=2))
    else:
        b = data["before"]["summary"]
        a = data["after"]["summary"]
        print(f"已生成离线可视化工作台: {out_path} ({out_path.stat().st_size / 1024:.1f} KB)")
        print(f"修复前: {b['total']} 项 (fatal {b['fatal']}) -> 修复后: {a['total']} 项 (fatal {a['fatal']})")
        print(f"拼板推荐: TOP-{len(data['panel_plans'])} 方案（目标 {data['qty']} 片）")
    return 0


def cmd_diff_jlcdfm(args: argparse.Namespace) -> int:
    from .epcb2 import parse_epcb2, to_geometry_dict
    from .extractor import from_dict, from_json_file
    from .jlcdfm_diff import compare_jlcdfm, load_jlcdfm_report, write_jlcdfm_diff_html

    try:
        p = Path(args.geometry)
        geo = from_dict(to_geometry_dict(parse_epcb2(p))) if p.suffix.lower() == ".epcb2" else from_json_file(p)
        prof = getattr(args, "profile", None)
        cfg = load_config(profile=prof)
        extra_rules = None
        if getattr(args, "rules_dir", None):
            from .rules.custom import load_custom_rules
            extra_rules = load_custom_rules(args.rules_dir)
        scan_res = scan(geo, cfg=cfg, extra_rules=extra_rules)
        official_items = load_jlcdfm_report(args.jlcdfm)
        diff = compare_jlcdfm(scan_res, official_items, board_name=p.name, profile=prof or "jlc_default")
        html_path = write_jlcdfm_diff_html(diff, args.out)
        if getattr(args, "json_out", None):
            jp = Path(args.json_out)
            jp.parent.mkdir(parents=True, exist_ok=True)
            jp.write_text(json.dumps(diff, ensure_ascii=False, indent=2), encoding="utf-8", newline="\n")
    except Exception as exc:
        print(f"[JLCDFM 对账失败] {exc}", file=sys.stderr)
        return 2

    if getattr(args, "json", False):
        print(json.dumps({**diff, "html": str(html_path)}, ensure_ascii=False, indent=2))
    else:
        s = diff["summary"]
        print(f"已生成官方 JLCDFM 三向对账报告: {html_path}")
        print(f"双方共同检出: {s['both_rule_count']} 类 | 仅官方检出: {s['official_only_rule_count']} 类 (内置外 {s['official_only_out_of_scope_count']}) | 仅 dfm-guard: {s['dfm_guard_only_rule_count']} 类")
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    from .server import run_server

    return run_server(host=str(getattr(args, "host", "127.0.0.1")), port=int(getattr(args, "port", 18765)))


def cmd_mcp(_: argparse.Namespace) -> int:
    from .mcp_server import serve_stdio

    return serve_stdio()


def cmd_baseline(args: argparse.Namespace) -> int:
    """baseline 子命令分发：save / diff。"""
    if getattr(args, "bl_cmd", None) == "save":
        return cmd_baseline_save(args)
    if getattr(args, "bl_cmd", None) == "diff":
        return cmd_baseline_diff(args)
    print("[用法] dfm-guard baseline {save|diff} ...", file=sys.stderr)
    return 2


def main(argv: list[str] | None = None) -> int:
    # Windows 控制台默认可能是 GBK；统一用 UTF-8，避免中文报告/摘要乱码。
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:  # pragma: no cover - 非 TTY/特殊流
            pass
    parser = _build_parser()
    args = parser.parse_args(argv)
    handler = {
        "scan": cmd_scan,
        "fix": cmd_fix,
        "diff": cmd_diff,
        "run": cmd_run,
        "ci": cmd_ci,
        "rules": cmd_rules,
        "explain": cmd_explain,
        "coverage": cmd_coverage,
        "group": cmd_group,
        "cost": cmd_cost,
        "panelize": cmd_panelize,
        "mix-panel": cmd_mix_panel,
        "demo": cmd_demo,
        "diff-jlcdfm": cmd_diff_jlcdfm,
        "serve": cmd_serve,
        "mcp": cmd_mcp,
        "baseline": cmd_baseline,
        "doctor": cmd_doctor,
        "version": cmd_version,
    }[args.cmd]
    return handler(args)


if __name__ == "__main__":
    sys.exit(main())
