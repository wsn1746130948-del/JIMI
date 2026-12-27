// 测试阅读说明：本文件覆盖“Private Chat Relay”的回归场景。
// 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
// 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

package com.jimi.updatenative;

import static org.junit.Assert.*;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import java.util.Collections;
import java.util.HashMap;
import java.util.Map;
import java.util.concurrent.BlockingQueue;
import java.util.concurrent.LinkedBlockingQueue;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeoutException;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicInteger;
import okhttp3.mockwebserver.Dispatcher;
import okhttp3.mockwebserver.MockResponse;
import okhttp3.mockwebserver.MockWebServer;
import okhttp3.mockwebserver.RecordedRequest;
import okio.ByteString;
import org.json.JSONObject;
import org.junit.Test;
import org.junit.runner.RunWith;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.annotation.Config;

@RunWith(RobolectricTestRunner.class)
@Config(sdk = 33)
public class PrivateChatRelayTest {
    static final String SECRET = "only on the two test phones";
    static final String PHOTO_MARKER = "private-photo-fixture-not-visible-at-relay";
    static class Events implements PrivateChatRelay.Listener {
        final BlockingQueue<String> phases = new LinkedBlockingQueue<>(), messages = new LinkedBlockingQueue<>();
        final BlockingQueue<byte[]> photos = new LinkedBlockingQueue<>();
        volatile String comparison;
        public void onState(String phase, String peer, String code) {
            if ("verify".equals(phase)) comparison = code;
            phases.add(phase);
        }
        public void onMessage(String text) { messages.add(text); }
        public void onPhoto(byte[] jpeg) { photos.add(jpeg); }
        public void onError(String message) { /* pre-verification send is deliberately rejected */ }
        void await(String phase) throws InterruptedException {
            long end = System.nanoTime() + TimeUnit.SECONDS.toNanos(15);
            while (System.nanoTime() < end)
                if (phase.equals(phases.poll(250, TimeUnit.MILLISECONDS))) return;
            fail("Missing phase: " + phase);
        }
    }

    // Also exercised by the local Flask integration harness with real scoped grants.
    public static void main(String[] args) throws Exception {
        java.net.URL url = new java.net.URL(args[0]);
        if (!url.getHost().equals("127.0.0.1")) throw new IllegalArgumentException("local fixture only");
        exchange(args[0],System.getenv("JIMI_FIXTURE_GRANT_A"),System.getenv("JIMI_FIXTURE_GRANT_B"));
    }

    public static void exchange(String base, String grantA, String grantB) throws Exception {
        Events a = new Events(), b = new Events();
        try (PrivateChatRelay first = new PrivateChatRelay(base,"alice",grantA,Collections.singleton("bob"),a,Runnable::run);
             PrivateChatRelay second = new PrivateChatRelay(base,"bob",grantB,Collections.singleton("alice"),b,Runnable::run)) {
            first.start(); second.start(); first.invite("bob"); a.await("outgoing");
            b.await("incoming"); second.accept();
            a.await("verify"); b.await("verify"); assertEquals(a.comparison,b.comparison);
            // Binary frame fixture crosses several TLS records / HTTP segments.
            // Bitmap decode and metadata stripping are tested at the Android UI boundary.
            byte[] photo = new byte[65_000];
            Arrays.fill(photo, (byte) 0x6b);
            photo[0] = photo[photo.length-2] = (byte) 0xff;
            photo[1] = (byte) 0xd8; photo[photo.length-1] = (byte) 0xd9;
            byte[] marker = PHOTO_MARKER.getBytes(StandardCharsets.US_ASCII);
            System.arraycopy(marker,0, photo,12, marker.length);
            assertFalse(first.supportsPhotos());
            assertFalse(first.sendPhoto(photo));
            first.verify(); first.send("premature");
            assertNull(b.messages.poll(300,TimeUnit.MILLISECONDS));
            second.verify(); a.await("ready"); b.await("ready");
            assertTrue(first.supportsPhotos()); assertTrue(second.supportsPhotos());
            assertFalse(first.sendPhoto(new byte[]{1,2,3,4}));
            assertFalse(first.sendPhoto(new byte[PrivateChatWire.MAX_PHOTO + 1]));
            byte[] expected = photo.clone();
            assertTrue(first.sendPhoto(photo));
            Arrays.fill(photo, (byte) 0); // sender owns its input independently of writer
            byte[] received = b.photos.poll(15, TimeUnit.SECONDS);
            assertArrayEquals(expected, received);
            Arrays.fill(received, (byte) 0);
            Arrays.fill(expected, (byte) 0);
            first.send(SECRET); assertEquals(SECRET,b.messages.poll(10,TimeUnit.SECONDS));
            second.send("收到"); assertEquals("收到",a.messages.poll(10,TimeUnit.SECONDS));
            first.leave(); assertFalse(first.supportsPhotos());
            a.await("idle"); b.await("idle");
        }
    }

