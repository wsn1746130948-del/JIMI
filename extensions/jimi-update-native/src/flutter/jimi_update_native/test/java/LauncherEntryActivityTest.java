// 测试阅读说明：本文件覆盖“Launcher Entry Activity”的回归场景。
// 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

package com.jimi.updatenative;

import android.app.Activity;
import android.app.ActivityManager;
import android.content.ComponentName;
import android.content.Intent;
import android.content.pm.ActivityInfo;
import android.os.Bundle;
import android.os.Build;

/** Run the production Activity bridge against the existing narrow framework spies. */
public final class LauncherEntryActivityTest {
    private static int checks;
    // Deliberately different from the applicationId to catch guessed class names.
    private static final String MAIN = "org.fixture.shell.MainActivity";
    private static void check(boolean value) {
        if (!value) throw new AssertionError("entry activity check " + checks);
        checks++;
    }

    private static LauncherEntryActivity entry() {
        LauncherEntryActivity entry = new LauncherEntryActivity();
        ActivityInfo bridge = new ActivityInfo();
        bridge.name = LauncherEntryActivity.class.getName();
        bridge.metaData = new Bundle();
        bridge.metaData.putString("com.jimi.launcher.targetActivity", MAIN);
        ActivityInfo main = new ActivityInfo();
        main.name = MAIN;
        entry.packageManager.activities.put(new ComponentName(entry, LauncherEntryActivity.class), bridge);
        entry.packageManager.activities.put(new ComponentName(entry.getPackageName(), MAIN), main);
        return entry;
    }

    private static ActivityManager.AppTask task(LauncherEntryActivity entry, String name) {
        ActivityManager.AppTask task = new ActivityManager.AppTask();
        task.info.taskId = task.info.id = entry.taskId;
        task.info.baseIntent = new Intent(Intent.ACTION_MAIN)
                .setComponent(new ComponentName(entry.getPackageName(), name));
        entry.activityManager.tasks.add(task);
        return task;
    }

    public static void main(String[] args) {
        LauncherEntryActivity cold = entry();
        cold.onCreate(null);
        check(cold.finishes == 1 && cold.startedActivities.size() == 1);
        Intent launch = cold.startedActivities.get(0);
        check(new ComponentName(cold.getPackageName(), MAIN).equals(launch.getComponent()));
        check(Intent.ACTION_MAIN.equals(launch.action));
        check(launch.categories.size() == 1 && launch.categories.contains(Intent.CATEGORY_LAUNCHER));
        check(launch.flags == (Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_MULTIPLE_TASK));

        LauncherEntryActivity warm = entry();
        ActivityManager.AppTask main = task(warm, MAIN);
        main.info.taskId = main.info.id = warm.taskId + 1;
        ActivityManager.AppTask temporary = task(warm, LauncherEntryActivity.class.getName());
        Activity existingWindow = new Activity();
        warm.onCreate(null);
        check(main.foregrounds == 1 && temporary.foregrounds == 0);
        check(warm.startedActivities.isEmpty() && warm.finishes == 1);
        check(existingWindow.finishes == 0);
        check(LauncherEntryActivity.class.getSuperclass() == Activity.class);

        LauncherEntryActivity upgrade = entry();
        ActivityManager.AppTask oldClassic = task(upgrade, upgrade.getPackageName() + ".JimiClassicIcon");
        ActivityManager.AppTask oldCat = task(upgrade, upgrade.getPackageName() + ".JimiCatIcon");
        upgrade.onCreate(null);
        check(oldClassic.foregrounds == 0 && oldCat.foregrounds == 0);
        check(upgrade.startedActivities.size() == 1 && upgrade.finishes == 1);

        LauncherEntryActivity restored = entry();
        ActivityManager.AppTask currentEntry = task(restored, restored.getPackageName() + ".JimiClassicIcon");
        ActivityManager.AppTask oldMain = task(restored, restored.getPackageName() + ".JimiCatIcon");
        oldMain.info.taskId = oldMain.info.id = restored.taskId + 1;
        restored.onCreate(null);
        check(currentEntry.foregrounds == 0 && oldMain.foregrounds == 1);
        check(restored.startedActivities.isEmpty() && restored.finishes == 1);
        ActivityManager.AppTask canonical = task(restored, MAIN);
        canonical.info.taskId = canonical.info.id = restored.taskId + 2;
        restored.onCreate(null);
        check(canonical.foregrounds == 1 && oldMain.foregrounds == 1);
        check(restored.startedActivities.isEmpty() && restored.finishes == 2);

        LauncherEntryActivity unrelated = entry();
        ActivityManager.AppTask outsider = task(unrelated, unrelated.getPackageName() + ".JimiClassicIcon");
        outsider.info.taskId = outsider.info.id = unrelated.taskId + 1;
        outsider.info.baseIntent.setComponent(new ComponentName("other.package",
                unrelated.getPackageName() + ".JimiClassicIcon"));
        unrelated.onCreate(null);
        check(outsider.foregrounds == 0 && unrelated.startedActivities.size() == 1);

        LauncherEntryActivity stale = entry();
        task(stale, MAIN).gone = true;
        ActivityManager.AppTask survivor = task(stale, MAIN);
        survivor.info.taskId = survivor.info.id = stale.taskId + 1;
        stale.onCreate(null);
        check(survivor.foregrounds == 1 && stale.startedActivities.isEmpty() && stale.finishes == 1);

        LauncherEntryActivity missing = entry();
        missing.packageManager.activities.clear();
        try { missing.onCreate(null); throw new AssertionError("accepted missing target"); }
        catch (IllegalStateException expected) { check(missing.finishes == 1 && missing.startedActivities.isEmpty()); }

        LauncherEntryActivity recursive = entry();
        recursive.packageManager.activities.get(new ComponentName(recursive.getPackageName(), MAIN)).targetActivity
                = LauncherEntryActivity.class.getName();
        try { recursive.onCreate(null); throw new AssertionError("accepted alias target"); }
        catch (IllegalStateException expected) { check(recursive.finishes == 1 && recursive.startedActivities.isEmpty()); }

        for (int api : new int[]{24, 28, 29, 36}) {
            Build.VERSION.SDK_INT = api;
            LauncherEntryActivity guarded = entry();
            ActivityManager.AppTask legacy = task(guarded, guarded.getPackageName() + ".JimiClassicIcon");
            check(LauncherEntryActivity.needsEntryRefresh(guarded));
            legacy.info.baseIntent.setComponent(new ComponentName(guarded.getPackageName(),
                    guarded.getPackageName() + ".JimiCatIcon"));
            check(LauncherEntryActivity.needsEntryRefresh(guarded));
            legacy.info.taskId = legacy.info.id = guarded.taskId + 1;
            check(!LauncherEntryActivity.needsEntryRefresh(guarded));
            legacy.info.taskId = legacy.info.id = guarded.taskId;
            legacy.info.baseIntent.setComponent(new ComponentName(guarded.getPackageName(), MAIN));
            check(!LauncherEntryActivity.needsEntryRefresh(guarded));
            legacy.info.baseIntent.setComponent(new ComponentName("other.package",
                    guarded.getPackageName() + ".JimiClassicIcon"));
            check(!LauncherEntryActivity.needsEntryRefresh(guarded));
            legacy.info.baseIntent = null;
            check(!LauncherEntryActivity.needsEntryRefresh(guarded));
            check(guarded.finishes == 0 && guarded.startedActivities.isEmpty());
        }
        check(!LauncherEntryActivity.needsEntryRefresh(null));
        System.out.println("Launcher entry Android bridge: " + checks + " checks passed");
    }
}
