// 维护说明（职责与约束）
// 密聊照片选择、解码和限制处理，尽量将大图转换为受控大小后再加密发送。
// 选择完成并不保证密聊仍打开；取消或会话结束时释放图片、字节缓冲和回调引用。
// 本地选择的原始相册文件不属于应用缓存，不能因清理密聊而删除用户原图。

package com.jimi.updatenative;

import android.Manifest;
import android.app.Activity;
import android.app.Dialog;
import android.content.ContentResolver;
import android.content.ContentUris;
import android.content.pm.PackageManager;
import android.content.res.AssetFileDescriptor;
import android.database.Cursor;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.graphics.Matrix;
import android.graphics.Color;
import android.graphics.ColorSpace;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.CancellationSignal;
import android.os.Handler;
import android.os.Looper;
import android.provider.MediaStore;
import android.view.Gravity;
import android.view.View;
import android.view.WindowManager;
import android.widget.Button;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import java.io.IOException;
import java.io.OutputStream;
import java.util.Arrays;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.function.Consumer;

/** Activity-owned, protected photo selection. No thumbnails, URIs or grants are saved by JIMI. */
final class PrivateChatPhotoPicker implements AutoCloseable {
    private static final int REQUEST = 0x4a50, PAGE = 12, PHOTO_EDGE = 1600;
    private static final long MAX_SOURCE_BYTES = 64L << 20;
    private static final Uri IMAGES = MediaStore.Images.Media.EXTERNAL_CONTENT_URI;
    private final Activity activity;
    private final Consumer<byte[]> onPhoto;
    private final Consumer<String> onError;
    private final Handler main = new Handler(Looper.getMainLooper());
    private final ExecutorService worker = Executors.newSingleThreadExecutor();
    private Dialog dialog;
    private LinearLayout body;
    private final ImageView[] cells = new ImageView[PAGE];
    private Work current;
    private boolean closed, asking;

    PrivateChatPhotoPicker(Activity activity, Consumer<byte[]> onPhoto, Consumer<String> onError) {
        this.activity = activity;
        this.onPhoto = onPhoto;
        this.onError = onError;
    }

    private boolean has(String permission) {
        return activity.checkSelfPermission(permission) == PackageManager.PERMISSION_GRANTED;
    }

    private boolean canRead() {
        if (Build.VERSION.SDK_INT < 33) return has(Manifest.permission.READ_EXTERNAL_STORAGE);
        return has(Manifest.permission.READ_MEDIA_IMAGES) || (Build.VERSION.SDK_INT >= 34 &&
                has(Manifest.permission.READ_MEDIA_VISUAL_USER_SELECTED));
    }

    private void requestAccess() {
        if (closed || asking) return;
        asking = true;
        String[] permissions;
        if (Build.VERSION.SDK_INT >= 34) permissions = new String[]{Manifest.permission.READ_MEDIA_IMAGES,
                Manifest.permission.READ_MEDIA_VISUAL_USER_SELECTED};
        else if (Build.VERSION.SDK_INT >= 33) permissions = new String[]{Manifest.permission.READ_MEDIA_IMAGES};
        else permissions = new String[]{Manifest.permission.READ_EXTERNAL_STORAGE};
        activity.requestPermissions(permissions, REQUEST);
    }

    boolean onRequestPermissionsResult(int requestCode) {
        if (requestCode != REQUEST) return false;
        if (!asking || closed) return true;
        asking = false;
        if (canRead()) {
            if (dialog == null) open(); else loadPage(0, false);
        } else onError.accept("需要照片访问权限才能选择图片");
        return true;
    }

    void open() {
        if (closed || asking || dialog != null || activity.isFinishing() || activity.isDestroyed()) return;
        if (!canRead()) { requestAccess(); return; }
        dialog = new Dialog(activity);
        dialog.setTitle("选择密聊照片");
        dialog.getWindow().addFlags(WindowManager.LayoutParams.FLAG_SECURE);
        body = column();
        body.setPadding(dp(10), dp(6), dp(10), dp(8));
        ScrollView scroll = new ScrollView(activity);
        scroll.setSaveEnabled(false);
        scroll.setSaveFromParentEnabled(false);
        if (Build.VERSION.SDK_INT >= 29)
            scroll.setImportantForContentCapture(View.IMPORTANT_FOR_CONTENT_CAPTURE_NO_EXCLUDE_DESCENDANTS);
        scroll.addView(body);
        dialog.setContentView(scroll);
        dialog.setOnDismissListener(ignored -> clearDialog());
        dialog.show();
        dialog.getWindow().setLayout(WindowManager.LayoutParams.MATCH_PARENT, WindowManager.LayoutParams.WRAP_CONTENT);
        loadPage(0, false);
    }