    @Test public void ciphertextTraversesHttpWithConsentAndNoPlaintextInRelay() throws Exception {
        try (MockWebServer web = new MockWebServer()) {
            MemoryBridge bridge = new MemoryBridge(); web.setDispatcher(bridge); web.start();
            exchange(web.url("/").toString(),"test-A","test-B");
            assertTrue(bridge.bytes > 0);
            assertFalse(bridge.disclosed);
        }
    }

    @Test public void stoppingImmediatelyScrubsOwnedTextPartialPhotoAndCallbackBuffers() {
        PrivateChatRelay.Session s = new PrivateChatRelay.Session("test-room", "peer", true);
        byte[] caller = {7, 8, 9};
        byte[] queuedText = s.buffer(caller.length, caller);
        byte[] partialPhoto = s.buffer(4096, null);
        Arrays.fill(partialPhoto, (byte) 42);
        byte[] delivered = s.buffer(caller.length, caller);
        assertTrue(s.transfer(delivered)); // the room UI owns and clears this one
        s.stop();
        assertArrayEquals(new byte[3], queuedText);
        assertArrayEquals(new byte[4096], partialPhoto);
        assertArrayEquals(caller, delivered);
        assertEquals(0, s.allocated);
        assertTrue(s.buffers.isEmpty());
        assertEquals("", s.peer);
        assertNull(s.buffer(1, null));
        assertFalse(s.transfer(partialPhoto));
        Arrays.fill(delivered, (byte)0);
    }

    @Test public void acknowledgedFlightWakesReadBackoffAndCannotLoseAnEarlySignal() throws Exception {
        PrivateChatRelay.Session s = new PrivateChatRelay.Session("test-room", "peer", true);
        ExecutorService worker = Executors.newSingleThreadExecutor();
        try {
            long observed = s.readSignal();
            CountDownLatch entered = new CountDownLatch(1);
            Future<?> waiting = worker.submit(() -> {
                entered.countDown();
                try { s.awaitRead(observed, 10_000); }
                catch (InterruptedException error) { Thread.currentThread().interrupt(); }
            });
            assertTrue(entered.await(1, TimeUnit.SECONDS));
            try { waiting.get(100, TimeUnit.MILLISECONDS); fail("empty read should back off"); }
            catch (TimeoutException expected) { }
            s.wakeRead();
            waiting.get(1, TimeUnit.SECONDS);

            // The send may finish before the HTTP read returns an empty body.
            long beforeSend = s.readSignal();
            s.wakeRead();
            Future<?> early = worker.submit(() -> {
                try { s.awaitRead(beforeSend, 10_000); }
                catch (InterruptedException error) { Thread.currentThread().interrupt(); }
            });
            early.get(1, TimeUnit.SECONDS);
        } finally {
            s.stop(); worker.shutdownNow();
        }
    }

    @Test public void stoppingSessionImmediatelyReleasesReadBackoff() throws Exception {
        PrivateChatRelay.Session s = new PrivateChatRelay.Session("test-room", "peer", true);
        ExecutorService worker = Executors.newSingleThreadExecutor();
        try {
            long observed = s.readSignal();
            CountDownLatch entered = new CountDownLatch(1);
            Future<?> waiting = worker.submit(() -> {
                entered.countDown();
                try { s.awaitRead(observed, 10_000); }
                catch (InterruptedException error) { Thread.currentThread().interrupt(); }
            });
            assertTrue(entered.await(1, TimeUnit.SECONDS));
            s.stop();
            waiting.get(1, TimeUnit.SECONDS);
        } finally {
            s.stop(); worker.shutdownNow();
        }
    }

