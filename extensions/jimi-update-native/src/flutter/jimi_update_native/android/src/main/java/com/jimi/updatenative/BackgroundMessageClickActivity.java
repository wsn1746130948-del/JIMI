// 维护说明（职责与约束）
// 通知点击的短生命周期入口，把目标会话交给主程序并结束自身。
// 点击信息应与当前账号对应，避免旧账号通知把新账号带入错误会话。

package com.jimi.updatenative;

import android.app.Activity;
import android.content.ComponentName;
import android.content.Intent;
import android.content.pm.ActivityInfo;
import android.content.pm.PackageManager;
import android.os.Bundle;

/** A notification entry can start a cold app or deliver to its existing task. */
public final class BackgroundMessageClickActivity extends Activity {
    @Override protected void onCreate(Bundle state) {
        super.onCreate(state);
        try {
            Intent click = getIntent();
            String account = click.getStringExtra("account"), conversation = click.getStringExtra("conversation_id");
            String base = click.getStringExtra("base_url");
            // 审阅说明：只有点击中的服务器与账号仍匹配当前配置才保存待导航会话，旧通知不污染新账号。
            synchronized (BackgroundMessages.LOCK) {
                if (account != null && account.equals(BackgroundMessages.prefs(this).getString("phone", "")) && conversation != null
                        && base != null && base.equals(BackgroundMessages.prefs(this).getString("base_url", "")))
                    BackgroundMessages.prefs(this).edit().putString("click_account", account)
                            .putString("click_base_url", base)
                            .putString("click_conversation", conversation).putBoolean("click_group", click.getBooleanExtra("group", false)).commit();
            }
            ActivityInfo launcher = getPackageManager().getActivityInfo(new ComponentName(this, LauncherEntryActivity.class), PackageManager.GET_META_DATA);
            String target = launcher.metaData == null ? null : launcher.metaData.getString("com.jimi.launcher.targetActivity");
            if (target != null) startActivity(new Intent(Intent.ACTION_MAIN).setComponent(new ComponentName(getPackageName(), target))
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_SINGLE_TOP | Intent.FLAG_ACTIVITY_CLEAR_TOP)
                    .putExtra(BackgroundMessages.CLICK, true));
        } catch (RuntimeException | PackageManager.NameNotFoundException unavailable) {
            // Saved navigation remains available after the next normal launch.
        } finally { finish(); }
    }
}
