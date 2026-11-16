// 维护说明（职责与约束）
// 聊天附件的原生打开桥：先从允许的私有目录生成有界副本，再授予外部应用只读访问。
// 音频播放器、进度回调和对话框由此对象共同持有，stop 要同时释放三者。
// 外部阅读器可能仍在使用已授权副本，因此副本回收与原始聊天缓存的生命周期不同。

package com.jimi.updatenative;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.ClipData;
import android.content.Context;
import android.content.Intent;
import android.media.AudioAttributes;
import android.media.MediaPlayer;
import android.net.Uri;
import android.os.Handler;
import android.os.Looper;
import android.webkit.MimeTypeMap;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.SeekBar;
import android.widget.TextView;
import androidx.core.content.FileProvider;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.util.HashMap;
import java.util.Map;
import java.util.UUID;

/** Explicit user opens only: private bounded copies, read grants, lifecycle-owned audio. */
final class ChatAttachments {
    static final long MAX_BYTES = 32L * 1024 * 1024;
    private MediaPlayer player;
    private AlertDialog dialog;
    private final Handler main = new Handler(Looper.getMainLooper());
    private Runnable progress;

    // 审阅说明：先解析真实路径，再限制私有根目录和聊天缓存子目录；复制结果专供 FileProvider 授权。
    static File privateMedia(Context context, String sourcePath) throws IOException {
        File source = new File(sourcePath).getCanonicalFile();
        String path = source.getPath();
        boolean privateRoot = path.startsWith(context.getFilesDir().getCanonicalPath() + File.separator)
                || path.startsWith(context.getCacheDir().getCanonicalPath() + File.separator)
                || path.startsWith(new File(context.getDataDir(), "app_flutter").getCanonicalPath() + File.separator);
        boolean attachment = path.contains(File.separator + "outgoing_media" + File.separator)
                || path.contains(File.separator + "chat_media" + File.separator);
        if (!privateRoot || !attachment || !source.isFile() || source.length() < 1 || source.length() > MAX_BYTES)
            throw new IOException("invalid_attachment");
        return source;
    }

    static File stage(Context context, String sourcePath, String title) throws IOException {
        File source = privateMedia(context, sourcePath);
        File directory = new File(context.getCacheDir(), "jimi_chat_attachments");
        if (!directory.isDirectory() && !directory.mkdirs()) throw new IOException("cache_unavailable");
        String name = title.replaceAll("[\\\\/<>:\"|?*\\p{Cntrl}]", "_");
        if (name.length() > 160) name = name.substring(name.length() - 160);
        if (name.isEmpty() || name.equals(".") || name.equals("..")) name = "attachment.bin";
        File destination = new File(directory, UUID.randomUUID().toString() + "-" + name);
        // 审阅说明：复制过程中再次累计大小，防止源文件在初次 stat 后变大；失败只删除本次副本。
        try (FileInputStream input = new FileInputStream(source); FileOutputStream output = new FileOutputStream(destination)) {
            byte[] buffer = new byte[65536];
            long size = 0;
            int count;
            while ((count = input.read(buffer)) >= 0) {
                size += count;
                if (size > MAX_BYTES) throw new IOException("attachment_too_large");
                output.write(buffer, 0, count);
            }
            if (size == 0) throw new IOException("empty_attachment");
        } catch (IOException error) {
            destination.delete();
            throw error;
        }
        // 审阅说明：副本按一天过期回收，当前没有同日总字节/数量上限；不能把单附件上限误作缓存总上限。
        // Prior grants may remain in use by an external viewer. Expire copies after a day.
        File[] cached = directory.listFiles();
        if (cached != null) for (File old : cached)
            if (!old.equals(destination) && old.lastModified() < System.currentTimeMillis() - 86400000L) old.delete();
        return destination;
    }

    Map<String, Object> open(Activity activity, File file, String mime, String title) {
        if (activity == null || activity.isFinishing()) return answer(false, "activity_unavailable");
        // 审阅说明：每次显式打开前终止上一个播放器与进度回调，同一桥最多持有一个音频对话框。
        stop();
        if (mime.startsWith("audio/")) return audio(activity, file, title);
        try {
            if ("application/octet-stream".equals(mime)) {
                String extension = MimeTypeMap.getFileExtensionFromUrl(Uri.encode(title, "."));
                String guessed = MimeTypeMap.getSingleton().getMimeTypeFromExtension(extension.toLowerCase(java.util.Locale.ROOT));
                if (guessed != null) mime = guessed;
            }
            Uri uri = FileProvider.getUriForFile(activity, activity.getPackageName() + ".jimi.chatattachments", file);
            Intent intent = viewIntent(uri, mime, title);
            activity.startActivity(Intent.createChooser(intent, "打开附件"));
            return answer(true, "");
        } catch (RuntimeException error) {
            return answer(false, "no_viewer");
        }
    }

