package com.jimi.updatenative;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageInstaller;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;

/** Explicit, non-exported recipient for this application's own session token. */
@SuppressWarnings("deprecation")
public final class InstallStatusReceiver extends BroadcastReceiver {
    @Override public void onReceive(Context context, Intent intent) {
        if (intent == null || !InstallState.ACTION.equals(intent.getAction())) return;
        Context app = context.getApplicationContext();
        int session = intent.getIntExtra(PackageInstaller.EXTRA_SESSION_ID,
                intent.getIntExtra(InstallState.SESSION, -1));
        String token = intent.getStringExtra(InstallState.TOKEN);
        if (!InstallState.matches(app, session, token)) return;
        int status = intent.getIntExtra(PackageInstaller.EXTRA_STATUS,
                PackageInstaller.STATUS_FAILURE);
        String message = intent.getStringExtra(PackageInstaller.EXTRA_STATUS_MESSAGE);
        Intent confirmation;
        if (Build.VERSION.SDK_INT >= 33) {
            confirmation = intent.getParcelableExtra(Intent.EXTRA_INTENT, Intent.class);
        } else {
            confirmation = intent.getParcelableExtra(Intent.EXTRA_INTENT);
        }
        PendingResult pending = goAsync();
        // No receiver, executor, or Activity reference remains after this work.
        new Thread(() -> {
            boolean handedToMain = false;
            try {
                if (status == PackageInstaller.STATUS_PENDING_USER_ACTION) {
                    if (!InstallState.changedIfMatches(app, session, token,
                            "pending_user_action", status,
                            confirmation == null ? "confirmation_intent_missing" : null)) return;
                    if (confirmation != null) {
                        handedToMain = new Handler(Looper.getMainLooper()).post(() -> {
                            try {
                                if (InstallState.matches(app, session, token)) {
                                    confirmation.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
                                    app.startActivity(confirmation);
                                }
                            } catch (RuntimeException error) {
                                // Retain pending state; opening the app can explain/retry.
                                new Thread(() -> {
                                    try {
                                        InstallState.changedIfMatches(app, session, token,
                                                "pending_user_action", status,
                                                "confirmation_launch_failed");
                                    } catch (RuntimeException ignored) {
                                        // The persisted pending status still remains useful.
                                    } finally {
                                        pending.finish();
                                    }
                                }, "jimi-install-status-failure").start();
                                return;
                            }
                            pending.finish();
                        });
                        return;
                    }
                } else {
                    InstallState.changedIfMatches(app, session, token,
                            status == PackageInstaller.STATUS_SUCCESS ? "success" : "failure",
                            status, message);
                }
            } catch (RuntimeException ignored) {
                // Never crash the host while processing an installer callback.
            } finally {
                if (!handedToMain) pending.finish();
            }
        }, "jimi-install-status").start();
    }
}
