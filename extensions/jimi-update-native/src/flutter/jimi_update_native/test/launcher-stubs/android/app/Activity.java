package android.app;

import android.content.res.Resources;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.os.Bundle;
import android.window.SplashScreen;
import java.util.ArrayList;
import java.util.List;

/** JVM-only host activity spy. */
public class Activity {
    public static final String ACTIVITY_SERVICE = "activity";
    public final Resources resources = new Resources();
    public final SplashScreen splash = new SplashScreen();
    public final PackageManager packageManager = new PackageManager();
    public final ActivityManager activityManager = new ActivityManager();
    public final List<Intent> startedActivities = new ArrayList<>();
    public int splashReads;
    public int finishes;
    public int taskId = 100;

    protected void onCreate(Bundle state) { }
    public PackageManager getPackageManager() { return packageManager; }
    public Object getSystemService(String name) { return activityManager; }
    public int getTaskId() { return taskId; }
    public void startActivity(Intent intent) { startedActivities.add(intent); }
    public void finish() { finishes++; }

    public Resources getResources() { return resources; }
    public String getPackageName() { return "com.test.jimi"; }
    public SplashScreen getSplashScreen() {
        splashReads++;
        return splash;
    }
}
