// 维护说明（职责与约束）
// 临时密聊的密钥协商、帧格式与加解密边界，负责验证消息与会话是否匹配。
// 序号、认证数据和密钥方向不可随意复用；重复帧、错误长度和认证失败须在显示前拒绝。
// 会话终止时清理本地密钥材料；不得把私钥或解密后的载荷写入错误日志。

package com.jimi.updatenative;

import java.io.DataInputStream;
import java.io.DataOutputStream;
import java.io.IOException;
import java.net.Socket;
import java.nio.ByteBuffer;
import java.nio.CharBuffer;
import java.nio.charset.CoderResult;
import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.security.MessageDigest;
import java.security.Principal;
import java.security.PrivateKey;
import java.security.SecureRandom;
import java.security.cert.CertificateException;
import java.security.cert.X509Certificate;
import java.util.Arrays;
import java.util.Locale;
import java.util.concurrent.TimeUnit;
import javax.net.ssl.KeyManager;
import javax.net.ssl.SSLContext;
import javax.net.ssl.SSLEngine;
import javax.net.ssl.SSLSession;
import javax.net.ssl.SSLSocket;
import javax.net.ssl.TrustManager;
import javax.net.ssl.X509ExtendedKeyManager;
import javax.net.ssl.X509TrustManager;
import javax.security.auth.DestroyFailedException;
import javax.security.auth.Destroyable;
import javax.security.auth.x500.X500Principal;
import okhttp3.tls.HeldCertificate;

/** No CA or long-lived identity: possession is proven by mTLS, identity by comparing the SAS. */
final class PrivateChatWire {
    private static final SecureRandom RANDOM = new SecureRandom();
    static final int MAX_TEXT = 8192;
    static final int MAX_PHOTO = 1024 * 1024;
    private static final String PHOTO_NAME = "JIMI ephemeral photo peer v1";
    private static final X500Principal PHOTO_SUBJECT = new X500Principal("CN=" + PHOTO_NAME);
    private static final int MAGIC = 0x4a534331; // JSC1

    static Identity identity() throws Exception {
        HeldCertificate held = new HeldCertificate.Builder().commonName(PHOTO_NAME)
                .duration(1, TimeUnit.DAYS).ecdsa256().build();
        return new Identity(held.keyPair().getPrivate(), held.certificate());
    }

    /** One in-memory signing identity, one handshake, no serialized/keystore copy. */
    static final class Identity extends X509ExtendedKeyManager implements AutoCloseable {
        private PrivateKey signingKey;
        private X509Certificate certificate;
        private SSLContext context;
        private SSLSession negotiated;
        private boolean closed;

        Identity(PrivateKey key, X509Certificate cert) throws GeneralSecurityException {
            signingKey = key;
            certificate = cert;
            try {
                context = SSLContext.getInstance("TLS");
                context.init(new KeyManager[]{this}, new TrustManager[]{new EphemeralPeerTrust()}, RANDOM);
            } catch (GeneralSecurityException | RuntimeException error) {
                close();
                throw error;
            }
        }

        synchronized SSLSocket socket(Socket carrier) throws IOException {
            if (context == null || closed) throw new IOException("Identity is no longer available");
            SSLContext once = context;
            context = null;
            return (SSLSocket) once.getSocketFactory().createSocket(carrier, "jimi-peer", 0, true);
        }

        void handshake(SSLSocket socket, boolean initiator) throws IOException {
            try {
                PrivateChatWire.handshake(socket, initiator);
                SSLSession session = socket.getSession();
                synchronized (this) {
                    if (closed) {
                        session.invalidate();
                        throw new IOException("Private chat ended");
                    }
                    negotiated = session;
                }
            } finally {
                retireSigningKey();
            }
        }

        @Override public synchronized PrivateKey getPrivateKey(String alias) {
            return "peer".equals(alias) ? signingKey : null;
        }

        @Override public synchronized X509Certificate[] getCertificateChain(String alias) {
            return "peer".equals(alias) && certificate != null ? new X509Certificate[]{certificate} : null;
        }

