package dev.wired.ultra;

import android.app.KeyguardManager;

import java.util.ArrayList;
import java.util.List;

import io.flutter.embedding.android.FlutterActivityLaunchConfigs.BackgroundMode;

/** A system ASSIST invocation opens a blank conversation above the current app.
 * No caller-supplied command, screen context or microphone start is accepted. */
public final class RigAssistActivity extends RigHomeActivity {
    @Override protected BackgroundMode getBackgroundMode() { return BackgroundMode.transparent; }

    @Override public List<String> getDartEntrypointArgs() {
        List<String> args = new ArrayList<>(super.getDartEntrypointArgs());
        args.add(0, "rig-assist-v1");
        return args;
    }

    @Override protected void onResume() {
        super.onResume();
        KeyguardManager keyguard = getSystemService(KeyguardManager.class);
        if (keyguard == null || keyguard.isDeviceLocked() || keyguard.isKeyguardLocked()) finish();
    }

    @Override public boolean popSystemNavigator() {
        finish();
        return true;
    }
}
