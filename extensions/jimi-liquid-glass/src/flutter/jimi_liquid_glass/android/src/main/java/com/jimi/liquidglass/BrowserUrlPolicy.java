// 维护说明（职责与约束）
// 浏览器外部网址的统一准入判断；仅允许支持的网络协议，拒绝危险或不合格式的地址。
// 调用方仍需分别处理站内跳转、下载和外部 Intent，不能把通过此检查当作目标内容可信。

package com.jimi.liquidglass;

import java.net.URI;
import java.net.URISyntaxException;

/** Navigation is web-only: no app intents, local files, scripts or credentials. */
public final class BrowserUrlPolicy {
    private BrowserUrlPolicy() {}

    public static boolean allowed(String value) {
        // 先拒绝原始控制符和反斜线，避免 URI 校验与 WebView 实际解析采用不同的地址边界。
        if (value == null || value.isEmpty() || value.length() > 16384) return false;
        for (int i = 0; i < value.length(); i++) {
            char ch = value.charAt(i);
            if (ch <= 0x20 || ch == 0x7f || ch == '\\') return false;
        }
        try {
            URI uri = new URI(value);
            String scheme = uri.getScheme();
            // host 必须能被 URI 明确识别；禁止 user-info，不把凭据形式或无主机地址送入 WebView。
            return ("http".equalsIgnoreCase(scheme) || "https".equalsIgnoreCase(scheme))
                    && uri.getHost() != null && !uri.getHost().isEmpty()
                    && uri.getRawUserInfo() == null
                    && (uri.getPort() == -1 || (uri.getPort() > 0 && uri.getPort() <= 65535));
        } catch (URISyntaxException error) {
            return false;
        }
    }
}
