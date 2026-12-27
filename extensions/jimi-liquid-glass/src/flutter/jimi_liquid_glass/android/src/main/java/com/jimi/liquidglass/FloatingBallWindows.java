package com.jimi.liquidglass;

import android.animation.ValueAnimator;
import android.app.Activity;
import android.app.Application;
import android.content.Intent;
import android.content.res.Configuration;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.Paint;
import android.graphics.Path;
import android.graphics.Rect;
import android.graphics.RectF;
import android.os.Build;
import android.os.Bundle;
import android.util.AtomicFile;
import android.view.MotionEvent;
import android.view.View;
import android.view.ViewConfiguration;
import android.view.ViewGroup;
import android.view.WindowInsets;
import android.view.animation.DecelerateInterpolator;
import org.json.JSONArray;
import org.json.JSONObject;
import java.io.File;
import java.io.FileOutputStream;
import java.lang.ref.WeakReference;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Map;
import java.util.function.Consumer;

/** Same-application window chrome. It never requests SYSTEM_ALERT_WINDOW and
 * never changes secure flags. Activity back handlers retain ownership of cleanup. */
public final class FloatingBallWindows implements Application.ActivityLifecycleCallbacks {
    private static final String RETURN_HOME = "return_home";
    private static final int DEFAULT_BOTTOM_OFFSET = 12;
    private static FloatingBallWindows instance;
    private final Application application;
    private final AtomicFile configFile;
    private final AtomicFile actionFile;
    private WeakReference<Activity> current = new WeakReference<>(null);
    private WeakReference<Activity> flutter = new WeakReference<>(null);
    private WeakReference<Activity> animeEpisode = new WeakReference<>(null);
    private WeakReference<BallView> view = new WeakReference<>(null);
    private Consumer<String> listener;
    private JSONObject config = new JSONObject();

    private FloatingBallWindows(Application app) {
        application = app;
        // Use package storage explicitly. Animeko deliberately wraps its own
        // preferences and files directories, while these public shortcuts are shared.
        File base = new File(app.getApplicationInfo().dataDir, "no_backup");
        configFile = new AtomicFile(new File(base, "jimi-floating-ball.json"));
        actionFile = new AtomicFile(new File(base, "jimi-floating-action.json"));
        application.registerActivityLifecycleCallbacks(this);
        readConfig();
    }

    public static synchronized FloatingBallWindows install(Application application) {
        if (instance == null) instance = new FloatingBallWindows(application);
        return instance;
    }

    public void attach(Activity activity, Consumer<String> callback) {
        flutter = new WeakReference<>(activity);
        listener = callback;
        if (activity != null) onActivityResumed(activity);
    }

    public void detach() {
        listener = null;
        flutter.clear();
        removeView();
    }

    /** Animeko uses one Activity for both its library and the episode player. */
    public void setAnimeEpisodeVisible(Activity activity, boolean visible) {
        if (visible) animeEpisode = new WeakReference<>(activity);
        else if (activity == animeEpisode.get()) animeEpisode.clear();
        if (activity == current.get()) {
            BallView ball = view.get();
            if (ball != null) ball.setAnimeEpisodeVisible(visible);
        }
    }

    public void shutdown() {
        detach();
        // Activity reattachment keeps preferences. Destruction of the owning
        // Flutter engine revokes native window chrome until a new live UI opts in.
        try { config.put("enabled", false); }
        catch (org.json.JSONException ignored) { config = new JSONObject(); }
        write(configFile, config);
        actionFile.delete();
    }

    public void configure(Map<?, ?> values) throws org.json.JSONException {
        config = new JSONObject();
        config.putOpt("enabled", Boolean.TRUE.equals(values.get("enabled")));
        config.putOpt("dark", Boolean.TRUE.equals(values.get("dark")));
        Object accent = values.get("accent");
        config.putOpt("accent", accent instanceof String ? accent : "#3478DF");
        Object bottom = values.get("bottom_offset");
        double inset = bottom instanceof Number ? ((Number) bottom).doubleValue() : DEFAULT_BOTTOM_OFFSET;
        config.putOpt("bottom_offset", !Double.isNaN(inset) && !Double.isInfinite(inset)
                ? Math.max(12, Math.min(200, inset)) : DEFAULT_BOTTOM_OFFSET);
        JSONArray targets = new JSONArray();
        Object supplied = values.get("targets");
        if (supplied instanceof Iterable) {
            for (Object item : (Iterable<?>) supplied) {
                if (targets.length() == 6) break;
                if (!(item instanceof Map)) continue;
                Map<?, ?> row = (Map<?, ?>) item;
                if (!(row.get("id") instanceof String) || !(row.get("label") instanceof String)) continue;
                JSONObject target = new JSONObject();
                target.putOpt("id", row.get("id"));
                target.putOpt("label", row.get("label"));
                target.putOpt("icon", row.get("icon"));
                targets.put(target);
            }
        }
        config.putOpt("targets", targets);
        write(configFile, config);
        Activity activity = current.get();
        if (activity != null) show(activity);
    }

