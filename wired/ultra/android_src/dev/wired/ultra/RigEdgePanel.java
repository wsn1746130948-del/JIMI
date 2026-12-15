package dev.wired.ultra;

import android.content.Context;
import android.graphics.Canvas;
import android.graphics.Paint;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.RippleDrawable;
import android.content.res.ColorStateList;
import android.os.Build;
import android.view.Gravity;
import android.view.HapticFeedbackConstants;
import android.view.MotionEvent;
import android.view.View;
import android.widget.LinearLayout;
import android.widget.TextView;

/** Locally drawn controls, independent of Flutter and the JIMI process. */
final class RigEdgePanel extends LinearLayout {
    interface Commands { void send(String command); }
    private static final int MINT = 0xffa1fff1;
    private static final int BLUE = 0xff9fcaff;
    private static final int WHITE = 0xfff3f9ff;
    private final Commands commands;
    private final View[] buttons = new View[8];
    private final int[] location = new int[2];
    String selection;

    static View handle(Context context) {
        int unit = Math.max(1, Math.round(context.getResources().getDisplayMetrics().density));
        View grip = new View(context);
        grip.setContentDescription("JimiRig 全局侧栏，轻触打开，长按滑动选择，拖动调整位置");
        GradientDrawable mark = new GradientDrawable(GradientDrawable.Orientation.TOP_BOTTOM,
                new int[]{0xe8c2fff4, 0xfa88e7fc, 0xe1a19aff});
        mark.setCornerRadius(12 * unit);
        mark.setStroke(1, 0xb2101a3a);
        grip.setBackground(new android.graphics.drawable.InsetDrawable(mark,
                Math.round(8.5f * context.getResources().getDisplayMetrics().density),
                10 * unit, Math.round(8.5f * context.getResources().getDisplayMetrics().density), 10 * unit));
        return grip;
    }

    RigEdgePanel(Context context, Commands commands) {
        super(context);
        this.commands = commands;
        setOrientation(VERTICAL);
        setPadding(dp(10), dp(4), dp(10), dp(10));
        GradientDrawable glass = new GradientDrawable(GradientDrawable.Orientation.TL_BR,
                new int[]{0xf0223946, 0xf5091227, 0xf0121339});
        glass.setCornerRadius(dp(27));
        glass.setStroke(dp(1), 0x5584e3ed);
        setBackground(glass);
        LinearLayout head = new LinearLayout(context);
        head.setGravity(Gravity.CENTER_VERTICAL);
        TextView title = text("Jimi", 16, MINT);
        title.setGravity(Gravity.START | Gravity.CENTER_VERTICAL);
        title.setTypeface(Typeface.create("sans-serif-medium", Typeface.NORMAL));
        title.setPadding(dp(12), 0, 0, 0);
        head.addView(title, new LayoutParams(0, LayoutParams.MATCH_PARENT, 1));
        head.addView(headerAction("设置", "settings"), dp(55), LayoutParams.MATCH_PARENT);
        head.addView(headerAction("收起", "close"), dp(55), LayoutParams.MATCH_PARENT);
        addView(head, new LayoutParams(LayoutParams.MATCH_PARENT, dp(45)));
        String[] tags = {"rig", "jimi", "recents", "back", "notifications", "quickSettings", "home", "lock"};
        String[] labels = {"Jimi", "JimiRig", "最近任务", "返回", "通知", "控制中心", "系统主页", "锁屏"};
        for (int row = 0; row < 2; row++) {
            LinearLayout line = new LinearLayout(context);
            addView(line, new LayoutParams(LayoutParams.MATCH_PARENT, 0, 1));
            for (int col = 0; col < 4; col++) {
                int index = row * 4 + col;
                int color = index < 2 ? MINT : BLUE;
                String tag = tags[index];
                LinearLayout button = new LinearLayout(context);
                button.setTag(tag);
                button.setGravity(Gravity.CENTER);
                button.setOrientation(VERTICAL);
                button.setContentDescription(labels[index]);
                button.setBackground(tile(index < 2 ? 0x1863ffeb : 0x0fffffff));
                button.addView(new Glyph(context, index, color), dp(24), dp(24));
                TextView label = text(labels[index], 11.5f, WHITE);
                label.setPadding(0, dp(5), 0, 0);
                button.addView(label);
                button.setOnClickListener(v -> commands.send(tag));
                if (index == 7 && Build.VERSION.SDK_INT < 28) {
                    button.setEnabled(false);
                    button.setAlpha(0.36f);
                }
                LayoutParams item = new LayoutParams(0, LayoutParams.MATCH_PARENT, 1);
                int spacing = dp(3);
                item.setMargins(spacing, spacing, spacing, spacing);
                line.addView(button, item);
                buttons[index] = button;
            }
        }
    }