    private int dp(int size) { return (int) (activity.getResources().getDisplayMetrics().density * size + .5f); }
    private LinearLayout column() {
        LinearLayout view = new LinearLayout(activity);
        view.setOrientation(LinearLayout.VERTICAL);
        return view;
    }
    private Button button(String label, Runnable click) {
        Button result = new Button(activity);
        result.setText(label);
        result.setOnClickListener(v -> click.run());
        return result;
    }
    private void note(String message) {
        TextView label = new TextView(activity);
        label.setGravity(Gravity.CENTER);
        label.setText(message);
        body.addView(label);
    }

    // Handler callbacks capture only this cancellation envelope. Discarding it
    // also wipes results that were produced off-thread but not yet displayed.
    // 审阅说明：每页/每次选图独占取消信号和结果缓冲，旧任务只持有此封套，不直接更新新页。
    private static final class Work {
        final CancellationSignal cancel = new CancellationSignal();
        final long[] ids = new long[PAGE];
        final int[] rotations = new int[PAGE];
        final Bitmap[] thumbnails = new Bitmap[PAGE];
        byte[] jpeg;
        int count;
        boolean older, newer;

        synchronized void discard() {
            cancel.cancel();
            Arrays.fill(ids, 0L);
            Arrays.fill(rotations, 0);
            count = 0;
            older = newer = false;
            for (int i = 0; i < thumbnails.length; i++) {
                erase(thumbnails[i]);
                thumbnails[i] = null;
            }
            if (jpeg != null) { Arrays.fill(jpeg, (byte) 0); jpeg = null; }
        }
    }

    // 审阅说明：先清掉 ImageView 引用和监听再回收位图，避免界面绘制已释放图片。
    private void releaseWork() {
        for (int i = 0; i < cells.length; i++) {
            if (cells[i] != null) {
                cells[i].setImageDrawable(null);
                cells[i].setOnClickListener(null);
                cells[i] = null;
            }
        }
        if (body != null) body.removeAllViews();
        if (current != null) {
            current.discard();
            current = null;
        }
    }

    private void clearDialog() {
        releaseWork();
        main.removeCallbacksAndMessages(null);
        body = null;
        dialog = null;
    }

    private void loadPage(long anchor, boolean newer) {
        if (closed || dialog == null) return;
        releaseWork();
        Work work = current = new Work();
        note("正在读取照片…");
        body.addView(button("取消", dialog::dismiss));
        worker.execute(() -> {
            try {
                readPage(work, anchor, newer);
                main.post(() -> { if (current == work && !closed) showPage(work); });
            } catch (RuntimeException | OutOfMemoryError ex) {
                // An Android image decoder can exhaust a low-memory process
                // even with subsampling. Discard this page and its thumbnails.
                failed(work);
            }
        });
    }

    private void readPage(Work work, long anchor, boolean newer) {
        ContentResolver resolver = activity.getContentResolver();
        String id = MediaStore.Images.Media._ID, orientation = MediaStore.Images.Media.ORIENTATION;
        String[] projection = {id, orientation};
        String where = anchor <= 0 ? null : id + (newer ? " > ?" : " < ?");
        String[] args = where == null ? null : new String[]{Long.toString(anchor)};
        String order = id + (newer ? " ASC" : " DESC");
        Cursor cursor;
        if (Build.VERSION.SDK_INT >= 26) {
            Bundle query = new Bundle();
            if (where != null) {
                query.putString(ContentResolver.QUERY_ARG_SQL_SELECTION, where);
                query.putStringArray(ContentResolver.QUERY_ARG_SQL_SELECTION_ARGS, args);
            }
            query.putString(ContentResolver.QUERY_ARG_SQL_SORT_ORDER, order);
            query.putInt(ContentResolver.QUERY_ARG_LIMIT, PAGE + 1);
            cursor = resolver.query(IMAGES, projection, query, work.cancel);
        } else cursor = resolver.query(IMAGES, projection, where, args, order, work.cancel);
        long[] ids = new long[PAGE];
        int[] rotations = new int[PAGE];
        try {
            int size = 0;
            boolean more;
            try (Cursor rows = cursor) {
                if (rows == null) throw new IllegalStateException();
                while (size < PAGE && rows.moveToNext()) {
                    ids[size] = rows.getLong(0);
                    rotations[size++] = rows.getInt(1);
                }
                more = rows.moveToNext();
            }
            synchronized (work) {
                if (work.cancel.isCanceled()) return;
                work.count = size;
                work.older = newer ? anchor > 0 : more;
                work.newer = newer ? more : anchor > 0;
            }
            for (int i = 0; i < size; i++) {
                work.cancel.throwIfCanceled();
                int source = newer ? size - 1 - i : i;
                Bitmap thumb;
                try { thumb = decode(resolver, ids[source], rotations[source], 192, 192 * 192, work.cancel); }
                catch (IOException | RuntimeException unreadable) { thumb = null; }
                synchronized (work) {
                    if (work.cancel.isCanceled()) { erase(thumb); return; }
                    work.ids[i] = ids[source];
                    work.rotations[i] = rotations[source];
                    work.thumbnails[i] = thumb;
                }
            }
        } finally { Arrays.fill(ids, 0); Arrays.fill(rotations, 0); }
    }

