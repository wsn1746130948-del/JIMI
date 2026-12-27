// 测试阅读说明：本文件覆盖“Launcher Splash”的回归场景。
// 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

package com.jimi.updatenative;

import android.app.Activity;
import android.os.Build;

/** Offline policy tests with JVM-only framework spies, no installed package. */
public final class LauncherSplashTest {
    private static int checks;
    private static void check(boolean value) {
        if (!value) throw new AssertionError("failed splash check " + checks);
        checks++;
    }

    public static void main(String[] args) {
        Activity host = new Activity();
        Build.VERSION.SDK_INT = 30;
        check(!LauncherSplash.sync(host, "cat"));
        check(host.resources.lookups == 0 && host.splashReads == 0);

        Build.VERSION.SDK_INT = 31;
        check(!LauncherSplash.sync(null, "cat"));
        check(!LauncherSplash.sync(host, null));
        check(!LauncherSplash.sync(host, "unknown"));
        check(host.resources.lookups == 0 && host.splashReads == 0);

        check(LauncherSplash.sync(host, "cat"));
        check("JimiCatSplashTheme".equals(host.resources.lastName));
        check(host.splash.theme == 202 && host.splash.calls == 1);
        check(LauncherSplash.sync(host, "classic"));
        check("JimiClassicSplashTheme".equals(host.resources.lastName));
        check(host.splash.theme == 101 && host.splash.calls == 2);

        host.resources.missing = true;
        check(!LauncherSplash.sync(host, "cat"));
        check(host.splash.calls == 2 && host.splash.theme == 101);
        host.resources.missing = false;
        host.splash.fail = true;
        check(!LauncherSplash.sync(host, "cat"));
        check(host.splash.theme == 101);
        host.splash.fail = false;
        check(LauncherSplash.sync(host, "cat"));
        check(host.splash.theme == 202);

        Build.VERSION.SDK_INT = 36;
        check(LauncherSplash.sync(host, "classic"));
        check(host.splash.theme == 101);
        System.out.println("Launcher splash policy: " + checks + " checks passed");
    }
}
