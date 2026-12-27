"""Stage the pinned Animeko source for the Windows JIMI companion."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile


HERE = Path(__file__).resolve().parent
PINNED_COMMIT = "0aec07af6b4e04ff2a500170ea93368a7ee7ac25"
BRIDGE_VERSION = "JIMI-ANIMEKO-WINDOWS-1"
BRIDGE_MARKER = "jimi-animeko-bridge.txt"
DESKTOP_SOURCE = Path("app/desktop/src/main/kotlin")
WINDOW_TITLE = "Animeko - JIMI"
MUTEX = "JimiAnimekoCompanionV1"


def _read(path):
    return path.read_text(encoding="utf-8")


def _write(path, contents):
    path.write_text(contents, encoding="utf-8", newline="\n")


def _replace(source, original, replacement):
    if source.count(original) != 1:
        raise ValueError("Animeko 源码与固定版本不符：" + original.strip()[:90])
    return source.replace(original, replacement)


def apply_bridge(work):
    desktop = work / DESKTOP_SOURCE
    entry = desktop / "AniDesktop.kt"
    source = _read(entry)
    source = _replace(source, "import kotlinx.coroutines.async\n",
                      "import kotlinx.coroutines.async\nimport kotlinx.coroutines.delay\n")
    source = _replace(source, 'if (AniBuildConfigDesktop.isDebug) "Ani-debug" else "Ani"',
                      '"JimiAnimeko"')
    source = _replace(source, '                title = "Ani",',
                      f'                title = "{WINDOW_TITLE}",')
    source = _replace(source, '                DisposableEffect(Unit) {', """                LaunchedEffect(navigator, trayState) {
                    navigator.awaitBackStack()
                    while (true) {
                        val selection = withContext(Dispatchers.IO) { JimiDesktopEpisodeBridge.take() }
                        if (selection != null) {
                            trayState.restoreWindow()
                            window.extendedState = window.extendedState and Frame.ICONIFIED.inv()
                            window.toFront()
                            window.requestFocus()
                            val episodeId = selection.episodeId
                            if (episodeId == null) {
                                navigator.navigateSubjectDetails(selection.subjectId, null)
                            } else {
                                navigator.navigateEpisodeDetails(selection.subjectId, episodeId)
                            }
                        }
                        delay(400)
                    }
                }

                DisposableEffect(Unit) {""")
    _write(entry, source)

    singleton = desktop / "SingleInstanceChcker.kt"
    source = _replace(_read(singleton), 'private const val WINDOW_NAME = "Ani"',
                      f'private const val WINDOW_NAME = "{WINDOW_TITLE}"')
    source = _replace(source, '"AniAppSingleInstanceMutex"', f'"{MUTEX}"')
    _write(singleton, source)
    shutil.copyfile(HERE / "JimiDesktopEpisodeBridge.kt", desktop / "JimiDesktopEpisodeBridge.kt")

    # The companion is shipped by JIMI. The standalone updater would replace
    # the Windows executable and erase its handoff support.
    installer = work / "app/shared/src/desktopMain/kotlin/tools/update/DesktopUpdateInstaller.kt"
    source = _read(installer)
    before, windows = source.split("object WindowsUpdateInstaller : DesktopUpdateInstaller {", 1)
    method = "    override fun install(file: SystemPath, context: ContextMP): InstallationResult {"
    last = "    override fun deleteOldUpdater() {"
    if windows.count(method) != 1 or windows.count(last) != 1:
        raise ValueError("Animeko Windows 更新入口与固定版本不符")
    start, end = windows.index(method), windows.index(last)
    if end <= start:
        raise ValueError("Animeko Windows 更新入口顺序与固定版本不符")
    windows = windows[:start] + """    override fun install(file: SystemPath, context: ContextMP): InstallationResult =
        InstallationResult.Failed(
            InstallationFailureReason.UNSUPPORTED_FILE_STRUCTURE,
            "请使用 JIMI Windows 安装包更新 Animeko",
        )

""" + windows[end:]
    _write(installer, before + "object WindowsUpdateInstaller : DesktopUpdateInstaller {" + windows)


def prepare(upstream, work):
    if upstream == work or upstream.is_relative_to(work) or work.is_relative_to(upstream):
        raise ValueError("Windows 构建目录必须与上游检出目录分开")
    if work.exists():
        raise FileExistsError("请选择新的临时构建目录")
    observed = subprocess.check_output(["git", "-C", str(upstream), "rev-parse", "HEAD"],
                                       text=True).strip()
    if observed != PINNED_COMMIT:
        raise ValueError("Windows 适配使用固定的 Animeko 6.4.1 提交：" + PINNED_COMMIT)
    # The archive contains committed source only. It does not include the
    # developer's Gradle data, local credentials, or uncommitted changes.
    work.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="animeko-desktop-source-", dir=work.parent) as temp:
        source = Path(temp) / "source.tar"
        subprocess.run(["git", "-C", str(upstream), "archive", "--format=tar",
                        "--output", str(source), PINNED_COMMIT], check=True)
        work.mkdir()
        with tarfile.open(source) as archive:
            archive.extractall(work, filter="data")
    apply_bridge(work)


def build(work, output, jdk, gradle_args):
    if os.name != "nt":
        raise ValueError("Animeko Windows 应用镜像需要在 Windows 上生成")
    if output.exists() or work.is_relative_to(output) or output.is_relative_to(work):
        raise ValueError("请选择新的输出目录，且该目录需独立于源码构建目录")
    binary = jdk / "bin" / "java.exe"
    if not binary.is_file() or not (jdk / "jmods" / "jcef.jmod").is_file():
        raise ValueError("需要带 JCEF 模块的 Windows JetBrains Runtime SDK 21")
    env = dict(os.environ, JAVA_HOME=str(jdk), ANI_COMPOSE_JAVA_HOME=str(jdk))
    env["PATH"] = str(binary.parent) + os.pathsep + env.get("PATH", "")
    subprocess.run([str(work / "gradlew.bat"), ":app:desktop:createReleaseDistributable", *gradle_args],
                   cwd=work, env=env, check=True)
    image = work / "app/desktop/build/compose/binaries/main-release/app/Ani"
    if not ((image / "Ani.exe").is_file() and (image / "runtime").is_dir() and (image / "app").is_dir()):
        raise ValueError("未找到完整的 Animeko Windows 应用镜像")
    shutil.copytree(image, output)
    shutil.copyfile(work / "LICENSE.txt", output / "LICENSE-Animeko.txt")
    _write(output / BRIDGE_MARKER, BRIDGE_VERSION + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--upstream", type=Path, required=True)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--output", type=Path, help="创建可放在 JIMI 程序旁的 Animeko 应用镜像")
    parser.add_argument("--jdk", type=Path, help="具备 JCEF 模块的 Windows JetBrains SDK 21")
    parser.add_argument("--gradle-arg", action="append", default=[])
    options = parser.parse_args()
    if bool(options.output) != bool(options.jdk):
        parser.error("--output 和 --jdk 必须一起使用")
    work = options.work.resolve()
    if options.output:
        jdk = options.jdk.resolve(strict=True)
        if not (jdk / "jmods" / "jcef.jmod").is_file():
            parser.error("需要带 JCEF 模块的 Windows JetBrains Runtime SDK 21")
    prepare(options.upstream.resolve(strict=True), work)
    if options.output:
        build(work, options.output.resolve(), jdk, options.gradle_arg)


if __name__ == "__main__":
    main()
