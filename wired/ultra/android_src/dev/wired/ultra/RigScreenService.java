package dev.wired.ultra;

import android.accessibilityservice.AccessibilityService;
import android.accessibilityservice.AccessibilityServiceInfo;
import android.app.Activity;
import android.content.Intent;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.view.Gravity;
import android.view.Window;
import android.view.WindowInsets;
import android.view.WindowInsetsController;
import android.view.WindowManager;
import android.view.accessibility.AccessibilityEvent;
import android.widget.Toast;
import java.util.Collections;
import java.util.Map;
import io.flutter.plugin.common.MethodChannel;

/** An optional service in :rig_home. No event listener, screenshots or arbitrary gestures. */
public final class RigScreenService extends AccessibilityService {
    private static RigScreenService active;
    private final RigScreenTargets targets = new RigScreenTargets();
    private final Handler main = new Handler(Looper.getMainLooper());
    private final Runnable timeout = this::reset;
    private Activity owner;
    private WindowManager.LayoutParams original;
    private int previewTop;
    private boolean subscribed;
    private int generation;
    static boolean isConnected() { return active != null; }

    @Override protected void onServiceConnected() {
        super.onServiceConnected();
        active = this;
    }
    @Override public void onAccessibilityEvent(AccessibilityEvent event) {}
    @Override public void onInterrupt() { reset(); }
    @Override public boolean onUnbind(Intent intent) {
        if (active == this) active = null;
        reset();
        return super.onUnbind(intent);
    }

    private void windows(boolean on) {
        if (subscribed == on) return;
        AccessibilityServiceInfo info = getServiceInfo();
        if (info == null) return;
        int flags = AccessibilityServiceInfo.FLAG_RETRIEVE_INTERACTIVE_WINDOWS
                | AccessibilityServiceInfo.FLAG_REPORT_VIEW_IDS;
        info.flags = on ? info.flags | flags : info.flags & ~flags;
        setServiceInfo(info);
        subscribed = on;
    }

    private void detach() {
        if (owner != null && original != null && !owner.isDestroyed() && !owner.isFinishing()) {
            owner.getWindow().setAttributes(original);
        }
        owner = null;
        original = null;
    }

    private void reset() {
        ++generation;
        main.removeCallbacks(timeout);
        targets.clear();
        detach();
        try { windows(false); } catch (RuntimeException closed) { subscribed = false; }
    }

    static void leave(Activity host) {
        if (active != null && active.owner == host) active.reset();
    }

    private static boolean focused(Activity a) {
        return a instanceof RigAssistActivity && !a.isFinishing() && !a.isDestroyed()
                && a.hasWindowFocus() && !"ultra".equals(RigModes.current(a));
    }

    static void handle(Activity host, String command, Object args, MethodChannel.Result result) {
        RigScreenService service = active;
        if ("screenClear".equals(command)) {
            leave(host);
            result.success(null);
            return;
        }
        if ("screenScan".equals(command)) {
            if (service == null || !focused(host)) {
                result.success(Collections.singletonMap("error", service == null ? "disabled" : "inactive"));
                return;
            }
            service.scan(host, result);
            return;
        }
        if (service == null || service.owner != host || !focused(host) || !(args instanceof Map)) {
            result.success(false);
            return;
        }
        Map<?,?> map = (Map<?,?>) args;
        String ticket = map.get("token") instanceof String ? (String)map.get("token") : "";
        if ("screenCheck".equals(command) && service.panelMoving(host)) {
            // The compact panel moves when the IME closes. Wait for the
            // original bounds before rechecking the exact same candidates.
            if (Build.VERSION.SDK_INT >= 30) {
                WindowInsetsController controller = host.getWindow().getInsetsController();
                if (controller != null) controller.hide(WindowInsets.Type.ime());
            }
            service.afterKeyboard(host, ticket, result, service.generation, 12);
            return;
        }
        if (!service.targets.stillValid(service, ticket)) {
            service.reset();
            result.success(false);
            return;
        }
        if ("screenCheck".equals(command)) {
            result.success(true);
            return;
        }
        if (!"screenClick".equals(command) || !(map.get("id") instanceof String)) {
            result.success(false);
            return;
        }
        // Only a confirmed operation may outlive this Activity. It has no
        // coordinates or fallback, and the original window must regain focus.
        String id = (String)map.get("id");
        int turn = ++service.generation;
        service.owner = null;
        service.original = null;
        result.success(true);
        host.finish();
        service.main.postDelayed(() -> {
            if (active != service || turn != service.generation) return;
            boolean ok = service.targets.click(service, ticket, id);
            service.reset();
            if (!ok) Toast.makeText(service, "页面已变化，未点击", Toast.LENGTH_SHORT).show();
        }, 380);
    }

