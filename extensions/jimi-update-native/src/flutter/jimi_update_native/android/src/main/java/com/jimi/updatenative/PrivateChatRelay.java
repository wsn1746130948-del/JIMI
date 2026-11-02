package com.jimi.updatenative;

import android.content.Context;
import android.os.Handler;
import android.os.Looper;
import java.io.Closeable;
import java.io.DataInputStream;
import java.io.DataOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import java.util.Collection;
import java.util.HashSet;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executor;
import java.util.concurrent.Executors;
import java.util.concurrent.RejectedExecutionException;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.ThreadPoolExecutor;
import java.util.concurrent.TimeUnit;
import javax.net.ssl.SSLContext;
import javax.net.ssl.SSLSocket;
import okhttp3.CacheControl;
import okhttp3.MediaType;
import okhttp3.OkHttpClient;
import okhttp3.Request;
import okhttp3.RequestBody;
import okhttp3.Response;
import okio.BufferedSource;
import okio.ByteString;
import org.json.JSONException;
import org.json.JSONObject;

/** Foreground-only. The VPS forwards opaque TLS records and coordinates invitations. */
public final class PrivateChatRelay implements AutoCloseable {
    public interface Listener {
        void onState(String phase, String peer, String sas);
        void onMessage(String text);
        void onError(String userMessage);
    }

    private static final int CHUNK = 16384, VERIFIED = 1, TEXT = 2;
    private final String url, owner, credential, device = id();
    private final Listener listener;
    private final Executor main;
    private final ScheduledExecutorService control = Executors.newSingleThreadScheduledExecutor();
    private final OkHttpClient http = new OkHttpClient.Builder().followRedirects(false).followSslRedirects(false)
            .retryOnConnectionFailure(false).connectTimeout(4, TimeUnit.SECONDS).callTimeout(7, TimeUnit.SECONDS).build();
    private Set<String> friends;
    private volatile Session live;
    private volatile boolean closed;
    private volatile long generation;
    private boolean started;
    private volatile boolean authRejected;

    boolean credentialRejected() { return authRejected; }

    public PrivateChatRelay(Context unused, String baseUrl, String account, String credential,
                            Collection<String> allowedFriends, Listener listener) {
        this(baseUrl, account, credential, allowedFriends, listener, new Handler(Looper.getMainLooper())::post);
    }

    PrivateChatRelay(String baseUrl, String account, String credential, Collection<String> allowedFriends,
                     Listener listener, Executor main) {
        okhttp3.HttpUrl base = okhttp3.HttpUrl.parse(baseUrl);
        if (base == null || !base.username().isEmpty() || !base.password().isEmpty() ||
                base.query() != null || base.fragment() != null || credential == null ||
                credential.isEmpty() || !PrivateChatWire.validAccount(account)) throw new IllegalArgumentException();
        url = base.toString().replaceAll("/+$", "") + "/api/private_chat/";
        this.owner = account; this.credential = credential; this.listener = listener; this.main = main;
        friends = new HashSet<>(allowedFriends);
    }

    public void setFriends(Collection<String> ids) {
        Set<String> copy = new HashSet<>(ids);
        submit(() -> {
            friends = copy;
            if (live != null && !friends.contains(live.peer)) end(live, "好友关系已变化", true);
        });
    }

    public void start() {
        submit(() -> {
            if (!started) { started = true; poll(); }
        });
    }

    private void poll() {
        if (closed || authRejected) return;
        Session s = live;
        if (s != null && !s.ready && s.expired()) {
            end(s, s.connecting ? "安全验证已超时，请重新邀请" : "邀请已超时，请重新邀请", true);
        } else if (s == null || !s.connecting) {
            try { observe(post("poll", new JSONObject())); }
            catch (Failure e) {
                if (e.code == 401) deny();
                else if (e.code == 403 && s != null) end(s, "当前账号或好友关系不允许临时聊天", false);
            } catch (Exception ignored) { /* Retry silent foreground discovery next tick. */ }
        }
        if (!closed && !authRejected)
            control.schedule(this::poll, live == null ? 4 : 1, TimeUnit.SECONDS);
    }

