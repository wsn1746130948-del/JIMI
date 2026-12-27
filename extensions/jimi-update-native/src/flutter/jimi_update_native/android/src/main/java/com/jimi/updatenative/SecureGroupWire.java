package com.jimi.updatenative;

import android.app.Activity;
import android.content.Context;
import android.os.SystemClock;
import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyInfo;
import android.security.keystore.KeyProperties;
import android.util.Base64;
import android.view.View;
import org.json.JSONObject;
import org.json.JSONArray;
import javax.net.ssl.HttpsURLConnection;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.math.BigInteger;
import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.security.*;
import java.security.interfaces.ECPublicKey;
import java.security.spec.ECGenParameterSpec;
import java.util.concurrent.*;
import java.util.HashSet;
import java.util.Set;
import java.util.UUID;

/** A password grant is bound to this login's non-exportable signing key. */
final class SecureGroupWire implements SecureGroupActivity.AuthorizedGroups {
    static final class Failure extends IOException {
        final String reason, previousKey;
        Failure(String reason, String previousKey) {
            super(reason);
            this.reason = reason;
            this.previousKey = previousKey;
        }
    }
    private final URI base;
    private final Context app;
    private static volatile SecureGroupWire foreground;
    private static final Object SYNC = new Object();
    private static final java.util.Map<String,JSONArray> pendingAck = new java.util.HashMap<>();
    private final String scope;
    private final String publicKey;
    private final PrivateKey privateKey;
    private volatile String grant = "";
    private volatile boolean closed;
    private volatile long verifiedUntil;
    private volatile HttpsURLConnection pending;
    private long sequence;
    private final ScheduledExecutorService heartbeat = Executors.newSingleThreadScheduledExecutor();

    private static KeyStore keyStore() throws Exception {
        KeyStore store = KeyStore.getInstance("AndroidKeyStore");
        store.load(null);
        return store;
    }

    private static String alias(String scope) {
        if (scope == null || !scope.matches("[a-f0-9]{64}")) throw new IllegalArgumentException();
        return "jimi.securegroups.device." + scope;
    }

    static void erase(String scope) throws Exception {
        synchronized (SYNC) {
            keyStore().deleteEntry(alias(scope));
            pendingAck.remove(scope);
        }
    }

    static boolean needsDeviceKey(KeyStore store, java.io.File storage, String scope, boolean create)
            throws Exception {
        if (store.containsAlias(alias(scope))) return false;
        if (!create) throw new IOException("no device key");
        if (SecureGroupResidue.hasLoginState(storage, scope)) throw new Failure("device_key_unavailable", "");
        return true;
    }

    private SecureGroupWire(Context context, String endpoint, String scope, boolean create) throws Exception {
        this.app = context.getApplicationContext();
        base = new URI(endpoint + "/api/secure-groups/");
        if (!"https".equals(base.getScheme()) || base.getHost() == null || base.getUserInfo() != null
                || base.getFragment() != null || base.getQuery() != null) throw new IOException();
        this.scope = scope;
        String alias = alias(scope);
        KeyStore store = keyStore();
        if (needsDeviceKey(store, app.getNoBackupFilesDir(), scope, create)) {
            KeyPairGenerator generator = KeyPairGenerator.getInstance("EC", "AndroidKeyStore");
            generator.initialize(new KeyGenParameterSpec.Builder(alias, KeyProperties.PURPOSE_SIGN)
                    .setAlgorithmParameterSpec(new ECGenParameterSpec("secp256r1"))
                    .setDigests(KeyProperties.DIGEST_SHA256).build());
            generator.generateKeyPair();
        }
        privateKey = (PrivateKey) store.getKey(alias, null);
        java.security.cert.Certificate cert = store.getCertificate(alias);
        if (privateKey == null || cert == null) throw new Failure("device_key_unavailable", "");
        KeyInfo info = KeyFactory.getInstance("EC", "AndroidKeyStore").getKeySpec(privateKey, KeyInfo.class);
        if (!info.isInsideSecureHardware()) throw new Failure("hardware_required", "");
        ECPublicKey key = (ECPublicKey) cert.getPublicKey();
        byte[] raw = new byte[65];
        raw[0] = 4;
        coordinate(key.getW().getAffineX(), raw, 1);
        coordinate(key.getW().getAffineY(), raw, 33);
        publicKey = Base64.encodeToString(raw, Base64.NO_WRAP);
    }

    private static void coordinate(BigInteger integer, byte[] out, int offset) {
        byte[] encoded = integer.toByteArray();
        int count = Math.min(32, encoded.length);
        System.arraycopy(encoded, encoded.length - count, out, offset + 32 - count, count);
    }

