// 测试阅读说明：本文件覆盖“Resources”的回归场景。
// 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

package android.content.res;

/** JVM-only resource lookup spy. */
public final class Resources {
    public boolean missing;
    public int lookups;
    public String lastName;

    public int getIdentifier(String name, String type, String packageName) {
        if (!"style".equals(type) || !"com.test.jimi".equals(packageName)) {
            throw new AssertionError("resource lookup escaped host package");
        }
        lookups++;
        lastName = name;
        if (missing) return 0;
        if ("JimiClassicSplashTheme".equals(name)) return 101;
        if ("JimiCatSplashTheme".equals(name)) return 202;
        throw new AssertionError("unexpected persisted resource name " + name);
    }
}
