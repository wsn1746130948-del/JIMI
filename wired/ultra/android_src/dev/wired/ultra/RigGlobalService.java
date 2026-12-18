package dev.wired.ultra;

import android.accessibilityservice.AccessibilityService;
import android.app.KeyguardManager;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.SharedPreferences;
import android.content.res.Configuration;
import android.graphics.Insets;
import android.graphics.PixelFormat;
import android.graphics.Rect;
import android.os.Build;
import android.os.PowerManager;
import android.provider.Settings;
import android.view.Gravity;
import android.view.HapticFeedbackConstants;
import android.view.MotionEvent;
import android.view.View;
import android.view.ViewConfiguration;
import android.view.WindowInsets;
import android.view.WindowManager;
import android.view.WindowMetrics;
import android.view.accessibility.AccessibilityEvent;
import android.view.animation.DecelerateInterpolator;
import android.widget.Toast;

/**
 * Optional, user-enabled JIMI OS edge actions. Two small independent surfaces avoid
 * placing a full-screen input layer over other apps. No accessibility events requested.
 */
public final class RigGlobalService extends AccessibilityService {
    private static RigGlobalService connected;
    private WindowManager manager;
    private SharedPreferences placement;
    private final Rect safe = new Rect();
    private WindowManager.LayoutParams gripParams;
    private View grip;
    private RigEdgePanel panel;
    private boolean right;
    private float fraction;
    private boolean watching;
    private final DecelerateInterpolator easing = new DecelerateInterpolator(1.7f);

