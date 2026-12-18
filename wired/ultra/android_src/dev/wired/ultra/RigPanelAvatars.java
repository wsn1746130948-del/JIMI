package dev.wired.ultra;

import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;

import java.io.ByteArrayOutputStream;
import java.io.DataInputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.LinkOption;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.TimeUnit;
import java.util.function.BooleanSupplier;

import io.flutter.plugin.common.MethodChannel;

/** Reads session-local thumbnails. Python owns all authenticated retrieval. */
final class RigPanelAvatars {
    // Never park the chat executor while waiting for images. Polling is
    // scheduled, not blocking, and only a single decode can run at once.
    private static final ScheduledExecutorService IO = RigWorkers.avatars();
    private static final int MAX_BYTES = 5 * 1024 * 1024;
    private static final int SIZE = 96;

    private final Handler main = new Handler(Looper.getMainLooper());
    private final RigPanels panels;
    private final File root;
    private final Map<String, Job> jobs = new HashMap<>(); // main thread

    RigPanelAvatars(RigPanels panels, File filesDir) {
        this.panels = panels;
        root = new File(filesDir, "rig-panel-avatars");
    }

    private static final class Job {
        final String id;
        final BooleanSupplier foreground;
        final long deadline = SystemClock.elapsedRealtime() + 12000;
        final List<MethodChannel.Result> listeners = new ArrayList<>();
        volatile boolean cancelled;
        String session;
        File image, marker;
        boolean created;

        Job(String id, BooleanSupplier foreground) {
            this.id = id;
            this.foreground = foreground;
        }

        void release() {
            if (created) {
                marker.delete();
                created = false;
            }
        }
    }

    void request(Object raw, BooleanSupplier foreground, MethodChannel.Result result) {
        if (!RigPanels.hex(raw) || !foreground.getAsBoolean() || !panels.unlocked()) {
            result.success(null);
            return;
        }
        String id = (String) raw;
        Job pending = jobs.get(id);
        if (pending != null) {
            if (pending.listeners.size() < 16) pending.listeners.add(result);
            else result.success(null);
            return;
        }
        if (jobs.size() >= 48) {
            result.success(null);
            return;
        }
        Job job = new Job(id, foreground);
        job.listeners.add(result);
        jobs.put(id, job);
        IO.execute(() -> poll(job));
    }

    // Cancelled jobs never post a stale image into a newly created Activity.
    void cancel() {
        List<Job> active = new ArrayList<>(jobs.values());
        jobs.clear();
        for (Job job : active) {
            job.cancelled = true;
            IO.execute(job::release);
            for (MethodChannel.Result callback : job.listeners) callback.success(null);
        }
    }

    private static boolean directory(File dir) {
        if (!dir.exists()) dir.mkdir();
        return Files.isDirectory(dir.toPath(), LinkOption.NOFOLLOW_LINKS);
    }

    private void poll(Job job) {
        if (job.cancelled) return;
        try {
            final String current = panels.avatarSession();
            if (current == null || SystemClock.elapsedRealtime() >= job.deadline) {
                finish(job, null);
                return;
            }
            if (job.session == null) {
                job.session = current;
                File directory = new File(root, current);
                if (!directory(root) || !directory(directory)) {
                    finish(job, null);
                    return;
                }
                job.image = new File(directory, job.id + ".img");
                job.marker = new File(directory, job.id + ".want");
                if (!job.image.exists() && !job.cancelled) {
                    job.created = job.marker.createNewFile();
                }
            }
            if (!current.equals(job.session) || job.cancelled) {
                finish(job, null);
                return;
            }
            // The peer atomically replaces .img before removing .want.
            // If the marker disappears between probes, re-open the image.
            if (job.image.exists() || !job.marker.exists()) {
                byte[] png = thumbnail(job);
                if (png != null && !job.cancelled && current.equals(panels.avatarSession())) {
                    finish(job, png);
                } else {
                    finish(job, null);
                }
                return;
            }
            long left = job.deadline - SystemClock.elapsedRealtime();
            if (left <= 0 || job.cancelled) finish(job, null);
            else IO.schedule(() -> poll(job), Math.min(220, left), TimeUnit.MILLISECONDS);
        } catch (Exception unavailable) {
            finish(job, null);
        }
    }

    private void finish(Job job, byte[] png) {
        job.release();
        if (job.cancelled) return;
        main.post(() -> {
            if (jobs.get(job.id) != job) return;
            jobs.remove(job.id);
            boolean valid = !job.cancelled && SystemClock.elapsedRealtime() < job.deadline
                    && job.foreground.getAsBoolean() && panels.unlocked();
            for (MethodChannel.Result callback : job.listeners) callback.success(valid ? png : null);
        });
    }

    private static byte[] thumbnail(Job job) throws IOException {
        File image = job.image;
        if (job.cancelled) return null;
        if (!Files.isRegularFile(image.toPath(), LinkOption.NOFOLLOW_LINKS)) return null;
        long length = image.length();
        if (length < 12 || length > MAX_BYTES) return null;
        byte[] bytes = new byte[(int) length];
        try (DataInputStream input = new DataInputStream(new FileInputStream(image))) {
            input.readFully(bytes);
            if (input.read() != -1) return null;
        }
        if (job.cancelled) return null;
        BitmapFactory.Options options = new BitmapFactory.Options();
        options.inJustDecodeBounds = true;
        BitmapFactory.decodeByteArray(bytes, 0, bytes.length, options);
        int w = options.outWidth;
        int h = options.outHeight;
        if (w <= 0 || h <= 0 || w > 8192 || h > 8192 || (long) w * h > 16777216L) return null;
        String mime = options.outMimeType;
        if (!"image/png".equals(mime) && !"image/jpeg".equals(mime)
                && !"image/webp".equals(mime) && !"image/gif".equals(mime)) return null;
        options.inJustDecodeBounds = false;
        options.inSampleSize = 1;
        while (Math.max(w, h) / options.inSampleSize > 2 * SIZE) options.inSampleSize *= 2;
        // Decode only the first frame. Re-encoding removes original metadata.
        if (job.cancelled) return null;
        Bitmap source = BitmapFactory.decodeByteArray(bytes, 0, bytes.length, options);
        if (source == null) return null;
        Bitmap output = source;
        try {
            if (job.cancelled) return null;
            w = source.getWidth();
            h = source.getHeight();
            int longer = Math.max(w, h);
            if (longer > SIZE) {
                output = Bitmap.createScaledBitmap(source,
                        Math.max(1, w * SIZE / longer), Math.max(1, h * SIZE / longer), true);
            }
            if (job.cancelled) return null;
            ByteArrayOutputStream result = new ByteArrayOutputStream();
            if (!output.compress(Bitmap.CompressFormat.PNG, 100, result)) return null;
            return result.toByteArray();
        } finally {
            if (output != source) output.recycle();
            source.recycle();
        }
    }
}
