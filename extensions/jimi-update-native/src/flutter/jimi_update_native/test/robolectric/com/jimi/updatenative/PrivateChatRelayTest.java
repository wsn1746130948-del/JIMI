package com.jimi.updatenative;

import static org.junit.Assert.*;
import java.util.Collections;
import java.util.HashMap;
import java.util.Map;
import java.util.concurrent.BlockingQueue;
import java.util.concurrent.LinkedBlockingQueue;
import java.util.concurrent.TimeUnit;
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
    static class Events implements PrivateChatRelay.Listener {
        final BlockingQueue<String> phases = new LinkedBlockingQueue<>(), messages = new LinkedBlockingQueue<>();
        volatile String comparison;
        public void onState(String phase, String peer, String code) {
            if ("verify".equals(phase)) comparison = code;
            phases.add(phase);
        }
        public void onMessage(String text) { messages.add(text); }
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
            first.verify(); first.send("premature");
            assertNull(b.messages.poll(300,TimeUnit.MILLISECONDS));
            second.verify(); a.await("ready"); b.await("ready");
            first.send(SECRET); assertEquals(SECRET,b.messages.poll(10,TimeUnit.SECONDS));
            second.send("收到"); assertEquals("收到",a.messages.poll(10,TimeUnit.SECONDS));
            first.leave(); a.await("idle"); b.await("idle");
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
                    room=data.getString("session"); caller=who; receiver=data.getString("peer"); inviteDevice=dev;
                } else if ("accept".equals(op)) {
                    acceptDevice=dev;
                } else if ("leave".equals(op)) {
                    chunks.clear(); room=""; acceptDevice=null;
                } else if (!"poll".equals(op)) {
                    if (room.isEmpty() || !room.equals(data.getString("session")))
                        return new MockResponse().setResponseCode(410);
                    int i=data.getInt("index");
                    if ("write".equals(op)) {
                        String encoded=data.getString("data"); chunks.put(who + ":" + i, encoded);
                        ByteString wire=ByteString.decodeBase64(encoded);
                        bytes+=wire.size(); disclosed |= wire.utf8().contains(SECRET) || wire.utf8().contains("premature");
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
