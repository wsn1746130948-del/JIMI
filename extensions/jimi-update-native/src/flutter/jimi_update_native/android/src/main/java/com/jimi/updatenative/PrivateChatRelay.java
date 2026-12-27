// 维护说明（职责与约束）
// 密聊加密帧收发与连接状态机；服务端只接触转发用的密文载荷。
// 发送队列、重试和收包计数都有会话边界；关闭时取消等待并清理暂存的明密文缓冲。
// 网络失败与对方退出不同，不应把一次超时当作消息已送达。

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
import java.util.concurrent.Future;
import java.util.concurrent.RejectedExecutionException;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.ScheduledFuture;
import java.util.concurrent.ThreadPoolExecutor;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicLong;
import javax.net.ssl.SSLSocket;
import okhttp3.CacheControl;
import okhttp3.Call;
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
        /** The callee owns the bytes and must wipe them when no longer displayed. */
        default void onTextBytes(byte[] utf8) {
            try { onMessage(new String(utf8, StandardCharsets.UTF_8)); }
            finally { Arrays.fill(utf8, (byte) 0); }
        }
        default void onPhoto(byte[] jpeg) { Arrays.fill(jpeg, (byte) 0); }
        void onError(String userMessage);
    }

    private static final int CHUNK = 16384, VERIFIED = 1, TEXT = 2, PHOTO = 3;
    private final String url, owner, credential, device = id();
    private final Listener listener;
    private final Executor main;
    private final ScheduledExecutorService control = Executors.newSingleThreadScheduledExecutor();
    // Discovery must never hold the state/consent queue behind a slow HTTP poll.
    // One worker and one in-flight call are shared for this foreground endpoint.
    private final ExecutorService discovery = new ThreadPoolExecutor(1, 1, 0L, TimeUnit.MILLISECONDS,
            new ArrayBlockingQueue<>(1));
    private ScheduledFuture<?> nextPoll;
    private volatile Call discoveryCall;
    private volatile Call commandCall;
    private long discoveryEpoch;
    private final OkHttpClient http = new OkHttpClient.Builder().followRedirects(false).followSslRedirects(false)
            .retryOnConnectionFailure(false).connectTimeout(4, TimeUnit.SECONDS).callTimeout(7, TimeUnit.SECONDS).build();
    // Closing the Activity cancels ordinary traffic. The final idempotent leave
    // must survive that cancellation, without keeping TLS keys or message data.
    private final OkHttpClient cleanupHttp = http.newBuilder()
            .dispatcher(new okhttp3.Dispatcher()).connectionPool(new okhttp3.ConnectionPool())
            .connectTimeout(2, TimeUnit.SECONDS).callTimeout(3, TimeUnit.SECONDS).build();
    private Set<String> friends;
    private volatile Session live;
    private volatile boolean closed;
    private volatile long generation;
    private final AtomicLong userIntent = new AtomicLong();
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

    // The scheduler owns state only. Slow discovery runs separately; user intent
    // cancels its exact Call and epoch before invite/accept, so stale idle replies
    // cannot erase a newly created session and no unbounded workers are created.
    private void poll() {
        nextPoll = null;
        if (closed || authRejected) return;
        Session s = live;
        if (s != null && !s.stopped && !s.ready && s.expired()) {
            end(s, s.connecting ? "安全验证已超时，请重新邀请" : "邀请已超时，请重新邀请", true);
        } else if (s == null || (!s.stopped && !s.connecting)) {
            if (discoveryCall != null) return;
            final long epoch = ++discoveryEpoch;
            try {
                final Call call = newCall("poll", new JSONObject());
                discoveryCall = call;
                discovery.execute(() -> {
                    JSONObject response = null;
                    int failure = 0;
                    try { response = execute(call); }
                    catch (Failure error) { failure = error.code; }
                    catch (Exception ignored) { /* Only retry this foreground discovery. */ }
                    final JSONObject reply = response;
                    final int code = failure;
                    submit(() -> {
                        if (discoveryEpoch != epoch || discoveryCall != call) return;
                        discoveryCall = null;
                        if (code == 401) deny();
                        else if (code == 403 && live != null) end(live, "当前账号或好友关系不允许临时聊天", false);
                        else if (reply != null) {
                            try { observe(reply); } catch (JSONException ignored) { }
                        }
                        schedulePoll(pollDelay());
                    });
                });
                return;
            } catch (Exception unavailable) {
                cancelDiscovery();
            }
        }
        schedulePoll(pollDelay());
    }

    private long pollDelay() {
        Session s = live;
        return s == null ? 1500 : s.connecting ? 1000 : 250;
    }

    private void schedulePoll(long delayMs) {
        if (nextPoll != null) nextPoll.cancel(false);
        nextPoll = null;
        if (started && !closed && !authRejected)
            nextPoll = control.schedule(this::poll, delayMs, TimeUnit.MILLISECONDS);
    }

    private void cancelDiscovery() {
        discoveryEpoch++;
        if (nextPoll != null) nextPoll.cancel(false);
        nextPoll = null;
        Call old = discoveryCall;
        discoveryCall = null;
        if (old != null) old.cancel();
    }

    private void observe(JSONObject data) throws JSONException {
        String state = data.getString("state");
        Session s = live;
        if (closed || (s != null && s.stopped)) return;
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
            if (s == null) s = begin(room, peer, false, userIntent.get());
            state(s, "incoming", "");
        } else if ("accepted".equals(state) && s != null && !s.connecting &&
                data.getBoolean("initiator") == s.initiator && (s.initiator || s.acceptedHere)) {
            s.connecting = true;
            s.verificationStarted = System.nanoTime();
            Session session = s;
            s.io.execute(() -> secure(session));
        }
    }

    private Session begin(String room, String peer, boolean initiator, long intent) {
        generation++;
        Session s = new Session(room, peer, initiator);
        s.eventIntent = intent;
        return live = s;
    }

    public void invite(String peer) {
        long intent = userIntent.incrementAndGet();
        submit(() -> {
            if (userIntent.get() != intent) return;
            if (authRejected) { error("请重新登录后开启临时加密聊天"); idle(generation); return; }
            if (live != null) { error("已有临时聊天邀请"); return; }
            if (!friends.contains(peer) || owner.equals(peer)) { error("仅能邀请当前好友"); idle(generation); return; }
            cancelDiscovery();
            Session s = begin(id(), peer, true, intent);
            s.prepareIdentity();
            state(s, "outgoing", "");
            try {
                JSONObject reply = command(s, "invite", body(s).put("peer", peer), intent);
                observe(reply);
            } catch (Failure e) {
                if (e.code == 401) deny();
                else if (e.code == 403) end(s, "当前账号或好友关系不允许临时聊天", false);
                else end(s, e.code == 409 ? "已有待处理的密聊邀请" : "暂时无法发送密聊邀请", false);
            } catch (Exception e) { end(s, "密聊邀请未能确认，请重试", true); }
            finally { schedulePoll(pollDelay()); }
        });
    }

    public void accept() {
        Session s = live;
        long intent = userIntent.get();
        submit(() -> {
            if (s == null || live != s || s.initiator || s.connecting) return;
            cancelDiscovery();
            s.prepareIdentity();
            try {
                s.acceptedHere = true;
                observe(command(s, "accept", body(s), intent));
            } catch (Failure e) {
                if (e.code == 401) deny();
                else end(s, "此邀请已失效或不允许建立连接", true);
            } catch (Exception e) { end(s, "此邀请已失效或无法连接", true); }
            finally { schedulePoll(pollDelay()); }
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

    // 审阅说明：会话独占临时 TLS 身份与本地回环连接；网络中继只承载加密后的传输字节。
    private void secure(Session s) {
        try (PrivateChatWire.Identity identity = s.awaitIdentity()) {
            synchronized (s) {
                if (s.stopped) return;
            }
            Socket[] ends = loopbackPair();
            synchronized (s) {
                if (s.stopped) { ends[0].close(); ends[1].close(); return; }
                s.app = ends[0]; s.pipe = ends[1];
            }
            s.io.execute(() -> pumpSend(s));
            s.io.execute(() -> pumpRead(s));
            try (SSLSocket socket = identity.socket(ends[0])) {
                synchronized (s) {
                    if (s.stopped) return;
                    s.tls = socket;
                }
                identity.handshake(socket, s.initiator);
                synchronized (s) {
                    if (s.stopped) return;
                    s.photos = PrivateChatWire.peerSupportsPhotos(socket);
                }
                conversation(s, socket);
            }
        } catch (Exception e) { fail(s); }
    }

    // 审阅说明：双方账号与证书参与安全码绑定，双端明确确认前不接受文本或照片帧。
    private void conversation(Session s, SSLSocket socket) throws Exception {
        DataOutputStream out = new DataOutputStream(socket.getOutputStream());
        DataInputStream in = new DataInputStream(socket.getInputStream());
        if (s.initiator) PrivateChatWire.hello(out, owner, s.peer);
        if (!s.peer.equals(PrivateChatWire.readHello(in, owner))) throw new IOException();
        if (!s.initiator) PrivateChatWire.hello(out, owner, s.peer);
        String code = PrivateChatWire.compareCode(socket, s.initiator, owner, s.peer, in, out);
        socket.setSoTimeout(0); // VPS read loop detects closure/timeout; control owns consent deadline.
        synchronized (s) {
            if (s.stopped) return;
            s.out = out;
        }
        state(s, "verify", code);
        while (!s.stopped) {
            int tag = in.readUnsignedByte();
            if (tag == VERIFIED && !s.remoteConfirmed) {
                s.remoteConfirmed = true;
                submit(() -> ready(s));
            } else if ((tag == TEXT || (tag == PHOTO && s.photos)) && s.localConfirmed && s.remoteConfirmed) {
                if (s.tooManyMessages()) throw new IOException();
                receive(s, tag, in);
            } else throw new IOException();
        }
    }

    // 审阅说明：先验帧长度再分配受预算约束的缓冲；主线程确认当前会话后才转移给 UI。
    private void receive(Session s, int tag, DataInputStream in) throws IOException {
        int length = tag == TEXT ? in.readUnsignedShort() : in.readInt();
        if (length <= 0 || length > (tag == TEXT ? PrivateChatWire.MAX_TEXT : PrivateChatWire.MAX_PHOTO))
            throw new IOException();
        byte[] payload = s.buffer(length, null);
        if (payload == null) throw new IOException();
        boolean queued = false;
        try {
            in.readFully(payload);
            if (tag == TEXT) PrivateChatWire.validateText(payload);
            else if (!jpegEnvelope(payload)) throw new IOException();
            if (s.stopped) return;
            submit(() -> {
                if (live != s || !s.ready) { s.wipe(payload); return; }
                main.execute(() -> {
                    if (closed || live != s || !s.transfer(payload)) { s.wipe(payload); return; }
                    if (tag == PHOTO) listener.onPhoto(payload);
                    else listener.onTextBytes(payload);
                });
            });
            queued = true;
        } finally {
            // A close racing readFully may precede its final copy into this buffer.
            if (!queued) s.wipe(payload);
        }
    }

    private static boolean jpegEnvelope(byte[] data) {
        int n = data.length;
        return n >= 4 && data[0] == (byte) 0xff && data[1] == (byte) 0xd8 &&
                data[n - 2] == (byte) 0xff && data[n - 1] == (byte) 0xd9;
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
        if (live == s && !s.stopped && s.localConfirmed && s.remoteConfirmed && !s.ready) {
            s.ready = true; state(s, "ready", "");
        }
    }

    public void send(String text) {
        byte[] bytes = text == null ? new byte[0] : text.getBytes(StandardCharsets.UTF_8);
        try { if (!sendTextBytes(bytes)) error("请先核对安全码，或缩短消息后再发送"); }
        finally { Arrays.fill(bytes, (byte) 0); }
    }

    public boolean supportsPhotos() {
        Session s = live;
        return !closed && s != null && s.ready && s.photos && !s.stopped;
    }

    public boolean sendTextBytes(byte[] utf8) {
        Session s = live;
        if (closed || s == null || !s.ready || utf8 == null || utf8.length == 0 ||
                utf8.length > PrivateChatWire.MAX_TEXT) return false;
        try { PrivateChatWire.validateText(utf8); } catch (IOException invalid) { return false; }
        return write(s, TEXT, utf8);
    }

    public boolean sendPhoto(byte[] jpeg) {
        Session s = live;
        if (closed || s == null || !s.ready || !s.photos || jpeg == null ||
                jpeg.length > PrivateChatWire.MAX_PHOTO || !jpegEnvelope(jpeg)) return false;
        return write(s, PHOTO, jpeg);
    }

    // 审阅说明：写队列保存自己的字节副本；调用者可清理原输入，队列完成或拒绝时擦除副本。
    private boolean write(Session s, int tag, byte[] original) {
        byte[] payload = original == null ? null : s.buffer(original.length, original);
        if (original != null && payload == null) return false;
        try {
            s.writer.execute(() -> {
                try {
                    DataOutputStream out = s.out;
                    if (s.stopped || out == null) return;
                    out.writeByte(tag);
                    if (payload != null) {
                        if (tag == TEXT) out.writeShort(payload.length);
                        else out.writeInt(payload.length);
                        out.write(payload);
                    }
                    out.flush();
                } catch (IOException e) { fail(s); }
                finally { if (payload != null) s.wipe(payload); }
            });
            return true;
        } catch (RejectedExecutionException e) {
            if (payload != null) s.wipe(payload);
            if (tag == VERIFIED) fail(s);
            return false;
        }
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
                // A TLS flight can immediately produce a peer reply. Wake the
                // read backoff instead of adding its full idle delay to it.
                s.wakeRead();
            }
        } catch (Exception e) { fail(s); }
    }

    private void pumpRead(Session s) {
        try {
            OutputStream out = s.pipe.getOutputStream();
            int seq = 0, empty = 0;
            while (!s.stopped) {
                long wake = s.readSignal();
                JSONObject response = exchange(s, "read", body(s).put("index", seq));
                if (response.getInt("index") != seq) throw new IOException();
                String data = response.getString("data");
                if (data.isEmpty()) {
                    // Initial TLS/identity exchange needs several round trips. Avoid
                    // an extra 80–200 ms idle delay on every handshake flight.
                    boolean negotiating = !s.ready && s.out == null;
                    s.awaitRead(wake, negotiating ? Math.min(60, 20L * ++empty)
                            : Math.min(s.ready ? 800 : 200, 80L * ++empty));
                    continue;
                }
                ByteString wire = ByteString.decodeBase64(data);
                if (wire == null || wire.size() == 0 || wire.size() > CHUNK) throw new IOException();
                wire.write(out); out.flush(); seq++; empty = 0;
            }
        } catch (Exception e) { fail(s); }
    }

    // 审阅说明：只在临时失败时重试完全相同的序号和字节，避免接收方重复消费或跳号。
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
        long intent = userIntent.incrementAndGet();
        Session s = live;
        if (s != null) {
            s.eventIntent = intent;
            s.explicitExit = true;
            s.stop();
        }
        Call pending = commandCall;
        if (pending != null) pending.cancel();
        submit(() -> { if (live != null && (s == null || live == s)) end(live, null, true); });
    }

    // 审阅说明：先同步停止会话资源并取消 HTTP，再在控制队列尽力通知离开；服务器 TTL 负责最终兜底。
    public synchronized void close() {
        if (closed) return;
        closed = true;
        userIntent.incrementAndGet();
        Session s = live;
        if (s != null) s.stop();
        Call poll = discoveryCall;
        if (poll != null) poll.cancel();
        discovery.shutdownNow();
        http.dispatcher().cancelAll();
        try {
            control.execute(() -> {
                cancelDiscovery();
                Session current = live;
                if (current != null) {
                    current.stop();
                    // A device that only saw an invitation must not cancel it for another device.
                    if (current.initiator || current.acceptedHere || current.explicitExit) notifyLeave(current);
                    else current.room = "";
                }
                live = null;
                http.connectionPool().evictAll();
                cleanupHttp.connectionPool().evictAll();
                control.shutdownNow();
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
        s.stop();
        submit(() -> { if (live == s) end(s, "连接已结束，临时消息已清除", true); });
    }

    private void end(Session s, String message, boolean tellServer) {
        if (live != s) return;
        // An in-flight pre-exit invitation snapshot must not recreate the room
        // after the user has left it, even if the HTTP reply arrives much later.
        cancelDiscovery();
        live = null; long epoch = ++generation;
        long intent = s.eventIntent;
        s.stop();
        main.execute(() -> {
            if (!closed && generation == epoch && userIntent.get() == intent && live == null) {
                if (message != null) listener.onError(message);
                listener.onState("idle","","");
            }
        });
        if (tellServer) notifyLeave(s);
        else s.room = "";
        schedulePoll(pollDelay());
    }

    private void notifyLeave(Session s) {
        String room = s.room;
        s.room = ""; // Only the routing ID survives; stop() has already wiped keys and content.
        if (room.isEmpty()) return;
        try {
            for (int attempt = 0; attempt < 3; attempt++) {
                try {
                    execute(newCall(cleanupHttp, "leave", new JSONObject().put("session", room)));
                    return;
                } catch (Failure failure) {
                    if (failure.code < 500 && failure.code != 429) return;
                } catch (IOException transientFailure) {
                    // A lost request/response is safe to repeat for this exact room ID.
                }
                if (attempt < 2) Thread.sleep(200L * (attempt + 1));
            }
        } catch (InterruptedException interrupted) {
            Thread.currentThread().interrupt();
        } catch (JSONException invalid) {
            // Local routing data only; no message or credentials are logged.
        } finally {
            cleanupHttp.connectionPool().evictAll();
        }
    }

    private void state(Session s, String state, String sas) {
        main.execute(() -> { if (!closed && live == s && !s.stopped) listener.onState(state,s.peer,sas); });
    }

    private void idle(long epoch) {
        long intent = userIntent.get();
        main.execute(() -> { if (!closed && generation == epoch && userIntent.get() == intent && live == null)
            listener.onState("idle","",""); });
    }

    private void error(String message) {
        long intent = userIntent.get();
        main.execute(() -> { if (!closed && userIntent.get() == intent) listener.onError(message); });
    }

    private void submit(Runnable work) {
        if (!closed) try { control.execute(() -> { if (!closed) work.run(); }); }
        catch (RejectedExecutionException ignored) {}
    }

    private static String id() { return UUID.randomUUID().toString().replace("-", ""); }
    private static JSONObject body(Session s) throws JSONException { return new JSONObject().put("session",s.room); }

    private JSONObject post(String route, JSONObject data) throws IOException, JSONException {
        return execute(newCall(route, data));
    }

    private JSONObject command(Session s, String route, JSONObject data, long intent) throws IOException, JSONException {
        Call call = newCall(route, data);
        commandCall = call;
        try {
            // Cover an exit between constructing the request and publishing it.
            if (closed || s.stopped || userIntent.get() != intent) throw new IOException("session closed");
            return execute(call);
        } finally {
            if (commandCall == call) commandCall = null;
        }
    }

    private Call newCall(String route, JSONObject data) throws JSONException {
        return newCall(http, route, data);
    }

    private Call newCall(OkHttpClient client, String route, JSONObject data) throws JSONException {
        data.put("phone",owner).put("device",device);
        Request request = new Request.Builder().url(url + route).header("Authorization","Bearer " + credential)
                .cacheControl(new CacheControl.Builder().noCache().noStore().build())
                .post(RequestBody.create(data.toString(), MediaType.get("application/json; charset=utf-8"))).build();
        return client.newCall(request);
    }

    private JSONObject execute(Call call) throws IOException, JSONException {
        try (Response response = call.execute()) {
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

    static final class Session {
        volatile String room, peer;
        final boolean initiator;
        long verificationStarted = System.nanoTime();
        final ExecutorService io = Executors.newFixedThreadPool(3);
        final ThreadPoolExecutor writer = new ThreadPoolExecutor(1,1,0L,TimeUnit.SECONDS,
                new ArrayBlockingQueue<>(32));
        volatile Socket app, pipe;
        volatile DataOutputStream out;
        PrivateChatWire.Identity identity;
        private Future<PrivateChatWire.Identity> preparedIdentity;
        SSLSocket tls;
        volatile boolean photos;
        // Includes partial reads, queued writes and callbacks waiting on Android's UI.
        final Set<byte[]> buffers = new HashSet<>();
        int allocated;
        volatile boolean stopped, localConfirmed, remoteConfirmed, ready, explicitExit;
        volatile long eventIntent;
        boolean connecting, acceptedHere;
        private long readWake;
        long window;
        int count;
        Session(String room,String peer,boolean initiator) {
            this.room=room; this.peer=peer; this.initiator=initiator;
        }
        boolean expired() { return System.nanoTime()-verificationStarted > TimeUnit.SECONDS.toNanos(75); }
        interface IdentityFactory { PrivateChatWire.Identity create() throws Exception; }
        void prepareIdentity() { prepareIdentity(PrivateChatWire::identity); }
        synchronized void prepareIdentity(IdentityFactory factory) {
            if (stopped || preparedIdentity != null) return;
            // Use this session's existing bounded worker count while its
            // invitation/accept HTTP request is in flight. Never cache keys
            // across sessions or prepare merely because an invite was seen.
            preparedIdentity = io.submit(() -> {
                PrivateChatWire.Identity created = factory.create();
                synchronized (Session.this) {
                    // Providers need not honor interruption during keygen.
                    // An identity returned after exit must still be retired.
                    if (stopped) { created.close(); throw new IOException("session closed"); }
                    identity = created;
                }
                return created;
            });
        }
        PrivateChatWire.Identity awaitIdentity() throws Exception {
            Future<PrivateChatWire.Identity> preparation;
            synchronized (this) {
                if (stopped) throw new IOException("session closed");
                prepareIdentity();
                preparation = preparedIdentity;
            }
            return preparation.get();
        }
        synchronized long readSignal() { return readWake; }
        synchronized void wakeRead() { readWake++; notifyAll(); }
        synchronized void awaitRead(long observed, long delayMs) throws InterruptedException {
            // Check the generation under the same monitor as wait: a write
            // acknowledged during the HTTP read must not become a lost wakeup.
            if (!stopped && readWake == observed) wait(delayMs);
        }
        synchronized boolean tooManyMessages() {
            if (stopped) return true;
            long now = System.nanoTime();
            if (now-window > TimeUnit.SECONDS.toNanos(1)) { window = now; count = 0; }
            return ++count > 16;
        }
        // 审阅说明：所有在途明文统一计入四张照片大小的预算及 64 个缓冲上限，包括等待 UI 的回调。
        synchronized byte[] buffer(int length, byte[] source) {
            if (stopped || buffers.size() >= 64 || length > 4 * PrivateChatWire.MAX_PHOTO - allocated)
                return null;
            byte[] data = source == null ? new byte[length] : source.clone();
            buffers.add(data);
            allocated += data.length;
            return data;
        }
        // 审阅说明：转移给 UI 后不再属于会话预算；接收界面承担显示结束后的擦除责任。
        synchronized boolean transfer(byte[] data) {
            if (!buffers.remove(data)) return false;
            allocated -= data.length;
            return !stopped;
        }
        synchronized void wipe(byte[] data) {
            transfer(data);
            Arrays.fill(data, (byte) 0);
        }
        // 审阅说明：同步失效会话、擦除明文、关闭 socket/临时密钥，最后中断读写执行器。
        synchronized void stop() {
            if (stopped) return;
            stopped = true;
            wakeRead();
            ready = localConfirmed = remoteConfirmed = photos = false;
            peer = "";
            count = 0;
            window = verificationStarted = 0;
            out = null;
            if (preparedIdentity != null) {
                preparedIdentity.cancel(true);
                preparedIdentity = null;
            }
            for (byte[] data : buffers) Arrays.fill(data, (byte) 0);
            buffers.clear();
            allocated = 0;
            for (Closeable item : Arrays.asList(app, pipe))
                if (item != null) try { item.close(); } catch (IOException ignored) {}
            app = pipe = null;
            if (identity != null) { identity.close(); identity = null; }
            if (tls != null) {
                try { tls.close(); } catch (IOException ignored) {}
                tls = null;
            }
            writer.shutdownNow(); io.shutdownNow();
        }
    }
}
