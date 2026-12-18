package dev.wired.guard;

import android.Manifest;
import android.animation.ValueAnimator;
import android.app.Activity;
import android.app.ActivityManager;
import android.app.KeyguardManager;
import android.content.Intent;
import android.content.pm.ApplicationInfo;
import android.content.pm.PackageManager;
import android.content.res.ColorStateList;
import android.graphics.Color;
import android.graphics.Insets;
import android.graphics.Typeface;
import android.graphics.drawable.Drawable;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.LayerDrawable;
import android.graphics.drawable.RippleDrawable;
import android.os.Bundle;
import android.os.PowerManager;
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

import java.io.IOException;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;

import static android.view.ViewGroup.LayoutParams.MATCH_PARENT;
import static android.view.ViewGroup.LayoutParams.WRAP_CONTENT;

/** Private foreground switcher. Never captures task contents or launches an app. */
public final class RecentActivity extends Activity {
    private static final int WHITE = 0xfff4f9ff, MUTED = 0xffb8cde9;
    private static final int[] TINTS = {0x47478bff, 0x4459d4d7, 0x404e70fc, 0x448583fd};
    private final ExecutorService worker = Executors.newSingleThreadExecutor();
    private Future<?> pending;
    private volatile int generation;
    private volatile boolean resumed, focused;
    private boolean busy, moving;
    private LinearLayout grid;
    private TextView status, retry;
    private ScrollView scroll;
    private static final PathInterpolator EASE = new PathInterpolator(.18f, .78f, .18f, 1f);

    private void rise(View view, int distance) {
        view.animate().cancel();
        if (!ValueAnimator.areAnimatorsEnabled()) return;
        view.setTranslationY(dp(distance));
        view.setAlpha(.78f);
        view.animate().translationY(0).alpha(1f).setDuration(230).setInterpolator(EASE).start();
    }

    private void dismissPanel() {
        // Drop all task content before Android starts drawing the return transition.
        clear();
        finish();
        if (ValueAnimator.areAnimatorsEnabled()) {
            overridePendingTransition(android.R.anim.fade_in, android.R.anim.fade_out);
        }
    }

    @Override public void onBackPressed() { dismissPanel(); }

    private int dp(int n) {
        return Math.round(n * getResources().getDisplayMetrics().density);
    }

    private LinearLayout box(boolean vertical) {
        LinearLayout layout = new LinearLayout(this);
        layout.setOrientation(vertical ? LinearLayout.VERTICAL : LinearLayout.HORIZONTAL);
        layout.setGravity(Gravity.CENTER);
        return layout;
    }

    private TextView text(String title, int size, int color) {
        TextView view = new TextView(this);
        view.setText(title);
        view.setTextColor(color);
        view.setTextSize(size);
        view.setTypeface(Typeface.create("sans-serif-medium", Typeface.NORMAL));
        view.setIncludeFontPadding(false);
        return view;
    }

    private GradientDrawable glass(int radius) {
        GradientDrawable surface = new GradientDrawable(GradientDrawable.Orientation.TL_BR,
                new int[]{0x30dcefff, 0x12c5d5ff, 0x0c7898cf});
        surface.setCornerRadius(dp(radius));
        surface.setStroke(dp(1), 0x35e6f5ff);
        return surface;
    }

    private GradientDrawable light(int tint, float x, float y, int radius) {
        GradientDrawable glow = new GradientDrawable();
        glow.setGradientType(GradientDrawable.RADIAL_GRADIENT);
        glow.setGradientCenter(x, y);
        glow.setGradientRadius(dp(radius));
        glow.setColors(new int[]{tint, tint & 0xffffff});
        return glow;
    }

