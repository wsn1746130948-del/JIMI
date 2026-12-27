// 维护说明（职责与约束）
// Flutter 主程序与原生密聊 Activity 的边界，协调发起、接受、打开和关闭。
// 页面退出、引擎断开与账号切换都可能早于异步操作完成，需要以当前会话标识判断结果。

package com.jimi.updatenative;

import android.app.Activity;
import android.app.KeyguardManager;
import android.content.Context;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import java.util.Collections;
import java.util.HashMap;
import java.util.Map;

/** Main-thread owner of one foreground relay connection; never holds a message history. */
final class PrivateChatHost {
    private final Context app;
    private Activity activity;
    private boolean foreground;
    private String account = "";
    private String server = "", credential = "";
    private String nickname = "";
    private Map<String, String> friends = Collections.emptyMap();
    private PrivateChatRelay relay;
    private int generation;
    private Room room;
    private boolean grantNoticeShown;

    PrivateChatHost(Context context) {
        app = context.getApplicationContext();
    }

    void attach(Activity value) {
        activity = value;
        foreground = value != null && !value.isFinishing() && !value.isDestroyed();
        syncEndpoint();
    }

    // 审阅说明：打开受保护的密聊 Activity 也会停止 Flutter Activity，不能因此误断正在切入的会话。
    void stopped(Activity value) {
        if (value != activity) return;
        foreground = false;
        // Opening the protected Activity stops Flutter's Activity too.
        if (room == null || !PrivateChatActivity.isOpeningOrVisible()) stopEndpoint();
    }

    void detach() {
        activity = null;
        foreground = false;
        stopEndpoint();
    }

    void dispose() {
        account = nickname = server = credential = "";
        friends = Collections.emptyMap();
        detach();
    }

    void changingScope(String base, String owner) {
        if (!account.equals(owner) || !server.equals(base)) disposeConfig();
    }

    // 审阅说明：清空账号、服务器、凭据和好友快照后关闭传输；不同账号不共享会话对象。
    private void disposeConfig() {
        account = nickname = server = credential = "";
        grantNoticeShown = false;
        friends = Collections.emptyMap();
        stopEndpoint();
    }

    Map<String, Object> configure(String base, String owner, String label, Map<?, ?> members, String grant) {
        if (owner == null || (!owner.isEmpty() && !PrivateChatWire.validAccount(owner))
                || label == null || members == null) return result("invalid_arguments");
        if (owner.isEmpty()) {
            disposeConfig();
            return result(null);
        }
        if (grant == null || grant.isEmpty()) {
            disposeConfig();
            return result("credential_required");
        }
        Map<String, String> permitted = new HashMap<>();
        for (Map.Entry<?, ?> item : members.entrySet()) {
            if (!(item.getKey() instanceof String) || !(item.getValue() instanceof String)) continue;
            String id = (String) item.getKey();
            if (!id.equals(owner) && PrivateChatWire.validAccount(id))
                permitted.put(id, displayName((String) item.getValue(), id));
        }
        // 账号、线路或凭据改变时重建传输。仅昵称或好友列表变化时更新现有会话，
        // 但当前对方已不在好友集合中就主动离开，避免沿用上次同步的联系权限。
        boolean changed = !owner.equals(account) || !base.equals(server) || !grant.equals(credential);
        if (changed) {
            grantNoticeShown = false;
            stopEndpoint();
        }
        account = owner;
        server = base;
        credential = grant;
        nickname = displayName(label, owner);
        boolean changedFriends = !permitted.equals(friends);
        friends = permitted;
        if (room != null && !friends.containsKey(room.peer)) room.leave();
        if (relay != null && changedFriends) relay.setFriends(permitted.keySet());
        syncEndpoint();
        return result(null);
    }

    Map<String, Object> invite(String peer) {
        if (!canPrompt()) return result("activity_unavailable");
        if (!friends.containsKey(peer) || account.isEmpty()) return result("not_friend");
        if (room != null || PrivateChatActivity.isOpeningOrVisible()) return result("busy");
        syncEndpoint();
        if (relay == null) return result("relay_unavailable");
        if (relay.credentialRejected()) return result("credential_required");
        // 先确认本机等待窗口可以打开，再发送邀请。WAITING 只表示本机在等对方，
        // 接收端同意后还有核验阶段。是否可发送内容由下方 onState 的 ready 回调决定。
        if (!open(peer, PrivateChatActivity.Phase.WAITING)) return result("activity_unavailable");
        relay.invite(peer);
        return result(null);
    }

    private static String displayName(String value, String fallback) {
        return value != null && !value.isEmpty() && value.length() <= 128
                && value.codePoints().noneMatch(Character::isISOControl) ? value : fallback;
    }

    private static Map<String, Object> result(String failure) {
        Map<String, Object> result = new HashMap<>();
        result.put("available", failure == null);
        if (failure != null) result.put("reason", failure);
        return result;
    }

    private boolean canPrompt() {
        KeyguardManager keyguard = (KeyguardManager) app.getSystemService(Context.KEYGUARD_SERVICE);
        return foreground && activity != null && !activity.isFinishing() && !activity.isDestroyed()
                && activity.hasWindowFocus() && (keyguard == null || !keyguard.isKeyguardLocked());
    }

