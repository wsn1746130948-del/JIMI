package com.jimi.updatenative;

import static org.junit.Assert.*;

import com.vitorpamplona.mls.group.*;
import com.vitorpamplona.mls.messages.*;

import org.junit.Test;

import java.nio.charset.StandardCharsets;
import java.security.*;
import java.security.interfaces.ECPublicKey;
import java.security.spec.ECGenParameterSpec;
import java.util.Base64;

/** Actual published MLS library, two independent device identities, no account or network. */
public class SecureGroupMlsTest {
    static class Device {
        final KeyPair pair;
        final byte[] key = new byte[65];

        Device() throws Exception {
            KeyPairGenerator gen = KeyPairGenerator.getInstance("EC");
            gen.initialize(new ECGenParameterSpec("secp256r1"));
            pair = gen.generateKeyPair();
            ECPublicKey pub = (ECPublicKey) pair.getPublic();
            key[0] = 4;
            coordinate(pub.getW().getAffineX().toByteArray(), 1);
            coordinate(pub.getW().getAffineY().toByteArray(), 33);
        }

        void coordinate(byte[] coordinate, int start) {
            int n = Math.min(32, coordinate.length);
            System.arraycopy(coordinate, coordinate.length - n, key, start + 32 - n, n);
        }

        byte[] sign(String domain, byte[] data) throws Exception {
            Signature sig = Signature.getInstance("SHA256withECDSA");
            sig.initSign(pair.getPrivate());
            sig.update(domain.getBytes(StandardCharsets.UTF_8));
            sig.update(data);
            return sig.sign();
        }

        byte[] leaf(byte[] key) throws Exception {
            return sign("JIMI MLS leaf v1\0", key);
        }
    }

    @Test
    public void privateFramesJoinRestartLateJoinAndRemoval() throws Exception {
        Device alice = new Device(), bob = new Device(), imposter = new Device();
        byte[] gid = new byte[16], text = {1, 4, 6}, aad = new byte[0];
        new SecureRandom().nextBytes(gid);
        MlsGroup owner = SecureGroupMls.create(gid, alice.key, alice::leaf);
        byte[] before = owner.encrypt(text, aad);
        KeyPackageBundle bundle = SecureGroupMls.offer(bob.key, bob::leaf);
        byte[] offer = SecureGroupMls.publicOffer(bundle);
        assertThrows(
                GeneralSecurityException.class,
                () -> SecureGroupMls.verifyOffer(offer, imposter.key));
        CommitResult add = owner.addMember(SecureGroupMls.verifyOffer(offer, bob.key));
        assertEquals(1, add.getFramedCommitBytes()[3]);
        byte[] welcome = add.getWelcomeBytes();
        byte[] signature =
                alice.sign(
                        "JIMI MLS welcome v1\0", SecureGroupMls.welcomeDigest(welcome, alice.key));
        SecureGroupMls.verifyWelcome(alice.key, welcome, alice.key, signature);
        assertThrows(
                GeneralSecurityException.class,
                () -> SecureGroupMls.verifyWelcome(imposter.key, welcome, alice.key, signature));
        MlsGroup receiver =
                MlsGroup.Companion.processWelcome(welcome, bundle, SecureGroupMls.POLICY);
        SecureGroupMls.validateMembers(receiver, gid, bob.key);
        assertThrows(RuntimeException.class, () -> receiver.decrypt(before));
        byte[] encrypted = owner.encrypt(text, aad);
        assertEquals(2, encrypted[3]);
        assertArrayEquals(text, receiver.decrypt(encrypted).getContent());
        MlsGroup reopened =
                MlsGroup.Companion.restore(
                        MlsGroupState.Companion.decodeTls(receiver.saveState().encodeTls()),
                        SecureGroupMls.POLICY);
        assertArrayEquals(text, owner.decrypt(reopened.encrypt(text, aad)).getContent());
        owner.removeMember(receiver.getLeafIndex());
        byte[] next = owner.encrypt(text, aad);
        assertThrows(RuntimeException.class, () -> reopened.decrypt(next));
    }

    @Test
    public void injectedInnerCommitCannotChangeAnotherMemberOrKickLiveDevices() throws Exception {
        Device a = new Device(), b = new Device(), c = new Device();
        byte[] id = new byte[16];
        new SecureRandom().nextBytes(id);
        String owner = Base64.getEncoder().encodeToString(a.key),
                member = Base64.getEncoder().encodeToString(b.key);
        String target = Base64.getEncoder().encodeToString(c.key);
        MlsGroup alice = SecureGroupMls.create(id, a.key, a::leaf);
        KeyPackageBundle bob = SecureGroupMls.offer(b.key, b::leaf),
                carol = SecureGroupMls.offer(c.key, c::leaf);
        MlsGroup peer =
                MlsGroup.Companion.processWelcome(
                        alice.addMember(bob.getKeyPackage().toTlsBytes()).getWelcomeBytes(),
                        bob,
                        SecureGroupMls.POLICY);
        CommitResult invite = alice.addMember(carol.getKeyPackage().toTlsBytes());
        byte[] add = invite.getFramedCommitBytes();
        assertEquals(owner, SecureGroupMls.authorize(peer, add, owner, owner, target, "", false));
        assertThrows(
                GeneralSecurityException.class,
                () -> SecureGroupMls.authorize(peer, add, owner, owner, member, "", false));
        peer.processFramedCommit(add);
        MlsGroup added =
                MlsGroup.Companion.processWelcome(
                        invite.getWelcomeBytes(), carol, SecureGroupMls.POLICY);
        byte[] kicked = peer.removeMember(added.getLeafIndex()).getFramedCommitBytes();
        assertThrows(
                GeneralSecurityException.class,
                () -> SecureGroupMls.authorize(alice, kicked, owner, member, "", target, false));
        assertThrows(
                GeneralSecurityException.class,
                () -> SecureGroupMls.authorize(alice, kicked, owner, owner, "", target, false));
        assertEquals(
                owner, SecureGroupMls.authorize(alice, kicked, owner, member, "", target, true));
    }
}
