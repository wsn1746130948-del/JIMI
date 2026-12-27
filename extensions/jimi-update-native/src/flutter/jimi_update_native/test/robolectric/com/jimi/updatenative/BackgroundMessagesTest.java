// 测试阅读说明：本文件覆盖“Background Messages”的回归场景。
// 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
// 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

package com.jimi.updatenative;

import android.app.Application;
import android.app.Notification;
import android.app.NotificationManager;
import android.content.Context;
import android.security.keystore.KeyGenParameterSpec;
import java.io.InputStream;
import java.io.OutputStream;
import java.lang.reflect.Method;
import java.net.ServerSocket;
import java.net.Socket;
import java.security.Key;
import java.security.KeyStoreSpi;
import java.security.Provider;
import java.security.SecureRandom;
import java.security.Security;
import java.security.cert.Certificate;
import java.security.spec.AlgorithmParameterSpec;
import java.util.Collections;
import java.util.Date;
import java.util.Enumeration;
import java.util.HashMap;
import java.util.Map;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;
import javax.crypto.KeyGenerator;
import javax.crypto.KeyGeneratorSpi;
import javax.crypto.SecretKey;
import org.json.JSONObject;
import org.junit.After;
import org.junit.Before;
import org.junit.Test;
import org.junit.runner.RunWith;
import org.robolectric.Robolectric;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.RuntimeEnvironment;
import org.robolectric.android.controller.ServiceController;
import org.robolectric.annotation.Config;
import org.robolectric.annotation.LooperMode;
import static org.junit.Assert.*;
import static org.robolectric.Shadows.shadowOf;

@RunWith(RobolectricTestRunner.class)
@Config(sdk = 33)
@LooperMode(LooperMode.Mode.PAUSED)
public class BackgroundMessagesTest {
    private final Application app = RuntimeEnvironment.getApplication();
    private Provider previous;
    private ServiceController<BackgroundMessageService> controller;
    private BackgroundMessageService service;
    private ServerSocket server;

    @Before public void setUp() {
        previous = Security.getProvider("AndroidKeyStore");
        Security.removeProvider("AndroidKeyStore");
        Security.insertProviderAt(new TestProvider(), 1);
        MemoryStore.keys.clear();
        BackgroundMessages.prefs(app).edit().clear().commit();
        BackgroundMessages.generation++;
        BackgroundMessages.visible = false;
        BackgroundMessages.taskRemoved = false;
        BackgroundMessages.activeConversation = "";
        shadowOf(app).grantPermissions(android.Manifest.permission.POST_NOTIFICATIONS);
        BackgroundMessages.channels(app);
    }

    @After public void tearDown() throws Exception {
        BackgroundMessages.stop(app, true, "");
        if (controller != null) controller.destroy();
        if (server != null) server.close();
        Security.removeProvider("AndroidKeyStore");
        if (previous != null) Security.addProvider(previous);
    }

    private Map<String, Object> config(boolean enabled, String phone, String token, String base) {
        Map<String, Object> config = new HashMap<>();
        config.put("enabled", enabled); config.put("phone", phone); config.put("token", token);
        config.put("base_url", base); config.put("cursor", "epoch:0");
        return config;
    }

    @Test public void serviceMarkerIsSilentAndDoesNotShareTheIncomingChannel() throws Exception {
        NotificationManager manager = app.getSystemService(NotificationManager.class);
        android.app.NotificationChannel incoming = manager.getNotificationChannel(BackgroundMessages.INCOMING);
        android.app.NotificationChannel marker = manager.getNotificationChannel(BackgroundMessages.ONGOING);
        assertEquals(NotificationManager.IMPORTANCE_HIGH, incoming.getImportance());
        assertEquals(NotificationManager.IMPORTANCE_LOW, marker.getImportance());
        assertNull(marker.getSound());
        assertFalse(marker.shouldVibrate());
        assertFalse(marker.canShowBadge());
        controller = Robolectric.buildService(BackgroundMessageService.class).create();
        service = controller.get();
        Method status = BackgroundMessageService.class.getDeclaredMethod("status");
        status.setAccessible(true);
        Notification notice = (Notification) status.invoke(service);
        assertEquals(BackgroundMessages.ONGOING, notice.getChannelId());
        assertEquals(Notification.PRIORITY_LOW, notice.priority);
        assertEquals(0, notice.defaults);
        assertTrue((notice.flags & Notification.FLAG_ONLY_ALERT_ONCE) != 0);
    }

