package dev.wired.guard;

import android.animation.ValueAnimator;
import android.app.Dialog;
import android.content.Intent;
import android.net.Uri;
import android.provider.Settings;
import android.content.pm.ApplicationInfo;
import dev.wired.guard.ContactShield.Group;
import dev.wired.guard.ContactShield.Target;
import android.content.pm.PackageInfo;
import android.content.pm.PermissionGroupInfo;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.graphics.drawable.ColorDrawable;
import android.graphics.drawable.Drawable;
import android.os.Bundle;
import android.text.TextUtils;
import android.view.Gravity;
import android.view.MotionEvent;
import android.view.View;
import android.view.Window;
import android.view.WindowManager;
import android.view.animation.PathInterpolator;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

import java.util.ArrayList;
import java.util.EnumMap;
import java.util.List;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.LinkedBlockingQueue;
import java.util.concurrent.ThreadPoolExecutor;
import java.util.concurrent.TimeUnit;

import static android.view.ViewGroup.LayoutParams.MATCH_PARENT;
import static android.view.ViewGroup.LayoutParams.WRAP_CONTENT;

/** Exported launcher. There is no intent, link or saved-state route to a selected application. */
public final class GuardActivity extends GuardPage {
    private final EnumMap<Group, Drawable> symbols = new EnumMap<>(Group.class);
    private final int[] positions = new int[3];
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

