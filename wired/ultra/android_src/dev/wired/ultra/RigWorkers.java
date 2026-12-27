package dev.wired.ultra;

import android.os.Process;

import java.util.concurrent.LinkedBlockingQueue;
import java.util.concurrent.ScheduledThreadPoolExecutor;
import java.util.concurrent.ThreadFactory;
import java.util.concurrent.ThreadPoolExecutor;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;

/** CPU-heavy image work only. Keep the launcher, voice and control queues independent. */
final class RigWorkers {
    private RigWorkers() {}

    private static final int IDLE_SECONDS = 15;

    private static ThreadFactory background(String prefix) {
        AtomicInteger number = new AtomicInteger();
        return task -> new Thread(() -> {
            // This overload changes the calling Linux thread. Never run it on
            // the Activity thread that submits the first piece of work.
            try {
                Process.setThreadPriority(Process.THREAD_PRIORITY_BACKGROUND);
            } catch (SecurityException | IllegalArgumentException denied) {
                // A restricted ROM can refuse a priority change. Still serve the request.
            }
            task.run();
        }, prefix + "-" + number.incrementAndGet());
    }

    static ThreadPoolExecutor icons() {
        ThreadPoolExecutor pool = new ThreadPoolExecutor(2, 2, IDLE_SECONDS, TimeUnit.SECONDS,
                new LinkedBlockingQueue<>(), background("RigIcon"));
        pool.allowCoreThreadTimeOut(true);
        return pool;
    }

    static ScheduledThreadPoolExecutor avatars() {
        // Preserve serialization across Activity recreation and retire the
        // worker once idle. Every avatar request expires within 12 seconds.
        ScheduledThreadPoolExecutor pool = new ScheduledThreadPoolExecutor(1, background("RigAvatar"));
        pool.setKeepAliveTime(IDLE_SECONDS, TimeUnit.SECONDS);
        pool.allowCoreThreadTimeOut(true);
        return pool;
    }
}
