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
import javax.net.ssl.SSLContext;
import javax.net.ssl.SSLSocket;
import org.junit.Test;

public class PrivateChatWireTest {
    private String[] connect(SSLContext client, SSLContext server) throws Exception {
        Socket[] pipe = PrivateChatRelay.loopbackPair();
        ExecutorService workers = Executors.newFixedThreadPool(2);
        try {
            Future<String> caller = workers.submit(() -> end(pipe[0], client, true));
            Future<String> recipient = workers.submit(() -> end(pipe[1], server, false));
            return new String[]{caller.get(10,TimeUnit.SECONDS), recipient.get(10,TimeUnit.SECONDS)};
        } finally {
            pipe[0].close(); pipe[1].close(); workers.shutdownNow();
        }
    }

    private String end(Socket underlying, SSLContext context, boolean initiator) throws Exception {
        try (SSLSocket socket = (SSLSocket)context.getSocketFactory().createSocket(underlying,"jimi-peer",0,true)) {
            PrivateChatWire.handshake(socket,initiator);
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
            return code;
        }
    }

    @Test public void bothSidesMatchButTwoTlsLinksThroughAnImpostorDoNot() throws Exception {
        SSLContext a = PrivateChatWire.identity(), b = PrivateChatWire.identity(), impostor = PrivateChatWire.identity();
        String[] valid = connect(a,b), firstLeg = connect(a,impostor), secondLeg = connect(impostor,b);
        assertEquals(valid[0], valid[1]);
        assertTrue(valid[0].matches("[A-F0-9]{4}-[A-F0-9]{4}-[A-F0-9]{4}"));
        assertNotEquals(firstLeg[0],secondLeg[1]);
        assertNotEquals(valid[0],connect(a,b)[0]);
    }

    @Test public void invalidUtf8AndExcessiveMessageLengthsAreRejectedBeforeDisplay() {
        for (byte[] frame : Arrays.asList(new byte[]{(byte)255,(byte)255}, new byte[]{0,1,(byte)255})) {
            assertThrows(IOException.class, () -> PrivateChatWire.readText(
                    new DataInputStream(new ByteArrayInputStream(frame)),PrivateChatWire.MAX_TEXT));
        }
    }
}
