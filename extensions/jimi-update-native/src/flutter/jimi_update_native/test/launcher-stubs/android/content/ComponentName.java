package android.content;

import android.app.Activity;
import java.util.Objects;

/** Only the component identity API consumed by the launcher bridge. */
public final class ComponentName {
    private final String packageName, className;
    public ComponentName(String packageName, String className) {
        this.packageName = packageName;
        this.className = className;
    }
    public ComponentName(Activity context, Class<?> type) { this(context.getPackageName(), type.getName()); }
    public String getPackageName() { return packageName; }
    public String getClassName() { return className; }
    @Override public boolean equals(Object value) {
        return value instanceof ComponentName && packageName.equals(((ComponentName) value).packageName)
                && className.equals(((ComponentName) value).className);
    }
    @Override public int hashCode() { return Objects.hash(packageName, className); }
}