    private void syncEndpoint() {
        if (account.isEmpty() || friends.isEmpty()) { stopEndpoint(); return; }
        if (!foreground || activity == null || relay != null) return;
        // 审阅说明：每个 relay 固定一代回调；旧 relay 即使迟到返回也无法操作新会话。
        int epoch = ++generation;
        relay = new PrivateChatRelay(app, server, account, credential, friends.keySet(), new PrivateChatRelay.Listener() {
            public void onState(String phase, String peer, String sas) {
                if (epoch != generation) return;
                if ("incoming".equals(phase)) {
                    if (room == null && canPrompt() && friends.containsKey(peer))
                        open(peer, PrivateChatActivity.Phase.INVITED);
                // 对方退出后中继会回到 idle，此时应关闭本地窗口并释放 room。排查再次发起提示忙时，
                // 同时检查 room、正在打开的 Activity 和中继状态，单独隐藏界面并不会释放占用。
                } else if ("idle".equals(phase)) {
                    finishRoom("会话已结束");
                } else if (room != null && room.peer.equals(peer)) {
                    if ("verify".equals(phase)) room.show(PrivateChatActivity.Phase.VERIFY, sas);
                    else if ("ready".equals(phase)) room.show(PrivateChatActivity.Phase.ACTIVE, "");
                }
            }

            public void onMessage(String text) {
                onTextBytes(text.getBytes(StandardCharsets.UTF_8));
            }

            // 同一代仍有接收窗口时才交付。销毁或重连期间迟到的字节由当前回调清空，
            // 避免转入普通聊天缓存。下方图片回调遵循同一规则。
            public void onTextBytes(byte[] utf8) {
                if (epoch == generation && room != null) room.deliver(utf8, false);
                else Arrays.fill(utf8, (byte) 0);
            }

            public void onPhoto(byte[] jpeg) {
                if (epoch == generation && room != null) room.deliver(jpeg, true);
                else Arrays.fill(jpeg, (byte) 0);
            }

            public void onError(String message) {
                if (epoch == generation && room != null) {
                    finishRoom(message);
                    if (relay != null) relay.leave();
                } else if (epoch == generation && foreground && activity != null && relay != null
                        && relay.credentialRejected() && !grantNoticeShown) {
                    grantNoticeShown = true;
                    android.widget.Toast.makeText(activity,
                            "要继续接收密聊邀请，请打开好友详情中的「临时加密聊天」并验证账号。",
                            android.widget.Toast.LENGTH_LONG).show();
                }
            }
        });
        relay.start();
    }

    private boolean open(String peer, PrivateChatActivity.Phase phase) {
        Room next = new Room(peer, phase);
        room = next;
        if (PrivateChatActivity.open(activity, next)) return true;
        room = null;
        return false;
    }

    // 审阅说明：先断开当前 room 引用再通知界面关闭，避免界面 leave 回调重入旧 room。
    private void finishRoom(String reason) {
        Room old = room;
        room = null;
        if (old != null) {
            PrivateChatActivity.cancelPending(old);
            old.show(PrivateChatActivity.Phase.CLOSED, reason);
        }
        if (!foreground && relay != null) stopEndpoint();
    }

    // 审阅说明：传输代次先失效，再关闭房间和 relay；后台不保留临时聊天连接。
    private void stopEndpoint() {
        generation++;
        PrivateChatRelay old = relay;
        relay = null;
        finishRoom("临时加密聊天已结束");
        if (old != null) old.close();
    }

    private final class Room implements PrivateChatActivity.Session {
        final String peer, self = account, selfName = nickname, otherName;
        PrivateChatActivity.Phase phase;
        String detail = "";
        PrivateChatActivity.Listener listener;

        Room(String peer, PrivateChatActivity.Phase phase) {
            this.peer = peer;
            this.phase = phase;
            otherName = friends.get(peer);
        }

        public String myNickname() { return selfName; }
        public String myAccount() { return self; }
        public String peerName() { return otherName + "（" + peer + "）"; }
        public void observe(PrivateChatActivity.Listener value) {
            listener = value;
            if (value != null) value.onState(phase, detail);
        }
        void show(PrivateChatActivity.Phase next, String value) {
            phase = next;
            detail = value == null ? "" : value;
            if (listener != null) listener.onState(next, detail);
            if (next == PrivateChatActivity.Phase.CLOSED) listener = null;
        }
        // 审阅说明：只有当前活动会话把字节所有权交给界面；无接收者时立即擦除缓冲。
        void deliver(byte[] content, boolean photo) {
            if (phase != PrivateChatActivity.Phase.ACTIVE || listener == null) {
                Arrays.fill(content, (byte) 0);
            } else if (photo) listener.onPhoto(false, content);
            else listener.onText(false, content);
        }
        public void accept() {
            if (room != this || phase != PrivateChatActivity.Phase.INVITED) return;
            show(PrivateChatActivity.Phase.WAITING, "");
            relay.accept();
        }
        public void confirm() {
            if (room != this || phase != PrivateChatActivity.Phase.VERIFY) return;
            show(PrivateChatActivity.Phase.CONFIRMED_WAIT, detail);
            relay.verify();
        }
        public boolean supportsPhotos() {
            return room == this && phase == PrivateChatActivity.Phase.ACTIVE && relay != null && relay.supportsPhotos();
        }
        public boolean sendText(byte[] utf8) {
            return room == this && phase == PrivateChatActivity.Phase.ACTIVE && relay != null && relay.sendTextBytes(utf8);
        }
        public boolean sendPhoto(byte[] jpeg) {
            return supportsPhotos() && relay.sendPhoto(jpeg);
        }
        public void leave() {
            if (room != this) return;
            PrivateChatRelay endpoint = relay;
            if (endpoint != null) endpoint.leave();
            finishRoom("会话已结束");
        }
    }
}
