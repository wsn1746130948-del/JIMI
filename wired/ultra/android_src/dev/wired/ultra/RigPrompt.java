package dev.wired.ultra;

import android.content.Context;
import android.os.Handler;
import android.os.Looper;
import org.json.JSONObject;
import java.io.File;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.StandardCopyOption;
import java.util.Arrays;

/** One device-local, expiring draft. The receiving user chooses whether to submit. */
final class RigPrompt {
    static boolean deliver(Context context, String text) {
        if (text == null || text.trim().isEmpty() || text.length() > 4096) return false;
        File dir = context.getFilesDir();
        File token = new File(dir, "rig-session");
        File pending = new File(dir, "rig-prompt.json");
        File temp = new File(dir, "rig-prompt.tmp");
        try {
            if (token.length() != 32) return false;
            String nonce = new String(Files.readAllBytes(token.toPath()), StandardCharsets.US_ASCII);
            if (!nonce.matches("[a-f0-9]{32}")) return false;
            byte[] payload = new JSONObject().put("text", text.trim())
                    .put("session", nonce).put("timestamp", System.currentTimeMillis()/1000.0)
                    .toString().getBytes(StandardCharsets.UTF_8);
            Files.write(temp.toPath(), payload);
            Files.move(temp.toPath(), pending.toPath(), StandardCopyOption.ATOMIC_MOVE,
                    StandardCopyOption.REPLACE_EXISTING);
            if (!RigRoutes.restore(context)) {
                pending.delete();
                return false;
            }
            new Handler(Looper.getMainLooper()).postDelayed(() -> {
                try {
                    if (pending.length() == payload.length && Arrays.equals(
                            Files.readAllBytes(pending.toPath()), payload)) pending.delete();
                } catch (Exception ignored) {} finally { Arrays.fill(payload, (byte)0); }
            }, 61000);
            return true;
        } catch (Exception failed) {
            temp.delete();
            return false;
        }
    }
}
