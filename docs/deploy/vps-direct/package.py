"""Build the standalone vault-aware kit using only the existing offline Caddy release."""
import argparse
import hashlib
import os
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

SOURCE = Path(__file__).resolve().parent
ROOT = SOURCE.parents[2]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", type=Path, default=ROOT / "build/vps-direct-kit")
    parser.add_argument("--output", type=Path, default=ROOT / "dist/JIMI-VPS-Direct-SecureGroups.zip")
    args = parser.parse_args()
    existing = ("caddy.exe", "LICENSE-Caddy.txt", "Enable-JimiHttps.ps1", "Caddyfile")
    updated = ("Enable-VaultHttps.ps1", "Start-VaultServer.ps1", "启用加密群直连.cmd", "启动服务端.cmd",
               "Caddyfile.secure-groups", "使用说明.txt")
    if hashlib.sha256((args.base / "caddy.exe").read_bytes()).hexdigest() != (
            "2622e239c79df700b0eb92cbd950d1edee365e155a7859f358f0e55f002df591"):
        raise SystemExit("Unexpected Caddy binary; expected original Windows amd64 2.11.9.")
    out = args.output.with_suffix(".tmp")
    try:
        with ZipFile(out, "w", compression=ZIP_DEFLATED, compresslevel=6) as archive:
            for directory, names in ((args.base, existing), (SOURCE, updated)):
                for name in names:
                    path = directory / name
                    if path.suffix in {".ps1", ".cmd", ".txt"} and name != "LICENSE-Caddy.txt":
                        text = path.read_text(encoding="utf-8-sig").replace("\r\n", "\n").replace("\n", "\r\n")
                        archive.writestr(name, text.encode("utf-8-sig" if path.suffix != ".cmd" else "ascii"))
                    else:
                        archive.write(path, name)
        with ZipFile(out) as archive:
            if archive.testzip() or set(archive.namelist()) != set(existing + updated):
                raise ValueError("Kit failed integrity check")
        os.replace(out, args.output)
        print(args.output)
    finally:
        out.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
