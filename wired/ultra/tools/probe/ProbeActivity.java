package dev.wired.testprobe;

import android.Manifest;
import android.app.Activity;
import android.app.AppOpsManager;
import android.content.pm.PackageManager;
import android.database.Cursor;
import android.net.Uri;
import android.os.Bundle;
import android.provider.CalendarContract;
import android.provider.ContactsContract;
import android.view.MotionEvent;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

import java.util.Arrays;

/** No permission prompts, caller-selected queries, row access, storage or logging. */
public final class ProbeActivity extends Activity {
    private enum Test {
        CONTACTS("通讯录", Manifest.permission.READ_CONTACTS, AppOpsManager.OPSTR_READ_CONTACTS,
                ContactsContract.Contacts.CONTENT_URI),
        CALENDAR("日历", Manifest.permission.READ_CALENDAR, AppOpsManager.OPSTR_READ_CALENDAR,
                CalendarContract.Events.CONTENT_URI);

        final String title, permission, op;
        final Uri uri;
        Test(String title, String permission, String op, Uri uri) {
            this.title = title;
            this.permission = permission;
            this.op = op;
            this.uri = uri;
        }
    }

    private volatile int generation;
    private volatile boolean active, focused;
    private TextView states, result;
    private Button run;

    private TextView label(LinearLayout parent, String text, int size, int color) {
        TextView label = new TextView(this);
        label.setText(text);
        label.setTextColor(color);
        label.setTextSize(size);
        label.setSaveEnabled(false);
        label.setPadding(0, 24, 0, 24);
        parent.addView(label);
        return label;
    }

    @Override protected void onCreate(Bundle state) {
        super.onCreate(state);
        setRecentsScreenshotEnabled(false);
        ScrollView page = new ScrollView(this);
        page.setBackgroundColor(0xFF0E2333);
        LinearLayout panel = new LinearLayout(this);
        panel.setOrientation(LinearLayout.VERTICAL);
        int pad = Math.round(24 * getResources().getDisplayMetrics().density);
        panel.setPadding(pad, pad, pad, pad);
        page.addView(panel);
        label(panel, "隐私验证", 27, 0xFFF4FAFF);
        states = label(panel, "", 17, 0xFFABDCF7);
        label(panel, "仅验证已授权且策略为 ignore 的项目。查询条件固定为空，只检查行数与两个虚拟列名。", 15, 0xFFBCD0DF);
        run = new Button(this);
        run.setText("验证空游标");
        run.setFilterTouchesWhenObscured(true);
        run.setOnClickListener(v -> verify());
        panel.addView(run);
        result = label(panel, "", 17, 0xFF8CECCC);
        setContentView(page);
    }

    @Override public boolean dispatchTouchEvent(MotionEvent event) {
        return (event.getFlags() & (MotionEvent.FLAG_WINDOW_IS_OBSCURED
                | MotionEvent.FLAG_WINDOW_IS_PARTIALLY_OBSCURED)) != 0 || super.dispatchTouchEvent(event);
    }

    @Override public void onWindowFocusChanged(boolean focus) {
        super.onWindowFocusChanged(focus);
        focused = focus;
    }

    @Override protected void onResume() {
        super.onResume();
        active = true;
        result.setText("");
        run.setEnabled(true);
        showStatus();
    }

    @Override protected void onPause() {
        active = false;
        generation++;
        super.onPause();
    }

    private boolean granted(Test test) {
        return checkSelfPermission(test.permission) == PackageManager.PERMISSION_GRANTED;
    }

    private int mode(Test test) {
        try {
            return getSystemService(AppOpsManager.class).unsafeCheckOpRawNoThrow(
                    test.op, android.os.Process.myUid(), getPackageName());
        } catch (RuntimeException unavailable) {
            return -1;
        }
    }

    private void showStatus() {
        StringBuilder text = new StringBuilder();
        for (Test test : Test.values()) {
            if (text.length() != 0) text.append("\n");
            int state = mode(test);
            text.append(test.title).append(granted(test) ? "  已授权" : "  未授权")
                    .append("  AppOps ").append(state == AppOpsManager.MODE_IGNORED ? "ignore"
                    : state == AppOpsManager.MODE_ALLOWED ? "allow" : "未确认");
        }
        states.setText(text);
    }

    private boolean allowedToTest(Test test, int ticket) {
        return active && focused && ticket == generation && granted(test)
                && mode(test) == AppOpsManager.MODE_IGNORED;
    }

    private String probe(Test test, int ticket) {
        String[] synthetic = {"wired_probe_first", "wired_probe_second"};
        if (!allowedToTest(test, ticket)) return "跳过，未查询";
        // The explicit projection exercises ContentProvider.Transport's empty MatrixCursor.
        // Even on a policy race the predicate is unsatisfiable and no real columns are requested.
        try (Cursor cursor = getContentResolver().query(test.uri, synthetic.clone(),
                "_id = ? AND 0 = 1", new String[]{"-1"}, null)) {
            if (cursor == null) return "未返回游标";
            boolean empty = cursor.getCount() == 0;
            boolean columns = Arrays.equals(cursor.getColumnNames(), synthetic);
            if (!allowedToTest(test, ticket)) return "策略变化，结果无效";
            return empty && columns ? "通过 · 0 行 · 2 个虚拟列名保留" : "未通过空游标检查";
        } catch (SecurityException denied) {
            return "访问被拒绝，未返回空游标";
        } catch (RuntimeException unavailable) {
            return "系统未返回预期的空游标";
        }
    }

    private void verify() {
        if (!active || !focused || !run.isEnabled()) return;
        run.setEnabled(false);
        int ticket = ++generation;
        new Thread(() -> {
            StringBuilder lines = new StringBuilder();
            for (Test test : Test.values()) {
                if (ticket != generation) return;
                lines.append(test.title).append("  ").append(probe(test, ticket)).append('\n');
            }
            runOnUiThread(() -> {
                if (!active || ticket != generation) return;
                showStatus();
                result.setText(lines);
                run.setEnabled(true);
            });
        }, "PrivacyProbe").start();
    }
}