    private RippleDrawable tile(int fill) {
        GradientDrawable surface = new GradientDrawable();
        surface.setColor(fill);
        surface.setCornerRadius(dp(17));
        return new RippleDrawable(ColorStateList.valueOf(0x5584f3dd), surface, null);
    }

    private TextView headerAction(String label, String tag) {
        TextView button = text(label, 13, WHITE);
        button.setBackground(tile(0x01ffffff));
        button.setOnClickListener(v -> commands.send(tag));
        return button;
    }

    private int dp(float value) { return Math.round(value * getResources().getDisplayMetrics().density); }

    private TextView text(String label, float size, int color) {
        TextView text = new TextView(getContext());
        text.setGravity(Gravity.CENTER);
        text.setText(label);
        text.setTextSize(size);
        text.setTextColor(color);
        text.setSingleLine(true);
        text.setIncludeFontPadding(false);
        return text;
    }

    @Override public boolean dispatchTouchEvent(MotionEvent event) {
        if (event.getActionMasked() == MotionEvent.ACTION_OUTSIDE) {
            commands.send("close");
            return false;
        }
        return super.dispatchTouchEvent(event);
    }

    void highlight(float screenX, float screenY) {
        String target = null;
        for (View button : buttons) {
            button.getLocationOnScreen(location);
            float x = screenX - location[0], y = screenY - location[1];
            boolean inside = button.isEnabled() && x >= 0 && y >= 0
                    && x < button.getWidth() && y < button.getHeight();
            if (inside) target = (String) button.getTag();
            if (button.isPressed() != inside) {
                button.setPressed(inside);
                float scale = inside ? 1.07f : 1;
                button.animate().scaleX(scale).scaleY(scale).setDuration(105).start();
            }
        }
        if (target != null && !target.equals(selection)) performHapticFeedback(HapticFeedbackConstants.CLOCK_TICK);
        selection = target;
    }

    private static final class Glyph extends View {
        final Paint pen = new Paint(Paint.ANTI_ALIAS_FLAG);
        final int icon;

        Glyph(Context context, int icon, int color) {
            super(context);
            this.icon = icon;
            pen.setColor(color);
            pen.setStrokeWidth(1.75f);
            pen.setStrokeCap(Paint.Cap.ROUND);
            pen.setStrokeJoin(Paint.Join.ROUND);
            pen.setStyle(Paint.Style.STROKE);
        }

        @Override protected void onDraw(Canvas canvas) {
            canvas.scale(getWidth() / 24f, getHeight() / 24f);
            switch (icon) {
                case 0:
                    canvas.drawLine(4, 4, 4, 13, pen);
                    canvas.drawArc(4, 5, 20, 21, 0, 180, false, pen);
                    canvas.drawLine(20, 4, 20, 13, pen);
                    canvas.drawLine(12, 3, 12, 12, pen);
                    break;
                case 1:
                    canvas.drawRoundRect(2, 3, 22, 19, 7, 7, pen);
                    canvas.drawLine(9, 19, 6, 22, pen);
                    canvas.drawLine(8, 9, 8, 12, pen);
                    canvas.drawLine(16, 9, 16, 12, pen);
                    break;
                case 2:
                    canvas.drawRoundRect(6, 3, 18, 21, 3, 3, pen);
                    canvas.drawLine(2, 7, 2, 17, pen);
                    canvas.drawLine(22, 7, 22, 17, pen);
                    break;
                case 3:
                    canvas.drawLine(15, 4, 7, 12, pen);
                    canvas.drawLine(7, 12, 15, 20, pen);
                    break;
                case 4:
                    canvas.drawArc(5, 3, 19, 17, 180, 180, false, pen);
                    canvas.drawLine(5, 10, 3, 17, pen);
                    canvas.drawLine(19, 10, 21, 17, pen);
                    canvas.drawLine(3, 17, 21, 17, pen);
                    canvas.drawArc(9, 16, 15, 22, 26, 128, false, pen);
                    break;
                case 5:
                    canvas.drawRoundRect(2, 3, 22, 10, 4, 4, pen);
                    canvas.drawCircle(7, 6.5f, 1, pen);
                    canvas.drawRoundRect(2, 14, 22, 21, 4, 4, pen);
                    canvas.drawCircle(17, 17.5f, 1, pen);
                    break;
                case 6:
                    canvas.drawCircle(12, 12, 9, pen);
                    canvas.drawCircle(12, 12, 4, pen);
                    break;
                case 7:
                    canvas.drawRoundRect(4, 10, 20, 21, 3, 3, pen);
                    canvas.drawArc(7, 2, 17, 12, 180, 180, false, pen);
                    canvas.drawLine(7, 7, 7, 10, pen);
                    canvas.drawLine(17, 7, 17, 10, pen);
                    canvas.drawLine(12, 14, 12, 17, pen);
                    break;
            }
        }
    }
}
