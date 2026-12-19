package dev.wired.guard;

import android.app.Activity;
import android.content.res.ColorStateList;
import android.content.res.Configuration;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.Insets;
import android.graphics.Paint;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.RippleDrawable;
import android.os.Bundle;
import android.text.TextUtils;
import android.view.Gravity;
import android.view.View;
import android.view.Window;
import android.view.WindowInsets;
import android.view.WindowInsetsController;
import android.widget.LinearLayout;
import android.widget.TextView;

import static android.view.ViewGroup.LayoutParams.MATCH_PARENT;
import static android.view.ViewGroup.LayoutParams.WRAP_CONTENT;

/** The same light and dark surfaces as JIMI OS settings, without a Flutter engine. */
abstract class GuardPage extends Activity {
    int ink, muted, accent, container, selectedFill, onAccent, surface;
    private int ripple;
    private boolean dark;

    @Override protected void onCreate(Bundle state) {
        super.onCreate(state);
        dark = (getResources().getConfiguration().uiMode & Configuration.UI_MODE_NIGHT_MASK)
                == Configuration.UI_MODE_NIGHT_YES;
        surface = dark ? 0xff10141b : 0xffdceaf9;
        container = dark ? 0xff1a222f : 0xfff9f9fc;
        ink = dark ? 0xffe6eaf1 : 0xff101b2c;
        muted = dark ? 0xffc3c7cf : 0xff414c5b;
        // Match Android's Quick Settings accent, including user palette changes.
        accent = getColor(dark ? android.R.color.system_accent1_200 : android.R.color.system_accent1_600);
        selectedFill = getColor(dark ? android.R.color.system_accent1_700 : android.R.color.system_accent1_100);
        onAccent = dark ? getColor(android.R.color.system_accent1_800) : Color.WHITE;
        ripple = (accent & 0x00ffffff) | (dark ? 0x33000000 : 0x20000000);
        getWindow().setDecorFitsSystemWindows(false);
        applyBars(getWindow());
    }

    @Override public void onWindowFocusChanged(boolean focus) {
        super.onWindowFocusChanged(focus);
        if (focus) applyBars(getWindow());
    }

    final void applyBars(Window window) {
        window.setStatusBarColor(Color.TRANSPARENT);
        window.setNavigationBarColor(Color.TRANSPARENT);
        window.setNavigationBarDividerColor(Color.TRANSPARENT);
        window.setStatusBarContrastEnforced(false);
        window.setNavigationBarContrastEnforced(false);
        // PhoneWindow has no decor yet during Activity.onCreate on LineageOS 20.
        // Ask the decor directly and retry on focus if it is not attached yet.
        WindowInsetsController bars = window.getDecorView().getWindowInsetsController();
        if (bars == null) return;
        int mask = WindowInsetsController.APPEARANCE_LIGHT_STATUS_BARS
                | WindowInsetsController.APPEARANCE_LIGHT_NAVIGATION_BARS;
        bars.setSystemBarsAppearance(dark ? 0 : mask, mask);
        bars.setSystemBarsBehavior(WindowInsetsController.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE);
        bars.hide(WindowInsets.Type.navigationBars());
    }

    final int dp(int n) {
        return Math.round(n * getResources().getDisplayMetrics().density);
    }

    final void edgeToEdge(LinearLayout root) {
        root.setBackgroundColor(surface);
        root.setOnApplyWindowInsetsListener((view, insets) -> {
            // Paint through the bottom inset, keep tap targets clear of the gesture.
            Insets safe = insets.getInsetsIgnoringVisibility(WindowInsets.Type.systemBars()
                    | WindowInsets.Type.displayCutout());
            int width = getWindowManager().getCurrentWindowMetrics().getBounds().width();
            int margin = Math.max(0, (width - safe.left - safe.right - dp(660)) / 2);
            view.setPadding(safe.left + margin, safe.top + dp(4), safe.right + margin,
                    Math.max(dp(12), safe.bottom));
            return insets;
        });
    }

