// 测试阅读说明：本文件覆盖“Build”的回归场景。
// 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

package android.os;

/** JVM-only test double, never included in the Android library sources. */
public final class Build {
    public static final class VERSION {
        public static int SDK_INT = 31;
    }
}
