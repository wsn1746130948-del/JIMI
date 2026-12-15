package dev.wired.ultra;

import android.app.ActivityManager;
import android.app.KeyguardManager;
import android.content.Context;
import android.content.SharedPreferences;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.io.File;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.StandardCopyOption;
import java.util.ArrayList;
import java.util.Collections;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.TimeUnit;

import io.flutter.plugin.common.MethodChannel;

/** Device-only tasks and short-lived, same-UID requests to the logged-in client. */
final class RigPanels {
    private static final ScheduledExecutorService IO = Executors.newSingleThreadScheduledExecutor();
    private static final Object TASKS = new Object();
    private static final String UNKNOWN_SEND = "发送结果未确认，请在聊天记录核实，避免重复发送";
    private static Pending owner; // only accessed on the single IO thread
    private final Context app;
    private final File dir;
    final RigPanelAvatars avatars;
    private final Handler main = new Handler(Looper.getMainLooper());
    private volatile Pending current;

    RigPanels(Context app) {
        this.app = app;
        dir = app.getFilesDir();
        avatars = new RigPanelAvatars(this, dir);
        IO.execute(() -> { if (owner == null) clear(); });
    }

    private SharedPreferences tasks() {
        return app.getSharedPreferences("wired.ultra.device.tasks", Context.MODE_PRIVATE);
    }

    private static boolean text(Object value, int limit) {
        if (!(value instanceof String)) return false;
        String s = (String) value;
        return !s.trim().isEmpty() && s.indexOf(0) < 0 && s.codePointCount(0, s.length()) <= limit;
    }

    private static boolean validTaskId(String id) {
        return id.matches("[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}");
    }

    // Serialized by the host's inventory executor and guarded across Activity recreation.
    List<Map<String, Object>> getTasks() throws JSONException {
        synchronized (TASKS) {
            JSONArray rows = new JSONArray(tasks().getString("tasks", "[]"));
            List<Map<String, Object>> out = new ArrayList<>();
            HashSet<String> ids = new HashSet<>();
            if (rows.length() > 100) throw new JSONException("invalid task count");
            for (int i = 0; i < rows.length(); i++) {
                JSONObject row = rows.getJSONObject(i);
                String id = row.getString("id");
                if (!validTaskId(id) || !ids.add(id) || !text(row.opt("text"), 180)
                        || !(row.opt("done") instanceof Boolean)) throw new JSONException("invalid task");
                Map<String, Object> item = new HashMap<>();
                item.put("id", id);
                item.put("text", row.getString("text"));
                item.put("done", row.getBoolean("done"));
                out.add(item);
            }
            return out;
        }
    }

    private boolean persist(List<Map<String, Object>> items) {
        return tasks().edit().putString("tasks", new JSONArray(items).toString()).commit();
    }

    boolean saveTask(Object raw) throws JSONException {
        if (!(raw instanceof Map)) return false;
        Map<?, ?> input = (Map<?, ?>) raw;
        if (!(input.get("id") instanceof String) || !text(input.get("text"), 180)
                || !(input.get("done") instanceof Boolean)) return false;
        String id = (String) input.get("id");
        synchronized (TASKS) {
            List<Map<String, Object>> all = getTasks();
            Map<String, Object> item = null;
            if (id.isEmpty()) {
                if (all.size() >= 100) return false;
                id = UUID.randomUUID().toString();
                for (Map<String, Object> row : all) if (id.equals(row.get("id"))) return false;
                item = new HashMap<>();
                item.put("id", id);
                all.add(0, item);
            } else {
                if (!validTaskId(id)) return false;
                for (Map<String, Object> row : all) if (id.equals(row.get("id"))) item = row;
                if (item == null) return false;
            }
            item.put("text", ((String) input.get("text")).trim());
            item.put("done", input.get("done"));
            return persist(all);
        }
    }

    boolean removeTask(Object raw) throws JSONException {
        if (!(raw instanceof String) || !validTaskId((String) raw)) return false;
        synchronized (TASKS) {
            List<Map<String, Object>> all = getTasks();
            return all.removeIf(item -> raw.equals(item.get("id"))) && persist(all);
        }
    }

    private static final class Pending {
        final String id = UUID.randomUUID().toString().replace("-", "");
        final String action, thread;
        final boolean send;
        final Long before;
        final Map<String, Object> page = new HashMap<>();
        final long deadline;
        final MethodChannel.Result result;
        String session;
        long sent;
        volatile boolean published;
        Pending(String action, String thread, Long before, MethodChannel.Result result) {
            this.action = action;
            this.thread = thread;
            this.before = before;
            this.result = result;
            send = "send".equals(action);
            deadline = SystemClock.elapsedRealtime()
                    + (send ? 30000 : "messages".equals(action) ? 28000 : 10000);
        }
    }

