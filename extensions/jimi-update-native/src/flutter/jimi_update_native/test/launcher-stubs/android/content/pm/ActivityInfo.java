// 测试阅读说明：本文件覆盖“Activity Info”的回归场景。
// 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

package android.content.pm;

import android.os.Bundle;

public final class ActivityInfo {
    public String name, targetActivity;
    public Bundle metaData;
}
