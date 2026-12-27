// 维护说明（职责与约束）
// 系统启动后的后台收信恢复入口；仅恢复用户已经启用的状态，不代替登录或申请权限。
// 广播回调应快速返回，持续网络工作交给消息服务。

package com.jimi.updatenative;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;

/** Restore only the user's enabled receiver, subject to Android/OEM policy. */
public final class BackgroundMessageBootReceiver extends BroadcastReceiver {
    // 审阅说明：仅在系统启动或本应用替换后尝试恢复；权限、启用和暂停状态仍由 start 统一判定。
    @Override public void onReceive(Context context, Intent intent) {
        String action = intent.getAction();
        if (Intent.ACTION_BOOT_COMPLETED.equals(action) || Intent.ACTION_MY_PACKAGE_REPLACED.equals(action))
            BackgroundMessages.start(context);
    }
}
