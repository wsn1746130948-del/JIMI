package dev.wired.ultra;

import android.app.Activity;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.ServiceConnection;
import android.content.pm.PackageManager;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.os.Message;
import android.os.Messenger;
import android.os.RemoteException;

/** One application-scoped connection, even when HOME and ASSIST have separate engines.
 * Only the two reduced UI profiles survive process death. Kernel leases never auto-start. */
final class RigModes implements ServiceConnection {
    private static final String GUARD = "dev.wired.guard";
    private static final String[] LEVELS = {"normal", "ultra", "save", "performance", "boost"};
    private static final Handler main = new Handler(Looper.getMainLooper());
    private static RigModes link;
    private static Activity owner;
    private static Runnable notify;
    private static String mode;
    static String status = "idle";
    private final Context app;
    private final Messenger callbacks = new Messenger(new Handler(Looper.getMainLooper(), this::receive));
    private Messenger service;
    private int generation, requested;
    private boolean needsCheck = "restore".equals(status);
    private final Runnable timeout = this::disconnected;

    private RigModes(Context context) { app = context.getApplicationContext(); }

    static boolean trusted(Context context) {
        int uid = android.os.Process.myUid();
        return uid >= 10000 && uid <= 19999
                && context.getPackageManager().checkSignatures(context.getPackageName(), GUARD)
                == PackageManager.SIGNATURE_MATCH;
    }

    static String current(Context context) {
        if (mode == null) {
            String saved = context.getSharedPreferences("wired.ultra.home", 0).getString("profile", "");
            mode = saving(saved) ? saved : "normal";
            if (saving(mode)) status = "local";
        }
        return mode;
    }

    static void listen(Activity source, Runnable handler) {
        owner = source;
        notify = handler;
    }

    static void detach(Activity source) {
        if (source == owner) { owner = null; notify = null; }
    }

    private static boolean saving(String value) {
        return "save".equals(value) || "ultra".equals(value);
    }

    private static void display(Context context, String name, String state) {
        boolean changed = "ultra".equals(current(context)) != "ultra".equals(name);
        mode = name;
        if (changed) RigGlobalService.profileChanged();
        status = state;
        context.getSharedPreferences("wired.ultra.home", 0).edit()
                .putString("profile", saving(name) ? name : "normal").apply();
        if (notify != null) notify.run();
    }

    static boolean select(Activity source, String name) {
        int index = java.util.Arrays.asList(LEVELS).indexOf(name);
        if (source != owner || index < 0) return false;
        // An acknowledged lease already owns the requested limits. Keep it
        // alive instead of launching su again. Local-only modes can retry.
        if (index > 0 && link != null && link.requested == index
                && name.equals(mode) && "running".equals(status)) return true;
        if (link == null && index == 0 && !"restore".equals(status)) {
            display(source, "normal", "idle");
            return true;
        }
        if (link == null) link = new RigModes(source);
        link.request(index);
        return true;
    }

    private void request(int index) {
        requested = index;
        generation++;
        String target = LEVELS[index];
        display(app, saving(target) ? target : "normal", "pending");
        main.removeCallbacks(timeout);
        main.postDelayed(timeout, 45000);
        if (service != null) {
            send();
        } else if (generation > 1 && index == 0) {
            // Still binding. No mode was sent, so discard the pending connection immediately.
            finish(needsCheck ? "restore" : "idle");
        } else if (generation == 1) {
            try {
                if (trusted(app) && app.bindService(new Intent().setClassName(GUARD,
                        GUARD + ".PowerService"), this, Context.BIND_AUTO_CREATE)) return;
            } catch (SecurityException ignored) {}
            disconnected();
        }
    }

    @Override public void onServiceConnected(ComponentName name, IBinder binder) {
        if (link != this) return;
        service = new Messenger(binder);
        send();
    }

    private void send() {
        Message message = Message.obtain(null, requested, generation, 0);
        message.replyTo = callbacks;
        try {
            service.send(message);
            if (requested > 0) needsCheck = true;
        } catch (RemoteException ignored) { disconnected(); }
    }

    private boolean receive(Message message) {
        if (link != this || message.arg1 != generation ||
                !GUARD.equals(app.getPackageManager().getNameForUid(message.sendingUid))) return true;
        main.removeCallbacks(timeout);
        if (message.what == 1 && requested > 0) {
            display(app, LEVELS[requested], "running");
        } else {
            finish(message.what == 2 ? "hot" : message.what == 3 ? "low" :
                    message.what == 4 ? "idle" : message.what == 5 ? "restore" : "error");
        }
        return true;
    }

    private void disconnected() {
        // No terminal confirmation. Only the guard's read-only normal request can
        // clear this warning after a lost binder, never a local button tap alone.
        finish(needsCheck ? "restore" : "error");
    }

    @Override public void onServiceDisconnected(ComponentName name) { disconnected(); }
    @Override public void onBindingDied(ComponentName name) { disconnected(); }
    @Override public void onNullBinding(ComponentName name) { disconnected(); }

    private void finish(String state) {
        if (link != this) return;
        main.removeCallbacks(timeout);
        link = null;
        try { app.unbindService(this); } catch (IllegalArgumentException ignored) {}
        String target = LEVELS[requested];
        boolean local = saving(target);
        display(app, local ? target : "normal",
                local && !"restore".equals(state) ? "local" : state);
    }
}
