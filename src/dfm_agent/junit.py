"""标准 JUnit XML 测试报告导出器（零依赖，原生接入 GitLab CI / Jenkins / GitHub Actions）。

将 dfm-guard 的 13 条嘉立创工艺规则映射为标准 JUnit `<testsuite>` / `<testcase>`：
- 每条已注册规则对应 1 个 `<testcase>`（按 `available_rules()` 稳定排序，确定性输出）；
- 存在未抑制违例的规则记为 `<failure type="fatal|cost|delay">` 并附坐标、实测/限值与官方依据；
- 全部违例均被基线快照抑制的规则记为 `<skipped>`；
- 无违例规则记为通过。
"""

from __future__ import annotations

from pathlib import Path
import re
import xml.etree.ElementTree as ET

from . import __version__
from .models import ScanResult, Violation
from .scanner import available_rules

_SEV_RANK = {"fatal": 0, "cost": 1, "delay": 2}


_XML_ILLEGAL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")


def _sanitize_xml_text(raw: str) -> str:
    """移除 XML 1.0 非法控制字符并统一换行为 LF，确保 GitLab/Jenkins 稳定解析。"""
    s = str(raw).replace("\r\n", "\n").replace("\r", "\n")
    return _XML_ILLEGAL_RE.sub("", s)


def _sev_str(v: Violation) -> str:
    return v.severity.value if hasattr(v.severity, "value") else str(v.severity)


def _format_violation_line(v: Violation) -> str:
    sev = _sev_str(v)
    coord = f" @ ({v.location.x:.3f}, {v.location.y:.3f}) mm" if v.location is not None else ""
    metric = ""
    if v.measured is not None or v.limit is not None:
        m = f"{v.measured:.4g}" if v.measured is not None else "N/A"
        lim = f"{v.limit:.4g}" if v.limit is not None else "N/A"
        metric = f" (实测 {m} / 限值 {lim})"
    objs = f" objects={','.join(v.objects)}" if v.objects else ""
    basis = f" | 依据: {v.basis}" if v.basis else ""
    return _sanitize_xml_text(f"[{sev.upper()}] {v.message}{coord}{metric}{objs}{basis}")


def to_junit_xml(
    result: ScanResult,
    *,
    artifact_uri: str = "board.epcb2",
    suppressed_keys: set[tuple[str, tuple[str, ...]]] | None = None,
    deterministic: bool = False,
) -> str:
    """将 ScanResult 转换为标准 JUnit XML 字符串。"""
    artifact_uri = _sanitize_xml_text(artifact_uri)
    rules = available_rules()
    by_rule_active: dict[str, list[Violation]] = {r["id"]: [] for r in rules}
    by_rule_suppressed: dict[str, list[Violation]] = {r["id"]: [] for r in rules}

    for v in result.violations:
        key = (v.rule_id, tuple(sorted(v.objects)))
        is_sup = bool(suppressed_keys and key in suppressed_keys)
        target = by_rule_suppressed if is_sup else by_rule_active
        target.setdefault(v.rule_id, []).append(v)

    # 若出现未在 available_rules 中注册的扩展规则 ID，按字母序追加以保证完整性和确定性
    known_ids = {r["id"] for r in rules}
    extra_ids = sorted((set(by_rule_active) | set(by_rule_suppressed)) - known_ids)
    rule_entries = list(rules) + [{"id": rid, "name": rid} for rid in extra_ids]

    elapsed_sec = "0.000" if deterministic else f"{(result.elapsed_ms or 0) / 1000.0:.3f}"
    sev_counts = result.by_severity()

    failures_count = 0
    skipped_count = 0

    root = ET.Element(
        "testsuites",
        attrib={
            "name": "dfm-guard",
            "tests": str(len(rule_entries)),
            "failures": "0",
            "errors": "0",
            "skipped": "0",
            "time": elapsed_sec,
        },
    )
    suite = ET.SubElement(
        root,
        "testsuite",
        attrib={
            "name": f"dfm-guard:{artifact_uri}",
            "tests": str(len(rule_entries)),
            "failures": "0",
            "errors": "0",
            "skipped": "0",
            "time": elapsed_sec,
        },
    )

    props = ET.SubElement(suite, "properties")
    for k, val in [
        ("tool", "dfm-guard"),
        ("version", str(__version__)),
        ("artifact", artifact_uri),
        ("total_violations", str(len(result.violations))),
        ("fatal", str(sev_counts.get("fatal", 0))),
        ("cost", str(sev_counts.get("cost", 0))),
        ("delay", str(sev_counts.get("delay", 0))),
    ]:
        ET.SubElement(props, "property", attrib={"name": k, "value": val})

    for r in rule_entries:
        rid = r["id"]
        rname = r.get("name", rid)
        tc = ET.SubElement(
            suite,
            "testcase",
            attrib={
                "classname": f"dfm-guard.{rid}",
                "name": _sanitize_xml_text(f"{rid} ({rname})"),
            },
        )
        active = by_rule_active.get(rid, [])
        suppressed = by_rule_suppressed.get(rid, [])
        if active:
            failures_count += 1
            worst_sev = min((_sev_str(v) for v in active), key=lambda s: _SEV_RANK.get(s, 99))
            msg = f"{rid}: {len(active)} violation(s) [worst={worst_sev}]"
            fail_el = ET.SubElement(
                tc,
                "failure",
                attrib={
                    "type": worst_sev,
                    "message": _sanitize_xml_text(msg),
                },
            )
            lines = [_format_violation_line(v) for v in active]
            if suppressed:
                lines.append(f"({len(suppressed)} baseline-suppressed violation(s) omitted)")
            fail_el.text = _sanitize_xml_text("\n".join(lines))
        elif suppressed:
            skipped_count += 1
            ET.SubElement(
                tc,
                "skipped",
                attrib={
                    "message": f"Suppressed by dfm-guard baseline snapshot ({len(suppressed)} item(s))",
                },
            )

    root.set("failures", str(failures_count))
    root.set("skipped", str(skipped_count))
    suite.set("failures", str(failures_count))
    suite.set("skipped", str(skipped_count))

    ET.indent(root, space="  ")
    xml_body = ET.tostring(root, encoding="unicode")
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + xml_body + "\n"


def write_junit(
    result: ScanResult,
    path: str | Path,
    *,
    artifact_uri: str = "board.epcb2",
    suppressed_keys: set[tuple[str, tuple[str, ...]]] | None = None,
    deterministic: bool = False,
) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    xml_text = to_junit_xml(
        result,
        artifact_uri=artifact_uri,
        suppressed_keys=suppressed_keys,
        deterministic=deterministic,
    )
    p.write_text(xml_text, encoding="utf-8", newline="\n")
    return p
