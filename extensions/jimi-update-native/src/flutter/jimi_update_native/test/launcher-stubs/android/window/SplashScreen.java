// 测试阅读说明：本文件覆盖“Splash Screen”的回归场景。
// 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

package android.window;

/** JVM-only persistence spy, not an Android implementation. */
public final class SplashScreen {
    public int theme;
    public int calls;
    public boolean fail;

    public void setSplashScreenTheme(int selected) {
        calls++;
        if (fail) throw new IllegalStateException("synthetic_platform_failure");
        theme = selected;
    }
}