    @Test public void identityPreparationIsOncePerSessionAndDifferentSessionsNeverShareKeys() throws Exception {
        PrivateChatRelay.Session first = new PrivateChatRelay.Session("first", "peer", true);
        PrivateChatRelay.Session second = new PrivateChatRelay.Session("second", "peer", false);
        AtomicInteger preparations = new AtomicInteger();
        PrivateChatWire.Identity a = null, b = null;
        try {
            first.prepareIdentity(() -> { preparations.incrementAndGet(); return PrivateChatWire.identity(); });
            first.prepareIdentity(() -> { fail("same session prepared twice"); return null; });
            second.prepareIdentity(() -> { preparations.incrementAndGet(); return PrivateChatWire.identity(); });
            a = first.awaitIdentity(); b = second.awaitIdentity();
            assertSame(a, first.awaitIdentity());
            assertNotSame(a, b);
            assertFalse(Arrays.equals(a.getCertificateChain("peer")[0].getEncoded(),
                                     b.getCertificateChain("peer")[0].getEncoded()));
            assertEquals(2, preparations.get());
        } finally {
            first.stop(); second.stop();
        }
        assertNull(a.getPrivateKey("peer"));
        assertNull(b.getPrivateKey("peer"));
    }

    @Test public void identityFinishingAfterExitIsImmediatelyRetired() throws Exception {
        PrivateChatRelay.Session s = new PrivateChatRelay.Session("test-room", "peer", true);
        PrivateChatWire.Identity generated = PrivateChatWire.identity();
        CountDownLatch generating = new CountDownLatch(1), finish = new CountDownLatch(1);
        try {
            s.prepareIdentity(() -> {
                generating.countDown();
                // Model a security provider that cannot interrupt its keygen.
                boolean completed = false;
                while (!completed) {
                    try { finish.await(); completed = true; }
                    catch (InterruptedException ignored) { }
                }
                return generated;
            });
            assertTrue(generating.await(2, TimeUnit.SECONDS));
            s.stop();
            finish.countDown();
            assertTrue(s.io.awaitTermination(2, TimeUnit.SECONDS));
            assertNull(generated.getPrivateKey("peer"));
            assertNull(generated.getCertificateChain("peer"));
            assertNull(s.identity);
        } finally {
            finish.countDown(); s.stop(); generated.close();
        }
    }

    @Test public void slowDiscoveryCannotDelayInvitationOrOverwriteItsNewSession() throws Exception {
        try (MockWebServer web = new MockWebServer()) {
            MemoryBridge bridge = new MemoryBridge();
            CountDownLatch polling = new CountDownLatch(1), invited = new CountDownLatch(1);
            AtomicBoolean firstPoll = new AtomicBoolean(true);
            web.setDispatcher(new Dispatcher() {
                @Override public MockResponse dispatch(RecordedRequest request) {
                    if (request.getPath().endsWith("/poll") && firstPoll.compareAndSet(true, false)) {
                        polling.countDown();
                        return new MockResponse().setBody("{\"status\":\"success\",\"state\":\"idle\"}")
                                .setHeadersDelay(3, TimeUnit.SECONDS);
                    }
                    if (request.getPath().endsWith("/invite")) invited.countDown();
                    return bridge.dispatch(request);
                }
            });
            web.start();
            Events events = new Events();
            try (PrivateChatRelay relay = new PrivateChatRelay(web.url("/").toString(), "alice", "test-A",
                    Collections.singleton("bob"), events, Runnable::run)) {
                relay.start();
                assertTrue(polling.await(2, TimeUnit.SECONDS));
                long clicked = System.nanoTime();
                relay.invite("bob");
                assertTrue("invite was queued behind slow discovery", invited.await(1500, TimeUnit.MILLISECONDS));
                assertTrue(TimeUnit.NANOSECONDS.toMillis(System.nanoTime() - clicked) < 1500);
                events.await("outgoing");
                // The canceled pre-invite idle answer must never close this new invitation.
                assertNull(events.phases.poll(3200, TimeUnit.MILLISECONDS));
                assertFalse(bridge.room.isEmpty());
            }
        }
    }

