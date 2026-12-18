package dev.wired.ultra;

import android.app.Activity;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.pm.ResolveInfo;
import android.os.Bundle;

/** Route an icon tap via Android's HOME resolver to reuse the system home task. */
public final class RigHomeEntry extends Activity {
    // Only a tap on our own system panel can set this in-process ticket.
    // An exported HOME intent must never carry a route or an action payload.
    private static long controlsUntil;

    static boolean controls(Context context) {
        controlsUntil = android.os.SystemClock.elapsedRealtime() + 4000;
        if (open(context)) return true;
        controlsUntil = 0;
        return false;
    }

    static boolean takeControls() {
        boolean open = controlsUntil > android.os.SystemClock.elapsedRealtime();
        controlsUntil = 0;
        return open;
    }

    static boolean open(Context context) {
        Intent home = new Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_HOME)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        ResolveInfo resolved = context.getPackageManager().resolveActivity(
                home, PackageManager.MATCH_DEFAULT_ONLY);
        if (resolved == null || resolved.activityInfo == null
                || !context.getPackageName().equals(resolved.activityInfo.packageName)) {
            home.setClass(context, RigHomeActivity.class);
        }
        try {
            context.startActivity(home);
            return true;
        } catch (android.content.ActivityNotFoundException | SecurityException e) {
            return false;
        }
    }

    @Override protected void onCreate(Bundle state) {
        super.onCreate(state);
        open(this);
        finish();
    }
}
