package com.jimi.updatenative;

import android.content.Context;
import android.os.Process;
import android.util.AtomicFile;
import android.util.Log;
import java.io.File;
import java.io.FileNotFoundException;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.function.Consumer;

/** Runs at most one short CPU completion per process. Nothing retains a user prompt or native KV cache. */
final class LocalQuestionGenerator {
    private static final AtomicBoolean BUSY = new AtomicBoolean();
    private static final AtomicBoolean REPORTED_FAILURE = new AtomicBoolean();
    private static final String MODEL_ASSET = "models/minimind2/Q4-MiniMind2.gguf";
    private static final long MODEL_BYTES = 63_656_672L;
    private static final String MODEL_SHA256 = "e0e4592d6015327dbf1a71b8572284becd59e03344a3a4bc1365932ad7efa22e";
    // Accessed only by the single worker. No prompts, results or native handles are retained.
    private static File verifiedFile;
    private static long verifiedModified;

    private LocalQuestionGenerator() {}

    static void generate(Context app, String path, String prompt, int seed, String prefix,
                         List<?> choices, Consumer<Map<String, Object>> done) {
        Map<String, Object> result = new HashMap<>();
        result.put("text", "");
        result.put("choice", -1);
        if (choices.size() > 3) { done.accept(result); return; }
        byte[][] encoded = new byte[choices.size()][];
        for (int i = 0; i < encoded.length; i++) {
            Object candidate = choices.get(i);
            if (!(candidate instanceof String)) { done.accept(result); return; }
            encoded[i] = ((String) candidate).getBytes(StandardCharsets.UTF_8);
            if (encoded[i].length == 0 || encoded[i].length > 288) { done.accept(result); return; }
        }
        if (!MODEL_ASSET.equals(path) || prompt.isEmpty() || prompt.getBytes(StandardCharsets.UTF_8).length > 1920
                || prefix.getBytes(StandardCharsets.UTF_8).length > 96 || prefix.contains("?") || prefix.contains("？")
                || !BUSY.compareAndSet(false, true)) {
            done.accept(result);
            return;
        }
        Thread worker = new Thread(() -> {
            try {
                Process.setThreadPriority(Process.THREAD_PRIORITY_BACKGROUND);
                System.loadLibrary("jimi_minimind");
                byte[] output = nativeQuestion(materialize(app).getPath(), prompt.getBytes(StandardCharsets.UTF_8),
                        prefix.getBytes(StandardCharsets.UTF_8), encoded, Runtime.getRuntime().availableProcessors(), seed);
                if (output != null && output.length > 0) {
                    int index = output[0] - 1;
                    result.put("choice", index >= 0 && index < encoded.length ? index : -1);
                    result.put("text", new String(output, 1, output.length - 1, StandardCharsets.UTF_8));
                }
            } catch (IOException | NoSuchAlgorithmException | RuntimeException | LinkageError unavailable) {
                // Never log prompts, questions, paths or native error payloads.
                if (REPORTED_FAILURE.compareAndSet(false, true)) {
                    Log.w("JimiLocalQuestions", "Local model unavailable: " + unavailable.getClass().getSimpleName());
                }
            } finally {
                BUSY.set(false);
                done.accept(result);
            }
        }, "jimi-local-question");
        worker.start();
    }

    static File materialize(Context app) throws IOException, NoSuchAlgorithmException {
        File target = new File(app.getNoBackupFilesDir(), MODEL_ASSET);
        if (target.length() == MODEL_BYTES && target.equals(verifiedFile)
                && target.lastModified() == verifiedModified) return target;
        AtomicFile weights = new AtomicFile(target);
        boolean verified = false;
        try (InputStream existing = weights.openRead()) {
            verified = target.length() == MODEL_BYTES && verifyStream(existing, null);
        } catch (FileNotFoundException firstUse) {
            // First use or a previous copy was interrupted before committing.
        }
        if (!verified) {
            // An invalid cache has no recoverable data. AtomicFile restores only complete subsequent writes.
            weights.delete();
            File parent = target.getParentFile();
            if (!parent.isDirectory() && !parent.mkdirs() && !parent.isDirectory()) {
                throw new IOException("cannot create model directory");
            }
            try (InputStream asset = app.getAssets().open(MODEL_ASSET)) {
                FileOutputStream staged = weights.startWrite();
                try {
                    if (!verifyStream(asset, staged)) throw new IOException("invalid bundled model");
                    weights.finishWrite(staged);
                    if (target.length() != MODEL_BYTES) throw new IOException("model write not committed");
                } catch (IOException | NoSuchAlgorithmException | RuntimeException failure) {
                    weights.failWrite(staged);
                    throw failure;
                }
            }
        }
        verifiedFile = target;
        verifiedModified = target.lastModified();
        return target;
    }

    private static boolean verifyStream(InputStream stream, FileOutputStream destination)
            throws IOException, NoSuchAlgorithmException {
        MessageDigest digest = MessageDigest.getInstance("SHA-256");
        byte[] buffer = new byte[64 * 1024];
        long size = 0;
        int count;
        while ((count = stream.read(buffer)) != -1) {
            size += count;
            if (size > MODEL_BYTES) return false;
            digest.update(buffer, 0, count);
            if (destination != null) destination.write(buffer, 0, count);
        }
        if (size != MODEL_BYTES) return false;
        byte[] hash = digest.digest();
        for (int i = 0; i < hash.length; i++) {
            int expected = Integer.parseInt(MODEL_SHA256.substring(i * 2, i * 2 + 2), 16);
            if ((hash[i] & 0xff) != expected) return false;
        }
        return true;
    }

    private static native byte[] nativeQuestion(String privateModel, byte[] prompt, byte[] prefix, byte[][] candidates,
                                                int cpuCount, int seed);
}