    private void button(View view, Drawable surface, View.OnClickListener click) {
        view.setFocusable(true);
        view.setFilterTouchesWhenObscured(true);
        view.setBackground(new RippleDrawable(ColorStateList.valueOf(0x33ffffff), surface, null));
        view.setOnClickListener(click);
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

        LinearLayout root = box(true);
        root.setImportantForAutofill(View.IMPORTANT_FOR_AUTOFILL_NO_EXCLUDE_DESCENDANTS);
        root.setImportantForContentCapture(View.IMPORTANT_FOR_CONTENT_CAPTURE_NO_EXCLUDE_DESCENDANTS);
        root.setSaveFromParentEnabled(false);
        root.setBackground(new LayerDrawable(new Drawable[]{
                new GradientDrawable(GradientDrawable.Orientation.TOP_BOTTOM,
                        new int[]{0xff132848, 0xff071123, 0xff080f1e}),
                light(0x8a326ecb, .92f, .03f, 360),
                light(0x4422678b, .01f, .7f, 320)}));
        root.setOnApplyWindowInsetsListener((view, insets) -> {
            Insets safe = insets.getInsets(WindowInsets.Type.systemBars() | WindowInsets.Type.displayCutout());
            int width = getWindowManager().getCurrentWindowMetrics().getBounds().width();
            int inset = Math.max(dp(13), (width - safe.left - safe.right - dp(650)) / 2);
            view.setPadding(safe.left + inset, safe.top + dp(14), safe.right + inset, safe.bottom);
            return insets;
        });

        LinearLayout header = box(false);
        header.setPadding(dp(8), dp(6), dp(6), dp(19));
        TextView title = text("最近任务", 27, WHITE);
        title.setAccessibilityHeading(true);
        header.addView(title, new LinearLayout.LayoutParams(0, WRAP_CONTENT, 1));
        TextView close = text("×", 27, WHITE);
        close.setGravity(Gravity.CENTER);
        close.setContentDescription("关闭");
        button(close, glass(24), view -> dismissPanel());
        header.addView(close, dp(48), dp(48));
        root.addView(header, MATCH_PARENT, WRAP_CONTENT);

        scroll = new ScrollView(this);
        scroll.setVerticalScrollBarEnabled(false);
        scroll.setOverScrollMode(View.OVER_SCROLL_IF_CONTENT_SCROLLS);
        LinearLayout body = box(true);
        body.setPadding(0, 0, 0, dp(24));
        grid = box(true);
        body.addView(grid, MATCH_PARENT, WRAP_CONTENT);
        status = text("", 15, MUTED);
        status.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        status.setGravity(Gravity.CENTER);
        status.setPadding(dp(16), dp(48), dp(16), dp(20));
        body.addView(status, MATCH_PARENT, WRAP_CONTENT);
        retry = text("重试", 15, WHITE);
        retry.setGravity(Gravity.CENTER);
        retry.setVisibility(View.GONE);
        button(retry, glass(24), view -> load(null));
        body.addView(retry, dp(108), dp(48));
        scroll.addView(body, MATCH_PARENT, WRAP_CONTENT);
        root.addView(scroll, new LinearLayout.LayoutParams(MATCH_PARENT, 0, 1));
        setContentView(root);
        if (state == null) rise(header, 12);
    }

    private static final class Card {
        final TaskCatalog task;
        final String title;
        final Drawable icon;

        Card(TaskCatalog task, String title, Drawable icon) {
            this.task = task;
            this.title = title;
            this.icon = icon;
        }
    }

    private View card(Card item, int index) {
        LinearLayout panel = box(true);
        panel.setPadding(dp(12), dp(23), dp(12), dp(21));
        GradientDrawable glow = light(TINTS[index % TINTS.length], .5f, .36f, 100);
        glow.setCornerRadius(dp(28));
        button(panel, new LayerDrawable(new Drawable[]{glass(28), glow}), v -> load(item.task));
        ImageView icon = new ImageView(this);
        icon.setImportantForAccessibility(View.IMPORTANT_FOR_ACCESSIBILITY_NO);
        icon.setBackground(glass(19));
        icon.setClipToOutline(true);
        icon.setImageDrawable(item.icon);
        panel.addView(icon, dp(64), dp(64));
        TextView name = text(item.title, 16, WHITE);
        name.setSingleLine();
        name.setGravity(Gravity.CENTER);
        name.setEllipsize(TextUtils.TruncateAt.END);
        name.setPadding(0, dp(15), 0, 0);
        panel.addView(name, MATCH_PARENT, WRAP_CONTENT);
        return panel;
    }

    private void display(List<Card> cards) {
        grid.removeAllViews();
        int width = getResources().getConfiguration().screenWidthDp;
        int columns = width >= 550 ? 3 : width < 285 ? 1 : 2;
        for (int i = 0; i < cards.size(); i += columns) {
            LinearLayout row = box(false);
            for (int j = 0; j < columns; j++) {
                int index = i + j;
                View cell = index < cards.size() ? card(cards.get(index), index) : new View(this);
                LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(0, WRAP_CONTENT, 1);
                params.setMargins(dp(6), dp(6), dp(6), dp(6));
                row.addView(cell, params);
            }
            grid.addView(row, MATCH_PARENT, WRAP_CONTENT);
        }
        notice(cards.isEmpty() ? "暂无最近任务" : "", false);
        if (!cards.isEmpty()) rise(grid, 24);
    }

    private void notice(String text, boolean canRetry) {
        status.setText(text);
        status.setVisibility(text.isEmpty() ? View.GONE : View.VISIBLE);
        retry.setVisibility(canRetry ? View.VISIBLE : View.GONE);
        if (canRetry) {
            grid.removeAllViews();
            scroll.scrollTo(0, 0);
        }
    }

