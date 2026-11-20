// 维护说明（职责与约束）
// 保存后台收信配置、权限和运行状态，并管理通知渠道及服务启动／停止。
// 收信 token 使用 Android Keystore 的 AES-GCM 保护，账号与服务地址参与绑定，防止配置串用。
// 设置持久化与当前进程运行状态不同；不能仅凭 enabled 就告诉用户网络连接已经建立。

package com.jimi.updatenative;

import android.Manifest;
import android.app.Activity;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.net.Uri;
import android.os.Build;
import android.os.PowerManager;
import android.provider.Settings;
import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyProperties;
import android.util.Base64;
import java.net.URI;
import java.security.KeyStore;
import java.util.HashMap;
import java.util.Locale;
import java.util.Map;
import javax.crypto.Cipher;
import javax.crypto.KeyGenerator;
import javax.crypto.SecretKey;
import javax.crypto.spec.GCMParameterSpec;

/** User-controlled receiver configuration, independent of a Flutter Activity. */
final class BackgroundMessages {
    static final String PREFS = "jimi-background-messages-v1";
    static final String INCOMING = "jimi-messages-v1";
    static final String ONGOING = "jimi-background-receiver-v1";
    static final String CLICK = "jimi_background_message";
    static final Object LOCK = new Object();
    static volatile boolean visible;
    static volatile boolean taskRemoved;
    static volatile String activeConversation = "";
    static volatile long generation;
    static volatile boolean running;
    private static final String KEY = "jimi-background-messages-key-v1";

    static SharedPreferences prefs(Context app) { return app.getSharedPreferences(PREFS, Context.MODE_PRIVATE); }

    static void channels(Context app) {
        if (Build.VERSION.SDK_INT < 26) return;
        NotificationManager manager = app.getSystemService(NotificationManager.class);
        NotificationChannel messages = new NotificationChannel(INCOMING, "聊天消息", NotificationManager.IMPORTANCE_HIGH);
        messages.setDescription("好友与群聊的新消息");
        messages.enableVibration(true);
        manager.createNotificationChannel(messages);
        NotificationChannel service = new NotificationChannel(ONGOING, "后台服务标记", NotificationManager.IMPORTANCE_LOW);
        service.setDescription("用户开启的持续消息接收服务");
        service.setSound(null, null);
        service.enableVibration(false);
        service.setShowBadge(false);
        manager.createNotificationChannel(service);
    }

    static boolean permission(Context app) {
        // 单独隐藏服务分类不等于关闭聊天通知；不要据此停掉后台连接。
        // Android 仍要求 startForeground 提交通知，由用户在系统里决定该分类是否显示。
        NotificationManager manager = app.getSystemService(NotificationManager.class);
        return manager.areNotificationsEnabled() && (Build.VERSION.SDK_INT < 33 ||
                app.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED);
    }

    static Map<String, Object> state(Context app) {
        SharedPreferences p = prefs(app);
        Map<String, Object> result = new HashMap<>();
        result.put("available", true);
        result.put("enabled", p.getBoolean("enabled", false));
        result.put("running", running);
        result.put("visible", visible);
        result.put("active_conversation", activeConversation);
        result.put("credential_ready", !p.getString("token", "").isEmpty());
        result.put("phone", p.getString("phone", ""));
        result.put("base_url", p.getString("base_url", ""));
        result.put("notification_granted", permission(app));
        addNotificationState(app, result);
        PowerManager power = app.getSystemService(PowerManager.class);
        result.put("battery_unrestricted", power != null && power.isIgnoringBatteryOptimizations(app.getPackageName()));
        result.put("manufacturer", Build.MANUFACTURER);
        result.put("reason", p.getString("reason", ""));
        result.put("requires_auth", p.getString("token", "").isEmpty() || p.getString("reason", "").startsWith("credential_"));
        result.put("pending_click", !p.getString("click_conversation", "").isEmpty());
        return result;
    }

