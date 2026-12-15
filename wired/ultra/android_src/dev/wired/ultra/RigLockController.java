package dev.wired.ultra;

import android.app.Activity;
import android.app.KeyguardManager;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.content.pm.ResolveInfo;
import android.media.AudioManager;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;

import java.lang.ref.WeakReference;

/** Optional presentation above Android's keyguard. Lifetime is bounded by :rig_home. */
final class RigLockController extends BroadcastReceiver {
    private static final String PREF = "customLock";
    static final String PREVIEW = "preview";
    private static RigLockController watcher;
    private static WeakReference<RigLockActivity> current = new WeakReference<>(null);
    private final Handler main = new Handler(Looper.getMainLooper());
    private final Context app;
    private boolean pending;
    private final Runnable check = this::showIfLocked;

    private RigLockController(Context app) { this.app = app; }

    private static SharedPreferences preferences(Context context) {
        return context.getSharedPreferences("wired.ultra.home", Context.MODE_PRIVATE);
    }

    static boolean enabled(Context context) {
        return preferences(context).getBoolean(PREF, false);
    }

    static boolean setEnabled(Context context, boolean value) {
        preferences(context).edit().putBoolean(PREF, value).apply();
        watch(context);
        return value == (watcher != null);
    }

    static void watch(Context context) {
        Context app = context.getApplicationContext();
        if (!enabled(app)) {
            if (watcher != null) {
                watcher.cancel();
                app.unregisterReceiver(watcher);
                watcher = null;
            }
            return;
        }
        if (watcher != null) return;
        RigLockController next = new RigLockController(app);
        IntentFilter filter = new IntentFilter(Intent.ACTION_SCREEN_OFF);
        filter.addAction(Intent.ACTION_SCREEN_ON);
        filter.addAction(Intent.ACTION_USER_PRESENT);
        try {
            if (Build.VERSION.SDK_INT >= 33) {
                app.registerReceiver(next, filter, Context.RECEIVER_NOT_EXPORTED);
            } else app.registerReceiver(next, filter);
            watcher = next;
        } catch (SecurityException restricted) {
            preferences(app).edit().putBoolean(PREF, false).apply();
        }
    }

    static void preview(Activity activity) {
        activity.startActivity(new Intent(activity, RigLockActivity.class)
                .putExtra(PREVIEW, true).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
    }

    static void attach(RigLockActivity screen) { current = new WeakReference<>(screen); }

    static boolean canShow(Context context) {
        KeyguardManager keyguard = context.getSystemService(KeyguardManager.class);
        if (keyguard == null || !keyguard.isKeyguardLocked() || !enabled(context)) return false;
        AudioManager audio = context.getSystemService(AudioManager.class);
        if (audio != null && audio.getMode() != AudioManager.MODE_NORMAL) return false;
        ResolveInfo home = context.getPackageManager().resolveActivity(
                new Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_HOME),
                PackageManager.MATCH_DEFAULT_ONLY);
        return home != null && home.activityInfo != null
                && context.getPackageName().equals(home.activityInfo.packageName);
    }

    @Override public void onReceive(Context context, Intent intent) {
        main.removeCallbacks(check);
        String action = intent.getAction();
        if (Intent.ACTION_SCREEN_OFF.equals(action)) {
            pending = true;
            // Keyguard can lag behind SCREEN_OFF, especially with delayed locking.
            main.postDelayed(check, 350);
        } else if (Intent.ACTION_SCREEN_ON.equals(action)) {
            if (pending) showIfLocked();
            pending = false;
        } else if (Intent.ACTION_USER_PRESENT.equals(action)) cancel();
    }

    private void cancel() {
        pending = false;
        main.removeCallbacks(check);
        RigLockActivity screen = current.get();
        if (screen != null && !screen.isFinishing() && !screen.isDestroyed()) screen.finish();
    }

    private void showIfLocked() {
        if (!pending || !canShow(app)) return;
        pending = false;
        RigLockActivity screen = current.get();
        if (screen != null && !screen.isFinishing() && !screen.isDestroyed()) return;
        try {
            app.startActivity(new Intent(app, RigLockActivity.class)
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_NO_ANIMATION));
        } catch (RuntimeException restricted) {
            // A ROM may disallow background starts. Leave Android's own lock screen up.
        }
    }
}
