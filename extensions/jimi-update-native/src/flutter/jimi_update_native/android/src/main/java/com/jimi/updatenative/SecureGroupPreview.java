package com.jimi.updatenative;

import android.app.Activity;
import android.graphics.*;
import android.view.*;
import android.widget.*;
import org.json.JSONObject;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import java.util.function.BooleanSupplier;

/** An in-window viewer. No Intent, clipboard, file provider, or plaintext temp file. */
final class SecureGroupPreview {
    static void show(Activity host, JSONObject descriptor, byte[] bytes, BooleanSupplier mayDisplay) {
        if (!mayDisplay.getAsBoolean() || host.isFinishing() || !host.hasWindowFocus()) {
            Arrays.fill(bytes, (byte) 0);
            return;
        }
        FrameLayout content = host.findViewById(android.R.id.content);
        if (!(content.getChildAt(0) instanceof FrameLayout)) { Arrays.fill(bytes,(byte)0); return; }
        FrameLayout decor = (FrameLayout)content.getChildAt(0);
        LinearLayout panel = new LinearLayout(host);
        panel.setOrientation(LinearLayout.VERTICAL);
        panel.setClickable(true);
        panel.setBackgroundColor(0xff161618);
        Button close = new Button(host);
        close.setText("关闭附件");
        close.setOnClickListener(v -> decor.removeView(panel));
        panel.addView(close);
        TextView text = new TextView(host);
        text.setTextColor(-1);
        String name = descriptor.optString("name","附件");
        ScrollView scroll = new ScrollView(host) {
            @Override protected void onScrollChanged(int x,int y,int oldX,int oldY) {
                super.onScrollChanged(x,y,oldX,oldY);
                if (getChildCount()>0) getChildAt(0).invalidate();
            }
            @Override protected void onSizeChanged(int w,int h,int oldW,int oldH) {
                super.onSizeChanged(w,h,oldW,oldH);
                if (h!=oldH && getChildCount()>0) post(() -> { if(getChildCount()>0) getChildAt(0).requestLayout(); });
            }
        };
        panel.addView(scroll, new LinearLayout.LayoutParams(-1,0,1));
        Image image = null;
        if (descriptor.optString("mime").startsWith("image/") && bytes.length != 0) {
            try { image = new Image(host, bytes); }
            catch (IOException | RuntimeException unsupported) { /* Show metadata instead. */ }
        }
        if (image != null) scroll.addView(image);
        else {
            boolean plain = descriptor.optString("mime").startsWith("text/");
            text.setText(plain ? new String(bytes, 0, Math.min(256*1024,bytes.length), StandardCharsets.UTF_8)
                    : name + "\n" + bytes.length + " 字节\n此格式暂不支持群内预览");
            scroll.addView(text);
        }
        Image owned = image;
        panel.addOnAttachStateChangeListener(new View.OnAttachStateChangeListener() {
            public void onViewAttachedToWindow(View view) {}
            public void onViewDetachedFromWindow(View view) {
                if (owned != null) owned.dispose();
                text.setText(""); Arrays.fill(bytes,(byte)0);
            }
        });
        decor.addView(panel, new android.widget.FrameLayout.LayoutParams(-1,-1));
    }
    /** Fit in view initially. Double tap sets fit-width and only decodes visible source pixels. */
    private static final class Image extends View {
        final BitmapRegionDecoder source;
        final GestureDetector gestures;
        final Paint paint = new Paint(Paint.FILTER_BITMAP_FLAG);
        Rect region;
        Bitmap tile;
        boolean fitWidth;
        Image(Activity host, byte[] data) throws IOException {
            super(host);
            source = BitmapRegionDecoder.newInstance(data,0,data.length,false);
            if (source == null) throw new IOException();
            gestures = new GestureDetector(host,new GestureDetector.SimpleOnGestureListener() {
                public boolean onDown(android.view.MotionEvent event) { return true; }
                public boolean onDoubleTap(android.view.MotionEvent event) {
                    fitWidth = !fitWidth; requestLayout(); invalidate(); return true;
                }
            });
        }
        private int viewport() { return Math.max(1, ((ScrollView)getParent()).getHeight()); }
        private double scale(int width) {
            double fit = width / (double)source.getWidth();
            return fitWidth ? fit : Math.min(fit, viewport() / (double)source.getHeight());
        }
        protected void onMeasure(int widthSpec,int heightSpec) {
            int w = MeasureSpec.getSize(widthSpec);
            setMeasuredDimension(w, (int)Math.min(0x00ffffff, Math.max(viewport(),Math.ceil(source.getHeight()*scale(w)))));
        }
        public boolean onTouchEvent(MotionEvent event) { return gestures.onTouchEvent(event); }
        protected void onDraw(Canvas canvas) {
            if (source.isRecycled()) return;
            double scale = scale(getWidth());
            if (scale <= 0) return;
            float x = (float)((getWidth() - source.getWidth()*scale)/2);
            float y = (float)Math.max(0,(getHeight() - source.getHeight()*scale)/2);
            Rect clip = canvas.getClipBounds();
            // Some hardware canvases report the entire view even when scrolled.
            ScrollView scroll = (ScrollView)getParent();
            int top = Math.max(clip.top,scroll.getScrollY()), bottom = Math.min(clip.bottom,scroll.getScrollY()+viewport());
            int a = Math.max(0,(int)Math.floor((top-y)/scale));
            int b = Math.min(source.getHeight(),(int)Math.ceil((bottom-y)/scale));
            if (a>=b) return;
            int pad = Math.max(1,(b-a)/2);
            if (region == null || region.top > a || region.bottom < b || tile == null) {
                region = new Rect(0,Math.max(0,a-pad),source.getWidth(),Math.min(source.getHeight(),b+pad));
                BitmapFactory.Options options = new BitmapFactory.Options();
                options.inSampleSize = 1;
                while (options.inSampleSize < 32768 &&
                        ((long)region.width()*region.height()/(1L*options.inSampleSize*options.inSampleSize)>4_000_000 ||
                        options.inSampleSize*2*scale <= 1)) options.inSampleSize*=2;
                tile = source.decodeRegion(region,options);
            }
            if (tile != null) canvas.drawBitmap(tile,null,new RectF(x,(float)(y+region.top*scale),
                    (float)(x+source.getWidth()*scale),(float)(y+region.bottom*scale)),paint);
        }
        void dispose() { tile = null; source.recycle(); }
    }
}
