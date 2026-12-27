package com.jimi.updatenative;

import android.content.Context;
import android.graphics.Bitmap;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.Paint;
import android.graphics.RectF;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.widget.ImageView;
import java.nio.ByteBuffer;
import java.util.Arrays;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.function.Consumer;
import org.opencv.core.Mat;
import org.opencv.core.Size;
import org.opencv.imgproc.Imgproc;

/** Small mirror of the actual detector input, shown only while the protected window is locked. */
final class SecureGroupFramingView extends ImageView implements Consumer<Mat> {
    enum Guide { ALIGN, HOLD }

    private final Handler main = new Handler(Looper.getMainLooper());
    private final AtomicBoolean pending = new AtomicBoolean();
    private volatile boolean stopped;
    private long nextFrame; // Analyzer thread.
    private byte[] pixels; // Ownership transfers to main until pending is cleared.
    private Bitmap displayed; // Main thread only.
    private Guide guide = Guide.ALIGN;
    private final RectF imageBounds = new RectF(), faceOval = new RectF();
    private final Paint ink = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final float density;

    SecureGroupFramingView(Context context) {
        super(context);
        density = getResources().getDisplayMetrics().density;
        setScaleType(ScaleType.FIT_CENTER);
        setSaveEnabled(false);
        setImportantForAccessibility(IMPORTANT_FOR_ACCESSIBILITY_NO);
        ink.setStrokeCap(Paint.Cap.ROUND);
        ink.setStrokeJoin(Paint.Join.ROUND);
    }

    void setGuide(Guide guide) {
        if (stopped || this.guide == guide) return;
        this.guide = guide;
        invalidate();
    }

    @Override protected void onDraw(Canvas canvas) {
        if (stopped || getDrawable() == null) return;
        // Mirror only the selfie; the alignment guide stays centered in the preview.
        int save = canvas.save();
        canvas.scale(-1, 1, getWidth() / 2f, getHeight() / 2f);
        super.onDraw(canvas);
        canvas.restoreToCount(save);

        imageBounds.set(getDrawable().getBounds());
        getImageMatrix().mapRect(imageBounds);
        imageBounds.offset(getPaddingLeft(), getPaddingTop());
        if (imageBounds.isEmpty()) return;
        float cx = imageBounds.centerX(), cy = imageBounds.centerY();
        float ry = Math.min(imageBounds.height() * .37f, imageBounds.width() * .34f / .75f);
        float rx = ry * .75f;
        faceOval.set(cx - rx, cy - ry, cx + rx, cy + ry);
        ink.setStyle(Paint.Style.STROKE);
        ink.setStrokeWidth(4 * density);
        ink.setColor(0x99000000);
        canvas.drawOval(faceOval, ink);
        ink.setStrokeWidth(2 * density);
        ink.setColor(guide == Guide.ALIGN ? Color.WHITE : 0xff77ebcf);
        canvas.drawOval(faceOval, ink);
    }

    @Override public void accept(Mat uprightBgr) {
        long now = SystemClock.elapsedRealtime();
        if (stopped || now < nextFrame || !pending.compareAndSet(false, true)) return;
        nextFrame = now + 125;
        Mat small = new Mat(), rgba = new Mat();
        boolean posted = false;
        try {
            double scale = 240.0 / Math.max(uprightBgr.cols(), uprightBgr.rows());
            int w = Math.max(1, (int)Math.round(uprightBgr.cols() * scale));
            int h = Math.max(1, (int)Math.round(uprightBgr.rows() * scale));
            Imgproc.resize(uprightBgr, small, new Size(w, h), 0, 0, Imgproc.INTER_AREA);
            Imgproc.cvtColor(small, rgba, Imgproc.COLOR_BGR2RGBA);
            if (pixels == null || pixels.length != w * h * 4) pixels = new byte[w * h * 4];
            if (rgba.get(0, 0, pixels) == pixels.length) posted = main.post(() -> display(w, h));
        } finally {
            rgba.release();
            small.release();
            if (!posted) releasePixels();
        }
    }

    private void display(int w, int h) {
        try {
            if (stopped) return;
            if (displayed == null || displayed.getWidth() != w || displayed.getHeight() != h) {
                displayed = Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888);
                setImageBitmap(displayed);
            }
            displayed.copyPixelsFromBuffer(ByteBuffer.wrap(pixels));
            invalidate();
        } finally {
            releasePixels();
        }
    }

    private void releasePixels() {
        if (pixels != null) Arrays.fill(pixels, (byte)0);
        pending.set(false);
    }

    void stop() {
        stopped = true;
        setImageDrawable(null);
        if (displayed != null) displayed.eraseColor(Color.TRANSPARENT);
        displayed = null;
    }
}
