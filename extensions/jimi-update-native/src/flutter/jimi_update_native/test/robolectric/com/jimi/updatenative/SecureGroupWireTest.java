package com.jimi.updatenative;

import static org.junit.Assert.*;
import java.io.IOException;
import java.net.SocketException;
import java.net.SocketTimeoutException;
import java.net.UnknownHostException;
import javax.net.ssl.SSLHandshakeException;
import org.junit.Test;

public class SecureGroupWireTest {
    @Test public void transientHeartbeatCanRetryOnlyInsideExistingLease() {
        assertTrue(SecureGroupWire.retryHeartbeat(new SocketTimeoutException(), 8000, 15000));
        assertTrue(SecureGroupWire.retryHeartbeat(new SocketException("connection reset"), 9000, 15000));
        assertTrue(SecureGroupWire.retryHeartbeat(new UnknownHostException(), 14999, 15000));
        assertFalse(SecureGroupWire.retryHeartbeat(new SocketTimeoutException(), 15000, 15000));
        assertFalse(SecureGroupWire.retryHeartbeat(new SocketException(), 1, 0));
    }

    @Test public void authorizationMembershipAndTlsErrorsLockOnFirstCheck() {
        assertFalse(SecureGroupWire.retryHeartbeat(new SecureGroupWire.Failure("VAULT_DENIED", ""), 1, 15000));
        assertFalse(SecureGroupWire.retryHeartbeat(new IOException("group membership changed"), 1, 15000));
        assertFalse(SecureGroupWire.retryHeartbeat(new SSLHandshakeException("untrusted certificate"), 1, 15000));
    }
}