    @Test public void slowIncomingDiscoveryDoesNotDelayExplicitAcceptance() throws Exception {
        try (MockWebServer web = new MockWebServer()) {
            MemoryBridge bridge = new MemoryBridge();
            bridge.room = "1234567890abcdef1234567890abcdef";
            bridge.caller = "alice"; bridge.receiver = "bob"; bridge.inviteDevice = "test-device";
            CountDownLatch polling = new CountDownLatch(1), accepted = new CountDownLatch(1);
            AtomicInteger polls = new AtomicInteger();
            web.setDispatcher(new Dispatcher() {
                @Override public MockResponse dispatch(RecordedRequest request) {
                    MockResponse response = bridge.dispatch(request);
                    if (request.getPath().endsWith("/poll") && polls.incrementAndGet() == 2) {
                        polling.countDown();
                        response.setHeadersDelay(3, TimeUnit.SECONDS);
                    }
                    if (request.getPath().endsWith("/accept")) accepted.countDown();
                    return response;
                }
            });
            web.start();
            Events events = new Events();
            try (PrivateChatRelay relay = new PrivateChatRelay(web.url("/").toString(), "bob", "test-B",
                    Collections.singleton("alice"), events, Runnable::run)) {
                relay.start(); events.await("incoming");
                assertTrue(polling.await(2, TimeUnit.SECONDS));
                relay.accept();
                assertTrue("accept was queued behind slow discovery", accepted.await(1500, TimeUnit.MILLISECONDS));
            }
        }
    }

    @Test public void backgroundCloseCancelsDiscoveryAndStopsItsWorker() throws Exception {
        try (MockWebServer web = new MockWebServer()) {
            CountDownLatch polling = new CountDownLatch(1);
            web.setDispatcher(new Dispatcher() {
                @Override public MockResponse dispatch(RecordedRequest request) {
                    polling.countDown();
                    return new MockResponse().setBody("{\"status\":\"success\",\"state\":\"idle\"}")
                            .setHeadersDelay(4, TimeUnit.SECONDS);
                }
            });
            web.start();
            PrivateChatRelay relay = new PrivateChatRelay(web.url("/").toString(), "alice", "test-A",
                    Collections.singleton("bob"), new Events(), Runnable::run);
            try {
                relay.start(); assertTrue(polling.await(2, TimeUnit.SECONDS));
                java.lang.reflect.Field field = PrivateChatRelay.class.getDeclaredField("discovery");
                field.setAccessible(true);
                ExecutorService worker = (ExecutorService) field.get(relay);
                relay.close();
                assertTrue("poll cancellation did not release discovery", worker.awaitTermination(1500, TimeUnit.MILLISECONDS));
                java.lang.reflect.Field controlField = PrivateChatRelay.class.getDeclaredField("control");
                controlField.setAccessible(true);
                assertTrue("closed endpoint retained its scheduler",
                        ((ExecutorService) controlField.get(relay)).awaitTermination(1500, TimeUnit.MILLISECONDS));
            } finally { relay.close(); }
        }
    }

    @Test public void lateIncomingSnapshotCannotReopenAnExitedConversation() throws Exception {
        try (MockWebServer web = new MockWebServer()) {
            MemoryBridge bridge = new MemoryBridge();
            bridge.room = "1234567890abcdef1234567890abcdef";
            bridge.caller = "alice"; bridge.receiver = "bob"; bridge.inviteDevice = "test-device";
            CountDownLatch polling = new CountDownLatch(1);
            AtomicInteger polls = new AtomicInteger();
            web.setDispatcher(new Dispatcher() {
                @Override public MockResponse dispatch(RecordedRequest request) {
                    MockResponse response = bridge.dispatch(request);
                    if (request.getPath().endsWith("/poll") && polls.incrementAndGet() == 2) {
                        polling.countDown();
                        response.setHeadersDelay(2, TimeUnit.SECONDS);
                    }
                    return response;
                }
            });
            web.start();
            Events events = new Events();
            try (PrivateChatRelay relay = new PrivateChatRelay(web.url("/").toString(), "bob", "test-B",
                    Collections.singleton("alice"), events, Runnable::run)) {
                relay.start(); events.await("incoming");
                assertTrue(polling.await(2, TimeUnit.SECONDS));
                relay.leave(); events.await("idle");
                assertNull("late invitation reopened an exited room", events.phases.poll(2500, TimeUnit.MILLISECONDS));
            }
        }
    }

