// 测试阅读说明：本文件覆盖“Refresh Preference”的回归场景。
// 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

import com.jimi.liquidglass.RefreshPreference;

public final class RefreshPreferenceTest {
    public static void main(String[] arguments) {
        float selected = RefreshPreference.highestAtResolution(1080, 2400, 60f,
                new int[]{1080, 1080, 1440, 1080, 1080},
                new int[]{2400, 2400, 3200, 2400, 2400},
                new float[]{60f, 120f, 144f, Float.NaN, -1f});
        if (selected != 120f) throw new AssertionError("Must select supported rate at the existing resolution");
        selected = RefreshPreference.highestAtResolution(1080, 2400, 90f,
                new int[]{1440}, new int[]{3200}, new float[]{144f});
        if (selected != 90f) throw new AssertionError("Must not force a resolution change");
        selected = RefreshPreference.highestAtResolution(1080, 2400, 60f,
                new int[]{}, new int[]{}, new float[]{});
        if (selected != 60f) throw new AssertionError("No modes must retain the current rate");
        System.out.println("Refresh preference tests passed");
    }
}
