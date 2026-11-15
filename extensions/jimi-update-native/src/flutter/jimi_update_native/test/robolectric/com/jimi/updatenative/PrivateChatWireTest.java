// 测试阅读说明：本文件覆盖“Private Chat Wire”的回归场景。
// 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

package com.jimi.updatenative;

import static org.junit.Assert.*;
import java.io.ByteArrayInputStream;
import java.io.DataInputStream;
import java.io.DataOutputStream;
import java.io.IOException;
import java.net.Socket;
import java.util.Arrays;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;
import javax.net.ssl.SSLSocket;
import okhttp3.tls.HeldCertificate;
import org.junit.Test;

public class PrivateChatWireTest {
    private String[] connect(PrivateChatWire.Identity client, PrivateChatWire.Identity server,
                             boolean serverSupportsPhotos) throws Exception {
        Socket[] pipe = PrivateChatRelay.loopbackPair();
        ExecutorService workers = Executors.newFixedThreadPool(2);
        try {
            Future<String> caller = workers.submit(() -> end(pipe[0], client, true, serverSupportsPhotos));
            Future<String> recipient = workers.submit(() -> end(pipe[1], server, false, true));
            return new String[]{caller.get(10,TimeUnit.SECONDS), recipient.get(10,TimeUnit.SECONDS)};
        } finally {
            pipe[0].close(); pipe[1].close(); workers.shutdownNow(); client.close(); server.close();
        }
    }

    private String end(Socket underlying, PrivateChatWire.Identity identity, boolean initiator,
                       boolean peerHasPhotos) throws Exception {
        try (SSLSocket socket = identity.socket(underlying)) {
            identity.handshake(socket,initiator);
            assertNull(identity.getPrivateKey("peer"));
            assertEquals(peerHasPhotos, PrivateChatWire.peerSupportsPhotos(socket));
            DataInputStream in = new DataInputStream(socket.getInputStream());
            DataOutputStream out = new DataOutputStream(socket.getOutputStream());
            String self = initiator ? "alice" : "bob", peer = initiator ? "bob" : "alice";
            if (initiator) PrivateChatWire.hello(out,self,peer);
            assertEquals(peer,PrivateChatWire.readHello(in,self));
            if (!initiator) PrivateChatWire.hello(out,self,peer);
            String code = PrivateChatWire.compareCode(socket,initiator,self,peer,in,out);
            if (initiator) {
                PrivateChatWire.writeText(out,"message",8192); out.flush();
                assertEquals(1,in.readInt());
            } else {
                assertEquals("message", PrivateChatWire.readText(in,8192)); out.writeInt(1); out.flush();
            }
            javax.net.ssl.SSLSession negotiated = socket.getSession();
            identity.close();
            assertFalse(negotiated.isValid());
            assertThrows(IOException.class, () -> identity.socket(underlying));
            return code;
        }
    }

    @Test public void bothSidesMatchButTwoTlsLinksThroughAnImpostorDoNot() throws Exception {
        String[] valid = connect(PrivateChatWire.identity(), PrivateChatWire.identity(), true);
        String[] firstLeg = connect(PrivateChatWire.identity(), PrivateChatWire.identity(), true);
        String[] secondLeg = connect(PrivateChatWire.identity(), PrivateChatWire.identity(), true);
        assertEquals(valid[0], valid[1]);
        assertTrue(valid[0].matches("[A-F0-9]{4}-[A-F0-9]{4}-[A-F0-9]{4}"));
        assertNotEquals(firstLeg[0],secondLeg[1]);
        assertNotEquals(valid[0],firstLeg[0]);
    }

    @Test public void previousTextOnlyPeerCanStillChatAndItsPhotoCapabilityIsFalse() throws Exception {
        HeldCertificate previous = new HeldCertificate.Builder().commonName("JIMI ephemeral peer").ecdsa256().build();
        String[] codes = connect(PrivateChatWire.identity(),
                new PrivateChatWire.Identity(previous.keyPair().getPrivate(), previous.certificate()), false);
        assertEquals(codes[0], codes[1]);
    }

    @Test public void failedAndAbandonedHandshakesReleaseSigningMaterial() throws Exception {
        try (PrivateChatWire.Identity identity = PrivateChatWire.identity()) {
            assertNotNull(identity.getPrivateKey("peer"));
            Socket[] pair = PrivateChatRelay.loopbackPair();
            pair[1].close();
            try (SSLSocket socket = identity.socket(pair[0])) {
                assertThrows(IOException.class, () -> identity.handshake(socket, true));
            }
            assertNull(identity.getPrivateKey("peer"));
            assertNull(identity.getCertificateChain("peer"));
        }
        PrivateChatWire.Identity abandoned = PrivateChatWire.identity();
        abandoned.close();
        assertNull(abandoned.getPrivateKey("peer"));
        assertThrows(IOException.class, () -> abandoned.socket(null));
    }

    @Test public void invalidUtf8AndExcessiveMessageLengthsAreRejectedBeforeDisplay() {
        for (byte[] frame : Arrays.asList(new byte[]{(byte)255,(byte)255}, new byte[]{0,1,(byte)255})) {
            assertThrows(IOException.class, () -> PrivateChatWire.readText(
                    new DataInputStream(new ByteArrayInputStream(frame)),PrivateChatWire.MAX_TEXT));
        }
    }
}
