package com.jimi.updatenative;

import static org.junit.Assert.*;
import android.content.Context;
import java.io.File;
import java.io.RandomAccessFile;
import java.security.MessageDigest;
import java.util.concurrent.atomic.AtomicReference;
import java.io.FileInputStream;
import org.junit.Test;
import org.junit.runner.RunWith;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.RuntimeEnvironment;
import org.robolectric.annotation.Config;

@RunWith(RobolectricTestRunner.class)
@Config(sdk = 33)
public class LocalQuestionWeightsTest {
    @Test public void bundledAssetIsReusedAndCorruptCopyIsReplaced() throws Exception {
        Context app = RuntimeEnvironment.getApplication();
        File model = LocalQuestionGenerator.materialize(app);
        assertEquals(new File(app.getNoBackupFilesDir(), "models/minimind2/Q4-MiniMind2.gguf"), model);
        assertEquals(63656672L, model.length());
        long timestamp = model.lastModified();
        assertEquals(model, LocalQuestionGenerator.materialize(app));
        assertEquals(timestamp, model.lastModified());
        try (RandomAccessFile corrupted = new RandomAccessFile(model, "rw")) {
            corrupted.writeInt(0);
        }
        assertTrue(model.setLastModified(timestamp - 5000));
        assertEquals(model, LocalQuestionGenerator.materialize(app));
        MessageDigest digest = MessageDigest.getInstance("SHA-256");
        try (FileInputStream input = new FileInputStream(model)) {
            byte[] block = new byte[64 * 1024];
            int count;
            while ((count = input.read(block)) != -1) digest.update(block, 0, count);
        }
        assertEquals("e0e4592d6015327dbf1a71b8572284becd59e03344a3a4bc1365932ad7efa22e",
                     java.util.HexFormat.of().formatHex(digest.digest()));
    }

    @Test public void rejectsForeignModelBeforeStartingWorker() {
        AtomicReference<java.util.Map<String, Object>> value = new AtomicReference<>();
        LocalQuestionGenerator.generate(RuntimeEnvironment.getApplication(), "/foreign.gguf", "音乐", 0, "",
                                       java.util.Collections.emptyList(), value::set);
        assertEquals("", value.get().get("text"));
        assertEquals(-1, value.get().get("choice"));
    }
}