    private static JSONObject read(AtomicFile file) {
        try {
            if (file.getBaseFile().length() > 16384) return new JSONObject();
            return new JSONObject(new String(file.readFully(), StandardCharsets.UTF_8));
        } catch (Exception ignored) { return new JSONObject(); }
    }

    private static void write(AtomicFile file, JSONObject value) {
        FileOutputStream out = null;
        try {
            File dir = file.getBaseFile().getParentFile();
            if (dir != null && !dir.isDirectory() && !dir.mkdirs()) return;
            out = file.startWrite();
            out.write(value.toString().getBytes(StandardCharsets.UTF_8));
            file.finishWrite(out);
        } catch (Exception ignored) { if (out != null) file.failWrite(out); }
    }

    private void readConfig() { config = read(configFile); }

    private void removeView() {
        BallView old = view.get();
        view.clear();
        if (old != null) {
            old.release();
            if (old.getParent() instanceof ViewGroup) ((ViewGroup) old.getParent()).removeView(old);
        }
    }

    private void show(Activity activity) {
        removeView();
        if (!config.optBoolean("enabled") || activity.isFinishing() || activity.isDestroyed()) return;
        // The main Flutter window uses its root OverlayEntry for identical
        // behavior on previews and desktop. Other Activities need their own decor.
        if (activity == flutter.get() || activity.getClass().getName().equals(application.getPackageName() + ".MainActivity")) return;
        View root = activity.getWindow().getDecorView();
        if (!(root instanceof ViewGroup)) return;
        BallView next = new BallView(activity, config, this::choose, activity == animeEpisode.get());
        ((ViewGroup) root).addView(next, new ViewGroup.LayoutParams(-1, -1));
        view = new WeakReference<>(next);
    }

    private void choose(String action) {
        Activity source = current.get();
        if (source == null || source.isFinishing()) return;
        try {
            JSONObject pending = new JSONObject();
            pending.put("action", action);
            pending.put("time", System.currentTimeMillis());
            write(actionFile, pending);
            // PrivateChatActivity ends the secure session here. Browser and
            // function Activities stop their own media and release resources.
            source.onBackPressed();
            // Back may only leave video fullscreen or traverse WebView history.
            // A shortcut leaves that window, while finish/onStop/onDestroy still
            // execute the Activity's own secure-session and resource teardown.
            if (!source.isFinishing()) source.finish();
            Intent launcher = new Intent().setClassName(application.getPackageName(), application.getPackageName() + ".MainActivity");
            launcher.addFlags(Intent.FLAG_ACTIVITY_REORDER_TO_FRONT | Intent.FLAG_ACTIVITY_SINGLE_TOP);
            source.startActivity(launcher);
        } catch (Exception ignored) { actionFile.delete(); }
    }

    private void deliverPending() {
        if (listener == null) return;
        JSONObject pending = read(actionFile);
        actionFile.delete();
        long age = System.currentTimeMillis() - pending.optLong("time", 0);
        String action = pending.optString("action");
        boolean valid = action.equals(RETURN_HOME) || action.equals("manage");
        JSONArray targets = config.optJSONArray("targets");
        if (targets != null) for (int i = 0; i < targets.length(); i++) {
            JSONObject item = targets.optJSONObject(i);
            if (item != null && action.equals(item.optString("id"))) valid = true;
        }
        if (valid && config.optBoolean("enabled") && age >= 0 && age < 15000) listener.accept(action);
    }

    @Override public void onActivityResumed(Activity activity) {
        current = new WeakReference<>(activity);
        readConfig();
        show(activity);
        if (activity == flutter.get()) deliverPending();
    }
    @Override public void onActivityPaused(Activity activity) {
        if (activity == current.get()) { removeView(); current.clear(); }
    }
    @Override public void onActivityDestroyed(Activity activity) {
        if (activity == current.get()) { removeView(); current.clear(); }
        if (activity == animeEpisode.get()) animeEpisode.clear();
    }
    @Override public void onActivityCreated(Activity activity, Bundle state) {}
    @Override public void onActivityStarted(Activity activity) {}
    @Override public void onActivityStopped(Activity activity) {}
    @Override public void onActivitySaveInstanceState(Activity activity, Bundle state) {}

