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
        BackgroundMessages.channels(this);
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
                .setCategory(Notification.CATEGORY_SERVICE).setPriority(Notification.PRIORITY_LOW)
                .addAction(new Notification.Action.Builder(null, "停止收信", stopAction).build());
        if (Build.VERSION.SDK_INT >= 31)
            marker.setForegroundServiceBehavior(Notification.FOREGROUND_SERVICE_DEFERRED);
        return marker.build();
    }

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
        long retry = 2000;
        long quickPollUntil = 0;
            while (current(epoch, account, server) && BackgroundMessages.permission(this)) {
                try {
                    HttpURLConnection request = (HttpURLConnection) new URL(server + "/api/background/messages").openConnection();
                    connection = request;
                    request.setConnectTimeout(12000);
                    request.setReadTimeout(20000);
                    request.setInstanceFollowRedirects(false);
                    request.setRequestMethod("POST");
                    request.setRequestProperty("Authorization", "Bearer " + token);
                    request.setRequestProperty("Content-Type", "application/json; charset=utf-8");
                    request.setRequestProperty("Accept", "application/json");
                    request.setDoOutput(true);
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
                                if ("POLICY_REQUIRED".equals(code) || "ACCOUNT_FULL_BANNED".equals(code)) {
                                    p.edit().putString("reason", "POLICY_REQUIRED".equals(code) ? "policy_required" : "full_ban").commit();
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
                    synchronized (BackgroundMessages.LOCK) {
                        if (!current(epoch, account, server)) break;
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
                    quickPollUntil = android.os.SystemClock.elapsedRealtime() + 120000;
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

    @Override public void onDestroy() {
        stopped = true;
        if (active == this) { active = null; BackgroundMessages.running = false; }
        HttpURLConnection active = connection;
        if (active != null) active.disconnect();
        worker.shutdownNow();
        super.onDestroy();
    }

    static void reconfigure() {
        BackgroundMessageService service = active;
        if (service == null) return;
        Thread thread = service.receiverThread;
        if (thread != null) thread.interrupt();
        HttpURLConnection connection = service.connection;
        if (connection != null) connection.disconnect();
    }
}
