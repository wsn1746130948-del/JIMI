package com.jimi.updatenative;

import android.app.Activity;
import android.content.Context;
import android.content.SharedPreferences;
import android.content.pm.ApplicationInfo;
import android.content.pm.PackageManager;
import android.content.pm.PermissionInfo;
import android.provider.Settings;

import java.util.Collections;

import io.flutter.plugin.common.MethodChannel;
import io.flutter.plugin.common.PluginRegistry;

/** Some Android distributions protect launcher queries with a system-supplied runtime permission. */
final class InstalledAppAccess implements PluginRegistry.RequestPermissionsResultListener {
    static final String PERMISSION = "com.android.permission.GET_INSTALLED_APPS";
    private static final String OEM_GATE = "oem_installed_apps_runtime_permission_enable";
    private static final String ACCESS_PREFS = "jimi_android_permission_results";
    private static final String LIST_BLOCKED = "installed_apps_blocked";
    // A late result from before a rotation must never finish a newer consent prompt.
    private static int nextRequest;
    private int pendingCode = -1;
    private MethodChannel.Result pending;
    private Activity requestingActivity;

    static String status(Context context) {
        if (context == null) return "unavailable";
        PackageManager packages = context.getPackageManager();
        try {
            PermissionInfo permission;
            try {
                permission = packages.getPermissionInfo(PERMISSION, 0);
            } catch (PackageManager.NameNotFoundException stockAndroid) {
                return "not_required";
            }
            ApplicationInfo owner = packages.getApplicationInfo(permission.packageName, 0);
            if ((owner.flags & (ApplicationInfo.FLAG_SYSTEM | ApplicationInfo.FLAG_UPDATED_SYSTEM_APP)) == 0
                    || (permission.protectionLevel & PermissionInfo.PROTECTION_MASK_BASE) != PermissionInfo.PROTECTION_DANGEROUS
                    || !runtimeGateEnabled(context)) {
                return "not_required";
            }
            boolean granted = context.checkSelfPermission(PERMISSION) == PackageManager.PERMISSION_GRANTED;
            SharedPreferences history = context.getSharedPreferences(ACCESS_PREFS, Context.MODE_PRIVATE);
            if (history.getBoolean(LIST_BLOCKED, false)) {
                if (!granted && !(context instanceof Activity
                        && ((Activity) context).shouldShowRequestPermissionRationale(PERMISSION))) return "blocked";
                history.edit().remove(LIST_BLOCKED).apply();
            }
            return granted ? "granted" : "denied";
        } catch (PackageManager.NameNotFoundException | RuntimeException inaccessible) {
            return "unavailable";
        }
    }

    private static boolean runtimeGateEnabled(Context context) {
        try {
            return Settings.Secure.getInt(context.getContentResolver(), OEM_GATE, -1) != 0;
        } catch (SecurityException privateSetting) {
            // The ROM can hide this optional setting and still expose a real dangerous permission.
            return true;
        }
    }

    static boolean canRead(Context context) {
        String access = status(context);
        return "granted".equals(access) || "not_required".equals(access);
    }

    void request(Activity activity, MethodChannel.Result result) {
        String state = status(activity);
        if (pending != null || activity == null || activity.isFinishing() || activity.isDestroyed()) {
            result.success(Collections.singletonMap("status", "unavailable"));
        } else if (!"denied".equals(state)) {
            result.success(Collections.singletonMap("status", state));
        } else {
            pending = result;
            requestingActivity = activity;
            pendingCode = 0x6000 | (nextRequest++ & 0x0fff);
            try {
                activity.requestPermissions(new String[]{PERMISSION}, pendingCode);
            } catch (RuntimeException unavailable) {
                finish("unavailable");
            }
        }
    }

    @Override public boolean onRequestPermissionsResult(int requestCode, String[] permissions, int[] results) {
        if (pending == null || requestCode != pendingCode) return false;
        Activity host = requestingActivity;
        if (host == null || permissions.length != 1 || results.length != 1 || !PERMISSION.equals(permissions[0])) {
            finish("unavailable");
            return true;
        }
        String state = status(host);
        // Before a first request Android also returns false for rationale. Persist only a real denial callback.
        if ("denied".equals(state) && results[0] == PackageManager.PERMISSION_DENIED
                && !host.shouldShowRequestPermissionRationale(PERMISSION)) {
            host.getSharedPreferences(ACCESS_PREFS, Context.MODE_PRIVATE).edit().putBoolean(LIST_BLOCKED, true).apply();
            state = "blocked";
        }
        finish(state);
        return true;
    }

    void detach() { finish("unavailable"); }

    private void finish(String state) {
        MethodChannel.Result result = pending;
        pending = null;
        pendingCode = -1;
        requestingActivity = null;
        if (result != null) result.success(Collections.singletonMap("status", state));
    }
}
