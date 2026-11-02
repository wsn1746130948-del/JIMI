package com.jimi.updatenative;

import java.io.DataInputStream;
import java.io.DataOutputStream;
import java.io.IOException;
import java.nio.ByteBuffer;
import java.nio.charset.CharacterCodingException;
import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.security.KeyStore;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.security.cert.CertificateException;
import java.security.cert.X509Certificate;
import java.util.Locale;
import java.util.concurrent.TimeUnit;
import javax.net.ssl.KeyManagerFactory;
import javax.net.ssl.SSLContext;
import javax.net.ssl.SSLSocket;
import javax.net.ssl.TrustManager;
import javax.net.ssl.X509TrustManager;
import okhttp3.tls.HeldCertificate;

/** No CA or long-lived identity: possession is proven by mTLS, identity by comparing the SAS. */
final class PrivateChatWire {
    private static final SecureRandom RANDOM = new SecureRandom();
    static final int MAX_TEXT = 8192;
    private static final int MAGIC = 0x4a534331; // JSC1

    static SSLContext identity() throws Exception {
        HeldCertificate held = new HeldCertificate.Builder().commonName("JIMI ephemeral peer")
                .duration(1, TimeUnit.DAYS).ecdsa256().build();
        // This KeyStore is constructed and used in RAM only. It is never serialized.
        KeyStore store = KeyStore.getInstance("PKCS12");
        char[] password = new char[0];
        store.load(null, password);
        store.setKeyEntry("peer", held.keyPair().getPrivate(), password,
                new java.security.cert.Certificate[]{held.certificate()});
        KeyManagerFactory keys = KeyManagerFactory.getInstance(KeyManagerFactory.getDefaultAlgorithm());
        keys.init(store, password);
        SSLContext tls = SSLContext.getInstance("TLS");
        tls.init(keys.getKeyManagers(), new TrustManager[]{new EphemeralPeerTrust()}, RANDOM);
        return tls;
    }

    private static final class EphemeralPeerTrust implements X509TrustManager {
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
        RANDOM.nextBytes(nonce);
        out.write(digest(role, binding, nonce)); out.flush();
        in.readFully(commitment);
        out.write(nonce); out.flush();
        in.readFully(otherNonce);
        if (!MessageDigest.isEqual(commitment, digest(remoteRole, binding, otherNonce))) throw new IOException();
        String value = hex(digest("compare", binding, initiator ? nonce : otherNonce,
                initiator ? otherNonce : nonce), 6).toUpperCase(Locale.ROOT);
        return value.substring(0,4) + "-" + value.substring(4,8) + "-" + value.substring(8);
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
        if (bytes.length == 0 || bytes.length > max) throw new IOException();
        out.writeShort(bytes.length); out.write(bytes);
    }

    static String readText(DataInputStream in, int max) throws IOException {
        int length = in.readUnsignedShort();
        if (length == 0 || length > max) throw new IOException();
        byte[] bytes = new byte[length]; in.readFully(bytes);
        try { return StandardCharsets.UTF_8.newDecoder().decode(ByteBuffer.wrap(bytes)).toString(); }
        catch (CharacterCodingException e) { throw new IOException(); }
    }
}