    private void showPage(Work work) {
        body.removeAllViews();
        note(work.count == 0 ? "暂无可访问的照片" : "点选照片以发送");
        LinearLayout row = null;
        for (int i = 0; i < work.count; i++) {
            if (i % 3 == 0) {
                row = new LinearLayout(activity);
                body.addView(row);
            }
            ImageView image = cells[i] = new ImageView(activity);
            image.setPadding(dp(2), dp(2), dp(2), dp(2));
            image.setScaleType(ImageView.ScaleType.CENTER_CROP);
            image.setContentDescription("照片 " + (i + 1));
            image.setImageBitmap(work.thumbnails[i]);
            final int slot = i;
            if (work.thumbnails[i] != null) image.setOnClickListener(v -> select(work, slot));
            row.addView(image, new LinearLayout.LayoutParams(0, dp(76), 1f));
        }
        LinearLayout navigation = new LinearLayout(activity);
        if (work.count > 0 && work.newer)
            navigation.addView(button("上一页", () -> loadPage(work.ids[0], true)));
        if (work.count > 0 && work.older)
            navigation.addView(button("下一页", () -> loadPage(work.ids[work.count - 1], false)));
        navigation.addView(button("取消", dialog::dismiss));
        body.addView(navigation);
        if (Build.VERSION.SDK_INT >= 34 && !has(Manifest.permission.READ_MEDIA_IMAGES))
            body.addView(button("选择更多可访问的照片", this::requestAccess));
    }

    // 审阅说明：复制用户选中的媒体 ID 后释放整页缩略图，再在新取消封套中处理原图。
    private void select(Work page, int slot) {
        if (current != page || closed) return;
        long id = page.ids[slot];
        int rotation = page.rotations[slot];
        releaseWork();
        Work work = current = new Work();
        note("正在处理照片…");
        body.addView(button("取消", dialog::dismiss));
        worker.execute(() -> {
            Bitmap bitmap = null;
            try {
                bitmap = decode(activity.getContentResolver(), id, rotation, 4096, PHOTO_EDGE * PHOTO_EDGE, work.cancel);
                byte[] jpeg = encode(bitmap, work.cancel);
                synchronized (work) {
                    if (work.cancel.isCanceled()) { Arrays.fill(jpeg, (byte) 0); return; }
                    work.jpeg = jpeg;
                }
                main.post(() -> {
                    if (closed || current != work || !dialog.isShowing()) return;
                    byte[] result;
                    synchronized (work) { result = work.jpeg; work.jpeg = null; }
                    dialog.dismiss();
                    onPhoto.accept(result);
                });
            } catch (IOException | RuntimeException | OutOfMemoryError ex) { failed(work); }
            finally { erase(bitmap); }
        });
    }

    private void failed(Work work) {
        main.post(() -> {
            if (current == work && !closed) {
                dialog.dismiss();
                onError.accept("无法读取这张照片或相册，请重新选择");
            }
        });
    }

    // 审阅说明：尺寸检测先于像素分配；按二次幂下采样，使原图大小不直接决定显示内存。
    static int sample(int width, int height, int maxEdge, int maxPixels) throws IOException {
        if (maxEdge <= 0 || maxPixels <= 0 || width <= 0 || height <= 0 || Math.max(width, height) > 32768 ||
                (long) width * height > 160_000_000L) throw new IOException();
        int scale = 1;
        while (true) {
            int w = (width + scale - 1) / scale, h = (height + scale - 1) / scale;
            if (Math.max(w, h) <= maxEdge && (long) w * h <= maxPixels) return scale;
            scale *= 2;
        }
    }

    private static AssetFileDescriptor source(ContentResolver resolver, Uri uri,
                                               CancellationSignal cancel) throws IOException {
        cancel.throwIfCanceled();
        AssetFileDescriptor file = resolver.openAssetFileDescriptor(uri, "r", cancel);
        if (file == null) throw new IOException();
        long length = file.getLength();
        if (length < 1 || length > MAX_SOURCE_BYTES) { file.close(); throw new IOException(); }
        return file;
    }