    @Test public void hiddenServiceCategoryDoesNotRevokeIncomingPermissionOrEnabledState() {
        NotificationManager manager = app.getSystemService(NotificationManager.class);
        manager.deleteNotificationChannel(BackgroundMessages.ONGOING);
        manager.createNotificationChannel(new android.app.NotificationChannel(
                BackgroundMessages.ONGOING, "后台服务标记", NotificationManager.IMPORTANCE_NONE));
        BackgroundMessages.prefs(app).edit().putBoolean("enabled", true).commit();
        Map<String, Object> state = BackgroundMessages.state(app);
        assertEquals(true, state.get("enabled"));
        assertEquals(true, state.get("notification_channel_controls"));
        assertEquals(false, state.get("service_notification_visible"));
        assertEquals(true, state.get("notification_granted"));
        assertEquals(true, state.get("incoming_notification_enabled"));
        assertEquals(true, state.get("incoming_heads_up_enabled"));
    }

    @Test public void serviceAndIncomingSettingsOpenTheirOwnSystemCategories() {
        android.app.Activity activity = Robolectric.buildActivity(android.app.Activity.class).setup().get();
        try {
            for (String kind : new String[]{"service", "incoming"}) {
                assertEquals(true, BackgroundMessages.settings(activity, kind).get("opened"));
                android.content.Intent intent = shadowOf(activity).getNextStartedActivity();
                assertEquals(android.provider.Settings.ACTION_CHANNEL_NOTIFICATION_SETTINGS, intent.getAction());
                assertEquals("service".equals(kind) ? BackgroundMessages.ONGOING : BackgroundMessages.INCOMING,
                        intent.getStringExtra(android.provider.Settings.EXTRA_CHANNEL_ID));
            }
        } finally { activity.finish(); }
    }

    @Test public void encryptedCredentialIsAccountAndServerBoundAndNotReturnedInState() throws Exception {
        BackgroundMessages.configure(app, config(false, "100", "secret-one", "http://localhost:5000/"));
        String stored = BackgroundMessages.prefs(app).getString("token", "");
        assertFalse(stored.contains("secret-one"));
        assertEquals("secret-one", BackgroundMessages.token(app));
        assertFalse(BackgroundMessages.state(app).containsKey("token"));
        BackgroundMessages.prefs(app).edit().putString("phone", "200").commit();
        try { BackgroundMessages.token(app); fail("another account must not decrypt this credential"); }
        catch (javax.crypto.AEADBadTagException expected) { }
    }

    @Test public void pauseRetainsCredentialsAndCursorButLogoutErasesThem() throws Exception {
        BackgroundMessages.configure(app, config(false, "100", "secret-one", "http://localhost:5000"));
        BackgroundMessages.prefs(app).edit().putString("cursor", "epoch:12").commit();
        BackgroundMessages.configure(app, Collections.singletonMap("enabled", false));
        assertEquals("secret-one", BackgroundMessages.token(app));
        assertEquals("epoch:12", BackgroundMessages.prefs(app).getString("cursor", ""));
        BackgroundMessages.prefs(app).edit().putString("click_account", "100").putString("click_conversation", "200").commit();
        Map<String, Object> clear = new HashMap<>(); clear.put("enabled", false); clear.put("clear", true);
        BackgroundMessages.configure(app, clear);
        assertEquals(false, BackgroundMessages.state(app).get("credential_ready"));
        assertEquals("", BackgroundMessages.pending(app).get("conversation_id"));
    }

    private void createService() {
        controller = Robolectric.buildService(BackgroundMessageService.class).create();
        service = controller.get();
    }

    private JSONObject event(String id, boolean group) throws Exception {
        return new JSONObject().put("id", id).put("group", group).put("conversation_id", "200")
                .put("sender_name", "Alice").put("conversation_name", "项目群").put("text", "hello");
    }

    private void notify(JSONObject event) throws Exception {
        Method method = BackgroundMessageService.class.getDeclaredMethod("notifyMessage", JSONObject.class, String.class);
        method.setAccessible(true); method.invoke(service, event, "100");
    }

