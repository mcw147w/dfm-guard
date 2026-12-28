"""严格模式分别校验原始文件、拼板副本。任一未通过均返回非零。"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfm_agent.validate import validate_file

CASES = [
    ("原始工程（基线）",
     ROOT / ".cowork-temp/reference/using-easyeda-cli-to-design-pcb-with-ai-main"
            "/board/rev3-4layer/pcb/PCB1.epcb2"),
    ("拼板工程", ROOT / "out/panel_cli/pcb/PCB1.epcb2"),
]


def main() -> int:
    failed = False
    for label, path in CASES:
        result = validate_file(path, lenient=False, timeout=180)
        print(label, result.status, result.summary())
        for problem in result.problems[:5]:
            print(f"  - {json.dumps(problem, ensure_ascii=False)[:200]}")
        if not result.passed:
            failed = True
        if not result.completed:
            break
    return int(failed)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
