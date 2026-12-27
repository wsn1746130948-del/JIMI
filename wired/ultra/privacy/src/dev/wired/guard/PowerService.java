package dev.wired.guard;

import android.app.KeyguardManager;
import android.app.Service;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.os.Message;
import android.os.Messenger;
import android.os.PowerManager;
import android.os.RemoteException;
import android.provider.Settings;

import java.io.BufferedReader;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.BlockingQueue;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.LinkedBlockingQueue;
import java.util.concurrent.TimeUnit;

/** A signature-bound lease, with no network, boot receiver or general purpose command RPC. */
public final class PowerService extends Service {
    private static final String HOME = "dev.wired.jimirig";
    private static final String[] LEVELS = {"normal", "ultra", "save", "performance", "boost"};
    private static final ExecutorService serial = Executors.newSingleThreadExecutor();
    private static final String ARMED_BOOT = "armed_boot";
    private final Messenger endpoint = new Messenger(new Handler(Looper.getMainLooper(), this::command));
    private volatile Lease active;

    @Override public IBinder onBind(Intent intent) { return endpoint.getBinder(); }

    @Override public boolean onUnbind(Intent intent) {
        cancel();
        return false;
    }

    @Override public void onDestroy() {
        cancel();
        super.onDestroy();
    }

    private void cancel() {
        Lease old = active;
        active = null;
        if (old != null) old.stop();
    }

    private boolean command(Message message) {
        PackageManager pm = getPackageManager();
        if (message.replyTo == null || message.what < 0 || message.what >= LEVELS.length ||
                message.sendingUid < 10000 || message.sendingUid > 19999 ||
                !HOME.equals(pm.getNameForUid(message.sendingUid)) ||
                pm.checkSignatures(getPackageName(), HOME) != PackageManager.SIGNATURE_MATCH) return true;
        cancel();
        Lease next = new Lease(message.what, message.arg1, message.replyTo);
        active = next;
        serial.execute(next);
        return true;
    }

    private boolean unlocked() {
        return getSystemService(PowerManager.class).isInteractive() &&
                !getSystemService(KeyguardManager.class).isKeyguardLocked();
    }

    private final class Lease implements Runnable {
        final int id, generation;
        final Messenger receiver;
        final BlockingQueue<String> events = new LinkedBlockingQueue<>();
        Process process;
        OutputStream input;
        boolean started, terminal;
        volatile boolean cancelled;

        Lease(int id, int generation, Messenger receiver) {
            this.id = id;
            this.generation = generation;
            this.receiver = receiver;
        }

        void reply(int state) {
            if (active != this) return;
            try { receiver.send(Message.obtain(null, state, generation, 0)); }
            catch (RemoteException gone) { stop(); }
        }

        void stop() {
            cancelled = true;
            events.offer("CANCEL");
        }

        private boolean hot() {
            return id >= 3 && getSystemService(PowerManager.class).getCurrentThermalStatus()
                    >= PowerManager.THERMAL_STATUS_MODERATE;
        }

        private void write(String word) throws IOException {
            input.write((word + "\n").getBytes(StandardCharsets.US_ASCII));
            input.flush();
        }

        // A stalled prompt (or a child retaining its stdout pipe) must never block
        // cancellation or the next request on the serial worker.
        private void readEvents() {
            try (BufferedReader lines = new BufferedReader(new InputStreamReader(
                    process.getInputStream(), StandardCharsets.UTF_8))) {
                String line;
                while ((line = lines.readLine()) != null) {
                    switch (line) {
                        case "PREPARED": case "CLEAN": case "READY": case "HOT": case "LOW":
                        case "ERROR": case "STOPPED": case "RESTORE_ERROR":
                            events.offer(line);
                    }
                }
            } catch (IOException closed) {
                // An EOF without a terminal message after go is an unverified restoration.
            } finally {
                events.offer("EOF");
            }
        }

