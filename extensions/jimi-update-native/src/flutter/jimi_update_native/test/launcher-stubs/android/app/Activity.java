package android.app;

import android.content.res.Resources;
import android.window.SplashScreen;

/** JVM-only host activity spy. */
public final class Activity {
    public final Resources resources = new Resources();
    public final SplashScreen splash = new SplashScreen();
    public int splashReads;

    public Resources getResources() { return resources; }
    public String getPackageName() { return "com.test.jimi"; }
    public SplashScreen getSplashScreen() {
        splashReads++;
        return splash;
    }
}
