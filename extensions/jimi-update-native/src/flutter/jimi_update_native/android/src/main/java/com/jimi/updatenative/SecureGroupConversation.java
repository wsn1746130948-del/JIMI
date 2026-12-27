package com.jimi.updatenative;

import com.vitorpamplona.mls.group.*;
import com.vitorpamplona.mls.messages.*;
import com.vitorpamplona.mls.tree.LeafNode;

import kotlin.Pair;

import org.json.*;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.security.*;
import java.util.*;

/**
 * Runs on the room's single worker. Neither MLS state nor clear application data crosses the wire.
 */
final class SecureGroupConversation {
    final SecureGroupArchive archive;
    final SecureGroupWire wire;
    final String gid;
    final JSONObject saved;
    private MlsGroup engine;

    static byte[] bytes(String s) {
        return s.getBytes(StandardCharsets.UTF_8);
    }

    static String string(byte[] b) {
        return new String(b, StandardCharsets.UTF_8);
    }

    static String b64(byte[] b) {
        return Base64.getEncoder().encodeToString(b);
    }

    static byte[] decode(String s) {
        return Base64.getDecoder().decode(s);
    }

    static String randomId() {
        return UUID.randomUUID().toString().replace("-", "");
    }

    static String fingerprint(String key) throws Exception {
        byte[] hash = MessageDigest.getInstance("SHA-256").digest(decode(key));
        return hex(Arrays.copyOf(hash, 16));
    }

    private static String hex(byte[] data) {
        StringBuilder hex = new StringBuilder();
        for (byte b : data) hex.append(String.format(Locale.ROOT, "%02x", b & 255));
        return hex.toString();
    }

    private static byte[] rawGroup(String gid) {
        if (!gid.matches("[0-9a-f]{32}")) throw new IllegalArgumentException("群号格式错误");
        byte[] b = new byte[16];
        for (int i = 0; i < 16; i++)
            b[i] = (byte) Integer.parseInt(gid.substring(2 * i, 2 * i + 2), 16);
        return b;
    }

    private SecureGroupConversation(
            SecureGroupArchive a, SecureGroupWire w, String g, JSONObject value) {
        rawGroup(g);
        archive = a;
        wire = w;
        gid = g;
        saved = value;
    }

    static JSONObject local(SecureGroupArchive a, String id) throws Exception {
        byte[] record = a.get(id);
        return record == null ? null : new JSONObject(string(record));
    }

    static SecureGroupConversation load(SecureGroupArchive a, SecureGroupWire w, String gid)
            throws Exception {
        SecureGroupArchive child = a.existingChild(gid, false);
        if (child == null) return null;
        JSONObject json = local(child, "room/" + gid);
        if (json == null) {
            child.close();
            return null;
        }
        SecureGroupConversation conversation = new SecureGroupConversation(child, w, gid, json);
        conversation.engine = restore(json.getString("engine"));
        return conversation;
    }

    static SecureGroupConversation create(SecureGroupArchive a, SecureGroupWire w, String title)
            throws Exception {
        String gid = randomId();
        try (SecureGroupArchive pending = a.child(gid, true)) {
            MlsGroup engine =
                    SecureGroupMls.create(rawGroup(gid), decode(w.publicKey()), w::signLeaf);
            pending.put(
                    "creating",
                    bytes(
                            new JSONObject()
                                    .put("title", title)
                                    .put("owner", w.publicKey())
                                    .put("engine", snapshot(engine))
                                    .toString()));
            a.put("creating", bytes(gid));
        }
        finishCreate(a, w);
        return load(a, w, gid);
    }

    static void finishCreate(SecureGroupArchive a, SecureGroupWire w) throws Exception {
        byte[] creating = a.get("creating");
        if (creating != null) {
            String gid = string(creating);
            try (SecureGroupArchive pending = a.child(gid, true)) {
                byte[] initial = pending.get("creating");
                if (initial == null) {
                    a.remove("creating");
                    return;
                }
                w.request("create", new JSONObject().put("group", gid));
                try (SecureGroupArchive store = a.child(gid, false)) {
                    store.putIfAbsent("room/" + gid, initial);
                    store.putIfAbsent(
                            "label", bytes(new JSONObject(string(initial)).getString("title")));
                }
                a.remove("creating");
                pending.remove("creating");
            }
        }
    }