        private int monitor() throws IOException, InterruptedException {
            started = true;
            write("go");
            boolean ready = false, stopping = false;
            int stopResult = 4;
            while (true) {
                // Bound only setup and teardown. A healthy lease has no duration limit.
                int wait = stopping ? 10 : !ready ? 5 : id >= 3 ? 1 : 4;
                String event = events.poll(wait, TimeUnit.SECONDS);
                if ("EOF".equals(event) || "RESTORE_ERROR".equals(event)) return 5;
                if ("HOT".equals(event) || "LOW".equals(event) ||
                        "STOPPED".equals(event) || "ERROR".equals(event)) {
                    // mix2.sh emits these only before writing or after its restore function.
                    terminal = true;
                    if ("HOT".equals(event)) return 2;
                    if ("LOW".equals(event)) return 3;
                    return "STOPPED".equals(event) ? stopResult : 0;
                }
                if (stopping) {
                    if (event == null) return 5;
                    continue;
                }
                if (cancelled || active != this || (id >= 3 && !unlocked())) {
                    stopping = true;
                } else if (hot()) {
                    stopping = true;
                    stopResult = 2;
                } else if ("READY".equals(event) && !ready) {
                    ready = true;
                    reply(1);
                    continue;
                } else if (!ready || event != null) {
                    stopping = true;
                    stopResult = 0;
                }
                try {
                    write(stopping ? "stop" : "live");
                } catch (IOException closed) {
                    // A concurrent thermal exit can close stdin before its final status arrives.
                    stopping = true;
                }
            }
        }

        @Override public void run() {
            int result = 0;
            SharedPreferences journal = null;
            boolean marked = false;
            boolean unresolved = false;
            try {
                if (active != this || cancelled) return;
                journal = getSharedPreferences("kernel_lease", MODE_PRIVATE);
                int boot = Settings.Global.getInt(getContentResolver(), Settings.Global.BOOT_COUNT, -1);
                // This worker serializes leases. A marker here means the previous
                // owner died or could not verify rollback on this same boot.
                if (boot < 0) { result = 5; return; }
                unresolved = journal.getInt(ARMED_BOOT, -1) == boot;
                if (id == 0 && !unresolved) { result = 4; return; }
                if (!unlocked()) return;
                if (hot()) { result = 2; return; }
                String script;
                try (InputStream asset = getAssets().open("mix2.sh")) {
                    ByteArrayOutputStream out = new ByteArrayOutputStream();
                    byte[] chunk = new byte[4096];
                    int count;
                    while ((count = asset.read(chunk)) > 0) out.write(chunk, 0, count);
                    script = out.toString("UTF-8").replace("\r", "");
                }
                // No user input or intent extras ever become command text. Wait for the
                // authorisation round trip BEFORE allowing a single write to a node.
                if (active != this || cancelled) return;
                process = new ProcessBuilder("su", "-c", "echo PREPARED\nmode=" + LEVELS[id] +
                        "\n" + script).redirectErrorStream(true).start();
                input = process.getOutputStream();
                Thread reader = new Thread(this::readEvents, "JimiGuard-lease");
                reader.setDaemon(true);
                reader.start();
                if (!"PREPARED".equals(events.poll(22, TimeUnit.SECONDS))
                        || active != this || cancelled || !unlocked()) return;
                if (unresolved) {
                    write("verify");
                    if (!"CLEAN".equals(events.poll(5, TimeUnit.SECONDS))
                            || !journal.edit().remove(ARMED_BOOT).commit()) return;
                    unresolved = false;
                    if (id == 0) { write("stop"); result = 4; return; }
                    if (active != this || cancelled || !unlocked()) return;
                }
                marked = journal.edit().putInt(ARMED_BOOT, boot).commit();
                if (!marked) { result = 5; return; }
                if (hot()) { result = 2; return; }
                if (!unlocked() || active != this || cancelled) return;
                result = monitor();
            } catch (InterruptedException interrupted) {
                Thread.currentThread().interrupt();
            } catch (IOException | RuntimeException unavailable) {
                result = 0;
            } finally {
                if (input != null) try { input.close(); } catch (IOException ignored) {}
                if (process != null) {
                    // Never kill the supervising shell after go. Closing stdin lets it restore.
                    if (!started) {
                        if (process.isAlive()) process.destroyForcibly();
                    } else {
                        try { if (!process.waitFor(3, TimeUnit.SECONDS)) terminal = false; }
                        catch (InterruptedException ignored) {
                            terminal = false;
                            Thread.currentThread().interrupt();
                        }
                    }
                }
                if (unresolved || (started && !terminal)) result = 5;
                else if (marked && !journal.edit().remove(ARMED_BOOT).commit()) result = 5;
                reply(result);
            }
        }
    }
}
