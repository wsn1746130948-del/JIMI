package android.content;

import java.util.HashSet;
import java.util.Set;

/** Intent spy; flag values are Android's public constants. */
public final class Intent {
    public static final String ACTION_MAIN = "android.intent.action.MAIN";
    public static final String CATEGORY_LAUNCHER = "android.intent.category.LAUNCHER";
    public static final int FLAG_ACTIVITY_NEW_TASK = 0x10000000;
    public static final int FLAG_ACTIVITY_MULTIPLE_TASK = 0x08000000;
    public final String action;
    public final Set<String> categories = new HashSet<>();
    public int flags;
    private ComponentName component;
    public Intent(String action) { this.action = action; }
    public Intent setComponent(ComponentName component) { this.component = component; return this; }
    public ComponentName getComponent() { return component; }
    public Intent addCategory(String category) { categories.add(category); return this; }
    public Intent addFlags(int flags) { this.flags |= flags; return this; }
}
