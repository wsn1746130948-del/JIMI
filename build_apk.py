"""Build JIMI with exact exclusions, then validate it for update publishing.

python build_apk.py --version 0.5.7 --build-number 23
python build_apk.py --version 0.5.7 --build-number 23 --universal
python build_apk.py --check-only
ARM64 phone builds are the default; --universal keeps older-device support.
No APK is built in check-only mode. No signing keys are generated or changed.

离线语音转文字模型（约 25 MB）不提交到仓库：打包前必须按 CHAT_VOICE.md 把它复制到扩展的
assets/voice_models/。缺失时默认报错停下；确实要出“需要在线下载模型”的包时加
--allow-missing-voice-model 继续。

没有本地代理时用 --no-proxy；PyPI 直连不可用时配 --pip-index-url 指向国内镜像。
"""

from __future__ import annotations

import argparse
import fnmatch
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tomllib
from urllib.parse import urlsplit
import zipfile

from jimi_personalization_model import MODEL_ASSET_DIR, MODEL_FILES, verify_model
from jimi_local_questions import WEIGHTS as QUESTION_WEIGHTS, verify_weights
from jimi_update_protocol import MAX_FILE_SIZE, android_manifest_fingerprint, apk_inventory

# 维护入口见 docs/BUILD_TEST.md：先用 --check-only 检查，再在用户明确要求打包时传发布参数。
# 顶部帮助中的版本只是旧用法示例；真正版本来自命令行，不能把示例或 build/ 缓存当新发布值。
# 本脚本只准备 Flet 参数和检查产物，不安装 APK、不发布更新，也不修改源码里的 APP_VERSION。
# 此模块导入不会开始构建；main 只有显式传版本/构建号且未选 check-only 才调用 Flet。
ROOT = Path(__file__).resolve().parent
ANDROID_ARCHITECTURES = ("arm64-v8a", "armeabi-v7a", "x86_64")
DEFAULT_ARCHITECTURES = ("arm64-v8a",)
EXCLUDE_PATTERNS = (
    ".gitattributes",
    "*.md", "*.spec", "*before*", "jimitalk(refresh)*", "jimi_desktop_*.py", "*.log",
    "*.pem", "*.key", "*.jks", "*.keystore", ".env*",
    "*.db", "*.sqlite", "*.sqlite3", "secure-groups.sqlite3-*", "*_db.json", "*credentials*",
    "*token*.json", "*cache*.json", "*settings*.json", "*history*.json",
    "*profiles*.json", "*uids*.json", "*.apk", "*.aab", "*.exe", "plus_payment_code.*",
    # 打包机本地的语音模型下载目录：只作为 assets 的来源，绝不能进 app.zip（重复约 50 MB）。
    "sherpa-onnx-*",
)
# 此表供构建前检查源文件、构建后检查 assets/app.zip。它验证必需项，实际入包
# 范围还取决于 packaging_exclusions 和 pyproject.toml。新模块若在某个页面才
# 延迟导入，漏装时可能直到用户点击才暴露，因此也应列入检查。
REQUIRED_APP_FILES = (
    "jimitalk_phone.py", "jimi_liquid_ui.py", "jimi_millennium_ui.py",
    "jimi_modern_ui.py", "jimi_ui_picker.py", "jimi_update_boot.py",
    "jimi_update_client.py", "jimi_update_protocol.py",
    "jimi_functions_ui.py", "jimi_functions_client.py", "jimi_functions_protocol.py",
    "jimi_function_access.py", "jimi_function_effects.py", "jimi_ai_attachments.py",
    "jimi_feature_flags.py", "jimi_feature_flags_ui.py",
    "jimi_chat_composer.py", "jimi_chat_media.py",
    "jimi_secondary_page.py", "jimi_chat_open.py",
    "jimi_search_preferences_page.py", "jimi_personalization_page.py",
    "jimi_oxygen.py", "jimi_oxygen_feed.py", "jimi_oxygen_search.py",
    "jimi_feed_search.py", "jimi_feed_search_ui.py",
    "jimi_feed_timeline.py", "jimi_feed_timeline_ui.py",
    "jimi_chat_bubbles.py", "jimi_contact_requests.py",
    "jimi_personalization.py", "jimi_personalization_model.py", "jimi_personalization_sync.py",
    "jimi_personalization_apps.py",
    "jimi_reco_mobile.py",
    *(f"jimi_reco/{part}.py" for part in (
        "__init__", "android", "app_catalog", "bridge", "engine", "ideas", "learning",
        "native", "offers", "policy", "portrait", "profile", "ranking", "routines",
        "semantics", "storage", "topics",
    )),
    "jimi_interest_catalog.py", "jimi_local_portrait.py", "jimi_assistant_intents.py",
    "jimi_search_suggestions.py", "jimi_policy_pages.py", "jimi_assistant_voice_prefs.py",
    "jimi_assistant_speech.py", "jimi_local_questions.py",
    "jimi_oxygen_anime.py", "jimi_anime_card.py", "jimi_animeko.py", "jimi_animeko_web.py",
    "assets/oxygen_anime_seed.json",
    *(f"assets/{MODEL_ASSET_DIR}/{name}" for name in (*MODEL_FILES, "NOTICE.txt")),
    "jimi_floating_ball.py", "jimi_weather.py",
    "jimi_storage_cleanup.py", "jimi_storage_ui.py", "jimi_server_connection.py",
    "jimi_browser.py", "jimi_compose_ui.py", "jimi_ai.py", "jimi_plus_ui.py", "jimi_group_assistant_ui.py",
    "jimi_background_messages.py", "jimi_private_chat_ui.py", "jimi_secure_groups_ui.py", "jimi_ban_appeals_ui.py", "jimi_feedback_ui.py", "jimi_feedback_log.py",
    "jimi_update_trust.json", "pyproject.toml",
)
# 模型本体按 .gitignore 排除在仓库外；只有说明文件是受版本控制的。
VOICE_MODEL_DIR = Path("extensions/jimi-update-native/src/flutter/jimi_update_native/assets/voice_models")
VOICE_MODEL_FILES = ("model.int8.onnx", "tokens.txt")