    private static final class BallView extends View {
        private static final int RADIUS = 22;
        private static final int TOUCH_RADIUS = 24;
        private static final int RIGHT_GAP = 8;
        private static final int HOLD_MILLIS = 250;
        private static final int IDLE_MILLIS = 4000;
        private static final int FADE_MILLIS = 180;
        private static final float IDLE_OPACITY = .5f;
        private final Paint paint = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final float density;
        private final int touchSlop;
        private final int accent;
        private final int fill;
        private final int ink;
        private final float bottom;
        private final boolean directAnimePlayer;
        private final Consumer<String> choose;
        private final ArrayList<JSONObject> targets = new ArrayList<>();
        private final ArrayList<android.graphics.PointF> centers = new ArrayList<>();
        private final Rect visible = new Rect();
        private final int[] location = new int[2];
        private ValueAnimator animator;
        private ValueAnimator fadeAnimator;
        private float progress, anchorX, anchorY, downX, downY;
        private float ballOpacity = 1f;
        private int hovered = -1;
        private boolean opened, tracking, pressEligible, visibleInLayout;
        private boolean animeEpisodeVisible;
        private final Runnable longPress = () -> {
            if (!tracking || !pressEligible) return;
            pressEligible = false;
            if (layoutCircles() && !centers.isEmpty()) open();
        };
        private final Runnable idleFade = () -> {
            if (!canFade()) return;
            fadeAnimator = ValueAnimator.ofFloat(ballOpacity, IDLE_OPACITY);
            fadeAnimator.setDuration(FADE_MILLIS);
            fadeAnimator.addUpdateListener(value -> {
                ballOpacity = (float) value.getAnimatedValue();
                invalidate();
            });
            fadeAnimator.start();
        };

        BallView(Activity activity, JSONObject config, Consumer<String> action, boolean animeEpisodeVisible) {
            super(activity);
            choose = action;
            density = getResources().getDisplayMetrics().density;
            touchSlop = ViewConfiguration.get(activity).getScaledTouchSlop();
            boolean dark = config.optBoolean("dark");
            fill = dark ? 0xe62b2e35 : 0xe6ffffff;
            ink = dark ? Color.WHITE : 0xff24272d;
            int color;
            try { color = Color.parseColor(config.optString("accent", "#3478DF")); }
            catch (IllegalArgumentException ignored) { color = 0xff3478df; }
            accent = color;
            float configuredBottom = (float) Math.max(12, Math.min(200,
                    config.optDouble("bottom_offset", DEFAULT_BOTTOM_OFFSET)));
            // Native windows with bottom controls need clearance even before
            // the keyboard opens or after the player toolbar reappears.
            String window = activity.getClass().getName();
            directAnimePlayer = window.equals("com.jimi.liquidglass.AnimePlayerActivity");
            if (window.equals("com.jimi.updatenative.PrivateChatActivity")) {
                bottom = Math.max(108, configuredBottom);
            } else if (directAnimePlayer) {
                bottom = Math.max(96, configuredBottom);
            } else {
                bottom = configuredBottom;
            }
            JSONArray rows = config.optJSONArray("targets");
            if (rows != null) for (int i = 0; i < Math.min(6, rows.length()); i++) {
                JSONObject row = rows.optJSONObject(i);
                if (row != null) targets.add(row);
            }
            setContentDescription("悬浮球，点按返回首页，长按并拖到快捷功能");
            setClickable(true);
            setImportantForAccessibility(IMPORTANT_FOR_ACCESSIBILITY_YES);
            setAnimeEpisodeVisible(animeEpisodeVisible);
        }

        void setAnimeEpisodeVisible(boolean visible) {
            animeEpisodeVisible = visible;
            applyPlaybackVisibility(getResources().getConfiguration());
        }

        @Override protected void onConfigurationChanged(Configuration configuration) {
            super.onConfigurationChanged(configuration);
            applyPlaybackVisibility(configuration);
        }

        private void applyPlaybackVisibility(Configuration configuration) {
            // Keep the view attached so rotating back works without resuming the Activity.
            boolean immersivePlayback = configuration.orientation == Configuration.ORIENTATION_LANDSCAPE
                    && (directAnimePlayer || animeEpisodeVisible);
            setVisibility(immersivePlayback ? INVISIBLE : VISIBLE);
        }