    static boolean hex(Object value) {
        return value instanceof String && ((String) value).matches("[0-9a-f]{32}");
    }

    private static boolean cursor(Object value) {
        return (value instanceof Integer || value instanceof Long) && ((Number) value).longValue() >= 0;
    }

    private static Map<String, Object> response(String error, List<Map<String, Object>> items) {
        Map<String, Object> data = new HashMap<>();
        data.put("error", error);
        data.put("items", items == null ? Collections.emptyList() : items);
        return data;
    }

    private File file(String suffix) { return new File(dir, "rig-panel-" + suffix); }
    private static long now() { return System.currentTimeMillis() / 1000L; }
    private String read(String suffix, int max) throws IOException {
        File f = file(suffix);
        if (!f.isFile() || f.length() <= 0 || f.length() > max) return "";
        return new String(Files.readAllBytes(f.toPath()), StandardCharsets.UTF_8);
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
        for (String name : new String[]{"active", "request.json", "reply.json",
                "active.tmp", "request.json.tmp"}) file(name).delete();
    }

    private boolean running() {
        ActivityManager am = app.getSystemService(ActivityManager.class);
        List<ActivityManager.RunningAppProcessInfo> list = am == null ? null : am.getRunningAppProcesses();
        if (list == null || list.isEmpty()) return true;
        for (ActivityManager.RunningAppProcessInfo process : list)
            if (process.uid == android.os.Process.myUid() && app.getPackageName().equals(process.processName))
                return true;
        return false;
    }

    boolean unlocked() {
        KeyguardManager lock = app.getSystemService(KeyguardManager.class);
        return lock != null && !lock.isDeviceLocked() && !lock.isKeyguardLocked();
    }

    private JSONObject status() throws Exception {
        return new JSONObject(read("status.json", 4096));
    }

    // Avatar workers only. A cached image must never outlive its login scope.
    String avatarSession() throws Exception {
        if (!unlocked()) return null;
        JSONObject state = status();
        long age = now() - state.getLong("timestamp");
        Object token = state.opt("session");
        return "ready".equals(state.opt("state")) && age >= -5 && age <= 60 && hex(token)
                ? (String) token : null;
    }

    void request(Object raw, boolean foreground, MethodChannel.Result result) {
        if (current != null || !foreground || !unlocked()) {
            result.success(response(current != null ? "busy" : "cancelled", null));
            return;
        }
        Map<?, ?> input = raw instanceof Map ? (Map<?, ?>) raw : Collections.emptyMap();
        Object name = input.get("action"), thread = input.get("thread"), msg = input.get("text");
        Object before = input.get("before");
        boolean listing = "chats".equals(name) || "favorites".equals(name);
        boolean send = "send".equals(name);
        if ((!listing && !send && !"messages".equals(name))
                || (before != null && (!"messages".equals(name) || !cursor(before)))
                || (listing ? !"".equals(thread) : !hex(thread))
                || (send ? !text(msg, 2000) : msg != null && !"".equals(msg))) {
            result.success(response("invalid", null));
            return;
        }
        Pending job = current = new Pending((String) name, (String) thread,
                before == null ? null : ((Number) before).longValue(), result);
        IO.execute(() -> submit(job, (String) msg));
    }

    private void submit(Pending job, String message) {
        if (current != job) return;
        if (owner != null) { finish(job, "busy", null); return; }
        owner = job;
        try {
            clear();
            if (!running()) { finish(job, "start", null); return; }
            JSONObject state = status();
            String label = state.getString("state");
            if (!"ready".equals(label)) {
                finish(job, label.matches("login|policy|disabled") ? label : "unavailable", null);
                return;
            }
            job.session = state.getString("session");
            job.sent = now();
            long age = job.sent - state.getLong("timestamp");
            if (!hex(job.session) || age < -5 || age > 60) {
                finish(job, "unavailable", null);
                return;
            }
            JSONObject payload = new JSONObject().put("id", job.id).put("session", job.session)
                    .put("action", job.action).put("thread", job.thread).put("timestamp", job.sent);
            if (job.send) payload.put("text", message.trim());
            if (job.before != null) payload.put("before", job.before);
            if (current != job || !unlocked()) { finish(job, "cancelled", null); return; }
            publish("active", job.id);
            if (current != job || !valid(job)) { finish(job, "session", null); return; }
            job.published = true;
            publish("request.json", payload.toString());
            poll(job);
        } catch (Exception failure) {
            finish(job, "unavailable", null);
        }
    }