def missing_voice_model(root: Path) -> list[str]:
    # 打包机本地必须已有模型；缺文件时客户端会静默退回在线下载，不能只靠运行期兜底。
    return [name for name in VOICE_MODEL_FILES if not (root / VOICE_MODEL_DIR / name).is_file()]


# serious_python_android 每次构建都会向 GitHub Releases 发带 ETag 的 GET，即使文件已缓存；
# 没有代理时这一步会超时。--offline-native 直接使用 ~/.flet 缓存并跳过这些下载任务。
OFFLINE_NATIVE_ENV = "JIMI_OFFLINE_NATIVE"
OFFLINE_NATIVE_INIT = (
    "// JIMI 离线打包开关：仅在 JIMI_OFFLINE_NATIVE=1 时生效。\n"
    "// 它跳过 serious_python_android 对 GitHub Releases 归档的 ETag 校验/下载，\n"
    "// 直接使用 ~/.flet/cache 里已缓存的 Python 发行包与 libdart_bridge。\n"
    "// 删除本文件或取消该环境变量即可恢复默认行为。\n"
    "gradle.taskGraph.whenReady { graph ->\n"
    "    if (System.getenv('" + OFFLINE_NATIVE_ENV + "') != '1') {\n"
    "        return\n"
    "    }\n"
    "    graph.allTasks.each { task ->\n"
    "        def name = task.name\n"
    "        if (name.startsWith('downloadDistArchive_') || name.startsWith('downloadDartBridge_')) {\n"
    "            task.enabled = false\n"
    "        }\n"
    "    }\n"
    "}\n"
)