        private void animateTo(float target) {
            if (animator != null) animator.cancel();
            animator = ValueAnimator.ofFloat(progress, target);
            animator.setDuration(target == 1 ? 210 : 150);
            animator.setInterpolator(new DecelerateInterpolator());
            animator.addUpdateListener(value -> { progress = (float) value.getAnimatedValue(); invalidate(); });
            animator.start();
        }

        private void open() {
            opened = true;
            hovered = -1;
            performHapticFeedback(android.view.HapticFeedbackConstants.LONG_PRESS);
            animateTo(1);
        }
        private void close() {
            opened = false;
            hovered = -1;
            animateTo(0);
        }

        private boolean canFade() {
            return visibleInLayout && !tracking && !opened && isAttachedToWindow()
                    && isShown() && getWindowVisibility() == VISIBLE;
        }

        private void scheduleIdleFade() {
            removeCallbacks(idleFade);
            if (canFade()) postDelayed(idleFade, IDLE_MILLIS);
        }

        private void cancelIdleFade() {
            removeCallbacks(idleFade);
            if (fadeAnimator != null) {
                fadeAnimator.cancel();
                fadeAnimator.removeAllUpdateListeners();
                fadeAnimator = null;
            }
        }

        private void wakeBall() {
            cancelIdleFade();
            if (ballOpacity != 1f) {
                ballOpacity = 1f;
                invalidate();
            }
        }

        @Override public WindowInsets onApplyWindowInsets(WindowInsets insets) {
            invalidate();
            return super.onApplyWindowInsets(insets);
        }

        private boolean layoutCircles() {
            getWindowVisibleDisplayFrame(visible);
            getLocationOnScreen(location);
            WindowInsets insets = getRootWindowInsets();
            float bottomEdge = Math.min(getHeight(), visible.bottom - location[1]);
            boolean keyboardVisible = Build.VERSION.SDK_INT >= 30 && insets != null
                    ? insets.isVisible(WindowInsets.Type.ime())
                    : getHeight() - bottomEdge > 100 * density;
            // Don't cover the keyboard or raise the ball over the send button.
            if (keyboardVisible || getWidth() <= 0 || getHeight() <= 0) return false;
            float topEdge = Math.max(0, visible.top - location[1]);
            float leftEdge = Math.max(0, visible.left - location[0]);
            float rightEdge = Math.min(getWidth(), visible.right - location[0]);
            if (bottomEdge - topEdge < 2 * TOUCH_RADIUS * density
                    || rightEdge - leftEdge < (RIGHT_GAP + RADIUS + TOUCH_RADIUS) * density) return false;
            anchorX = rightEdge - (RIGHT_GAP + RADIUS) * density;
            anchorY = Math.max(topEdge + TOUCH_RADIUS * density, bottomEdge - (bottom + RADIUS) * density);
            float radius = Math.min(210 * density,
                    Math.min(anchorX - leftEdge - 30 * density, anchorY - topEdge - 30 * density));
            centers.clear();
            // A narrow multi-window frame can keep the Home target without
            // drawing a ring that overlaps the anchor or extends offscreen.
            if (radius < 64 * density) return true;
            int count = targets.size() + 1;
            for (int i = 0; i < count; i++) {
                double angle = Math.PI + Math.PI / 2 * i / Math.max(1, count - 1);
                centers.add(new android.graphics.PointF(anchorX + (float) Math.cos(angle) * radius,
                        anchorY + (float) Math.sin(angle) * radius));
            }
            return true;
        }

        @Override protected void onDraw(Canvas canvas) {
            super.onDraw(canvas);
            if (!layoutCircles()) {
                release();
                return;
            }
            // The first drawable frame after attachment or IME dismissal starts
            // the timer. Subsequent redraws leave the deadline alone.
            if (!visibleInLayout) {
                visibleInLayout = true;
                scheduleIdleFade();
            }
            for (int i = 0; i < centers.size() && progress > 0; i++) {
                android.graphics.PointF target = centers.get(i);
                float x = anchorX + (target.x - anchorX) * progress;
                float y = anchorY + (target.y - anchorY) * progress;
                String icon = i == 0 ? "add" : targets.get(i - 1).optString("icon");
                circle(canvas, x, y, 24 * density * (.72f + .28f * progress), icon, i == hovered, progress);
                if (i == hovered) {
                    paint.setStyle(Paint.Style.FILL); paint.setColor(ink); paint.setTextSize(12 * density);
                    paint.setTextAlign(Paint.Align.CENTER);
                    canvas.drawText(i == 0 ? "管理" : targets.get(i - 1).optString("label"), x, y - 36 * density, paint);
                }
            }
            circle(canvas, anchorX, anchorY, RADIUS * density, opened ? "close" : "home", opened, ballOpacity);
        }

