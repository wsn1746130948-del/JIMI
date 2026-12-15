package dev.wired.ultra;

import android.app.WallpaperManager;
import android.content.Context;
import android.graphics.BitmapFactory;

import java.io.ByteArrayInputStream;
import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import android.util.AtomicFile;
import java.util.Map;

/** One user-requested update on a worker thread. The OS owns both wallpaper files. */
final class RigWallpaper {
    private RigWallpaper() {}

    static synchronized String apply(Context context, Object args) {
        if (!(args instanceof Map)) return "failed";
        Map<?, ?> images = (Map<?, ?>) args;
        boolean homeApplied = false;
        try {
            WallpaperManager manager = context.getSystemService(WallpaperManager.class);
            if (manager == null || !manager.isWallpaperSupported()
                    || !manager.isSetWallpaperAllowed()) return "failed";

            // Check both renders before replacing either. Decode only their headers,
            // avoiding two more full-sized ARGB buffers on the phone.
            Object home = images.get("home"), lock = images.get("lock");
            for (Object value : new Object[]{home, lock}) {
                if (!(value instanceof byte[])) return "failed";
                byte[] png = (byte[]) value;
                if (png.length < 57 || png.length > 12 * 1024 * 1024) return "failed";
                BitmapFactory.Options info = new BitmapFactory.Options();
                info.inJustDecodeBounds = true;
                BitmapFactory.decodeByteArray(png, 0, png.length, info);
                if (!"image/png".equals(info.outMimeType)
                        || info.outWidth <= 0 || info.outHeight <= 0
                        || info.outWidth > 4096 || info.outHeight > 4096
                        || (long) info.outWidth * info.outHeight > 4L * 1024 * 1024) return "failed";
            }

            int systemId = manager.setStream(new ByteArrayInputStream((byte[]) home),
                    null, false, WallpaperManager.FLAG_SYSTEM);
            if (systemId <= 0 || manager.getWallpaperId(WallpaperManager.FLAG_SYSTEM) != systemId) {
                return "failed";
            }
            homeApplied = true;
            int lockId = manager.setStream(new ByteArrayInputStream((byte[]) lock),
                    null, false, WallpaperManager.FLAG_LOCK);
            if (lockId <= 0 || manager.getWallpaperId(WallpaperManager.FLAG_LOCK) != lockId) {
                return "homeOnly";
            }
            // Only cache our own artwork for the native preview. WallpaperManager
            // still owns the real lock wallpaper if Android evicts the cache.
            AtomicFile cache = new AtomicFile(new File(context.getCacheDir(), "rig-lock.png"));
            FileOutputStream out = null;
            try {
                out = cache.startWrite();
                out.write((byte[]) lock);
                cache.finishWrite(out);
            } catch (IOException ignored) {
                cache.failWrite(out);
                cache.delete();
            }
            return "ok";
        } catch (IOException | RuntimeException unavailable) {
            return homeApplied ? "homeOnly" : "failed";
        }
    }
}
