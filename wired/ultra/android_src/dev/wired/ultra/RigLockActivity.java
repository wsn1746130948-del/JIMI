package dev.wired.ultra;

import android.app.Activity;
import android.app.KeyguardManager;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.res.Configuration;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.LinearGradient;
import android.graphics.Paint;
import android.graphics.Shader;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.os.BatteryManager;
import android.os.Build;
import android.os.Bundle;
import android.os.Process;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.MotionEvent;
import android.view.View;
import android.view.Window;
import android.view.WindowManager;
import android.widget.FrameLayout;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.TextClock;
import android.widget.TextView;

import java.io.File;

/** Local, non-exported lock face. Android remains the only authentication UI. */
public final class RigLockActivity extends Activity {
    private boolean preview, listening, dismissing;
    private float startX, startY;
    private FrameLayout face;
    private TextView charge, swipe;
    private ImageView wallpaper;
    private final BroadcastReceiver battery = new BroadcastReceiver() {
        @Override public void onReceive(Context context, Intent state) {
            int level = state.getIntExtra(BatteryManager.EXTRA_LEVEL, -1);
            int scale = state.getIntExtra(BatteryManager.EXTRA_SCALE, 0);
            int status = state.getIntExtra(BatteryManager.EXTRA_STATUS, -1);
            if (level < 0 || scale <= 0 || level > scale) return;
            showCharge(Math.round(100f * level / scale), status);
        }
    };

    private void showCharge(int percent, int status) {
        if (percent < 0 || percent > 100) return;
        boolean charging = status == BatteryManager.BATTERY_STATUS_CHARGING;
        String prefix = charging ? "充电中   " : status == BatteryManager.BATTERY_STATUS_FULL ? "已充满   " : "";
        charge.setText(prefix + percent + "%");
        charge.setTextColor(charging ? 0xffa0ffdf : Color.WHITE);
        charge.setVisibility(View.VISIBLE);
    }

    @Override protected void onCreate(Bundle state) {
        super.onCreate(state);
        preview = getIntent().getBooleanExtra(RigLockController.PREVIEW, false);
        if (!preview && !RigLockController.canShow(this)) { finish(); return; }
        Window window = getWindow();
        if (Build.VERSION.SDK_INT >= 27) setShowWhenLocked(!preview);
        else if (!preview) window.addFlags(WindowManager.LayoutParams.FLAG_SHOW_WHEN_LOCKED);
        window.setStatusBarColor(Color.TRANSPARENT);
        window.setNavigationBarColor(Color.TRANSPARENT);
        if (Build.VERSION.SDK_INT >= 29) window.setNavigationBarContrastEnforced(false);
        if (Build.VERSION.SDK_INT >= 30) window.setDecorFitsSystemWindows(false);
        else window.getDecorView().setSystemUiVisibility(View.SYSTEM_UI_FLAG_LAYOUT_STABLE
                | View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN | View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION);
        if (!preview) RigLockController.attach(this);
        buildFace();
        loadWallpaper();
    }

    @Override protected void onStart() {
        super.onStart();
        if (isFinishing()) return;
        IntentFilter filter = new IntentFilter(Intent.ACTION_BATTERY_CHANGED);
        // Show an initial measurement even if this ROM delays delivery of
        // the sticky intent to a non-exported receiver until the next change.
        BatteryManager manager = getSystemService(BatteryManager.class);
        if (manager != null) {
            showCharge(manager.getIntProperty(BatteryManager.BATTERY_PROPERTY_CAPACITY),
                    manager.getIntProperty(BatteryManager.BATTERY_PROPERTY_STATUS));
        }
        Intent initial = Build.VERSION.SDK_INT >= 33
                ? registerReceiver(battery, filter, RECEIVER_NOT_EXPORTED)
                : registerReceiver(battery, filter);
        if (initial != null) battery.onReceive(this, initial);
        listening = true;
    }

    @Override protected void onResume() {
        super.onResume();
        // A background launch can be deferred until after the device is unlocked.
        if (!preview && !RigLockController.canShow(this)) finish();
    }

    @Override protected void onStop() {
        if (listening) unregisterReceiver(battery);
        listening = false;
        if (preview && !isFinishing() && !isChangingConfigurations()) finish();
        super.onStop();
    }

    @Override protected void onDestroy() {
        if (wallpaper != null) wallpaper.setImageDrawable(null);
        super.onDestroy();
    }

    @Override public void finish() {
        super.finish();
        // Do not scale or fade the same wallpaper a second time during unlock.
        overridePendingTransition(0, 0);
    }

    private int dp(float value) {
        return Math.round(value * getResources().getDisplayMetrics().density);
    }

    private FrameLayout.LayoutParams place(int gravity, int horizontal, int vertical) {
        FrameLayout.LayoutParams params = new FrameLayout.LayoutParams(-2, -2, gravity);
        params.setMargins(dp(horizontal), dp(vertical), dp(horizontal), dp(vertical));
        return params;
    }

