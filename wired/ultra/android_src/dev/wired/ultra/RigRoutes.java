package dev.wired.ultra;

import android.app.ActivityManager;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageInfo;
import android.content.pm.PackageManager;
import android.graphics.Rect;
import android.os.Bundle;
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

    /** Ephemeral display geometry from this window, never persisted with a route. */
    static final class Origin {
        private final Rect screen;
        private final Bundle options;

        Origin(Rect screen, Bundle options) {
            this.screen = screen;
            this.options = options;
        }

        static Bundle apply(Intent intent, Origin origin) {
            if (origin == null) return null;
            intent.setSourceBounds(origin.screen);
            if (origin.options == null) intent.addFlags(Intent.FLAG_ACTIVITY_NO_ANIMATION);
            return origin.options;
        }
    }

    private static boolean left(Object value) {
        return "life".equals(value) || "video".equals(value) || "anime".equals(value);
    }

    private static boolean validGuide(Object value) {
        if (!(value instanceof String)) return false;
        String page = (String) value;
        return "off".equals(page) || (page.length() == 1
                && page.charAt(0) >= '0' && page.charAt(0) <= '9');
    }

    private static String guide(Context context, SharedPreferences store, Map<String, ?> current) {
        if (!current.isEmpty()) {
            Object page = current.get("guide");
            return validGuide(page) ? (String) page : "off";
        }
        // An upgrade can have no saved preferences. Decide once, before
        // a shortcut or the assistant has a chance to change any settings.
        try {
            PackageInfo app = context.getPackageManager().getPackageInfo(context.getPackageName(), 0);
            String page = app.firstInstallTime > 0 && app.firstInstallTime == app.lastUpdateTime
                    ? "0" : "off";
            store.edit().putString("guide", page).apply();
            return page;
        } catch (PackageManager.NameNotFoundException | RuntimeException unavailable) {
            return "off";
        }
    }

    static Map<String, String> preferences(Context context, SharedPreferences store) {
        Map<String, ?> current = store.getAll();
        Map<String, String> result = new HashMap<>();
        Object page = current.get("left");
        result.put("left", left(page) ? (String) page : "life");
        result.put("character", "anime".equals(current.get("character")) ? "anime" : "fox");
        result.put("controlCenter", "jimi".equals(current.get("controlCenter")) ? "jimi" : "android");
        result.put("guide", guide(context, store, current));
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
        } else if ("guide".equals(key)) {
            if (!validGuide(value)) return false;
        } else return false;
        store.edit().putString((String) key, (String) value).apply();
        return true;
    }

    // Public icon aliases only get this fixed destination. The launcher's
    // private MethodChannel is the sole source of shortcut destinations.
    static boolean ordinary(Context context) {
        return ordinary(context, null);
    }

    static boolean ordinary(Context context, Origin origin) {
        return deliver(context, "jimi", origin);
    }

    static boolean open(Context context, Object raw) {
        if (!(raw instanceof String) || (!left(raw) && !"chat".equals(raw))) return false;
        return deliver(context, (String) raw, null);
    }

    /** The original private launcher owns cold starts and task reuse. */
    static boolean restore(Context context) {
        return restore(context, null);
    }

    static boolean restore(Context context, Origin origin) {
        try {
            Intent launch = new Intent(Intent.ACTION_MAIN)
                    .setClassName(context, "com.jimi.updatenative.LauncherEntryActivity")
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            if (origin == null) context.startActivity(launch);
            else context.startActivity(launch, Origin.apply(launch, origin));
            return true;
        } catch (RuntimeException unavailable) {
            return false;
        }
    }

    // moveToFront alone can leave an old player above Flutter indefinitely.
    // Only an explicit icon/shortcut launch may peel off that known overlay,
    // never a permission dialog, deep link, player return, or normal resume.
    @SuppressWarnings("deprecation")
    private static boolean returnFromPlayer(Context context, Origin origin) {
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
                Intent launch = Intent.makeMainActivity(main)
                        .addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP | Intent.FLAG_ACTIVITY_SINGLE_TOP);
                task.startActivity(context, launch, Origin.apply(launch, origin));
                return true;
            }
        } catch (RuntimeException removed) {
            // Task enumeration can race task removal. Use normal entry below.
        }
        return false;
    }

    private static boolean deliver(Context context, String raw, Origin origin) {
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
            if (!returnFromPlayer(context, origin) && !restore(context, origin)) {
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
