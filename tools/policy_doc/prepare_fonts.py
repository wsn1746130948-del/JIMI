"""Fetch and verify the redistributable CJK font for the Windows server build."""
import argparse
import hashlib
from pathlib import Path
import tempfile
from urllib.request import urlopen


ASSETS = Path(__file__).resolve().parents[2] / "build/server-word-assets/fonts"
REVISION = "62901af52a118c61579a81c84608c9f1118931a3"
BASE = f"https://raw.githubusercontent.com/aosp-mirror/platform_frameworks_base/{REVISION}/data/fonts/"
FILES = (
    ("DroidSansFallbackFull.ttf", "JimiPolicyCJK.ttf", 5398328, "8a2eb30f184a596b468057c163dfb119f6deb3d72811546e6093e1808d3dc707"),
    ("NOTICE", "DroidSans-NOTICE.txt", 10695, "38751245389e1e23f73e6f5384b5cbe7fa972cc4410c5adc9c04b082a0b9561a"),
    ("README.txt", "DroidSans-README.txt", 692, "c8b88077052fed912b3f724c0ed230c501cf4e18833af7ca44338d3cd0b093e2"),
)


def prepare_fonts(offline):
    ASSETS.mkdir(parents=True, exist_ok=True)
    for upstream, name, size, digest in FILES:
        dest = ASSETS / name
        if dest.is_file() and dest.stat().st_size == size:
            with dest.open("rb") as existing:
                if hashlib.file_digest(existing, "sha256").hexdigest() == digest:
                    continue
        if offline:
            raise ValueError(f"Missing or altered Word font asset {name}. Run python tools/policy_doc/prepare_fonts.py")
        with urlopen(BASE + upstream, timeout=60) as source:
            content = source.read(size + 1)
        if len(content) != size or hashlib.sha256(content).hexdigest() != digest:
            raise ValueError(f"Word font asset did not match its pinned hash: {upstream}")
        with tempfile.TemporaryDirectory(dir=ASSETS) as work:
            temporary = Path(work) / name
            temporary.write_bytes(content)
            temporary.replace(dest)
    return [ASSETS / name for _, name, _, _ in FILES]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--offline", action="store_true", help="Verify the build inputs without downloading.")
    for path in prepare_fonts(parser.parse_args().offline):
        print(path)
