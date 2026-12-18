package dev.wired.guard;

import android.animation.ValueAnimator;
import android.app.Activity;
import android.app.Dialog;
import android.content.Intent;
import android.net.Uri;
import android.provider.Settings;
import android.content.pm.ApplicationInfo;
import dev.wired.guard.ContactShield.Group;
import dev.wired.guard.ContactShield.Target;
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
import android.view.animation.PathInterpolator;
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
    private LinearLayout list, tabs;
    private ScrollView scroll;
    private TextView title;
    private List<Row> apps = new ArrayList<>();
    private int page;
    private Group category;
    private String selectedPackage;
    private boolean loading;
    private TextView result;
    private Dialog pending;
    private boolean busy;
    private volatile boolean resumed;
    private volatile int generation;
    private static final PathInterpolator EASE = new PathInterpolator(.18f, .78f, .18f, 1f);

    private void reveal(View view, int x, int y) {
        view.animate().cancel();
        boolean animate = ValueAnimator.areAnimatorsEnabled();
        view.setTranslationX(animate ? dp(x) : 0);
        view.setTranslationY(animate ? dp(y) : 0);
        view.setAlpha(animate ? .78f : 1f);
        if (animate) {
            view.animate().translationX(0).translationY(0).alpha(1f)
                    .setDuration(220).setInterpolator(EASE).start();
        }
    }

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
        action(back, rounded(0x19FFFFFF, 0x08FFFFFF, 24), v -> navigateBack());
        bar.addView(back, dp(48), dp(48));
        title = text("Jimi 隐私", 19, WHITE, true);
        title.setSingleLine();
        title.setEllipsize(TextUtils.TruncateAt.END);
        expand(bar, title, 12);
        bar.addView(button("系统权限", false, v -> system("android.intent.action.MANAGE_PERMISSIONS", null)));
        append(root, bar, 0);
        tabs = box(false, 3);
        tabs.setBackground(rounded(0x1DFFFFFF, 0x08FFFFFF, 26));
        append(root, tabs, 16);
        result = text("", 14, ACCENT, true);
        result.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        result.setVisibility(View.GONE);
        append(root, result, 12);
        scroll = new ScrollView(this);
        scroll.setVerticalScrollBarEnabled(false);
        list = box(true, 0);
        list.setPadding(0, 0, 0, dp(26));
        scroll.addView(list, MATCH_PARENT, WRAP_CONTENT);
        root.addView(scroll, new LinearLayout.LayoutParams(MATCH_PARENT, 0, 1));
        setContentView(root);
        renderTabs();
        if (state == null) {
            reveal(bar, 0, 10);
            reveal(tabs, 0, 16);
            reveal(scroll, 0, 24);
        }
    }

    private void system(String action, String pkg) {
        if (!resumed || !hasWindowFocus() || busy || pending != null) return;
        try {
            Intent intent = new Intent(action);
            intent.setPackage("android.intent.action.MANAGE_PERMISSIONS".equals(action)
                    ? "com.android.permissioncontroller" : "com.android.settings");
            if (pkg != null) intent.setData(Uri.fromParts("package", pkg, null));
            startActivity(intent);
        } catch (RuntimeException restricted) {
            try {
                startActivity(new Intent(Settings.ACTION_PRIVACY_SETTINGS).setPackage("com.android.settings"));
            } catch (RuntimeException unavailable) {
                result.setText("请从系统设置的隐私页面管理");
                result.setVisibility(View.VISIBLE);
            }
        }
    }

    private void navigateBack() {
        if (category != null || selectedPackage != null) navigate(page, null, null);
        else {
            finish();
            if (ValueAnimator.areAnimatorsEnabled()) {
                overridePendingTransition(android.R.anim.fade_in, android.R.anim.fade_out);
            }
        }
    }

    @Override public void onBackPressed() { navigateBack(); }

    private void navigate(int tab, Group group, String pkg) {
        if (busy || pending != null) return;
        int direction = Integer.compare(tab, page);
        if (direction == 0) {
            if (group != null || pkg != null) direction = 1;
            else if (category != null || selectedPackage != null) direction = -1;
        }
        page = tab;
        category = group;
        selectedPackage = pkg;
        result.setVisibility(View.GONE);
        scroll.scrollTo(0, 0);
        renderTabs();
        if (!loading) render();
        if (direction != 0) {
            if (scroll.getLayoutDirection() == View.LAYOUT_DIRECTION_RTL) direction = -direction;
            reveal(scroll, direction * 22, 0);
        }
    }

    private void renderTabs() {
        tabs.removeAllViews();
        String[] names = {"按权限", "按应用", "恢复记录"};
        for (int i = 0; i < names.length; i++) {
            final int tab = i;
            TextView choice = button(names[i], page == i, v -> navigate(tab, null, null));
            choice.setSelected(page == i);
            choice.setPadding(dp(2), dp(6), dp(2), dp(6));
            if (page != i) choice.setBackground(null);
            expand(tabs, choice, 0);
        }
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
        category = null;
        selectedPackage = null;
        if (resumed && !busy) refresh();
    }

    @Override protected void onPause() {
        resumed = false;
        scroll.animate().cancel();
        scroll.setTranslationX(0);
        scroll.setTranslationY(0);
        scroll.setAlpha(1f);
        if (pending != null) invalidateReview();
        super.onPause();
    }

    @Override protected void onStop() {
        invalidateReview();
        super.onStop();
    }

    private static final class Row {
        final List<Target> targets;
        final String pkg;
        final String name;
        final Drawable icon;

        Row(List<Target> targets, PackageManager pm) {
            this.targets = targets;
            pkg = targets.get(0).pkg;
            String label;
            Drawable image;
            try {
                ApplicationInfo app = pm.getApplicationInfo(pkg, 0);
                label = app.loadLabel(pm).toString().replaceAll("[\\p{Cc}\\p{Cf}\\p{Zl}\\p{Zp}]", "").trim();
                image = app.loadIcon(pm);
            } catch (PackageManager.NameNotFoundException | RuntimeException invalidResource) {
                label = pkg;
                image = pm.getDefaultActivityIcon();
            }
            name = label.isEmpty() ? pkg : label.substring(0, Math.min(label.length(), 64));
            icon = image;
        }
    }

    private void refresh() {
        int ticket = ++generation;
        loading = true;
        list.removeAllViews();
        append(list, text("正在检查应用权限…", 14, MUTED, false), 14);
        WORK.execute(() -> {
            List<Row> rows = new ArrayList<>();
            PackageManager pm = getPackageManager();
            try {
                for (PackageInfo info : pm.getPackagesHoldingPermissions(ContactShield.permissions(), 0)) {
                    if (!resumed || generation != ticket) return;
                    List<Target> permissions = shield.reviewAll(info.packageName);
                    if (!permissions.isEmpty()) rows.add(new Row(permissions, pm));
                }
                rows.sort((a, b) -> a.name.compareToIgnoreCase(b.name));
                runOnUiThread(() -> {
                    if (!resumed || generation != ticket) return;
                    apps = rows;
                    loading = false;
                    render();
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

    private void render() {
        title.setText(category == null ? "Jimi 隐私" : category.title);
        list.removeAllViews();
        if (page == 0 && category == null) {
            overview();
            return;
        }
        if (category != null) append(list, text(category.effect, 14, MUTED, false), 16);
        if (page == 2) {
            append(list, text("可核对并恢复的本机记录。授权已撤销或安装发生变化时，不会自动补授。", 14, MUTED, false), 16);
        }
        int count = 0;
        for (Row row : apps) {
            if (page == 1 && selectedPackage == null) {
                append(list, tile(row, null), 10);
                count++;
                continue;
            }
            if (page == 1) {
                if (!row.pkg.equals(selectedPackage)) continue;
                title.setText(row.name);
                append(list, text(row.pkg, 13, MUTED, false), 14);
            }
            for (Target target : row.targets) {
                if (page == 0 && category != target.group || page == 2 && !target.restore) continue;
                append(list, tile(row, target), 10);
                count++;
            }
        }
        if (count == 0) append(list, text(page == 2 ? "暂无可恢复的记录" : "暂无符合条件的应用", 15, WHITE, false), 20);
        if (page == 1 && selectedPackage != null) {
            append(list, button("打开应用系统设置", false,
                    v -> system(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, selectedPackage)), 18);
        } else if (page != 2) {
            append(list, button("系统应用管理", false, v -> system(Settings.ACTION_MANAGE_APPLICATIONS_SETTINGS, null)), 18);
        }
    }

    private void overview() {
        LinearLayout hardware = box(false, 16);
        ImageView mark = new ImageView(this);
        mark.setImageDrawable(getApplicationInfo().loadIcon(getPackageManager()));
        hardware.addView(mark, dp(44), dp(44));
        LinearLayout copy = box(true, 0);
        append(copy, text("相机与麦克风", 18, WHITE, true), 0);
        append(copy, text("系统全局开关", 13, MUTED, false), 5);
        expand(hardware, copy, 12);
        hardware.addView(text("打开  ›", 15, ACCENT, true));
        interactive(hardware, true, v -> system("android.settings.PRIVACY_CONTROLS", null));
        append(list, hardware, 14);
        append(list, text("已授权的应用", 17, WHITE, true), 22);
        LinearLayout pair = null;
        for (Group group : Group.values()) {
            int count = 0;
            for (Row app : apps) {
                for (Target target : app.targets) {
                    if (target.group == group) { count++; break; }
                }
            }
            LinearLayout card = box(true, 15);
            append(card, text(group.title, 16, WHITE, true), 0);
            append(card, text(count + " 个应用", 13, count == 0 ? MUTED : ACCENT, false), 6);
            interactive(card, false, v -> navigate(0, group, null));
            if (group.ordinal() % 2 == 0) {
                pair = box(false, 0);
                append(list, pair, 10);
            }
            expand(pair, card, group.ordinal() % 2 == 0 ? 0 : 10);
        }
        append(list, text("仅列可独立管理的第三方应用。限制不清除已有数据，卸载守护组件前请先恢复。", 13, MUTED, false), 14);
        append(list, text("更多系统权限", 17, WHITE, true), 22);
        shortcut("通知", "android.settings.NOTIFICATION_SETTINGS");
        shortcut("读取通知", Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS);
        shortcut("所有文件访问", Settings.ACTION_MANAGE_ALL_FILES_ACCESS_PERMISSION);
        shortcut("使用情况访问", Settings.ACTION_USAGE_ACCESS_SETTINGS);
        shortcut("悬浮窗", Settings.ACTION_MANAGE_OVERLAY_PERMISSION);
        shortcut("无障碍服务", Settings.ACTION_ACCESSIBILITY_SETTINGS);
        shortcut("修改系统设置", Settings.ACTION_MANAGE_WRITE_SETTINGS);
    }

    private void shortcut(String label, String intent) {
        LinearLayout line = box(false, 16);
        expand(line, text(label, 15, WHITE, false), 0);
        line.addView(text("›", 19, MUTED, true));
        interactive(line, false, v -> system(intent, null));
        append(list, line, 8);
    }

    private void interactive(View card, boolean bright, View.OnClickListener click) {
        action(card, bright ? rounded(0x31C9E9FF, 0x11B6D5FF, 24)
                : rounded(0x19D2EDFF, 0x0BDBE9FF, 20), click);
    }

    private LinearLayout tile(Row row, Target target) {
        LinearLayout card = box(false, 13);
        if (selectedPackage == null) {
            ImageView icon = new ImageView(this);
            icon.setImageDrawable(row.icon);
            card.addView(icon, dp(40), dp(40));
        }
        LinearLayout details = box(true, 0);
        details.setPadding(0, 0, dp(8), 0);
        TextView name = text(selectedPackage == null ? row.name : target.label, 16, WHITE, true);
        name.setSingleLine();
        name.setEllipsize(TextUtils.TruncateAt.END);
        append(details, name, 0);
        String detail = target == null ? row.targets.size() + " 项访问" : selectedPackage == null
                ? target.label : target.group.title;
        append(details, text(detail, 13, MUTED, false), 5);
        expand(card, details, selectedPackage == null ? 11 : 0);
        if (target == null) {
            card.addView(text("›", 19, MUTED, true));
            interactive(card, false, v -> navigate(1, null, row.pkg));
        } else {
            int ticket = generation;
            card.setBackground(rounded(0x19D2EDFF, 0x0BDBE9FF, 22));
            card.addView(button(target.restore ? "恢复" : "保护", false, v -> review(row, target, ticket)));
        }
        return card;
    }

    private void review(Row row, Target target, int ticket) {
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
        boolean restore = target.restore;
        LinearLayout sheet = box(true, 22);
        sheet.setBackground(rounded(0xFF213C61, 0xFF101F37, 26));
        append(sheet, text((restore ? "恢复" : "保护") + target.label + "？", 21, WHITE, true), 0);
        append(sheet, text(row.name, 16, WHITE, true), 18);
        append(sheet, text(target.pkg, 14, ACCENT, false), 5);
        append(sheet, text(target.explanation(), 15, WHITE, false), 16);
        CharSequence guard = getApplicationInfo().loadLabel(getPackageManager());
        append(sheet, text("Magisk 授权适用于整个「" + guard + "」，包括性能调度。", 13, MUTED, false), 12);
        LinearLayout actions = box(false, 0);
        expand(actions, button("取消", false, v -> dialog.dismiss()), 0);
        TextView approve = button(restore ? "确认恢复" : "确认保护", true, v -> {
            if (!resumed || generation != ticket || pending != dialog || busy
                    || !window.getDecorView().hasWindowFocus()) return;
            busy = true;
            pending = null;
            dialog.dismiss();
            result.setText("正在核对系统策略…");
            result.setVisibility(View.VISIBLE);
            list.removeAllViews();
            WORK.execute(() -> {
                String message = shield.confirm(target, () -> resumed && generation == ticket);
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
