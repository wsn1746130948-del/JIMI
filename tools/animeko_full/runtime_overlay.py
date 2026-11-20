"""Adapt the pinned Animeko Android source tree inside a disposable build stage.

Original upstream source and JIMI's normal client are read-only inputs. All
source transformations fail on upstream drift rather than silently producing a
partially hosted engine.
"""
from pathlib import Path
from xml.etree import ElementTree as ET


A = "{http://schemas.android.com/apk/res/android}"
T = "{http://schemas.android.com/tools}"
ET.register_namespace("android", A[1:-1])
ET.register_namespace("tools", T[1:-1])
PACKAGE = "com.flet.jimi"
HOST = "com.jimi.oxygen.animeko"
UP = "me.him188.ani.android"


def _replace(text, old, new):
    if text.count(old) != 1:
        raise ValueError(f"Animeko 6.4.1 source differs at: {old[:75]}")
    return text.replace(old, new)


def _write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    # Replace, rather than truncate, in case the builder used hard links.
    temp = path.with_name(path.name + ".jimi-stage-tmp")
    temp.write_bytes(content if isinstance(content, bytes) else content.encode("utf-8"))
    temp.replace(path)


def _xml(root):
    root.insert(0, ET.Comment(" JIMI Android host adaptation of Animeko 6.4.1. "
                              "Copyright (C) 2024-2026 OpenAni and contributors. AGPL-3.0. "))
    ET.indent(root)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def _node(tag, **android):
    return ET.Element(tag, {A + key: value for key, value in android.items()})


