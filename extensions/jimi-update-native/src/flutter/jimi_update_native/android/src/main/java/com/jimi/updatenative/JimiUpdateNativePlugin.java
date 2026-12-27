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
import java.lang.ref.WeakReference;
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
        implements FlutterPlugin, ActivityAware, MethodChannel.MethodCallHandler, PluginRegistry.NewIntentListener,
        PluginRegistry.ActivityResultListener {
    private final Handler main = new Handler(Looper.getMainLooper());
    private static final AtomicBoolean installing = new AtomicBoolean();
    private static final AtomicBoolean resumeDeferred = new AtomicBoolean();
    private static volatile WeakReference<JimiUpdateNativePlugin> currentHost = new WeakReference<>(null);
    private MethodChannel channel;
    private Context context;
    private volatile Activity activity;
    private ActivityPluginBinding activityBinding;
    private volatile boolean hostResumed;
    private volatile int preferencesForegroundEpoch;
    private String groupExitMessage;
    private PrivateChatHost privateChat;
    private WeatherLocation weatherLocation;
    private final InstalledAppAccess installedAppAccess = new InstalledAppAccess();
    private final ChatAttachments chatAttachments = new ChatAttachments();
    private final ChatAudioPlayer chatAudio = new ChatAudioPlayer();
    private final ChatAudioPlayer assistantAudio = new ChatAudioPlayer();
    private int attachmentEpoch;
    private int privateConfigEpoch;
    private int secureGroupEpoch;
    private final Application.ActivityLifecycleCallbacks messageLifecycle = new Application.ActivityLifecycleCallbacks() {
        @Override public void onActivityStopped(Activity value) {
            if (value == activity) {
                attachmentEpoch++;
                chatAttachments.stop();
                chatAudio.stop();
                assistantAudio.stop();
                if (weatherLocation != null) weatherLocation.cancel();
                BackgroundMessages.visible = false;
                if (privateChat != null) privateChat.stopped(value);
            }
        }
        @Override public void onActivityDestroyed(Activity value) { if (value == activity) BackgroundMessages.visible = false; }
        @Override public void onActivityCreated(Activity value, Bundle state) { }
        @Override public void onActivityStarted(Activity value) { if (value == activity) BackgroundMessages.taskRemoved = false; }
        @Override public void onActivityResumed(Activity value) {
            if (value == activity) {
                hostResumed = true;
                showGroupExitIfReady();
                if (privateChat != null) privateChat.attach(value);
                resumePendingInstall();
            }
        }
        @Override public void onActivityPaused(Activity value) {
            if (value == activity) {
                hostResumed = false;
                preferencesForegroundEpoch++;
            }
        }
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
        final Context app = context;
        cacheWorker.execute(() -> LegacySpeechFiles.clean(
                app::getNoBackupFilesDir, JimiUpdateNativePlugin::isCacheLink));
        messageWorker = Executors.newSingleThreadExecutor(r -> new Thread(r, "jimi-message-settings"));
        generation++;
        channel = new MethodChannel(binding.getBinaryMessenger(), "jimi/update_native");
        channel.setMethodCallHandler(this);
    }

    @Override public void onMethodCall(MethodCall call, MethodChannel.Result result) {
        // 这里接收 Flutter 的原生方法调用。新增操作先确认是否依赖前台 Activity，再选择合适的
        // 工作线程。跨线程回调需核对请求所属的引擎代次，防止把旧页面的结果交给新宿主。
        boolean install = "install_apk".equals(call.method);
        boolean launcherCall = "launcher_icon_state".equals(call.method)
                || "set_launcher_icon".equals(call.method);
        boolean cacheCall = "cache_storage_info".equals(call.method);
        final Context app = context;
        final int requestGeneration = generation;
        if ("minimind_generate".equals(call.method)) {
            Object path = call.argument("model_path"), prompt = call.argument("prompt"), seed = call.argument("seed");
            Object prefix = call.argument("prefix");
            Object choices = call.argument("choices");
            if (app == null || !(path instanceof String) || !(prompt instanceof String) || !(seed instanceof Integer)
                    || (prefix != null && !(prefix instanceof String)) || (choices != null && !(choices instanceof java.util.List))) {
                result.success(unavailable("invalid_arguments"));
                return;
            }
            LocalQuestionGenerator.generate(app, (String) path, (String) prompt, (Integer) seed,
                    prefix == null ? "" : (String) prefix, choices == null ? java.util.Collections.emptyList() : (java.util.List<?>) choices, answer ->
                main.post(() -> {
                    if (generation == requestGeneration) {
                        result.success(answer);
                    }
                }));
            return;
        }
        if ("app_usage_status".equals(call.method)) {
            result.success(java.util.Collections.singletonMap("status", AppUsagePreferences.status(app)));
            return;
        }
        if ("installed_app_access_status".equals(call.method)) {
            Activity host = activity;
            result.success(java.util.Collections.singletonMap("status", InstalledAppAccess.status(host != null ? host : app)));
            return;
        }
        if ("request_installed_app_access".equals(call.method)) {
            Activity host = Boolean.TRUE.equals(call.argument("consent")) ? foregroundHost() : null;
            installedAppAccess.request(host, result);
            return;
        }
        if ("open_installed_app_settings".equals(call.method)) {
            result.success(java.util.Collections.singletonMap("opened",
                    AppUsagePreferences.openInstalledSettings(foregroundHost())));
            return;
        }
        if ("open_app_usage_settings".equals(call.method)) {
            result.success(java.util.Collections.singletonMap("opened",
                    AppUsagePreferences.openSettings(foregroundHost())));
            return;
        }
        boolean installedApps = "installed_app_preferences".equals(call.method);
        if (installedApps || "app_usage_preferences".equals(call.method)) {
            // 应用列表和使用统计共用调用入口，只有使用统计需要授权起始时间。排队执行前和
            // 回到主线程后分别检查前台代次，防止退到后台或切换宿主后继续沿用之前的请求。
            final Activity host = foregroundHost();
            final int foregroundEpoch = preferencesForegroundEpoch;
            final ExecutorService queue = messageWorker;
            Object since = call.argument("since_ms");
            final Map<?, ?> unavailable = unavailable("unavailable");
            if (app == null || host == null || queue == null
                    || !Boolean.TRUE.equals(call.argument("consent"))
                    || (!installedApps && !(since instanceof Integer || since instanceof Long))) {
                result.success(unavailable);
                return;
            }
            final long consentSince = installedApps ? 0 : ((Number) since).longValue();
            final boolean recentOnly = Boolean.TRUE.equals(call.argument("recent_only"));
            try {
                queue.execute(() -> {
                    boolean active = requestGeneration == generation && activity == host
                            && preferencesForegroundEpoch == foregroundEpoch;
                    Map<?, ?> response = unavailable;
                    if (active && installedApps) {
                        Map<String, Double> scores = AppUsagePreferences.installed(app);
                        if (scores != null) response = java.util.Collections.singletonMap("scores", scores);
                    } else if (active) {
                        response = AppUsagePreferences.read(app, consentSince, recentOnly);
                    }
                    final Map<?, ?> answer = response;
                    main.post(() -> result.success(requestGeneration == generation && foregroundHost() == host
                            && preferencesForegroundEpoch == foregroundEpoch
                            ? answer : unavailable));
                });
            } catch (RejectedExecutionException detached) {
                result.success(unavailable);
            }
            return;
        }
        if ("secure_groups".equals(call.method)) {
            Object action = call.argument("action"), scope = call.argument("scope");
            if ("supported".equals(action)) {
                result.success(java.util.Collections.singletonMap("available", Build.VERSION.SDK_INT >= 26)); return;
            }
            if ("residue-scan".equals(action) || "residue-clean".equals(action)) {
                final String owner = call.argument("scope"), ticket = call.argument("ticket");
                if (app == null || worker == null || activity == null || !activity.hasWindowFocus() || Build.VERSION.SDK_INT < 26
                        || ("residue-clean".equals(action) && (ticket == null || !ticket.matches("[0-9a-f]{64}")))) {
                    result.success(unavailable("invalid_arguments")); return;
                }
                try { worker.execute(() -> {
                    try {
                        Map<String,Object> answer = SecureGroupResidue.inspect(app, owner, "residue-clean".equals(action) ? ticket : null,
                                call.argument("login_scope"), call.argument("legacy_owner"));
                        main.post(() -> result.success(answer));
                    } catch (Exception inaccessible) { main.post(() -> result.success(unavailable("storage_unavailable"))); }
                }); } catch (RejectedExecutionException detached) { result.success(unavailable("engine_detached")); }
                return;
            }
            if ("sweep".equals(action) && scope instanceof String && ((String)scope).matches("[0-9a-f]{64}")
                    && app != null && worker != null && Build.VERSION.SDK_INT >= 26) {
                try { worker.execute(() -> {
                    boolean ok = true;
                    try { SecureGroupWire.sweep(app,call.argument("endpoint"),(String)scope); }
                    catch (Exception unavailable) { ok = false; }
                    final boolean swept = ok;
                    main.post(() -> result.success(java.util.Collections.singletonMap("available", swept)));
                }); } catch (RejectedExecutionException detached) { result.success(unavailable("engine_detached")); }
                return;
            }
            final int epoch = ++secureGroupEpoch;
            groupExitMessage = null;
            if ("cancel".equals(action)) {
                SecureGroupActivity.lockActive();
                result.success(java.util.Collections.singletonMap("available", true)); return;
            }
            final Activity host = activity;
            if (!(scope instanceof String) || !((String) scope).matches("[0-9a-f]{64}") || app == null || worker == null) {
                result.success(unavailable("invalid_arguments")); return;
            }
            if ("erase".equals(action)) {
                SecureGroupActivity.lockActive();
                SecureGroupFiles.forget((String)scope);
            } else if (!"open".equals(action) || host == null || Build.VERSION.SDK_INT < 26) {
                result.success(unavailable("invalid_arguments")); return;
            }
            SecureGroupAppearance appearance = SecureGroupAppearance.from(call.argument("appearance"));
            try { worker.execute(() -> {
                try {
                    if ("erase".equals(action)) {
                        try { SecureGroupWire.erase((String) scope); }
                        finally { SecureGroupRooms.eraseLogin(app,(String)scope); }
                        main.post(() -> result.success(java.util.Collections.singletonMap("available", true)));
                    } else {
                        String account = call.argument("account");
                        if (account == null || !account.matches("[0-9a-f]{64}")) throw new IllegalArgumentException();
                        SecureGroupWire lease = SecureGroupWire.authorize(app,call.argument("endpoint"),
                                call.argument("phone"), call.argument("password"), (String) scope, call.argument("previous_key"));
                        final String faceOwner;
                        try { faceOwner = SecureGroupResidue.remember(app, account, (String) scope, call.argument("legacy_owner")); }
                        catch (Exception storageFailure) { lease.release(); throw storageFailure; }
                        main.post(() -> {
                            if (epoch != secureGroupEpoch || generation != requestGeneration
                                    || host != activity || host.isFinishing() || !host.hasWindowFocus()) {
                                lease.release(); result.success(unavailable("activity_changed")); return;
                            }
                            try {
                                SecureGroupActivity.launch(host, faceOwner, (String) scope, lease, appearance);
                                result.success(java.util.Collections.singletonMap("available", true));
                            } catch (RuntimeException unavailable) {
                                lease.release(); result.success(unavailable("activity_changed"));
                            }
                        });
                    }
                } catch (SecureGroupWire.Failure rejected) {
                    Map<String,Object> reply = new HashMap<>();
                    reply.put("available", false); reply.put("reason", rejected.reason);
                    reply.put("previous_key", rejected.previousKey);
                    main.post(() -> result.success(reply));
                } catch (Exception rejected) { main.post(() -> result.success(unavailable("vault_unavailable"))); }
            }); } catch (RejectedExecutionException detached) { result.success(unavailable("engine_detached")); }
            return;
        }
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
            final ExecutorService settings = messageWorker;
            if (app == null || settings == null || !(scope instanceof String) || !((String) scope).matches("[0-9a-f]{64}")
                    || !(token instanceof String) || ((String) token).length() > 2048
                    || !("load".equals(action) || "clear".equals(action) || "save".equals(action))) {
                result.success(unavailable("invalid_arguments")); return;
            }
            try { settings.execute(() -> {
                android.content.SharedPreferences prefs = app.getSharedPreferences("jimi_oxygen_access", Context.MODE_PRIVATE);
                String grant = "";
                boolean available = true;
                try {
                    if ("save".equals(action) && !((String) token).isEmpty()) {
                        String wrapped = BackgroundMessages.encrypt((String) token, "jimi-oxygen", (String) scope);
                        available = prefs.edit().putString((String) scope, wrapped).commit();
                    } else if ("clear".equals(action)) {
                        available = prefs.edit().remove((String) scope).commit();
                    } else if (prefs.contains((String) scope)) {
                        grant = BackgroundMessages.decrypt(prefs.getString((String) scope, ""), "jimi-oxygen", (String) scope);
                    }
                } catch (Exception temporarilyUnavailable) {
                    // The keystore can be busy during startup. A failed read must not erase a valid login.
                    available = false;
                }
                Map<String, Object> answer = new HashMap<>();
                answer.put("token", grant);
                answer.put("available", available);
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
        if ("assistant_audio".equals(call.method)) {
            Object action = call.argument("action"), path = call.argument("path");
            if (!(action instanceof String) || !(path instanceof String)) {
                result.success(unavailable("invalid_arguments")); return;
            }
            if ("open".equals(action)) {
                if (foregroundHost() == null) { result.success(unavailable("activity_changed")); return; }
                result.success(assistantAudio.open(app, (String) path));
            } else if (!assistantAudio.owns((String) path)) {
                result.success(unavailable("clip_finished"));
            } else if ("state".equals(action)) {
                result.success(assistantAudio.state());
            } else {
                result.success(assistantAudio.command((String) action, 0));
            }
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
            releaseInstallLatch();
            result.success(unsupported("invalid_arguments"));
            return;
        }
        try {
            executor.execute(() -> {
                try {
                    if (install) {
                        install(app, (String) pathValue, (String) hashValue,
                                result, requestGeneration, null);
                    } else {
                        Map<String, Object> value;
                        if (cacheCall) {
                            value = CacheStorageInfo.read(app.getCacheDir(), app.getExternalCacheDirs(),
                                    JimiUpdateNativePlugin::isCacheLink);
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
                    if (install && requestGeneration == generation) {
                        try { InstallState.changed(app, "failure", PackageInstaller.STATUS_FAILURE, reason(error)); }
                        catch (RuntimeException ignored) { }
                    }
                    Map<String, Object> value = install ? unsupported(reason(error))
                            : unavailable(cacheCall ? "cache_storage_unavailable" : reason(error));
                    reply(result, value, requestGeneration);
                } finally {
                    if (install) releaseInstallLatch();
                }
            });
        } catch (RejectedExecutionException error) {
            if (install) releaseInstallLatch();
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
            MethodChannel.Result result, int requestGeneration, InstallState.PendingInstall pending) throws Exception {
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
                // 系统设置可能让原 Activity 销毁。跳转前保存原文件路径和摘要，恢复时由
                // resumePendingInstall 重新校验文件。不能依赖临时快照继续存在，也不要再次自动弹设置页。
                if (pending == null) {
                    pending = InstallState.awaitingPermission(app, source.getCanonicalPath(), hash);
                    requestPermission(result, requestGeneration, pending);
                } else {
                    InstallState.pendingResult(app, pending, "permission_required", "unknown_sources_permission");
                }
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
                PendingIntent installCallback = PendingIntent.getBroadcast(app, sessionId, callback, flags);
                InstallState.submitted(app, sessionId, token, hash,
                        app.getPackageName(), versionCode(apk));
                // 审阅说明：submitted 仅表示交给系统安装器，最终成功仍取决于用户确认和状态广播。
                session.commit(installCallback.getIntentSender());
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

    private static boolean isCacheLink(File file) throws java.io.IOException {
        try {
            return OsConstants.S_ISLNK(Os.lstat(file.getPath()).st_mode);
        } catch (ErrnoException error) {
            throw new java.io.IOException("cache_metadata_unavailable", error);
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

    /** Continue only a previously verified, user-initiated install from this host. */
    void resumePendingInstall() {
        final Context app = context;
        final Activity host = activity;
        final ExecutorService executor = worker;
        final int requestGeneration = generation;
        if (app == null || host == null || !hostResumed || host.isFinishing() || host.isDestroyed()
                || executor == null || executor.isShutdown()) return;
        try {
            if (Build.VERSION.SDK_INT >= 26 && !app.getPackageManager().canRequestPackageInstalls()) return;
        } catch (RuntimeException unavailable) {
            return;
        }
        // 从设置返回和重新绑定宿主都可能要求恢复安装。若上一任务仍占用安装标志，先记录
        // 一次待处理请求。释放标志时统一补试，防止重复提交或恰好错过这次恢复。
        if (!installing.compareAndSet(false, true)) {
            resumeDeferred.set(true);
            // Cover release racing between the failed CAS and the flag write.
            if (!installing.get() && resumeDeferred.getAndSet(false)) postInstallResume();
            return;
        }
        try {
            executor.execute(() -> {
                InstallState.PendingInstall pending = null;
                try {
                    if (requestGeneration != generation || activity != host || !hostResumed) return;
                    pending = InstallState.claimPending(app);
                    if (pending == null) return;
                    // Re-run the complete file/hash/package/signature validation.
                    // The permission screen owns no Activity or MethodChannel result here.
                    install(app, pending.path, pending.hash, null, requestGeneration, pending);
                } catch (Exception error) {
                    if (pending != null) {
                        try {
                            boolean detached = requestGeneration != generation || Thread.currentThread().isInterrupted();
                            InstallState.pendingResult(app, pending,
                                    detached ? "permission_required" : "failure",
                                    detached ? null : reason(error));
                        } catch (RuntimeException ignored) { }
                    }
                } finally {
                    releaseInstallLatch();
                }
            });
        } catch (RejectedExecutionException detached) {
            releaseInstallLatch();
        }
    }

    private void releaseInstallLatch() {
        installing.set(false);
        JimiUpdateNativePlugin current = currentHost.get();
        boolean deferred = resumeDeferred.getAndSet(false);
        if (current != null && (deferred || current != this)) {
            // A replacement engine may have resumed while the old worker was
            // still validating. Retry once after that worker relinquishes ownership.
            current.main.post(current::resumePendingInstall);
        }
    }

    private void postInstallResume() {
        JimiUpdateNativePlugin current = currentHost.get();
        if (current != null) current.main.post(current::resumePendingInstall);
    }

    private void requestPermission(MethodChannel.Result result, int requestGeneration,
            InstallState.PendingInstall pending) {
        main.post(() -> {
            if (requestGeneration != generation || context == null) return;
            if (!pending.id.equals(InstallState.prefs(context).getString("pending_id", ""))) {
                result.success(unsupported("install_superseded"));
                return;
            }
            Activity host = activity;
            if (host == null || host.isFinishing() || host.isDestroyed()) {
                InstallState.pendingResult(context, pending, "failure", "activity_unavailable");
                result.success(unsupported("activity_unavailable"));
                return;
            }
            try {
                host.startActivity(new Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                        Uri.parse("package:" + context.getPackageName())));
                Map<String, Object> value = new HashMap<>();
                value.put("status", "permission_required");
                value.put("reason", "unknown_sources_permission");
                value.put("permission_resume_supported", true);
                result.success(value);
            } catch (RuntimeException error) {
                InstallState.pendingResult(context, pending, "failure", "permission_settings_unavailable");
                result.success(unsupported("permission_settings_unavailable"));
            }
        });
    }

    private void reply(MethodChannel.Result result, Map<String, Object> value, int requestGeneration) {
        if (result == null) return;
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

    @Override public boolean onActivityResult(int requestCode, int resultCode, Intent data) {
        if (requestCode != SecureGroupActivity.REQUEST_GROUP_WINDOW) return false;
        if (resultCode == Activity.RESULT_FIRST_USER && data != null) {
            groupExitMessage = data.getStringExtra(SecureGroupActivity.EXIT_REASON);
            showGroupExitIfReady();
        }
        return true;
    }

    private void showGroupExitIfReady() {
        Activity host = activity;
        if (groupExitMessage == null || !hostResumed || host == null || host.isFinishing() || host.isDestroyed()) return;
        String reason = groupExitMessage;
        groupExitMessage = null;
        new android.app.AlertDialog.Builder(host)
                .setTitle("加密群提示").setMessage(reason)
                .setPositiveButton("我知道了", null).show();
    }

    /** An engine can attach after onResume; a transient dialog can also temporarily take window focus. */
    private Activity foregroundHost() {
        Activity host = activity;
        if (host == null || host.isFinishing() || host.isDestroyed()) return null;
        boolean foreground = hostResumed || host.hasWindowFocus() || (host instanceof androidx.lifecycle.LifecycleOwner
                && ((androidx.lifecycle.LifecycleOwner) host).getLifecycle().getCurrentState()
                .isAtLeast(androidx.lifecycle.Lifecycle.State.RESUMED));
        return foreground ? host : null;
    }

    private void unbindInstalledAppAccess() {
        if (activityBinding != null) activityBinding.removeRequestPermissionsResultListener(installedAppAccess);
        installedAppAccess.detach();
    }

    @Override public void onAttachedToActivity(ActivityPluginBinding binding) {
        BackgroundMessages.taskRemoved = false;
        activityBinding = binding;
        binding.addOnNewIntentListener(this);
        binding.addActivityResultListener(this);
        // 权限回调挂在当前 Activity 上，不能只在引擎初始化时注册一次。若增加新的权限处理器，
        // 记得同步检查配置变化和正常退出两条解绑路径，避免旧页面持有下一次请求。
        binding.addRequestPermissionsResultListener(installedAppAccess);
        if (weatherLocation != null) binding.addRequestPermissionsResultListener(weatherLocation);
        activity = binding.getActivity();
        hostResumed = activity.hasWindowFocus();
        currentHost = new WeakReference<>(this);
        resumePendingInstall();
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
        unbindInstalledAppAccess();
        if (activityBinding != null) activityBinding.removeActivityResultListener(this);
        if (weatherLocation != null) {
            weatherLocation.cancel();
            if (activityBinding != null) activityBinding.removeRequestPermissionsResultListener(weatherLocation);
        }
        attachmentEpoch++;
        chatAttachments.stop();
        chatAudio.stop();
        assistantAudio.stop();
        if (privateChat != null) privateChat.detach();
        if (activityBinding != null) activityBinding.removeOnNewIntentListener(this);
        activityBinding = null;
        hostResumed = false;
        BackgroundMessages.visible = false;
        if (welcome != null) welcome.detach(true);
        activity = null;
    }
    @Override public void onReattachedToActivityForConfigChanges(ActivityPluginBinding binding) {
        onAttachedToActivity(binding);
    }
    @Override public void onDetachedFromActivity() {
        unbindInstalledAppAccess();
        if (activityBinding != null) activityBinding.removeActivityResultListener(this);
        groupExitMessage = null;
        if (weatherLocation != null) {
            weatherLocation.cancel();
            if (activityBinding != null) activityBinding.removeRequestPermissionsResultListener(weatherLocation);
        }
        attachmentEpoch++;
        chatAttachments.stop();
        chatAudio.stop();
        assistantAudio.stop();
        if (privateChat != null) privateChat.detach();
        if (activityBinding != null) activityBinding.removeOnNewIntentListener(this);
        activityBinding = null;
        hostResumed = false;
        BackgroundMessages.visible = false;
        if (welcome != null) welcome.detach(false);
        activity = null;
    }

    // 审阅说明：先失效回调代次并释放界面资源，再解绑平台通道/生命周期监听并中断所有工作队列。
    @Override public void onDetachedFromEngine(FlutterPluginBinding binding) {
        unbindInstalledAppAccess();
        if (activityBinding != null) activityBinding.removeActivityResultListener(this);
        groupExitMessage = null;
        if (weatherLocation != null) {
            if (activityBinding != null) activityBinding.removeRequestPermissionsResultListener(weatherLocation);
            weatherLocation.dispose();
            weatherLocation = null;
        }
        attachmentEpoch++;
        chatAttachments.stop();
        chatAudio.stop();
        assistantAudio.stop();
        if (privateChat != null) privateChat.dispose();
        privateChat = null;
        if (context instanceof Application) ((Application) context).unregisterActivityLifecycleCallbacks(messageLifecycle);
        if (activityBinding != null) activityBinding.removeOnNewIntentListener(this);
        activityBinding = null;
        hostResumed = false;
        if (currentHost.get() == this) currentHost.clear();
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
    }

    @Override public boolean onNewIntent(Intent intent) {
        if (!intent.getBooleanExtra(BackgroundMessages.CLICK, false)) return false;
        if (channel != null) channel.invokeMethod("background_messages_click", null);
        return true;
    }
}
