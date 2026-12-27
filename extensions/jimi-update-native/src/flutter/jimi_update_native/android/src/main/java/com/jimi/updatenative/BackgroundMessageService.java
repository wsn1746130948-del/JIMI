// 维护说明（职责与约束）
// 独立于 Flutter 引擎的后台收信服务，使用有界 HTTP 等待接收消息。
// generation、账号和服务器共同标识一次收信会话；旧请求结束后先检查身份再发通知或保存游标。
// 持续服务通知是系统要求的低打扰标记，新消息使用独立通知渠道；销毁时中断连接并停止工作线程。

package com.jimi.updatenative;

import android.app.Notification;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.ServiceInfo;
import android.os.Build;
import android.os.IBinder;
import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import org.json.JSONArray;
import org.json.JSONObject;

/** One bounded HTTP wait, with no Flutter engine, renderer, timers or audio. */
public final class BackgroundMessageService extends Service {
    static final int SERVICE_ID = 700120;
    static final String STOP = "com.jimi.background.STOP";
    private final ExecutorService worker = Executors.newSingleThreadExecutor(r -> new Thread(r, "jimi-message-receiver"));
    private volatile boolean stopped;
    private volatile HttpURLConnection connection;
    private volatile Thread receiverThread;
    private static volatile BackgroundMessageService active;
    private boolean started;

    @Override public int onStartCommand(Intent intent, int flags, int startId) {
        if (intent != null && STOP.equals(intent.getAction())) {
            BackgroundMessages.stop(this, false, "user_stopped");
            stopSelf();
            return START_NOT_STICKY;
        }
        if (!BackgroundMessages.prefs(this).getBoolean("enabled", false) || !BackgroundMessages.permission(this)) {
            stopSelf();
            return START_NOT_STICKY;
        }
        // Visibility changes and overlapping starts reuse the existing foreground
        // service. Reposting its notification can produce banners on vendor ROMs.
        // 审阅说明：重叠启动复用已有收信线程，避免重复长轮询或反复刷新常驻通知。
        if (started) return START_STICKY;
        BackgroundMessages.channels(this);
        // 前台服务状态通知与收件通知由不同路径创建。要改来信的声音、点击目标或内容，
        // 先看 notifyMessage，服务启动时调用的 status 仅用于前台服务自身。
        Notification notice = status();
        try {
            if (Build.VERSION.SDK_INT >= 34) startForeground(SERVICE_ID, notice, ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE);
            else startForeground(SERVICE_ID, notice);
        } catch (RuntimeException blocked) {
            BackgroundMessages.prefs(this).edit().putString("reason", "foreground_service_unavailable").apply();
            stopSelf();
            return START_NOT_STICKY;
        }
        BackgroundMessages.running = true;
        active = this;
        if (!started) {
            started = true;
            worker.execute(this::receive);
        }
        return START_STICKY;
    }

    private int icon() {
        int icon = getResources().getIdentifier("ic_stat_jimi_message", "drawable", getPackageName());
        return icon == 0 ? android.R.drawable.stat_notify_chat : icon;
    }

    private Notification.Builder builder(String channel) {
        return Build.VERSION.SDK_INT >= 26 ? new Notification.Builder(this, channel) : new Notification.Builder(this);
    }