def _pub_cache_root() -> Path:
    local = os.environ.get("LOCALAPPDATA")
    return ((Path(local) / "Pub" / "Cache" / "hosted" / "pub.dev") if local
            else Path.home() / ".pub-cache" / "hosted" / "pub.dev")


def _serious_python_version(root: Path) -> str | None:
    try:
        text = (root / "build" / "flutter" / "pubspec.lock").read_text(encoding="utf-8")
    except OSError:
        return None
    match = re.search(r"^  serious_python_android:\n(?:.*\n)*?    version: \"([^\"]+)\"", text, re.M)
    return match.group(1) if match else None


def native_offline_plan(root: Path) -> dict:
    """离线原生构建需要哪些已缓存的归档；返回缺失清单而不是猜测。"""
    # Android 运行时由锁定的 Flutter 插件选择。桌面解释器能运行构建脚本，
    # 并不说明目标 ABI 的 Python 归档已经缓存。先从锁文件定位插件，再读其版本表。
    cache = Path(os.environ.get("FLET_CACHE_DIR") or (Path.home() / ".flet" / "cache"))
    version = _serious_python_version(root)
    if version is None:
        return {"ok": False, "cache": cache,
                "missing": ["build/flutter/pubspec.lock 里没有 serious_python_android 版本"]}
    properties = _pub_cache_root() / f"serious_python_android-{version}" / "android" / "python_versions.properties"
    try:
        text = properties.read_text(encoding="utf-8")
    except OSError:
        return {"ok": False, "cache": cache, "missing": [f"缺少插件版本信息：{properties}"]}
    values = {}
    for line in text.splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip()
    python_version = values.get("default_python_version", "")
    full = values.get(f"{python_version}.full_version", "")
    bridge = values.get("dart_bridge_version", "")
    abis = [item for item in values.get(f"{python_version}.android_abis", "").split(",") if item]
    if not (python_version and full and bridge and abis):
        return {"ok": False, "cache": cache, "missing": [f"无法解析 {properties}"]}
    missing = []
    for abi in abis:
        archive = cache / "python-build" / f"v{full}" / f"python-android-dart-{full}-{abi}.tar.gz"
        bridge_file = cache / "dart-bridge" / f"v{bridge}" / f"libdart_bridge-android-{abi}-py{python_version}.so"
        for path in (archive, bridge_file):
            if not path.is_file():
                missing.append(str(path))
    return {"ok": not missing, "cache": cache, "missing": missing,
            "python": full, "bridge": bridge, "abis": abis, "plugin": version}


def install_offline_native_init() -> Path:
    # 幂等写入用户级 Gradle init 脚本；内容不变时不重写，避免每次构建都改动系统目录。
    target = Path.home() / ".gradle" / "init.d" / "jimi-offline-native.gradle"
    target.parent.mkdir(parents=True, exist_ok=True)
    if not target.is_file() or target.read_text(encoding="utf-8") != OFFLINE_NATIVE_INIT:
        target.write_text(OFFLINE_NATIVE_INIT, encoding="utf-8")
    return target


