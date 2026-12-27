package com.jimi.updatenative;

import java.io.File;
import java.io.IOException;
import java.util.function.Supplier;

/** Recover storage from the Qwen3-TTS model unpacked by older Android clients. */
final class LegacySpeechFiles {
    private static final String MODEL =
            "67cbe04239d079d3e3649a054258b8cf1553a99a03cc5b38d57350c6905e4cbd.gguf";

    private LegacySpeechFiles() {}

    static void clean(Supplier<File> storage, CacheStorageInfo.LinkChecker links) {
        try {
            File noBackup = storage.get();
            if (noBackup == null) return;
            File directory = new File(noBackup.getCanonicalFile(), "qwen3-tts");
            if (!directory.isDirectory() || links.isLink(directory)
                    || !directory.equals(directory.getCanonicalFile())) return;
            // Preserve other models and never traverse a symbolic link or recurse into user data.
            for (String name : new String[] {MODEL, "weights.partial", "extract.lock"}) {
                File file = new File(directory, name);
                if (file.isFile() && !links.isLink(file) && file.equals(file.getCanonicalFile())) file.delete();
            }
            directory.delete(); // Succeeds only when empty. A later launch can retry failed deletions.
        } catch (IOException | IllegalStateException | SecurityException ignored) {
            // App storage may be unavailable during startup.
        }
    }
}
