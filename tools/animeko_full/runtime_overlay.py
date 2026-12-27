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
    # Compose Multiplatform reads packaged strings/images through a process-local
    # AssetManager. Its library manifest defaults to the Flutter process, while
    # the Animeko screen that needs those resources runs in its own process.
    app.append(_node("provider", name="org.jetbrains.compose.resources.AndroidContextProvider",
                     authorities="${applicationId}.resources.AndroidContextProvider",
                     exported="false", process=":jimi_animeko"))
    lifecycle = _node("provider", name=HOST + ".AnimekoLifecycleProvider",
                      authorities="${applicationId}.animeko.startup", exported="false", process=":jimi_animeko")
    lifecycle.append(_node("meta-data", name="androidx.lifecycle.ProcessLifecycleInitializer", value="androidx.startup"))
    app.append(lifecycle)
    app.append(_node("provider", name=HOST + ".JimiAnimeCatalog", authorities="${applicationId}.animeko.catalog",
                     exported="false", process=":jimi_animeko"))
    app.append(_node("provider", name=HOST + ".JimiAnimeShares", authorities="${applicationId}.animeko.share",
                     exported="false"))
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

    helpers = Path(__file__).with_name("runtime")
    for name in ("AnimekoHost.kt", "JimiAnimeBridge.kt"):
        save(mobile / "kotlin/com/jimi/oxygen/animeko" / name, (helpers / name).read_bytes())
    save(shared / "src/commonMain/kotlin/ui/main/JimiShareActions.kt", (helpers / "JimiShareActions.kt").read_bytes())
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
    body = _replace(body, "        val koin = getKoin()", """        val koin = getKoin()
        com.jimi.oxygen.animeko.JimiAnimeCatalog.ready.complete(Unit)""")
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
    body = _replace(body, "            AniApp {",
                    "            AniApp(sharedSketch = com.jimi.oxygen.animeko.JimiAnimeCatalog.coverSketch(this)) {")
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
    body = _replace(body, "import kotlinx.coroutines.Job",
                    "import kotlinx.coroutines.Job\nimport kotlinx.coroutines.flow.collect\nimport kotlinx.coroutines.flow.first")
    body = _replace(body, "import androidx.compose.runtime.rememberUpdatedState",
                    "import androidx.compose.runtime.LaunchedEffect\nimport androidx.compose.runtime.rememberUpdatedState\n"
                    "import androidx.compose.runtime.snapshotFlow")
    body = _replace(body, "import me.him188.ani.app.navigation.AniNavigator",
                    "import me.him188.ani.app.navigation.AniNavigator\nimport me.him188.ani.app.navigation.NavRoutes")
    body = _replace(body, "                        AniAppContent(aniNavigator)", """                        LaunchedEffect(aniNavigator) {
                            aniNavigator.awaitBackStack()
                            val floatingBall = com.jimi.liquidglass.FloatingBallWindows.install(application)
                            snapshotFlow { aniNavigator.backStack.lastOrNull() is NavRoutes.EpisodeDetail }
                                .collect { floatingBall.setAnimeEpisodeVisible(this@MainActivity, it) }
                        }
                        AniAppContent(aniNavigator)""")
    body = _replace(body, "    private val navigatorState = AniNavigator()", """    private val jimiShareScope = androidx.compose.runtime.mutableStateOf<String?>(null)
    private val navigatorState = AniNavigator()""")
    body = _replace(body, "        val data = intent.data ?: return", """        jimiShareScope.value = intent.getStringExtra("jimi.share.scope")?.takeIf { it.matches(Regex("[0-9a-f]{64}")) }
        val data = intent.data ?: return""")
    body = _replace(body, "        super.onNewIntent(intent)", "        super.onNewIntent(intent)\n        setIntent(intent)")
    body = _replace(body, "                    val resolution = resolveEpisodeLink(link)", """                    val sharedSubject = intent.getIntExtra("jimi.anime.subject", 0)
                    if (link is EpisodeLink.Episode && sharedSubject > 0) {
                        // The in-app chat card already has both public IDs.
                        navigateEpisodeDetails(sharedSubject, link.episodeId)
                        return@navigateWhenReady
                    }
                    val resolution = resolveEpisodeLink(link)""")
    body = _replace(body, "                    LocalToaster provides toaster,", """                    me.him188.ani.app.ui.main.LocalJimiAnimeShare provides jimiShareScope.value?.let { scope ->
                        { subject: Int, episode: Int?, title: String ->
                            com.jimi.oxygen.animeko.shareToJimi(this@MainActivity, scope, subject, episode, title)
                        }
                    },
                    LocalToaster provides toaster,""")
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
    body = _replace(body, "import androidx.compose.material.icons.rounded.Home",
                    "import androidx.compose.material.icons.rounded.Home\nimport androidx.compose.material.icons.rounded.Share")
    body = _replace(body, "                SubjectDetailsScreen(\n                    vm,", """                val jimiShare = LocalJimiAnimeShare.current
                SubjectDetailsScreen(
                    vm,""")
    before_settings = "                            TopAppBarActionButton(\n                                { aniNavigator.navigateSettings(me.him188.ani.app.navigation.SettingsTab.MEDIA_SOURCE) }"
    body = _replace(body, before_settings, """                            if (jimiShare != null) {
                                val state by vm.state.collectAsStateWithLifecycle()
                                val info = when (val loaded = state) {
                                    is me.him188.ani.app.ui.subject.details.SubjectDetailsLoadState.Ok -> loaded.value.info
                                    is me.him188.ani.app.ui.subject.details.SubjectDetailsLoadState.Placeholder -> loaded.subjectInfo
                                    is me.him188.ani.app.ui.subject.details.SubjectDetailsLoadState.Err -> loaded.placeholder
                                }
                                val title = info?.displayName.orEmpty()
                                if (title.isNotBlank()) TopAppBarActionButton({ jimiShare(route.subjectId, null, title) }) {
                                    Icon(Icons.Rounded.Share, "转发到 JIMI")
                                }
                            }
""" + before_settings)
    body = _replace(body, "import org.koin.mp.KoinPlatform",
                    "import kotlinx.coroutines.flow.map\nimport kotlinx.coroutines.flow.distinctUntilChanged\nimport org.koin.mp.KoinPlatform")
    body = _replace(body, "                EpisodeScreen(vm, Modifier.fillMaxSize(), windowInsets)", """                val send = LocalJimiAnimeShare.current
                val item by remember(vm) {
                    vm.pageState.map { page ->
                        if (page == null || page.subjectPresentation.isPlaceholder || page.episodePresentation.isPlaceholder ||
                            page.episodePresentation.episodeId <= 0 || page.subjectPresentation.title.isBlank()) null
                        else page.episodePresentation.episodeId to page.subjectPresentation.title
                    }.distinctUntilChanged()
                }.collectAsStateWithLifecycle(null)
                val share = item?.let { (episode, title) -> send?.let { { it(route.subjectId, episode, title) } } }
                CompositionLocalProvider(LocalJimiEpisodeShare provides share) {
                    EpisodeScreen(vm, Modifier.fillMaxSize(), windowInsets)
                }""")
    save(app_content, body)

    # Expose the same action before a source is selected, and inside the existing share sheet.
    episode_ui = shared / "src/commonMain/kotlin/ui/subject/episode"
    for filename, anchor, dismiss in (
        ("EpisodeVideo.kt", "            DropdownMenuItem(\n                text = { Text(watchTogetherText) },",
         "showMoreDropdown = false"),
        ("details/components/ShareEpisodeDropdown.kt", "        data.download?.let { download ->", "onDismissRequest()"),
    ):
        indent = anchor[:len(anchor) - len(anchor.lstrip())]
        action = "\n".join(indent + line for line in [
            "me.him188.ani.app.ui.main.LocalJimiEpisodeShare.current?.let { share ->",
            "    DropdownMenuItem(text = { Text(\"转发到 JIMI\") }, onClick = {",
            f"        {dismiss}", "        share()", "    })", "}"])
        edit(episode_ui / filename, anchor, action + "\n" + anchor)

    # Share the configured Sketch cache between the details UI and the private
    # provider that supplies cover bytes to the Oxygen feed.
    app_ui = shared / "src/commonMain/kotlin/ui/main/AniApp.kt"
    body = _replace(source(app_ui), "    content: @Composable () -> Unit,\n) {",
                    "    sharedSketch: com.github.panpf.sketch.Sketch? = null,\n    content: @Composable () -> Unit,\n) {")
    body = _replace(body, "LocalSketch provides rememberAniSketchInstance(appState.imageLoaderClient)",
                    "LocalSketch provides (sharedSketch ?: rememberAniSketchInstance(appState.imageLoaderClient))")
    save(app_ui, body)
    sketch_factory = shared / "ui-foundation/src/commonMain/kotlin/ui/foundation/AsyncImage.kt"
    edit(sketch_factory, "internal fun createDefaultSketch(", "fun createDefaultSketch(")

    # Cover downloads use their own small budget. The shared network client also
    # handles media and source lookups, so keep its longer defaults intact.
    image_stack = shared / "ui-foundation/src/commonMain/kotlin/ui/foundation/ScopedHttpClientHttpStack.kt"
    body = source(image_stack)
    body = _replace(body, "import io.ktor.client.request.HttpRequestBuilder", """import kotlinx.io.IOException
import io.ktor.client.plugins.retry
import io.ktor.client.plugins.timeout
import io.ktor.client.request.HttpRequestBuilder""")
    # Keep Sketch's cache key and consumer intact. Only the bounded variants
    # from Bangumi's own CDN can be substituted, before Sketch sees a response.
    body = _replace(body, "/**\n * Sketch HTTP stack", """private val bangumiCover = Regex(
    "https://lain[.]bgm[.]tv/(?:r/[0-9]{1,4}/)?(pic/cover/[lcmsg]/([A-Za-z0-9_/.-]+[.](?:jpe?g|png|webp)))"
)

/**
 * Sketch HTTP stack""")
    body = _replace(body, """        val request = HttpRequestBuilder().apply {
            url(url)
            httpHeaders?.addList?.forEach { (name, value) -> headers.append(name, value) }
            httpHeaders?.setList?.forEach { (name, value) -> headers[name] = value }
        }
        prepareRequest(request).execute { response ->
            block(KtorResponse(response))
        }""", """        val cover = bangumiCover.matchEntire(url)?.takeIf {
            it.groupValues[2].split('/').none { part -> part == "." || part == ".." }
        }
        var delivered = false
        suspend fun fetch(address: String, trySmaller: Boolean): T {
            val request = HttpRequestBuilder().apply {
                url(address)
                httpHeaders?.addList?.forEach { (name, value) -> headers.append(name, value) }
                httpHeaders?.setList?.forEach { (name, value) -> headers[name] = value }
                if (cover != null && headers["Referer"] == null) {
                    headers.append("Referer", "https://bgm.tv/")
                }
                timeout {
                    requestTimeoutMillis = if (trySmaller) 4_000 else 15_000
                    connectTimeoutMillis = if (trySmaller) 2_500 else 8_000
                    socketTimeoutMillis = if (trySmaller) 3_500 else 8_000
                }
                retry { maxRetries = 0 }
            }
            return prepareRequest(request).execute { response ->
                val status = response.status.value
                val contentType = response.headers[KtorHttpHeaders.ContentType]
                    ?.substringBefore(';')?.trim()?.lowercase()
                if (status in 200..299 && contentType in setOf("text/html", "application/xhtml+xml")) {
                    throw IOException("Image endpoint returned HTML")
                }
                if (trySmaller && status !in 200..299 && status != 304) {
                    throw IOException("Cover endpoint returned HTTP " + status)
                }
                delivered = true
                block(KtorResponse(response))
            }
        }
        if (cover == null) return@use fetch(url, false)
        try {
            val address = "https://lain.bgm.tv/r/400/" + cover.groupValues[1]
            fetch(address, true)
        } catch (error: IOException) {
            if (delivered) throw error
            fetch("https://lain.bgm.tv/pic/cover/m/" + cover.groupValues[2], false)
        }""")
    save(image_stack, body)

    cover_card = shared / "ui-foundation/src/commonMain/kotlin/ui/subject/SubjectCoverCard.kt"
    body = source(cover_card)
    body = _replace(body, "import androidx.compose.foundation.layout.fillMaxWidth", """import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton""")
    body = _replace(body, "import androidx.compose.runtime.Composable", """import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import me.him188.ani.app.ui.foundation.LocalSketch
import me.him188.ani.app.ui.lang.Lang
import me.him188.ani.app.ui.lang.settings_mediasource_retry
import org.jetbrains.compose.resources.stringResource""")
    before_image = """            val image = @Composable {
                AsyncImage(
                    image,
                    modifier = imageModifier.aspectRatio(9f / 16).fillMaxWidth(),
                    contentDescription = name,
                    contentScale = ContentScale.Crop,
                )
            }"""
    body = _replace(body, before_image, """            val sketch = LocalSketch.current
            val retryScope = rememberCoroutineScope()
            var failed by remember(image) { mutableStateOf(false) }
            var retrying by remember(image) { mutableStateOf(false) }
            var retry by remember(image) { mutableIntStateOf(0) }
            val image = @Composable {
                Box(imageModifier.aspectRatio(9f / 16).fillMaxWidth()) {
                    key(image, retry) {
                        AsyncImage(
                            image,
                            modifier = Modifier.fillMaxSize(),
                            contentDescription = name,
                            contentScale = ContentScale.Crop,
                            onError = { failed = true },
                            onSuccess = { failed = false },
                        )
                    }
                    if (failed) {
                        TextButton(
                            onClick = {
                                retrying = true
                                retryScope.launch {
                                    val cleared = withContext(Dispatchers.IO) {
                                        runCatching {
                                            if (!image.isNullOrBlank()) {
                                                sketch.downloadCache.withLock(image) { remove(image) }
                                            }
                                        }.isSuccess
                                    }
                                    if (cleared) {
                                        failed = false
                                        retry++
                                    }
                                    retrying = false
                                }
                            },
                            enabled = !retrying,
                            modifier = Modifier.align(Alignment.Center),
                        ) {
                            Icon(Icons.Rounded.Refresh, contentDescription = null)
                            Text(stringResource(Lang.settings_mediasource_retry))
                        }
                    }
                }
            }""")
    save(cover_card, body)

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