    static SecureGroupWire authorize(Context context, String endpoint, String phone, String password, String scope,
                                     String previousKey) throws Exception {
        SecureGroupWire session = new SecureGroupWire(context, endpoint, scope, true);
        try {
            JSONObject result = session.post("verify-password", new JSONObject().put("phone", phone)
                    .put("password", password).put("public_key", session.publicKey), false);
            if (!phone.equals(result.getString("phone"))) throw new IOException();
            session.grant = result.getString("grant");
            if (session.grant.isEmpty()) throw new IOException();
            if (previousKey == null || previousKey.isEmpty())
                session.request("enroll", new JSONObject());
            else session.request("replace", new JSONObject().put("previous_key", previousKey));
            synchronized (SYNC) {
                session.checkDevice();
                foreground = session;
            }
            session.scheduleDeviceCheck(5000);
            return session;
        } catch (Exception error) {
            session.release();
            throw error;
        }
    }

    private void scheduleDeviceCheck(long delayMillis) {
        if (closed) return;
        try {
            heartbeat.schedule(() -> {
                if (!valid()) { release(); return; }
                long next = 5000;
                try { checkDevice(); }
                catch (Exception failure) {
                    if (!retryHeartbeat(failure, SystemClock.elapsedRealtime(), verifiedUntil)) {
                        release(); return;
                    }
                    next = 1000;
                }
                scheduleDeviceCheck(next);
            }, delayMillis, TimeUnit.MILLISECONDS);
        } catch (RejectedExecutionException shuttingDown) {
            release();
        }
    }

    // Recheck only inside an authorization already confirmed by the server. A bad
    // signature, invalid reply, TLS verification failure or local purge is final.
    static boolean retryHeartbeat(Exception failure, long now, long verifiedUntil) {
        return now < verifiedUntil && (failure instanceof java.net.SocketTimeoutException
                || failure instanceof java.net.SocketException || failure instanceof java.net.UnknownHostException);
    }

    private void checkDevice() throws Exception {
        synchronized (SYNC) {
            JSONObject response;
            do {
                response = request("notices", new JSONObject());
                JSONArray notices = response.getJSONArray("notices");
                if (notices.length() == 0 && !response.getBoolean("complete")) throw new IOException();
                for (int i = 0; i < notices.length(); i++) {
                    JSONObject receipt = notices.getJSONObject(i);
                    if (purgeReceipt(receipt) && verifiedUntil != 0) {
                        // The receipt remains on the server for the next authorized entry to
                        // acknowledge. An interrupted ack must never hide this confirmed removal.
                        throw new IOException("group membership changed");
                    }
                    request("ack", new JSONObject().put("id", receipt.getLong("id")));
                }
            } while (!response.getBoolean("complete"));
            response = request("list", new JSONObject());
            if (!response.getBoolean("complete")) throw new IOException();
            boolean removed = SecureGroupRooms.reconcile(app,scope,ids(response.getJSONArray("rooms"),"group",32));
            if (verifiedUntil != 0 && removed) throw new IOException("group membership changed");
            long now = SystemClock.elapsedRealtime();
            if (closed || (verifiedUntil != 0 && now >= verifiedUntil)) throw new IOException("grant expired");
            verifiedUntil = now + 15_000;
        }
    }

    private boolean purgeReceipt(JSONObject receipt) throws Exception {
        String hash = receipt.getString("hash");
        if (!hash.matches("[a-f0-9]{64}") || receipt.getLong("id") <= 0) throw new IOException();
        return SecureGroupRooms.purgeNotice(app,scope,publicKey,hash);
    }

    private static Set<String> ids(JSONArray rooms,String field,int length) throws Exception {
        if (rooms.length()>256) throw new IOException();
        Set<String> ids = new HashSet<>();
        for (int i=0; i<rooms.length(); i++) {
            String value = rooms.getJSONObject(i).getString(field);
            if (value.length()!=length || !value.matches("[a-f0-9]+") || !ids.add(value)) throw new IOException();
        }
        return ids;
    }

    /** Ordinary JIMI only obtains signed cleanup receipts; this route can never download messages. */
    static void sweep(Context context, String endpoint, String scope) throws Exception {
        synchronized (SYNC) {
            if (foreground != null && !foreground.closed) return;
            if (!keyStore().containsAlias(alias(scope))) return;
            SecureGroupWire session = new SecureGroupWire(context,endpoint,scope,false);
            try {
                String nonce = UUID.randomUUID().toString().replace("-","");
                JSONObject query = new JSONObject().put("key",session.publicKey).put("nonce",nonce)
                        .put("time",System.currentTimeMillis()/1000L).put("ack",pendingAck.get(scope));
                JSONObject reply = session.post("sweep",query,false);
                if (!nonce.equals(reply.getString("nonce")) || !reply.getBoolean("complete")) throw new IOException();
                if (reply.getBoolean("retired")) {
                    SecureGroupFiles.forget(scope);
                    SecureGroupRooms.eraseLogin(context,scope);
                    erase(scope);
                    return;
                }
                Set<String> active = ids(reply.getJSONArray("rooms"),"hash",64);
                JSONArray notices = reply.getJSONArray("removed"), acknowledged = new JSONArray();
                if (notices.length()>32) throw new IOException();
                for (int i=0;i<notices.length();i++) {
                    JSONObject receipt = notices.getJSONObject(i);
                    session.purgeReceipt(receipt);
                    acknowledged.put(receipt.getLong("id"));
                }
                SecureGroupRooms.reconcileHashes(context,scope,session.publicKey,active);
                if (acknowledged.length()==0) pendingAck.remove(scope);
                else pendingAck.put(scope,acknowledged);
            } finally { session.release(); }
        }
    }

