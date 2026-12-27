package com.jimi.updatenative;

import android.app.Activity;
import android.content.Intent;
import android.os.Bundle;
import android.view.WindowManager;
import android.widget.TextView;

/** Select outside the vault and require fresh authorization before sending. */
public final class SecureGroupFilePicker extends Activity {
    private String ticket;
    @Override protected void onCreate(Bundle state) {
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_SECURE);
        super.onCreate(state);
        ticket = getIntent().getStringExtra("ticket");
        if (!SecureGroupFiles.accepts(ticket)) { finish(); return; }
        TextView hint = new TextView(this);
        hint.setText("选择完成后，请重新验证并在原群点击附件发送。");
        setContentView(hint);
        if (state == null) {
            Intent chooser = new Intent(Intent.ACTION_OPEN_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE)
                    .setType("*/*").addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
            try { startActivityForResult(chooser, 1); }
            catch (RuntimeException unavailable) { SecureGroupFiles.cancel(ticket); finish(); }
        }
    }
    @Override protected void onActivityResult(int request, int result, Intent data) {
        super.onActivityResult(request,result,data);
        if (request != 1 || result != RESULT_OK || data == null || data.getData() == null) {
            SecureGroupFiles.cancel(ticket);
            finish(); return;
        }
        new Thread(() -> {
            boolean success = SecureGroupFiles.stage(getApplicationContext(), ticket, data.getData());
            runOnUiThread(() -> {
                android.widget.Toast.makeText(this, success ? "请重新进入原加密群并点击附件发送"
                        : "无法读取附件，支持最大 31 MiB", android.widget.Toast.LENGTH_LONG).show();
                finish();
            });
        }, "vault-select-file").start();
    }
}
