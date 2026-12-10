"""一条命令运行当前 fixture 案例并比对 expected.json。"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

CASE_DIR = Path(__file__).resolve().parent
PROJECT_DIR = CASE_DIR / "project"
EXPECTED = json.loads((CASE_DIR / "expected.json").read_text(encoding="utf-8"))


def main() -> int:
    exe = shutil.which("eprj3-doctor")
    cmd = [exe] if exe else [sys.executable, "-m", "eprj3_doctor.cli"]
    cmd.extend(["check", str(PROJECT_DIR), "--format", "json"])
    if EXPECTED.get("strict"):
        cmd.append("--strict")

    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", check=False)
    if proc.returncode != EXPECTED["expected_exit_code"]:
        print(f"[FAIL] {CASE_DIR.name}: exit_code={proc.returncode}, expected={EXPECTED['expected_exit_code']}")
        print(proc.stderr)
        return 1

    report = json.loads(proc.stdout)
    summary = report["summary"]
    if summary["error"] != EXPECTED["expected_error"] or summary["warning"] != EXPECTED["expected_warning"]:
        print(f"[FAIL] {CASE_DIR.name}: summary={summary}, expected={EXPECTED}")
        return 1

    actual_rules = sorted({f["rule_id"] for f in report["findings"]})
    if actual_rules != sorted(EXPECTED["expected_rule_ids"]):
        print(f"[FAIL] {CASE_DIR.name}: rules={actual_rules}, expected={EXPECTED['expected_rule_ids']}")
        return 1

    print(
        f"[PASS] {CASE_DIR.name}: exit={proc.returncode}, "
        f"error={summary['error']}, warning={summary['warning']}, rules={actual_rules}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