    @Test public void explicitExitCancelsSlowInvitationBeforeSendingLeave() throws Exception {
        try (MockWebServer web = new MockWebServer()) {
            MemoryBridge bridge = new MemoryBridge();
            CountDownLatch invited = new CountDownLatch(1), left = new CountDownLatch(1);
            web.setDispatcher(new Dispatcher() {
                @Override public MockResponse dispatch(RecordedRequest request) {
                    MockResponse response = bridge.dispatch(request);
                    if (request.getPath().endsWith("/invite")) {
                        invited.countDown();
                        response.setHeadersDelay(4, TimeUnit.SECONDS);
                    }
                    if (request.getPath().endsWith("/leave")) left.countDown();
                    return response;
                }
            });
            web.start();
            Events events = new Events();
            try (PrivateChatRelay relay = new PrivateChatRelay(web.url("/").toString(), "alice", "test-A",
                    Collections.singleton("bob"), events, Runnable::run)) {
                relay.start(); relay.invite("bob");
                assertTrue(invited.await(2, TimeUnit.SECONDS));
                relay.leave();
                assertTrue("exit was queued behind invite HTTP", left.await(1500, TimeUnit.MILLISECONDS));
                events.await("idle");
                assertTrue(bridge.room.isEmpty());
            }
        }
    }

    @Test public void closingActivityCannotCancelFinalLeaveAndTransientFailureIsRetried() throws Exception {
        try (MockWebServer web = new MockWebServer()) {
            MemoryBridge bridge = new MemoryBridge();
            CountDownLatch invited = new CountDownLatch(1), leaving = new CountDownLatch(1), left = new CountDownLatch(1);
            CountDownLatch reinvited = new CountDownLatch(1);
            AtomicInteger attempts = new AtomicInteger(), invitations = new AtomicInteger();
            web.setDispatcher(new Dispatcher() {
                @Override public MockResponse dispatch(RecordedRequest request) {
                    if (request.getPath().endsWith("/leave") && attempts.incrementAndGet() == 1) {
                        leaving.countDown();
                        return new MockResponse().setResponseCode(503).setHeadersDelay(200, TimeUnit.MILLISECONDS);
                    }
                    MockResponse response = bridge.dispatch(request);
                    if (request.getPath().endsWith("/invite") && response.getStatus().contains("200")) {
                        if (invitations.incrementAndGet() == 1) invited.countDown();
                        else reinvited.countDown();
                    }
                    if (request.getPath().endsWith("/leave")) left.countDown();
                    return response;
                }
            });
            web.start();
            String base = web.url("/").toString();
            Events events = new Events();
            PrivateChatRelay relay = new PrivateChatRelay(base, "alice", "test-A",
                    Collections.singleton("bob"), events, Runnable::run);
            try {
                relay.start(); relay.invite("bob");
                assertTrue(invited.await(2, TimeUnit.SECONDS));
                String previous = bridge.room;
                relay.leave();
                assertTrue(leaving.await(2, TimeUnit.SECONDS));
                relay.close(); relay.close(); // Activity stop/destroy can both close the same endpoint.
                assertTrue("the final leave was lost during teardown", left.await(3, TimeUnit.SECONDS));
                assertEquals(2, attempts.get());
                assertTrue(bridge.room.isEmpty());
                Events next = new Events();
                try (PrivateChatRelay reopened = new PrivateChatRelay(base, "alice", "test-A",
                        Collections.singleton("bob"), next, Runnable::run)) {
                    reopened.start(); reopened.invite("bob"); next.await("outgoing");
                    assertTrue("fresh invitation remained busy", reinvited.await(2, TimeUnit.SECONDS));
                    assertFalse(bridge.room.isEmpty());
                    assertNotEquals(previous, bridge.room);
                }
            } finally { relay.close(); }
        }
    }