        private void circle(Canvas c, float x, float y, float r, String icon, boolean active, float alpha) {
            paint.setStyle(Paint.Style.FILL); paint.setColor(fill); paint.setAlpha((int) (Color.alpha(fill) * alpha));
            c.drawCircle(x, y, r, paint);
            paint.setStyle(Paint.Style.STROKE); paint.setStrokeWidth(density);
            paint.setColor(active ? accent : 0x44808080); paint.setAlpha((int)(90 * alpha));
            c.drawCircle(x, y, r - density / 2, paint);
            paint.setColor(active ? accent : ink); paint.setAlpha((int)(255 * alpha));
            paint.setStrokeWidth(2.2f * density); paint.setStrokeCap(Paint.Cap.ROUND); paint.setStrokeJoin(Paint.Join.ROUND);
            c.save();
            c.translate(x, y);
            c.scale(density, density);
            Path p = new Path();
            switch (icon) {
                case "add":
                    c.drawLine(-9, 0, 9, 0, paint);
                    c.drawLine(0, -9, 0, 9, paint);
                    break;
                case "close":
                    c.drawLine(-7, -7, 7, 7, paint);
                    c.drawLine(-7, 7, 7, -7, paint);
                    break;
                case "search":
                    c.drawCircle(-2, -2, 7, paint);
                    c.drawLine(4, 4, 10, 10, paint);
                    break;
                case "person": case "mine": case "account":
                    c.drawCircle(0, -6, 4, paint);
                    c.drawArc(new RectF(-9, 1, 9, 15), 180, 180, false, paint);
                    c.drawLine(-9, 8, 9, 8, paint);
                    break;
                case "chat":
                    p.moveTo(-9, -8);
                    p.lineTo(9, -8);
                    p.lineTo(9, 5);
                    p.lineTo(-3, 5);
                    p.lineTo(-9, 10);
                    p.close();
                    c.drawPath(p, paint);
                    break;
                case "home":
                    p.moveTo(-10, -1);
                    p.lineTo(0, -10);
                    p.lineTo(10, -1);
                    p.moveTo(-7, -3);
                    p.lineTo(-7, 9);
                    p.lineTo(7, 9);
                    p.lineTo(7, -3);
                    c.drawPath(p, paint);
                    break;
                case "life": p.moveTo(0,10);p.cubicTo(-12,3,-13,-6,-11,-7);p.cubicTo(-4,-7,0,1,0,10);p.cubicTo(0,1,4,-7,11,-7);p.cubicTo(13,-6,12,3,0,10);c.drawPath(p,paint);c.drawCircle(0,-7,3,paint);break;
                case "history": c.drawArc(new RectF(-9,-9,9,9),210,300,false,paint);p.moveTo(-9,-8);p.lineTo(-9,-1);p.lineTo(-3,-1);p.moveTo(0,-5);p.lineTo(0,0);p.lineTo(5,3);c.drawPath(p,paint);break;
                case "star": case "favorites":
                    for (int point = 0; point < 10; point++) {
                        double angle = -Math.PI / 2 + point * Math.PI / 5;
                        float length = point % 2 == 0 ? 11 : 5;
                        float starX = (float) Math.cos(angle) * length;
                        float starY = (float) Math.sin(angle) * length;
                        if (point == 0) p.moveTo(starX, starY);
                        else p.lineTo(starX, starY);
                    }
                    p.close();
                    c.drawPath(p, paint);
                    break;
                case "palette": p.moveTo(5,9);p.cubicTo(-10,14,-16,-7,-2,-11);p.cubicTo(9,-14,16,-1,7,1);p.cubicTo(3,1,0,5,5,9);c.drawPath(p,paint);c.drawCircle(-5,-4,1,paint);c.drawCircle(0,-6,1,paint);c.drawCircle(-6,2,1,paint);break;
                case "settings": p.moveTo(-10,-6);p.lineTo(10,-6);p.moveTo(-10,1);p.lineTo(10,1);p.moveTo(-10,8);p.lineTo(10,8);c.drawPath(p,paint);paint.setColor(fill);paint.setStyle(Paint.Style.FILL);c.drawCircle(-4,-6,3,paint);c.drawCircle(5,1,3,paint);c.drawCircle(-2,8,3,paint);paint.setColor(active?accent:ink);paint.setStyle(Paint.Style.STROKE);c.drawCircle(-4,-6,3,paint);c.drawCircle(5,1,3,paint);c.drawCircle(-2,8,3,paint);break;
                case "delete": p.moveTo(-9,-7);p.lineTo(9,-7);p.moveTo(-4,-10);p.lineTo(4,-10);p.moveTo(-7,-4);p.lineTo(-6,10);p.lineTo(6,10);p.lineTo(7,-4);p.moveTo(-2,-2);p.lineTo(-2,6);p.moveTo(2,-2);p.lineTo(2,6);c.drawPath(p,paint);break;
                case "feedback": p.moveTo(-10,-8);p.lineTo(10,-8);p.lineTo(10,6);p.lineTo(-3,6);p.lineTo(-9,11);p.lineTo(-9,-8);p.moveTo(0,-4);p.lineTo(0,0);c.drawPath(p,paint);c.drawCircle(0,3,0.6f,paint);break;
                default: c.drawCircle(-5,-5,2,paint);c.drawCircle(5,-5,2,paint);c.drawCircle(-5,5,2,paint);c.drawCircle(5,5,2,paint);
            }
            c.restore();
            paint.setAlpha(255);
        }

