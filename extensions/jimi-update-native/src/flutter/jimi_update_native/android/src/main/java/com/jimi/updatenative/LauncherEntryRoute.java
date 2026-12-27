// 维护说明（职责与约束）
// 启动图标别名与主 Activity 的路由决策，保持入口切换后仍能回到已有应用任务。
// 本类偏向纯决策，避免在判断路径时同时修改 PackageManager 状态。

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
        // 审阅说明：优先前置稳定 Main 根任务，再回退尚存旧入口任务；只有两者都无效才创建新主界面。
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
