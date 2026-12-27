// 测试阅读说明：本文件覆盖“Package Manager”的回归场景。
// 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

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
