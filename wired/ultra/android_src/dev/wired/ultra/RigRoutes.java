package dev.wired.ultra;

import android.app.ActivityManager;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.os.Handler;
import android.os.Looper;

import org.json.JSONObject;

import java.io.File;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.StandardCopyOption;
import java.util.Arrays;
import java.util.HashMap;
import java.util.Map;

/** Private one-shot navigation. Never accept a URL, package name, message or intent. */
final class RigRoutes {
    private RigRoutes() {}

    private static boolean left(Object value) {
        return "life".equals(value) || "video".equals(value) || "anime".equals(value);
    }

    static Map<String, String> preferences(SharedPreferences store) {
        Map<String, ?> current = store.getAll();
        Map<String, String> result = new HashMap<>();
        Object page = current.get("left");
        result.put("left", left(page) ? (String) page : "life");
        result.put("character", "anime".equals(current.get("character")) ? "anime" : "fox");
        result.put("controlCenter", "android".equals(current.get("controlCenter")) ? "android" : "jimi");
        return result;
    }

    static boolean save(SharedPreferences store, Object request) {
        if (!(request instanceof Map)) return false;
        Map<?, ?> params = (Map<?, ?>) request;
        Object key = params.get("key"), value = params.get("value");
        if (params.size() != 2 || !(key instanceof String) || !(value instanceof String)) return false;
        if ("left".equals(key)) {
            if (!left(value)) return false;
        } else if ("character".equals(key)) {
            if (!"fox".equals(value) && !"anime".equals(value)) return false;
        } else if ("controlCenter".equals(key)) {
            if (!"jimi".equals(value) && !"android".equals(value)) return false;
        } else return false;
        store.edit().putString((String) key, (String) value).apply();
        return true;
    }

    // Public icon aliases only get this fixed destination. The launcher's
    // private MethodChannel is the sole source of shortcut destinations.
    static boolean ordinary(Context context) {
        return deliver(context, "jimi");
    }

    static boolean open(Context context, Object raw) {
        if (!(raw instanceof String) || (!left(raw) && !"chat".equals(raw))) return false;
        return deliver(context, (String) raw);
    }

    /** The original private launcher owns cold starts and task reuse. */
    static boolean restore(Context context) {
        try {
            context.startActivity(new Intent(Intent.ACTION_MAIN)
                    .setClassName(context, "com.jimi.updatenative.LauncherEntryActivity")
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
            return true;
        } catch (RuntimeException unavailable) {
            return false;
        }
    }

    // moveToFront alone can leave an old player above Flutter indefinitely.
    // Only an explicit icon/shortcut launch may peel off that known overlay,
    // never a permission dialog, deep link, player return, or normal resume.
    @SuppressWarnings("deprecation")
    private static boolean returnFromPlayer(Context context) {
        String pkg = context.getPackageName();
        ComponentName main = new ComponentName(pkg, pkg + ".MainActivity");
        try {
            for (ActivityManager.AppTask task : context.getSystemService(ActivityManager.class).getAppTasks()) {
                ActivityManager.RecentTaskInfo info = task.getTaskInfo();
                if (info.baseIntent == null || !main.equals(info.baseIntent.getComponent())) continue;
                ComponentName top = info.topActivity;
                if (top == null || !pkg.equals(top.getPackageName())) return false;
                String name = top.getClassName();
                if (!"me.him188.ani.android.activity.MainActivity".equals(name)
                        && !"com.jimi.oxygen.animeko.FullAnimekoActivity".equals(name)
                        && !"com.jimi.liquidglass.AnimePlayerActivity".equals(name)) return false;
                task.startActivity(context, Intent.makeMainActivity(main)
                        .addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP | Intent.FLAG_ACTIVITY_SINGLE_TOP), null);
                return true;
            }
        } catch (RuntimeException removed) {
            // Task enumeration can race task removal. Use normal entry below.
        }
        return false;
    }

    private static boolean deliver(Context context, String raw) {
        File dir = context.getFilesDir();
        File pending = new File(dir, "rig-route.json");
        File temp = new File(dir, "rig-route.tmp");
        try {
            byte[] data = new JSONObject().put("route", raw)
                    .put("timestamp", System.currentTimeMillis() / 1000L)
                    .toString().getBytes(StandardCharsets.UTF_8);
            Files.write(temp.toPath(), data);
            Files.move(temp.toPath(), pending.toPath(), StandardCopyOption.ATOMIC_MOVE,
                    StandardCopyOption.REPLACE_EXISTING);
            if (!returnFromPlayer(context) && !restore(context)) {
                pending.delete();
                return false;
            }
            new Handler(Looper.getMainLooper()).postDelayed(() -> {
                try {
                    if (pending.length() == data.length && Arrays.equals(
                            Files.readAllBytes(pending.toPath()), data)) pending.delete();
                } catch (Exception consumed) { /* The JIMI process already took the route. */ }
            }, 121000L);
            return true;
        } catch (Exception failure) {
            temp.delete();
            pending.delete();
            return false;
        }
    }
}
