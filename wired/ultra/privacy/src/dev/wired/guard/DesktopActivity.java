package dev.wired.guard;

import android.app.Activity;
import android.app.KeyguardManager;
import android.content.Intent;
import android.content.pm.ActivityInfo;
import android.content.pm.ApplicationInfo;
import android.content.pm.PackageManager;
import android.content.pm.ResolveInfo;
import android.content.res.ColorStateList;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.Insets;
import android.graphics.Paint;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.LayerDrawable;
import android.graphics.drawable.RippleDrawable;
import android.os.Bundle;
import android.provider.Settings;
import android.view.Gravity;
import android.view.MotionEvent;
import android.view.View;
import android.view.Window;
import android.view.WindowInsets;
import android.view.WindowManager;
import android.widget.LinearLayout;
import android.widget.RadioButton;
import android.widget.ScrollView;
import android.widget.TextView;

import java.io.IOException;
import java.util.concurrent.TimeUnit;
import java.util.function.BooleanSupplier;

import static android.view.ViewGroup.LayoutParams.MATCH_PARENT;
import static android.view.ViewGroup.LayoutParams.WRAP_CONTENT;

/** A local picker. Launching this activity never specifies or changes a HOME. */
public final class DesktopActivity extends Activity {
    private static final int WHITE = 0xFFF4F9FF, MUTED = 0xFFBAD0EA, BLUE = 0xFFA2DFFF;
    private LinearLayout cards;
    private TextView message, apply, settings;
    private DesktopHome current, selected, pending;
    private volatile boolean resumed, focused;
    private volatile int generation;
    private boolean busy, failed;

    private int dp(int n) { return Math.round(n * getResources().getDisplayMetrics().density); }

    private GradientDrawable glass(int top, int bottom, int stroke) {
        GradientDrawable fill = new GradientDrawable(GradientDrawable.Orientation.TL_BR, new int[]{top, bottom});
        fill.setCornerRadius(dp(23));
        fill.setStroke(dp(1), stroke);
        return fill;
    }

    private LinearLayout box(boolean vertical) {
        LinearLayout layout = new LinearLayout(this);
        layout.setOrientation(vertical ? LinearLayout.VERTICAL : LinearLayout.HORIZONTAL);
        if (!vertical) layout.setGravity(Gravity.CENTER_VERTICAL);
        return layout;
    }