    private void observe(JSONObject data) throws JSONException {
        String state = data.getString("state");
        Session s = live;
        if ("idle".equals(state)) {
            if (s != null) end(s, "本次临时聊天已结束", false);
            return;
        }
        String peer = data.getString("peer"), room = data.getString("session");
        if (!room.matches("[0-9a-f]{32}") || !friends.contains(peer)) return;
        if (s != null && (!s.room.equals(room) || !s.peer.equals(peer))) {
            end(s, "本次临时聊天已结束", false);
            return;
        }
        if ("incoming".equals(state) && !data.getBoolean("initiator")) {
            if (s == null) s = begin(room, peer, false);
            state(s, "incoming", "");
        } else if ("accepted".equals(state) && s != null && !s.connecting &&
                data.getBoolean("initiator") == s.initiator && (s.initiator || s.acceptedHere)) {
            s.connecting = true;
            s.verificationStarted = System.nanoTime();
            Session session = s;
            s.io.execute(() -> secure(session));
        }
    }

    private Session begin(String room, String peer, boolean initiator) {
        generation++;
        return live = new Session(room, peer, initiator);
    }

    public void invite(String peer) {
        submit(() -> {
            if (authRejected) { error("请重新登录后开启临时加密聊天"); idle(generation); return; }
            if (live != null) { error("已有临时聊天邀请"); return; }
            if (!friends.contains(peer) || owner.equals(peer)) { error("仅能邀请当前好友"); idle(generation); return; }
            Session s = begin(id(), peer, true);
            state(s, "outgoing", "");
            try {
                JSONObject reply = post("invite", body(s).put("peer", peer));
                observe(reply);
            } catch (Failure e) {
                if (e.code == 401) deny();
                else if (e.code == 403) end(s, "当前账号或好友关系不允许临时聊天", false);
                else end(s, e.code == 409 ? "已有待处理的密聊邀请" : "暂时无法发送密聊邀请", false);
            } catch (Exception e) { end(s, "密聊邀请未能确认，请重试", true); }
        });
    }

    public void accept() {
        Session s = live;
        submit(() -> {
            if (s == null || live != s || s.initiator || s.connecting) return;
            try {
                s.acceptedHere = true;
                observe(post("accept", body(s)));
            } catch (Failure e) {
                if (e.code == 401) deny();
                else end(s, "此邀请已失效或不允许建立连接", true);
            } catch (Exception e) { end(s, "此邀请已失效或无法连接", true); }
        });
    }

    // Local pair is open only during these two connect/accept syscalls and
    // accepts solely the source port of our own socket. Its bytes are ciphertext.
    static Socket[] loopbackPair() throws IOException {
        InetAddress loop = InetAddress.getLoopbackAddress();
        Socket first = new Socket();
        try (ServerSocket listener = new ServerSocket()) {
            listener.bind(new InetSocketAddress(loop, 0), 1);
            listener.setSoTimeout(2000);
            first.connect(listener.getLocalSocketAddress(), 2000);
            Socket other = listener.accept();
            if (other.getPort() != first.getLocalPort()) { other.close(); throw new IOException(); }
            first.setTcpNoDelay(true); other.setTcpNoDelay(true);
            return new Socket[]{first, other};
        } catch (IOException e) { first.close(); throw e; }
    }

    private void secure(Session s) {
        try {
            SSLContext tls = PrivateChatWire.identity();
            Socket[] ends = loopbackPair();
            synchronized (s) {
                if (s.stopped) { ends[0].close(); ends[1].close(); return; }
                s.app = ends[0]; s.pipe = ends[1];
            }
            s.io.execute(() -> pumpSend(s));
            s.io.execute(() -> pumpRead(s));
            try (SSLSocket socket = (SSLSocket)tls.getSocketFactory().createSocket(ends[0], "jimi-peer", 0, true)) {
                conversation(s, socket);
            }
        } catch (Exception e) { fail(s); }
    }

