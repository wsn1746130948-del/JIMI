package com.jimi.updatenative;

import static org.junit.Assert.*;

import java.io.File;
import java.io.IOException;
import java.nio.file.Files;
import org.junit.Assume;
import org.junit.Rule;
import org.junit.Test;
import org.junit.rules.TemporaryFolder;

public class LegacySpeechFilesTest {
    @Rule public final TemporaryFolder tmp = new TemporaryFolder();

    private void clean() {
        LegacySpeechFiles.clean(tmp::getRoot, file -> Files.isSymbolicLink(file.toPath()));
    }

    @Test public void unavailableStorageOrMetadataCanRetryAtNextStartup() throws Exception {
        tmp.newFolder("qwen3-tts");
        File partial = tmp.newFile("qwen3-tts/weights.partial");
        LegacySpeechFiles.clean(() -> { throw new IllegalStateException("locked"); }, file -> false);
        LegacySpeechFiles.clean(tmp::getRoot, file -> { throw new IOException("unavailable"); });
        assertTrue(partial.isFile());
        clean();
        assertFalse(partial.exists());
    }

    @Test public void upgradeRemovesTheExactOldModelAndInterruptedExtractionOnly() throws Exception {
        File directory = tmp.newFolder("qwen3-tts");
        File model = tmp.newFile("qwen3-tts/67cbe04239d079d3e3649a054258b8cf1553a99a03cc5b38d57350c6905e4cbd.gguf");
        File partial = tmp.newFile("qwen3-tts/weights.partial");
        File lock = tmp.newFile("qwen3-tts/extract.lock");
        File other = tmp.newFile("qwen3-tts/other.gguf");
        File sibling = tmp.newFile("weights.partial");
        clean();
        clean();
        assertFalse(model.exists());
        assertFalse(partial.exists());
        assertFalse(lock.exists());
        assertTrue(other.isFile());
        assertTrue(sibling.isFile());
        Files.delete(other.toPath());
        clean();
        assertFalse(directory.exists());
        clean();
        assertFalse(directory.exists());
    }

    @Test public void redirectedModelDirectoryIsSkipped() throws Exception {
        File target = tmp.newFolder("other");
        File unrelated = tmp.newFile("other/weights.partial");
        File link = new File(tmp.getRoot(), "qwen3-tts");
        try {
            Files.createSymbolicLink(link.toPath(), target.toPath());
        } catch (IOException | UnsupportedOperationException | SecurityException unavailable) {
            Assume.assumeNoException(unavailable);
        }
        try {
            clean();
            assertTrue(unrelated.isFile());
            assertTrue(Files.isSymbolicLink(link.toPath()));
        } finally {
            Files.deleteIfExists(link.toPath());
        }
    }
}
