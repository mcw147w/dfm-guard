"""只读核对第三方来源。按需取回仅写入全新的本地缓存，不合并到样本树。"""
import argparse
import csv
import hashlib
import http.client
import re
import sys
import tempfile
import urllib.request
from pathlib import Path, PurePosixPath
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "third_party"
BOARDS = ("aidileide", "7vLLL", "whycantiusemyname")
DOCTOR = ("eprj3-doctor",)


def read_index():
    rows = {}
    with (BASE / "SOURCES.tsv").open(encoding="utf-8", newline="") as stream:
        reader = csv.reader(stream, delimiter="\t")
        next(reader)
        for local, source, blob, sha256 in reader:
            # Only repository-relative paths and immutable revisions are accepted.
            if (not re.fullmatch(r"[\w./-]+", local) or local.startswith("/")
                    or any(part in ("", ".", "..") for part in local.split("/"))
                    or local.casefold() in rows
                    or not re.fullmatch(r"[\w.-]+/[\w.-]+/[0-9a-f]{40}/[\w./-]+", source)
                    or any(part in ("", ".", "..") for part in source.split("/"))
                    or not re.fullmatch("[0-9a-f]{40}", blob)
                    or not re.fullmatch("[0-9a-f]{64}", sha256)):
                raise ValueError(f"Invalid source row: {local!r}")
            rows[local.casefold()] = (local, source, blob, sha256)
    if len(rows) != 185:
        raise ValueError("来源清单条数变动，请复核固定版本与适用范围")
    return list(rows.values())


def matches(data, blob, sha256):
    return (hashlib.sha256(data).hexdigest() == sha256
            and hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest() == blob)


def verify(rows):
    failed = []
    for local, _, blob, sha256 in rows:
        path = BASE / local
        if path.is_file():
            data = path.read_bytes()
            # Windows git checkout may have converted LF to CRLF.
            if matches(data, blob, sha256) or matches(data.replace(b"\r\n", b"\n"), blob, sha256):
                continue
        failed.append(local)
    if failed:
        raise ValueError("缺失或与上游不符，保留原状：\n" + "\n".join(failed))
    print(f"OK {len(rows)} 文件与固定上游一致（只核内容，授权范围见 third_party/README.md）")


def verify_inventory(rows):
    expected = {local for local, *_ in rows}
    for path in BASE.rglob("*"):
        if path.suffix.lower() in {".eprj3", ".epcb2", ".esch2", ".epan2", ".ecfg", ".evar", ".epro2"}:
            if path.relative_to(BASE).as_posix() not in expected:
                raise ValueError(f"发现未登记的工程文件：{path}")
    bundle = BASE / "eext-jlc-order-dfm-checker"
    listing = (bundle / "SHA256SUMS").read_text(encoding="utf-8").splitlines()
    entries = dict(line.split("  ", 1)[::-1] for line in listing)
    if len(entries) != 7 or "dfm-ext.js" not in entries:
        raise ValueError("请核对官方 JS 包及六份许可通知清单")
    for name, digest in entries.items():
        data = (bundle / name).read_bytes().replace(b"\r\n", b"\n")
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError(f"官方 JS 包或通知不符：{name}")
    print("OK 已登记全部本地工程，官方 JS 包及六份许可通知校验通过")


def fetch(rows, prefix):
    prefix = prefix.rstrip("/")
    selected = [row for row in rows if row[0] == prefix or row[0].startswith(prefix + "/")]
    if not selected:
        raise ValueError("请指定清单中相对于 third_party/ 的项目目录或单个文件")
    group = prefix.split("/")[0]
    notices = [row for row in rows if row[0].startswith(group + "/LICENSE")]
    out = ROOT / "out"
    out.mkdir(exist_ok=True)
    if out.resolve() != out:
        raise ValueError("缓存目录不能重定向")
    dest = Path(tempfile.mkdtemp(prefix="samples-", dir=out))
    print(f"本次缓存 {dest}（仅以最终 OK 为准，不自动回填）")
    for local, source, blob, sha256 in dict.fromkeys(notices + selected):
        url = "https://raw.githubusercontent.com/" + quote(source)
        with urllib.request.urlopen(url, timeout=60) as response:
            data = response.read()
        if not matches(data, blob, sha256):
            raise ValueError(f"下载内容校验失败：{local}")
        path = dest / local
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as stream:
            stream.write(data)
    print(f"OK 仅供已有相应使用权的本地复核，未变更 third_party/：{dest}")
    return dest


def main(groups=None):
    parser = argparse.ArgumentParser(description=__doc__)
    if groups:
        parser.add_argument("--fetch-authorized", metavar="PATH",
                            help="仅在已获相应使用权时按清单路径下载到 out/ 新目录。默认离线核验")
    args = parser.parse_args()
    try:
        rows = read_index()
        if groups:
            rows = [row for row in rows if PurePosixPath(row[0]).parts[0] in groups]
            if args.fetch_authorized:
                fetch(rows, args.fetch_authorized)
                return 0
        verify(rows)
        if not groups:
            verify_inventory(rows)
    except (OSError, ValueError, csv.Error, http.client.HTTPException) as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
