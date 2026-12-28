"""Assemble a Windows x64 demo from a Git commit and two pinned local archives.

No network access, package installation, execution of the embedded interpreter or
access to private projects. A manifest binds every payload member to its bytes.
"""
from __future__ import annotations

import argparse
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import subprocess
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parents[1]
PYTHON = "python-3.14.11-embed-amd64.zip"
YAML = "pyyaml-6.0.5-cp312-cp312-win_amd64.whl"
PIN = {
    PYTHON: "52b9775fe08eb7344068fb2ea161482cd78fdccbbe921603271cd60aaaec5964",
    YAML: "f570b8a68c24563f835c398a63114daabc93edac6d96500018bf944ebe6b3e17",
}
CASES = ("case1_clearance", "case2_mask", "case3_baseline")
FIXED = {
    "Start-DFM-Guard.cmd", "LICENSE", "security/anthropic_blocklist.json",
    "data/jlc_spec_2026.json", "scripts/local_stdio.py", "docs/WORKBENCH-WINDOWS.md",
    "docs/PANEL-GUIDE.md", "docs/MODEL-TRIALS.md", "docs/validation/first-run.md",
    "docs/validation/model-results.json", "docs/validation/prequotes-20261224.json",
    "docs/validation/render/README.md", "docs/validation/render/SpecGuard-MIT.txt",
    "docs/validation/render/cam-evidence.json",
    *(f"scripts/screen_demo/{name}" for name in ("client.py", "index.html", "style.css", "app.js")),
    *(f"cases/{case}/{name}.json" for case in CASES for name in ("extracted", "expect")),
    *(f"docs/validation/render/{p}{n}.png" for p in ("", "c100-", "c130-") for n in ("canvas", "preview")),
}


def git(*args):
    return subprocess.check_output(["git", "-c", "core.autocrlf=false", *args], cwd=ROOT)


def pinned(folder, name):
    raw = (folder / name).read_bytes()
    if sha256(raw).hexdigest() != PIN[name]:
        raise ValueError(f"{name} SHA-256 不符，已停止打包")
    return ZipFile(BytesIO(raw))


def package(deps: Path, dest: Path) -> Path:
    commit = git("rev-parse", "HEAD").decode("ascii").strip()
    # Source bytes come only from Git. Local snapshots and untracked assets stay out.
    entries = git("archive", "--format=zip", commit, "src/dfm_agent", "config", *sorted(FIXED))
    with ZipFile(BytesIO(entries)) as source:
        files = {p: source.read(p) for p in source.namelist()
                 if p in FIXED or (p.startswith("src/dfm_agent/") and p.endswith(".py"))
                 or (p.startswith("src/dfm_agent/_bundled/") and p.endswith((".yaml", ".json", ".html")))
                 or (p.startswith("config/") and p.endswith(".yaml"))}
    required = FIXED | {"src/dfm_agent/__main__.py", "src/dfm_agent/mcp_server.py", "config/jlc_default.yaml"}
    if missing := required - files.keys():
        raise ValueError(f"提交中缺少必要文件 {sorted(missing)}")
    cmd = files["Start-DFM-Guard.cmd"]
    files["Start-DFM-Guard.cmd"] = cmd.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
    files["README.md"] = files["docs/WORKBENCH-WINDOWS.md"]
    with pinned(deps, PYTHON) as runtime:
        files.update({"runtime/" + p: runtime.read(p) for p in runtime.namelist() if not p.endswith("/")})
    # In isolated mode the embedded runtime ignores PYTHONPATH. Supply both
    # locations explicitly for the app and its separate '-m dfm_agent' processes.
    files["runtime/python314._pth"] = b"python314.zip\r\n.\r\n..\\src\r\n..\\scripts\r\n"
    with pinned(deps, YAML) as wheel:
        # Use the pure Python fallback only. The cp312 extension must not be loaded.
        files.update({"src/" + p: wheel.read(p) for p in wheel.namelist()
                      if p.startswith("yaml/") and p.endswith(".py")})
        files["src/yaml/LICENSE"] = wheel.read("pyyaml-6.0.5.dist-info/licenses/LICENSE")
    manifest = dict(kind="dfm-guard-windows-public-workbench", commit=commit,
                    dependencies=PIN, runtime="CPython 3.14.11 embeddable, customized python314._pth",
                    yaml="PyYAML 6.0.5, pure Python files only",
                    sha256={p: sha256(b).hexdigest() for p, b in sorted(files.items())})
    files["WORKBENCH.json"] = (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode()
    name = f"DFM-Guard-{commit[:7]}-Win64"
    dest.mkdir(parents=True, exist_ok=True)
    target = dest / f"{name}.zip"
    output = BytesIO()
    with ZipFile(output, "w") as archive:
        for path, payload in sorted(files.items()):
            info = ZipInfo(f"{name}/{path}", date_time=(2026, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            archive.writestr(info, payload, compress_type=ZIP_DEFLATED, compresslevel=9)
    blob = output.getvalue()
    checksum = sha256(blob).hexdigest()
    sidecar = target.with_suffix(".zip.sha256")
    if target.exists() or sidecar.exists():
        raise FileExistsError("目标文件已存在，请指定新目录")
    with target.open("xb") as f:
        f.write(blob)
    with sidecar.open("x", encoding="ascii", newline="\n") as f:
        f.write(f"{checksum}  {target.name}\n")
    return target


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--deps", type=Path, required=True, help="包含固定版本 CPython ZIP 和 PyYAML wheel 的目录")
    parser.add_argument("--out", type=Path, required=True, help="输出目录，已有同名文件时停止")
    opts = parser.parse_args()
    print(package(opts.deps, opts.out))
