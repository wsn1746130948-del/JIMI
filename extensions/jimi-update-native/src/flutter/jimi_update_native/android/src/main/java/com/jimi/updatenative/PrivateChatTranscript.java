// 维护说明（职责与约束）
// 临时密聊的本地消息索引和内容容器，供原生页面即时显示。
// 清理时不仅移除文本，还要解除索引、照片及元数据引用；不写入普通聊天历史。
// 清空 Java 对象引用不等于硬件层面保证不可恢复，说明文案应避免超出实现的承诺。

package com.jimi.updatenative;

import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.graphics.Color;
import android.os.Handler;
import android.os.Looper;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.widget.BaseAdapter;
import android.widget.FrameLayout;
import android.widget.ImageView;
import android.widget.TextView;

import java.nio.ByteBuffer;
import java.nio.CharBuffer;
import java.nio.charset.CoderResult;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.WeakHashMap;
import java.util.Set;
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.RejectedExecutionException;
import java.util.concurrent.ThreadPoolExecutor;
import java.util.concurrent.TimeUnit;

/** The private room's only message store. All content and ordering exist in memory. */
final class PrivateChatTranscript extends BaseAdapter {
    private static final int EDGE = 1024, MAX_LINES = 2000, BUDGET = 24 * 1024 * 1024;
    private final PrivateChatActivity activity;
    private final ArrayList<Line> lines = new ArrayList<>();
    private final Set<FrameLayout> rows = Collections.newSetFromMap(new WeakHashMap<>());
    private final Handler main = new Handler(Looper.getMainLooper());
    private final ThreadPoolExecutor decoder = new ThreadPoolExecutor(1, 1, 0, TimeUnit.SECONDS,
            new ArrayBlockingQueue<>(12));
    private int usage;
    private boolean closed;

    static final class Line {
        boolean mine;
        char[] text;
        byte[] jpeg;
        Bitmap bitmap;
        int charge;
        boolean wiped;
        Runnable task;

        // 审阅说明：关闭/淘汰时擦除文字、压缩图和位图；wiped 标记使迟到解码结果也被丢弃。
        synchronized void clear() {
            wiped = true;
            if (text != null) Arrays.fill(text, '\0');
            if (jpeg != null) Arrays.fill(jpeg, (byte) 0);
            erase(bitmap);
            text = null;
            jpeg = null;
            bitmap = null;
            task = null;
            mine = false;
            charge = 0;
        }
    }

    PrivateChatTranscript(PrivateChatActivity activity) { this.activity = activity; }

    // 审阅说明：将 UTF-8 解码为可擦除 char[]，无论接收是否成功都清理原始字节缓冲。
    void appendText(boolean mine, byte[] utf8) {
        if (utf8 == null) return;
        try {
            if (closed || utf8.length == 0 || utf8.length > PrivateChatWire.MAX_TEXT) return;
            CharBuffer chars = CharBuffer.allocate(utf8.length);
            try {
                CoderResult decoded = StandardCharsets.UTF_8.newDecoder().decode(ByteBuffer.wrap(utf8), chars, true);
                if (!decoded.isUnderflow()) return;
                Line line = new Line();
                line.text = Arrays.copyOf(chars.array(), chars.position());
                line.charge = 2 * line.text.length;
                add(mine, line);
            } finally { Arrays.fill(chars.array(), '\0'); }
        } finally { Arrays.fill(utf8, (byte) 0); }
    }

    // 审阅说明：在后台解码前预扣最大缩略图内存，快速连续收图不会绕过总显示预算。
    void appendPhoto(boolean mine, byte[] jpeg) {
        if (jpeg == null) return;
        if (closed || jpeg.length < 4 || jpeg.length > PrivateChatWire.MAX_PHOTO
                || jpeg[0] != (byte) 0xff || jpeg[1] != (byte) 0xd8) {
            Arrays.fill(jpeg, (byte) 0);
            return;
        }
        Line line = new Line();
        line.jpeg = jpeg;
        // Reserve before decoding so rapid receives cannot overcommit memory.
        line.charge = jpeg.length + 4 * EDGE * EDGE;
        add(mine, line);
        line.task = () -> decode(line);
        try { decoder.execute(line.task); }
        catch (RejectedExecutionException busy) { remove(line); notifyDataSetChanged(); }
    }

    private void add(boolean mine, Line line) {
        while (!lines.isEmpty() && (lines.size() >= MAX_LINES || usage + line.charge > BUDGET))
            remove(lines.get(0));
        line.mine = mine;
        lines.add(line);
        usage += line.charge;
        notifyDataSetChanged();
    }