    private <T extends TextView> T style(T view, float size, String font) {
        view.setTextSize(TypedValue.COMPLEX_UNIT_DIP, size);
        view.setTypeface(Typeface.create(font, Typeface.NORMAL));
        view.setGravity(Gravity.CENTER);
        view.setIncludeFontPadding(false);
        view.setTextColor(Color.WHITE);
        view.setShadowLayer(dp(9), 0, dp(1), 0x6005132a);
        return view;
    }

    private void pill(TextView view) {
        GradientDrawable glass = new GradientDrawable(GradientDrawable.Orientation.TL_BR,
                new int[]{0x50344e73, 0x7709182d});
        glass.setCornerRadius(dp(28));
        glass.setStroke(Math.max(1, dp(.7f)), 0x55ffffff);
        view.setBackground(glass);
        view.setPadding(dp(16), dp(7), dp(16), dp(7));
    }

    private void buildFace() {
        Configuration config = getResources().getConfiguration();
        boolean shortScreen = config.screenHeightDp < 600;
        // Intercept a vertical drag even when it starts on one of the tappable labels.
        FrameLayout root = new FrameLayout(this) {
            @Override public boolean onInterceptTouchEvent(MotionEvent event) {
                if (event.getActionMasked() == MotionEvent.ACTION_DOWN) {
                    startY = event.getY();
                    startX = event.getX();
                    swipe.animate().cancel();
                }
                float dy = startY - event.getY();
                return event.getActionMasked() == MotionEvent.ACTION_MOVE
                        && dy > dp(12) && dy > Math.abs(startX - event.getX());
            }
            @Override public boolean onTouchEvent(MotionEvent event) { return drag(event); }
        };
        wallpaper = new ImageView(this);
        wallpaper.setScaleType(ImageView.ScaleType.CENTER_CROP);
        root.addView(wallpaper, -1, -1);
        face = new FrameLayout(this);
        // The artwork already carries the same contrast treatment as HOME.
        // Only the foreground controls move with the unlock gesture.
        face.setOnApplyWindowInsetsListener((view, insets) -> {
            view.setPadding(insets.getSystemWindowInsetLeft(), insets.getSystemWindowInsetTop(),
                    insets.getSystemWindowInsetRight(), insets.getSystemWindowInsetBottom());
            return insets;
        });
        root.addView(face, -1, -1);

        // Use the same orbits and 22 dp bounds as the Flutter RigMark.
        View mark = new View(this) {
            private final Paint line = new Paint(Paint.ANTI_ALIAS_FLAG);
            private final Paint dot = new Paint(Paint.ANTI_ALIAS_FLAG);
            @Override protected void onSizeChanged(int w, int h, int oldW, int oldH) {
                line.setStrokeWidth(w * .081f);
                line.setStyle(Paint.Style.STROKE);
                line.setShader(new LinearGradient(0, 0, w, h,
                        new int[]{0xffa1fff1, 0xffecf9ff, 0xffc0aeff}, null, Shader.TileMode.CLAMP));
                dot.setColor(Color.WHITE);
            }
            @Override protected void onDraw(Canvas canvas) {
                float s = getWidth();
                canvas.translate(s / 2, s / 2);
                for (int turn = -1; turn <= 1; turn += 2) {
                    canvas.save();
                    canvas.rotate(turn * 40.107f);
                    canvas.drawOval(-.22f * s, -.455f * s, .22f * s, .455f * s, line);
                    canvas.restore();
                }
                canvas.drawCircle(0, 0, .065f * s, dot);
            }
        };
        FrameLayout.LayoutParams icon = place(Gravity.TOP | Gravity.START, 24, 13);
        icon.width = icon.height = dp(22);
        face.addView(mark, icon);
        TextView brand = style(new TextView(this), 18, "sans-serif-medium");
        brand.setText(preview ? "Jimi  ·  预览" : "Jimi");
        brand.setMinHeight(dp(34));
        face.addView(brand, place(Gravity.TOP | Gravity.START, 56, 8));
        charge = style(new TextView(this), 14, "sans-serif-medium");
        charge.setVisibility(View.INVISIBLE);
        pill(charge);
        face.addView(charge, place(Gravity.TOP | Gravity.END, 22, 7));

        LinearLayout clock = new LinearLayout(this);
        clock.setGravity(Gravity.CENTER_HORIZONTAL);
        clock.setOrientation(LinearLayout.VERTICAL);
        TextClock time = style(new TextClock(this),
                Math.min(shortScreen ? 52 : 84, config.screenWidthDp * .22f), "sans-serif-thin");
        if (Build.VERSION.SDK_INT >= 28) time.setTypeface(Typeface.create(Typeface.DEFAULT, 200, false));
        time.setLetterSpacing(-.055f);
        // TextClock includes a different font ascent than Flutter's 1.04
        // line height. Align the glyphs, leaving the date row independent.
        time.setTranslationY(-dp(shortScreen ? 4 : 6));
        time.setGravity(Gravity.CENTER);
        time.setHeight(dp(shortScreen ? 54 : 87));
        time.setFontFeatureSettings("tnum");
        time.setFormat24Hour("HH:mm");
        time.setFormat12Hour("HH:mm");
        clock.addView(time);
        TextClock date = style(new TextClock(this), 16, "sans-serif");
        date.setLetterSpacing(.10f);
        date.setTextColor(0xffdae7f8);
        date.setPadding(0, dp(6), 0, 0);
        date.setHeight(dp(32));
        date.setFormat24Hour("M月d日   EEEE");
        date.setFormat12Hour("M月d日   EEEE");
        clock.addView(date);
        face.addView(clock, place(Gravity.TOP | Gravity.CENTER_HORIZONTAL, 0, 48));

        swipe = style(new TextView(this), 16, "sans-serif-medium");
        swipe.setText(preview ? "上滑退出预览" : "上滑解锁");
        swipe.setMinHeight(dp(46));
        pill(swipe);
        swipe.setLetterSpacing(.1f);
        swipe.setOnClickListener(v -> requestUnlock());
        face.addView(swipe, place(Gravity.BOTTOM | Gravity.CENTER_HORIZONTAL, 0, preview ? 25 : 78));
        if (!preview) {
            TextView system = style(new TextView(this), 14, "sans-serif");
            system.setText("系统锁屏   ·   通知与紧急呼叫");
            system.setMinHeight(dp(48));
            pill(system);
            system.setOnClickListener(v -> finish());
            face.addView(system, place(Gravity.BOTTOM | Gravity.CENTER_HORIZONTAL, 0, 14));
        }
        setContentView(root);
    }