    final LinearLayout box(boolean vertical) {
        LinearLayout layout = new LinearLayout(this);
        layout.setOrientation(vertical ? LinearLayout.VERTICAL : LinearLayout.HORIZONTAL);
        if (!vertical) layout.setGravity(Gravity.CENTER_VERTICAL);
        return layout;
    }

    final GradientDrawable shape(int color, int radius) {
        GradientDrawable fill = new GradientDrawable();
        fill.setColor(color);
        fill.setCornerRadius(dp(radius));
        return fill;
    }

    final void action(View view, GradientDrawable fill, View.OnClickListener click) {
        view.setFilterTouchesWhenObscured(true);
        view.setFocusable(true);
        // A transparent fill alone would mask the entire touch ripple.
        GradientDrawable mask = null;
        if (fill.getColor() != null && fill.getColor().getDefaultColor() == Color.TRANSPARENT) {
            mask = shape(Color.WHITE, 0);
            mask.setCornerRadius(fill.getCornerRadius());
            fill = null;
        }
        view.setBackground(new RippleDrawable(ColorStateList.valueOf(ripple), fill, mask));
        view.setOnClickListener(click);
    }

    final TextView text(String value, int size, int color, boolean bold) {
        TextView view = new TextView(this);
        view.setText(value);
        view.setTextSize(size);
        view.setTextColor(color);
        view.setIncludeFontPadding(false);
        view.setLineSpacing(dp(3), 1);
        if (bold) view.setTypeface(Typeface.create("sans-serif-medium", Typeface.NORMAL));
        return view;
    }

    final TextView button(String label, boolean primary, View.OnClickListener click) {
        TextView view = text(label, 15, primary ? onAccent : accent, true);
        view.setGravity(Gravity.CENTER);
        view.setMinHeight(dp(48));
        view.setPadding(dp(14), dp(8), dp(14), dp(8));
        action(view, shape(primary ? accent : Color.TRANSPARENT, 26), click);
        return view;
    }

    final TextView heading(LinearLayout root, String value, View end, View.OnClickListener backAction) {
        LinearLayout bar = box(false);
        bar.setPaddingRelative(dp(4), dp(4), dp(10), dp(4));
        View back = new View(this) {
            final Paint stroke = new Paint(Paint.ANTI_ALIAS_FLAG);
            @Override protected void onDraw(Canvas c) {
                stroke.setStrokeWidth(dp(2));
                stroke.setStrokeCap(Paint.Cap.ROUND);
                stroke.setColor(ink);
                if (getLayoutDirection() == View.LAYOUT_DIRECTION_RTL) c.scale(-1, 1, dp(24), dp(24));
                c.drawLine(dp(16), dp(24), dp(32), dp(24), stroke);
                c.drawLine(dp(16), dp(24), dp(23), dp(17), stroke);
                c.drawLine(dp(16), dp(24), dp(23), dp(31), stroke);
            }
        };
        back.setContentDescription("返回");
        action(back, shape(Color.TRANSPARENT, 24), backAction);
        bar.addView(back, dp(48), dp(48));
        boolean compact = getResources().getConfiguration().screenHeightDp < 540;
        TextView title = text(value, compact ? 21 : 28, ink, false);
        title.setSingleLine();
        title.setEllipsize(TextUtils.TruncateAt.END);
        title.setAccessibilityHeading(true);
        // A plain View measured with AT_MOST consumes all available height.
        // This spacer may expand horizontally only.
        bar.addView(compact ? title : new View(this),
                new LinearLayout.LayoutParams(0, compact ? WRAP_CONTENT : 0, 1));
        if (end != null) bar.addView(end);
        root.addView(bar, MATCH_PARENT, WRAP_CONTENT);
        if (!compact) {
            int top = getResources().getConfiguration().screenHeightDp < 630 ? 12 : 26;
            title.setPaddingRelative(dp(20), dp(top), dp(20), dp(18));
            root.addView(title, MATCH_PARENT, WRAP_CONTENT);
        }
        return title;
    }
}
