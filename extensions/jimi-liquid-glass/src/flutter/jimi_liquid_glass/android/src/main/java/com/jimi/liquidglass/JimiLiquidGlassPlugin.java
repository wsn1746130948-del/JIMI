package com.jimi.liquidglass;

import android.app.Activity;
import android.content.ActivityNotFoundException;
import android.util.Log;
import android.view.Display;
import android.view.Window;
import android.view.WindowManager;
import io.flutter.embedding.engine.plugins.FlutterPlugin;
import io.flutter.embedding.engine.plugins.activity.ActivityAware;
import io.flutter.embedding.engine.plugins.activity.ActivityPluginBinding;
import io.flutter.plugin.common.MethodCall;
import io.flutter.plugin.common.MethodChannel;

/** Optional app-window refresh hint. No privileged settings, locks or polling. */
public final class JimiLiquidGlassPlugin
        implements FlutterPlugin, ActivityAware, MethodChannel.MethodCallHandler {
    private MethodChannel channel;
    private Activity activity;
    private String nativeBrowserSessionId;
    private boolean active;
    private boolean saved;
    private float originalRate;
    private int originalMode;
    private float requestedRate;

    @Override public void onAttachedToEngine(FlutterPluginBinding binding) {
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
        restoreSafely();
        activity = null;
    }

    @Override public void onReattachedToActivityForConfigChanges(ActivityPluginBinding binding) {
        onAttachedToActivity(binding);
    }

    @Override public void onDetachedFromActivity() {
        restoreSafely();
        activity = null;
    }

    @Override public void onDetachedFromEngine(FlutterPluginBinding binding) {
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