    static Intent viewIntent(Uri uri, String mime, String title) {
        Intent intent = new Intent(Intent.ACTION_VIEW).setDataAndType(uri, mime)
                .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
        intent.setClipData(ClipData.newRawUri(title, uri));
        return intent;
    }

    private Map<String, Object> audio(Activity activity, File file, String title) {
        final MediaPlayer media = new MediaPlayer();
        player = media;
        LinearLayout panel = new LinearLayout(activity);
        panel.setOrientation(LinearLayout.VERTICAL);
        int padding = Math.round(20 * activity.getResources().getDisplayMetrics().density);
        panel.setPadding(padding, padding, padding, padding);
        TextView status = new TextView(activity);
        status.setText("正在准备播放…");
        SeekBar seek = new SeekBar(activity);
        seek.setEnabled(false);
        Button toggle = new Button(activity);
        toggle.setText("暂停");
        toggle.setEnabled(false);
        panel.addView(status); panel.addView(seek); panel.addView(toggle);
        dialog = new AlertDialog.Builder(activity).setTitle(title).setView(panel)
                .setNegativeButton("关闭", (which, button) -> stop()).create();
        dialog.setOnDismissListener(which -> stop());
        dialog.show();
        try {
            media.setAudioAttributes(new AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_MEDIA)
                    .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build());
            media.setDataSource(file.getPath());
            // 审阅说明：异步 prepare 完成后用对象身份核对当前播放器，避免旧回调操作后来新开的音频。
            media.setOnPreparedListener(ready -> {
                if (player != ready) return;
                seek.setMax(ready.getDuration()); seek.setEnabled(true); toggle.setEnabled(true);
                ready.start();
                progress = new Runnable() {
                    @Override public void run() {
                        if (player != ready) return;
                        int position = ready.getCurrentPosition();
                        seek.setProgress(position);
                        status.setText(String.format(java.util.Locale.ROOT, "%d:%02d / %d:%02d",
                                position / 60000, position / 1000 % 60,
                                ready.getDuration() / 60000, ready.getDuration() / 1000 % 60));
                        main.postDelayed(this, 300);
                    }
                };
                main.post(progress);
            });
            media.setOnCompletionListener(done -> { toggle.setText("重播"); });
            media.setOnErrorListener((failed, what, extra) -> {
                if (progress != null) main.removeCallbacks(progress);
                progress = null;
                if (player == failed) player = null;
                failed.release();
                status.setText("无法播放此音频"); toggle.setEnabled(false); return true;
            });
            toggle.setOnClickListener(view -> {
                if (player != media) return;
                if (media.isPlaying()) { media.pause(); toggle.setText("播放"); }
                else { media.start(); toggle.setText("暂停"); }
            });
            seek.setOnSeekBarChangeListener(new SeekBar.OnSeekBarChangeListener() {
                @Override public void onProgressChanged(SeekBar bar, int value, boolean user) {
                    if (user && player == media) media.seekTo(value);
                }
                @Override public void onStartTrackingTouch(SeekBar bar) { }
                @Override public void onStopTrackingTouch(SeekBar bar) { }
            });
            media.prepareAsync();
            return answer(true, "");
        } catch (IOException | RuntimeException error) {
            stop(); return answer(false, "audio_unavailable");
        }
    }

    void stop() {
        if (progress != null) main.removeCallbacks(progress);
        progress = null;
        // 审阅说明：先清空成员再释放对象，使重入的关闭或迟到回调能观察到无活动播放器。
        MediaPlayer old = player; player = null;
        if (old != null) old.release();
        AlertDialog oldDialog = dialog; dialog = null;
        // 审阅说明：解除 dismiss 监听后再关闭，防止 stop 与 onDismiss 互相递归。
        if (oldDialog != null) { oldDialog.setOnDismissListener(null); oldDialog.dismiss(); }
    }

    static Map<String, Object> answer(boolean opened, String reason) {
        Map<String, Object> result = new HashMap<>();
        result.put("available", opened); result.put("opened", opened);
        if (!reason.isEmpty()) result.put("reason", reason);
        return result;
    }
}
