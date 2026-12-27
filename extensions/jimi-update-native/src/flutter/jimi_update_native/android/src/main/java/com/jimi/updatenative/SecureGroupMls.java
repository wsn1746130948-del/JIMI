package com.jimi.updatenative;

import com.vitorpamplona.crypto.curve25519.Ed25519;
import com.vitorpamplona.crypto.curve25519.Ed25519KeyPair;
import com.vitorpamplona.mls.codec.TlsReader;
import com.vitorpamplona.mls.framing.ContentType;
import com.vitorpamplona.mls.framing.MlsMessage;
import com.vitorpamplona.mls.framing.PublicMessage;
import com.vitorpamplona.mls.framing.SenderType;
import com.vitorpamplona.mls.framing.WireFormat;
import com.vitorpamplona.mls.group.MlsGroup;
import com.vitorpamplona.mls.group.MlsGroupPolicy;
import com.vitorpamplona.mls.messages.Commit;
import com.vitorpamplona.mls.messages.KeyPackageBundle;
import com.vitorpamplona.mls.messages.MlsKeyPackage;
import com.vitorpamplona.mls.messages.Proposal;
import com.vitorpamplona.mls.messages.ProposalOrRef;
import com.vitorpamplona.mls.tree.Credential;
import com.vitorpamplona.mls.tree.LeafNode;

import kotlin.Pair;

import java.math.BigInteger;
import java.nio.charset.StandardCharsets;
import java.security.*;
import java.security.spec.*;
import java.util.*;

/** RFC 9420 suite 1 with BasicCredentials bound to JIMI's non-exportable P-256 device keys. */
final class SecureGroupMls {
    interface Signer {
        byte[] sign(byte[] leaf) throws Exception;
    }

    static final MlsGroupPolicy POLICY = MlsGroupPolicy.Companion.getPermissive();
    private static final byte[] DOMAIN = "JIMI MLS leaf v1\0".getBytes(StandardCharsets.UTF_8);

    private static byte[] credential(byte[] device, byte[] signature) {
        if (device.length != 65 || device[0] != 4 || signature.length < 8 || signature.length > 72)
            throw new IllegalArgumentException("设备身份证明无效");
        byte[] credential = Arrays.copyOf(device, 65 + signature.length);
        System.arraycopy(signature, 0, credential, 65, signature.length);
        return credential;
    }

    static MlsGroup create(byte[] gid, byte[] device, Signer signer) throws Exception {
        Ed25519KeyPair leaf = Ed25519.INSTANCE.generateKeyPair();
        return MlsGroup.Companion.create(
                credential(device, signer.sign(leaf.getPublicKey())),
                leaf.getPrivateKey(),
                Collections.emptyList(),
                Collections.emptyList(),
                POLICY,
                POLICY.getDefaultLeafCapabilities(),
                null,
                gid);
    }

    static KeyPackageBundle offer(byte[] device, Signer signer) throws Exception {
        // createKeyPackage is an instance method; its published bundle belongs to no room.
        MlsGroup factory =
                MlsGroup.Companion.create(
                        new byte[0],
                        null,
                        Collections.emptyList(),
                        Collections.emptyList(),
                        POLICY,
                        POLICY.getDefaultLeafCapabilities(),
                        null,
                        null);
        Ed25519KeyPair leaf = Ed25519.INSTANCE.generateKeyPair();
        return factory.createKeyPackage(
                credential(device, signer.sign(leaf.getPublicKey())),
                leaf.getPrivateKey(),
                leaf,
                Collections.emptyList(),
                POLICY.getDefaultLeafCapabilities(),
                Collections.emptyList(),
                null);
    }

    static byte[] publicOffer(KeyPackageBundle bundle) {
        return new MlsMessage(1, WireFormat.KEY_PACKAGE, bundle.getKeyPackage().toTlsBytes())
                .toTlsBytes();
    }

    static byte[] verifyOffer(byte[] packageWire, byte[] requestedDevice) throws Exception {
        TlsReader input = new TlsReader(packageWire, 0, packageWire.length);
        MlsMessage outer = MlsMessage.Companion.decodeTls(input);
        if (input.getHasRemaining()
                || outer.getVersion() != 1
                || outer.getWireFormat() != WireFormat.KEY_PACKAGE)
            throw new GeneralSecurityException("邀请申请格式错误");
        byte[] raw = outer.getPayload();
        TlsReader reader = new TlsReader(raw, 0, raw.length);
        MlsKeyPackage kp = MlsKeyPackage.Companion.decodeTls(reader);
        if (reader.getHasRemaining()
                || !kp.verifySignature()
                || !Arrays.equals(device(kp.getLeafNode()), requestedDevice))
            throw new GeneralSecurityException("邀请设备不匹配");
        return raw;
    }

    static byte[] device(LeafNode leaf) throws Exception {
        if (!(leaf.getCredential() instanceof Credential.Basic))
            throw new GeneralSecurityException();
        byte[] id = ((Credential.Basic) leaf.getCredential()).getIdentity();
        if (id.length < 73 || id.length > 137 || id[0] != 4) throw new GeneralSecurityException();
        byte[] key = Arrays.copyOf(id, 65);
        Signature verifier = verifier(key);
        verifier.update(DOMAIN);
        verifier.update(leaf.getSignatureKey());
        if (!verifier.verify(id, 65, id.length - 65))
            throw new GeneralSecurityException("群成员身份证明无效");
        return key;
    }