def packaging_exclusions(root: Path) -> list[str]:
    # 先合并项目排除项再展开根目录通配符，保留必需手机模块，并阻断私钥/账号库/构建产物打包。
    # root.iterdir 只处理顶层名称：新 docs/ 等目录须在 TOML 中显式排除，不能指望 *.md 递归匹配。
    # extensions 不进入 app.zip；其 Python/Flutter/Android 部分由 dev_packages 单独作为依赖安装。
    config = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    configured = config["tool"]["flet"]["app"].get("exclude", [])
    root_patterns = {name for name in configured if "/" not in name and any(c in name for c in "*?[")}
    excluded = set(configured) - root_patterns
    # CLI --exclude overrides the TOML list. Merge first and expand patterns
    # ourselves; serious_python compares each argument to a literal path.
    excluded.update({"extensions", "previews", "wired", "tools/animeko_full", "tools/animeko_desktop",
                     "tools/build_jimi_windows.py", "tools/prepare_offline_tts_model.py",
                     "tools/vendor_qwen_speech.py", "tools/prepare_qwen_shaders.py", "requirements-desktop.txt",
                     "build", "build_apk.py", "apk_delta_report.py", "assets/app_icons",
                     "jimi_feature_flags_server.py", "jimi_chat_media_server.py", "mobile_features.json", "jimi_oxygen_server.py", "oxygen",
                     "ai_services_db.json", "speech_services_db.json", "ai_services", "ai_question_counts", "plus_state", "plus_payment_code.bin",
                     "jimi_group_assistant.py", "jimi_server_runtime.py", "jimi_remote_admin.py",
                     "jimi_ban_appeals_server.py", "jimi_private_relay.py", "jimi_secure_groups_server.py", "bans_db.json",
                     "jimi_feedback_server.py", "jimi_feedback_admin.py", "feedback.sqlite3",
                     "feedback.sqlite3-journal", "feedback.sqlite3-shm", "feedback.sqlite3-wal",
                     "feedback-diagnostics.sqlite3", "feedback-diagnostics.sqlite3-journal",
                     "feedback-diagnostics.sqlite3-shm", "feedback-diagnostics.sqlite3-wal",
                     "jimi_policy_documents.py", "jimi_policy_render.py", "jimi_assistant_speech_server.py",
                     "tools/policy_doc", "jimi_policy_legacy.py", "jimi_policy_word_charts.py", "jimi_policy_docx_layout.py",
                     "policy-documents", "LibreOffice",
                     "jimi_profile_server.py", "portrait.sqlite3", "portrait.sqlite3-journal",
                     "portrait.sqlite3-shm", "portrait.sqlite3-wal",
                     "jimi_background_inbox.py", "background_messages.sqlite3", "background_messages.sqlite3-journal",
                     "background_messages.sqlite3-wal", "background_messages.sqlite3-shm",
                     "jimi_remote_control.py", "jimi_remote_actions.py", "jimi_remote_accounts.py", "jimi_remote_transport.py",
                     "build_remote_control.py", "remote_admin_settings.json", "remote_admin_accounts.sqlite3", "remote_admin_accounts.sqlite3-journal", "remote-admin-tls.pem", "logs"})
    patterns = (*EXCLUDE_PATTERNS, *(pattern.lower() for pattern in root_patterns))
    for child in root.iterdir():
        if any(fnmatch.fnmatchcase(child.name.lower(), pattern) for pattern in patterns):
            excluded.add(child.name)
    for name in REQUIRED_APP_FILES:
        if name in excluded or not (root / name).is_file():
            raise ValueError(f"Required app file missing or excluded: {name}")
    if "assets" in excluded or not (root / "assets").is_dir():
        raise ValueError("Required assets directory missing or excluded")
    for name in excluded:
        if any(char in name for char in "*?[,\r\n"):
            raise ValueError(f"Exclusion must be a literal path without commas: {name}")
    return sorted(excluded)


def target_architectures(root: Path, requested: list[str] | None = None) -> tuple[str, ...]:
    # 显式参数优先于项目默认值；去重但保留顺序，校验产物时要求 ABI 集合完全一致。
    if requested is None:
        config = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
        requested = config.get("tool", {}).get("flet", {}).get("android", {}).get(
            "target_arch", list(DEFAULT_ARCHITECTURES)
        )
    if isinstance(requested, str):
        requested = [requested]
    if (not isinstance(requested, (list, tuple)) or not requested
            or any(arch not in ANDROID_ARCHITECTURES for arch in requested)):
        raise ValueError("Android architectures must contain only: "
                         + ", ".join(ANDROID_ARCHITECTURES))
    return tuple(dict.fromkeys(requested))