    @Test public void queuedOldIdleCannotCloseReinviteWhileCleanupIsStillFinishing() throws Exception {
        try (MockWebServer web = new MockWebServer()) {
            MemoryBridge bridge = new MemoryBridge();
            CountDownLatch invited = new CountDownLatch(1), leaving = new CountDownLatch(1), release = new CountDownLatch(1);
            BlockingQueue<Runnable> main = new LinkedBlockingQueue<>();
            web.setDispatcher(new Dispatcher() {
                @Override public MockResponse dispatch(RecordedRequest request) {
                    MockResponse response = bridge.dispatch(request);
                    if (request.getPath().endsWith("/invite")) invited.countDown();
                    if (request.getPath().endsWith("/leave")) {
                        leaving.countDown();
                        try { release.await(2, TimeUnit.SECONDS); }
                        catch (InterruptedException e) { Thread.currentThread().interrupt(); }
                    }
                    return response;
                }
            });
            web.start();
            Events events = new Events();
            try (PrivateChatRelay relay = new PrivateChatRelay(web.url("/").toString(), "alice", "test-A",
                    Collections.singleton("bob"), events, main::add)) {
                relay.start(); relay.invite("bob");
                assertTrue(invited.await(2, TimeUnit.SECONDS));
                Runnable outgoing = main.poll(2, TimeUnit.SECONDS);
                assertNotNull(outgoing); outgoing.run(); events.await("outgoing");
                relay.leave();
                assertTrue(leaving.await(2, TimeUnit.SECONDS));
                relay.invite("bob"); // UI opened the new room before the worker can begin it.
                Runnable idle = main.poll(2, TimeUnit.SECONDS);
                assertNotNull(idle); idle.run();
                assertTrue("old idle closed the new invitation UI", events.phases.isEmpty());
            } finally { release.countDown(); }
        }
    }

    @Test public void newInviteIntentBeforeOldEndRunsStillSuppressesItsCloseCallback() throws Exception {
        try (MockWebServer web = new MockWebServer()) {
            MemoryBridge bridge = new MemoryBridge();
            CountDownLatch leaving = new CountDownLatch(1), releaseHttp = new CountDownLatch(1);
            CountDownLatch blocked = new CountDownLatch(1), releaseControl = new CountDownLatch(1);
            BlockingQueue<Runnable> main = new LinkedBlockingQueue<>();
            web.setDispatcher(new Dispatcher() {
                @Override public MockResponse dispatch(RecordedRequest request) {
                    MockResponse response = bridge.dispatch(request);
                    if (request.getPath().endsWith("/leave")) {
                        leaving.countDown();
                        try { releaseHttp.await(2, TimeUnit.SECONDS); }
                        catch (InterruptedException e) { Thread.currentThread().interrupt(); }
                    }
                    return response;
                }
            });
            web.start();
            Events events = new Events();
            try (PrivateChatRelay relay = new PrivateChatRelay(web.url("/").toString(), "alice", "test-A",
                    Collections.singleton("bob"), events, main::add)) {
                relay.start(); relay.invite("bob");
                Runnable outgoing = main.poll(2, TimeUnit.SECONDS);
                assertNotNull(outgoing); outgoing.run(); events.await("outgoing");
                java.lang.reflect.Field field = PrivateChatRelay.class.getDeclaredField("control");
                field.setAccessible(true);
                ((ExecutorService) field.get(relay)).execute(() -> {
                    blocked.countDown();
                    try { releaseControl.await(2, TimeUnit.SECONDS); }
                    catch (InterruptedException e) { Thread.currentThread().interrupt(); }
                });
                assertTrue(blocked.await(2, TimeUnit.SECONDS));
                relay.leave(); relay.invite("bob");
                releaseControl.countDown();
                assertTrue(leaving.await(2, TimeUnit.SECONDS));
                Runnable idle = main.poll(2, TimeUnit.SECONDS);
                assertNotNull(idle); idle.run();
                assertTrue("old end captured the new room's intent", events.phases.isEmpty());
            } finally { releaseControl.countDown(); releaseHttp.countDown(); }
        }
    }