    static void apply(SecureGroupArchive a, SecureGroupWire w, String gid) throws Exception {
        rawGroup(gid);
        // Scope a one-time init key to exactly one group, before sending its public half.
        try (SecureGroupArchive pending = a.child(gid, true)) {
            JSONObject entry = local(pending, "application");
            if (entry == null) {
                KeyPackageBundle bundle = SecureGroupMls.offer(decode(w.publicKey()), w::signLeaf);
                entry =
                        new JSONObject()
                                .put("kid", randomId())
                                .put("bundle", b64(KeyPackageBundleCodec.INSTANCE.encode(bundle)));
                pending.put("application", bytes(entry.toString()));
            }
            KeyPackageBundle bundle =
                    KeyPackageBundleCodec.INSTANCE.decode(decode(entry.getString("bundle")));
            try {
                w.request(
                        "offer",
                        new JSONObject()
                                .put("group", gid)
                                .put("kid", entry.getString("kid"))
                                .put("mls", b64(SecureGroupMls.publicOffer(bundle))));
            } catch (SecureGroupWire.Failure failure) {
                // A consumed package may already have a live Welcome after a lost reply.
                // Drop it only when the relay confirms this device has no such membership.
                if ("VAULT_CONFLICT".equals(failure.reason)) {
                    JSONObject listing = w.request("list", new JSONObject());
                    if (listing.getBoolean("complete")) {
                        JSONArray rooms = listing.getJSONArray("rooms");
                        boolean joined = false;
                        for (int i = 0; i < rooms.length(); i++)
                            joined |= gid.equals(rooms.getJSONObject(i).getString("group"));
                        if (!joined) pending.remove("application");
                    }
                }
                throw failure;
            }
        }
    }

    static SecureGroupConversation accept(
            SecureGroupArchive a,
            SecureGroupWire w,
            String gid,
            JSONObject welcome,
            String expectedInviter)
            throws Exception {
        String kid = welcome.getString("kid");
        try (SecureGroupArchive pending = a.child(gid, true)) {
            JSONObject entry = local(pending, "application");
            if (entry == null || !kid.equals(entry.getString("kid")))
                throw new GeneralSecurityException("此设备没有该次申请的密钥");
            byte[] privateBundle = decode(entry.getString("bundle"));
            try {
                byte[] invite = decode(welcome.getString("welcome"));
                String owner = welcome.getString("owner_at_join");
                SecureGroupMls.verifyWelcome(
                        decode(expectedInviter),
                        invite,
                        decode(owner),
                        decode(welcome.getString("welcome_signature")));
                MlsGroup engine =
                        MlsGroup.Companion.processWelcome(
                                invite,
                                KeyPackageBundleCodec.INSTANCE.decode(privateBundle),
                                SecureGroupMls.POLICY);
                SecureGroupMls.validateMembers(engine, rawGroup(gid), decode(w.publicKey()));
                byte[] inviter = decode(expectedInviter);
                boolean found = false;
                for (Pair<Integer, LeafNode> peer : engine.members())
                    if (!Arrays.equals(inviter, decode(w.publicKey()))
                            && Arrays.equals(inviter, SecureGroupMls.device(peer.getSecond())))
                        found = true;
                if (!found) throw new GeneralSecurityException("群内未找到已核对的邀请人");
                SecureGroupConversation room =
                        new SecureGroupConversation(
                                a.child(gid, false), w, gid, new JSONObject().put("owner", owner));
                room.engine = engine;
                if (room.member(owner) < 0) throw new GeneralSecurityException("群主不在成员列表内");
                room.persist();
                pending.remove("application");
                return room;
            } finally {
                Arrays.fill(privateBundle, (byte) 0);
            }
        }
    }

    private static MlsGroup restore(String state) {
        byte[] data = decode(state);
        try {
            return MlsGroup.Companion.restore(
                    MlsGroupState.Companion.decodeTls(data), SecureGroupMls.POLICY);
        } finally {
            Arrays.fill(data, (byte) 0);
        }
    }

