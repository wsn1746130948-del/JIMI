"""Run the real image executors on a JVM. Only Android's nice syscall is mocked."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


@unittest.skipUnless(shutil.which("javac") and shutil.which("java"), "Java toolchain unavailable")
class RigWorkerTests(unittest.TestCase):
    def test_worker_priority_and_lifecycle(self):
        root = Path(__file__).resolve().parents[1]
        source = root / "android_src/dev/wired/ultra/RigWorkers.java"
        scratch = root / "build"
        scratch.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=scratch) as cwd:
            (Path(cwd) / "Process.java").write_text(PROCESS, encoding="utf-8")
            (Path(cwd) / "Check.java").write_text(CHECK, encoding="utf-8")
            subprocess.run(["javac", "-encoding", "UTF-8", "-proc:none", "-d", ".",
                            str(source), "Process.java", "Check.java"],
                           cwd=cwd, check=True, timeout=30)
            subprocess.run(["java", "-ea", "-cp", ".", "dev.wired.ultra.Check"],
                           cwd=cwd, check=True, timeout=15)


PROCESS = r"""
package android.os;

public class Process {
    public static final int THREAD_PRIORITY_BACKGROUND = 10;
    public static final ThreadLocal<Integer> priority = new ThreadLocal<>();
    public static volatile boolean denied;
    public static void setThreadPriority(int value) {
        if (denied) throw new SecurityException();
        priority.set(value);
    }
}
"""


CHECK = r"""
package dev.wired.ultra;

import android.os.Process;
import java.util.concurrent.*;
import static java.util.concurrent.TimeUnit.*;

class Check {
    static Thread worker(String prefix) {
        assert Process.priority.get() == Process.THREAD_PRIORITY_BACKGROUND;
        Thread t = Thread.currentThread();
        assert t.getName().matches(prefix + "-[0-9]+");
        return t;
    }

    public static void main(String[] args) throws Exception {
        ThreadPoolExecutor icons = RigWorkers.icons();
        ScheduledThreadPoolExecutor avatars = RigWorkers.avatars();
        try {
            for (ThreadPoolExecutor pool : new ThreadPoolExecutor[]{icons, avatars}) {
                assert pool.getPoolSize() == 0;
                assert pool.allowsCoreThreadTimeOut();
                assert pool.getKeepAliveTime(SECONDS) > 12;
                pool.setKeepAliveTime(150, MILLISECONDS); // speed up idle expiry
            }
            assert icons.getMaximumPoolSize() == 2;
            assert avatars.getCorePoolSize() == 1;
            CyclicBarrier both = new CyclicBarrier(2);
            Callable<Thread> paint = () -> {
                both.await(3, SECONDS);
                return worker("RigIcon");
            };
            Future<Thread> first = icons.submit(paint);
            Future<Thread> second = icons.submit(paint);
            Thread a = first.get(4, SECONDS), b = second.get(4, SECONDS);
            assert a != b && !a.getName().equals(b.getName());
            Thread c = avatars.submit(() -> worker("RigAvatar")).get(2, SECONDS);
            assert avatars.schedule(() -> worker("RigAvatar"), 20, MILLISECONDS).get(2, SECONDS) == c;
            for (Thread t : new Thread[]{a, b, c}) {
                t.join(2500);
                assert !t.isAlive() : "idle worker outlived its timeout";
            }
            assert avatars.schedule(() -> worker("RigAvatar"), 10, MILLISECONDS).get(2, SECONDS) != c;
            Process.denied = true;
            assert icons.submit(() -> Process.priority.get() == null).get(2, SECONDS);
            assert Process.priority.get() == null : "changed the submitting thread";
        } finally {
            icons.shutdownNow();
            avatars.shutdownNow();
            assert icons.awaitTermination(2, SECONDS) && avatars.awaitTermination(2, SECONDS);
        }
    }
}
"""


if __name__ == "__main__":
    unittest.main()
