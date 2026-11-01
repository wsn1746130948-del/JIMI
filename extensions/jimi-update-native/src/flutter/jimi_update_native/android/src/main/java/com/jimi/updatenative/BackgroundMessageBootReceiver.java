package com.jimi.updatenative;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;

/** Restore only the user's enabled receiver, subject to Android/OEM policy. */
public final class BackgroundMessageBootReceiver extends BroadcastReceiver {
    @Override public void onReceive(Context context, Intent intent) {
        String action = intent.getAction();
        if (Intent.ACTION_BOOT_COMPLETED.equals(action) || Intent.ACTION_MY_PACKAGE_REPLACED.equals(action))
            BackgroundMessages.start(context);
    }
}
