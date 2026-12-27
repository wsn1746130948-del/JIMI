package dev.wired.ultra;

import android.app.ActivityManager;
import android.content.Context;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;

import org.json.JSONObject;

import java.io.File;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.StandardCopyOption;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;

import io.flutter.plugin.common.MethodChannel;

/** Same-UID, session-bound transport. Credentials and model selection stay in JIMI. */
final class RigAi {
    // One file owner across Flutter activity recreation. No HTTP, account data or
    // connection test here. The separate JIMI runtime validates each explicit request.
    private static final ScheduledExecutorService IO = Executors.newSingleThreadScheduledExecutor();
    private static final long TIMEOUT_MS = 105000;
    private static final long CLAIM_MS = 9000;
    private static Pending owner; // IO thread only
    private final Handler main = new Handler(Looper.getMainLooper());
    private final Context context;
    private final File dir;
    private volatile Pending current;

    private static final class Pending {
        final String id = UUID.randomUUID().toString().replace("-", "");
        final String thread;
        final MethodChannel.Result result;
        final long deadline = SystemClock.elapsedRealtime() + TIMEOUT_MS;
        final long readyBy = SystemClock.elapsedRealtime() + 15000;
        long sent, claimDeadline;
        String session;

        Pending(String thread, MethodChannel.Result result) {
            this.thread = thread;
            this.result = result;
        }
    }

    RigAi(Context context) {
        this.context = context;
        dir = context.getFilesDir();
        IO.execute(() -> {
            if (owner == null) clear();
        });
    }

    private File file(String suffix) {
        return new File(dir, "rig-ai-" + suffix);
    }

    private static String read(File file, int maxBytes) throws IOException {
        if (!file.isFile() || file.length() < 1 || file.length() > maxBytes) return "";
        return new String(Files.readAllBytes(file.toPath()), StandardCharsets.UTF_8);
    }

    private void publish(String suffix, String data) throws IOException {
        File temp = file(suffix + ".tmp");
        try {
            Files.write(temp.toPath(), data.getBytes(StandardCharsets.UTF_8));
            Files.move(temp.toPath(), file(suffix).toPath(), StandardCopyOption.ATOMIC_MOVE,
                    StandardCopyOption.REPLACE_EXISTING);
        } finally {
            temp.delete();
        }
    }

    private void clear() {
        // Invalidate the ticket before deleting any text, including interrupted writes.
        for (String name : new String[]{"active", "request.json", "reply.json",
                "active.tmp", "request.json.tmp"}) file(name).delete();
    }

    private static long now() { return System.currentTimeMillis() / 1000L; }

    // Null means the device has not provided process visibility. A recent
    // heartbeat is still usable on a device that restricts process enumeration.
    private Boolean running() {
        try {
            ActivityManager manager = context.getSystemService(ActivityManager.class);
            List<ActivityManager.RunningAppProcessInfo> all =
                    manager == null ? null : manager.getRunningAppProcesses();
            if (all == null || all.isEmpty()) return null;
            for (ActivityManager.RunningAppProcessInfo process : all) {
                if (process.uid == android.os.Process.myUid()
                        && context.getPackageName().equals(process.processName)) return true;
            }
            return false;
        } catch (SecurityException hidden) {
            return null;
        }
    }

    private String session() throws IOException {
        String raw = read(file("session"), 32);
        return raw.matches("[0-9a-f]{32}") ? raw : "";
    }

    private String state() {
        try {
            Boolean live = running();
            if (Boolean.FALSE.equals(live)) return "start";
            String raw = read(file("status.json"), 4096);
            if (raw.isEmpty()) return live == null ? "start" : "unavailable";
            JSONObject json = new JSONObject(raw);
            long age = now() - json.getLong("timestamp");
            if (age < -5) return "unavailable";
            // A background Python event loop may miss a heartbeat. The receiver
            // checks its active account and permissions again before dispatch.
            if (live == null && age > 35) return "start";
            String status = json.getString("state");
            switch (status) {
                case "ready": return session().isEmpty() ? "unavailable" : "ready";
                case "login": case "disabled": case "policy": case "model": return status;
                default: return "unavailable";
            }
        } catch (Exception failed) {
            return "unavailable";
        }
    }

    void status(MethodChannel.Result result) {
        IO.execute(() -> {
            String value = state();
            main.post(() -> result.success(value));
        });
    }

    private static Map<String, String> response(String answer, String error) {
        Map<String, String> reply = new HashMap<>();
        reply.put("answer", answer);
        reply.put("error", error);
        return reply;
    }

