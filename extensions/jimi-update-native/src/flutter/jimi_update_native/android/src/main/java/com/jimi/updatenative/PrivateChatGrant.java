// 维护说明（职责与约束）
// 密聊页面与原生桥之间的短期授权数据结构。
// 授权只能用于对应会话；不要把其中的临时材料转存到常规聊天数据库或日志。

package com.jimi.updatenative;

import android.content.Context;
import android.content.SharedPreferences;
import java.net.URI;

/** Retain only the login grant. No peer, invitation, transcript or session key is stored. */
final class PrivateChatGrant {
    static String resolve(Context app, String server, String account, String supplied) throws Exception {
        SharedPreferences prefs = app.getSharedPreferences("jimi_private_access", Context.MODE_PRIVATE);
        if (account.isEmpty()) {
            prefs.edit().clear().commit();
            return "";
        }
        URI uri = new URI(server);
        if (!("http".equals(uri.getScheme()) || "https".equals(uri.getScheme())) || uri.getHost() == null
                || uri.getUserInfo() != null || uri.getQuery() != null || uri.getFragment() != null
                || uri.getPort() == 0 || uri.getPort() > 65535 || !PrivateChatWire.validAccount(account)
                || okhttp3.HttpUrl.parse(server) == null || supplied.length() > 2048) throw new IllegalArgumentException();
        // 审阅说明：这是可跨启动保留的登录授权，密文绑定服务器和账号；不会保存消息、邀请或 TLS 会话密钥。
        String scope = "private-chat:" + server;
        if (!supplied.isEmpty()) {
            String wrapped = BackgroundMessages.encrypt(supplied, scope, account);
            if (!prefs.edit().putString("grant", wrapped).commit()) throw new IllegalStateException();
            return supplied;
        }
        String wrapped = prefs.getString("grant", "");
        if (wrapped.isEmpty()) return "";
        try {
            return BackgroundMessages.decrypt(wrapped, scope, account);
        } catch (Exception invalid) {
            // A different host/account or a rotated Android Keystore key cannot reuse this grant.
            prefs.edit().remove("grant").commit();
            return "";
        }
    }

    private PrivateChatGrant() {}
}
