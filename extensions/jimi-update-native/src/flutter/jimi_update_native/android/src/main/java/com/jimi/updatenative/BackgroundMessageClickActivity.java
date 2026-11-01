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
