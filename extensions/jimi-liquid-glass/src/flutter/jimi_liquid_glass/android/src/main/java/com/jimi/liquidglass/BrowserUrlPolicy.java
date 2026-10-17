package com.jimi.liquidglass;

import java.net.URI;
import java.net.URISyntaxException;

/** Navigation is web-only: no app intents, local files, scripts or credentials. */
public final class BrowserUrlPolicy {
    private BrowserUrlPolicy() {}

    public static boolean allowed(String value) {
        if (value == null || value.isEmpty() || value.length() > 16384) return false;
        for (int i = 0; i < value.length(); i++) {
            char ch = value.charAt(i);
            if (ch <= 0x20 || ch == 0x7f || ch == '\\') return false;
        }
        try {
            URI uri = new URI(value);
            String scheme = uri.getScheme();
            return ("http".equalsIgnoreCase(scheme) || "https".equalsIgnoreCase(scheme))
                    && uri.getHost() != null && !uri.getHost().isEmpty()
                    && uri.getRawUserInfo() == null
                    && (uri.getPort() == -1 || (uri.getPort() > 0 && uri.getPort() <= 65535));
        } catch (URISyntaxException error) {
            return false;
        }
    }
}