    private static String snapshot(MlsGroup group) {
        byte[] secret = group.saveState().encodeTls();
        try {
            return b64(secret);
        } finally {
            Arrays.fill(secret, (byte) 0);
        }
    }

    private void persist() throws Exception {
        if (!wire.valid()) throw new IOException("加密群已锁定");
        saved.put("engine", snapshot(engine));
        archive.put("room/" + gid, bytes(saved.toString()));
    }

    private String echo(String frame) throws Exception {
        return "echo/" + b64(MessageDigest.getInstance("SHA-256").digest(decode(frame)));
    }

    private void stage(String op, JSONObject request, JSONObject localEcho) throws Exception {
        String frame = request.getString("mls");
        archive.put(echo(frame), bytes(localEcho.toString()));
        saved.put("pending", new JSONObject().put("op", op).put("request", request));
        persist(); // advance the sender ratchet before any bytes can reach a peer
        flush();
    }

    private void flush() throws Exception {
        JSONObject pending = saved.optJSONObject("pending");
        if (pending == null) return;
        JSONObject request = pending.getJSONObject("request");
        try {
            wire.request(pending.getString("op"), new JSONObject(request.toString()));
        } catch (SecureGroupWire.Failure rejected) {
            // A definitive refusal permits a new attempt with fresh MLS key material.
            // For network timeouts keep retrying exactly the original encrypted frame.
            if (Arrays.asList(
                            "VAULT_CONFLICT",
                            "VAULT_INVALID",
                            "VAULT_REKEY_REQUIRED",
                            "VAULT_DEVICE_DENIED")
                    .contains(rejected.reason)) {
                saved.remove("pending");
                persist();
                archive.remove(echo(request.getString("mls")));
            }
            throw rejected;
        }
        saved.remove("pending");
        persist();
    }

    boolean sync() throws Exception {
        flush();
        JSONArray frames =
                wire.request(
                                "read",
                                new JSONObject()
                                        .put("group", gid)
                                        .put("after", saved.optLong("after")))
                        .getJSONArray("frames");
        for (int i = 0; i < frames.length(); i++) {
            JSONObject row = frames.getJSONObject(i);
            long position = row.getLong("id");
            if (position <= saved.optLong("after")) throw new IOException();
            String frame = row.getString("mls");
            byte[] data = decode(frame);
            if (data.length < 4) throw new GeneralSecurityException();
            String marker = echo(frame);
            JSONObject own = local(archive, marker);
            JSONObject payload = null;
            String sender = wire.publicKey();
            String owner = saved.getString("owner");
            if (data[3] == 1) {
                if (!owner.equals(row.getString("owner_before")))
                    throw new GeneralSecurityException("群主状态不匹配");
                owner =
                        SecureGroupMls.authorize(
                                engine,
                                data,
                                owner,
                                row.getString("actor"),
                                row.optString("add", ""),
                                row.optString("remove", ""),
                                row.getBoolean("retired"));
                if (!owner.equals(row.getString("owner_after")))
                    throw new GeneralSecurityException("群主交接不匹配");
            }
            if (own != null) {
                if (own.has("next")) engine = restore(own.getString("next"));
                else payload = own.getJSONObject("payload");
            } else {
                if (data[3] == 1) {
                    engine.processFramedCommit(data);
                    SecureGroupMls.validateMembers(engine, rawGroup(gid), decode(wire.publicKey()));
                } else {
                    DecryptedMessage message = engine.decrypt(data);
                    if (message.getContentType()
                            != com.vitorpamplona.mls.framing.ContentType.APPLICATION)
                        throw new GeneralSecurityException("消息类型错误");
                    sender =
                            b64(
                                    Arrays.copyOf(
                                            engine.memberIdentity(message.getSenderLeafIndex()),
                                            65));
                    payload = new JSONObject(string(message.getContent()));
                }
            }
            if (payload != null) {
                int number = saved.optInt("count") + 1;
                payload.put("sender", sender);
                archive.put("msg/" + gid + "/" + number, bytes(payload.toString()));
                if (own != null && payload.optString("event").matches("[0-9a-f]{32}"))
                    archive.put("own-event/" + payload.getString("event"), new byte[] {1});
                saved.put("count", number);
                if ("title".equals(payload.optString("type"))) {
                    String name = payload.optString("text");
                    if (name.length() > 80) name = name.substring(0, 80);
                    saved.put("title", name);
                    archive.put("label", bytes(name));
                }
            }
            saved.put("after", position).put("owner", owner);
            persist();
            if (own != null) archive.remove(marker);
        }
        return frames.length() == 8;
    }