    private static boolean keyboardVisible(Activity host) {
        if (Build.VERSION.SDK_INT < 30) return false;
        WindowInsets insets = host.getWindow().getDecorView().getRootWindowInsets();
        return insets != null && insets.isVisible(WindowInsets.Type.ime());
    }

    private static int windowTop(Activity activity) {
        int[] location = new int[2];
        activity.getWindow().getDecorView().getLocationOnScreen(location);
        return location[1];
    }

    private boolean panelMoving(Activity activity) {
        // A window that already fits the IME may report zero local IME
        // insets. Its screen position still changes while the keyboard moves.
        return keyboardVisible(activity) || windowTop(activity) != previewTop;
    }

    private void afterKeyboard(Activity host, String ticket, MethodChannel.Result result,
                               int turn, int attempts) {
        main.postDelayed(() -> {
            if (active != this || turn != generation || owner != host || !focused(host)) {
                result.success(false);
                return;
            }
            if (panelMoving(host) && attempts > 1) {
                afterKeyboard(host, ticket, result, turn, attempts - 1);
                return;
            }
            boolean ok = !panelMoving(host) && targets.stillValid(this, ticket);
            if (!ok) reset();
            result.success(ok);
        }, attempts == 12 ? 420 : 55);
    }

    private void scan(Activity host, MethodChannel.Result result) {
        reset();
        owner = host;
        final int turn = generation;
        try {
            // Keep the target visible around a floating control panel. A full-width
            // sheet makes covered rows non-interactive on Android 13.
            Window window = host.getWindow();
            original = new WindowManager.LayoutParams();
            original.copyFrom(window.getAttributes());
            WindowManager.LayoutParams panel = new WindowManager.LayoutParams();
            panel.copyFrom(original);
            panel.gravity = Gravity.BOTTOM | Gravity.CENTER_HORIZONTAL;
            float density = host.getResources().getDisplayMetrics().density;
            int w = window.getDecorView().getWidth();
            int h = window.getDecorView().getHeight();
            panel.width = Math.min(w - Math.round(24 * density), Math.round(500 * density));
            float font = host.getResources().getConfiguration().fontScale;
            int heightDp = w / density < 375 || font > 1.15f ? 390 : 322;
            panel.height = Math.min(Math.round(h * .63f), Math.round(heightDp * density));
            panel.y = Math.round(14 * density);
            panel.flags |= WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL |
                    WindowManager.LayoutParams.FLAG_DIM_BEHIND;
            panel.dimAmount = .21f;
            if (Build.VERSION.SDK_INT >= 30) {
                // A fixed-height Flutter surface is not a native EditText.
                // ADJUST_PAN alone leaves it entirely behind a tall keyboard.
                panel.setFitInsetsTypes(WindowInsets.Type.ime());
                panel.setFitInsetsSides(WindowInsets.Side.BOTTOM);
                panel.softInputMode = WindowManager.LayoutParams.SOFT_INPUT_ADJUST_NOTHING;
            } else {
                panel.softInputMode = WindowManager.LayoutParams.SOFT_INPUT_ADJUST_PAN;
            }
            window.setAttributes(panel);
            windows(true);
        } catch (RuntimeException unavailable) {
            reset();
            result.success(Collections.singletonMap("error", "unavailable"));
            return;
        }
        main.postDelayed(() -> {
            if (turn != generation || owner != host || !focused(host)) {
                if (turn == generation) reset();
                result.success(Collections.singletonMap("error", "inactive"));
                return;
            }
            previewTop = windowTop(host);
            Map<String, Object> data = targets.scan(this);
            if (Boolean.TRUE.equals(data.get("ok"))) main.postDelayed(timeout, 90000);
            else reset();
            result.success(data);
        }, 350);
    }
}
