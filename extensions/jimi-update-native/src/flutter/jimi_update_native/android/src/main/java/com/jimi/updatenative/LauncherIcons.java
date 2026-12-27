// 维护说明（职责与约束）
// 在 Android PackageManager 中切换应用图标别名，并同步本地选择。
// 保持有效入口后再停用旧入口；避免禁用当前任务根导致应用退出，切换失败不能保存虚假的成功状态。

package com.jimi.updatenative;

import android.content.ComponentName;
import android.content.Context;
import android.content.pm.ActivityInfo;
import android.content.pm.PackageManager;
import android.os.Build;
import java.util.Arrays;
import java.util.Map;

/** Changes only declared aliases; the actual activity and app remain enabled. */
final class LauncherIcons {
    private LauncherIcons() {}

    static Map<String, Object> state(Context app) throws Exception {
        return LauncherIconChoice.state(new AndroidBackend(app));
    }

    static Map<String, Object> select(Context app, String icon) throws Exception {
        return LauncherIconChoice.select(new AndroidBackend(app), icon);
    }

    private static final class AndroidBackend implements LauncherIconChoice.Backend {
        private final PackageManager manager;
        private final ComponentName classic;
        private final ComponentName cat;
        private final boolean classicDefault;
        private final boolean catDefault;

        @SuppressWarnings("deprecation")
        AndroidBackend(Context app) throws Exception {
            manager = app.getPackageManager();
            String packageName = app.getPackageName();
            classic = new ComponentName(packageName, packageName + ".JimiClassicIcon");
            cat = new ComponentName(packageName, packageName + ".JimiCatIcon");
            ActivityInfo classicInfo;
            ActivityInfo catInfo;
            try {
                classicInfo = manager.getActivityInfo(classic,
                        PackageManager.MATCH_DISABLED_COMPONENTS);
                catInfo = manager.getActivityInfo(cat,
                        PackageManager.MATCH_DISABLED_COMPONENTS);
            } catch (PackageManager.NameNotFoundException error) {
                throw new IllegalStateException("launcher_aliases_missing");
            }
            if (!packageName.equals(classicInfo.packageName)
                    || !packageName.equals(catInfo.packageName)
                    || classicInfo.targetActivity == null
                    || !classicInfo.targetActivity.equals(catInfo.targetActivity)
                    || !classicInfo.exported || !catInfo.exported) {
                throw new IllegalStateException("launcher_aliases_invalid");
            }
            ActivityInfo target = manager.getActivityInfo(
                    new ComponentName(packageName, classicInfo.targetActivity),
                    PackageManager.MATCH_DISABLED_COMPONENTS);
            if (!enabled(target.enabled, manager.getComponentEnabledSetting(
                    new ComponentName(packageName, target.name)))) {
                throw new IllegalStateException("launcher_target_disabled");
            }
            classicDefault = classicInfo.enabled;
            catDefault = catInfo.enabled;
        }

        private ComponentName component(String icon) {
            if (!LauncherIconChoice.valid(icon)) {
                throw new IllegalArgumentException("invalid_icon");
            }
            return LauncherIconChoice.CLASSIC.equals(icon) ? classic : cat;
        }

        @Override public boolean isEnabled(String icon) {
            ComponentName component = component(icon);
            return enabled(LauncherIconChoice.CLASSIC.equals(icon)
                    ? classicDefault : catDefault,
                    manager.getComponentEnabledSetting(component));
        }

        @Override public void setEnabled(String icon, boolean enabled) {
            manager.setComponentEnabledSetting(component(icon), enabled
                    ? PackageManager.COMPONENT_ENABLED_STATE_ENABLED
                    : PackageManager.COMPONENT_ENABLED_STATE_DISABLED,
                    PackageManager.DONT_KILL_APP);
        }

        // 审阅说明：Android 13 起批量原子切换别名；旧系统走先启新入口、再停旧入口的可恢复顺序。
        @Override public void selectExclusive(String icon) {
            if (Build.VERSION.SDK_INT >= 33) {
                // Identical DONT_KILL_APP flags are required for an atomic batch.
                manager.setComponentEnabledSettings(Arrays.asList(
                        new PackageManager.ComponentEnabledSetting(classic,
                                LauncherIconChoice.CLASSIC.equals(icon)
                                        ? PackageManager.COMPONENT_ENABLED_STATE_ENABLED
                                        : PackageManager.COMPONENT_ENABLED_STATE_DISABLED,
                                PackageManager.DONT_KILL_APP),
                        new PackageManager.ComponentEnabledSetting(cat,
                                LauncherIconChoice.CAT.equals(icon)
                                        ? PackageManager.COMPONENT_ENABLED_STATE_ENABLED
                                        : PackageManager.COMPONENT_ENABLED_STATE_DISABLED,
                                PackageManager.DONT_KILL_APP)));
            } else {
                LauncherIconChoice.Backend.super.selectExclusive(icon);
            }
        }

        private static boolean enabled(boolean defaultEnabled, int state) {
            return state == PackageManager.COMPONENT_ENABLED_STATE_DEFAULT
                    ? defaultEnabled : state == PackageManager.COMPONENT_ENABLED_STATE_ENABLED;
        }
    }
}
