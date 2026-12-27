// 测试阅读说明：本文件覆盖“Bundle”的回归场景。
// 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

package android.os;

import java.util.HashMap;

public final class Bundle extends HashMap<String, Object> {
    public void putString(String key, String value) { put(key, value); }
    public String getString(String key) { return (String) get(key); }
}