    private void conversation(Session s, SSLSocket socket) throws Exception {
        PrivateChatWire.handshake(socket, s.initiator);
        DataOutputStream out = new DataOutputStream(socket.getOutputStream());
        DataInputStream in = new DataInputStream(socket.getInputStream());
        if (s.initiator) PrivateChatWire.hello(out, owner, s.peer);
        if (!s.peer.equals(PrivateChatWire.readHello(in, owner))) throw new IOException();
        if (!s.initiator) PrivateChatWire.hello(out, owner, s.peer);
        String code = PrivateChatWire.compareCode(socket, s.initiator, owner, s.peer, in, out);
        socket.setSoTimeout(0); // VPS read loop detects closure/timeout; control owns consent deadline.
        submit(() -> {
            if (live == s) { s.out = out; state(s, "verify", code); }
        });
        while (!s.stopped) {
            int tag = in.readUnsignedByte();
            if (tag == VERIFIED && !s.remoteConfirmed) {
                s.remoteConfirmed = true;
                submit(() -> ready(s));
            } else if (tag == TEXT && s.localConfirmed && s.remoteConfirmed) {
                String text = PrivateChatWire.readText(in, PrivateChatWire.MAX_TEXT);
                // A hostile participant must not flood the Android main queue.
                if (s.tooManyMessages()) throw new IOException();
                submit(() -> {
                    if (live == s && s.ready)
                        main.execute(() -> { if (!closed && live == s && !s.stopped) listener.onMessage(text); });
                });
            } else throw new IOException();
        }
    }

    public void verify() {
        Session s = live;
        submit(() -> {
            if (s == null || live != s || s.out == null || s.localConfirmed) return;
            s.localConfirmed = true;
            write(s, VERIFIED, null);
            ready(s);
        });
    }

    private void ready(Session s) {
        if (live == s && s.localConfirmed && s.remoteConfirmed && !s.ready) {
            s.ready = true; state(s, "ready", "");
        }
    }

    public void send(String text) {
        Session s = live;
        if (s == null || !s.ready || text == null || text.isEmpty() ||
                text.getBytes(StandardCharsets.UTF_8).length > PrivateChatWire.MAX_TEXT) {
            error("请先核对安全码，或缩短消息后再发送"); return;
        }
        write(s, TEXT, text);
    }

    private void write(Session s, int tag, String text) {
        try {
            s.writer.execute(() -> {
                if (s.stopped) return;
                try {
                    s.out.writeByte(tag);
                    if (tag == TEXT) PrivateChatWire.writeText(s.out, text, PrivateChatWire.MAX_TEXT);
                    s.out.flush();
                } catch (IOException e) { fail(s); }
            });
        } catch (RejectedExecutionException e) { fail(s); }
    }

    private void pumpSend(Session s) {
        try {
            InputStream in = s.pipe.getInputStream();
            byte[] buf = new byte[CHUNK];
            for (int seq = 0; !s.stopped; seq++) {
                int n = in.read(buf);
                if (n < 1) throw new IOException();
                JSONObject packet = body(s).put("index", seq)
                        .put("data", ByteString.of(buf, 0, n).base64());
                if (exchange(s, "write", packet).getInt("next") != seq + 1) throw new IOException();
            }
        } catch (Exception e) { fail(s); }
    }

    private void pumpRead(Session s) {
        try {
            OutputStream out = s.pipe.getOutputStream();
            int seq = 0, empty = 0;
            while (!s.stopped) {
                JSONObject response = exchange(s, "read", body(s).put("index", seq));
                if (response.getInt("index") != seq) throw new IOException();
                String data = response.getString("data");
                if (data.isEmpty()) {
                    Thread.sleep(Math.min(s.ready ? 800 : 200, 80L * ++empty));
                    continue;
                }
                ByteString wire = ByteString.decodeBase64(data);
                if (wire == null || wire.size() == 0 || wire.size() > CHUNK) throw new IOException();
                wire.write(out); out.flush(); seq++; empty = 0;
            }
        } catch (Exception e) { fail(s); }
    }

    private JSONObject exchange(Session s, String route, JSONObject data) throws Exception {
        long until = System.nanoTime() + TimeUnit.SECONDS.toNanos(12);
        while (!closed && !s.stopped) {
            try { return post(route, data); }
            catch (IOException e) {
                if ((e instanceof Failure && ((Failure)e).code != 429 && ((Failure)e).code < 500)
                        || System.nanoTime() >= until) throw e;
                Thread.sleep(250); // retry exactly the same index and bytes
            }
        }
        throw new IOException();
    }

    public void leave() {
        Session s = live;
        if (s != null) s.explicitExit = true;
        submit(() -> { if (live != null && (s == null || live == s)) end(live, null, true); });
    }

