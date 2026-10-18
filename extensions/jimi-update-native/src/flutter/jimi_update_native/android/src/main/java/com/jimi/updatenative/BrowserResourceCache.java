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
