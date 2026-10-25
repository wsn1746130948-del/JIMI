package com.jimi.updatenative;

import java.util.Collections;
import java.util.ArrayList;
import java.util.List;

/** Prefer a stable app task; preserve a still-running legacy task during migration. */
final class LauncherEntryRoute {
    interface Task {
        boolean hasMainRoot();
        default boolean hasLegacyRoot() { return false; }
        void show();
    }

    interface Backend {
        Iterable<? extends Task> tasks();
        void startMain();
    }

    static void open(Backend backend) {
        Iterable<? extends Task> tasks;
        try {
            tasks = backend.tasks();
        } catch (RuntimeException unavailable) {
            tasks = Collections.emptyList();
        }
        List<Task> legacyTasks = new ArrayList<>();
        for (Task task : tasks) {
            try {
                if (task.hasMainRoot()) {
                    task.show();
                    return;
                }
                if (task.hasLegacyRoot()) legacyTasks.add(task);
            } catch (RuntimeException removed) {
                // A recent task can disappear between its query and foregrounding.
            }
        }
        for (Task task : legacyTasks) {
            try {
                // Do not create a second Flutter engine over an old task restored
                // from Recents. Icon changes remain guarded until the user closes it.
                task.show();
                return;
            } catch (RuntimeException removed) {
                // The old task disappeared while looking for a stable one.
            }
        }
        backend.startMain();
    }

    private LauncherEntryRoute() {}
}
