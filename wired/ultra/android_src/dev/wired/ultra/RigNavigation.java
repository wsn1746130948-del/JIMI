package dev.wired.ultra;

import android.app.Activity;
import android.graphics.Color;
import android.os.Build;
import android.view.View;
import android.view.Window;
import android.view.WindowInsets;
import android.view.WindowInsetsController;

/** Let Android own temporary gestures and the IME. Only hide this window's bottom bar. */
public final class RigNavigation {
    private final Window window;
    private final View content;
    private final boolean anchorHome;
    private boolean keyboard;
    private int homeEdge;
    private final Runnable restore = this::apply;

    public RigNavigation(Activity activity, boolean anchorHome) {
        this.window = activity.getWindow();
        if (Build.VERSION.SDK_INT >= 33) activity.setRecentsScreenshotEnabled(false);
        this.anchorHome = anchorHome;
        content = activity.findViewById(android.R.id.content);
        if (Build.VERSION.SDK_INT >= 30) {
            // Leave the FlutterView's own IME/inset listeners intact.
            content.setOnApplyWindowInsetsListener((view, insets) -> {
                boolean typing = insets.isVisible(WindowInsets.Type.ime());
                boolean navigationVisible = insets.isVisible(WindowInsets.Type.navigationBars());
                if (typing != keyboard || (!typing && navigationVisible)) {
                    keyboard = typing;
                    // System gestures and the IME can reveal the bar without a new
                    // focus event. Recheck once, never spin a frame callback.
                    if (typing) content.removeCallbacks(restore);
                    else if (!content.getHandler().hasCallbacks(restore)) {
                        content.postDelayed(restore, navigationVisible ? 650 : 240);
                    }
                }
                if (!this.anchorHome) return insets;
                // The registered HOME wallpaper, actor and dock share a stable
                // physical anchor. Keep that inset for layout, never for painting.
                int nav = WindowInsets.Type.navigationBars();
                homeEdge = insets.getInsetsIgnoringVisibility(
                        WindowInsets.Type.systemGestures() | nav).bottom;
                return new WindowInsets.Builder(insets)
                        .setInsets(nav, insets.getInsetsIgnoringVisibility(nav)).build();
            });
        }
        configure();
    }

    boolean startsAtHomeEdge(float y) {
        if (!anchorHome || keyboard || homeEdge <= 0 || !content.hasWindowFocus()) return false;
        int height = window.getDecorView().getHeight();
        return height > homeEdge && y >= height - homeEdge && y < height;
    }

    @SuppressWarnings("deprecation")
    private void configure() {
        if (Build.VERSION.SDK_INT >= 30) window.setDecorFitsSystemWindows(false);
        window.setNavigationBarColor(Color.TRANSPARENT);
        if (Build.VERSION.SDK_INT >= 28) window.setNavigationBarDividerColor(Color.TRANSPARENT);
        if (Build.VERSION.SDK_INT >= 29) window.setNavigationBarContrastEnforced(false);
    }

    @SuppressWarnings("deprecation")
    public void apply() {
        if (keyboard || !content.isAttachedToWindow() || !content.hasWindowFocus()) return;
        configure();
        if (Build.VERSION.SDK_INT >= 30) {
            WindowInsetsController bars = window.getInsetsController();
            if (bars == null) return;
            bars.setSystemBarsBehavior(WindowInsetsController.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE);
            bars.hide(WindowInsets.Type.navigationBars());
        } else {
            View decor = window.getDecorView();
            decor.setSystemUiVisibility(decor.getSystemUiVisibility()
                    | View.SYSTEM_UI_FLAG_LAYOUT_STABLE | View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION
                    | View.SYSTEM_UI_FLAG_HIDE_NAVIGATION | View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY);
        }
    }

    public void close() {
        content.removeCallbacks(restore);
        if (Build.VERSION.SDK_INT >= 30) content.setOnApplyWindowInsetsListener(null);
    }
}