        private void track(float x, float y) {
            hovered = -1;
            double closest = 35 * density;
            for (int i = 0; i < centers.size(); i++) {
                double distance = Math.hypot(x - centers.get(i).x, y - centers.get(i).y);
                if (distance < closest) { closest = distance; hovered = i; }
            }
            invalidate();
        }
        @Override public boolean onTouchEvent(MotionEvent event) {
            float x = event.getX(), y = event.getY();
            int action = event.getActionMasked();
            if (action == MotionEvent.ACTION_DOWN) {
                if (!layoutCircles() || Math.hypot(x - anchorX, y - anchorY) > TOUCH_RADIUS * density) return false;
                wakeBall();
                tracking = true;
                pressEligible = true;
                downX = x;
                downY = y;
                postDelayed(longPress, HOLD_MILLIS);
                return true;
            }
            if (!tracking) return false;
            if (action == MotionEvent.ACTION_CANCEL || action == MotionEvent.ACTION_POINTER_DOWN) {
                releaseGesture();
                if (opened) close();
                scheduleIdleFade();
            } else if (action == MotionEvent.ACTION_MOVE) {
                if (opened) {
                    track(x, y);
                } else if (pressEligible && Math.hypot(x - downX, y - downY) > touchSlop) {
                    // A swipe which starts before the hold is neither a click nor a radial selection.
                    pressEligible = false;
                    removeCallbacks(longPress);
                }
            } else if (action == MotionEvent.ACTION_UP) {
                boolean tap = pressEligible && Math.hypot(x - downX, y - downY) <= touchSlop;
                releaseGesture();
                if (opened && layoutCircles()) {
                    track(x, y);
                    int item = hovered;
                    close();
                    if (item >= 0) choose.accept(item == 0 ? "manage" : targets.get(item - 1).optString("id"));
                } else if (opened) {
                    release();
                    invalidate();
                } else if (tap) {
                    performClick();
                    return true;
                }
                scheduleIdleFade();
            }
            return true;
        }
        @Override public boolean performClick() {
            super.performClick();
            if (layoutCircles()) {
                wakeBall();
                scheduleIdleFade();
                choose.accept(RETURN_HOME);
            }
            return true;
        }

        private void releaseGesture() {
            tracking = false;
            pressEligible = false;
            removeCallbacks(longPress);
        }

        void release() {
            releaseGesture();
            cancelIdleFade();
            visibleInLayout = false;
            ballOpacity = 1f;
            opened = false;
            hovered = -1;
            progress = 0;
            if (animator != null) {
                animator.cancel();
                animator.removeAllUpdateListeners();
                animator = null;
            }
        }

        @Override protected void onVisibilityChanged(View changedView, int visibility) {
            super.onVisibilityChanged(changedView, visibility);
            if (visibility != VISIBLE) release();
            else invalidate();
        }

        @Override protected void onWindowVisibilityChanged(int visibility) {
            super.onWindowVisibilityChanged(visibility);
            if (visibility != VISIBLE) release();
            else invalidate();
        }

        @Override protected void onDetachedFromWindow() {
            release();
            super.onDetachedFromWindow();
        }
    }
}