    private Notification status() {
        Intent stop = new Intent(this, BackgroundMessageService.class).setAction(STOP);
        PendingIntent stopAction = PendingIntent.getService(this, 0, stop, PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
        Notification.Builder marker = builder(BackgroundMessages.ONGOING).setSmallIcon(icon()).setContentTitle("JIMI")
                .setContentText("后台消息服务已开启").setOngoing(true).setOnlyAlertOnce(true)
                .setDefaults(0).setSound(null).setVibrate(null).setShowWhen(false)
                .setCategory(Notification.CATEGORY_SERVICE).setPriority(Notification.PRIORITY_LOW)
                .addAction(new Notification.Action.Builder(null, "停止收信", stopAction).build());
        if (Build.VERSION.SDK_INT >= 26) marker.setBadgeIconType(Notification.BADGE_ICON_NONE);
        if (Build.VERSION.SDK_INT >= 31)
            marker.setForegroundServiceBehavior(Notification.FOREGROUND_SERVICE_DEFERRED);
        return marker.build();
    }

    // 审阅说明：账号、服务器与 generation 必须同时匹配，旧响应不能给新账号发通知或推进新游标。
    private boolean current(long epoch, String account, String server) {
        SharedPreferences p = BackgroundMessages.prefs(this);
        return !stopped && epoch == BackgroundMessages.generation && p.getBoolean("enabled", false)
                && account.equals(p.getString("phone", "")) && server.equals(p.getString("base_url", ""));
    }

    private void receive() {
        receiverThread = Thread.currentThread();
        try {
            while (!stopped && BackgroundMessages.prefs(this).getBoolean("enabled", false)
                    && !BackgroundMessages.paused(BackgroundMessages.prefs(this)) && BackgroundMessages.permission(this)) {
                final long epoch;
                final String account, server, token;
                synchronized (BackgroundMessages.LOCK) {
                    final SharedPreferences p = BackgroundMessages.prefs(this);
                    epoch = BackgroundMessages.generation;
                    account = p.getString("phone", "");
                    server = p.getString("base_url", "");
                    try { token = BackgroundMessages.token(this); }
                    catch (Exception unreadable) { BackgroundMessages.stop(this, true, "credential_unavailable"); break; }
                }
                // 审阅说明：一次 session 固定凭据快照；配置变化通过中断唤醒后重新取最新快照。
                receiveSession(epoch, account, server, token);
                Thread.interrupted();
                if (epoch == BackgroundMessages.generation) break;
            }
        } finally {
            receiverThread = null;
            if (active == this) { active = null; BackgroundMessages.running = false; }
            stopSelf();
        }
    }

    private void receiveSession(long epoch, String account, String server, String token) {
        final SharedPreferences p = BackgroundMessages.prefs(this);
        // Preserve the stored URL for credential AAD, cursor and notifications.
        // These two endpoints reach the same server (see jimi_server_connection.py).
        final String directServer = "https://192.0.2.10";
        final String legacyServer = "http://relay.example.invalid:5000";
        final boolean selectable = server.equals(legacyServer) || server.equals(directServer);
        String requestServer = selectable ? directServer : server;
        long retryDirectAt = 0;
        long retry = 2000;
        long quickPollUntil = 0;
            while (current(epoch, account, server) && BackgroundMessages.permission(this)) {
                try {
                    if (selectable && requestServer.equals(legacyServer)
                            && android.os.SystemClock.elapsedRealtime() >= retryDirectAt) requestServer = directServer;
                    HttpURLConnection request = (HttpURLConnection) new URL(requestServer + "/api/background/messages").openConnection();
                    connection = request;
                    request.setConnectTimeout(requestServer.equals(directServer) ? 5000 : 12000);
                    request.setReadTimeout(20000);
                    request.setInstanceFollowRedirects(false);
                    request.setRequestMethod("POST");
                    request.setRequestProperty("Authorization", "Bearer " + token);
                    request.setRequestProperty("Content-Type", "application/json; charset=utf-8");
                    request.setRequestProperty("Accept", "application/json");
                    request.setDoOutput(true);
                    // wait 是向服务端请求的最长等待时间，网络读取超时还要留出传输余量。
                    // 切换短轮询时 wait 为零，空响应后的本地休眠仍需保留，以免在后台连续发请求。
                    boolean quickPoll = android.os.SystemClock.elapsedRealtime() < quickPollUntil;
                    byte[] body = new JSONObject().put("cursor", p.getString("cursor", ""))
                            .put("wait", quickPoll ? 0 : 12).put("limit", 50).toString().getBytes(StandardCharsets.UTF_8);
                    request.setFixedLengthStreamingMode(body.length);
                    try (java.io.OutputStream output = request.getOutputStream()) { output.write(body); }
                    int status = request.getResponseCode();
                    if (!current(epoch, account, server)) break;
                    if (status == 401 || status == 403) {
                        String code = "";
                        try (InputStream input = request.getErrorStream()) {
                            if (input != null) {
                                ByteArrayOutputStream out = new ByteArrayOutputStream();
                                byte[] bytes = new byte[512]; int n;
                                while ((n = input.read(bytes)) != -1 && out.size() < 4096) out.write(bytes, 0, n);
                                code = new JSONObject(out.toString(StandardCharsets.UTF_8.name())).optString("code");
                            }
                        }
                        synchronized (BackgroundMessages.LOCK) {
                            if (current(epoch, account, server)) {
                                // 审阅说明：业务暂停保留可恢复令牌，凭据失效才清除；两者对下次前台恢复的含义不同。
                                if ("POLICY_REQUIRED".equals(code) || "ACCOUNT_FULL_BANNED".equals(code)
                                        || "FEATURE_DISABLED".equals(code)) {
                                    String reason = "FEATURE_DISABLED".equals(code) ? "feature_disabled" :
                                            "POLICY_REQUIRED".equals(code) ? "policy_required" : "full_ban";
                                    p.edit().putString("reason", reason).commit();
                                    BackgroundMessages.cancelMessages(this);
                                } else BackgroundMessages.stop(this, true, "credential_expired");
                            }
                        }
                        break;
                    }
                    if (status != 200) throw new java.io.IOException("receiver_http_error");
                    JSONObject response;
                    try (InputStream input = request.getInputStream()) {
                        ByteArrayOutputStream out = new ByteArrayOutputStream();
                        byte[] bytes = new byte[4096];
                        int n;
                        while ((n = input.read(bytes)) != -1) {
                            if (out.size() + n > 256 * 1024) throw new java.io.IOException("receiver_response_too_large");
                            out.write(bytes, 0, n);
                        }
                        response = new JSONObject(out.toString(StandardCharsets.UTF_8.name()));
                    }
                    if (!"success".equals(response.optString("status")) || !response.has("cursor"))
                        throw new java.io.IOException("receiver_invalid_response");
                    JSONArray events = response.optJSONArray("events");
                    if (events == null || events.length() > 50) throw new java.io.IOException("receiver_invalid_events");
                    // 网络请求期间没有持有配置锁。拿到锁后再次比对账号、服务地址和代次，
                    // 避免上一账号的响应迟到，向当前用户发出通知或覆盖当前用户的收信游标。
                    synchronized (BackgroundMessages.LOCK) {
                        if (!current(epoch, account, server)) break;
                        // 审阅说明：先通知再持久化游标；崩溃重试依靠通知内事件 ID 避免同一事件重复响铃。
                        for (int i = 0; i < events.length(); i++) notifyMessage(events.getJSONObject(i), account);
                        if (!p.edit().putString("cursor", response.getString("cursor")).putString("reason", "").commit())
                            throw new java.io.IOException("receiver_cursor_not_saved");
                    }
                    retry = 2000;
                    // A legacy server/proxy could answer empty long polls
                    // immediately. Never turn that into a busy background loop.
                    if (events.length() == 0) Thread.sleep(Math.max(quickPoll ? 5000 : 750,
                            Math.min(60000, response.optLong("retry_after", 0) * 1000)));
                } catch (InterruptedException interrupted) { Thread.currentThread().interrupt(); break; }
                catch (Exception unavailable) {
                    if (!current(epoch, account, server)) break;
                    // A tunnel may time out a held HTTP request even when short
                    // requests are usable. Resume from the same durable cursor.
                    // 审阅说明：隧道长等待失败时临时改短轮询，并指数退避；不清空已经确认的持久游标。
                    quickPollUntil = android.os.SystemClock.elapsedRealtime() + 120000;
                    if (selectable && unavailable instanceof java.io.IOException) {
                        if (requestServer.equals(directServer)) {
                            retryDirectAt = android.os.SystemClock.elapsedRealtime() + 60000;
                            requestServer = legacyServer;
                            continue;
                        }
                        requestServer = directServer;
                    }
                    p.edit().putString("reason", "connection_retry").apply();
                    try { Thread.sleep(retry + (long) (Math.random() * 500)); }
                    catch (InterruptedException interrupted) { Thread.currentThread().interrupt(); break; }
                    retry = Math.min(60000, retry * 2);
                } finally {
                    HttpURLConnection previous = connection;
                    connection = null;
                    if (previous != null) previous.disconnect();
                }
            }
    }

    private void notifyMessage(JSONObject event, String account) throws Exception {
        String id = event.optString("id"), conversation = event.optString("conversation_id");
        boolean group = event.optBoolean("group");
        if (id.isEmpty() || conversation.isEmpty()) return;
        // 只抑制用户眼前这个会话的通知。群和好友使用不同前缀，避免相同编号互相遮蔽。
        // 通知点击时还要按原账号、服务器和会话定位，不能只把显示名称传给打开页。
        String key = (group ? "group:" : "friend:") + conversation;
        if (BackgroundMessages.visible && key.equals(BackgroundMessages.activeConversation)) return;
        NotificationManager manager = getSystemService(NotificationManager.class);
        final String server = BackgroundMessages.prefs(this).getString("base_url", "");
        final String tag = BackgroundMessages.notificationTag(server, account, key);
        final int notificationId = 700121;
        // Stable per-conversation IDs group bursts and prevent a process restart
        // between notify and cursor commit from ringing for the same event twice.
        for (android.service.notification.StatusBarNotification old : manager.getActiveNotifications()) {
            if (tag.equals(old.getTag()) && id.equals(old.getNotification().extras.getString("jimi_event"))) return;
        }
        Intent click = new Intent(this, BackgroundMessageClickActivity.class).putExtra("account", account)
                .putExtra("base_url", server)
                .putExtra("conversation_id", conversation).putExtra("group", group)
                .setData(new android.net.Uri.Builder().scheme("jimi-message").authority("open")
                        .appendQueryParameter("server", server).appendQueryParameter("account", account)
                        .appendQueryParameter("conversation", key).build())
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        PendingIntent action = PendingIntent.getActivity(this, notificationId, click,
                PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
        String name = group ? event.optString("conversation_name", "群聊") : event.optString("sender_name", "新消息");
        String text = event.optString("text", "收到一条新消息");
        if (group) text = event.optString("sender_name", "群成员") + "：" + text;
        if (name.length() > 80) name = name.substring(0, 80);
        if (text.length() > 240) text = text.substring(0, 240);
        android.os.Bundle extras = new android.os.Bundle();
        extras.putString("jimi_event", id);
        Notification notice = builder(BackgroundMessages.INCOMING).setSmallIcon(icon())
                .setContentTitle(name).setContentText(text).setCategory(Notification.CATEGORY_MESSAGE)
                .setPriority(Notification.PRIORITY_HIGH).setDefaults(Notification.DEFAULT_ALL)
                .setVisibility(Notification.VISIBILITY_PRIVATE).setAutoCancel(true).setContentIntent(action)
                .addExtras(extras).build();
        manager.notify(tag, notificationId, notice);
    }

    @Override public IBinder onBind(Intent intent) { return null; }

    // 审阅说明：最近任务被移除未必通知 Flutter；服务自行撤销前台可见标记，恢复对话消息通知。
    @Override public void onTaskRemoved(Intent rootIntent) {
        // Android can remove the Activity without delivering a final Flutter
        // visibility callback. The service owns the connection independently.
        synchronized (BackgroundMessages.LOCK) {
            BackgroundMessages.taskRemoved = true;
            BackgroundMessages.visible = false;
            BackgroundMessages.activeConversation = "";
            ++BackgroundMessages.generation;
            reconfigure();
        }
        super.onTaskRemoved(rootIntent);
    }

    // 审阅说明：先停止状态机，再断开当前连接和中断线程；不把等待中的 HTTP 请求留在已销毁服务。
    @Override public void onDestroy() {
        stopped = true;
        if (active == this) { active = null; BackgroundMessages.running = false; }
        HttpURLConnection active = connection;
        connection = null;
        if (active != null) active.disconnect();
        worker.shutdownNow();
        super.onDestroy();
    }

    // 审阅说明：修改配置时同时中断休眠和网络读，让旧 session 尽快观察到新的 generation。
    static void reconfigure() {
        BackgroundMessageService service = active;
        if (service == null) return;
        Thread thread = service.receiverThread;
        if (thread != null) thread.interrupt();
        HttpURLConnection connection = service.connection;
        if (connection != null) connection.disconnect();
    }
}