    private void loadWallpaper() {
        // Only the local Jimi render, never a readback of the user's system wallpaper.
        File source = new File(getCacheDir(), "rig-lock.png");
        int width = getResources().getDisplayMetrics().widthPixels;
        int height = getResources().getDisplayMetrics().heightPixels;
        new Thread(() -> {
            Process.setThreadPriority(Process.THREAD_PRIORITY_BACKGROUND);
            if (!source.isFile() || width <= 0 || height <= 0) return;
            BitmapFactory.Options options = new BitmapFactory.Options();
            options.inJustDecodeBounds = true;
            BitmapFactory.decodeFile(source.getPath(), options);
            if (options.outWidth <= 0 || options.outHeight <= 0
                    || (long) options.outWidth * options.outHeight > 4L * 1024 * 1024) return;
            options.inJustDecodeBounds = false;
            options.inSampleSize = 1;
            while (options.outWidth / (options.inSampleSize * 2) >= width
                    && options.outHeight / (options.inSampleSize * 2) >= height) options.inSampleSize *= 2;
            Bitmap image = BitmapFactory.decodeFile(source.getPath(), options);
            if (image == null) return;
            runOnUiThread(() -> {
                if (isFinishing() || isDestroyed()) image.recycle();
                else wallpaper.setImageBitmap(image);
            });
        }, "JimiLockArt").start();
    }

    private boolean drag(MotionEvent event) {
        if (isFinishing() || dismissing) return true;
        switch (event.getActionMasked()) {
            case MotionEvent.ACTION_MOVE:
                float lift = Math.max(0, Math.min(dp(160), startY - event.getY()));
                // Only the affordance follows the finger. Moving the entire
                // header doubles the clock while Android cross-fades HOME.
                swipe.setTranslationY(-lift * .24f);
                swipe.setAlpha(1f - .64f * lift / dp(160));
                break;
            case MotionEvent.ACTION_UP:
                float dy = startY - event.getY();
                if (dy > dp(64) && dy > Math.abs(startX - event.getX())) {
                    requestUnlock();
                    if (dismissing || isFinishing()) break;
                }
            case MotionEvent.ACTION_CANCEL:
                restorePrompt();
                break;
        }
        return true;
    }

    private void restorePrompt() {
        swipe.animate().translationY(0).alpha(1).setDuration(160).start();
    }

    private void requestUnlock() {
        if (preview) { finish(); return; }
        if (dismissing || !hasWindowFocus()) return;
        KeyguardManager keyguard = getSystemService(KeyguardManager.class);
        if (keyguard == null || !keyguard.isKeyguardLocked()) { finish(); return; }
        dismissing = true;
        swipe.animate().translationY(-dp(44)).alpha(0).setDuration(130).start();
        try {
            keyguard.requestDismissKeyguard(this, new KeyguardManager.KeyguardDismissCallback() {
                @Override public void onDismissSucceeded() { if (!isFinishing()) finish(); }
                @Override public void onDismissCancelled() {
                    dismissing = false;
                    if (!isDestroyed() && !isFinishing()) restorePrompt();
                }
                @Override public void onDismissError() { finish(); }
            });
        } catch (SecurityException restricted) {
            finish();
        }
    }
}
