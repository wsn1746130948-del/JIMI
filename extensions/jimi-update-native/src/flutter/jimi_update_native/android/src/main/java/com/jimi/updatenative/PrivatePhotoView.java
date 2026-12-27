package com.jimi.updatenative;

import android.content.Context;
import android.graphics.Matrix;
import android.graphics.drawable.Drawable;
import android.view.GestureDetector;
import android.view.MotionEvent;
import android.view.ScaleGestureDetector;
import android.widget.ImageView;

/** Transforms the transcript's existing drawable inside the secure activity. */
final class PrivatePhotoView extends ImageView {
    private final Matrix transform = new Matrix();
    private final GestureDetector gestures;
    private final ScaleGestureDetector pinch;
    private float scale, x, y;

    PrivatePhotoView(Context context) {
        super(context);
        setScaleType(ScaleType.MATRIX);
        pinch = new ScaleGestureDetector(context, new ScaleGestureDetector.SimpleOnScaleGestureListener() {
            @Override public boolean onScale(ScaleGestureDetector detector) {
                float widthScale = widthScale();
                zoom(Math.max(fitScale(), Math.min(widthScale * 4f, scale * detector.getScaleFactor())),
                        detector.getFocusX(), detector.getFocusY());
                return true;
            }
        });
        pinch.setQuickScaleEnabled(false);
        gestures = new GestureDetector(context, new GestureDetector.SimpleOnGestureListener() {
            @Override public boolean onDown(MotionEvent event) { return true; }
            @Override public boolean onSingleTapConfirmed(MotionEvent event) { return performClick(); }
            @Override public boolean onDoubleTap(MotionEvent event) {
                float fit = fitScale();
                float target = Math.abs(scale - fit) <= fit * .001f ? widthScale() : fit;
                // When an image already fills the width, double tap still allows closer inspection.
                if (target == fit && scale == fit) target = fit * 2;
                zoom(target, event.getX(), event.getY());
                return true;
            }
            @Override public boolean onScroll(MotionEvent down, MotionEvent move, float dx, float dy) {
                if (!pinch.isInProgress()) {
                    x -= dx;
                    y -= dy;
                    applyBounds();
                }
                return true;
            }
        });
        gestures.setIsLongpressEnabled(false);
    }

    @Override public boolean onTouchEvent(MotionEvent event) {
        if (getDrawable() == null) return false;
        pinch.onTouchEvent(event);
        gestures.onTouchEvent(event);
        return true;
    }

    private float widthScale() { return (float) getWidth() / getDrawable().getIntrinsicWidth(); }
    private float fitScale() {
        return Math.min(widthScale(), (float) getHeight() / getDrawable().getIntrinsicHeight());
    }

    @Override protected void onSizeChanged(int w, int h, int oldWidth, int oldHeight) {
        super.onSizeChanged(w, h, oldWidth, oldHeight);
        if (getDrawable() == null || w == 0 || h == 0) return;
        scale = fitScale();
        x = y = 0;
        applyBounds();
    }

    private void zoom(float target, float focusX, float focusY) {
        if (scale <= 0 || target <= 0) return;
        x = focusX - (focusX - x) * target / scale;
        y = focusY - (focusY - y) * target / scale;
        scale = target;
        applyBounds();
    }

    private static float offset(float value, float available) {
        return available >= 0 ? available / 2f : Math.max(available, Math.min(0, value));
    }

    private void applyBounds() {
        Drawable drawable = getDrawable();
        x = offset(x, getWidth() - scale * drawable.getIntrinsicWidth());
        y = offset(y, getHeight() - scale * drawable.getIntrinsicHeight());
        transform.setScale(scale, scale);
        transform.postTranslate(x, y);
        setImageMatrix(transform);
    }
}
