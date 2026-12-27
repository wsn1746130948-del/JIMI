// 维护说明（职责与约束）
// 安装流程状态的本地记录，跨系统安装确认界面保存待完成操作信息。
// 状态写入不代表安装成功，最终结果以系统回调为准；过期状态应避免阻止之后的正常更新。

package com.jimi.updatenative;

import android.content.Context;
import android.content.SharedPreferences;
import java.util.HashMap;
import java.util.Map;

/** A single install attempt survives engine/activity disposal and self-replace. */
final class InstallState {
    static final String ACTION = "com.jimi.updatenative.INSTALL_STATUS";
    static final String TOKEN = "jimi_install_token";
    static final String SESSION = "jimi_session_id";
    private static final String PREFS = "jimi_update_native_install";
    private static final long PERMISSION_MAX_AGE_MS = 24L * 60 * 60 * 1000;

    static final class PendingInstall {
        final String id, path, hash;
        PendingInstall(String id, String path, String hash) {
            this.id = id; this.path = path; this.hash = hash;
        }
    }

    private InstallState() {}

    static SharedPreferences prefs(Context context) {
        return context.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
    }

    static synchronized PendingInstall awaitingPermission(Context context, String path, String hash) {
        long now = System.currentTimeMillis();
        String id = java.util.UUID.randomUUID().toString();
        if (!prefs(context).edit().clear().putString("status", "permission_required")
                .putString("pending_id", id)
                .putString("pending_path", path).putString("expected_sha256", hash)
                .putLong("pending_at", now).putLong("updated_at", now).commit()) {
            throw new IllegalStateException("install_state_write_failed");
        }
        return new PendingInstall(id, path, hash);
    }

    /** The process-wide install latch must be held while claiming or preparing. */
    static synchronized PendingInstall claimPending(Context context) {
        SharedPreferences p = prefs(context);
        String status = p.getString("status", "none");
        if (!"permission_required".equals(status) && !"preparing".equals(status)) return null;
        long age = System.currentTimeMillis() - p.getLong("pending_at", 0);
        String id = p.getString("pending_id", ""), path = p.getString("pending_path", "");
        String hash = p.getString("expected_sha256", "");
        if (age < 0 || age > PERMISSION_MAX_AGE_MS) {
            changed(context, "failure", -1, "permission_request_expired");
            return null;
        }
        if (id.isEmpty() || path.isEmpty() || !hash.matches("[0-9a-f]{64}")) {
            changed(context, "failure", -1, "pending_install_invalid");
            return null;
        }
        changed(context, "preparing", -1, null);
        return new PendingInstall(id, path, hash);
    }

    static synchronized void pendingResult(Context context, PendingInstall pending, String status, String reason) {
        if (pending.id.equals(prefs(context).getString("pending_id", ""))) {
            changed(context, status, -1, reason);
        }
    }

    // 审阅说明：同步写 session 与随机回调 token；状态跨引擎重建保留，但不代表系统安装成功。
    static synchronized void submitted(Context context, int session, String token,
            String hash, String packageName, long versionCode) {
        boolean saved = prefs(context).edit().clear()
                .putString("status", "submitted").putInt("session_id", session)
                .putString(TOKEN, token).putString("expected_sha256", hash)
                .putString("package_name", packageName).putLong("version_code", versionCode)
                .putLong("updated_at", System.currentTimeMillis()).commit();
        if (!saved) throw new IllegalStateException("install_state_write_failed");
    }

    static boolean matches(Context context, int session, String token) {
        SharedPreferences p = prefs(context);
        return session >= 0 && session == p.getInt("session_id", -1)
                && token != null && token.equals(p.getString(TOKEN, null));
    }

    static synchronized void changed(Context context, String status, int installerStatus, String reason) {
        SharedPreferences.Editor e = prefs(context).edit().putString("status", status)
                .putInt("installer_status", installerStatus)
                .putLong("updated_at", System.currentTimeMillis());
        if (reason == null || reason.isEmpty()) e.remove("reason");
        else e.putString("reason", reason);
        if (!"permission_required".equals(status) && !"preparing".equals(status)) {
            e.remove("pending_id").remove("pending_path").remove("pending_at");
        }
        if (!e.commit()) throw new IllegalStateException("install_state_write_failed");
    }

    // 审阅说明：比较当前 session/token 与写入保持同一锁，迟到广播不能覆盖后一次安装状态。
    static synchronized boolean changedIfMatches(Context context, int session, String token,
            String status, int installerStatus, String reason) {
        if (!matches(context, session, token)) return false;
        changed(context, status, installerStatus, reason);
        return true;
    }

    static Map<String, Object> read(Context context) {
        SharedPreferences p = prefs(context);
        Map<String, Object> value = new HashMap<>();
        value.put("available", true);
        value.put("permission_resume_supported", true);
        value.put("status", p.getString("status", "none"));
        for (String key : new String[] {"expected_sha256", "package_name", "reason"}) {
            if (p.contains(key)) value.put(key, p.getString(key, ""));
        }
        for (String key : new String[] {"session_id", "installer_status"}) {
            if (p.contains(key)) value.put(key, p.getInt(key, -1));
        }
        for (String key : new String[] {"version_code", "updated_at"}) {
            if (p.contains(key)) value.put(key, p.getLong(key, 0));
        }
        return value;
    }
}