        private synchronized String alias(String type) {
            return signingKey != null && ("EC".equals(type) || "ECDSA".equals(type)) ? "peer" : null;
        }
        @Override public String chooseClientAlias(String[] types, Principal[] issuers, Socket socket) {
            if (types != null) for (String type : types) if (alias(type) != null) return "peer";
            return null;
        }
        @Override public String chooseServerAlias(String type, Principal[] issuers, Socket socket) {
            return alias(type);
        }
        @Override public String chooseEngineClientAlias(String[] types, Principal[] issuers, SSLEngine engine) {
            return chooseClientAlias(types, issuers, null);
        }
        @Override public String chooseEngineServerAlias(String type, Principal[] issuers, SSLEngine engine) {
            return alias(type);
        }
        @Override public String[] getClientAliases(String type, Principal[] issuers) {
            return alias(type) == null ? null : new String[]{"peer"};
        }
        @Override public String[] getServerAliases(String type, Principal[] issuers) {
            return getClientAliases(type, issuers);
        }
        private synchronized void retireSigningKey() {
            PrivateKey key = signingKey;
            signingKey = null;
            certificate = null;
            // Some JSSE providers do not implement Destroyable. No reference to
            // their private key survives in the application key manager.
            if (key instanceof Destroyable) {
                try { ((Destroyable) key).destroy(); }
                catch (DestroyFailedException | UnsupportedOperationException | SecurityException ignored) {}
            }
        }
        @Override public synchronized void close() {
            closed = true;
            context = null;
            retireSigningKey();
            if (negotiated != null) {
                negotiated.invalidate();
                negotiated = null;
            }
        }
    }

    static boolean peerSupportsPhotos(SSLSocket socket) throws IOException {
        X509Certificate leaf = (X509Certificate) socket.getSession().getPeerCertificates()[0];
        return PHOTO_SUBJECT.equals(leaf.getSubjectX500Principal());
    }

    private static final class EphemeralPeerTrust implements X509TrustManager {
        // 审阅说明：临时自签证书只证明持有会话密钥；身份可信度依赖双方实际核对安全码，不能省略确认。
        private void check(X509Certificate[] chain) throws CertificateException {
            if (chain == null || chain.length != 1 ||
                    !(chain[0].getPublicKey() instanceof java.security.interfaces.ECPublicKey) ||
                    ((java.security.interfaces.ECPublicKey) chain[0].getPublicKey()).getParams()
                            .getCurve().getField().getFieldSize() != 256) throw new CertificateException();
            // No clock synchronization between the phones is required; certificates identify
            // transient keys only. The human comparison is required even for a valid chain.
            try { chain[0].verify(chain[0].getPublicKey()); }
            catch (GeneralSecurityException e) { throw new CertificateException(); }
        }
        public void checkClientTrusted(X509Certificate[] c, String a) throws CertificateException { check(c); }
        public void checkServerTrusted(X509Certificate[] c, String a) throws CertificateException { check(c); }
        public X509Certificate[] getAcceptedIssuers() { return new X509Certificate[0]; }
    }

    static void handshake(SSLSocket socket, boolean initiator) throws IOException {
        socket.setUseClientMode(initiator);
        if (!initiator) socket.setNeedClientAuth(true);
        boolean v13 = java.util.Arrays.asList(socket.getSupportedProtocols()).contains("TLSv1.3");
        socket.setEnabledProtocols(v13 ? new String[]{"TLSv1.3","TLSv1.2"} : new String[]{"TLSv1.2"});
        socket.setSoTimeout(10000);
        socket.startHandshake();
    }

    static void hello(DataOutputStream out, String self, String peer) throws IOException {
        out.writeInt(MAGIC);
        writeText(out, self, 128);
        writeText(out, peer, 128);
        out.flush();
    }

    static String readHello(DataInputStream in, String self) throws IOException {
        if (in.readInt() != MAGIC) throw new IOException();
        String peer = readText(in, 128);
        if (!readText(in, 128).equals(self) || !validAccount(peer) || peer.equals(self)) throw new IOException();
        return peer;
    }

    static boolean validAccount(String account) {
        return account != null && !account.isEmpty() && account.length() <= 64 &&
                account.getBytes(StandardCharsets.UTF_8).length <= 128 &&
                account.codePoints().noneMatch(Character::isISOControl);
    }