    // 审阅说明：先查尺寸后下采样；源 JPEG 不落盘，解码结束立即擦除压缩字节。
    private void decode(Line line) {
        byte[] input;
        synchronized (line) { input = line.jpeg; }
        if (input == null) return;
        Bitmap decoded = null;
        try {
            BitmapFactory.Options options = new BitmapFactory.Options();
            options.inJustDecodeBounds = true;
            BitmapFactory.decodeByteArray(input, 0, input.length, options);
            if ("image/jpeg".equals(options.outMimeType) && options.outWidth > 0 && options.outHeight > 0
                    && Math.max(options.outWidth, options.outHeight) <= 4096
                    && (long) options.outWidth * options.outHeight <= 16_777_216L) {
                // Preserve tall photos' detail within the same per-line pixel reservation.
                options.inSampleSize = PrivateChatPhotoPicker.sample(options.outWidth, options.outHeight, 4096, EDGE * EDGE);
                options.inJustDecodeBounds = false;
                options.inMutable = true;
                options.inPreferredConfig = Bitmap.Config.ARGB_8888;
                decoded = BitmapFactory.decodeByteArray(input, 0, input.length, options);
            }
        } catch (RuntimeException | java.io.IOException invalid) { /* A corrupt peer photo is omitted. */ }
        finally { Arrays.fill(input, (byte) 0); }
        synchronized (line) {
            line.jpeg = null;
            if (line.wiped) { erase(decoded); return; }
            line.bitmap = decoded;
            main.post(() -> {
                if (closed || line.wiped) return;
                if (line.bitmap == null) remove(line);
                else {
                    usage -= line.charge;
                    line.charge = line.bitmap.getAllocationByteCount();
                    usage += line.charge;
                }
                line.task = null;
                notifyDataSetChanged();
            });
        }
    }

    private static void erase(Bitmap image) {
        if (image != null && !image.isRecycled()) {
            if (image.isMutable()) image.eraseColor(Color.TRANSPARENT);
            image.recycle();
        }
    }

    // 审阅说明：移除消息同时解绑可见行与图片预览，避免位图回收后控件仍引用旧像素。
    private void remove(Line line) {
        if (!lines.remove(line)) return;
        if (line.task != null) decoder.remove(line.task);
        for (FrameLayout row : rows) if (row.getTag() == line) unbind(row);
        activity.dismissPreview(line);
        usage -= line.charge;
        line.clear();
    }

    private static void unbind(FrameLayout row) {
        row.setTag(null);
        row.setOnClickListener(null);
        View content = row.getChildAt(0);
        if (content instanceof ImageView image) image.setImageDrawable(null);
        if (content instanceof TextView text) text.setText("");
    }

    // 审阅说明：停止待解码任务并清空所有行；运行中的解码通过 line.wiped 判断并释放迟到位图。
    void close() {
        if (closed) return;
        closed = true;
        decoder.shutdownNow();
        for (FrameLayout row : rows) unbind(row);
        rows.clear();
        for (Line line : lines) line.clear();
        main.removeCallbacksAndMessages(null);
        lines.clear();
        usage = 0;
    }

    @Override public int getCount() { return lines.size(); }
    @Override public Line getItem(int index) { return lines.get(index); }
    @Override public long getItemId(int index) { return index; }
    @Override public int getViewTypeCount() { return 2; }
    @Override public int getItemViewType(int index) { return getItem(index).text != null ? 0 : 1; }

    @Override public View getView(int index, View recycled, ViewGroup parent) {
        FrameLayout row = recycled instanceof FrameLayout ? (FrameLayout)recycled : new FrameLayout(activity);
        rows.add(row);
        unbind(row);
        Line line = getItem(index);
        row.setTag(line);
        boolean photo = line.text == null;
        View bubble = row.getChildAt(0);
        if (photo && !(bubble instanceof ImageView)) {
            row.removeAllViews();
            ImageView image = new ImageView(activity);
            image.setScaleType(ImageView.ScaleType.FIT_CENTER);
            image.setContentDescription("密聊照片");
            row.addView(bubble = image);
        } else if (!photo && !(bubble instanceof TextView)) {
            row.removeAllViews();
            TextView text = activity.text("", 16, false);
            text.setPadding(activity.dp(13), activity.dp(8), activity.dp(13), activity.dp(8));
            row.addView(bubble = text);
        }
        if (photo) {
            ((ImageView)bubble).setImageBitmap(line.bitmap);
            row.setOnClickListener(v -> activity.preview(line));
        } else ((TextView)bubble).setText(line.text, 0, line.text.length);
        bubble.setBackground(activity.shape(line.mine ? 0xffcce9eb : 0xffffffff, 17));
        FrameLayout.LayoutParams p = new FrameLayout.LayoutParams(photo ? activity.dp(175) : -2,
                photo ? activity.dp(140) : -2, line.mine ? Gravity.END : Gravity.START);
        p.setMargins(activity.dp(line.mine ? 32 : 3), activity.dp(3),
                activity.dp(line.mine ? 3 : 32), activity.dp(3));
        bubble.setLayoutParams(p);
        return row;
    }
}