def verify_apk_architectures(apk: zipfile.ZipFile, expected: tuple[str, ...]) -> None:
    # ARM64 默认包与 universal 包必须分别验证；libflutter.so 是每个目标 ABI 的最低完整性条件。
    # Catch a stale universal build rather than silently publishing a large APK.
    found = {parts[1] for name in apk.namelist()
             if len(parts := name.split("/")) == 3
             and parts[0] == "lib" and parts[2].endswith(".so")}
    if found != set(expected):
        raise ValueError(
            f"APK architectures differ from requested targets: expected {', '.join(expected)}; "
            f"found {', '.join(sorted(found)) or 'none'}"
        )
    names = set(apk.namelist())
    for arch in expected:
        if f"lib/{arch}/libflutter.so" not in names:
            raise ValueError(f"APK is missing the Flutter runtime for {arch}")


def verify_no_local_tts(archive: zipfile.ZipFile) -> None:
    """Reject stale native AARs or APKs that still embed Android read-aloud weights or JNI."""
    for member in archive.infolist():
        filename = member.filename.rsplit("/", 1)[-1]
        if ("/qwen3-tts/" in member.filename or filename == "libjimi_qwen_tts.so"
                or filename.startswith(("voice-q4.gguf", "Qwen3-TTS-"))):
            raise ValueError(f"Retired offline narration leaked into build: {member.filename}")


def verify_apk(path: Path, *, architectures: tuple[str, ...] | None = None) -> dict:
    # 完整番剧版由 tools/animeko_full/run.py 先导出 Flutter 运行时，再生成宿主。
    # 它的 verify_full_apk 复用本检查，另查播放器进程、资源和服务。只运行这里的
    # 常规检查不足以确认番剧模块已集成。修改业务源码后用新工作目录重新暂存，
    # --resume 复用上次准备的宿主，无法自动带上之后修改的手机 Python 代码。
    # 打包成功不等于可发布：继续检查内嵌源码、原生活动声明与更新清单，避免分发不可启动 APK。
    # 检查顺序先给出泄漏/缺文件的具体原因，最后共用更新协议的 apk_inventory 计算发布清单。
    # 普通 Python/UI 资源与原生运行时指纹分开判断兼容性；校验通过不表示任意 UI 改动都能热更新。
    # Explain leaked build files before the publisher's size-limit exception.
    with zipfile.ZipFile(path) as apk:
        verify_no_local_tts(apk)
        data = apk.read("assets/app.zip")
        with zipfile.ZipFile(io.BytesIO(data)) as app:
            verify_no_local_tts(app)
            names = set(app.namelist())
            for member in app.infolist():
                if member.filename.startswith("assets/app_icons/"):
                    raise ValueError(f"Duplicate launcher source leaked into APK: {member.filename}")
                if (member.filename in {"jimi_feedback_server.py", "jimi_feedback_admin.py", "feedback.sqlite3"}
                        or member.filename.startswith(("feedback.sqlite3-", "feedback-diagnostics.sqlite3"))):
                    raise ValueError(f"Private feedback file leaked into APK: {member.filename}")
                if member.filename == "jimi_profile_server.py" or member.filename.startswith("portrait.sqlite3"):
                    raise ValueError(f"Server portrait file leaked into APK: {member.filename}")
                if (member.filename in {"jimi_ban_appeals_server.py", "bans_db.json"}
                        or member.filename.startswith("bans_db.json.history-backup-")):
                    raise ValueError(f"Server appeal file leaked into APK: {member.filename}")
                if (member.filename in {"ai_services_db.json", "speech_services_db.json"}
                        or member.filename.startswith("plus_payment_code.")
                        or member.filename.startswith(("ai_services/", "ai_question_counts/", "plus_state/"))):
                    raise ValueError(f"Private AI configuration leaked into APK: {member.filename}")
                if member.filename in {"jimi_group_assistant.py", "jimi_private_relay.py"} or member.filename.startswith(("extensions/", "previews/", "tests/", "tools/animeko_full/")):
                    raise ValueError(f"Build/source directory leaked into APK: {member.filename}")
                if member.file_size > MAX_FILE_SIZE:
                    raise ValueError(
                        f"APK app file exceeds {MAX_FILE_SIZE // (1024 * 1024)} MiB: "
                        f"{member.filename} ({member.file_size:,} bytes)"
                    )
            for name in REQUIRED_APP_FILES:
                if name not in names:
                    raise ValueError(f"Required app file missing from APK: {name}")
            verify_model(lambda name: app.open(f"assets/{MODEL_ASSET_DIR}/{name}"))
        verify_native_browser_manifest(apk.read("AndroidManifest.xml"), expected_package="com.flet.jimi")
        with apk.open(f"assets/{QUESTION_WEIGHTS}") as weights:
            verify_weights(weights)
        if architectures is not None:
            verify_apk_architectures(apk, architectures)
    result = apk_inventory(path)
    if not result["files"]:
        raise ValueError("APK is missing files required for automatic hot updates")
    return result