    // Neither peer can choose its nonce after seeing the other's. Bind both roles,
    // certs and claimed accounts; a relay that terminates TLS gets a different SAS.
    // 审阅说明：双方先交换随机数承诺再公开随机数，安全码同时绑定角色、账号和双方证书。
    static String compareCode(SSLSocket socket, boolean initiator, String self, String peer,
                              DataInputStream in, DataOutputStream out) throws Exception {
        byte[] own = socket.getSession().getLocalCertificates()[0].getEncoded();
        byte[] other = socket.getSession().getPeerCertificates()[0].getEncoded();
        byte[] binding = digest("jimi.private.sas.v1", initiator ? own : other, initiator ? other : own,
                (initiator ? self : peer).getBytes(StandardCharsets.UTF_8),
                (initiator ? peer : self).getBytes(StandardCharsets.UTF_8));
        String role = initiator ? "initiator" : "recipient";
        String remoteRole = initiator ? "recipient" : "initiator";
        byte[] nonce = new byte[32], commitment = new byte[32], otherNonce = new byte[32];
        try {
            RANDOM.nextBytes(nonce);
            out.write(digest(role, binding, nonce)); out.flush();
            in.readFully(commitment);
            out.write(nonce); out.flush();
            in.readFully(otherNonce);
            if (!MessageDigest.isEqual(commitment, digest(remoteRole, binding, otherNonce))) throw new IOException();
            String value = hex(digest("compare", binding, initiator ? nonce : otherNonce,
                    initiator ? otherNonce : nonce), 6).toUpperCase(Locale.ROOT);
            return value.substring(0,4) + "-" + value.substring(4,8) + "-" + value.substring(8);
        } finally {
            Arrays.fill(binding, (byte) 0);
            Arrays.fill(nonce, (byte) 0);
            Arrays.fill(otherNonce, (byte) 0);
            Arrays.fill(commitment, (byte) 0);
        }
    }

    private static byte[] digest(String domain, byte[]... parts) {
        try {
            MessageDigest hash = MessageDigest.getInstance("SHA-256");
            hash.update(domain.getBytes(StandardCharsets.US_ASCII));
            for (byte[] part : parts) {
                hash.update(ByteBuffer.allocate(4).putInt(part.length).array());
                hash.update(part);
            }
            return hash.digest();
        } catch (GeneralSecurityException e) { throw new AssertionError(e); }
    }

    private static String hex(byte[] bytes, int length) {
        StringBuilder text = new StringBuilder(length * 2);
        for (int i = 0; i < length; i++) {
            text.append(Character.forDigit((bytes[i] >>> 4) & 15,16));
            text.append(Character.forDigit(bytes[i] & 15,16));
        }
        return text.toString();
    }

    static void writeText(DataOutputStream out, String value, int max) throws IOException {
        byte[] bytes = value.getBytes(StandardCharsets.UTF_8);
        try {
            if (bytes.length == 0 || bytes.length > max) throw new IOException();
            out.writeShort(bytes.length); out.write(bytes);
        } finally { Arrays.fill(bytes, (byte) 0); }
    }

    // 审阅说明：严格解码 UTF-8，临时字符缓冲验证后擦除；不把畸形字节交给界面显示。
    static void validateText(byte[] bytes) throws IOException {
        char[] scratch = new char[bytes.length];
        try {
            CoderResult decoded = StandardCharsets.UTF_8.newDecoder().decode(
                    ByteBuffer.wrap(bytes), CharBuffer.wrap(scratch), true);
            if (!decoded.isUnderflow()) throw new IOException();
        } finally { Arrays.fill(scratch, '\0'); }
    }

    static String readText(DataInputStream in, int max) throws IOException {
        int length = in.readUnsignedShort();
        if (length == 0 || length > max) throw new IOException();
        byte[] bytes = new byte[length];
        try {
            in.readFully(bytes);
            validateText(bytes);
            return new String(bytes, StandardCharsets.UTF_8);
        } finally { Arrays.fill(bytes, (byte) 0); }
    }
}