    @Test public void currentConversationIsSilentButAnotherConversationNotifiesWithCorrectGroup() throws Exception {
        createService();
        BackgroundMessages.activeConversation = "friend:200"; BackgroundMessages.visible = true;
        Map<String, Object> snapshot = BackgroundMessages.state(app);
        assertEquals(Boolean.TRUE, snapshot.get("visible"));
        assertEquals("friend:200", snapshot.get("active_conversation"));
        notify(event("epoch:1", false));
        NotificationManager manager = app.getSystemService(NotificationManager.class);
        assertEquals(0, shadowOf(manager).getAllNotifications().size());
        notify(event("epoch:2", true));
        Notification group = shadowOf(manager).getAllNotifications().get(0);
        assertEquals("项目群", group.extras.getString(Notification.EXTRA_TITLE));
        assertEquals("Alice：hello", group.extras.getString(Notification.EXTRA_TEXT));
        notify(event("epoch:2", true));
        assertEquals(1, shadowOf(manager).getAllNotifications().size());
        BackgroundMessages.cancelMessages(app);
        assertTrue(shadowOf(manager).getAllNotifications().isEmpty());
    }

    @Test public void taskRemovalReleasesForegroundSuppressionAndRereadingClearsOnlyThisConversation() throws Exception {
        createService();
        BackgroundMessages.visible = true;
        BackgroundMessages.activeConversation = "friend:200";
        service.onTaskRemoved(null);
        notify(event("epoch:1", false));
        notify(event("epoch:2", true));
        NotificationManager manager = app.getSystemService(NotificationManager.class);
        assertEquals(2, shadowOf(manager).getAllNotifications().size());
        Map<String, Object> args = config(false, "100", "token", "http://fixture.invalid");
        // Match the namespace the two notifications were posted in.
        BackgroundMessages.cancelMessages(app);
        BackgroundMessages.configure(app, args);
        notify(event("epoch:3", false));
        notify(event("epoch:4", true));
        args.put("visible", true);
        args.put("active_conversation", "friend:200");
        // A tardy configure from the removed Activity must not erase a real message.
        BackgroundMessages.configure(app, args);
        assertEquals(2, shadowOf(manager).getAllNotifications().size());
        BackgroundMessages.taskRemoved = false;  // A newly started Activity.
        BackgroundMessages.configure(app, args);
        assertEquals(1, shadowOf(manager).getAllNotifications().size());
        assertEquals("项目群", shadowOf(manager).getAllNotifications().get(0).extras.getString(Notification.EXTRA_TITLE));
    }

    @Test public void accountRenewalWhileLongPollWaitsKeepsOneServiceAndDiscardsOldResponse() throws Exception {
        CountDownLatch oldRequest = new CountDownLatch(1), newRequest = new CountDownLatch(1), releaseOld = new CountDownLatch(1);
        AtomicInteger oldCalls = new AtomicInteger(), newCalls = new AtomicInteger();
        server = new ServerSocket(0, 10, java.net.InetAddress.getByName("127.0.0.1"));
        Thread listener = new Thread(() -> {
            while (!server.isClosed()) {
                try {
                    Socket socket = server.accept();
                    Thread handler = new Thread(() -> {
                        try (Socket connection = socket) {
                            java.io.BufferedReader input = new java.io.BufferedReader(new java.io.InputStreamReader(connection.getInputStream(), java.nio.charset.StandardCharsets.UTF_8));
                            int length = 0; String bearer = "", line;
                            while ((line = input.readLine()) != null && !line.isEmpty()) {
                                if (line.toLowerCase().startsWith("authorization:")) bearer = line.substring(line.indexOf(':') + 1).trim();
                                if (line.toLowerCase().startsWith("content-length:")) length = Integer.parseInt(line.substring(line.indexOf(':') + 1).trim());
                            }
                            for (int i = 0; i < length; i++) input.read();
                            if ("Bearer old-token".equals(bearer)) {
                                oldCalls.incrementAndGet(); oldRequest.countDown(); releaseOld.await(4, TimeUnit.SECONDS);
                            } else { newCalls.incrementAndGet(); newRequest.countDown(); }
                            byte[] body = "{\"status\":\"success\",\"cursor\":\"epoch:9\",\"events\":[],\"retry_after\":3}".getBytes(java.nio.charset.StandardCharsets.UTF_8);
                            connection.getOutputStream().write(("HTTP/1.1 200 OK\r\nContent-Length: " + body.length + "\r\nConnection: close\r\n\r\n").getBytes(java.nio.charset.StandardCharsets.US_ASCII));
                            connection.getOutputStream().write(body);
                        } catch (Exception cancelled) { }
                    });
                    handler.setDaemon(true); handler.start();
                } catch (java.io.IOException closed) { return; }
            }
        });
        listener.setDaemon(true); listener.start();
        String base = "http://127.0.0.1:" + server.getLocalPort();
        BackgroundMessages.configure(app, config(false, "100", "old-token", base));
        BackgroundMessages.prefs(app).edit().putBoolean("enabled", true).commit();
        createService(); controller.startCommand(0, 1);
        assertTrue(oldRequest.await(5, TimeUnit.SECONDS));
        Notification marker = shadowOf(service).getLastForegroundNotification();
        assertEquals(0, marker.defaults);
        assertNull(marker.sound);
        assertNull(marker.vibrate);
        assertTrue((marker.flags & Notification.FLAG_ONLY_ALERT_ONCE) != 0);
        controller.startCommand(0, 2);
        assertSame("an already running receiver must not repost its status", marker,
                shadowOf(service).getLastForegroundNotification());
        long renewalStarted = System.nanoTime();
        BackgroundMessages.configure(app, config(true, "200", "new-token", base));
        assertTrue("renewal must interrupt rather than wait for the old response", System.nanoTime() - renewalStarted < TimeUnit.SECONDS.toNanos(2));
        releaseOld.countDown();
        assertTrue(newRequest.await(5, TimeUnit.SECONDS));
        assertTrue(BackgroundMessages.running);
        assertFalse(shadowOf(service).isStoppedBySelf());
        assertEquals(1, oldCalls.get());
        assertEquals(1, newCalls.get());
        assertEquals("200", BackgroundMessages.state(app).get("phone"));
        assertEquals("new-token", BackgroundMessages.token(app));
    }

