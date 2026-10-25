package android.content.pm;

import android.content.ComponentName;
import java.util.HashMap;
import java.util.Map;

public final class PackageManager {
    public static final int GET_META_DATA = 0x80;
    public final Map<ComponentName, ActivityInfo> activities = new HashMap<>();
    public ActivityInfo getActivityInfo(ComponentName component, int flags) throws NameNotFoundException {
        ActivityInfo info = activities.get(component);
        if (info == null) throw new NameNotFoundException();
        return info;
    }
    public static class NameNotFoundException extends Exception { }
}
