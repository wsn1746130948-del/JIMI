// 维护说明（职责与约束）
// 把用户当前选择的应用图标投影到原生开屏资源，避免桌面已变但开屏仍显示旧图标。
// 资源名必须与打包模板保持一致；此处不负责页面主题或账号登录状态。

package com.jimi.updatenative;

import android.app.Activity;
import android.os.Build;

/** Changes the persisted starting-window icon, not splash exit animation. */
final class LauncherSplash {
    private LauncherSplash() {}

    static boolean sync(Activity activity, String icon) {
        if (activity == null || Build.VERSION.SDK_INT < 31
                || !LauncherIconChoice.valid(icon)) return false;
        String name = LauncherIconChoice.CAT.equals(icon)
                ? "JimiCatSplashTheme" : "JimiClassicSplashTheme";
        int theme = activity.getResources().getIdentifier(
                name, "style", activity.getPackageName());
        // Older host templates may not yet contain the new resources. Do not
        // break a successful launcher change or pretend the splash was updated.
        if (theme == 0) return false;
        try {
            // Unlike Activity.setTheme(), this persists in the system, so the
            // next cold-start window is correct BEFORE Activity.onCreate().
            activity.getSplashScreen().setSplashScreenTheme(theme);
            return true;
        } catch (RuntimeException error) {
            return false;
        }
    }
}