    @Test public void detachedReceiverPollsAndNotifiesWithoutFlutter() throws Exception {
        server = new ServerSocket(0, 2, java.net.InetAddress.getByName("127.0.0.1"));
        String base = "http://127.0.0.1:" + server.getLocalPort();
        BackgroundMessages.configure(app, config(false, "100", "read-only", base));
        BackgroundMessages.prefs(app).edit().putBoolean("enabled", true).commit();
        createService();
        service.onTaskRemoved(null);
        controller.startCommand(0, 1);
        server.setSoTimeout(5000);
        try (Socket connection = server.accept()) {
            connection.setSoTimeout(5000);
            java.io.BufferedReader input = new java.io.BufferedReader(new java.io.InputStreamReader(connection.getInputStream(),
                    java.nio.charset.StandardCharsets.UTF_8));
            String line; int length = 0; boolean authorised = false;
            while ((line = input.readLine()) != null && !line.isEmpty()) {
                if (line.toLowerCase().startsWith("content-length:")) length = Integer.parseInt(line.substring(line.indexOf(':') + 1).trim());
                if (line.equalsIgnoreCase("Authorization: Bearer read-only")) authorised = true;
            }
            assertTrue(authorised);
            for (int i = 0; i < length; i++) input.read();
            byte[] body = new JSONObject().put("status", "success").put("cursor", "epoch:1")
                    .put("events", new org.json.JSONArray().put(event("epoch:1", false))).toString()
                    .getBytes(java.nio.charset.StandardCharsets.UTF_8);
            connection.getOutputStream().write(("HTTP/1.1 200 OK\r\nContent-Length: " + body.length + "\r\nConnection: close\r\n\r\n")
                    .getBytes(java.nio.charset.StandardCharsets.US_ASCII));
            connection.getOutputStream().write(body);
        }
        long deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(4);
        while (!"epoch:1".equals(BackgroundMessages.prefs(app).getString("cursor", "")) && System.nanoTime() < deadline)
            Thread.sleep(20);
        assertEquals("epoch:1", BackgroundMessages.prefs(app).getString("cursor", ""));
        assertTrue(shadowOf(app.getSystemService(NotificationManager.class)).getAllNotifications().stream()
                .anyMatch(n -> "hello".equals(n.extras.getString(Notification.EXTRA_TEXT))));
    }

    @Test public void collidingConversationHashesKeepSeparateNotificationsAndClicks() throws Exception {
        assertEquals("Aa".hashCode(), "BB".hashCode());
        createService();
        notify(event("epoch:1", true).put("conversation_id", "Aa"));
        notify(event("epoch:2", true).put("conversation_id", "BB"));
        java.util.List<Notification> messages = shadowOf(app.getSystemService(NotificationManager.class)).getAllNotifications();
        assertEquals(2, messages.size());
        assertNotEquals(messages.get(0).contentIntent, messages.get(1).contentIntent);
        BackgroundMessages.cancelMessages(app);
        assertTrue(shadowOf(app.getSystemService(NotificationManager.class)).getAllNotifications().isEmpty());
    }

