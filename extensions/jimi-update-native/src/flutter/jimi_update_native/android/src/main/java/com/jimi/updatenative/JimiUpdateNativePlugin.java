// 维护说明（职责与约束）
// Android 系统能力桥：安装包元数据、签名检查、安装确认、启动图标、后台消息和附件操作。
// 耗时文件校验与复制安排在工作线程，界面与权限操作回到主线程；结果受连接代次保护。
// 安装前检查包身份与签名兼容，MethodChannel 参数仍需校验，不能因为来自本应用就信任任意路径。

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
    private WeatherLocation weatherLocation;
    private final ChatAttachments chatAttachments = new ChatAttachments();
    private final ChatAudioPlayer chatAudio = new ChatAudioPlayer();
    private int attachmentEpoch;
    private int privateConfigEpoch;
    private final Application.ActivityLifecycleCallbacks messageLifecycle = new Application.ActivityLifecycleCallbacks() {
        @Override public void onActivityStopped(Activity value) {
            if (value == activity) {
                attachmentEpoch++;
                chatAttachments.stop();
                chatAudio.stop();
                if (weatherLocation != null) weatherLocation.cancel();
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

    // 审阅说明：引擎拥有四条独立串行队列；安装、大文件统计和消息设置互不阻塞 UI 主线程。
    @Override public void onAttachedToEngine(FlutterPluginBinding binding) {
        context = binding.getApplicationContext();
        privateChat = new PrivateChatHost(context);
        weatherLocation = new WeatherLocation(context);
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
        if ("weather_location".equals(call.method)) {
            if (weatherLocation == null) result.success(unavailable("engine_detached"));
            else weatherLocation.request(activity, Boolean.TRUE.equals(call.argument("request_permission")), result);
            return;
        }
        if ("weather_location_cancel".equals(call.method)) {
            if (weatherLocation != null) weatherLocation.cancel();
            result.success(java.util.Collections.singletonMap("available", true));
            return;
        }
        if ("weather_location_settings".equals(call.method)) {
            result.success(WeatherLocation.settings(activity, Boolean.TRUE.equals(call.argument("location_service"))));
            return;
        }
        if ("oxygen_grant".equals(call.method)) {
            Object scope = call.argument("scope"), action = call.argument("action"), token = call.argument("token");
            if (app == null || worker == null || !(scope instanceof String) || !((String) scope).matches("[0-9a-f]{64}")
                    || !(token instanceof String) || ((String) token).length() > 2048
                    || !("load".equals(action) || "clear".equals(action) || "save".equals(action))) {
                result.success(unavailable("invalid_arguments")); return;
            }
            try { worker.execute(() -> {
                android.content.SharedPreferences prefs = app.getSharedPreferences("jimi_oxygen_access", Context.MODE_PRIVATE);
                String grant = "";
                try {
                    if ("save".equals(action) && !((String) token).isEmpty()) {
                        String wrapped = BackgroundMessages.encrypt((String) token, "jimi-oxygen", (String) scope);
                        prefs.edit().clear().putString((String) scope, wrapped).commit();
                    } else if ("clear".equals(action)) {
                        prefs.edit().remove((String) scope).commit();
                    } else if (prefs.contains((String) scope)) {
                        grant = BackgroundMessages.decrypt(prefs.getString((String) scope, ""), "jimi-oxygen", (String) scope);
                    }
                } catch (Exception unavailable) {
                    prefs.edit().remove((String) scope).commit();
                }
                Map<String, Object> answer = new HashMap<>();
                answer.put("token", grant);
                main.post(() -> result.success(generation == requestGeneration ? answer : unavailable("engine_detached")));
            }); } catch (RejectedExecutionException detached) { result.success(unavailable("engine_detached")); }
            return;
        }
        if ("chat_attachment_stop".equals(call.method)) {
            attachmentEpoch++;
            chatAttachments.stop();
            result.success(ChatAttachments.answer(true, ""));
            return;
        }
        if ("chat_attachment_open".equals(call.method)) {
            Object path = call.argument("path"), mime = call.argument("mime"), title = call.argument("title");
            final Activity host = activity;
            // 审阅说明：每次打开附件生成新代次；停止、切 Activity 或更新请求使后台完成的旧副本失效。
            final int openEpoch = ++attachmentEpoch;
            if (app == null || host == null || !(path instanceof String) || !(mime instanceof String)
                    || !(title instanceof String) || worker == null) {
                result.success(unavailable("invalid_arguments")); return;
            }
            try { worker.execute(() -> {
                File staged;
                try { staged = ChatAttachments.stage(app, (String) path, (String) title); }
                catch (Exception error) { main.post(() -> result.success(unavailable("attachment_unavailable"))); return; }
                main.post(() -> {
                    if (context == null || generation != requestGeneration || activity != host || attachmentEpoch != openEpoch) {
                        staged.delete(); result.success(unavailable("activity_changed")); return;
                    }
                    result.success(chatAttachments.open(host, staged, (String) mime, (String) title));
                });
            }); } catch (RejectedExecutionException detached) { result.success(unavailable("engine_detached")); }
            return;
        }
        if ("chat_audio_state".equals(call.method)) {
            result.success(chatAudio.state());
            return;
        }
        if ("chat_audio_open".equals(call.method)) {
            Object path = call.argument("path");
            if (!(path instanceof String)) { result.success(unavailable("invalid_arguments")); return; }
            // 网页与语音播放共用同一附件代次：切 Activity 或停止后迟到调用不得再起播放。
            final int audioEpoch = attachmentEpoch;
            result.success(chatAudio.open(app, (String) path));
            if (attachmentEpoch != audioEpoch) chatAudio.stop();
            return;
        }
        if ("chat_audio_command".equals(call.method)) {
            Object action = call.argument("action"), position = call.argument("position");
            if (!(action instanceof String)
                    || (position != null && !(position instanceof Integer))) {
                result.success(unavailable("invalid_arguments")); return;
            }
            result.success(chatAudio.command((String) action, position instanceof Integer ? (Integer) position : 0));
            return;
        }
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
            // 审阅说明：账号/服务器切换立即关闭旧密聊，不等新凭据获取完成才隔离旧会话。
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
        // 审阅说明：原子标记限制同时一次安装准备；系统尚存的 session 还会在工作线程内再次检查。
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
        // 审阅说明：安装读取自己的临时快照，校验与系统解析使用同一字节版本，防止下载文件被并发替换。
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
                // 审阅说明：复制期间同时检查最大体积和预期摘要；O_NOFOLLOW 与 fstat 拒绝末端链接及非普通文件。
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
                // 审阅说明：submitted 仅表示交给系统安装器，最终成功仍取决于用户确认和状态广播。
                session.commit(pending.getIntentSender());
                committed = true;
            }
            Map<String, Object> value = new HashMap<>();
            value.put("status", "submitted");
            value.put("session_id", sessionId);
            value.put("expected_sha256", hash);
            reply(result, value, requestGeneration);
        } catch (Exception error) {
            // 审阅说明：未提交的 session 失败时主动 abandon；已经提交的系统流程交给回调完成。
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
    // 审阅说明：应用包名与签名身份都必须兼容；单签名轮换允许候选证书历史包含现有签名者。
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
        if (weatherLocation != null) binding.addRequestPermissionsResultListener(weatherLocation);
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
    // 审阅说明：配置重建也终止附件与密聊 UI，欢迎页可保留可恢复状态；不把 Activity 引用留给新宿主。
    @Override public void onDetachedFromActivityForConfigChanges() {
        if (weatherLocation != null) {
            weatherLocation.cancel();
            if (activityBinding != null) activityBinding.removeRequestPermissionsResultListener(weatherLocation);
        }
        attachmentEpoch++;
        chatAttachments.stop();
        chatAudio.stop();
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
        if (weatherLocation != null) {
            weatherLocation.cancel();
            if (activityBinding != null) activityBinding.removeRequestPermissionsResultListener(weatherLocation);
        }
        attachmentEpoch++;
        chatAttachments.stop();
        chatAudio.stop();
        if (privateChat != null) privateChat.detach();
        if (activityBinding != null) activityBinding.removeOnNewIntentListener(this);
        activityBinding = null;
        BackgroundMessages.visible = false;
        if (welcome != null) welcome.detach(false);
        activity = null;
    }

    // 审阅说明：先失效回调代次并释放界面资源，再解绑平台通道/生命周期监听并中断所有工作队列。
    @Override public void onDetachedFromEngine(FlutterPluginBinding binding) {
        if (weatherLocation != null) {
            if (activityBinding != null) activityBinding.removeRequestPermissionsResultListener(weatherLocation);
            weatherLocation.dispose();
            weatherLocation = null;
        }
        attachmentEpoch++;
        chatAttachments.stop();
        chatAudio.stop();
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