    void ask(Object raw, boolean foreground, MethodChannel.Result result) {
        if (!foreground || current != null) {
            result.success(response("", foreground ? "busy" : "cancelled"));
            return;
        }
        Object input = raw instanceof Map ? ((Map<?, ?>) raw).get("text") : null;
        Object thread = raw instanceof Map ? ((Map<?, ?>) raw).get("thread") : null;
        if (!(input instanceof String) || !(thread instanceof String)
                || !((String) thread).matches("[0-9a-f]{32}")) {
            result.success(response("", "invalid"));
            return;
        }
        String text = ((String) input).trim();
        if (text.isEmpty() || text.codePointCount(0, text.length()) > 2048) {
            result.success(response("", "invalid"));
            return;
        }
        // Bind only for an explicit question. Opening the assistant or
        // issuing a local device command does not start the client.
        if (!RigClientService.connect(context)) {
            result.success(response("", "start"));
            return;
        }
        Pending job = current = new Pending((String) thread, result);
        IO.execute(() -> submit(job, text));
    }

    private void submit(Pending job, String text) {
        if (current != job) return;
        if (owner != null && owner != job) { finish(job, "", "busy"); return; }
        try {
            if (owner == null) {
                owner = job;
                clear();
            }
            String status = RigClientService.connected() ? state() : "start";
            // Only wait for the local session before publication. Never
            // resubmit a claimed or potentially billed question.
            if (("start".equals(status) || "unavailable".equals(status))
                    && SystemClock.elapsedRealtime() < job.readyBy) {
                IO.schedule(() -> submit(job, text), 180, TimeUnit.MILLISECONDS);
                return;
            }
            if (!"ready".equals(status)) { finish(job, "", status); return; }
            job.session = session();
            if (job.session.isEmpty()) { finish(job, "", "session"); return; }
            job.sent = now();
            String payload = new JSONObject().put("id", job.id).put("thread", job.thread)
                    .put("session", job.session).put("text", text)
                    .put("timestamp", job.sent).toString();
            if (current != job) return;
            publish("active", job.id);
            if (current != job || !job.session.equals(session())) {
                finish(job, "", "session");
                return;
            }
            publish("request.json", payload);
            job.claimDeadline = SystemClock.elapsedRealtime() + CLAIM_MS;
            poll(job);
        } catch (Exception failed) {
            finish(job, "", "unavailable");
        }
    }

    private void poll(Pending job) {
        if (current != job || owner != job) return;
        try {
            long remaining = job.deadline - SystemClock.elapsedRealtime();
            if (remaining <= 0) { finish(job, "", "timeout"); return; }
            if (!job.id.equals(read(file("active"), 32)) || !job.session.equals(session())) {
                finish(job, "", "session");
                return;
            }
            // Python claims by atomic rename. Only a successful unlink means
            // the request was still waiting, even if the two operations race.
            if (job.claimDeadline != 0 && SystemClock.elapsedRealtime() >= job.claimDeadline) {
                job.claimDeadline = 0;
                if (Files.deleteIfExists(file("request.json").toPath())) {
                    finish(job, "", Boolean.FALSE.equals(running()) ? "start" : "unavailable");
                    return;
                }
            }
            String data = read(file("reply.json"), 1024 * 1024);
            if (!data.isEmpty()) {
                JSONObject reply = new JSONObject(data);
                if (job.id.equals(reply.optString("id"))) {
                    long timestamp = reply.getLong("timestamp");
                    if (!job.session.equals(reply.optString("session"))
                            || !job.thread.equals(reply.optString("thread", job.thread))
                            || timestamp < job.sent || timestamp > now() + 5
                            || now() - timestamp > TIMEOUT_MS / 1000L
                            || !job.session.equals(session())
                            || !job.id.equals(read(file("active"), 32))) {
                        finish(job, "", "session");
                        return;
                    }
                    if (!(reply.opt("answer") instanceof String) || !(reply.opt("error") instanceof String)) {
                        finish(job, "", "unavailable");
                        return;
                    }
                    String error = reply.getString("error");
                    finish(job, error.isEmpty() ? reply.getString("answer") : "", error);
                    return;
                }
            }
            long delay = Math.min(remaining, 300);
            if (job.claimDeadline != 0) {
                delay = Math.min(delay, Math.max(0, job.claimDeadline - SystemClock.elapsedRealtime()));
            }
            IO.schedule(() -> poll(job), delay, TimeUnit.MILLISECONDS);
        } catch (Exception failed) {
            finish(job, "", "unavailable");
        }
    }

    private void release(Pending job) {
        if (owner != job) return;
        clear();
        owner = null;
    }

    private void finish(Pending job, String answer, String error) {
        release(job);
        main.post(() -> {
            if (current != job) return;
            current = null;
            job.result.success(response(answer, error));
        });
    }

    void cancel() {
        Pending job = current;
        if (job == null) return;
        current = null;
        IO.execute(() -> release(job));
        job.result.success(response("", "cancelled"));
    }
}