    private LinearLayout box(boolean vertical, int padding) {
        LinearLayout view = box(vertical);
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
        LinearLayout root = box(true);
        edgeToEdge(root);
        title = heading(root, "隐私保护", button("系统权限", false,
                v -> system("android.intent.action.MANAGE_PERMISSIONS", null)), v -> navigateBack());
        tabs = box(false);
        tabs.setBackground(shape(container, 28));
        tabs.setPadding(dp(4), dp(4), dp(4), dp(4));
        LinearLayout.LayoutParams tabBounds = new LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT);
        tabBounds.setMargins(dp(16), 0, dp(16), dp(6));
        root.addView(tabs, tabBounds);
        result = text("", 15, accent, true);
        result.setPaddingRelative(dp(24), 0, dp(24), dp(8));
        result.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        result.setVisibility(View.GONE);
        append(root, result, 12);
        scroll = new ScrollView(this);
        scroll.setVerticalScrollBarEnabled(false);
        list = box(true, 0);
        list.setPadding(dp(16), 0, dp(16), dp(26));
        scroll.addView(list, MATCH_PARENT, WRAP_CONTENT);
        root.addView(scroll, new LinearLayout.LayoutParams(MATCH_PARENT, 0, 1));
        setContentView(root);
        renderTabs();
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
        if (category == null && selectedPackage == null) positions[page] = scroll.getScrollY();
        int direction = Integer.compare(tab, page);
        if (direction == 0) {
            if (group != null || pkg != null) direction = 1;
            else if (category != null || selectedPackage != null) direction = -1;
        }
        page = tab;
        category = group;
        selectedPackage = pkg;
        result.setVisibility(View.GONE);
        renderTabs();
        if (!loading) render();
        int y = group == null && pkg == null ? positions[tab] : 0;
        scroll.post(() -> {
            if (page == tab && category == group && selectedPackage == pkg) scroll.scrollTo(0, y);
        });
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
            TextView choice = text(names[i], 15, page == i ? ink : muted, true);
            choice.setGravity(Gravity.CENTER);
            choice.setMinHeight(dp(48));
            choice.setSelected(page == i);
            choice.setPadding(dp(2), dp(6), dp(2), dp(6));
            action(choice, shape(page == i ? selectedFill : Color.TRANSPARENT, 25), v -> navigate(tab, null, null));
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
        apps.clear();
        list.removeAllViews();
        scroll.postDelayed(() -> {
            if (resumed && generation == ticket && loading) note("正在读取权限…");
        }, 420);
        boolean needSymbols = symbols.isEmpty();
        WORK.execute(() -> {
            List<Row> rows = new ArrayList<>();
            PackageManager pm = getPackageManager();
            try {
                EnumMap<Group, Drawable> icons = needSymbols ? groupIcons(pm) : null;
                for (PackageInfo info : pm.getPackagesHoldingPermissions(ContactShield.permissions(), 0)) {
                    if (!resumed || generation != ticket) return;
                    // Skip system entries before asking for certificates and device roles.
                    // The policy layer still validates each candidate and rechecks on submit.
                    ApplicationInfo app = info.applicationInfo;
                    if (app != null && (app.uid < 10000 || app.uid > 19999
                            || (app.flags & (ApplicationInfo.FLAG_SYSTEM
                            | ApplicationInfo.FLAG_UPDATED_SYSTEM_APP
                            | ApplicationInfo.FLAG_PERSISTENT)) != 0)) continue;
                    List<Target> permissions = shield.reviewAll(info.packageName);
                    if (!permissions.isEmpty()) rows.add(new Row(permissions, pm));
                }
                rows.sort((a, b) -> a.name.compareToIgnoreCase(b.name));
                runOnUiThread(() -> {
                    if (!resumed || generation != ticket) return;
                    if (icons != null) symbols.putAll(icons);
                    apps = rows;
                    loading = false;
                    render();
                });
            } catch (RuntimeException unavailable) {
                runOnUiThread(() -> {
                    if (!resumed || generation != ticket) return;
                    list.removeAllViews();
                    loading = false;
                    append(list, button("读取失败，重试", false, v -> refresh()), 12);
                });
            }
        });
    }

    private void render() {
        title.setText(category == null ? "隐私保护" : category.title);
        list.removeAllViews();
        if (page == 0 && category == null) {
            overview();
            return;
        }
        LinearLayout entries = box(true);
        int count = 0;
        for (Row row : apps) {
            if (page == 1 && selectedPackage == null) {
                append(entries, tile(row, null), 0);
                count++;
                continue;
            }
            if (page == 1) {
                if (!row.pkg.equals(selectedPackage)) continue;
                title.setText(row.name);
                note(row.pkg);
            }
            for (Target target : row.targets) {
                if (page == 0 && category != target.group || page == 2 && !target.restore) continue;
                append(entries, tile(row, target), 0);
                count++;
            }
        }
        if (count > 0) group(entries);
        if (count == 0) note(page == 2 ? "暂无可恢复的记录" : "暂无符合条件的应用");
        else if (page == 2) note("卸载守护组件前请先恢复。");
        if (page == 1 && selectedPackage != null) {
            append(list, button("打开应用系统设置", false,
                    v -> system(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, selectedPackage)), 18);
        } else if (page != 2) {
            append(list, button("系统应用管理", false, v -> system(Settings.ACTION_MANAGE_APPLICATIONS_SETTINGS, null)), 18);
        }
    }

    private void group(LinearLayout rows) {
        rows.setBackground(shape(container, 24));
        rows.setClipToOutline(true);
        append(list, rows, 6);
    }

    private void overview() {
        LinearLayout sensors = box(true);
        shortcut(sensors, "相机与麦克风总开关", "android.settings.PRIVACY_CONTROLS");
        group(sensors);
        section("第三方应用权限");
        LinearLayout permissions = box(true);
        for (Group group : Group.values()) {
            int count = 0;
            for (Row app : apps) {
                for (Target target : app.targets) {
                    if (target.group == group) { count++; break; }
                }
            }
            LinearLayout line = row();
            ImageView icon = new ImageView(this);
            Drawable symbol = symbols.get(group);
            if (symbol == null) icon.setImageResource(android.R.drawable.ic_lock_lock);
            else icon.setImageDrawable(symbol);
            icon.setColorFilter(muted);
            icon.setImportantForAccessibility(View.IMPORTANT_FOR_ACCESSIBILITY_NO);
            line.addView(icon, dp(24), dp(24));
            expand(line, text(group.title, 17, ink, false), 16);
            line.addView(text(count + " 个应用", 15, count == 0 ? muted : accent, false));
            action(line, shape(Color.TRANSPARENT, 0), v -> navigate(0, group, null));
            append(permissions, line, 0);
        }
        group(permissions);
        section("更多系统权限");
        LinearLayout others = box(true);
        shortcut(others, "通知", "android.settings.NOTIFICATION_SETTINGS");
        shortcut(others, "读取通知", Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS);
        shortcut(others, "所有文件访问", Settings.ACTION_MANAGE_ALL_FILES_ACCESS_PERMISSION);
        shortcut(others, "使用情况访问", Settings.ACTION_USAGE_ACCESS_SETTINGS);
        shortcut(others, "悬浮窗", Settings.ACTION_MANAGE_OVERLAY_PERMISSION);
        shortcut(others, "无障碍服务", Settings.ACTION_ACCESSIBILITY_SETTINGS);
        shortcut(others, "修改系统设置", Settings.ACTION_MANAGE_WRITE_SETTINGS);
        group(others);
    }

    private LinearLayout row() {
        LinearLayout line = box(false);
        line.setMinimumHeight(dp(64));
        line.setPaddingRelative(dp(16), dp(8), dp(16), dp(8));
        return line;
    }

    private void section(String label) {
        TextView header = text(label, 14, accent, true);
        header.setPaddingRelative(dp(16), dp(16), dp(16), dp(4));
        header.setAccessibilityHeading(true);
        append(list, header, 0);
    }

    private void note(String label) {
        TextView subtitle = text(label, 15, muted, false);
        subtitle.setPaddingRelative(dp(16), dp(8), dp(16), dp(8));
        append(list, subtitle, 0);
    }

    private void shortcut(LinearLayout rows, String label, String intent) {
        LinearLayout line = row();
        expand(line, text(label, 17, ink, false), 0);
        line.addView(text("›", 22, muted, false));
        action(line, shape(Color.TRANSPARENT, 0), v -> system(intent, null));
        append(rows, line, 0);
    }

    // Resolve the system's own permission artwork off the UI thread. Missing
    // groups on a vendor build fall back to the platform's lock icon.
    private static EnumMap<Group, Drawable> groupIcons(PackageManager pm) {
        EnumMap<Group, Drawable> icons = new EnumMap<>(Group.class);
        for (Group group : Group.values()) {
            String key;
            switch (group) {
                case AUDIO: key = "MICROPHONE"; break;
                case CALLS: key = "CALL_LOG"; break;
                case IMAGES: key = "READ_MEDIA_VISUAL"; break;
                case MUSIC: key = "READ_MEDIA_AURAL"; break;
                case FILES: key = "STORAGE"; break;
                case NEARBY: key = "NEARBY_DEVICES"; break;
                case ACTIVITY: key = "ACTIVITY_RECOGNITION"; break;
                default: key = group.name();
            }
            try {
                PermissionGroupInfo info = pm.getPermissionGroupInfo("android.permission-group." + key, 0);
                if ("android".equals(info.packageName) && info.icon != 0) icons.put(group, info.loadIcon(pm));
            } catch (PackageManager.NameNotFoundException | RuntimeException absent) { /* default icon */ }
        }
        return icons;
    }

    private LinearLayout tile(Row row, Target target) {
        LinearLayout card = row();
        if (selectedPackage == null) {
            ImageView icon = new ImageView(this);
            icon.setImageDrawable(row.icon);
            card.addView(icon, dp(40), dp(40));
        }
        LinearLayout details = box(true, 0);
        details.setPadding(0, 0, dp(8), 0);
        TextView name = text(selectedPackage == null ? row.name : target.label, 17, ink, false);
        name.setSingleLine();
        name.setEllipsize(TextUtils.TruncateAt.END);
        append(details, name, 0);
        if (target != null && selectedPackage == null) append(details, text(target.label, 14, muted, false), 4);
        expand(card, details, selectedPackage == null ? 14 : 0);
        if (target == null) {
            card.addView(text(row.targets.size() + " 项", 15, muted, false));
            action(card, shape(Color.TRANSPARENT, 0), v -> navigate(1, null, row.pkg));
        } else {
            int ticket = generation;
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
        window.setDimAmount(.42f);
        boolean restore = target.restore;
        LinearLayout sheet = box(true, 22);
        sheet.setBackground(shape(container, 26));
        append(sheet, text((restore ? "恢复" : "保护") + target.label + "？", 21, ink, true), 0);
        append(sheet, text(row.name, 16, ink, true), 18);
        append(sheet, text(target.pkg, 14, accent, false), 5);
        append(sheet, text(target.explanation(), 15, ink, false), 16);
        CharSequence guard = getApplicationInfo().loadLabel(getPackageManager());
        append(sheet, text("Magisk 授权适用于整个「" + guard + "」，包括性能调度。"
                + (restore ? "" : "卸载前请先恢复。"), 14, muted, false), 12);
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
        applyBars(window);
        int width = getWindowManager().getCurrentWindowMetrics().getBounds().width();
        window.setLayout(Math.min(dp(440), width - dp(32)), WRAP_CONTENT);
    }
}
