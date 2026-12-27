// 测试阅读说明：本文件覆盖“Launcher Entry Route”的回归场景。
// 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

package com.jimi.updatenative;

import java.util.ArrayList;
import java.util.List;

/** No Android process or APK: exercise task reuse and legacy-alias migration. */
public final class LauncherEntryRouteTest {
    private static int checks;
    private static void check(boolean result) {
        if (!result) throw new AssertionError("launcher entry check " + checks);
        checks++;
    }

    private static final class Task implements LauncherEntryRoute.Task {
        final boolean main;
        final boolean legacy;
        boolean removed;
        int shown;
        Task(boolean main) { this(main, false); }
        Task(boolean main, boolean legacy) { this.main = main; this.legacy = legacy; }
        @Override public boolean hasMainRoot() { return main; }
        @Override public boolean hasLegacyRoot() { return legacy; }
        @Override public void show() {
            if (removed) throw new IllegalArgumentException("task_removed");
            shown++;
        }
    }

    private static final class Backend implements LauncherEntryRoute.Backend {
        final List<Task> tasks = new ArrayList<>();
        int starts;
        boolean queryFails;
        @Override public Iterable<? extends LauncherEntryRoute.Task> tasks() {
            if (queryFails) throw new IllegalStateException("tasks_unavailable");
            return tasks;
        }
        @Override public void startMain() { starts++; }
    }

    public static void main(String[] args) {
        Backend cold = new Backend();
        LauncherEntryRoute.open(cold);
        check(cold.starts == 1);

        Backend warm = new Backend();
        Task temporaryEntry = new Task(false), main = new Task(true);
        warm.tasks.addAll(List.of(temporaryEntry, main));
        LauncherEntryRoute.open(warm);
        check(main.shown == 1 && warm.starts == 0 && temporaryEntry.shown == 0);
        LauncherEntryRoute.open(warm);
        check(main.shown == 2 && warm.starts == 0);

        Backend upgraded = new Backend();
        Task oldClassic = new Task(false), oldCat = new Task(false);
        upgraded.tasks.addAll(List.of(oldClassic, oldCat));
        LauncherEntryRoute.open(upgraded);
        check(upgraded.starts == 1 && oldClassic.shown == 0 && oldCat.shown == 0);

        Backend restored = new Backend();
        Task legacy = new Task(false, true), canonical = new Task(true);
        restored.tasks.add(legacy);
        LauncherEntryRoute.open(restored);
        check(restored.starts == 0 && legacy.shown == 1);
        restored.tasks.add(canonical);
        LauncherEntryRoute.open(restored);
        check(restored.starts == 0 && canonical.shown == 1 && legacy.shown == 1);

        Backend raced = new Backend();
        Task stale = new Task(true), live = new Task(true);
        stale.removed = true;
        raced.tasks.addAll(List.of(stale, live));
        LauncherEntryRoute.open(raced);
        check(raced.starts == 0 && live.shown == 1);
        live.removed = true;
        LauncherEntryRoute.open(raced);
        check(raced.starts == 1);

        Backend unavailable = new Backend();
        unavailable.queryFails = true;
        LauncherEntryRoute.open(unavailable);
        check(unavailable.starts == 1);
        System.out.println("Launcher entry routing: " + checks + " checks passed");
    }
}