    public static boolean isConnected() { return connected != null; }
    static boolean openTaskCards(Context context) {
        if (!RigModes.trusted(context)) return false;
        try {
            context.startActivity(new Intent().setClassName("dev.wired.guard", "dev.wired.guard.RecentActivity")
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
            return true;
        } catch (SecurityException | android.content.ActivityNotFoundException ignored) {
            return false;
        }
    }
    static void profileChanged() {
        if (connected != null) connected.refreshGrip();
    }
    public static boolean isVisible() {
        return connected != null && connected.grip != null && connected.grip.isAttachedToWindow();
    }

    /** Same main thread and :rig_home process as the Flutter host. */
    public static boolean perform(String command) {
        RigGlobalService service = connected;
        if (service == null || !service.unlocked() || command == null) return false;
        int action;
        switch (command) {
            case "home": action = GLOBAL_ACTION_HOME; break;
            case "back": action = GLOBAL_ACTION_BACK; break;
            case "recents": action = GLOBAL_ACTION_RECENTS; break;
            case "notifications": action = GLOBAL_ACTION_NOTIFICATIONS; break;
            case "quickSettings": action = GLOBAL_ACTION_QUICK_SETTINGS; break;
            case "lock":
                if (Build.VERSION.SDK_INT < 28) return false;
                action = GLOBAL_ACTION_LOCK_SCREEN;
                break;
            default: return false;
        }
        return service.performGlobalAction(action);
    }

    @Override protected void onServiceConnected() {
        super.onServiceConnected();
        manager = getSystemService(WindowManager.class);
        placement = getSharedPreferences("rig_edge", MODE_PRIVATE);
        if (!watching) {
            IntentFilter filter = new IntentFilter(Intent.ACTION_SCREEN_OFF);
            filter.addAction(Intent.ACTION_SCREEN_ON);
            filter.addAction(Intent.ACTION_USER_PRESENT);
            filter.addAction(Intent.ACTION_CLOSE_SYSTEM_DIALOGS);
            if (Build.VERSION.SDK_INT >= 33) registerReceiver(state, filter, RECEIVER_NOT_EXPORTED);
            else registerReceiver(state, filter);
            watching = true;
        }
        connected = this;
        refreshGrip();
    }

    @Override public void onAccessibilityEvent(AccessibilityEvent event) { /* No events requested. */ }
    @Override public void onInterrupt() { dismiss(false); }
    @Override public void onConfigurationChanged(Configuration configuration) {
        super.onConfigurationChanged(configuration);
        if (connected == this) refreshGrip();
    }
    @Override public boolean onUnbind(Intent intent) {
        shutdown();
        return super.onUnbind(intent);
    }
    @Override public void onDestroy() {
        shutdown();
        super.onDestroy();
    }

    private void shutdown() {
        if (connected == this) connected = null;
        if (watching) {
            unregisterReceiver(state);
            watching = false;
        }
        clearWindows();
    }

    private final BroadcastReceiver state = new BroadcastReceiver() {
        @Override public void onReceive(Context context, Intent intent) {
            String type = intent.getAction();
            if (Intent.ACTION_SCREEN_OFF.equals(type)) clearWindows();
            else if (Intent.ACTION_CLOSE_SYSTEM_DIALOGS.equals(type)) dismiss(false);
            else refreshGrip();
        }
    };

    private boolean unlocked() {
        KeyguardManager guard = getSystemService(KeyguardManager.class);
        return getSystemService(PowerManager.class).isInteractive()
                && !guard.isKeyguardLocked() && !guard.isDeviceLocked();
    }

    private int dp(float units) { return Math.round(units * getResources().getDisplayMetrics().density); }

    private WindowManager.LayoutParams layout(int width, int height, String title) {
        int flags = WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE
                | WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL;
        WindowManager.LayoutParams p = new WindowManager.LayoutParams(width, height,
                WindowManager.LayoutParams.TYPE_ACCESSIBILITY_OVERLAY, flags, PixelFormat.TRANSLUCENT);
        p.gravity = Gravity.TOP | Gravity.LEFT;
        p.setTitle(title);
        if (Build.VERSION.SDK_INT >= 30) p.setFitInsetsTypes(0);
        return p;
    }

    private void updateBounds() {
        if (Build.VERSION.SDK_INT >= 30) {
            WindowMetrics metrics = manager.getCurrentWindowMetrics();
            safe.set(metrics.getBounds());
            Insets insets = metrics.getWindowInsets().getInsetsIgnoringVisibility(
                    WindowInsets.Type.systemBars() | WindowInsets.Type.displayCutout());
            safe.inset(insets.left, insets.top, insets.right, insets.bottom);
        } else {
            manager.getDefaultDisplay().getRectSize(safe);
        }
        safe.inset(dp(4), dp(8));
    }

    private void refreshGrip() {
        clearWindows();
        if (!unlocked() || "ultra".equals(RigModes.current(this))) return;
        updateBounds();
        right = placement.getBoolean("right", true);
        fraction = placement.getFloat("position", 0.49f);
        gripParams = layout(dp(23), dp(74), "JIMI OS Edge");
        gripParams.x = sideX();
        gripParams.y = safe.top + Math.round(fraction * travel());
        grip = RigEdgePanel.handle(this);
        grip.setOnClickListener(v -> expand());
        grip.setOnTouchListener(new EdgeDrag());
        try {
            manager.addView(grip, gripParams);
            idle();
        } catch (WindowManager.BadTokenException | SecurityException unavailable) {
            grip = null;
        }
    }

    private int travel() { return Math.max(1, safe.height() - gripParams.height); }
    private int sideX() { return right ? safe.right - gripParams.width : safe.left; }

    private void remove(View view) {
        if (view == null) return;
        view.animate().cancel();
        try { manager.removeViewImmediate(view); }
        catch (IllegalArgumentException detached) { /* System already removed the token. */ }
    }

    private void clearWindows() {
        View old = grip;
        grip = null;
        dismiss(false);
        remove(old);
    }

    private void idle() {
        if (grip == null) return;
        grip.animate().cancel();
        grip.animate().alpha(0.62f).translationX((right ? 1 : -1) * dp(4))
                .setDuration(460).setStartDelay(1500).setInterpolator(easing).start();
    }

    private void expand() {
        if (grip == null || panel != null || !unlocked()) return;
        int width = Math.min(dp(306), safe.width());
        int height = Math.min(dp(207), safe.height());
        WindowManager.LayoutParams p = layout(width, height, "JIMI OS Actions");
        p.flags |= WindowManager.LayoutParams.FLAG_WATCH_OUTSIDE_TOUCH;
        p.x = right ? safe.right - width : safe.left;
        p.y = Math.max(safe.top, Math.min(safe.bottom - height,
                gripParams.y + (gripParams.height - height) / 2));
        RigEdgePanel opened = new RigEdgePanel(this, this::choose);
        try { manager.addView(opened, p); }
        catch (WindowManager.BadTokenException | SecurityException unavailable) {
            idle();
            return;
        }
        panel = opened;
        grip.animate().cancel();
        grip.setAlpha(0f);
        opened.setPivotX(right ? width : 0);
        opened.setPivotY(gripParams.y + gripParams.height / 2f - p.y);
        opened.setScaleX(0.56f);
        opened.setScaleY(0.65f);
        opened.setAlpha(0f);
        opened.animate().alpha(1f).scaleX(1f).scaleY(1f).setDuration(220)
                .setInterpolator(easing).start();
    }

    private void dismiss(boolean animate) {
        RigEdgePanel last = panel;
        if (last == null) return;
        last.animate().cancel();
        if (animate && grip != null && last.isAttachedToWindow()) {
            last.animate().scaleX(0.72f).scaleY(0.7f).alpha(0f).setDuration(125)
                    .withEndAction(() -> { if (panel == last) dismiss(false); }).start();
            return;
        }
        panel = null;
        remove(last);
        if (grip != null) {
            grip.setAlpha(1f);
            idle();
        }
    }

    private void choose(String command) {
        if (panel == null) return;
        if ("close".equals(command)) { dismiss(true); return; }
        dismiss(false);
        if (!unlocked()) return;
        boolean ok;
        try {
            if ("rig".equals(command)) {
                ok = RigHomeEntry.open(this);
            } else if ("quickSettings".equals(command)) {
                boolean system = "android".equals(getSharedPreferences("wired.ultra.home", MODE_PRIVATE)
                        .getString("controlCenter", "jimi"));
                ok = (system && perform(command)) || RigHomeEntry.controls(this);
            } else if ("recents".equals(command)) {
                ok = perform(command) || openTaskCards(this);
            } else if ("jimi".equals(command)) {
                ok = RigHomeActivity.launchJimi(this);
            } else if ("settings".equals(command)) {
                startActivity(new Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS)
                        .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
                ok = true;
            } else {
                ok = perform(command);
            }
        } catch (SecurityException | android.content.ActivityNotFoundException unavailable) {
            ok = false;
        }
        if (!ok) Toast.makeText(this, "当前无法执行这项操作", Toast.LENGTH_SHORT).show();
    }

    /** Drag to move, or hold then slide to an action. The system retains back gestures. */
    private final class EdgeDrag implements View.OnTouchListener {
        final int slop = ViewConfiguration.get(RigGlobalService.this).getScaledTouchSlop();
        float startX, startY;
        int initialX, initialY;
        boolean moving, tracking, cancelled;
        final Runnable hold = () -> {
            if (grip == null || grip.getTag() != this || cancelled) return;
            grip.performHapticFeedback(HapticFeedbackConstants.LONG_PRESS);
            expand();
            tracking = panel != null;
        };

        @Override public boolean onTouch(View v, MotionEvent event) {
            if (grip != v) { v.removeCallbacks(hold); return true; }
            int type = event.getActionMasked();
            if (type == MotionEvent.ACTION_DOWN) {
                v.setTag(this);
                v.animate().cancel();
                v.animate().alpha(1f).translationX(0).setStartDelay(0).setDuration(95).start();
                startX = event.getRawX();
                startY = event.getRawY();
                initialX = gripParams.x;
                initialY = gripParams.y;
                moving = tracking = cancelled = false;
                v.postDelayed(hold, ViewConfiguration.getLongPressTimeout());
                return true;
            }
            if (type == MotionEvent.ACTION_POINTER_DOWN) {
                cancelled = true;
                v.removeCallbacks(hold);
                return true;
            }
            int dx = Math.round(event.getRawX() - startX);
            int dy = Math.round(event.getRawY() - startY);
            if (type == MotionEvent.ACTION_MOVE && !cancelled) {
                if (tracking) {
                    if (panel != null) panel.highlight(event.getRawX(), event.getRawY());
                } else if (moving || Math.abs(dx) > slop || Math.abs(dy) > slop) {
                    v.removeCallbacks(hold);
                    moving = true;
                    gripParams.y = Math.max(safe.top, Math.min(safe.top + travel(), initialY + dy));
                    gripParams.x = Math.max(safe.left, Math.min(safe.right - gripParams.width, initialX + dx));
                    manager.updateViewLayout(v, gripParams);
                }
            }
            if (type == MotionEvent.ACTION_UP || type == MotionEvent.ACTION_CANCEL) {
                v.removeCallbacks(hold);
                cancelled |= type == MotionEvent.ACTION_CANCEL;
                if (tracking) {
                    if (cancelled) dismiss(false);
                    else if (panel != null && panel.selection != null) choose(panel.selection);
                } else if (moving) {
                    if (cancelled) { gripParams.x = initialX; gripParams.y = initialY; }
                    right = gripParams.x + gripParams.width / 2 > safe.centerX();
                    fraction = (gripParams.y - safe.top) / (float) travel();
                    placement.edit().putBoolean("right", right).putFloat("position", fraction).apply();
                    gripParams.x = sideX();
                    manager.updateViewLayout(v, gripParams);
                    idle();
                } else if (!cancelled) v.performClick();
                else idle();
            }
            return true;
        }
    }
}