    public void close() {
        closed = true;
        Session s = live;
        if (s != null) s.stop();
        http.dispatcher().cancelAll();
        try {
            control.execute(() -> {
                Session current = live;
                if (current != null) {
                    current.stop();
                    // A device that only saw an invitation must not cancel it for another device.
                    if (current.initiator || current.acceptedHere || current.explicitExit) notifyLeave(current);
                }
                live = null;
                http.connectionPool().evictAll(); control.shutdownNow();
            });
        } catch (RejectedExecutionException ignored) {}
    }

    private void deny() {
        authRejected = true;
        if (live != null) end(live, "请重新登录后开启临时加密聊天", false);
        else error("请重新登录后开启临时加密聊天");
    }

    private void fail(Session s) {
        if (s.stopped || closed) return;
        submit(() -> { if (live == s) end(s, "连接已结束，临时消息已清除", true); });
    }

    private void end(Session s, String message, boolean tellServer) {
        if (live != s) return;
        live = null; long epoch = ++generation;
        s.stop();
        main.execute(() -> {
            if (!closed && generation == epoch && live == null) {
                if (message != null) listener.onError(message);
                listener.onState("idle","","");
            }
        });
        if (tellServer) notifyLeave(s);
    }

    private void notifyLeave(Session s) {
        try { post("leave", body(s)); } catch (Exception ignored) { /* server TTL also expires it */ }
    }

    private void state(Session s, String state, String sas) {
        main.execute(() -> { if (!closed && live == s && !s.stopped) listener.onState(state,s.peer,sas); });
    }

    private void idle(long epoch) {
        main.execute(() -> { if (!closed && generation == epoch && live == null) listener.onState("idle","",""); });
    }

    private void error(String message) {
        main.execute(() -> { if (!closed) listener.onError(message); });
    }

    private void submit(Runnable work) {
        if (!closed) try { control.execute(() -> { if (!closed) work.run(); }); }
        catch (RejectedExecutionException ignored) {}
    }

    private static String id() { return UUID.randomUUID().toString().replace("-", ""); }
    private static JSONObject body(Session s) throws JSONException { return new JSONObject().put("session",s.room); }

    private JSONObject post(String route, JSONObject data) throws IOException, JSONException {
        data.put("phone",owner).put("device",device);
        Request request = new Request.Builder().url(url + route).header("Authorization","Bearer " + credential)
                .cacheControl(new CacheControl.Builder().noCache().noStore().build())
                .post(RequestBody.create(data.toString(), MediaType.get("application/json; charset=utf-8"))).build();
        try (Response response = http.newCall(request).execute()) {
            if (!response.isSuccessful()) throw new Failure(response.code());
            if (response.body() == null) throw new IOException();
            BufferedSource source = response.body().source();
            if (source.request(32769)) throw new IOException();
            JSONObject result = new JSONObject(source.readUtf8());
            if (!"success".equals(result.optString("status"))) throw new IOException();
            return result;
        }
    }

    private static final class Failure extends IOException {
        final int code;
        Failure(int code) { this.code = code; }
    }

    private static final class Session {
        final String room, peer;
        final boolean initiator;
        long verificationStarted = System.nanoTime();
        final ExecutorService io = Executors.newFixedThreadPool(3);
        final ThreadPoolExecutor writer = new ThreadPoolExecutor(1,1,0L,TimeUnit.SECONDS,
                new ArrayBlockingQueue<>(32));
        volatile Socket app, pipe;
        volatile DataOutputStream out;
        volatile boolean stopped, localConfirmed, remoteConfirmed, ready, explicitExit;
        boolean connecting, acceptedHere;
        long window;
        int count;
        Session(String room,String peer,boolean initiator) {
            this.room=room; this.peer=peer; this.initiator=initiator;
        }
        boolean expired() { return System.nanoTime()-verificationStarted > TimeUnit.SECONDS.toNanos(75); }
        boolean tooManyMessages() {
            long now = System.nanoTime();
            if (now-window > TimeUnit.SECONDS.toNanos(1)) { window = now; count = 0; }
            return ++count > 16;
        }
        synchronized void stop() {
            stopped = true;
            for (Closeable item : Arrays.asList(app, pipe))
                if (item != null) try { item.close(); } catch (IOException ignored) {}
            writer.shutdownNow(); io.shutdownNow();
        }
    }
}
