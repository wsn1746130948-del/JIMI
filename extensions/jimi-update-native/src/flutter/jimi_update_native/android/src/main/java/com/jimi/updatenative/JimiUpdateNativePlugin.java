package com.jimi.updatenative;

import android.app.Activity;
import android.app.Application;
import android.app.PendingIntent;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageInfo;
import android.content.pm.PackageInstaller;
import android.content.pm.PackageManager;
import android.content.pm.Signature;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.provider.Settings;
import android.system.ErrnoException;
import android.system.Os;
import android.system.OsConstants;
import android.webkit.WebView;
import java.io.File;
import java.io.FileDescriptor;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.OutputStream;
import java.util.Arrays;
import java.util.HashMap;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.RejectedExecutionException;
import java.util.concurrent.atomic.AtomicBoolean;
import io.flutter.embedding.engine.plugins.FlutterPlugin;
import io.flutter.embedding.engine.plugins.activity.ActivityAware;
import io.flutter.embedding.engine.plugins.activity.ActivityPluginBinding;
import io.flutter.plugin.common.MethodCall;
import io.flutter.plugin.common.MethodChannel;
import io.flutter.plugin.common.PluginRegistry;

/** Standard, user-confirmed Android self-update from an app-private APK only. */
public final class JimiUpdateNativePlugin
        implements FlutterPlugin, ActivityAware, MethodChannel.MethodCallHandler, PluginRegistry.NewIntentListener {
    private final Handler main = new Handler(Looper.getMainLooper());
    private final AtomicBoolean installing = new AtomicBoolean();
    private MethodChannel channel;
    private Context context;
    private Activity activity;
    private ActivityPluginBinding activityBinding;
    private PrivateChatHost privateChat;
    private int privateConfigEpoch;
    private final Application.ActivityLifecycleCallbacks messageLifecycle = new Application.ActivityLifecycleCallbacks() {
        @Override public void onActivityStopped(Activity value) {
            if (value == activity) {
                BackgroundMessages.visible = false;
                if (privateChat != null) privateChat.stopped(value);
            }
        }
        @Override public void onActivityDestroyed(Activity value) { if (value == activity) BackgroundMessages.visible = false; }
        @Override public void onActivityCreated(Activity value, Bundle state) { }
        @Override public void onActivityStarted(Activity value) { if (value == activity) BackgroundMessages.taskRemoved = false; }
        @Override public void onActivityResumed(Activity value) {
            if (value == activity && privateChat != null) privateChat.attach(value);
        }
        @Override public void onActivityPaused(Activity value) { }
        @Override public void onActivitySaveInstanceState(Activity value, Bundle state) { }
    };
    private ExecutorService worker;
    private ExecutorService launcherWorker;
    private ExecutorService cacheWorker;
    private ExecutorService messageWorker;
    private WelcomeIntro welcome;
    private volatile int generation;

    @Override public void onAttachedToEngine(FlutterPluginBinding binding) {
        context = binding.getApplicationContext();
        privateChat = new PrivateChatHost(context);
        ((Application) context).registerActivityLifecycleCallbacks(messageLifecycle);
        worker = Executors.newSingleThreadExecutor(r -> new Thread(r, "jimi-update-native"));
        launcherWorker = Executors.newSingleThreadExecutor(r -> new Thread(r, "jimi-launcher-native"));
        cacheWorker = Executors.newSingleThreadExecutor(r -> new Thread(r, "jimi-cache-info"));
        messageWorker = Executors.newSingleThreadExecutor(r -> new Thread(r, "jimi-message-settings"));
        generation++;
        channel = new MethodChannel(binding.getBinaryMessenger(), "jimi/update_native");
        channel.setMethodCallHandler(this);
    }

    @Override public void onMethodCall(MethodCall call, MethodChannel.Result result) {
        boolean install = "install_apk".equals(call.method);
        boolean launcherCall = "launcher_icon_state".equals(call.method)
                || "set_launcher_icon".equals(call.method);
        boolean cacheCall = "cache_storage_info".equals(call.method);
        final Context app = context;
        final int requestGeneration = generation;
        if (call.method.equals("private_chat_configure") || call.method.equals("private_chat_invite")) {
            final PrivateChatHost host = privateChat;
            if (host == null || app == null) { result.success(unavailable("engine_detached")); return; }
            if (call.method.equals("private_chat_invite")) {
                Object peer = call.argument("peer");
                result.success(peer instanceof String ? host.invite((String) peer) : unavailable("invalid_arguments"));
                return;
            }
            Object server = call.argument("server_url"), owner = call.argument("account"),
                    nickname = call.argument("nickname"), friends = call.argument("friends"),
                    token = call.argument("credential");
            if (!(server instanceof String && owner instanceof String && nickname instanceof String
                    && friends instanceof Map && token instanceof String)) {
                result.success(unavailable("invalid_arguments")); return;
            }
            int revision = ++privateConfigEpoch;
            host.changingScope((String) server, (String) owner);
            try {
                messageWorker.execute(() -> {
                    String grant;
                    try {
                        grant = PrivateChatGrant.resolve(app, (String) server, (String) owner, (String) token);
                    } catch (Exception unavailable) {
                        grant = "";
                    }
                    final String resolved = grant;
                    main.post(() -> {
                        if (privateChat != host || privateConfigEpoch != revision) {
                            result.success(unavailable("configuration_changed")); return;
                        }
                        result.success(host.configure((String) server, (String) owner, (String) nickname,
                                (Map<?, ?>) friends, resolved));
                    });
                });
            } catch (RejectedExecutionException detached) { result.success(unavailable("engine_detached")); }
            return;
        }
        if (call.method.startsWith("background_messages_")) {
            if (app == null) { result.success(unavailable("engine_detached")); return; }
            if ("background_messages_open_settings".equals(call.method)) {
                try { result.success(BackgroundMessages.settings(activity, call.argument("kind"))); }
                catch (RuntimeException error) { result.success(unavailable("invalid_arguments")); }
                return;
            }
            if ("background_messages_request_permission".equals(call.method)) {
                if (activity != null && Build.VERSION.SDK_INT >= 33 && !BackgroundMessages.permission(app))
                    activity.requestPermissions(new String[]{android.Manifest.permission.POST_NOTIFICATIONS}, 8012);
                result.success(BackgroundMessages.state(app));
                return;
            }
            final ExecutorService messages = messageWorker;
            if (messages == null || messages.isShutdown()) { result.success(unavailable("engine_detached")); return; }
            try { messages.execute(() -> {
                Map<String, Object> value;
                try {
                    if ("background_messages_state".equals(call.method)) value = BackgroundMessages.state(app);
                    else if ("background_messages_pending_click".equals(call.method)) value = BackgroundMessages.pending(app);
                    else if ("background_messages_configure".equals(call.method) && call.arguments instanceof Map)
                        value = BackgroundMessages.configure(app, (Map<?, ?>) call.arguments);
                    else value = unavailable("invalid_arguments");
                } catch (IllegalArgumentException error) { value = unavailable("invalid_arguments"); }
                catch (Exception error) { value = unavailable("receiver_configuration_failed"); }
                final Map<String, Object> answer = value;
                main.post(() -> {
                    if (context != null && requestGeneration == generation) {
                        answer.put("welcome_active", welcome != null && welcome.isActive());
                        result.success(answer);
                    }
                });
            }); } catch (RejectedExecutionException detached) { result.success(unavailable("engine_detached")); }
            return;
        }
        if ("show_welcome".equals(call.method)) {
            Object path = call.argument("path"), edition = call.argument("edition"), replay = call.argument("replay");
            if (app == null || !(path instanceof String) || !(edition instanceof String) || !(replay instanceof Boolean)) {
                result.success(unavailable("invalid_arguments"));
                return;
            }
            if (welcome == null) welcome = new WelcomeIntro(app);
            result.success(welcome.show(activity, (String) path, (String) edition, (Boolean) replay));
            return;
        }
        if ("clear_browser_cache".equals(call.method)) {
            if (app == null) {
                result.success(unavailable("engine_detached"));
                return;
            }
            // WebView APIs must run on the UI thread. No URL is loaded and no
            // filesystem scan or update queue work runs in this short request.
            main.post(() -> {
                if (requestGeneration != generation || context == null) return;
                result.success(BrowserResourceCache.clear(() -> {
                    final WebView view = new WebView(app);
                    return new BrowserResourceCache.ResourceView() {
                        @Override public void clearCache(boolean disk) { view.clearCache(disk); }
                        @Override public void destroy() { view.destroy(); }
                    };
                }));
            });
            return;
        }
        // Icon selection must not wait behind an APK snapshot/session copy.
        // Separate serial queues keep both workflows ordered without UI blocking.
        final ExecutorService executor = cacheCall ? cacheWorker : launcherCall ? launcherWorker : worker;
        if (app == null || executor == null || executor.isShutdown()) {
            result.success(install ? unsupported("engine_detached") : unavailable("engine_detached"));
            return;
        }
        if (!install && !"installed_package".equals(call.method)
                && !"install_status".equals(call.method)
                && !cacheCall
                && !"launcher_icon_state".equals(call.method)
                && !"set_launcher_icon".equals(call.method)) {
            result.notImplemented();
            return;
        }
        if (install && !installing.compareAndSet(false, true)) {
            result.success(unsupported("install_in_progress"));
            return;
        }
        // Reject malformed codec values without casting user input on the UI thread.
        Object pathValue = install ? call.argument("path") : null;
        Object hashValue = install ? call.argument("expected_sha256") : null;
        boolean setIcon = "set_launcher_icon".equals(call.method);
        Object iconValue = setIcon ? call.argument("icon") : null;
        if (setIcon && (!(iconValue instanceof String)
                || !LauncherIconChoice.valid((String) iconValue))) {
            result.success(unavailable("invalid_icon"));
            return;
        }
        if (setIcon && LauncherEntryActivity.needsEntryRefresh(activity)) {
            // Do not disable the identity of a pre-upgrade task restored from
            // Recents. The user can close that task, then open the desktop entry
            // to create a stable Main task without losing the current UI here.
            result.success(unavailable("launcher_entry_refresh_required"));
            return;
        }
        if (install && (!(pathValue instanceof String) || !(hashValue instanceof String))) {
            installing.set(false);
            result.success(unsupported("invalid_arguments"));
            return;
        }
        try {
            executor.execute(() -> {
                try {
                    if (install) {
                        install(app, (String) pathValue, (String) hashValue,
                                result, requestGeneration);
                    } else {
                        Map<String, Object> value;
                        if (cacheCall) {
                            value = CacheStorageInfo.read(app.getCacheDir(), app.getExternalCacheDirs(), file -> {
                                try {
                                    return OsConstants.S_ISLNK(Os.lstat(file.getPath()).st_mode);
                                } catch (ErrnoException error) {
                                    throw new java.io.IOException("cache_metadata_unavailable", error);
                                }
                            });
                        } else if ("launcher_icon_state".equals(call.method)) {
                            value = LauncherIcons.state(app);
                        } else if (setIcon) {
                            value = LauncherIcons.select(app, (String) iconValue);
                        } else {
                            value = "installed_package".equals(call.method)
                                    ? installedPackage(app) : InstallState.read(app);
                        }
                        if (launcherCall) {
                            replyLauncher(result, value, requestGeneration);
                        } else {
                            reply(result, value, requestGeneration);
                        }
                    }
                } catch (Exception error) {
                    Map<String, Object> value = install ? unsupported(reason(error))
                            : unavailable(cacheCall ? "cache_storage_unavailable" : reason(error));
                    reply(result, value, requestGeneration);
                } finally {
                    if (install && requestGeneration == generation) installing.set(false);
                }
            });
        } catch (RejectedExecutionException error) {
            if (install) installing.set(false);
            result.success(install ? unsupported("engine_detached") : unavailable("engine_detached"));
        }
    }

    @SuppressWarnings("deprecation")
    private static Map<String, Object> installedPackage(Context app) throws Exception {
        PackageInfo info = app.getPackageManager().getPackageInfo(app.getPackageName(), 0);
        Map<String, Object> value = new HashMap<>();
        value.put("available", true);
        value.put("source_path", app.getApplicationInfo().sourceDir);
        value.put("package_name", info.packageName);
        value.put("version_name", info.versionName == null ? "" : info.versionName);
        value.put("version_code", versionCode(info));
        value.put("abi", Arrays.asList(Build.SUPPORTED_ABIS));
        return value;
    }

    private void install(Context app, String path, String hash,
            MethodChannel.Result result, int requestGeneration) throws Exception {
        hash = UpdateFiles.sha256Argument(hash);
        File dataDir = new File(app.getApplicationInfo().dataDir);
        File source = privateApk(dataDir, path);
        PackageInstaller installer = app.getPackageManager().getPackageInstaller();
        String previous = InstallState.prefs(app).getString("status", "none");
        int previousSession = InstallState.prefs(app).getInt("session_id", -1);
        if (("submitted".equals(previous) || "pending_user_action".equals(previous))
                && previousSession >= 0 && installer.getSessionInfo(previousSession) != null) {
            reply(result, unsupported("install_in_progress"), requestGeneration);
            return;
        }
        // The snapshot isolates PackageManager's parse and session write from later
        // changes to the downloaded APK. Both copies independently check the hash.
        File snapshot = File.createTempFile("jimi-update-", ".apk", app.getCacheDir());
        int sessionId = -1;
        boolean committed = false;
        try {
            FileDescriptor fd = Os.open(source.getPath(),
                    OsConstants.O_RDONLY | OsConstants.O_NOFOLLOW | OsConstants.O_CLOEXEC, 0);
            try (FileInputStream input = new FileInputStream(fd);
                    FileOutputStream out = new FileOutputStream(snapshot)) {
                if (!OsConstants.S_ISREG(Os.fstat(fd).st_mode)) {
                    throw new SecurityException("regular_apk_required");
                }
                UpdateFiles.copyVerified(input, out, hash, UpdateFiles.MAX_APK_BYTES);
                out.getFD().sync();
            }
            privateApk(dataDir, path);
            PackageInfo apk = verifiedArchive(app, snapshot);
            if (Build.VERSION.SDK_INT >= 26
                    && !app.getPackageManager().canRequestPackageInstalls()) {
                requestPermission(result, requestGeneration);
                return;
            }
            if (Thread.currentThread().isInterrupted() || requestGeneration != generation) {
                throw new IllegalStateException("engine_detached");
            }
            PackageInstaller.SessionParams params =
                    new PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL);
            params.setAppPackageName(app.getPackageName());
            params.setSize(snapshot.length());
            if (Build.VERSION.SDK_INT >= 31) {
                params.setRequireUserAction(PackageInstaller.SessionParams.USER_ACTION_REQUIRED);
            }
            sessionId = installer.createSession(params);
            try (PackageInstaller.Session session = installer.openSession(sessionId)) {
                try (OutputStream output = session.openWrite("base.apk", 0, snapshot.length())) {
                    UpdateFiles.copyVerified(snapshot, output, hash);
                    session.fsync(output);
                }
                if (Thread.currentThread().isInterrupted() || requestGeneration != generation) {
                    throw new IllegalStateException("engine_detached");
                }
                String token = UUID.randomUUID().toString();
                Intent callback = new Intent(app, InstallStatusReceiver.class)
                        .setAction(InstallState.ACTION).setPackage(app.getPackageName())
                        .putExtra(InstallState.TOKEN, token).putExtra(InstallState.SESSION, sessionId);
                int flags = PendingIntent.FLAG_UPDATE_CURRENT;
                // PackageInstaller fills in EXTRA_STATUS and EXTRA_INTENT; its
                // explicit callback must be mutable, including on Android 15+.
                if (Build.VERSION.SDK_INT >= 31) flags |= PendingIntent.FLAG_MUTABLE;
                PendingIntent pending = PendingIntent.getBroadcast(app, sessionId, callback, flags);
                InstallState.submitted(app, sessionId, token, hash,
                        app.getPackageName(), versionCode(apk));
                session.commit(pending.getIntentSender());
                committed = true;
            }
            Map<String, Object> value = new HashMap<>();
            value.put("status", "submitted");
            value.put("session_id", sessionId);
            value.put("expected_sha256", hash);
            reply(result, value, requestGeneration);
        } catch (Exception error) {
            if (sessionId >= 0 && !committed) {
                try { installer.abandonSession(sessionId); } catch (RuntimeException ignored) {}
                if (InstallState.prefs(app).getInt("session_id", -1) == sessionId) {
                    try { InstallState.changed(app, "failure", PackageInstaller.STATUS_FAILURE,
                            reason(error)); } catch (RuntimeException ignored) {}
                }
            }
            throw error;
        } finally {
            // Only this exact extension-created temporary file is removed.
            if (!snapshot.delete()) snapshot.deleteOnExit();
        }
    }

    private static File privateApk(File dataDir, String path) throws java.io.IOException {
        return UpdateFiles.privateApk(dataDir, path, file -> {
            try {
                return OsConstants.S_ISLNK(Os.lstat(file.getPath()).st_mode);
            } catch (ErrnoException error) {
                throw new java.io.IOException("path_stat_failed", error);
            }
        });
    }

    @SuppressWarnings("deprecation")
    private static PackageInfo verifiedArchive(Context app, File snapshot) throws Exception {
        PackageManager manager = app.getPackageManager();
        int flags = Build.VERSION.SDK_INT >= 28
                ? PackageManager.GET_SIGNING_CERTIFICATES : PackageManager.GET_SIGNATURES;
        PackageInfo apk = manager.getPackageArchiveInfo(snapshot.getPath(), flags);
        if (apk == null) throw new SecurityException("invalid_apk");
        if (!app.getPackageName().equals(apk.packageName)) {
            throw new SecurityException("package_name_mismatch");
        }
        PackageInfo current = manager.getPackageInfo(app.getPackageName(), flags);
        if (!compatibleSigning(current, apk)) throw new SecurityException("signature_mismatch");
        return apk;
    }

    @SuppressWarnings("deprecation")
    private static boolean compatibleSigning(PackageInfo current, PackageInfo candidate) {
        if (Build.VERSION.SDK_INT < 28) return sameSigners(current.signatures, candidate.signatures);
        if (current.signingInfo == null || candidate.signingInfo == null) return false;
        Signature[] installed = current.signingInfo.getApkContentsSigners();
        Signature[] incoming = candidate.signingInfo.getApkContentsSigners();
        if (current.signingInfo.hasMultipleSigners() || candidate.signingInfo.hasMultipleSigners()) {
            return sameSigners(installed, incoming);
        }
        if (installed == null || installed.length != 1 || incoming == null || incoming.length != 1) {
            return false;
        }
        // A forward signing-key rotation is accepted only when the new archive's
        // verified history contains the currently installed signer. The system
        // installer still validates the lineage's update capabilities in full.
        Signature[] history = candidate.signingInfo.getSigningCertificateHistory();
        if (history == null) return false;
        for (Signature signature : history) if (installed[0].equals(signature)) return true;
        return false;
    }

    private static boolean sameSigners(Signature[] first, Signature[] second) {
        if (first == null || second == null || first.length == 0 || first.length != second.length) {
            return false;
        }
        for (Signature a : first) {
            boolean found = false;
            for (Signature b : second) if (a.equals(b)) { found = true; break; }
            if (!found) return false;
        }
        return true;
    }

    @SuppressWarnings("deprecation")
    private static long versionCode(PackageInfo info) {
        return Build.VERSION.SDK_INT >= 28 ? info.getLongVersionCode() : info.versionCode;
    }

    private void requestPermission(MethodChannel.Result result, int requestGeneration) {
        main.post(() -> {
            if (requestGeneration != generation || context == null) return;
            Activity host = activity;
            if (host == null || host.isFinishing() || host.isDestroyed()) {
                result.success(unsupported("activity_unavailable"));
                return;
            }
            try {
                host.startActivity(new Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                        Uri.parse("package:" + context.getPackageName())));
                Map<String, Object> value = new HashMap<>();
                value.put("status", "permission_required");
                value.put("reason", "unknown_sources_permission");
                result.success(value);
            } catch (RuntimeException error) {
                result.success(unsupported("permission_settings_unavailable"));
            }
        });
    }

    private void reply(MethodChannel.Result result, Map<String, Object> value, int requestGeneration) {
        main.post(() -> {
            if (requestGeneration == generation && context != null) result.success(value);
        });
    }

    private void replyLauncher(MethodChannel.Result result, Map<String, Object> value,
            int requestGeneration) {
        main.post(() -> {
            if (requestGeneration != generation || context == null) return;
            value.put("splash_icon_synced", LauncherSplash.sync(activity,
                    (String) value.get("icon")));
            result.success(value);
        });
    }

    private static String reason(Exception error) {
        if (error instanceof SecurityException || error instanceof IllegalStateException) {
            String message = error.getMessage();
            if (message != null && message.matches("[a-z0-9_]{1,80}")) return message;
        }
        return error instanceof java.io.InterruptedIOException ? "update_cancelled" : "native_update_failed";
    }

    private static Map<String, Object> unsupported(String reason) {
        Map<String, Object> value = new HashMap<>();
        value.put("status", "unsupported"); value.put("reason", reason);
        return value;
    }

    private static Map<String, Object> unavailable(String reason) {
        Map<String, Object> value = new HashMap<>();
        value.put("available", false); value.put("reason", reason);
        return value;
    }

    @Override public void onAttachedToActivity(ActivityPluginBinding binding) {
        BackgroundMessages.taskRemoved = false;
        activityBinding = binding;
        binding.addOnNewIntentListener(this);
        activity = binding.getActivity();
        if (privateChat != null) privateChat.attach(activity);
        if (welcome != null) welcome.attach(activity);
        final Activity attachedActivity = activity;
        final Context app = context;
        final int requestGeneration = generation;
        final ExecutorService executor = launcherWorker;
        if (app == null || executor == null || executor.isShutdown()) return;
        try {
            executor.execute(() -> {
                try {
                    String icon = (String) LauncherIcons.state(app).get("icon");
                    main.post(() -> {
                        if (requestGeneration == generation
                                && activity == attachedActivity) {
                            LauncherSplash.sync(attachedActivity, icon);
                        }
                    });
                } catch (Exception ignored) {
                    // A host without aliases remains usable; a later successful
                    // launcher state/read will retry, without restarting it.
                }
            });
        } catch (RejectedExecutionException ignored) {
            // Engine detach raced the activity attachment.
        }
    }
    @Override public void onDetachedFromActivityForConfigChanges() {
        if (privateChat != null) privateChat.detach();
        if (activityBinding != null) activityBinding.removeOnNewIntentListener(this);
        activityBinding = null;
        BackgroundMessages.visible = false;
        if (welcome != null) welcome.detach(true);
        activity = null;
    }
    @Override public void onReattachedToActivityForConfigChanges(ActivityPluginBinding binding) {
        onAttachedToActivity(binding);
    }
    @Override public void onDetachedFromActivity() {
        if (privateChat != null) privateChat.detach();
        if (activityBinding != null) activityBinding.removeOnNewIntentListener(this);
        activityBinding = null;
        BackgroundMessages.visible = false;
        if (welcome != null) welcome.detach(false);
        activity = null;
    }

    @Override public void onDetachedFromEngine(FlutterPluginBinding binding) {
        if (privateChat != null) privateChat.dispose();
        privateChat = null;
        if (context instanceof Application) ((Application) context).unregisterActivityLifecycleCallbacks(messageLifecycle);
        if (activityBinding != null) activityBinding.removeOnNewIntentListener(this);
        activityBinding = null;
        BackgroundMessages.visible = false;
        generation++;
        if (channel != null) channel.setMethodCallHandler(null);
        channel = null;
        if (welcome != null) welcome.close(false);
        welcome = null;
        activity = null;
        context = null;
        if (worker != null) worker.shutdownNow();
        worker = null;
        if (launcherWorker != null) launcherWorker.shutdownNow();
        launcherWorker = null;
        if (cacheWorker != null) cacheWorker.shutdownNow();
        cacheWorker = null;
        if (messageWorker != null) messageWorker.shutdownNow();
        messageWorker = null;
        installing.set(false);
    }

    @Override public boolean onNewIntent(Intent intent) {
        if (!intent.getBooleanExtra(BackgroundMessages.CLICK, false)) return false;
        if (channel != null) channel.invokeMethod("background_messages_click", null);
        return true;
    }
}