def prepare_host(upstream_root: Path, staged_root: Path, jimi_android_main: Path):
    original, stage, shell = (Path(p).resolve(strict=True) for p in (upstream_root, staged_root, jimi_android_main))
    if any(stage == root or root in stage.parents or stage in root.parents for root in (original, shell)):
        raise ValueError("Provide a separate disposable Animeko source staging directory")
    android = Path("app/android/src")
    main, mobile = android / "main", android / "default"
    shared = Path("app/shared")

    def save(relative, content):
        path = stage / relative
        if not path.resolve().is_relative_to(stage):
            raise ValueError("A staged source path points outside the build directory")
        if relative.suffix == ".kt" and (original / relative).is_file() and isinstance(content, str):
            content = "// Modified for the JIMI Android host (Animeko 6.4.1).\n" + content
        _write(path, content)

    def source(relative):
        return (original / relative).read_text("utf-8")

    def edit(relative, old, new):
        save(relative, _replace(source(relative), old, new))

    # JIMI owns the only launcher, Android update channel and root Flutter
    # Activity. Absolute component names keep upstream's namespace intact.
    manifest = ET.parse(shell / "AndroidManifest.xml").getroot()
    app = manifest.find("application")
    activity = app.find("activity[@%s='%s']" % (A + "name", ".MainActivity")) if app is not None else None
    if app is None or activity is None or app.get(A + "name") not in ("${applicationName}", "android.app.Application"):
        raise ValueError("Unsupported JIMI Application or launcher")
    activity.set(A + "name", PACKAGE + ".MainActivity")
    app.set(A + "name", UP + ".AniApplication")
    # The phone entry supports HTTP JIMI servers. Honor the same Android
    # network policy as its normal package, including its merged plugin manifest.
    app.set(A + "usesCleartextTraffic", "true")

    old_base = ET.fromstring(source(main / "AndroidManifest.xml"))
    for permission in old_base.findall("uses-permission"):
        if permission.get(A + "name") != "android.permission.REQUEST_INSTALL_PACKAGES" and not any(
            child.get(A + "name") == permission.get(A + "name") for child in manifest.findall("uses-permission")
        ):
            manifest.insert(0, permission)
    # The regular JIMI FileProvider and Animeko's provider have different
    # roots. A distinct subclass prevents manifest merger by component name.
    provider = old_base.find("application/provider[@%s='androidx.core.content.FileProvider']" % (A + "name"))
    if provider is None:
        raise ValueError("Missing upstream FileProvider")
    provider.set(A + "name", HOST + ".AnimekoFilesProvider")
    provider.set(A + "process", ":jimi_animeko")
    provider.find("meta-data").set(A + "resource", "@xml/jimi_animeko_paths")
    app.append(provider)
    lifecycle = _node("provider", name=HOST + ".AnimekoLifecycleProvider",
                      authorities="${applicationId}.animeko.startup", exported="false", process=":jimi_animeko")
    lifecycle.append(_node("meta-data", name="androidx.lifecycle.ProcessLifecycleInitializer", value="androidx.startup"))
    app.append(lifecycle)
    # Firebase and Sentry content providers would run before Application.onCreate.
    for name in ("com.google.firebase.provider.FirebaseInitProvider", "io.sentry.android.core.SentryInitProvider",
                 "io.sentry.android.core.SentryPerformanceProvider"):
        removed = _node("provider", name=name)
        removed.set(T + "node", "remove")
        app.append(removed)
    save(main / "AndroidManifest.xml", _xml(manifest))

    flavor = ET.fromstring(source(mobile / "AndroidManifest.xml"))
    ani_app = flavor.find("application")
    ani_app.attrib.pop(A + "name")
    screen = ani_app.find("activity")
    screen.set(A + "name", UP + ".activity.MainActivity")
    screen.set(A + "process", ":jimi_animeko")
    screen.set(A + "exported", "false")
    screen.set(A + "theme", "@style/Theme.AppCompat.DayNight.NoActionBar")
    screen.set(A + "launchMode", "singleTop")
    for filt in list(screen.findall("intent-filter")):
        screen.remove(filt)
    alias = _node("activity-alias", name=HOST + ".FullAnimekoActivity",
                  targetActivity=UP + ".activity.MainActivity", exported="false")
    ani_app.insert(list(ani_app).index(screen) + 1, alias)
    services = ani_app.findall("service")
    if len(services) != 3:
        raise ValueError("Upstream changed its torrent/PikPak service declarations")
    for service in services:
        if service.get(A + "process") == ":torrent_service":
            service.set(A + "process", ":animeko_torrent_service")
        elif service.get(A + "name", "").endswith(".PikPakCacheService"):
            service.set(A + "process", ":jimi_animeko")
        else:
            raise ValueError("Unexpected Animeko service")
    save(mobile / "AndroidManifest.xml", _xml(flavor))

    for relative in ("kotlin/com/flet/jimi/MainActivity.kt", "java/io/flutter/plugins/GeneratedPluginRegistrant.java"):
        save(main / relative, (shell / relative).read_bytes())
    for asset in sorted((shell / "res").rglob("*")):
        if asset.is_file():
            relative = main / asset.relative_to(shell)
            if (original / relative).exists():
                raise ValueError("Resource collision with Animeko: " + str(relative))
            save(relative, asset.read_bytes())

    helper = Path(__file__).with_name("runtime") / "AnimekoHost.kt"
    save(mobile / "kotlin/com/jimi/oxygen/animeko/AnimekoHost.kt", helper.read_bytes())
    paths = ET.fromstring(source(main / "res/xml/file_paths.xml"))
    for element in list(paths):
        if element.get("name") == "cache_files":
            paths.remove(element)
    save(main / "res/xml/jimi_animeko_paths.xml", _xml(paths))

    application = mobile / "kotlin/AniApplication.kt"
    body = _replace(source(application), "    companion object {", """    override fun attachBaseContext(base: android.content.Context) {
        super.attachBaseContext(com.jimi.oxygen.animeko.AnimekoHost.applicationContext(base))
    }

    companion object {""")
    body = _replace(body, "        val startupTimeMonitor = StartupTimeMonitor()", """        if (!com.jimi.oxygen.animeko.AnimekoHost.ownsProcess(this)) return
        val startupTimeMonitor = StartupTimeMonitor()""")
    body = _replace(body, "        val analyticsInitializer = launchTelemetryInitialization(scope, applicationContext, koin)", "")
    body = _replace(body, "        runBlocking { analyticsInitializer.join() }", "")
    body = _replace(body, """        scope.launch {
            Analytics.recordAppStart(startupTimeMonitor)
        }""", "")
    save(application, body)

    screen_path = mobile / "kotlin/activity/MainActivity.kt"
    body = _replace(source(screen_path), "    private val logger = logger<MainActivity>()", """    override fun attachBaseContext(base: android.content.Context) {
        super.attachBaseContext(com.jimi.oxygen.animeko.AnimekoHost.scopedContext(base))
    }

    private val logger = logger<MainActivity>()""")
    body = _replace(body, "    private val aniNavigator = AniNavigator()", """    private val navigatorState = AniNavigator()
    private val aniNavigator = object : AniNavigator by navigatorState {
        override fun popBackOrNavigateToMain(mainSceneInitialPage: me.him188.ani.app.navigation.MainScreenPage) {
            // The user explicitly chose Animeko's Home. Keep its settings, search
            // and downloads reachable; the handset Back key still returns to JIMI.
            linkNavigationJob?.cancel()
            navigatorState.popBackOrNavigateToMain(mainSceneInitialPage)
        }
    }""")
    # After the entry route pops, finish this Activity rather than revealing
    # Animeko's original standalone home beneath it. Nested routes can still pop.
    body = _replace(body, "                aniNavigator.action()", """                val depth = aniNavigator.backStack.size
                aniNavigator.action()
                if (aniNavigator.backStack.size > depth) {
                    androidx.compose.runtime.snapshotFlow { aniNavigator.backStack.size }.first { it <= depth }
                    finish()
                }""")
    body = _replace(body, "import kotlinx.coroutines.Job", "import kotlinx.coroutines.Job\nimport kotlinx.coroutines.flow.first")
    save(screen_path, body)

    # No need to leave a title to manage enabled sources or refresh a subscription.
    # Link to upstream's real settings tab, which owns both the store and updater.
    app_content = shared / "src/commonMain/kotlin/ui/main/AniAppContent.kt"
    body = source(app_content)
    body = _replace(body, "import androidx.compose.material.icons.rounded.Home",
                    "import androidx.compose.material.icons.rounded.Home\nimport androidx.compose.material.icons.rounded.Settings")
    body = _replace(body, "import me.him188.ani.app.ui.lang.main_network_check_failed",
                    "import me.him188.ani.app.ui.lang.main_network_check_failed\nimport me.him188.ani.app.ui.lang.media_selector_sources")
    before_home = """                            TopAppBarActionButton(
                                {
                                    aniNavigator.popBackOrNavigateToMain(mainSceneInitialPage)"""
    body = _replace(body, before_home, """                            TopAppBarActionButton(
                                { aniNavigator.navigateSettings(me.him188.ani.app.navigation.SettingsTab.MEDIA_SOURCE) }
                            ) {
                                Icon(Icons.Rounded.Settings, stringResource(Lang.media_selector_sources))
                            }
""" + before_home)
    save(app_content, body)

    log_tab = shared / "ui-settings/src/androidMain/kotlin/ui/settings/tabs/log/LogTab.android.kt"
    edit(log_tab, 'AndroidBuildConfig.APP_APPLICATION_ID + ".fileprovider"', 'context.packageName + ".fileprovider"')
    checker = shared / "ui-settings/src/commonMain/kotlin/ui/update/UpdateChecker.kt"
    text = source(checker)
    start = text.index("    ): NewVersion? {")
    end = text.index("    private suspend fun HttpClient.getVersionFromAniServer", start)
    save(checker, text[:start] + "    ): NewVersion? = null // Software updates belong to JIMI.\n\n" + text[end:])
    settings = shared / "ui-settings/src/commonMain/kotlin/ui/settings/tabs/app/AppSettingsTab.kt"
    edit(settings, "        SoftwareUpdateGroup(softwareUpdateGroupState)", "")
    debug = shared / "ui-settings/src/commonMain/kotlin/ui/settings/tabs/DebugTab.kt"
    edit(debug, "val supportsDevBuilds = remember(platform) { DevBuildPackageSpec.forPlatform(platform) != null }",
         "val supportsDevBuilds = false // Host APK is updated through JIMI.")
    installer = shared / "src/androidMain/kotlin/tools/update/AndroidUpdateInstaller.kt"
    body = source(installer)
    start = body.index("    override fun install(")
    end = body.index("    // Function to install APK", start)
    save(installer, body[:start] + """    override fun install(file: SystemPath, context: ContextMP): InstallationResult =
        InstallationResult.Failed(InstallationFailureReason.UNSUPPORTED_FILE_STRUCTURE, "请通过 JIMI 检查更新")

""" + body[end:])