    private static Bitmap decode(ContentResolver resolver, long id, int rotation, int maxEdge, int maxPixels,
                                 CancellationSignal cancel) throws IOException {
        Uri uri = ContentUris.withAppendedId(IMAGES, id);
        BitmapFactory.Options options = new BitmapFactory.Options();
        options.inJustDecodeBounds = true;
        Bitmap bitmap;
        // Keep bounds inspection and decode on the same seekable MediaStore
        // file, even if the user replaces this album entry mid-selection.
        try (AssetFileDescriptor file = source(resolver, uri, cancel)) {
            if (file.getStartOffset() != 0) throw new IOException();
            BitmapFactory.decodeFileDescriptor(file.getFileDescriptor(), null, options);
            options.inSampleSize = sample(options.outWidth, options.outHeight, maxEdge, maxPixels);
            cancel.throwIfCanceled();
            options.inJustDecodeBounds = false;
            options.inMutable = true;
            options.inPreferredConfig = Bitmap.Config.ARGB_8888;
            if (Build.VERSION.SDK_INT >= 26) options.inPreferredColorSpace = ColorSpace.get(ColorSpace.Named.SRGB);
            bitmap = BitmapFactory.decodeFileDescriptor(file.getFileDescriptor(), null, options);
        }
        if (bitmap == null) throw new IOException();
        if (Math.max(bitmap.getWidth(), bitmap.getHeight()) > maxEdge ||
                (long)bitmap.getWidth() * bitmap.getHeight() > maxPixels || cancel.isCanceled()) {
            erase(bitmap);
            throw new IOException();
        }
        if (rotation == 90 || rotation == 180 || rotation == 270) {
            Bitmap turned = null;
            try {
                Matrix matrix = new Matrix();
                matrix.setRotate(rotation);
                turned = Bitmap.createBitmap(bitmap, 0, 0, bitmap.getWidth(), bitmap.getHeight(), matrix, true);
                return turned;
            } finally {
                if (turned != bitmap) erase(bitmap);
            }
        }
        return bitmap;
    }

    // Encode pixels only. No filename, content URI, timestamps, EXIF or original JPEG segments are copied.
    // 审阅说明：重新编码像素并限制输出为 1 MiB，失败逐步降低质量/尺寸，不复制原图元数据。
    static byte[] encode(Bitmap bitmap, CancellationSignal cancel) throws IOException {
        byte[] buffer = new byte[PrivateChatWire.MAX_PHOTO];
        Bitmap input = bitmap;
        try {
            int[] qualities = {84, 64, 72};
            for (int attempt = 0; attempt < qualities.length; attempt++) {
                cancel.throwIfCanceled();
                if (attempt == 2) input = Bitmap.createScaledBitmap(bitmap, Math.max(1, bitmap.getWidth() / 2),
                        Math.max(1, bitmap.getHeight() / 2), true);
                int[] written = {0};
                OutputStream bounded = new OutputStream() {
                    @Override public void write(int value) {
                        if (written[0] < buffer.length) buffer[written[0]++] = (byte) value;
                        else written[0] = buffer.length + 1;
                    }
                    @Override public void write(byte[] bytes, int off, int len) throws IOException {
                        if (cancel.isCanceled()) throw new IOException();
                        if (len > buffer.length - written[0]) { written[0] = buffer.length + 1; return; }
                        System.arraycopy(bytes, off, buffer, written[0], len);
                        written[0] += len;
                    }
                };
                if (input.compress(Bitmap.CompressFormat.JPEG, qualities[attempt], bounded) &&
                        written[0] > 0 && written[0] <= buffer.length) {
                    cancel.throwIfCanceled();
                    return Arrays.copyOf(buffer, written[0]);
                }
            }
            throw new IOException();
        } finally {
            if (input != bitmap) erase(input);
            Arrays.fill(buffer, (byte) 0);
        }
    }

    static void erase(Bitmap bitmap) {
        if (bitmap == null || bitmap.isRecycled()) return;
        if (bitmap.isMutable()) bitmap.eraseColor(Color.TRANSPARENT);
        bitmap.recycle();
    }

    // 审阅说明：撤销授权等待标记、解除对话框监听、擦除工作结果，最后中断选图后台队列。
    @Override public void close() {
        closed = true;
        asking = false;
        if (dialog != null) {
            dialog.setOnDismissListener(null);
            dialog.dismiss();
        }
        clearDialog();
        worker.shutdownNow();
    }
}
