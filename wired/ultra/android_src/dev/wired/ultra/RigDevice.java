package dev.wired.ultra;

import android.app.ActivityManager;
import android.app.role.RoleManager;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.pm.PackageManager;
import android.content.pm.ResolveInfo;
import android.hardware.display.DisplayManager;
import android.os.BatteryManager;
import android.os.Build;
import android.os.Environment;
import android.os.PowerManager;
import android.os.StatFs;
import android.os.SystemClock;
import android.provider.Settings;
import android.net.ConnectivityManager;
import android.net.NetworkCapabilities;
import android.content.pm.PackageInfo;
import android.content.pm.PermissionInfo;
import android.view.Display;
import java.util.HashMap;
import java.util.Map;

/** Read-only, permission-free metrics. Absent/unsupported measurements stay absent. */
final class RigDevice {
    private RigDevice() {}

    static Map<String, Object> snapshot(Context context, boolean connected, Object scope) {
        Map<String, Object> data = new HashMap<>();
        data.put("global", connected);
        ResolveInfo home = context.getPackageManager().resolveActivity(
                new Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_HOME), PackageManager.MATCH_DEFAULT_ONLY);
        data.put("home", home != null && home.activityInfo != null &&
                context.getPackageName().equals(home.activityInfo.packageName));
        PowerManager power = context.getSystemService(PowerManager.class);
        if (power != null) {
            data.put("powerSave", power.isPowerSaveMode());
            if (Build.VERSION.SDK_INT >= 29) data.put("thermal", power.getCurrentThermalStatus());
        }
        Intent charge = context.registerReceiver(null, new IntentFilter(Intent.ACTION_BATTERY_CHANGED));
        if (charge != null) {
            int level = charge.getIntExtra(BatteryManager.EXTRA_LEVEL, -1);
            int scale = charge.getIntExtra(BatteryManager.EXTRA_SCALE, 0);
            if (level >= 0 && scale > 0 && level <= scale) data.put("battery", Math.round(level * 100f / scale));
            int status = charge.getIntExtra(BatteryManager.EXTRA_STATUS, BatteryManager.BATTERY_STATUS_UNKNOWN);
            if (status != BatteryManager.BATTERY_STATUS_UNKNOWN) {
                data.put("charging", status == BatteryManager.BATTERY_STATUS_CHARGING ||
                        status == BatteryManager.BATTERY_STATUS_FULL);
            }
            if (charge.hasExtra(BatteryManager.EXTRA_TEMPERATURE)) {
                data.put("temp", charge.getIntExtra(BatteryManager.EXTRA_TEMPERATURE, 0) / 10d);
            }
        }
        if ("home".equals(scope)) return data;
        data.put("writeSettings", Settings.System.canWrite(context));
        data.put("microphone", context.checkSelfPermission(android.Manifest.permission.RECORD_AUDIO)
                == PackageManager.PERMISSION_GRANTED);
        data.put("camera", context.checkSelfPermission(android.Manifest.permission.CAMERA)
                == PackageManager.PERMISSION_GRANTED);
        if (Build.VERSION.SDK_INT >= 29) {
            RoleManager roles = context.getSystemService(RoleManager.class);
            if (roles != null && roles.isRoleAvailable(RoleManager.ROLE_ASSISTANT))
                data.put("assistant", roles.isRoleHeld(RoleManager.ROLE_ASSISTANT));
        }
        // Only report the key binding if the ROM exposes both settings.
        // HOME or assistant role alone cannot tell which gesture is assigned.
        try {
            if (Settings.Global.getInt(context.getContentResolver(), "power_button_long_press", -1) == 5) {
                int delay = Settings.Global.getInt(context.getContentResolver(),
                        "power_button_long_press_duration_ms", 0);
                if (delay > 0) data.put("assistPowerMs", delay);
            }
        } catch (SecurityException ignored) { /* Not readable on all Android versions. */ }
        data.put("autoTime", Settings.Global.getInt(context.getContentResolver(), Settings.Global.AUTO_TIME, 0) == 1);
        if ("shade".equals(scope)) return data;
        ConnectivityManager network = context.getSystemService(ConnectivityManager.class);
        if (network != null) {
            NetworkCapabilities nc = network.getNetworkCapabilities(network.getActiveNetwork());
            data.put("online", nc != null && nc.hasCapability(NetworkCapabilities.NET_CAPABILITY_VALIDATED));
        }
        PackageManager pm = context.getPackageManager();
        try {
            PackageInfo own = pm.getPackageInfo(context.getPackageName(), PackageManager.GET_PERMISSIONS);
            int runtime = 0, allowed = 0;
            if (own.requestedPermissions != null) for (String p : own.requestedPermissions) {
                try {
                    PermissionInfo info = pm.getPermissionInfo(p, 0);
                    if ((info.protectionLevel & PermissionInfo.PROTECTION_MASK_BASE) != PermissionInfo.PROTECTION_DANGEROUS) continue;
                    runtime++;
                    if (context.checkSelfPermission(p) == PackageManager.PERMISSION_GRANTED) allowed++;
                } catch (PackageManager.NameNotFoundException ignored) {}
            }
            data.put("permissions", "运行时权限已授予 " + allowed + " / " + runtime + " 项");
        } catch (PackageManager.NameNotFoundException ignored) {}
        data.put("model", Build.MODEL);
        data.put("android", Build.VERSION.RELEASE);
        data.put("api", Build.VERSION.SDK_INT);
        data.put("cores", Runtime.getRuntime().availableProcessors());
        data.put("uptime", SystemClock.elapsedRealtime() / 1000L);
        ActivityManager manager = context.getSystemService(ActivityManager.class);
        if (manager != null) {
            ActivityManager.MemoryInfo ram = new ActivityManager.MemoryInfo();
            manager.getMemoryInfo(ram);
            data.put("ramFree", ram.availMem);
            data.put("ramTotal", ram.totalMem);
        }
        StatFs storage = new StatFs(Environment.getDataDirectory().getAbsolutePath());
        data.put("storageFree", storage.getAvailableBytes());
        data.put("storageTotal", storage.getTotalBytes());
        DisplayManager displays = context.getSystemService(DisplayManager.class);
        Display screen = displays != null ? displays.getDisplay(Display.DEFAULT_DISPLAY) : null;
        if (screen != null) {
            Display.Mode mode = screen.getMode();
            data.put("width", mode.getPhysicalWidth());
            data.put("height", mode.getPhysicalHeight());
            data.put("hz", (double) mode.getRefreshRate());
        }
        return data;
    }
}
