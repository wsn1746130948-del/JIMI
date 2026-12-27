"""Regenerate the bundled Android Vulkan compute kernels when upgrading ggml.

Ordinary APK builds read the result offline. For a backend update, first run
vendor_qwen_speech.py, then run this helper with a host C++17 compiler and
the glslc from Android NDK 28.2.13676358. Optional GPU-specific shader
extensions are left disabled in both the generator and the backend.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import gzip
import io
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile

from vendor_qwen_speech import VENDOR


def write_bundle(generated, target):
    header = generated / "ggml-vulkan-shaders.hpp"
    sources = sorted(generated.glob("*.comp.cpp"))
    if not sources or not header.is_file():
        raise ValueError("No generated Vulkan shader sources")
    manifest = ("set(JIMI_QWEN_SHADER_SOURCES\n" + "".join(
        f'    "${{CMAKE_CURRENT_LIST_DIR}}/{source.name}"\n' for source in sources) + ")\n")
    temporary = target.with_suffix(".tmp")
    try:
        with temporary.open("wb") as output, gzip.GzipFile(filename="", fileobj=output, mode="wb", mtime=0) as gz:
            with tarfile.open(fileobj=gz, mode="w|", format=tarfile.GNU_FORMAT) as archive:
                for name, data in [("sources.cmake", manifest.encode())] + [
                        (path.name, None) for path in [header, *sources]]:
                    # The host generator uses native line endings. Normalize
                    # these to keep the Android inputs independent of the host.
                    if data is None:
                        data = (generated / name).read_bytes().replace(b"\r\n", b"\n")
                    info = tarfile.TarInfo(name)
                    info.size = len(data)
                    archive.addfile(info, io.BytesIO(data))
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cxx", nargs="+", required=True, help="e.g. clang++, cl, or zig c++")
    parser.add_argument("--glslc", required=True, type=Path)
    parser.add_argument("--work", required=True, type=Path, help="parent for temporary host/build files")
    args = parser.parse_args()
    glslc = str(args.glslc.resolve(strict=True))
    version = subprocess.check_output([glslc, "--version"], text=True)
    if "shaderc v2022.3 ndk-r27-beta1" not in version:
        raise ValueError("Use the pinned glslc from Android NDK 28.2.13676358")
    # Upstream joins argv into a CreateProcess command line on Windows.
    # Quote the executable separately for SDK locations under Program Files.
    host_glslc = f'"{glslc}"' if sys.platform == "win32" else glslc
    args.work.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=args.work) as folder:
        root = Path(folder).resolve()
        generated = root / "generated"
        generated.mkdir()
        with tarfile.open(VENDOR / "sources.tar.gz") as archive:
            for member in archive:
                if member.name.startswith("ggml/src/ggml-vulkan/vulkan-shaders/"):
                    archive.extract(member, root, filter="data")
        source = root / "ggml/src/ggml-vulkan/vulkan-shaders"
        generator = root / ("gen.exe" if sys.platform == "win32" else "gen")
        cpp = str(source / "vulkan-shaders-gen.cpp")
        if Path(args.cxx[0]).stem.lower() == "cl":
            flags = ["/nologo", "/std:c++17", "/EHsc", "/O2", cpp, "/Fe:" + str(generator)]
        else:
            flags = ["-std=c++17", "-pthread", "-O1", cpp, "-o", str(generator)]
        subprocess.run([*args.cxx, *flags], cwd=root, check=True)
        cmd = [str(generator), "--output-dir", str(root / "spv"),
               "--target-hpp", str(generated / "ggml-vulkan-shaders.hpp")]
        subprocess.run(cmd, check=True)

        def generate(shader):
            subprocess.run([*cmd, "--glslc", host_glslc, "--source", str(shader),
                            "--target-cpp", str(generated / (shader.name + ".cpp"))], check=True)

        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(generate, sorted(source.glob("*.comp"))))
        write_bundle(generated, VENDOR / "vulkan-shaders.tar.gz")


if __name__ == "__main__":
    main()
