"""Recreate JIMI's offline ARM64 speech.cpp sources from pinned codeload archives."""
import argparse
import gzip
import hashlib
import io
from pathlib import Path, PurePosixPath
import tarfile


VENDOR = (Path(__file__).resolve().parents[1] / "extensions/jimi-update-native/src/flutter/"
          "jimi_update_native/android/src/main/cpp/qwen")
ARCHIVES = [
    ("speech", "nyosegawa/speech.cpp", "d4b53e6091d28e0f127e718aec06eaa433f407dd", "8ee08b55a573b350506ad07832dec80332e7de4997209934956c4512771b04fe"),
    ("ggml", "nyosegawa/ggml", "2e0321200c448d94b3528ff69e432125967a8430", "a3f6c98374cc0a2ccb006998fb07e1ad905d955f860c7355d897c43fc0e1ee14"),
    ("Vulkan-Headers", "KhronosGroup/Vulkan-Headers", "b5c8f996196ba4aa6d8f97e52b5d3b6e70f7e4e2", "7937d8ec21785736436d9ff52564db7d55992070b5ac98324472cce6e425a7ba"),
    ("SPIRV-Headers", "KhronosGroup/SPIRV-Headers", "04f10f650d514df88b76d25e83db360142c7b174", "1b220e3eec1714f0451b0e3652979bd280edf10893f617837b88e6359a804ded"),
]
THIRD_PARTY = VENDOR.parents[1] / "assets" / "third_party"


def write_khronos_notices(bundle):
    """Copy the exact upstream notices into assets distributed with the JNI library."""
    notices = {
        "qwen-vulkan-headers.txt": (
            "Vulkan-Headers",
            "Copyright 2014-2026 The Khronos Group Inc.\nCopyright 2015-2026 The Khronos Group Inc.\n"
            "Copyright 2021-2026 The Khronos Group Inc.\nCopyright 2015-2023 LunarG, Inc.\n"
            "Copyright 2015-2023 Valve Corporation",
            ("LICENSE.md", "LICENSES/Apache-2.0.txt", "LICENSES/MIT.txt"),
        ),
        "qwen-spirv-headers.txt": (
            "SPIRV-Headers", "Copyright: 2014-2024 The Khronos Group Inc.\nLicense: MIT",
            ("LICENSE",),
        ),
    }
    THIRD_PARTY.mkdir(parents=True, exist_ok=True)
    with tarfile.open(bundle) as archive:
        for filename, (repo, copyright_notice, licenses) in notices.items():
            revision = next(sha for key, _, sha, _ in ARCHIVES if key == repo)
            sections = [f"{repo}\nhttps://github.com/KhronosGroup/{repo}/tree/{revision}\n{copyright_notice}\n".encode()]
            for name in licenses:
                sections.extend([name.encode() + b"\n", archive.extractfile(f"{repo}/{name}").read()])
            (THIRD_PARTY / filename).write_bytes(b"\n".join(sections))


def needed(repo, path):
    if path.name.startswith("LICENSE") or path.parts[0] == "LICENSES":
        return True
    if repo == "Vulkan-Headers":
        return path.parts[0] == "include" and path.suffix in (".h", ".hpp")
    if repo == "SPIRV-Headers":
        return str(path) == "include/spirv/unified1/spirv.hpp"
    if repo == "speech":
        return path.parts[0] in ("include", "src") and (path.suffix == ".h" or path.parts[1] in (
            "api", "common") or str(path).startswith("src/families/qwen3-tts/") or path.name == "qwen3-tts-engine.cpp")
    return (path.parts[0] in ("include", "cmake") or path.name == "CMakeLists.txt" or
            (path.parts[0] == "src" and (len(path.parts) == 2 or path.parts[1] in ("ggml-cpu", "ggml-vulkan"))))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archives", type=Path, help="folder with speech, ggml, Vulkan-Headers and SPIRV-Headers .tar.gz archives")
    args = parser.parse_args()
    target = VENDOR / "sources.tar.gz"
    with target.with_suffix(".tmp").open("wb") as out, gzip.GzipFile(filename="", fileobj=out, mode="wb", mtime=0) as gz:
        with tarfile.open(fileobj=gz, mode="w|", format=tarfile.GNU_FORMAT) as archive:
            for repo, upstream_repo, commit, digest in ARCHIVES:
                source = args.archives / (repo + ".tar.gz")
                if hashlib.sha256(source.read_bytes()).hexdigest() != digest:
                    raise ValueError(f"Wrong {repo} archive. Use https://codeload.github.com/{upstream_repo}/tar.gz/{commit}")
                with tarfile.open(source) as upstream:
                    for member in sorted(upstream, key=lambda m: m.name):
                        path = PurePosixPath(*PurePosixPath(member.name).parts[1:])
                        if not member.isfile() or not path.parts or not needed(repo, path):
                            continue
                        info = tarfile.TarInfo(repo + "/" + str(path))
                        info.size = member.size
                        stream = upstream.extractfile(member)
                        if repo == "ggml" and str(path) == "src/ggml-vulkan/ggml-vulkan-buffers.cpp":
                            # Bionic exposes aligned_alloc only from API 28.
                            # posix_memalign uses the same free() and supports
                            # the app's existing Android 24 minimum.
                            data = stream.read()
                            original = b"    return std::aligned_alloc(align, size);"
                            if data.count(original) != 1:
                                raise ValueError("Review the Android Vulkan allocator for this ggml revision")
                            data = data.replace(original, b"    void * ptr = nullptr;\n"
                                                b"    return posix_memalign(&ptr, align, size) == 0 ? ptr : nullptr;")
                            stream = io.BytesIO(data)
                            info.size = len(data)
                        elif repo == "ggml" and str(path) == "src/ggml-vulkan/ggml-vulkan.cpp":
                            # Android 24 exports the Vulkan 1.0 entry points.
                            # Load this 1.1 entry through the existing instance
                            # dispatcher after the driver's Vulkan 1.2 check.
                            data = stream.read()
                            call = b"vkGetPhysicalDeviceFeatures2("
                            if data.count(call) != 3:
                                raise ValueError("Review Android Vulkan instance dispatch for this ggml revision")
                            data = data.replace(call, b"ggml_vk_default_dispatcher()." + call)
                            stream = io.BytesIO(data)
                            info.size = len(data)
                        archive.addfile(info, stream)
    target.with_suffix(".tmp").replace(target)
    write_khronos_notices(target)


if __name__ == "__main__":
    main()
