package com.jimi.liquidglass;

import android.app.Activity;
import android.content.ComponentName;
import android.content.Intent;
import android.content.pm.ActivityInfo;
import android.content.pm.PackageManager;
import android.net.Uri;
import android.os.Build;

/** The optional full build owns this private component. Never resolve a general ani:// intent. */
final class FullAnimeko {
    static final String ENTRY = "com.jimi.oxygen.animeko.FullAnimekoActivity";

    static boolean available(Activity host) {
        if (host == null || host.isFinishing() || host.isDestroyed() || Build.VERSION.SDK_INT < 27) {
            return false;
        }
        String pkg = host.getPackageName();
        try {
            ActivityInfo entry = host.getPackageManager().getActivityInfo(new ComponentName(pkg, ENTRY), 0);
            return !entry.exported && entry.enabled && entry.applicationInfo.enabled
                    && pkg.equals(entry.packageName) && entry.applicationInfo.uid == host.getApplicationInfo().uid
                    && entry.targetActivity != null;
        } catch (PackageManager.NameNotFoundException | SecurityException ignored) {
            return false;
        }
    }

    static boolean open(Activity host, Object id) {
        if (!(id instanceof Integer) || (Integer) id <= 0 || !available(host)) return false;
        Intent intent = new Intent(Intent.ACTION_VIEW, new Uri.Builder().scheme("ani")
                .authority("subjects").appendPath(id.toString()).build());
        intent.setComponent(new ComponentName(host.getPackageName(), ENTRY));
        host.startActivity(intent);
        return true;
    }

    private FullAnimeko() {}
}