    private void catchUp() throws Exception {
        while (sync()) if (!wire.valid()) throw new IOException("加密群已锁定");
    }

    void send(JSONObject payload) throws Exception {
        catchUp();
        String event = payload.optString("event");
        if (event.matches("[0-9a-f]{32}") && archive.get("own-event/" + event) != null) return;
        // The upstream engine's solitary epoch 0 starts with zero key-schedule inputs.
        // Advance by a signed empty commit (fresh secret UpdatePath) before publishing data.
        if (engine.getEpoch() == 0) {
            MlsGroup next = restore(snapshot(engine));
            CommitResult boot = next.commit();
            stage(
                    "commit",
                    new JSONObject().put("group", gid).put("mls", b64(boot.getFramedCommitBytes())),
                    new JSONObject().put("next", snapshot(next)));
            catchUp();
            if (engine.getEpoch() == 0) throw new GeneralSecurityException("加密群尚未就绪");
        }
        byte[] clear = bytes(payload.toString());
        if (clear.length > 32 * 1024) throw new IllegalArgumentException("消息过长");
        byte[] frame;
        try {
            frame = engine.encrypt(clear, new byte[0]);
        } finally {
            Arrays.fill(clear, (byte) 0);
        }
        JSONObject request = new JSONObject().put("group", gid).put("mls", b64(frame));
        if ("file".equals(payload.optString("type")))
            request.put("blob", payload.getJSONObject("file").getString("blob"));
        stage("send", request, new JSONObject().put("payload", payload));
    }

    void add(JSONObject application) throws Exception {
        catchUp();
        byte[] kp =
                SecureGroupMls.verifyOffer(
                        decode(application.getString("mls")), decode(application.getString("key")));
        String old = application.optString("old_key");
        if (!old.isEmpty() && member(old) >= 0) remove(old);
        catchUp();
        MlsGroup next = restore(snapshot(engine));
        CommitResult result = next.addMember(kp);
        JSONObject req =
                new JSONObject()
                        .put("group", gid)
                        .put("kid", application.getString("kid"))
                        .put("add", application.getString("key"))
                        .put("mls", b64(result.getFramedCommitBytes()))
                        .put("welcome", b64(result.getWelcomeBytes()))
                        .put(
                                "welcome_signature",
                                b64(
                                        wire.signWelcome(
                                                SecureGroupMls.welcomeDigest(
                                                        result.getWelcomeBytes(),
                                                        decode(saved.getString("owner"))))));
        stage("commit", req, new JSONObject().put("next", snapshot(next)));
        send(new JSONObject().put("type", "title").put("text", saved.optString("title", "加密群")));
    }

    private int member(String key) throws Exception {
        for (Pair<Integer, LeafNode> peer : engine.members())
            if (key.equals(b64(SecureGroupMls.device(peer.getSecond())))) return peer.getFirst();
        return -1;
    }

    void remove(String key) throws Exception {
        catchUp();
        int index = member(key);
        if (index < 0 || key.equals(wire.publicKey()))
            throw new GeneralSecurityException("此成员无法移除");
        MlsGroup next = restore(snapshot(engine));
        CommitResult result = next.removeMember(index);
        stage(
                "commit",
                new JSONObject()
                        .put("group", gid)
                        .put("remove", key)
                        .put("mls", b64(result.getFramedCommitBytes())),
                new JSONObject().put("next", snapshot(next)));
    }

    JSONObject history(int n) throws Exception {
        return local(archive, "msg/" + gid + "/" + n);
    }
}
