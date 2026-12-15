package dev.wired.ultra;

import android.app.Service;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.ServiceConnection;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.os.Message;
import android.os.Messenger;
import android.os.Process;
import android.os.RemoteException;
import android.util.DisplayMetrics;

import java.io.File;

import io.flutter.FlutterInjector;
import io.flutter.embedding.engine.FlutterEngine;
import io.flutter.embedding.engine.dart.DartExecutor;
import io.flutter.embedding.engine.renderer.FlutterRenderer;
import io.flutter.plugin.common.MethodChannel;

/** The app process owns one Flet/Python runtime. HOME only holds a short binding. */
public final class RigClientService extends Service {
    private static final int HELLO = 1;
    private static final long IDLE_MS = 90_000L;
    private static final Handler main = new Handler(Looper.getMainLooper());

    // App process only, serialized by Android's main looper. Never destroy
    // the interpreter on a task switch. Android can reclaim the unbound
    // process normally once neither the client nor HOME is using it.
    private static FlutterEngine runtime;
    private static boolean windowless;

    /** Called by the private build's MainActivity before it attaches its view. */
    public static FlutterEngine forActivity(Context context) {
        FlutterEngine engine = obtain(context.getApplicationContext(), false);
        windowless = false;
        return engine;
    }

    private static FlutterEngine obtain(Context app, boolean background) {
        if (runtime != null) return runtime;
        // Never reuse a successful status published by a dead interpreter.
        // Invalidate before the binder can acknowledge this process. No
        // account, credential, chat database or login preference is touched.
        for (String name : new String[] {"rig-panel-status.json", "rig-ai-status.json"}) {
            File marker = new File(app.getFilesDir(), name);
            if (marker.exists() && !marker.delete() && background) {
                throw new IllegalStateException("Unable to invalidate old client status");
            }
        }
        FlutterEngine engine = new FlutterEngine(app);
        if (background) {
            // Flet needs a valid MediaQuery even when Android hasn't created
            // a FlutterView. The real view supplies fresh metrics on attach.
            DisplayMetrics display = app.getResources().getDisplayMetrics();
            FlutterRenderer.ViewportMetrics viewport = new FlutterRenderer.ViewportMetrics();
            viewport.devicePixelRatio = display.density;
            viewport.width = viewport.minWidth = viewport.maxWidth = display.widthPixels;
            viewport.height = viewport.minHeight = viewport.maxHeight = display.heightPixels;
            engine.getRenderer().setViewportMetrics(viewport);
            windowless = true;
            new MethodChannel(engine.getDartExecutor().getBinaryMessenger(), "dev.wired.ultra/client")
                    .setMethodCallHandler((call, result) -> {
                        if (!"prepared".equals(call.method)) {
                            result.notImplemented();
                            return;
                        }
                        // FlutterActivity owns lifecycle notifications from
                        // its first attachment onwards, even during startup.
                        if (windowless) engine.getLifecycleChannel().appIsPaused();
                        result.success(null);
                    });
            engine.getDartExecutor().executeDartEntrypoint(new DartExecutor.DartEntrypoint(
                    FlutterInjector.instance().flutterLoader().findAppBundlePath(), "rigClient"));
        }
        // In the foreground-first case FlutterActivity starts the normal
        // entrypoint in onStart. It skips this if Dart is already executing.
        runtime = engine;
        return engine;
    }

    private final Messenger endpoint = new Messenger(new Handler(Looper.getMainLooper(), request -> {
        if (request.what == HELLO && request.replyTo != null && request.sendingUid == Process.myUid()) {
            try {
                request.replyTo.send(Message.obtain(null, HELLO, Process.myPid(), 0));
            } catch (RemoteException gone) {
                // HOME was reclaimed while the service was starting.
            }
        }
        return true;
    }));

    @Override public IBinder onBind(Intent intent) {
        try {
            obtain(getApplicationContext(), true);
            return endpoint.getBinder();
        } catch (RuntimeException unavailable) {
            return null;
        }
    }

    // HOME process. No synchronous binder requests or Flutter calls here.
    private static Connection binding;
    private static volatile Peer peer;

    private static final class Peer {
        final IBinder binder;
        final int pid;
        Peer(IBinder binder, int pid) { this.binder = binder; this.pid = pid; }
    }

    public static boolean connected() {
        Peer current = peer;
        return current != null && current.binder.isBinderAlive();
    }

    /** Check alongside the panel state, timestamp and per-login session token. */
    public static boolean matches(int pid) {
        Peer current = peer;
        return current != null && current.pid == pid && current.binder.isBinderAlive();
    }

    public static boolean connect(Context context) {
        Context app = context.getApplicationContext();
        if (binding == null) {
            Connection next = new Connection(app);
            binding = next;
            try {
                if (!app.bindService(new Intent(app, RigClientService.class), next, BIND_AUTO_CREATE)) {
                    next.close();
                    return false;
                }
            } catch (RuntimeException blocked) {
                next.close();
                return false;
            }
        }
        main.removeCallbacks(binding.expire);
        main.postDelayed(binding.expire, IDLE_MS);
        return true;
    }

    public static void release(Context context) {
        if (binding != null) binding.close();
    }

    private static final class Connection implements ServiceConnection {
        final Context app;
        final Runnable expire = this::close;
        IBinder remote;

        Connection(Context app) { this.app = app; }

        @Override public void onServiceConnected(ComponentName name, IBinder service) {
            if (this != binding) return;
            remote = service;
            peer = null;
            Message hello = Message.obtain(null, HELLO);
            hello.replyTo = new Messenger(new Handler(Looper.getMainLooper(), response -> {
                if (this == binding && remote == service && response.what == HELLO
                        && response.sendingUid == Process.myUid() && response.arg1 > 0) {
                    peer = new Peer(service, response.arg1);
                }
                return true;
            }));
            try {
                new Messenger(service).send(hello);
            } catch (RemoteException gone) {
                close();
            }
        }

        @Override public void onServiceDisconnected(ComponentName name) {
            // Android may reconnect this binding. Require a fresh handshake.
            if (this == binding) {
                remote = null;
                peer = null;
            }
        }

        @Override public void onBindingDied(ComponentName name) { close(); }
        @Override public void onNullBinding(ComponentName name) { close(); }

        void close() {
            if (this != binding) return;
            binding = null;
            remote = null;
            peer = null;
            main.removeCallbacks(expire);
            try { app.unbindService(this); }
            catch (IllegalArgumentException alreadyGone) { /* no live binding */ }
        }
    }
}
