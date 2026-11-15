// 维护说明（职责与约束）
// 桌面别名启动入口，把不同图标的启动统一路由到同一个应用任务。
// 切图标不应新建重复主页面或杀死当前任务；历史任务根的处理需考虑旧版本升级。

package com.jimi.updatenative;

import android.app.Activity;
import android.app.ActivityManager;
import android.content.ComponentName;
import android.content.Intent;
import android.content.pm.ActivityInfo;
import android.content.pm.PackageManager;
import android.os.Build;
import android.os.Bundle;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;

/** A windowless launcher bridge. New Flutter tasks use a stable MainActivity root. */
public final class LauncherEntryActivity extends Activity {
    private static final String TARGET_META = "com.jimi.launcher.targetActivity";

    @SuppressWarnings("deprecation")
    static boolean needsEntryRefresh(Activity activity) {
        if (activity == null) return false;
        try {
            ActivityManager manager = (ActivityManager) activity.getSystemService(ACTIVITY_SERVICE);
            if (manager == null) return false;
            String packageName = activity.getPackageName();
            int currentTask = activity.getTaskId();
            for (ActivityManager.AppTask task : manager.getAppTasks()) {
                try {
                    ActivityManager.RecentTaskInfo info = task.getTaskInfo();
                    if (taskId(info) != currentTask || info.baseIntent == null) continue;
                    ComponentName root = info.baseIntent.getComponent();
                    // An existing recent task can restore an ActivityRecord from
                    // the older APK without passing through our new entry bridge.
                    return isLegacyRoot(root, packageName);
                } catch (RuntimeException removed) {
                    // Only a positively identified legacy root blocks selection.
                }
            }
        } catch (RuntimeException unavailable) {
            // A missing task query is not evidence that this is a legacy launch.
        }
        return false;
    }

    @SuppressWarnings("deprecation")
    private static int taskId(ActivityManager.RecentTaskInfo info) {
        return Build.VERSION.SDK_INT >= 29 ? info.taskId : info.id;
    }

    private static boolean isLegacyRoot(ComponentName root, String packageName) {
        return root != null && packageName.equals(root.getPackageName())
                && ((packageName + ".JimiClassicIcon").equals(root.getClassName())
                || (packageName + ".JimiCatIcon").equals(root.getClassName()));
    }

    @Override protected void onCreate(Bundle state) {
        super.onCreate(state);
        try {
            final ComponentName target = mainComponent();
            LauncherEntryRoute.open(new LauncherEntryRoute.Backend() {
                @Override public Iterable<? extends LauncherEntryRoute.Task> tasks() {
                    ActivityManager manager = (ActivityManager) getSystemService(ACTIVITY_SERVICE);
                    if (manager == null) return Collections.emptyList();
                    List<LauncherEntryRoute.Task> result = new ArrayList<>();
                    for (ActivityManager.AppTask task : manager.getAppTasks()) {
                        result.add(new LauncherEntryRoute.Task() {
                            @Override public boolean hasMainRoot() {
                                ActivityManager.RecentTaskInfo info = task.getTaskInfo();
                                Intent base = info.baseIntent;
                                return taskId(info) != getTaskId() && base != null
                                        && target.equals(base.getComponent());
                            }
                            @Override public boolean hasLegacyRoot() {
                                ActivityManager.RecentTaskInfo info = task.getTaskInfo();
                                return taskId(info) != getTaskId() && info.baseIntent != null
                                        && isLegacyRoot(info.baseIntent.getComponent(), getPackageName());
                            }
                            @Override public void show() { task.moveToFront(); }
                        });
                    }
                    return result;
                }

                @Override public void startMain() {
                    // MULTIPLE_TASK prevents Android from recycling a legacy
                    // task whose baseIntent still points at JimiClassic/CatIcon.
                    // Only start when neither a stable Main task nor a separate
                    // legacy app task was found, avoiding a second live engine.
                    Intent launch = new Intent(Intent.ACTION_MAIN)
                            .setComponent(target)
                            .addCategory(Intent.CATEGORY_LAUNCHER)
                            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_MULTIPLE_TASK);
                    startActivity(launch);
                }
            });
        } finally {
            // This activity uses Theme.NoDisplay and owns no Flutter engine.
            // Retire only this temporary entry, never the user's live app task.
            finish();
        }
    }

    @SuppressWarnings("deprecation")
    private ComponentName mainComponent() {
        try {
            ActivityInfo entry = getPackageManager().getActivityInfo(
                    new ComponentName(this, LauncherEntryActivity.class), PackageManager.GET_META_DATA);
            String targetName = entry.metaData == null ? null : entry.metaData.getString(TARGET_META);
            if (targetName == null || targetName.isEmpty()) {
                throw new IllegalStateException("launcher_main_target_missing");
            }
            // The template supplies the fully qualified class, independently of
            // applicationId; build flavors must not resolve it against the alias.
            ComponentName target = new ComponentName(getPackageName(), targetName);
            ActivityInfo main = getPackageManager().getActivityInfo(target, 0);
            if (main.targetActivity != null || LauncherEntryActivity.class.getName().equals(main.name)) {
                throw new IllegalStateException("launcher_main_target_invalid");
            }
            return target;
        } catch (PackageManager.NameNotFoundException error) {
            throw new IllegalStateException("launcher_main_target_missing", error);
        }
    }
}