    private static void addNotificationState(Context app, Map<String, Object> state) {
        boolean granted = permission(app);
        boolean channelsAvailable = Build.VERSION.SDK_INT >= 26;
        state.put("notification_channel_controls", channelsAvailable);
        if (channelsAvailable) {
            NotificationManager manager = app.getSystemService(NotificationManager.class);
            NotificationChannel incoming = manager.getNotificationChannel(INCOMING);
            NotificationChannel service = manager.getNotificationChannel(ONGOING);
            if (incoming == null || service == null) {
                // 首次读取才建缺失分类；沿用固定 ID，尊重用户关闭/静音的设置。
                channels(app);
                incoming = manager.getNotificationChannel(INCOMING);
                service = manager.getNotificationChannel(ONGOING);
            }
            state.put("incoming_notification_enabled", granted && incoming != null
                    && incoming.getImportance() != NotificationManager.IMPORTANCE_NONE);
            state.put("incoming_heads_up_enabled", granted && incoming != null
                    && incoming.getImportance() >= NotificationManager.IMPORTANCE_HIGH);
            state.put("service_notification_visible", granted && service != null
                    && service.getImportance() != NotificationManager.IMPORTANCE_NONE);
        } else {
            // 老系统没有按分类关闭的官方入口；不能误报已隐藏或关闭全局通知代替它。
            state.put("incoming_notification_enabled", granted);
            state.put("incoming_heads_up_enabled", granted);
            state.put("service_notification_visible", granted);
        }
    }

    static String base(String input) {
        try {
            URI url = URI.create(input.trim());
            if (!("http".equals(url.getScheme()) || "https".equals(url.getScheme())) ||
                    url.getHost() == null || url.getRawUserInfo() != null || url.getRawQuery() != null || url.getRawFragment() != null)
                throw new IllegalArgumentException("invalid_server");
            String value = url.toString();
            while (value.endsWith("/")) value = value.substring(0, value.length() - 1);
            return value;
        } catch (RuntimeException error) { throw new IllegalArgumentException("invalid_server"); }
    }

