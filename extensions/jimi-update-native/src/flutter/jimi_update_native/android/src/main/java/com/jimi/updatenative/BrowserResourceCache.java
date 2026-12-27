// 维护说明（职责与约束）
// 浏览器缓存目录的识别与清理辅助，供用户主动清理可再下载的网页资源。
// 不要将登录数据、聊天记录或未发送附件按浏览器缓存处理；删除边界由调用方和路径校验共同控制。

package com.jimi.updatenative;

import java.util.HashMap;
import java.util.Map;

/** Resource-cache-only operation; intentionally exposes no browsing-data APIs. */
final class BrowserResourceCache {
    interface ResourceView {
        void clearCache(boolean includeDiskFiles);
        void destroy();
    }

    interface Factory {
        ResourceView create();
    }

    // 审阅说明：临时创建的 WebView 无论清缓存成功与否都销毁；只清资源缓存，不碰 Cookie 和站点存储。
    static Map<String, Object> clear(Factory factory) {
        ResourceView view = null;
        Map<String, Object> result = new HashMap<>();
        try {
            view = factory.create();
            // Android documents this cache as application-wide. Never navigate,
            // remove cookies, clear history or delete WebStorage/profile files.
            view.clearCache(true);
            result.put("available", true);
            result.put("cache_cleared", true);
            // clearCache has no completion/byte result. Report the request
            // separately instead of inspecting provider-private directories.
            result.put("bytes_measured", false);
            result.put("reclaimed_bytes", 0);
        } catch (RuntimeException error) {
            result.put("available", false);
            result.put("reason", "browser_cache_unavailable");
        } finally {
            if (view != null) {
                try {
                    view.destroy();
                } catch (RuntimeException ignored) {
                    // The cache request already succeeded; release is best effort.
                }
            }
        }
        return result;
    }
}
