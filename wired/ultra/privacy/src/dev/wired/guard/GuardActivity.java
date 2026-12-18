package dev.wired.guard;

import android.app.Activity;
import android.app.Dialog;
import android.content.Intent;
import android.content.pm.ApplicationInfo;
import android.content.pm.PackageInfo;
import android.content.pm.PackageManager;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.Insets;
import android.graphics.Paint;
import android.graphics.Typeface;
import android.graphics.drawable.ColorDrawable;
import android.graphics.drawable.Drawable;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.LayerDrawable;
import android.graphics.drawable.RippleDrawable;
import android.os.Bundle;
import android.text.TextUtils;
import android.view.Gravity;
import android.view.MotionEvent;
import android.view.View;
import android.view.Window;
import android.view.WindowInsets;
import android.view.WindowManager;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.LinkedBlockingQueue;
import java.util.concurrent.ThreadPoolExecutor;
import java.util.concurrent.TimeUnit;

import static android.view.ViewGroup.LayoutParams.MATCH_PARENT;
import static android.view.ViewGroup.LayoutParams.WRAP_CONTENT;

/** Exported launcher. There is no intent, link or saved-state route to a selected application. */
public final class GuardActivity extends Activity {
    private static final int WHITE = 0xFFF3F8FF, MUTED = 0xFFB7CAE4, ACCENT = 0xFF9FDBFF;
    private static final ExecutorService WORK = new ThreadPoolExecutor(0, 1, 15, TimeUnit.SECONDS,
            new LinkedBlockingQueue<>());
    private ContactShield shield;
    private LinearLayout list;
    private TextView result;
    private Dialog pending;
    private boolean busy;
    private volatile boolean resumed;
    private volatile int generation;

    private int dp(int value) {
        return Math.round(value * getResources().getDisplayMetrics().density);
    }

    private GradientDrawable rounded(int top, int bottom, int radius) {
        GradientDrawable drawable = new GradientDrawable(GradientDrawable.Orientation.TL_BR, new int[]{top, bottom});
        drawable.setCornerRadius(dp(radius));
        drawable.setStroke(Math.max(1, dp(1)), 0x29FFFFFF);
        return drawable;
    }

    private Drawable backdrop() {
        GradientDrawable glow = new GradientDrawable();
        glow.setGradientType(GradientDrawable.RADIAL_GRADIENT);
        glow.setGradientCenter(.92f, .04f);
        glow.setGradientRadius(dp(395));
        glow.setColors(new int[]{0x634990DF, 0x004590DF});
        return new LayerDrawable(new Drawable[]{
                new GradientDrawable(GradientDrawable.Orientation.TOP_BOTTOM, new int[]{0xFF10213C, 0xFF081021}),
                glow});
    }

    private LinearLayout box(boolean vertical, int padding) {
        LinearLayout view = new LinearLayout(this);
        view.setOrientation(vertical ? LinearLayout.VERTICAL : LinearLayout.HORIZONTAL);
        if (!vertical) view.setGravity(Gravity.CENTER_VERTICAL);
        int p = dp(padding);
        view.setPadding(p, p, p, p);
        return view;
    }