    private void add(LinearLayout parent, View child, int top) {
        LinearLayout.LayoutParams size = new LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT);
        size.topMargin = dp(top);
        parent.addView(child, size);
    }

    private TextView text(String value, int size, int color, boolean bold) {
        TextView label = new TextView(this);
        label.setText(value);
        label.setTextSize(size);
        label.setTextColor(color);
        label.setIncludeFontPadding(false);
        if (bold) label.setTypeface(Typeface.create("sans-serif-medium", Typeface.NORMAL));
        return label;
    }

    private void interactive(View view, GradientDrawable background, View.OnClickListener click) {
        view.setFilterTouchesWhenObscured(true);
        view.setFocusable(true);
        view.setBackground(new RippleDrawable(ColorStateList.valueOf(0x36FFFFFF), background, null));
        view.setOnClickListener(click);
    }

    private TextView button(String label, boolean primary, View.OnClickListener click) {
        TextView view = text(label, primary ? 17 : 15, primary ? 0xFF082547 : WHITE, true);
        view.setGravity(Gravity.CENTER);
        view.setMinHeight(dp(primary ? 54 : 48));
        view.setPadding(dp(17), dp(10), dp(17), dp(10));
        interactive(view, primary ? glass(0xFFB8EBFF, 0xFF8BC6FF, 0xBBD5F6FF)
                : glass(0x15FFFFFF, 0x07FFFFFF, 0x30FFFFFF), click);
        return view;
    }

    @Override protected void onCreate(Bundle state) {
        super.onCreate(state);
        Window window = getWindow();
        window.addFlags(WindowManager.LayoutParams.FLAG_SECURE);
        window.setHideOverlayWindows(true);
        window.setDecorFitsSystemWindows(false);
        window.setStatusBarColor(Color.TRANSPARENT);
        window.setNavigationBarColor(Color.TRANSPARENT);
        window.setNavigationBarContrastEnforced(false);
        ScrollView page = new ScrollView(this);
        GradientDrawable glow = new GradientDrawable();
        glow.setGradientType(GradientDrawable.RADIAL_GRADIENT);
        glow.setGradientCenter(.92f, .07f);
        glow.setGradientRadius(dp(400));
        glow.setColors(new int[]{0x724682DB, 0x004682DB});
        page.setBackground(new LayerDrawable(new android.graphics.drawable.Drawable[]{
                new GradientDrawable(GradientDrawable.Orientation.TOP_BOTTOM,
                        new int[]{0xFF10213C, 0xFF071123}), glow}));
        page.setOnApplyWindowInsetsListener((view, insets) -> {
            Insets bars = insets.getInsets(WindowInsets.Type.systemBars() | WindowInsets.Type.displayCutout());
            int inset = Math.max(dp(20), (getWindowManager().getCurrentWindowMetrics().getBounds().width()
                    - bars.left - bars.right - dp(480)) / 2);
            view.setPadding(bars.left + inset, bars.top + dp(14), bars.right + inset, bars.bottom + dp(24));
            return insets;
        });
        page.setVerticalScrollBarEnabled(false);
        LinearLayout body = box(true);
        page.addView(body, MATCH_PARENT, WRAP_CONTENT);
        LinearLayout header = box(false);
        TextView brand = text("JIMI OS", 15, BLUE, true);
        brand.setLetterSpacing(.13f);
        header.addView(brand, new LinearLayout.LayoutParams(0, WRAP_CONTENT, 1));
        header.addView(button("关闭", false, v -> finish()));
        add(body, header, 0);
        add(body, text("切换桌面", 30, WHITE, true), 26);
        cards = box(true);
        add(body, cards, 12);
        message = text("", 14, MUTED, false);
        message.setLineSpacing(dp(4), 1);
        message.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        add(body, message, 18);
        apply = button("", true, v -> confirm());
        add(body, apply, 22);
        settings = button("打开系统主屏幕设置", false, v -> {
            if (!foreground() || busy) return;
            try {
                startActivity(new Intent(Settings.ACTION_HOME_SETTINGS).setPackage("com.android.settings"));
            } catch (RuntimeException missing) {
                message.setText("请从系统设置的默认应用中选择主屏幕应用");
            }
        });
        add(body, settings, 12);
        setContentView(page);
    }

    private View preview(DesktopHome home) {
        boolean character = home == DesktopHome.CHARACTER;
        View icon = new View(this) {
            private final Paint paint = new Paint(Paint.ANTI_ALIAS_FLAG);
            @Override protected void onDraw(Canvas canvas) {
                super.onDraw(canvas);
                canvas.scale(getWidth() / 60f, getHeight() / 80f);
                if (character) {
                    paint.setColor(0xD1E1F3FF);
                    canvas.drawCircle(30, 27, 12, paint);
                    canvas.drawRoundRect(11, 41, 49, 68, 13, 13, paint);
                } else {
                    int[] palette = {0xFFB0EDFF, 0xFFFFDABD, 0xFFE1D7FF, 0xFFB7F0DF};
                    for (int i = 0; i < 9; i++) {
                        paint.setColor(palette[i % 4]);
                        canvas.drawCircle(14 + i % 3 * 16, 16 + i / 3 * 16, 5, paint);
                    }
                }
                paint.setColor(0xDDF7FBFF);
                canvas.drawRoundRect(6, 60, 54, 74, 7, 7, paint);
                paint.setColor(0xFF6286BE);
                for (int x = 15; x < 50; x += 10) canvas.drawCircle(x, 67, 3, paint);
            }
        };
        GradientDrawable fill = character ? glass(0xFF5C87D1, 0xFF315878, 0x5CFFFFFF)
                : glass(0xFF6266AC, 0xFF373867, 0x5CFFFFFF);
        fill.setCornerRadius(dp(13));
        icon.setBackground(fill);
        return icon;
    }

    private View card(DesktopHome home) {
        boolean chosen = selected == home;
        LinearLayout tile = box(false);
        tile.setPadding(dp(15), dp(17), dp(11), dp(17));
        tile.addView(preview(home), dp(60), dp(80));
        LinearLayout detail = box(true);
        detail.setPadding(dp(14), 0, 0, 0);
        if (home == current) add(detail, text("当前桌面", 12, BLUE, true), 0);
        add(detail, text(home.title, 19, WHITE, true), home == current ? 4 : 0);
        add(detail, text(home == DesktopHome.CHARACTER ? "角色互动与设备助手" : "原版布局与切换动画",
                13, MUTED, false), 6);
        tile.addView(detail, new LinearLayout.LayoutParams(0, WRAP_CONTENT, 1));
        RadioButton radio = new RadioButton(this);
        radio.setButtonTintList(ColorStateList.valueOf(chosen ? BLUE : 0x779AB9DD));
        radio.setChecked(chosen);
        radio.setClickable(false);
        radio.setFocusable(false);
        radio.setImportantForAccessibility(View.IMPORTANT_FOR_ACCESSIBILITY_NO);
        tile.addView(radio);
        interactive(tile, chosen ? glass(0x425AABFD, 0x234B93DA, 0xD291D5FF)
                : glass(0x22ECF6FF, 0x0EBEDAFF, 0x36FFFFFF), v -> {
            if (!foreground() || current == null || busy) return;
            selected = home;
            failed = false;
            render();
        });
        tile.setSelected(chosen);
        tile.setEnabled(!busy && current != null);
        return tile;
    }

    private void render() {
        cards.removeAllViews();
        for (DesktopHome home : DesktopHome.values()) add(cards, card(home), 14);
        boolean switching = current != selected;
        message.setText(current == null ? "无法确认两个桌面及当前默认应用，请在系统设置中选择。"
                : failed ? "未能确认切换结果，可在系统设置中选择桌面。"
                : switching ? "切换默认桌面时，Magisk 可能会请求授权「JIMI OS 守护」。"
                : "切换桌面会保留各自的布局和应用数据。");
        apply.setVisibility(current == null ? View.GONE : View.VISIBLE);
        apply.setEnabled(!busy);
        if (selected != null) apply.setText(busy ? "正在确认…" : (switching ? "切换到" : "打开") + selected.title);
        settings.setVisibility(!busy && (current == null || failed) ? View.VISIBLE : View.GONE);
    }

    private boolean foreground() {
        return resumed && focused && !isFinishing() && !isDestroyed()
                && !getSystemService(KeyguardManager.class).isKeyguardLocked();
    }

    private void confirm() {
        if (!foreground() || busy || current == null || selected == null) return;
        DesktopHome before = current, target = selected;
        int ticket = ++generation;
        busy = true;
        render();
        new Thread(() -> {
            boolean verified = DesktopHome.choose(getPackageManager(), before, target,
                    () -> ticket == generation && resumed && focused
                            && !getSystemService(KeyguardManager.class).isKeyguardLocked());
            runOnUiThread(() -> {
                busy = false;
                if (isFinishing() || isDestroyed()) return;
                failed = !verified;
                pending = verified && generation == ticket ? target : null;
                if (resumed) refresh();
            });
        }, "JimiGuard-home").start();
    }

    private void refresh() {
        if (busy) return;
        current = selected = DesktopHome.read(getPackageManager());
        render();
        if (pending == null || !foreground()) return;
        DesktopHome target = pending;
        pending = null;
        if (target == current) {
            try {
                startActivity(DesktopHome.homeIntent().addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
                finish();
                return;
            } catch (RuntimeException unavailable) { /* offer system settings */ }
        }
        failed = true;
        render();
    }

    @Override public boolean dispatchTouchEvent(MotionEvent event) {
        if ((event.getFlags() & (MotionEvent.FLAG_WINDOW_IS_OBSCURED
                | MotionEvent.FLAG_WINDOW_IS_PARTIALLY_OBSCURED)) != 0) return true;
        return super.dispatchTouchEvent(event);
    }

    @Override public void onWindowFocusChanged(boolean focus) {
        super.onWindowFocusChanged(focus);
        focused = focus;
        if (focus && resumed && pending != null) refresh();
    }

    @Override protected void onResume() {
        super.onResume();
        resumed = true;
        refresh();
    }

    @Override protected void onPause() {
        resumed = false;
        super.onPause();
    }

    @Override protected void onStop() {
        generation++;
        pending = null;
        super.onStop();
    }

    @Override protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        generation++;
        pending = null;
        if (resumed) refresh();
    }
}