    static byte[] welcomeDigest(byte[] welcome, byte[] owner) throws GeneralSecurityException {
        if (owner.length != 65 || owner[0] != 4) throw new GeneralSecurityException();
        MessageDigest sha = MessageDigest.getInstance("SHA-256");
        sha.update(welcome);
        return sha.digest(owner);
    }

    static void verifyWelcome(byte[] inviter, byte[] welcome, byte[] owner, byte[] signature)
            throws Exception {
        Signature verifier = verifier(inviter);
        verifier.update("JIMI MLS welcome v1\0".getBytes(StandardCharsets.UTF_8));
        verifier.update(welcomeDigest(welcome, owner));
        if (!verifier.verify(signature)) throw new GeneralSecurityException("无法确认邀请人");
    }

    private static Signature verifier(byte[] id) throws Exception {
        if (id.length != 65 || id[0] != 4) throw new GeneralSecurityException();
        AlgorithmParameters parameters = AlgorithmParameters.getInstance("EC");
        parameters.init(new ECGenParameterSpec("secp256r1"));
        ECPoint point =
                new ECPoint(
                        new BigInteger(1, Arrays.copyOfRange(id, 1, 33)),
                        new BigInteger(1, Arrays.copyOfRange(id, 33, 65)));
        PublicKey key =
                KeyFactory.getInstance("EC")
                        .generatePublic(
                                new ECPublicKeySpec(
                                        point, parameters.getParameterSpec(ECParameterSpec.class)));
        Signature verifier = Signature.getInstance("SHA256withECDSA");
        verifier.initVerify(key);
        return verifier;
    }

    static void validateMembers(MlsGroup room, byte[] gid, byte[] own) throws Exception {
        if (!room.isLocalMember() || !Arrays.equals(room.getGroupId(), gid))
            throw new GeneralSecurityException();
        Set<String> devices = new HashSet<>();
        for (Pair<Integer, LeafNode> member : room.members()) {
            byte[] key = device(member.getSecond());
            if (!devices.add(Base64.getEncoder().encodeToString(key))
                    || (member.getFirst() == room.getLeafIndex() && !Arrays.equals(key, own)))
                throw new GeneralSecurityException("加密群成员不匹配");
        }
    }

    private static TlsReader reader(byte[] value) {
        return new TlsReader(value, 0, value.length);
    }

    private static String memberDevice(MlsGroup room, int index) throws Exception {
        for (Pair<Integer, LeafNode> peer : room.members())
            if (peer.getFirst() == index)
                return Base64.getEncoder().encodeToString(device(peer.getSecond()));
        throw new GeneralSecurityException("提交者或目标已不在群内");
    }

    /**
     * Verify the *inner* MLS proposals against the authenticated delivery operation and previous
     * owner. processFramedCommit authenticates the sender signature and confirmation tag. The
     * delivery service remains authoritative for whether an account's device was retired.
     */
    static String authorize(
            MlsGroup room,
            byte[] frame,
            String previousOwner,
            String actor,
            String add,
            String remove,
            boolean retired)
            throws Exception {
        MlsMessage outer = MlsMessage.Companion.decodeTls(reader(frame));
        if (outer.getWireFormat() != WireFormat.PUBLIC_MESSAGE)
            throw new GeneralSecurityException();
        PublicMessage message = PublicMessage.Companion.decodeTls(reader(outer.getPayload()));
        if (message.getContentType() != ContentType.COMMIT
                || message.getSender().getSenderType() != SenderType.MEMBER
                || !actor.equals(memberDevice(room, message.getSender().getLeafIndex())))
            throw new GeneralSecurityException("提交设备与群成员不符");
        List<ProposalOrRef> proposals =
                Commit.Companion.decodeTls(reader(message.getContent())).getProposals();
        if (proposals.isEmpty() && add.isEmpty() && remove.isEmpty()) return previousOwner;
        if (proposals.size() != 1 || !(proposals.get(0) instanceof ProposalOrRef.Inline))
            throw new GeneralSecurityException("不支持的成员变更");
        Proposal p = ((ProposalOrRef.Inline) proposals.get(0)).getProposal();
        if (p instanceof Proposal.Add
                && remove.isEmpty()
                && add.equals(
                        Base64.getEncoder()
                                .encodeToString(
                                        device(((Proposal.Add) p).getKeyPackage().getLeafNode()))))
            return previousOwner;
        if (p instanceof Proposal.Remove
                && add.isEmpty()
                && !remove.equals(actor)
                && remove.equals(memberDevice(room, ((Proposal.Remove) p).getRemovedLeafIndex()))
                && (actor.equals(previousOwner) || retired))
            return remove.equals(previousOwner) ? actor : previousOwner;
        throw new GeneralSecurityException("成员变更未获授权");
    }
}