    private void append(LinearLayout parent, View child, int gap) {
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT);
        params.topMargin = dp(gap);
        parent.addView(child, params);
    }

    private void expand(LinearLayout parent, View child, int start) {
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(0, WRAP_CONTENT, 1);
        params.setMarginStart(dp(start));
        parent.addView(child, params);
    }

    private TextView text(String value, int size, int color, boolean bold) {
        TextView view = new TextView(this);
        view.setText(value);
        view.setTextSize(size);
        view.setTextColor(color);
        view.setIncludeFontPadding(false);
        view.setLineSpacing(dp(3), 1);
        if (bold) view.setTypeface(Typeface.create("sans-serif-medium", Typeface.NORMAL));
        return view;
    }

    private void action(View view, Drawable fill, View.OnClickListener click) {
        view.setFilterTouchesWhenObscured(true);
        view.setBackground(new RippleDrawable(android.content.res.ColorStateList.valueOf(0x33FFFFFF), fill, null));
        view.setFocusable(true);
        view.setOnClickListener(click);
    }

    private TextView button(String label, boolean primary, View.OnClickListener click) {
        TextView view = text(label, 14, primary ? 0xFF0B2845 : ACCENT, true);
        view.setGravity(Gravity.CENTER);
        view.setMinHeight(dp(48));
        view.setPadding(dp(14), dp(8), dp(14), dp(8));
        action(view, primary ? rounded(0xFFB3E6FF, 0xFF89C9FF, 24)
                : rounded(0x284495DA, 0x1868AAC8, 24), click);
        return view;
    }

    private static void secure(Window window) {
        window.addFlags(WindowManager.LayoutParams.FLAG_SECURE);
        window.setHideOverlayWindows(true);
    }

    private static boolean obscured(MotionEvent event) {
        return (event.getFlags() & (MotionEvent.FLAG_WINDOW_IS_OBSCURED
                | MotionEvent.FLAG_WINDOW_IS_PARTIALLY_OBSCURED)) != 0;
    }

    @Override public boolean dispatchTouchEvent(MotionEvent event) {
        return obscured(event) || super.dispatchTouchEvent(event);
    }

    @Override protected void onCreate(Bundle state) {
        super.onCreate(state);
        shield = new ContactShield(this);
        Window window = getWindow();
        secure(window);
        window.setDecorFitsSystemWindows(false);
        window.setStatusBarColor(Color.TRANSPARENT);
        window.setNavigationBarColor(Color.TRANSPARENT);
        window.setNavigationBarContrastEnforced(false);
        LinearLayout root = box(true, 0);
        root.setBackground(backdrop());
        root.setOnApplyWindowInsetsListener((view, insets) -> {
            Insets bars = insets.getInsets(WindowInsets.Type.systemBars() | WindowInsets.Type.displayCutout());
            view.setPadding(bars.left + dp(18), bars.top + dp(10), bars.right + dp(18), bars.bottom);
            return insets;
        });

        LinearLayout bar = box(false, 0);
        View back = new View(this) {
            private final Paint pen = new Paint(Paint.ANTI_ALIAS_FLAG);
            @Override protected void onDraw(Canvas canvas) {
                pen.setColor(WHITE);
                pen.setStrokeWidth(dp(2));
                pen.setStrokeCap(Paint.Cap.ROUND);
                canvas.drawLine(dp(27), dp(16), dp(19), dp(24), pen);
                canvas.drawLine(dp(19), dp(24), dp(27), dp(32), pen);
            }
        };
        back.setContentDescription("返回");
        action(back, rounded(0x19FFFFFF, 0x08FFFFFF, 24), v -> finish());
        bar.addView(back, dp(48), dp(48));
        expand(bar, text("Jimi 隐私", 19, WHITE, true), 14);
        append(root, bar, 0);

        ScrollView scroll = new ScrollView(this);
        scroll.setVerticalScrollBarEnabled(false);
        LinearLayout content = box(true, 0);
        content.setPadding(0, 0, 0, dp(22));
        scroll.addView(content, MATCH_PARENT, WRAP_CONTENT);
        root.addView(scroll, new LinearLayout.LayoutParams(MATCH_PARENT, 0, 1));

        LinearLayout hero = box(true, 18);
        hero.setBackground(rounded(0x24C9E9FF, 0x0DB6D5FF, 26));
        LinearLayout heading = box(false, 0);
        ImageView mark = new ImageView(this);
        mark.setImageDrawable(getApplicationInfo().loadIcon(getPackageManager()));
        heading.addView(mark, dp(48), dp(48));
        expand(heading, text("通讯录保护", 24, WHITE, true), 12);
        append(hero, heading, 0);
        append(hero, text("限制后，应用通常会在查询通讯录时收到空列表。已缓存或单独分享的联系人仍可能可见。", 15, WHITE, false), 15);
        append(content, hero, 22);
        result = text("", 14, ACCENT, true);
        result.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        result.setVisibility(View.GONE);
        append(content, result, 16);
        append(content, text("应用", 18, WHITE, true), 24);
        list = box(true, 0);
        append(content, list, 0);
        append(content, text("只列出已获通讯录权限的独立第三方应用，排除系统和关键应用。确认操作后才会请求 Magisk 授权。卸载 Jimi 隐私前请先恢复。", 13, MUTED, false), 18);
        setContentView(root);
    }

    @Override protected void onResume() {
        super.onResume();
        resumed = true;
        if (!busy) refresh();
    }

    private void invalidateReview() {
        generation++;
        if (pending != null) pending.dismiss();
        pending = null;
    }

    @Override protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        invalidateReview();
        if (resumed && !busy) refresh();
    }

    @Override protected void onPause() {
        resumed = false;
        if (pending != null) invalidateReview();
        super.onPause();
    }

    @Override protected void onStop() {
        invalidateReview();
        super.onStop();
    }

    private static final class Row {
        final ContactShield.Target target;
        final String name;
        final Drawable icon;

        Row(ContactShield.Target target, PackageManager pm) {
            this.target = target;
            String label;
            Drawable image;
            try {
                ApplicationInfo app = pm.getApplicationInfo(target.pkg, 0);
                label = app.loadLabel(pm).toString().replaceAll("[\\p{Cc}\\p{Cf}\\p{Zl}\\p{Zp}]", "").trim();
                image = app.loadIcon(pm);
            } catch (PackageManager.NameNotFoundException | RuntimeException invalidResource) {
                label = target.pkg;
                image = pm.getDefaultActivityIcon();
            }
            name = label.isEmpty() ? target.pkg : label.substring(0, Math.min(label.length(), 64));
            icon = image;
        }
    }

    private void refresh() {
        int ticket = ++generation;
        list.removeAllViews();
        append(list, text("正在检查应用权限…", 14, MUTED, false), 14);
        WORK.execute(() -> {
            List<Row> rows = new ArrayList<>();
            PackageManager pm = getPackageManager();
            try {
                for (PackageInfo info : pm.getPackagesHoldingPermissions(
                        new String[]{android.Manifest.permission.READ_CONTACTS}, 0)) {
                    if (!resumed || generation != ticket) return;
                    ContactShield.Target target = shield.review(info.packageName);
                    if (target != null) rows.add(new Row(target, pm));
                }
                rows.sort((a, b) -> a.target.restore == b.target.restore
                        ? a.name.compareToIgnoreCase(b.name) : a.target.restore ? -1 : 1);
                runOnUiThread(() -> {
                    if (!resumed || generation != ticket) return;
                    list.removeAllViews();
                    if (rows.isEmpty()) append(list, text("暂无可操作的应用", 15, MUTED, false), 16);
                    for (Row row : rows) append(list, item(row, ticket), 10);
                });
            } catch (RuntimeException unavailable) {
                runOnUiThread(() -> {
                    if (!resumed || generation != ticket) return;
                    list.removeAllViews();
                    append(list, button("读取失败，点此重试", false, v -> refresh()), 12);
                });
            }
        });
    }

    private LinearLayout item(Row row, int ticket) {
        LinearLayout card = box(false, 13);
        card.setBackground(rounded(0x19D2EDFF, 0x0BDBE9FF, 22));
        ImageView icon = new ImageView(this);
        icon.setImageDrawable(row.icon);
        card.addView(icon, dp(40), dp(40));
        LinearLayout details = box(true, 0);
        details.setPadding(0, 0, dp(8), 0);
        TextView name = text(row.name, 16, WHITE, true);
        name.setSingleLine();
        name.setEllipsize(TextUtils.TruncateAt.END);
        append(details, name, 0);
        TextView pkg = text(row.target.pkg, 12, MUTED, false);
        pkg.setSingleLine();
        pkg.setEllipsize(TextUtils.TruncateAt.MIDDLE);
        append(details, pkg, 5);
        expand(card, details, 11);
        card.addView(button(row.target.restore ? "恢复" : "限制", false, v -> review(row, ticket)));
        return card;
    }

    private void review(Row row, int ticket) {
        if (!resumed || !hasWindowFocus() || generation != ticket || busy || pending != null) return;
        Dialog dialog = new Dialog(this) {
            @Override public boolean dispatchTouchEvent(MotionEvent event) {
                if (!obscured(event)) return super.dispatchTouchEvent(event);
                dismiss();
                return true;
            }
        };
        dialog.requestWindowFeature(Window.FEATURE_NO_TITLE);
        Window window = dialog.getWindow();
        secure(window);
        window.setBackgroundDrawable(new ColorDrawable(Color.TRANSPARENT));
        window.setDimAmount(.56f);
        boolean restore = row.target.restore;
        LinearLayout sheet = box(true, 22);
        sheet.setBackground(rounded(0xFF213C61, 0xFF101F37, 26));
        append(sheet, text(restore ? "恢复读取通讯录？" : "限制读取通讯录？", 21, WHITE, true), 0);
        append(sheet, text(row.name, 16, WHITE, true), 18);
        append(sheet, text(row.target.pkg, 14, ACCENT, false), 5);
        append(sheet, text(restore
                ? "核对本机记录后，允许这个应用再次读取通讯录。"
                : "此应用的通讯录权限将保留，部分功能可能受影响。你可以随时回来恢复。", 15, WHITE, false), 16);
        CharSequence guard = getApplicationInfo().loadLabel(getPackageManager());
        append(sheet, text("如 Magisk 提示授权，请核对「" + guard
                + "」。超级用户权限适用于整个守护组件，包括性能调度。通讯录保护不读取或上传联系人。", 13, MUTED, false), 12);
        LinearLayout actions = box(false, 0);
        expand(actions, button("取消", false, v -> dialog.dismiss()), 0);
        TextView approve = button(restore ? "确认恢复" : "确认限制", true, v -> {
            if (!resumed || generation != ticket || pending != dialog || busy
                    || !window.getDecorView().hasWindowFocus()) return;
            busy = true;
            pending = null;
            dialog.dismiss();
            result.setText("正在核对系统策略…");
            result.setVisibility(View.VISIBLE);
            list.removeAllViews();
            WORK.execute(() -> {
                String message = shield.confirm(row.target, () -> resumed && generation == ticket);
                runOnUiThread(() -> {
                    busy = false;
                    if (isFinishing() || isDestroyed()) return;
                    result.setText(message);
                    if (resumed) refresh();
                });
            });
        });
        // Do not let a rapid second tap on the list also approve the new dialog.
        approve.setEnabled(false);
        approve.postDelayed(() -> approve.setEnabled(true), 400);
        expand(actions, approve, 10);
        append(sheet, actions, 22);
        ScrollView scroll = new ScrollView(this);
        scroll.addView(sheet);
        dialog.setContentView(scroll);
        dialog.setOnDismissListener(d -> { if (pending == dialog) pending = null; });
        pending = dialog;
        dialog.show();
        int width = getWindowManager().getCurrentWindowMetrics().getBounds().width();
        window.setLayout(Math.min(dp(440), width - dp(32)), WRAP_CONTENT);
    }
}