/** Closed set of launchers. Never use caller data, labels or resolved package text in a command. */
enum DesktopHome {
    CHARACTER("角色桌面", "dev.wired.jimirig", "dev.wired.ultra.RigHomeActivity"),
    CLASSIC("经典桌面", "com.android.launcher3", "com.android.launcher3.uioverrides.QuickstepLauncher");

    final String title, pkg, component;

    DesktopHome(String title, String pkg, String component) {
        this.title = title;
        this.pkg = pkg;
        this.component = component;
    }

    static Intent homeIntent() {
        return new Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_HOME);
    }

    private boolean matches(ActivityInfo info) {
        if (info == null || !pkg.equals(info.packageName) || !component.equals(info.name)
                || !info.enabled || !info.exported) return false;
        ApplicationInfo app = info.applicationInfo;
        return app != null && app.enabled && app.uid >= 0 && app.uid < 100000
                && (app.flags & ApplicationInfo.FLAG_SUSPENDED) == 0
                && (this != CLASSIC || (app.flags & (ApplicationInfo.FLAG_SYSTEM
                | ApplicationInfo.FLAG_UPDATED_SYSTEM_APP)) != 0);
    }

    static DesktopHome read(PackageManager pm) {
        int uid = android.os.Process.myUid();
        if (uid < 10000 || uid > 19999) return null;
        try {
            if (pm.checkSignatures("dev.wired.guard", CHARACTER.pkg) != PackageManager.SIGNATURE_MATCH) return null;
            boolean character = false, classic = false;
            for (ResolveInfo item : pm.queryIntentActivities(homeIntent(), PackageManager.MATCH_DEFAULT_ONLY)) {
                character |= CHARACTER.matches(item.activityInfo);
                classic |= CLASSIC.matches(item.activityInfo);
            }
            if (!character || !classic) return null;
            ResolveInfo current = pm.resolveActivity(homeIntent(), PackageManager.MATCH_DEFAULT_ONLY);
            if (current != null) {
                for (DesktopHome home : values()) if (home.matches(current.activityInfo)) return home;
            }
        } catch (RuntimeException unavailable) { /* no verified pair */ }
        return null;
    }

    static boolean choose(PackageManager pm, DesktopHome expected, DesktopHome target, BooleanSupplier visible) {
        Process command = null;
        try {
            if (expected == null || target == null || read(pm) != expected || !visible.getAsBoolean()) return false;
            if (target == expected) return true;
            command = new ProcessBuilder("su", "-c", target == CHARACTER
                    ? "cmd package set-home-activity --user 0 dev.wired.jimirig"
                    : "cmd package set-home-activity --user 0 com.android.launcher3")
                    .redirectErrorStream(true).start();
            command.getOutputStream().close();
            if (!command.waitFor(25, TimeUnit.SECONDS) || command.exitValue() != 0) return false;
            return read(pm) == target;
        } catch (IOException | RuntimeException unavailable) {
            return false;
        } catch (InterruptedException interrupted) {
            Thread.currentThread().interrupt();
            return false;
        } finally {
            if (command != null && command.isAlive()) command.destroyForcibly();
        }
    }
}