def verify_native_browser_manifest(data: bytes, *, expected_package: str | None = None) -> None:
    """Inspect the final compiled manifest, not the plugin's source manifest.

    KMP can compile the browser class while omitting an incorrectly mapped
    Android manifest. Source-file checks and Python inventory cannot detect it.
    The existing bounded AXML parser preserves activity/attribute semantics.
    """
    # 必须读取成品 APK 的二进制清单：KMP 源码能编译，不代表 src/main/AndroidManifest.xml 已合并。
    # 指纹规范化保留命名空间、资源 ID 与值类型；不能用字符串包含检查替代 activity 的层级/属性校验。
    prefix = b"JIMI-AXML-SEMANTICS-1\0"
    canonical = android_manifest_fingerprint(data)
    if canonical == data or not canonical.startswith(prefix):
        raise ValueError("Cannot verify native browser: invalid compiled Android manifest")
    events = json.loads(canonical[len(prefix):])
    android = "http://schemas.android.com/apk/res/android"
    attribute_ids = {"name": 0x01010003, "enabled": 0x0101000E,
                     "exported": 0x01010010, "theme": 0x01010000}

    def android_value(attrs: list, name: str):
        return next((attr[4] for attr in attrs
                     if attr[:3] == [android, name, attribute_ids[name]]), None)

    def enabled(attrs: list) -> bool:
        value = android_value(attrs, "enabled")
        return value is None or (value[0] == 0x12 and value[1] != 0)

    package = ""
    path = []
    application_enabled = False
    found = 0
    for event in events:
        if event[0] == 0x102:
            _, namespace, name, attrs, _ = event
            if not path:
                package = next((attr[4][1] for attr in attrs
                                if attr[:2] == [None, "package"] and attr[4][0] == 3), "")
                if expected_package is not None and package != expected_package:
                    raise ValueError(f"An in-place JIMI update must keep the Android application ID {expected_package}")
            if namespace is None and path == [(None, "manifest")] and name == "application":
                application_enabled = enabled(attrs)
            if (namespace is None and name == "activity"
                    and path == [(None, "manifest"), (None, "application")]):
                value = android_value(attrs, "name")
                activity = value[1] if value is not None and value[0] == 3 else ""
                if activity.startswith("."):
                    activity = package + activity
                elif activity and "." not in activity:
                    activity = package + "." + activity
                if activity == "com.jimi.liquidglass.NativeBrowserActivity":
                    found += 1
                    theme = android_value(attrs, "theme")
                    if (not application_enabled or not enabled(attrs)
                            or android_value(attrs, "exported") != [0x12, 0]
                            or theme is None or theme[0] != 1 or theme[1] == 0):
                        raise ValueError("NativeBrowserActivity must be enabled, non-exported and have a compiled theme")
            path.append((namespace, name))
        elif event[0] == 0x103:
            path.pop()
    if found != 1:
        raise ValueError("APK is missing a unique NativeBrowserActivity application/activity declaration; check Android source-set mapping")