    synchronized JSONObject request(String op, JSONObject body) throws Exception {
        if (closed || !op.matches("[a-z-]{1,40}")) throw new IOException();
        sequence = Math.max(sequence + 1, System.currentTimeMillis() * 1000);
        return post(op, body.put("seq", sequence), true);
    }

    private JSONObject post(String op, JSONObject body, boolean signed) throws Exception {
        byte[] data = body.toString().getBytes(StandardCharsets.UTF_8);
        HttpsURLConnection connection = (HttpsURLConnection) base.resolve(op).toURL().openConnection();
        pending = connection;
        try {
            if (closed) throw new IOException();
            connection.setInstanceFollowRedirects(false);
            connection.setUseCaches(false);
            connection.setConnectTimeout(6000);
            connection.setReadTimeout(7000);
            connection.setRequestMethod("POST");
            connection.setDoOutput(true);
            connection.setRequestProperty("Content-Type", "application/json");
            if (signed || op.equals("sweep")) {
                String token = grant;
                MessageDigest digest = MessageDigest.getInstance("SHA-256");
                Signature signature = Signature.getInstance("SHA256withECDSA");
                signature.initSign(privateKey);
                if (signed) {
                    signature.update(("JIMI vault v1\0" + op + "\0").getBytes(StandardCharsets.UTF_8));
                    signature.update(digest.digest(token.getBytes(StandardCharsets.US_ASCII)));
                    connection.setRequestProperty("X-Jimi-Vault-Grant", token);
                } else signature.update("JIMI vault sweep v1\0".getBytes(StandardCharsets.UTF_8));
                signature.update(digest.digest(data));
                connection.setRequestProperty("X-Jimi-Device-Signature",
                        Base64.encodeToString(signature.sign(), Base64.NO_WRAP));
            }
            connection.setFixedLengthStreamingMode(data.length);
            try (OutputStream output = connection.getOutputStream()) { output.write(data); }
            int code = connection.getResponseCode();
            if (code == 429) throw new Failure("rate_limit","");
            if (code / 100 != 4 && code != 200) throw new Failure("transport","");
            try (InputStream input = code == 200 ? connection.getInputStream() : connection.getErrorStream()) {
                if (input == null) throw new IOException();
                ByteArrayOutputStream buffer = new ByteArrayOutputStream();
                byte[] chunk = new byte[8192];
                int n;
                while ((n = input.read(chunk)) != -1) {
                    if (buffer.size() + n > 2 * 1024 * 1024) throw new IOException();
                    buffer.write(chunk, 0, n);
                }
                JSONObject result = new JSONObject(buffer.toString("UTF-8"));
                if (code == 409 && "VAULT_ALREADY_BOUND".equals(result.optString("code")))
                    throw new Failure("already_bound", result.optString("previous_key"));
                if (code != 200 || !"success".equals(result.optString("status"))) {
                    String reason = result.optString("code");
                    if (op.equals("verify-password") || op.equals("enroll") || op.equals("replace")) reason = "account_denied";
                    throw new Failure(reason.matches("VAULT_[A-Z_]{1,48}|account_denied") ? reason : "transport", "");
                }
                return result;
            }
        } finally {
            java.util.Arrays.fill(data, (byte) 0);
            pending = null;
            connection.disconnect();
        }
    }

    String publicKey() { return publicKey; }
    byte[] signLeaf(byte[] leaf) throws GeneralSecurityException {
        return signDigest("leaf",leaf);
    }
    byte[] signWelcome(byte[] digest) throws GeneralSecurityException {
        return signDigest("welcome",digest);
    }
    private byte[] signDigest(String purpose, byte[] leaf) throws GeneralSecurityException {
        if (!valid() || leaf == null || leaf.length != 32) throw new InvalidKeyException();
        Signature signer = Signature.getInstance("SHA256withECDSA");
        signer.initSign(privateKey);
        signer.update(("JIMI MLS "+purpose+" v1\0").getBytes(StandardCharsets.UTF_8));
        signer.update(leaf);
        return signer.sign();
    }
    String archiveScope() { return scope; }
    @Override public boolean valid() { return !closed && SystemClock.elapsedRealtime() < verifiedUntil; }
    @Override public boolean permitsEnrollment() { return valid(); }
    @Override public View openAfterFaceCheck(Activity host) { return SecureGroupRooms.open(host, this); }
    @Override public void release() {
        if (closed) return;
        closed = true;
        if (foreground == this) foreground = null;
        SecureGroupActivity.revoke(this);
        grant = "";
        heartbeat.shutdownNow();
        HttpsURLConnection connection = pending;
        if (connection != null) connection.disconnect();
    }
}
