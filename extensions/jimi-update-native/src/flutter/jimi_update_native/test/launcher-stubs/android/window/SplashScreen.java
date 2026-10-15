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