    private static synchronized SecretKey key() throws Exception {
        KeyStore store = KeyStore.getInstance("AndroidKeyStore");
        store.load(null);
        if (!store.containsAlias(KEY)) {
            KeyGenerator generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore");
            generator.init(new KeyGenParameterSpec.Builder(KEY, KeyProperties.PURPOSE_ENCRYPT | KeyProperties.PURPOSE_DECRYPT)
                    .setBlockModes(KeyProperties.BLOCK_MODE_GCM).setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE).build());
            generator.generateKey();
        }
        return ((KeyStore.SecretKeyEntry) store.getEntry(KEY, null)).getSecretKey();
    }

    // 审阅说明：Keystore AES-GCM 保护落盘令牌，附加认证数据绑定服务器和账号，复制密文不能换绑。
    static String encrypt(String token, String base, String phone) throws Exception {
        Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
        cipher.init(Cipher.ENCRYPT_MODE, key());
        cipher.updateAAD((base + "\n" + phone).getBytes(java.nio.charset.StandardCharsets.UTF_8));
        return Base64.encodeToString(cipher.getIV(), Base64.NO_WRAP) + "." +
                Base64.encodeToString(cipher.doFinal(token.getBytes(java.nio.charset.StandardCharsets.UTF_8)), Base64.NO_WRAP);
    }

    static String token(Context app) throws Exception {
        SharedPreferences p = prefs(app);
        return decrypt(p.getString("token", ""), p.getString("base_url", ""), p.getString("phone", ""));
    }

    static String decrypt(String encrypted, String base, String phone) throws Exception {
        String[] parts = encrypted.split("\\.");
        if (parts.length != 2) throw new IllegalStateException("credential_missing");
        Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
        cipher.init(Cipher.DECRYPT_MODE, key(), new GCMParameterSpec(128, Base64.decode(parts[0], Base64.NO_WRAP)));
        cipher.updateAAD((base + "\n" + phone).getBytes(java.nio.charset.StandardCharsets.UTF_8));
        return new String(cipher.doFinal(Base64.decode(parts[1], Base64.NO_WRAP)), java.nio.charset.StandardCharsets.UTF_8);
    }

    // 审阅说明：锁内提交凭据和账号配置，成功持久化后才递增代次并通知服务重配。
    static Map<String, Object> configure(Context app, Map<?, ?> args) throws Exception {
        synchronized (LOCK) {
            if (!(args.get("enabled") instanceof Boolean)) throw new IllegalArgumentException("invalid_enabled");
            SharedPreferences p = prefs(app);
            boolean clear = Boolean.TRUE.equals(args.get("clear"));
            boolean enabled = Boolean.TRUE.equals(args.get("enabled"));
            String server = clear ? "" : args.get("base_url") instanceof String ? base((String) args.get("base_url")) : p.getString("base_url", "");
            String phone = clear ? "" : args.get("phone") instanceof String ? ((String) args.get("phone")).trim() : p.getString("phone", "");
            if (!clear && enabled && (server.isEmpty() || phone.isEmpty() || phone.length() > 100)) throw new IllegalArgumentException("invalid_account");
            Object rawToken = args.get("token");
            String incoming = rawToken instanceof String ? (String) rawToken : "";
            if (incoming.length() > 4096) throw new IllegalArgumentException("invalid_token");
            boolean same = server.equals(p.getString("base_url", "")) && phone.equals(p.getString("phone", ""));
            if (enabled && incoming.isEmpty() && (!same || p.getString("token", "").isEmpty()))
                throw new IllegalStateException("credential_missing");
            boolean tokenChanged = !incoming.isEmpty();
            if (same && tokenChanged) {
                try { tokenChanged = !incoming.equals(token(app)); } catch (Exception missing) { /* Replace unavailable keys. */ }
            }
            boolean changed = clear || !same || tokenChanged || (enabled && paused(p));
            if (!same || clear) cancelMessages(app);
            SharedPreferences.Editor edit = p.edit();
            // 审阅说明：账号/服务器改变时清除旧游标与点击事件，避免跨账号打开旧会话。
            if (!same || clear) edit.clear();
            edit.putString("base_url", server).putString("phone", phone).putBoolean("enabled", enabled && !clear);
            if (changed || !enabled || !p.getBoolean("enabled", false)) edit.putString("reason", "");
            if (!incoming.isEmpty()) edit.putString("token", encrypt(incoming, server, phone));
            if (args.get("cursor") instanceof String && (changed || p.getString("cursor", "").isEmpty()))
                edit.putString("cursor", (String) args.get("cursor"));
            if (!edit.commit()) throw new IllegalStateException("configuration_not_saved");
            visible = !taskRemoved && Boolean.TRUE.equals(args.get("visible"));
            activeConversation = args.get("active_conversation") instanceof String ? (String) args.get("active_conversation") : "";
            if (visible && !activeConversation.isEmpty())
                app.getSystemService(NotificationManager.class).cancel(notificationTag(server, phone, activeConversation), 700121);
            if (changed || !enabled || clear) {
                ++generation;
                BackgroundMessageService.reconfigure();
                if (!enabled || clear) app.stopService(new Intent(app, BackgroundMessageService.class));
            }
            if (enabled && !clear) start(app);
            return state(app);
        }
    }

    static void start(Context app) {
        if (!prefs(app).getBoolean("enabled", false) || !permission(app) || paused(prefs(app))) return;
        if (running) return;
        channels(app);
        try {
            Intent intent = new Intent(app, BackgroundMessageService.class);
            if (Build.VERSION.SDK_INT >= 26) app.startForegroundService(intent); else app.startService(intent);
        } catch (RuntimeException blocked) {
            prefs(app).edit().putString("reason", "background_start_restricted").apply();
        }
    }

    // 审阅说明：显式停收可保留令牌供用户恢复；账号失效路径同时清除令牌与旧通知点击上下文。
    static void stop(Context app, boolean clearToken, String reason) {
        synchronized (LOCK) {
            ++generation;
            BackgroundMessageService.reconfigure();
            SharedPreferences.Editor edit = prefs(app).edit().putBoolean("enabled", false).putString("reason", reason);
            if (clearToken) {
                edit.remove("token").remove("click_conversation").remove("click_group").remove("click_account").remove("click_base_url");
                cancelMessages(app);
            }
            edit.commit();
            app.stopService(new Intent(app, BackgroundMessageService.class));
        }
    }

    // 审阅说明：通知点击信息由前台按当前账号读取消费；不将通知载荷直接当作已验证聊天记录。
    static Map<String, Object> pending(Context app) {
        synchronized (LOCK) {
            SharedPreferences p = prefs(app);
            Map<String, Object> result = new HashMap<>();
            result.put("available", true);
            result.put("conversation_id", p.getString("click_conversation", ""));
            result.put("group", p.getBoolean("click_group", false));
            result.put("account", p.getString("click_account", ""));
            result.put("base_url", p.getString("click_base_url", ""));
            p.edit().remove("click_conversation").remove("click_group").remove("click_account").remove("click_base_url").commit();
            return result;
        }
    }

    static Map<String, Object> settings(Activity activity, String kind) {
        Map<String, Object> result = new HashMap<>();
        result.put("available", activity != null);
        if (activity == null) return result;
        Intent intent;
        if (("incoming".equals(kind) || "service".equals(kind)) && Build.VERSION.SDK_INT >= 26) {
            channels(activity);
            intent = new Intent(Settings.ACTION_CHANNEL_NOTIFICATION_SETTINGS)
                    .putExtra(Settings.EXTRA_APP_PACKAGE, activity.getPackageName())
                    .putExtra(Settings.EXTRA_CHANNEL_ID, "incoming".equals(kind) ? INCOMING : ONGOING);
        } else if ("notifications".equals(kind) || "incoming".equals(kind) || "service".equals(kind)) {
            intent = Build.VERSION.SDK_INT >= 26 ? new Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS)
                    .putExtra(Settings.EXTRA_APP_PACKAGE, activity.getPackageName()) : details(activity);
        } else if ("battery".equals(kind)) {
            intent = new Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS);
        } else if ("autostart".equals(kind)) {
            String brand = Build.MANUFACTURER.toLowerCase(Locale.ROOT);
            String component = brand.contains("xiaomi") || brand.contains("redmi") ?
                    "com.miui.securitycenter/com.miui.permcenter.autostart.AutoStartManagementActivity" :
                    brand.contains("huawei") || brand.contains("honor") ? "com.huawei.systemmanager/.startupmgr.ui.StartupNormalAppListActivity" :
                    brand.contains("vivo") ? "com.vivo.permissionmanager/.activity.BgStartUpManagerActivity" :
                    brand.contains("oppo") || brand.contains("oneplus") || brand.contains("realme") ?
                    "com.coloros.safecenter/com.coloros.safecenter.permission.startup.StartupAppListActivity" : "";
            intent = component.isEmpty() ? details(activity) : new Intent().setComponent(ComponentName.unflattenFromString(component));
        } else throw new IllegalArgumentException("invalid_setting");
        try { activity.startActivity(intent); result.put("opened", true); }
        catch (RuntimeException missing) {
            try { activity.startActivity(details(activity)); result.put("opened", true); result.put("fallback", true); }
            catch (RuntimeException unavailable) { result.put("opened", false); }
        }
        return result;
    }

    private static Intent details(Context app) { return new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:" + app.getPackageName())); }

    static String notificationTag(String server, String account, String conversation) {
        return "jimi-chat:" + new org.json.JSONArray().put(server).put(account).put(conversation).toString();
    }

    static void cancelMessages(Context app) {
        NotificationManager manager = app.getSystemService(NotificationManager.class);
        for (android.service.notification.StatusBarNotification notification : manager.getActiveNotifications()) {
            if (notification.getTag() != null && notification.getTag().startsWith("jimi-chat:")
                    && notification.getNotification().extras.containsKey("jimi_event"))
                manager.cancel(notification.getTag(), notification.getId());
        }
    }

    static boolean paused(SharedPreferences prefs) {
        String reason = prefs.getString("reason", "");
        return "policy_required".equals(reason) || "full_ban".equals(reason) || "feature_disabled".equals(reason);
    }
}
