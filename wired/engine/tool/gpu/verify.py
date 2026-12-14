"""Run the exact Android shader sources on a Linux headless Mesa GLES context."""
import ctypes.util
import os
from pathlib import Path
import re
import subprocess
import tempfile

here = Path(__file__).resolve().parent
kotlin = (here.parents[1] / 'example/android/app/src/main/kotlin/dev/example'
          / 'engine_acceptance/WiredGpu.kt')


def includes():
    """Prefer system headers. Fall back to the NDK for EGL/GLES declarations."""
    if (Path('/usr/include/EGL/egl.h').is_file() and
            Path('/usr/include/GLES3/gl3.h').is_file()):
        return []
    sdk = os.environ.get('ANDROID_HOME') or os.environ.get('ANDROID_SDK_ROOT')
    ndk = os.environ.get('ANDROID_NDK_HOME')
    roots = [Path(ndk)] if ndk else []
    if sdk:
        roots.extend(sorted((Path(sdk) / 'ndk').glob('*'), reverse=True))
    for root in roots:
        for headers in root.glob('toolchains/llvm/prebuilt/linux-*/sysroot/usr/include'):
            if (headers / 'GLES3/gl3.h').is_file() and (headers / 'EGL/egl.h').is_file():
                return ['-idirafter', str(headers)]
    raise SystemExit('Set ANDROID_NDK_HOME or install Linux EGL and GLES3 headers.')


def main():
    shaders = dict(re.findall(r'private const val (VERTEX|PIXEL) = """(.*?)"""',
                              kotlin.read_text(encoding='utf-8'), re.S))
    if set(shaders) != {'VERTEX', 'PIXEL'}:
        raise SystemExit('Missing shader source in WiredGpu.kt')
    egl = ctypes.util.find_library('EGL')
    gl = ctypes.util.find_library('GLESv2') or ctypes.util.find_library('GL')
    if not egl or not gl:
        raise SystemExit('Install Mesa EGL and GLES/GL libraries before running.')
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        (folder / 'shader.h').write_text(''.join(
            f'const char *{key} = R"shader({value})shader";\n'
            for key, value in shaders.items()), encoding='utf-8')
        exe = folder / 'smoke'
        subprocess.run([os.environ.get('CXX', 'c++'), '-std=c++17', '-Wall',
                        '-DEGL_NO_PLATFORM_SPECIFIC_TYPES', *includes(),
                        '-I', tmp, str(here / 'smoke.cpp'), '-o', str(exe),
                        '-l:' + gl, '-l:' + egl], check=True)
        subprocess.run([str(exe)], check=True, cwd=tmp, env={
            **os.environ, 'EGL_PLATFORM': 'surfaceless', 'LIBGL_ALWAYS_SOFTWARE': 'true',
        })


if __name__ == '__main__':
    main()
