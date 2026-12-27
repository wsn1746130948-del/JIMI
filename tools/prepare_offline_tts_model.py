"""Prepare the immutable Android Qwen TTS assets on the build machine."""
import argparse
from contextlib import ExitStack
import hashlib
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import urlopen
from zipfile import Path as ZipPath


ROOT = Path(__file__).resolve().parents[1]
ASSETS = (ROOT / "extensions/jimi-update-native/src/flutter/jimi_update_native"
          / "android/src/main/assets/models/qwen3-tts")
NAME = "Qwen3-TTS-12Hz-0.6B-CustomVoice-Q4_K.gguf"
REVISION = "fd9df9364613a92a86b4137074bc281204823033"
URL = f"https://huggingface.co/sakasegawa/Qwen3-TTS-12Hz-0.6B-CustomVoice-GGUF/resolve/{REVISION}/{NAME}"
SHA256 = "67cbe04239d079d3e3649a054258b8cf1553a99a03cc5b38d57350c6905e4cbd"
# APK updates limit the uncompressed size of each ZIP member. Concatenating these
# assets in index order must reconstruct the exact published model.
PART_SIZES = (201326592, 201326592, 201326592, 156700928)


def verify_assets(assets: Path | ZipPath = ASSETS) -> None:
    """Hash either native assets or ZIP members from an APK without extracting them."""
    digest = hashlib.sha256()
    for index, size in enumerate(PART_SIZES):
        path = assets / f"voice-q4.gguf.{index}"
        with path.open("rb") as part:
            remaining = size
            while remaining:
                block = part.read(min(1024 * 1024, remaining))
                if not block:
                    raise ValueError(f"Incomplete model part: {path}")
                digest.update(block)
                remaining -= len(block)
            if part.read(1):
                raise ValueError(f"Incorrect model part size: {path}")
    if digest.hexdigest() != SHA256:
        raise ValueError("Packaged Qwen3-TTS assets do not match the pinned model")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--source", type=Path, help="Use a complete local GGUF instead of downloading.")
    mode.add_argument("--verify", action="store_true", help="Verify the installed parts without downloading.")
    args = parser.parse_args()
    if args.verify:
        verify_assets()
        print(f"Verified {sum(PART_SIZES):,} bundled model bytes in {ASSETS}")
        return
    build = ROOT / "build"
    build.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="qwen3-tts-", dir=build) as temp, ExitStack() as handles:
        source = handles.enter_context(args.source.open("rb") if args.source else urlopen(URL, timeout=90))
        digest = hashlib.sha256()
        parts = []
        for index, size in enumerate(PART_SIZES):
            path = Path(temp) / f"voice-q4.gguf.{index}"
            with path.open("wb") as output:
                remaining = size
                while remaining:
                    block = source.read(min(1024 * 1024, remaining))
                    if not block:
                        raise ValueError("Incomplete Qwen3-TTS model")
                    digest.update(block)
                    output.write(block)
                    remaining -= len(block)
            parts.append(path)
        if source.read(1) or digest.hexdigest() != SHA256:
            raise ValueError("Qwen3-TTS source does not match the pinned model")
        ASSETS.mkdir(exist_ok=True, parents=True)
        for path in parts:
            os.replace(path, ASSETS / path.name)
    print(f"Verified {sum(PART_SIZES):,} bytes and installed four assets in {ASSETS}")


if __name__ == "__main__":
    main()