    @Test public void closingAnIdleReceiverDoesNotRejectAnUnansweredInvitation() throws Exception {
        try (MockWebServer web = new MockWebServer()) {
            MemoryBridge bridge = new MemoryBridge();
            web.setDispatcher(bridge);
            web.start();
            String base = web.url("/").toString();
            Events a = new Events(), b = new Events(), other = new Events();
            try (PrivateChatRelay sender = new PrivateChatRelay(base,"alice","test-A",Collections.singleton("bob"),a,Runnable::run);
                 PrivateChatRelay receiver = new PrivateChatRelay(base,"bob","test-B",Collections.singleton("alice"),b,Runnable::run)) {
                sender.start(); sender.invite("bob"); a.await("outgoing");
                try (PrivateChatRelay idle = new PrivateChatRelay(base,"bob","test-B",Collections.singleton("alice"),other,Runnable::run)) {
                    idle.start();
                    other.await("incoming");
                    other.await("incoming"); // Can present it again once the app regains focus.
                }
                receiver.start(); b.await("incoming"); receiver.accept();
                a.await("verify"); b.await("verify"); assertEquals(a.comparison,b.comparison);
            }
        }
    }

    private static final class MemoryBridge extends Dispatcher {
        String room = "", caller, receiver, inviteDevice, acceptDevice;
        final Map<String,String> chunks = new HashMap<>();
        int bytes;
        boolean disclosed;
        @Override public synchronized MockResponse dispatch(RecordedRequest req) {
            try {
                JSONObject data = new JSONObject(req.getBody().readUtf8()), res = new JSONObject().put("status","success");
                String op = req.getPath().replace("/api/private_chat/",""), who = data.getString("phone");
                String dev = data.getString("device");
                if (!dev.matches("[0-9a-f]{32}") || !("Bearer test-" + ("alice".equals(who) ? "A" : "B"))
                        .equals(req.getHeader("Authorization"))) return new MockResponse().setResponseCode(401);
                if ("invite".equals(op)) {
                    if (!room.isEmpty() && (!room.equals(data.getString("session")) || !dev.equals(inviteDevice)))
                        return new MockResponse().setResponseCode(409);
                    room=data.getString("session"); caller=who; receiver=data.getString("peer"); inviteDevice=dev;
                } else if ("accept".equals(op)) {
                    acceptDevice=dev;
                } else if ("leave".equals(op)) {
                    if (room.equals(data.getString("session"))) {
                        chunks.clear(); room=""; acceptDevice=null;
                    }
                } else if (!"poll".equals(op)) {
                    if (room.isEmpty() || !room.equals(data.getString("session")))
                        return new MockResponse().setResponseCode(410);
                    int i=data.getInt("index");
                    if ("write".equals(op)) {
                        String encoded=data.getString("data"); chunks.put(who + ":" + i, encoded);
                        ByteString wire=ByteString.decodeBase64(encoded);
                        bytes += wire.size();
                        disclosed |= wire.utf8().contains(SECRET) || wire.utf8().contains("premature")
                                || wire.utf8().contains(PHOTO_MARKER);
                        res.put("next",i+1);
                    } else {
                        String key=(who.equals(caller) ? receiver : caller) + ":" + i;
                        res.put("index",i).put("data",chunks.containsKey(key) ? chunks.get(key) : "");
                    }
                    return new MockResponse().setBody(res.toString());
                }
                if (room.isEmpty()) res.put("state","idle");
                else res.put("session",room).put("peer",who.equals(caller) ? receiver : caller)
                        .put("initiator",who.equals(caller)).put("state",
                                acceptDevice != null ? "accepted" : who.equals(caller) ? "outgoing" : "incoming");
                return new MockResponse().setBody(res.toString());
            } catch (Exception e) { return new MockResponse().setResponseCode(400); }
        }
    }
}