    private boolean valid(Pending job) throws Exception {
        JSONObject state = status();
        return "ready".equals(state.optString("state")) && job.session.equals(state.optString("session"))
                && job.id.equals(read("active", 32));
    }

    private List<Map<String, Object>> items(Pending job, JSONArray rows) throws JSONException {
        int limit = job.send ? 1 : "messages".equals(job.action) ? 24 : 40;
        if (rows.length() > limit) throw new JSONException("oversized panel");
        List<Map<String, Object>> out = new ArrayList<>();
        for (int i = 0; i < rows.length(); i++) {
            JSONObject row = rows.getJSONObject(i);
            if (!hex(row.opt("id"))) throw new JSONException("invalid item");
            Map<String, Object> item = new HashMap<>();
            Object avatar = row.opt("avatar");
            if (avatar != null && !"".equals(avatar) && !hex(avatar))
                throw new JSONException("invalid avatar");
            item.put("avatar", avatar == null ? "" : avatar);
            for (String key : new String[]{"id", "title", "text", "time"}) {
                String value = row.optString(key, "");
                if (value.codePointCount(0, value.length()) > 2000) throw new JSONException("oversized field");
                item.put(key, value);
            }
            item.put("mine", row.optBoolean("mine", false));
            item.put("unread", Math.max(0, row.optInt("unread", 0)));
            out.add(item);
        }
        return out;
    }

    private static void page(Pending job, JSONObject row) throws JSONException {
        if (!"messages".equals(job.action) && !job.send) return;
        Object before = row.opt("before");
        if (before != null && !cursor(before)) throw new JSONException("invalid cursor");
        job.page.put("before", before == null ? 0L : ((Number) before).longValue());
        for (String field : new String[]{"hasMore", "offline"}) {
            Object flag = row.opt(field);
            if (flag != null && !(flag instanceof Boolean)) throw new JSONException("invalid page flag");
            job.page.put(field, Boolean.TRUE.equals(flag));
        }
        List<String> recalled = new ArrayList<>();
        if (row.has("recalled")) {
            JSONArray ids = row.getJSONArray("recalled");
            if (ids.length() > 512) throw new JSONException("oversized recall list");
            for (int i = 0; i < ids.length(); i++) {
                if (!hex(ids.get(i))) throw new JSONException("invalid recall id");
                recalled.add(ids.getString(i));
            }
        }
        job.page.put("recalled", recalled);
    }

    private void poll(Pending job) {
        if (current != job || owner != job) return;
        try {
            long remaining = job.deadline - SystemClock.elapsedRealtime();
            if (remaining <= 0) { finish(job, "timeout", null); return; }
            if (!unlocked() || !valid(job)) { finish(job, "session", null); return; }
            String data = read("reply.json", 1024 * 1024);
            if (!data.isEmpty()) {
                JSONObject row = new JSONObject(data);
                if (job.id.equals(row.optString("id"))) {
                    long ts = row.getLong("timestamp");
                    if (!job.session.equals(row.optString("session")) || ts < job.sent
                            || ts > now() + 5 || now() - ts > 30 || !valid(job)) {
                        finish(job, "session", null);
                        return;
                    }
                    String error = row.getString("error");
                    if (!error.isEmpty()) {
                        finish(job, error, Collections.emptyList());
                    } else {
                        List<Map<String, Object>> rows = items(job, row.getJSONArray("items"));
                        page(job, row);
                        if (!valid(job)) { finish(job, "session", null); return; }
                        finish(job, "", rows);
                    }
                    return;
                }
            }
            IO.schedule(() -> poll(job), Math.min(remaining, 200), TimeUnit.MILLISECONDS);
        } catch (Exception failure) {
            finish(job, "unavailable", null);
        }
    }

    private void release(Pending job) {
        if (owner == job) {
            clear();
            owner = null;
        }
    }

    private void finish(Pending job, String error, List<Map<String, Object>> items) {
        release(job);
        String outcome = job.send && job.published && items == null ? UNKNOWN_SEND : error;
        main.post(() -> {
            if (current != job) return;
            current = null;
            if (!unlocked()) {
                job.result.success(response(job.send ? UNKNOWN_SEND : "cancelled", null));
                return;
            }
            Map<String, Object> data = response(outcome, items);
            if (outcome.isEmpty()) data.putAll(job.page);
            job.result.success(data);
        });
    }

    void cancel() {
        avatars.cancel();
        Pending job = current;
        if (job == null) return;
        current = null;
        IO.execute(() -> release(job));
        job.result.success(response(job.send && job.published ? UNKNOWN_SEND : "cancelled", null));
    }
}