def build_command(version: str, build_number: int, excluded: list[str],
                  architectures: tuple[str, ...] = DEFAULT_ARCHITECTURES) -> list[str]:
    # 保留既有 -v / --no-rich-output / --skip-flutter-doctor；sys.executable 绑定解释器及 Flet 版本。
    # CLI 的 --exclude 会覆盖 TOML，因此调用方必须传入 packaging_exclusions 合并后的精确路径。
    # Use the CLI belonging to this Python environment, not a different PATH flet.
    return [
        sys.executable, "-m", "flet.cli", "build", "apk", "-v",
        "--no-rich-output", "--skip-flutter-doctor",
        "--module-name", "jimitalk_phone.py", "--project", "jimi",
        "--org", "com.flet", "--product", "JIMI", "--artifact", "JIMI",
        "--build-version", version, "--build-number", str(build_number),
        "--arch", *architectures,
        "--exclude", *excluded,
    ]


def main(argv: list[str] | None = None) -> int:
    # Python 下载与 Gradle 使用相同代理；仅检查模式在创建子进程之前返回，不生成或发布 APK。
    parser = argparse.ArgumentParser(description=__doc__, epilog=(
        "For an Android build with Animeko's full online and BitTorrent engine, "
        "use python tools/animeko_full/run.py --help."
    ))
    parser.add_argument("--version")
    parser.add_argument("--build-number", type=int)
    parser.add_argument("--proxy-port", type=int, default=7897)
    parser.add_argument("--no-proxy", action="store_true",
                        help="Build without a local proxy: clear inherited proxy variables and skip the 127.0.0.1 default")
    parser.add_argument("--pip-index-url", metavar="URL",
                        help="PyPI mirror for Flet's pip step, e.g. https://pypi.tuna.tsinghua.edu.cn/simple")
    parser.add_argument("--offline-native", action="store_true",
                        help="Reuse cached serious_python archives and skip its GitHub download tasks")
    parser.add_argument("--check-only", action="store_true")
    parser.add_argument("--allow-missing-voice-model", action="store_true",
                        help="Continue without the bundled dictation model; the client will download it once")
    targets = parser.add_mutually_exclusive_group()
    targets.add_argument("--arch", nargs="+", choices=ANDROID_ARCHITECTURES,
                         help="Android CPU targets; default: project ARM64 phone configuration")
    targets.add_argument("--universal", action="store_true",
                         help="Include ARM64, 32-bit ARM and x86_64 compatibility runtimes")
    args = parser.parse_args(argv)
    if not args.no_proxy and not 1 <= args.proxy_port <= 65535:
        parser.error("--proxy-port must be between 1 and 65535")
    if args.pip_index_url and not re.fullmatch(r"https?://[^\s/]+(?:/[^\s]*)?", args.pip_index_url):
        parser.error("--pip-index-url must be an http(s) URL")
    if not args.check_only:
        if not args.version or not re.fullmatch(r"\d+\.\d+\.\d+(?:-[\w.-]+)?", args.version):
            parser.error("--version must be specified, for example 0.5.7")
        if args.build_number is None or args.build_number <= 0:
            parser.error("--build-number must be a positive integer")
    try:
        excluded = packaging_exclusions(ROOT)
        missing = missing_voice_model(ROOT)
        if missing:
            detail = (
                "离线语音转文字模型未就绪：" + "、".join(missing)
                + f"。请按 CHAT_VOICE.md 把它们复制到 {VOICE_MODEL_DIR.as_posix()}；"
                + "确实要出需要在线下载模型的包时加 --allow-missing-voice-model。"
            )
            if not args.allow_missing_voice_model:
                raise ValueError(detail)
            print("Warning:", detail, flush=True)
        else:
            print("Bundled offline speech-to-text model:", ", ".join(VOICE_MODEL_FILES), flush=True)
        native_plan = None
        if args.offline_native:
            native_plan = native_offline_plan(ROOT)
            if not native_plan["ok"]:
                raise ValueError(
                    "离线原生构建缺少缓存：" + "；".join(native_plan["missing"])
                    + "。先联网（或开代理）成功构建一次以生成缓存，再使用 --offline-native。")
            print("Native offline plan:", f"python {native_plan['python']} · dart-bridge "
                  f"{native_plan['bridge']} · {', '.join(native_plan['abis'])}", flush=True)
        architectures = target_architectures(
            ROOT, list(ANDROID_ARCHITECTURES) if args.universal else args.arch
        )
        print("Android architectures:", ", ".join(architectures), flush=True)
        print("Exact packaging exclusions:", ", ".join(excluded), flush=True)
        if args.check_only:
            print("Packaging configuration checked. No build was started.")
            return 0
        # 只对子进程设置 UTF-8 和代理，端口默认 7897；不会把构建代理写进手机运行时网络配置。
        env = os.environ.copy()
        env.update(PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
        if args.no_proxy:
            # 没有本地代理时必须清掉继承来的代理变量，否则 pip/Gradle 会一直等一个没人监听的端口。
            for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY",
                         "http_proxy", "https_proxy", "all_proxy"):
                env.pop(name, None)
            env["NO_PROXY"] = env["no_proxy"] = "*"
            if "proxyHost" in env.get("GRADLE_OPTS", ""):
                env.pop("GRADLE_OPTS", None)
            print("Build proxy: disabled (--no-proxy)", flush=True)
        else:
            proxy = f"http://127.0.0.1:{args.proxy_port}"
            env.update(HTTP_PROXY=proxy, HTTPS_PROXY=proxy)
            env["GRADLE_OPTS"] = (
                f"-Dhttp.proxyHost=127.0.0.1 -Dhttp.proxyPort={args.proxy_port} "
                f"-Dhttps.proxyHost=127.0.0.1 -Dhttps.proxyPort={args.proxy_port}"
            )
            print(f"Build proxy: {proxy}", flush=True)
        if args.pip_index_url:
            # 只用国内镜像装构建依赖；不写入手机运行时，也不改全局 pip 配置。
            env["PIP_INDEX_URL"] = args.pip_index_url
            host = urlsplit(args.pip_index_url).hostname or ""
            if host:
                env["PIP_TRUSTED_HOST"] = host
            env["PIP_DISABLE_PIP_VERSION_CHECK"] = "1"
            env["PIP_NO_INPUT"] = "1"
            print(f"PyPI mirror: {args.pip_index_url}", flush=True)
        if args.offline_native:
            # Gradle 通过用户级 init.d 脚本跳过 GitHub 下载；环境变量只在本次构建生效。
            init_script = install_offline_native_init()
            env[OFFLINE_NATIVE_ENV] = "1"
            print(f"Native downloads: skipped via {init_script}", flush=True)
        command = build_command(args.version, args.build_number, excluded, architectures)
        print(subprocess.list2cmdline(command), flush=True)
        completed = subprocess.run(command, cwd=ROOT, env=env, check=False)
        # 必须先确认本次 Flet 成功，避免把 build/apk 中上一次残留文件误认成本次有效产物。
        if completed.returncode:
            return completed.returncode
        apk = ROOT / "build" / "apk" / "JIMI.apk"
        result = verify_apk(apk, architectures=architectures)
        print(f"Update inventory passed: {apk} ({result['size'] / 1024 / 1024:.1f} MiB)")
        print("APK is ready for the existing update publisher. Nothing has been published.")
        return 0
    except (OSError, ValueError, KeyError, zipfile.BadZipFile) as exc:
        print(f"APK packaging check failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
