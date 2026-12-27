// 维护说明（职责与约束）
// Android 液态玻璃插件入口，注册原生视图和平台调用并管理 Activity 绑定。
// 能力探测应反映已安装客户端实际可用的类与系统版本；不能仅凭 Python 控件存在就报告支持。
// 引擎或 Activity 分离时解除通道和宿主引用，异步回调需确认仍属于当前连接。

package com.jimi.liquidglass;

import android.app.Activity;
import android.content.ActivityNotFoundException;
import android.content.ComponentName;
import android.content.pm.ActivityInfo;
import android.content.pm.PackageManager;
import android.util.Log;
import android.view.Display;
import android.view.Window;
import android.view.WindowManager;
import io.flutter.embedding.engine.plugins.FlutterPlugin;
import io.flutter.embedding.engine.plugins.activity.ActivityAware;
import io.flutter.embedding.engine.plugins.activity.ActivityPluginBinding;
import io.flutter.plugin.common.BinaryMessenger;
import io.flutter.plugin.common.MethodCall;
import io.flutter.plugin.common.MethodChannel;

/** Optional app-window refresh hint. No privileged settings, locks or polling. */
public final class JimiLiquidGlassPlugin
        implements FlutterPlugin, ActivityAware, MethodChannel.MethodCallHandler {
    private MethodChannel channel;
    private MethodChannel floatingChannel;
    private MethodChannel animeCatalog;
    private FeedVideoPlayer feedVideo;
    private LifeMusicBridge lifeMusic;
    private FloatingBallWindows floatingWindows;
    private Activity activity;
    private String nativeBrowserSessionId;
    private boolean active;
    private boolean saved;
    private float originalRate;
    private int originalMode;
    private float requestedRate;

    private static boolean animePlayerAvailable(Activity host) {
        if (host == null || host.isFinishing() || host.isDestroyed()) return false;
        try {
            ActivityInfo entry = host.getPackageManager().getActivityInfo(
                    new ComponentName(host, AnimePlayerActivity.class), 0);
            return entry.enabled && !entry.exported && entry.applicationInfo.enabled
                    && host.getPackageName().equals(entry.packageName);
        } catch (PackageManager.NameNotFoundException | SecurityException unavailable) {
            return false;
        }
    }

    @Override public void onAttachedToEngine(FlutterPluginBinding binding) {
        // Binder may start the embedded catalogue process on its first request.
        // Catalogue requests can finish independently of Flutter input.
        android.content.Context context = binding.getApplicationContext();
        animeCatalog = new MethodChannel(binding.getBinaryMessenger(), "jimi/anime_catalog",
                io.flutter.plugin.common.StandardMethodCodec.INSTANCE,
                binding.getBinaryMessenger().makeBackgroundTaskQueue(new BinaryMessenger.TaskQueueOptions().setIsSerial(false)));
        animeCatalog.setMethodCallHandler((call, result) -> {
            try {
                if ("search".equals(call.method)) result.success(FullAnimeko.search(context, call.argument("query")));
                else if ("recommend".equals(call.method)) result.success(FullAnimeko.recommend(context,
                        call.argument("source"), call.argument("offset")));
                else if ("cover".equals(call.method)) result.success(FullAnimeko.cover(context,
                        call.argument("subject_id"), Boolean.TRUE.equals(call.argument("thumbnail")), call.argument("cover_url")));
                else result.notImplemented();
            }
            catch (RuntimeException failure) { result.success(null); }
        });
        feedVideo = new FeedVideoPlayer(binding.getApplicationContext(), binding.getBinaryMessenger(),
                binding.getTextureRegistry());
        lifeMusic = new LifeMusicBridge(context, binding.getBinaryMessenger());
        floatingWindows = FloatingBallWindows.install((android.app.Application) binding.getApplicationContext());
        floatingChannel = new MethodChannel(binding.getBinaryMessenger(), "jimi/floating_ball");
        floatingChannel.setMethodCallHandler((call, result) -> {
            if (!"configure".equals(call.method) || !(call.arguments instanceof java.util.Map)) {
                result.notImplemented();
                return;
            }
            try {
                floatingWindows.configure((java.util.Map<?, ?>) call.arguments);
                result.success(null);
            } catch (RuntimeException | org.json.JSONException failure) {
                result.error("floating_ball_configuration", "无法更新悬浮球设置", null);
            }
        });
        // 平台视图绑定当前引擎 messenger；Activity 使用动态提供者，旋转重建后不能保留旧宿主。
        binding.getPlatformViewRegistry().registerViewFactory(
                "jimi/compose_primary", new ComposePrimaryFactory(binding.getBinaryMessenger(), () -> activity));
        binding.getPlatformViewRegistry().registerViewFactory(
                "jimi/embedded_browser", new EmbeddedBrowserFactory(binding.getBinaryMessenger(), () -> activity));
        channel = new MethodChannel(binding.getBinaryMessenger(), "jimi/liquid_glass/performance");
        channel.setMethodCallHandler(this);
        NativeBrowserSessions.setClosedListener(id -> {
            if (id.equals(nativeBrowserSessionId)) nativeBrowserSessionId = null;
            if (channel != null) {
                java.util.Map<String, Object> state = new java.util.HashMap<>();
                state.put("session_id", id);
                channel.invokeMethod("nativeBrowserClosed", state);
            }
        });
    }

    @Override public void onMethodCall(MethodCall call, MethodChannel.Result result) {
        if ("lifeMusicSupported".equals(call.method)) {
            result.success(lifeMusic != null && activity != null && !activity.isFinishing());
            return;
        }
        if ("feedVideoSupported".equals(call.method)) {
            result.success(feedVideo != null && activity != null && !activity.isFinishing());
            return;
        }
        if ("fullAnimekoSupported".equals(call.method)) {
            result.success(FullAnimeko.available(activity));
            return;
        }
        if ("openFullAnimeko".equals(call.method)) {
            try {
                result.success(FullAnimeko.open(activity, call.argument("subject_id"),
                        call.argument("episode_id"), call.argument("share_scope")));
            } catch (RuntimeException | LinkageError failure) {
                result.error("full_animeko_unavailable", "无法打开内置 Animeko", null);
            }
            return;
        }
        if ("takeAnimeShare".equals(call.method)) {
            result.success(FullAnimeko.takeShare(activity, call.argument("scope")));
            return;
        }
        if ("animePlayerSupported".equals(call.method)) {
            result.success(animePlayerAvailable(activity));
            return;
        }
        if ("openAnimePlayer".equals(call.method)) {
            try {
                result.success(animePlayerAvailable(activity) && AnimePlayerActivity.open(activity, call.argument("url"),
                        call.argument("title"), call.argument("referer")));
            } catch (RuntimeException | LinkageError failure) {
                result.error("anime_player_unavailable", "无法打开番剧播放器", null);
            }
            return;
        }
        if ("functionEvents".equals(call.method)) {
            result.success(NativeFunctionSessions.events(call.argument("session_id")));
            return;
        }
        if ("functionResult".equals(call.method)) {
            if (!(call.arguments instanceof java.util.Map)) {
                result.error("function_arguments", "Invalid function response", null);
            } else result.success(NativeFunctionSessions.result((java.util.Map<?, ?>) call.arguments));
            return;
        }
        if ("closeFunction".equals(call.method)) {
            result.success(NativeFunctionSessions.close(call.argument("session_id")));
            return;
        }
        // 每个登记方法独立返回；浏览器身份用 session/request 区分，不能用一次迟到关闭结束新会话。
        if ("openFunction".equals(call.method)) {
            try {
                if (!(call.arguments instanceof java.util.Map)) throw new IllegalArgumentException();
                result.success(NativeFunctionActivity.open(activity, (java.util.Map<?, ?>) call.arguments));
            } catch (RuntimeException failure) {
                result.error("function_unavailable", "Unable to open installed function", null);
            }
            return;
        }
        if ("nativeBrowserSupported".equals(call.method)) {
            result.success(NativeBrowserSessions.supported(activity));
            return;
        }
        if ("openNativeBrowser".equals(call.method)) {
            try {
                if (!NativeBrowserSessions.supported(activity) || !(call.arguments instanceof java.util.Map)) {
                    result.error("native_browser_unavailable", "Native browser is unavailable", null);
                } else {
                    java.util.Map<String, Object> opened = NativeBrowserSessions.open(activity, (java.util.Map<?, ?>) call.arguments);
                    nativeBrowserSessionId = (String) opened.get("session_id");
                    result.success(opened);
                }
            } catch (RuntimeException failure) {
                reportBrowserLaunchFailure(result, failure);
            } catch (LinkageError failure) {
                reportBrowserLaunchFailure(result, failure);
            }
            return;
        }
        if ("nativeBrowserState".equals(call.method)) {
            result.success(NativeBrowserSessions.state(call.argument("session_id")));
            return;
        }
        if ("closeNativeBrowser".equals(call.method)) {
            result.success(NativeBrowserSessions.close(call.argument("session_id")));
            return;
        }
        if ("cancelNativeBrowserRequest".equals(call.method)) {
            try {
                result.success(NativeBrowserSessions.cancelRequest(call.argument("client_request_id")));
            } catch (RuntimeException failure) {
                result.error("native_browser_cancel", "Unable to cancel native browser request", null);
            }
            return;
        }
        if ("embeddedBrowserSupported".equals(call.method)) {
            result.success(android.os.Build.VERSION.SDK_INT >= 24 && activity != null);
            return;
        }
        if ("composeCapabilities".equals(call.method)) {
            java.util.Map<String, Object> caps = new java.util.HashMap<>();
            caps.put("compose_primary", android.os.Build.VERSION.SDK_INT >= 33 && activity != null);
            caps.put("compose_protocol", 1);
            caps.put("compose_edge_to_edge", true);
            caps.put("compose_shell_model", true);
            result.success(caps);
            return;
        }
        if (!"setActive".equals(call.method)) {
            result.notImplemented();
            return;
        }
        active = Boolean.TRUE.equals(call.argument("active"));
        try {
            if (active) apply(); else restore();
            result.success(null);
        } catch (RuntimeException error) {
            result.error("refresh_preference", error.getMessage(), null);
        }
    }

    private static void reportBrowserLaunchFailure(MethodChannel.Result result, Throwable failure) {
        // Exception messages/stack traces can contain an Intent or search URL.
        // Keep local diagnostics useful without logging private query content.
        String reason = failure instanceof ActivityNotFoundException ? "activity_not_found"
                : failure instanceof SecurityException ? "security"
                : failure instanceof IllegalArgumentException ? "invalid_request"
                : failure instanceof LinkageError ? "linkage" : "launch_failed";
        java.util.Map<String, Object> details = new java.util.HashMap<>();
        details.put("stage", "open_activity");
        details.put("reason", reason);
        details.put("exception", failure.getClass().getSimpleName());
        Log.w("JimiBrowser", "open_activity:" + reason + ":" + failure.getClass().getSimpleName());
        result.error(failure instanceof ActivityNotFoundException
                ? "native_browser_activity_missing" : "native_browser_launch_failed",
                "Unable to open native browser", details);
    }

    @SuppressWarnings("deprecation")
    private void apply() {
        // 只选当前分辨率支持的刷新率，并保存进入前的窗口偏好；系统仍可按电量/温度限制实际刷新。
        if (activity == null || saved) return;
        Display display = activity.getWindowManager().getDefaultDisplay();
        Display.Mode current = display.getMode();
        Display.Mode[] modes = display.getSupportedModes();
        int[] widths = new int[modes.length];
        int[] heights = new int[modes.length];
        float[] rates = new float[modes.length];
        for (int i = 0; i < modes.length; i++) {
            widths[i] = modes[i].getPhysicalWidth();
            heights[i] = modes[i].getPhysicalHeight();
            rates[i] = modes[i].getRefreshRate();
        }
        requestedRate = RefreshPreference.highestAtResolution(
                current.getPhysicalWidth(), current.getPhysicalHeight(),
                current.getRefreshRate(), widths, heights, rates);
        Window window = activity.getWindow();
        WindowManager.LayoutParams params = window.getAttributes();
        originalRate = params.preferredRefreshRate;
        originalMode = params.preferredDisplayModeId;
        // Android recommends the rate-only API. The system can still cap it
        // under battery/thermal/OEM policy; we never force a resolution change.
        params.preferredDisplayModeId = 0;
        params.preferredRefreshRate = requestedRate;
        window.setAttributes(params);
        saved = true;
    }

    private void restore() {
        // 仅当窗口仍保留本插件所写偏好才恢复，避免覆盖其他组件在期间设置的更新偏好。
        if (activity != null && saved) {
            Window window = activity.getWindow();
            WindowManager.LayoutParams params = window.getAttributes();
            // Do not overwrite a newer preference made by another component.
            if (params.preferredDisplayModeId == 0
                    && params.preferredRefreshRate == requestedRate) {
                params.preferredDisplayModeId = originalMode;
                params.preferredRefreshRate = originalRate;
                window.setAttributes(params);
            }
        }
        saved = false;
    }

    @Override public void onAttachedToActivity(ActivityPluginBinding binding) {
        activity = binding.getActivity();
        if (lifeMusic != null) lifeMusic.attach(binding);
        if (floatingWindows != null) floatingWindows.attach(activity, action -> {
            if (floatingChannel != null) floatingChannel.invokeMethod("action", action);
        });
        if (active) {
            try { apply(); } catch (RuntimeException ignored) {
                // A window/OEM refresh policy must not prevent reattachment.
            }
        }
    }

    private void restoreSafely() {
        try { restore(); } catch (RuntimeException ignored) {
            // A destroyed Activity cannot keep a display preference alive.
            saved = false;
        }
    }

    @Override public void onDetachedFromActivityForConfigChanges() {
        if (lifeMusic != null) lifeMusic.detachActivity(true);
        if (floatingWindows != null) floatingWindows.detach();
        restoreSafely();
        activity = null;
    }

    @Override public void onReattachedToActivityForConfigChanges(ActivityPluginBinding binding) {
        onAttachedToActivity(binding);
    }

    @Override public void onDetachedFromActivity() {
        if (lifeMusic != null) lifeMusic.detachActivity(false);
        if (floatingWindows != null) floatingWindows.detach();
        restoreSafely();
        activity = null;
    }

    @Override public void onDetachedFromEngine(FlutterPluginBinding binding) {
        if (lifeMusic != null) lifeMusic.dispose();
        lifeMusic = null;
        if (animeCatalog != null) animeCatalog.setMethodCallHandler(null);
        animeCatalog = null;
        if (feedVideo != null) feedVideo.detach();
        feedVideo = null;
        if (floatingWindows != null) floatingWindows.shutdown();
        if (floatingChannel != null) floatingChannel.setMethodCallHandler(null);
        floatingChannel = null;
        NativeFunctionSessions.closeAll();
        // 引擎销毁是最终所有者：撤监听、结束其独立浏览会话并恢复窗口偏好，防止桥接失去清理入口。
        restoreSafely();
        active = false;
        NativeBrowserSessions.setClosedListener(null);
        if (nativeBrowserSessionId != null) {
            NativeBrowserSessions.close(nativeBrowserSessionId);
            nativeBrowserSessionId = null;
        }
        channel.setMethodCallHandler(null);
        channel = null;
    }
}
