"""同时报告严格模式与兼容模式。仅兼容模式的完整比较用作写回门禁。"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfm_agent.validate import compare

ORIG = (ROOT / ".cowork-temp/reference/using-easyeda-cli-to-design-pcb-with-ai-main"
               "/board/rev3-4layer/pcb/PCB1.epcb2")
GEN = ROOT / "out/panel_cli/pcb/PCB1.epcb2"


def main() -> int:
    strict = compare(ORIG, GEN, lenient=False)
    print("严格模式（诊断）", strict.status, strict.summary())
    if not strict.completed:
        return 1
    check = compare(ORIG, GEN, lenient=True)
    print("兼容模式（门禁）", check.status, check.summary())
    return 0 if check.passed else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
