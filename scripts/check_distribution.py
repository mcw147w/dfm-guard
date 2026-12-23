"""逐项核对本地 wheel、sdist 或 .eext 的成员范围和根许可。只读，不解包。"""
import argparse
from pathlib import Path
import stat
import tarfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
EXT = ROOT / "extensions/lceda-dfm-guard"
CASES = {f"dfm_agent/_bundled/cases/{case}/extracted.json"
         for case in ("case1_clearance", "case2_mask", "case3_baseline")}


def expected_source(name):
    """Python 发行物仅允许包源码、指定的内置资源及打包元数据。"""
    if name.startswith("dfm_agent/"):
        rel = Path(name)
        if (rel.suffix == ".py" or name in CASES or name == "dfm_agent/_bundled/panel.html"
                or name == "dfm_agent/_bundled/data/jlc_spec_2026.json"
                or (rel.parent.as_posix() == "dfm_agent/_bundled/config" and rel.suffix == ".yaml")):
            return ROOT / "src" / rel
    raise ValueError(f"未列入发行范围：{name}")


def check(path):
    license_path = ROOT / "LICENSE"
    license_seen = False
    seen = set()

    def member(name, read, source):
        nonlocal license_seen
        if name in seen or "\\" in name or any(p in ("", ".", "..") for p in name.split("/")):
            raise ValueError(f"发行物成员重复或路径异常：{name}")
        seen.add(name)
        if source is not None:
            if not source.is_file() or read() != source.read_bytes():
                raise ValueError(f"发行物与本地来源不一致：{name}")
            if source == license_path:
                license_seen = True

    if path.suffix == ".eext":
        entries = {"LICENSE", "extension.json", "dist/index.js", "iframe/panel.html", "images/logo.png"}
    elif path.suffix == ".whl":
        entries = None
        dist_info = path.name.split("-")
        if len(dist_info) < 5 or dist_info[0] != "dfm_agent":
            raise ValueError(f"无法确认 wheel 名称：{path.name}")
        prefix = f"{dist_info[0]}-{dist_info[1]}.dist-info/"
    elif path.name.endswith(".tar.gz"):
        prefix = path.name.removesuffix(".tar.gz") + "/"
        with tarfile.open(path, "r:gz") as archive:
            for item in archive:
                if item.isdir():
                    continue
                if not item.isfile() or not item.name.startswith(prefix):
                    raise ValueError(f"sdist 非常规成员：{item.name}")
                name = item.name.removeprefix(prefix)
                if (name in {"PKG-INFO", "setup.cfg"} or name.startswith("src/dfm_agent.egg-info/")
                        and Path(name).name in {"PKG-INFO", "SOURCES.txt", "dependency_links.txt",
                                                "entry_points.txt", "requires.txt", "top_level.txt"}):
                    source = None
                elif name in {"LICENSE", "pyproject.toml", "README.md"} or (
                        name.startswith("tests/") and name.endswith(".py")):
                    source = ROOT / name
                elif name.startswith("src/"):
                    source = expected_source(name[4:])
                else:
                    raise ValueError(f"未列入 sdist 范围：{name}")
                member(name, lambda: archive.extractfile(item).read(), source)
    else:
        raise ValueError(f"不支持该包类型，禁止将仓库快照视作已核验发行包：{path}")

    if path.suffix in {".eext", ".whl"}:
        with zipfile.ZipFile(path) as archive:
            for item in archive.infolist():
                name = item.filename
                if stat.S_ISLNK(item.external_attr >> 16):
                    raise ValueError(f"不允许链接：{name}")
                if entries is not None:
                    if name not in entries:
                        raise ValueError(f"未列入扩展范围：{name}")
                    source = license_path if name == "LICENSE" else EXT / name
                elif name == prefix + "licenses/LICENSE":
                    source = license_path
                elif name.startswith(prefix) and name[len(prefix):] in {
                        "METADATA", "WHEEL", "entry_points.txt", "top_level.txt", "RECORD"}:
                    source = None
                else:
                    source = expected_source(name)
                member(name, lambda: archive.read(item), source)
        if entries is not None and entries != seen:
            raise ValueError(f"扩展缺少文件：{sorted(entries - seen)}")
    if not license_seen:
        raise ValueError(f"{path.name} 缺少完整 LICENSE")
    if path.suffix != ".eext":
        missing = CASES - {name.removeprefix("src/") for name in seen}
        if missing:
            raise ValueError(f"缺少内置案例：{sorted(missing)}")
    print(f"OK {path.name} ({len(seen)} files, LICENSE identical)")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("packages", nargs="+", type=Path)
    for package in parser.parse_args().packages:
        try:
            check(package)
        except (OSError, ValueError, tarfile.TarError, zipfile.BadZipFile) as exc:
            parser.error(str(exc))
