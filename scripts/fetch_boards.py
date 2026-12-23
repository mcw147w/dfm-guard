"""核对 Lens、ECO Pilot 和 eprj3diff 固定样本。按需下载用 --fetch-authorized PATH，见 third_party/README.md。"""

if __package__:
    from .third_party_samples import BOARDS, main
else:
    from third_party_samples import BOARDS, main


if __name__ == "__main__":
    raise SystemExit(main(BOARDS))
