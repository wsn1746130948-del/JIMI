package dev.wired.ultra;

import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.util.Base64;
import javax.crypto.Cipher;
import javax.crypto.SecretKey;
import javax.crypto.spec.GCMParameterSpec;

/** Versioned envelope for one local to-do list. Key material stays with its provider. */
final class RigTaskEnvelope {
    static final String PREFIX = "jimi.tasks.v1:";
    private static final byte[] PURPOSE = ("dev.wired.jimirig/desktop/" + PREFIX)
            .getBytes(StandardCharsets.UTF_8);
    private static final int IV_BYTES = 12;
    private static final int TAG_BITS = 128;
    private static final int MAX_BYTES = 256 * 1024;

    private RigTaskEnvelope() {}

    static String seal(SecretKey key, String json) throws GeneralSecurityException {
        byte[] plain = json.getBytes(StandardCharsets.UTF_8);
        if (plain.length < 2 || plain.length > MAX_BYTES) throw new GeneralSecurityException("size");
        Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
        // AndroidKeyStore generates a fresh, random IV for every encryption.
        cipher.init(Cipher.ENCRYPT_MODE, key);
        cipher.updateAAD(PURPOSE);
        byte[] iv = cipher.getIV();
        if (iv == null || iv.length != IV_BYTES) throw new GeneralSecurityException("iv");
        byte[] sealed = cipher.doFinal(plain);
        byte[] frame = new byte[IV_BYTES + sealed.length];
        System.arraycopy(iv, 0, frame, 0, IV_BYTES);
        System.arraycopy(sealed, 0, frame, IV_BYTES, sealed.length);
        return PREFIX + Base64.getEncoder().encodeToString(frame);
    }

    static String open(SecretKey key, String envelope) throws GeneralSecurityException {
        if (!envelope.startsWith(PREFIX) || envelope.length() > 2 * MAX_BYTES)
            throw new GeneralSecurityException("format");
        byte[] frame;
        try {
            frame = Base64.getDecoder().decode(envelope.substring(PREFIX.length()));
        } catch (IllegalArgumentException bad) {
            throw new GeneralSecurityException("encoding", bad);
        }
        if (frame.length < IV_BYTES + TAG_BITS / 8 + 2
                || frame.length > MAX_BYTES + IV_BYTES + TAG_BITS / 8)
            throw new GeneralSecurityException("size");
        Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
        cipher.init(Cipher.DECRYPT_MODE, key, new GCMParameterSpec(TAG_BITS, frame, 0, IV_BYTES));
        cipher.updateAAD(PURPOSE);
        return new String(cipher.doFinal(frame, IV_BYTES, frame.length - IV_BYTES),
                StandardCharsets.UTF_8);
    }
}