    @Test public void remoteDisablePausesWithoutDiscardingTheLoginCredential() throws Exception {
        try (okhttp3.mockwebserver.MockWebServer endpoint = new okhttp3.mockwebserver.MockWebServer()) {
            endpoint.enqueue(new okhttp3.mockwebserver.MockResponse().setResponseCode(403)
                    .setBody("{\"status\":\"error\",\"code\":\"FEATURE_DISABLED\"}"));
            endpoint.start(java.net.InetAddress.getByName("127.0.0.1"), 0);
            BackgroundMessages.configure(app, config(false, "100", "read-only", endpoint.url("/").toString()));
            BackgroundMessages.prefs(app).edit().putBoolean("enabled", true).commit();
            createService(); controller.startCommand(0, 1);
            assertNotNull(endpoint.takeRequest(5, TimeUnit.SECONDS));
            long deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(3);
            while (BackgroundMessages.running && System.nanoTime() < deadline) Thread.sleep(10);
            assertFalse(BackgroundMessages.running);
            assertEquals("feature_disabled", BackgroundMessages.prefs(app).getString("reason", ""));
            assertTrue(BackgroundMessages.paused(BackgroundMessages.prefs(app)));
            assertEquals("read-only", BackgroundMessages.token(app));
            assertFalse((Boolean) BackgroundMessages.state(app).get("requires_auth"));
            assertEquals(1, endpoint.getRequestCount());
        }
    }

    /** The JVM provides real AES/GCM; only Android's device-key storage is substituted. */
    public static final class TestProvider extends Provider {
        public TestProvider() {
            super("AndroidKeyStore", 1.0, "test device-key storage");
            put("KeyStore.AndroidKeyStore", MemoryStore.class.getName());
            put("KeyGenerator.AES", Generator.class.getName());
        }
    }
    public static final class Generator extends KeyGeneratorSpi {
        private String alias;
        @Override protected void engineInit(AlgorithmParameterSpec params, SecureRandom random) { alias = ((KeyGenParameterSpec) params).getKeystoreAlias(); }
        @Override protected void engineInit(SecureRandom random) { }
        @Override protected void engineInit(int size, SecureRandom random) { }
        @Override protected SecretKey engineGenerateKey() {
            try {
                KeyGenerator generator = KeyGenerator.getInstance("AES", "SunJCE"); generator.init(256);
                SecretKey key = generator.generateKey(); MemoryStore.keys.put(alias, key); return key;
            } catch (Exception error) { throw new IllegalStateException(error); }
        }
    }
    public static final class MemoryStore extends KeyStoreSpi {
        static final Map<String, Key> keys = new HashMap<>();
        @Override public java.security.KeyStore.Entry engineGetEntry(String alias, java.security.KeyStore.ProtectionParameter protection) {
            return keys.containsKey(alias) ? new java.security.KeyStore.SecretKeyEntry((SecretKey) keys.get(alias)) : null;
        }
        @Override public Key engineGetKey(String alias, char[] password) { return keys.get(alias); }
        @Override public Certificate[] engineGetCertificateChain(String alias) { return null; }
        @Override public Certificate engineGetCertificate(String alias) { return null; }
        @Override public Date engineGetCreationDate(String alias) { return new Date(); }
        @Override public void engineSetKeyEntry(String alias, Key key, char[] password, Certificate[] chain) { keys.put(alias, key); }
        @Override public void engineSetKeyEntry(String alias, byte[] key, Certificate[] chain) { throw new UnsupportedOperationException(); }
        @Override public void engineSetCertificateEntry(String alias, Certificate cert) { throw new UnsupportedOperationException(); }
        @Override public void engineDeleteEntry(String alias) { keys.remove(alias); }
        @Override public Enumeration<String> engineAliases() { return Collections.enumeration(keys.keySet()); }
        @Override public boolean engineContainsAlias(String alias) { return keys.containsKey(alias); }
        @Override public int engineSize() { return keys.size(); }
        @Override public boolean engineIsKeyEntry(String alias) { return keys.containsKey(alias); }
        @Override public boolean engineIsCertificateEntry(String alias) { return false; }
        @Override public String engineGetCertificateAlias(Certificate cert) { return null; }
        @Override public void engineStore(OutputStream stream, char[] password) { }
        @Override public void engineLoad(InputStream stream, char[] password) { }
    }
}
