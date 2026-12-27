package dev.wired.ultra;

import android.Manifest;
import android.app.KeyguardManager;
import android.app.role.RoleManager;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.view.WindowManager;

import java.util.ArrayList;
import java.util.List;

import io.flutter.embedding.android.FlutterActivityLaunchConfigs.BackgroundMode;
import io.flutter.plugin.common.MethodChannel;

/** The manifest restricts this entry to privileged system callers.
 * Never accept supplied commands, screen context or microphone extras. */
public final class RigAssistActivity extends RigHomeActivity {
    private final Handler main = new Handler(Looper.getMainLooper());
    private boolean resumed;
    private long invocation = -1;
    private MethodChannel.Result waiting;
    private final Runnable expire = () -> finishRequest(false);

    private static long powerPress(Intent intent) {
        // LineageOS 20 AssistUtils.INVOCATION_TYPE_POWER_BUTTON_LONG_PRESS.
        // The manifest permission controls access. Extras only select the UX.
        if (intent == null || !Intent.ACTION_ASSIST.equals(intent.getAction())
                || (intent.getFlags() & Intent.FLAG_ACTIVITY_LAUNCHED_FROM_HISTORY) != 0
                || intent.getIntExtra("invocation_type", 0) != 6) return -1;
        return intent.getLongExtra("invocation_time_ms", -1);
    }

    private boolean fresh() {
        long age = SystemClock.elapsedRealtime() - invocation;
        return invocation >= 0 && age >= 0 && age <= 4000;
    }

    @Override protected void onCreate(Bundle state) {
        // Read before the parent replaces the incoming intent with a clean one.
        if (state == null) invocation = powerPress(getIntent());
        super.onCreate(state);
        // Dim the whole underlying task, including the area outside the compact
        // screen picker. A Flutter barrier would end at its square window bounds.
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_DIM_BEHIND);
        getWindow().setDimAmount(.40f);
    }

    @Override protected void onNewIntent(Intent intent) {
        finishRequest(false);
        invocation = powerPress(intent);
        super.onNewIntent(intent);
    }

    private boolean unlocked() {
        KeyguardManager guard = getSystemService(KeyguardManager.class);
        return guard != null && !guard.isDeviceLocked() && !guard.isKeyguardLocked();
    }

    // Flutter's first sheet frame and Android's window focus can arrive in
    // either order. Grant one start per new invocation, never on mere resume.
    void consumeAssist(MethodChannel.Result result) {
        if (!fresh() || waiting != null || isFinishing() || isDestroyed()) {
            result.success(false);
            return;
        }
        waiting = result;
        main.postDelayed(expire, 1800);
        checkFocus();
    }

    private void checkFocus() {
        if (waiting != null && resumed && hasWindowFocus()) {
            boolean allowed = false;
            if (Build.VERSION.SDK_INT >= 29 && fresh() && unlocked()
                    && !isFinishing() && !isDestroyed()
                    && checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED) {
                RoleManager roles = getSystemService(RoleManager.class);
                allowed = roles != null && roles.isRoleAvailable(RoleManager.ROLE_ASSISTANT)
                        && roles.isRoleHeld(RoleManager.ROLE_ASSISTANT);
            }
            finishRequest(allowed);
        }
    }

    private void finishRequest(boolean allow) {
        invocation = -1;
        main.removeCallbacks(expire);
        MethodChannel.Result result = waiting;
        waiting = null;
        if (result != null) result.success(allow);
    }

    @Override protected BackgroundMode getBackgroundMode() { return BackgroundMode.transparent; }

    @Override public List<String> getDartEntrypointArgs() {
        List<String> args = new ArrayList<>(super.getDartEntrypointArgs());
        args.add(0, "rig-assist-v1");
        return args;
    }

    @Override protected void onResume() {
        super.onResume();
        if (!unlocked()) {
            finishRequest(false);
            finish();
            return;
        }
        resumed = true;
        checkFocus();
    }

    @Override public void onWindowFocusChanged(boolean focus) {
        super.onWindowFocusChanged(focus);
        if (focus) checkFocus();
    }

    @Override protected void onPause() {
        resumed = false;
        finishRequest(false);
        super.onPause();
    }

    @Override protected void onDestroy() {
        finishRequest(false);
        super.onDestroy();
    }

    @Override public boolean popSystemNavigator() {
        finish();
        return true;
    }
}
