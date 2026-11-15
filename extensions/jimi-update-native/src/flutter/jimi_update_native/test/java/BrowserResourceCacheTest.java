// 测试阅读说明：本文件覆盖“Browser Resource Cache”的回归场景。
// 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

package com.jimi.updatenative;

import java.util.Map;

public final class BrowserResourceCacheTest {
    static final class View implements BrowserResourceCache.ResourceView {
        int cleared;
        int destroyed;
        boolean fail;

        @Override public void clearCache(boolean disk) {
            if (!disk) throw new AssertionError("Persistent resource cache must be included");
            cleared++;
            if (fail) throw new IllegalStateException("provider unavailable");
        }

        @Override public void destroy() { destroyed++; }
    }

    public static void main(String[] args) {
        View view = new View();
        Map<String, Object> result = BrowserResourceCache.clear(() -> view);
        require(Boolean.TRUE.equals(result.get("available")));
        require(Boolean.TRUE.equals(result.get("cache_cleared")));
        require(Boolean.FALSE.equals(result.get("bytes_measured")));
        require(Integer.valueOf(0).equals(result.get("reclaimed_bytes")));
        require(view.cleared == 1 && view.destroyed == 1);

        View broken = new View();
        broken.fail = true;
        result = BrowserResourceCache.clear(() -> broken);
        require(Boolean.FALSE.equals(result.get("available")));
        require(!result.containsKey("reclaimed_bytes"));
        require(broken.destroyed == 1);
        result = BrowserResourceCache.clear(() -> { throw new IllegalStateException("missing"); });
        require(Boolean.FALSE.equals(result.get("available")));
        require(!result.containsKey("cache_cleared"));
    }

    private static void require(boolean value) {
        if (!value) throw new AssertionError("Browser resource cache contract failed");
    }
}
