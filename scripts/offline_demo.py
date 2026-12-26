"""从自制样例生成独立 HTML 和可追溯的本地检查记录。需要仓库源码与 PyYAML。"""
from __future__ import annotations

import argparse
import html
import json
from pathlib import Path

import check_distribution
import compare_quotes
import manufacturing_cases
import model_trial
from dfm_evidence import digest


def _estimate_row(group):
    def plan(p):
        w, h = p["panel_mm"]
        return (f'<td>{p["rows"]}×{p["columns"]} · {p["panels"]} 张'
                f'<small>{w:g}×{h:g} mm · 利用率 {p["utilization"]:.1%}</small>'
                f'¥{p["estimated_fen"] / 100:.2f}</td>')
    return (f'<tr><th scope="row">{group["width_mm"]}×{group["height_mm"]} mm'
            f'<small>{group["layers"]} 层 · {group["qty"]} 片</small></th>'
            + "".join(plan(p) for p in group["alternatives"])
            + f'<td>¥{group["estimated_delta_fen"] / 100:.2f}</td></tr>')


def _render(report, estimates, checks, svg):
    a, b, c = (report["cases"][key] for key in "ABC")
    fix = a["applied"][0]["params"]
    v = b["hotspot"]
    pw, ph = c["panel_mm"]
    hashes = "".join(f'<dt>案例 {name} · 源文件前后相同</dt><dd>{case["input_sha256"]}</dd>'
                     for name, case in report["cases"].items())
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>DFM Guard · 制造预检离线演示</title>
<style>
*{{box-sizing:border-box}}body{{margin:0;background:#f4f5f0;color:#172f31;font:16px/1.72 system-ui,'Microsoft YaHei',sans-serif;font-variant-numeric:tabular-nums}}
main{{max-width:1040px;margin:auto;padding:36px 5%}}header,footer{{display:flex;flex-wrap:wrap;gap:8px;justify-content:space-between;align-items:center}}
header{{padding-bottom:14px;border-bottom:2px solid}}b,.tag{{color:#086557}}h1{{font-size:clamp(28px,5vw,48px);letter-spacing:-.04em;line-height:1.22;margin:36px 0 10px}}
h2{{font-size:23px;line-height:1.4;margin:8px 0}}p{{margin:6px 0 16px}}.tag{{font-size:13px;font-weight:700;letter-spacing:.08em}}
section{{border-top:1px solid #b9ccc3;padding:22px 0}}.cases{{display:grid;grid-template-columns:1.15fr 1fr;gap:30px;margin-top:25px}}
figure{{margin:0;background:#fff;border-radius:12px;padding:14px}}figcaption{{text-align:center;color:#385456;font-size:14px}}.risk{{color:#983710}}
.scroll{{overflow-x:auto}}table{{width:100%;border-collapse:collapse;background:white;text-align:left;font-size:15px}}
td,th{{padding:13px 16px;border-bottom:1px solid #dde4e1;white-space:nowrap}}thead{{background:#153c3c;color:white}}
small{{display:block;font-weight:400;color:#526669}}details{{margin:14px 0}}summary{{cursor:pointer;color:#086557;font-weight:bold}}
dd{{font:13px/1.5 monospace;margin:0 0 10px;overflow-wrap:anywhere}}footer{{font-size:13px;color:#506364}}
@media(max-width:680px){{.cases{{display:block}}figure{{margin-bottom:20px}}td,th{{padding:9px}}}}
@media print{{body{{background:white}}section,figure,tr{{break-inside:avoid}}main{{padding:0}}.scroll{{overflow:visible}}}}
</style></head><body><main>
<header><strong>DFM Guard</strong><span>v{html.escape(report["version"])} 源码 · jlc_default · 合成夹具</span></header>
<h1>哪些问题可以交给工具修复？</h1>
<p>三个案例分别检查单条线宽、异网过孔重叠和规则拼板。副本由本地解析器复扫，未调用官方格式校验器或桌面 EDA。</p>
<div class="cases"><div>
<section><span class="tag">A　仅修改副本</span><h2>线宽 {fix["old_width"]:.2f} → {fix["new_width"]:.2f} mm</h2>
<p>对照磁盘记录，只有 SIG1 的宽度改变。复扫违例从 {a["before"]["total"]} 项降到 {a["after"]["total"]} 项。实际布线还需核对阻抗和电气要求。</p></section>
<section><span class="tag risk">B　保留 {b["after"]["fatal"]} 项致命风险</span><h2>异网铜环重叠 {abs(v["measured"]):.2f} mm</h2>
<p>64 个过孔中，V3_3 和 V3_4 的间距低于 {v["limit"]:g} mm。热点在 ({v["location"]["x"]}, {v["location"]["y"]}) mm。没有写出修改副本。</p>
<p>{html.escape(b["manual"])}</p></section></div>
<figure><span class="tag">C　拼板副本回读</span><h2>{pw:g}×{ph:g} mm · {c["per_panel"]} 拼</h2>
{svg}<figcaption>单板 40×30 mm，四边各 5 mm<br>板厚假设 1.6 mm · 面积利用率 {c["utilization"]:.1%} · 复扫 {c["after"]["total"]} 项</figcaption></figure></div>
<section><h2>同样的片数，换个阵列要多少板材？</h2>
<p>取三种外形，按相同需求片数比较。表内为<b>面积估算</b>，实盘报价尚未取得。</p>
<div class="scroll"><table><thead><tr><th>单板与需求</th><th>方案一</th><th>方案二</th><th>估算差额</th></tr></thead>
<tbody>{''.join(_estimate_row(g) for g in estimates["groups"])}</tbody></table></div>
<p><small>面积费 = 拼板宽 × 高 × 张数 ÷ 1,000,000 × 每平方米单价。宽高用毫米，按仓库内置单价计算，每种方案四舍五入到分。差额按方案一减方案二。{html.escape(estimates["limits"])}。{html.escape(estimates["assumptions"])}</small></p></section>
<section><h2>如何核对结果</h2><p>查看同次输出的 cases/summary.json 和 A、B、C 目录的 before.json、after.json。
本地 MCP 处理器自检 {checks["local_mcp_checks"]} 题，使用公开开发集。模型调用 {checks["model_calls"]} 次，尚无盲测成绩。</p>
<details><summary>展开源板 SHA-256 和评测版本</summary><dl>{hashes}<dt>引擎与评测输入指纹</dt>
<dd>{report["engine_sha256"]}</dd><dt>题目协议</dt><dd>{checks["protocol_sha256"]}</dd></dl></details></section>
<footer><span>DFM Guard · 离线演示</span><span>#嘉立创EDA AI生态热身赛</span></footer>
</main></body></html>"""


def run(out):
    count = len(check_distribution.runtime_files())
    out.mkdir(parents=True, exist_ok=False)
    report = manufacturing_cases.run_cases(out / "cases")
    estimates = compare_quotes.prepare(out / "pricing")
    checks = model_trial.prepare(out / "trial")
    svg = (out / "cases/C/layout.svg").read_text(encoding="utf-8")
    (out / "index.html").write_text(_render(report, estimates, checks, svg), encoding="utf-8", newline="\n")
    files = {p.relative_to(out).as_posix(): digest(p.read_bytes())
             for p in sorted(out.rglob("*")) if p.is_file()}
    receipt = {"scope": "synthetic_offline_demo", "source_files": count,
               "model_check": checks, "files_sha256": files}
    (out / "receipt.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8", newline="\n")
    return receipt


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="仅接受尚不存在的输出目录")
    args = parser.parse_args()
    try:
        run(args.out)
    except (OSError, ValueError, RuntimeError) as exc:
        parser.error(str(exc))
    print(f"合成演示完成，离线打开 {args.out / 'index.html'}")