    private boolean active(int ticket) {
        KeyguardManager lock = getSystemService(KeyguardManager.class);
        PowerManager power = getSystemService(PowerManager.class);
        return ticket == generation && resumed && focused && !isFinishing() && !isDestroyed()
                && lock != null && !lock.isKeyguardLocked() && !lock.isDeviceLocked()
                && power != null && power.isInteractive();
    }

    private ApplicationInfo installed(TaskCatalog task) {
        try {
            ApplicationInfo app = getPackageManager().getApplicationInfo(task.pkg, 0);
            return task.pkg.equals(app.packageName) && task.uid == app.uid && app.enabled
                    && (app.flags & ApplicationInfo.FLAG_INSTALLED) != 0
                    && (app.flags & ApplicationInfo.FLAG_SUSPENDED) == 0 ? app : null;
        } catch (PackageManager.NameNotFoundException | RuntimeException unavailable) {
            return null;
        }
    }

    private void load(TaskCatalog selected) {
        if (busy || !active(generation)) return;
        if (android.os.Process.myUid() >= 100000
                || checkSelfPermission(Manifest.permission.INTERNET) == PackageManager.PERMISSION_GRANTED
                || checkSelfPermission(Manifest.permission.REORDER_TASKS) != PackageManager.PERMISSION_GRANTED) {
            notice("守护权限不可用，无法读取最近任务", true);
            return;
        }
        busy = true;
        final int ticket = ++generation;
        if (selected == null) {
            notice("", false);
            grid.postDelayed(() -> {
                if (busy && active(ticket)) notice("正在读取最近任务…", false);
            }, 500);
        }
        pending = worker.submit(() -> {
            try {
                List<TaskCatalog> tasks = TaskCatalog.read(() -> active(ticket));
                List<Card> cards = new ArrayList<>();
                PackageManager pm = getPackageManager();
                for (TaskCatalog task : tasks) {
                    if (!active(ticket)) return;
                    if (selected != null && !selected.sameTask(task)) continue;
                    ApplicationInfo app = installed(task);
                    if (app == null) continue;
                    if (selected != null) {
                        runOnUiThread(() -> switchTo(ticket, selected));
                        return;
                    }
                    String label = app.loadLabel(pm).toString().replaceAll("[\\p{Cntrl}\\p{Cf}]", "").trim();
                    if (!label.isEmpty()) cards.add(new Card(task, label, app.loadIcon(pm)));
                }
                runOnUiThread(() -> {
                    if (!active(ticket)) return;
                    busy = false;
                    if (selected == null) display(cards);
                    else notice("任务已变更，请重新读取", true);
                });
            } catch (IOException | RuntimeException denied) {
                runOnUiThread(() -> {
                    if (!active(ticket)) return;
                    busy = false;
                    notice("无法读取最近任务，请检查守护授权", true);
                });
            } catch (InterruptedException cancelled) {
                Thread.currentThread().interrupt();
            }
        });
    }

    private void switchTo(int ticket, TaskCatalog task) {
        if (!active(ticket)) return;
        try {
            moving = true;
            getSystemService(ActivityManager.class).moveTaskToFront(task.taskId, 0);
            // Android's API is void. A silent refusal leaves our window on top.
            grid.postDelayed(() -> {
                if (active(ticket) && moving) switchFailed();
            }, 900);
        } catch (RuntimeException denied) {
            switchFailed();
        }
    }

    private void switchFailed() {
        moving = busy = false;
        notice("系统未能切换到该任务", true);
    }

    private void clear() {
        generation++;
        if (pending != null) pending.cancel(true);
        pending = null;
        busy = moving = false;
        grid.animate().cancel();
        grid.setTranslationY(0);
        grid.setAlpha(1f);
        grid.removeAllViews();
        notice("", false);
    }

    @Override public boolean dispatchTouchEvent(MotionEvent event) {
        if ((event.getFlags() & (MotionEvent.FLAG_WINDOW_IS_OBSCURED
                | MotionEvent.FLAG_WINDOW_IS_PARTIALLY_OBSCURED)) != 0) return false;
        return super.dispatchTouchEvent(event);
    }

    @Override protected void onNewIntent(Intent ignored) {
        super.onNewIntent(ignored);
        clear();
        load(null);
    }

    @Override protected void onResume() {
        super.onResume();
        resumed = true;
        load(null);
    }

    @Override public void onWindowFocusChanged(boolean hasFocus) {
        super.onWindowFocusChanged(hasFocus);
        focused = hasFocus;
        if (hasFocus) {
            load(null);
        } else {
            boolean leaving = moving;
            clear();
            if (leaving && !isFinishing()) finish();
        }
    }

    @Override protected void onPause() {
        resumed = false;
        boolean leaving = moving;
        clear();
        super.onPause();
        if (leaving && !isFinishing()) finish();
    }

    @Override protected void onDestroy() {
        worker.shutdownNow();
        super.onDestroy();
    }
}
