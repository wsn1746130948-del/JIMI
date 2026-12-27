// 测试阅读说明：本文件覆盖“Activity Manager”的回归场景。
// 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

package android.app;

import android.content.Intent;
import java.util.ArrayList;
import java.util.List;

/** Recent-task spies; no process, task or activity is actually started. */
public final class ActivityManager {
    public final List<AppTask> tasks = new ArrayList<>();
    public List<AppTask> getAppTasks() { return tasks; }
    public static final class RecentTaskInfo {
        public Intent baseIntent;
        public int taskId, id;
    }
    public static final class AppTask {
        public final RecentTaskInfo info = new RecentTaskInfo();
        public int foregrounds;
        public boolean gone;
        public RecentTaskInfo getTaskInfo() {
            if (gone) throw new IllegalArgumentException("task_removed");
            return info;
        }
        public void moveToFront() { foregrounds++; }
    }
}
