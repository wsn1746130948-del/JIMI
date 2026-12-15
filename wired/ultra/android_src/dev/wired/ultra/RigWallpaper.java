package dev.wired.ultra;

import android.app.WallpaperManager;
import android.content.Context;
import android.content.SharedPreferences;
import android.content.res.Resources;
import android.graphics.BitmapFactory;
import android.os.Build;
import android.util.AtomicFile;
import android.util.TypedValue;

import java.io.ByteArrayInputStream;
import java.io.File;
import java.io.IOException;
import java.util.Map;

/** Both surfaces follow one system-managed image. No second lock bitmap. */
final class RigWallpaper {
    private RigWallpaper() {}

    /** Android centre-crops both the HOME wallpaper and its lock-screen fallback. */
    static double homeScale(Context context) {
        if (Build.VERSION.SDK_INT < 30) return 1.0;
        Resources resources = context.getResources();
        int id = resources.getIdentifier("config_wallpaperMaxScale", "dimen", "android");
        if (id == 0) return 1.0;
        try {
            TypedValue value = new TypedValue();
            resources.getValue(id, value, true);
            if (value.type != TypedValue.TYPE_FLOAT) return 1.0;
            float factor = value.getFloat();
            return factor >= 1f && factor <= 1.25f ? factor : 1.0;
        } catch (Resources.NotFoundException missing) {
            return 1.0;
        }
    }

    private static SharedPreferences prefs(Context context) {
        return context.getSharedPreferences("wired.ultra.home", Context.MODE_PRIVATE);
    }

    // Never make HOME transparent over an unrelated user wallpaper.
    static String sharedArt(Context context) {
        SharedPreferences saved = prefs(context);
        int id = saved.getInt("artId", -1);
        if (id <= 0) return "";
        try {
            WallpaperManager manager = context.getSystemService(WallpaperManager.class);
            return manager != null && manager.getWallpaperId(WallpaperManager.FLAG_SYSTEM) == id
                    ? saved.getString("artFrame", "") : "";
        } catch (RuntimeException unavailable) {
            return "";
        }
    }

    static synchronized String apply(Context context, Object args) {
        if (!(args instanceof Map)) return "failed";
        Map<?, ?> request = (Map<?, ?>) args;
        if (!(request.get("image") instanceof byte[]) || !(request.get("frame") instanceof String)) {
            return "failed";
        }
        String frame = (String) request.get("frame");
        if (frame.length() > 96) return "failed";
        byte[] png = (byte[]) request.get("image");
        if (png.length < 57 || png.length > 12 * 1024 * 1024) return "failed";
        try {
            WallpaperManager manager = context.getSystemService(WallpaperManager.class);
            if (manager == null || !manager.isWallpaperSupported()
                    || !manager.isSetWallpaperAllowed()) return "failed";
            BitmapFactory.Options info = new BitmapFactory.Options();
            info.inJustDecodeBounds = true;
            BitmapFactory.decodeByteArray(png, 0, png.length, info);
            if (!"image/png".equals(info.outMimeType)
                    || info.outWidth <= 0 || info.outHeight <= 0
                    || info.outWidth > 4096 || info.outHeight > 4096
                    || (long) info.outWidth * info.outHeight > 4L * 1024 * 1024) return "failed";

            // A single write removes the separate, differently cropped keyguard
            // image. Android reports a negative lock ID when it follows HOME.
            int id = manager.setStream(new ByteArrayInputStream(png), null, false,
                    WallpaperManager.FLAG_SYSTEM | WallpaperManager.FLAG_LOCK);
            if (id <= 0 || manager.getWallpaperId(WallpaperManager.FLAG_SYSTEM) != id) {
                return "failed";
            }
            prefs(context).edit().putInt("artId", id).putString("artFrame", frame).apply();
            new AtomicFile(new File(context.getCacheDir(), "rig-lock.png")).delete();
            int lock = manager.getWallpaperId(WallpaperManager.FLAG_LOCK);
            return lock <= 0 || lock == id ? "ok" : "homeOnly";
        } catch (IOException | RuntimeException unavailable) {
            return "failed";
        }
    }
}
