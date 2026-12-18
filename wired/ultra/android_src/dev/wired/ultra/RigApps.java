package dev.wired.ultra;

import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.pm.ActivityInfo;
import android.content.pm.PackageManager;
import android.content.pm.ResolveInfo;
import android.graphics.Bitmap;
import android.graphics.Canvas;
import android.graphics.drawable.Drawable;
import android.util.LruCache;

import java.io.ByteArrayOutputStream;
import java.text.Collator;
import java.util.ArrayList;
import java.util.Collections;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

/** Only the active user's exported MAIN/LAUNCHER components are addressable. */
final class RigApps {
    private final Context context;
    private final PackageManager packages;
    private volatile Map<String, ResolveInfo> current = Collections.emptyMap();
    private final LruCache<String, byte[]> cache = new LruCache<String, byte[]>(4 * 1024 * 1024) {
        @Override protected int sizeOf(String key, byte[] value) { return value.length; }
    };

    RigApps(Context context) {
        this.context = context;
        packages = context.getPackageManager();
    }

    synchronized void invalidate() {
        current = Collections.emptyMap();
        cache.evictAll();
    }

    List<Map<String, String>> list() {
        Intent intent = new Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER);
        Map<String, ResolveInfo> found = new HashMap<>();
        List<Map<String, String>> result = new ArrayList<>();
        for (ResolveInfo item : packages.queryIntentActivities(intent, 0)) {
            if (Thread.currentThread().isInterrupted()) return Collections.emptyList();
            ActivityInfo activity = item.activityInfo;
            if (activity == null || !activity.exported || !activity.enabled ||
                    context.getPackageName().equals(activity.packageName)) continue;
            String id = new ComponentName(activity.packageName, activity.name).flattenToString();
            if (found.put(id, item) != null) continue;
            String label = activity.packageName;
            try {
                CharSequence name = item.loadLabel(packages);
                if (name != null && name.length() > 0) label = name.toString().trim();
            } catch (RuntimeException changed) {
                // A package can be replaced between enumeration and label loading.
            }
            Map<String, String> row = new HashMap<>();
            row.put("id", id);
            row.put("name", label);
            row.put("packageName", activity.packageName);
            result.add(row);
        }
        Collator collator = Collator.getInstance();
        Collections.sort(result, (a, b) -> collator.compare(a.get("name"), b.get("name")));
        current = found;
        return result;
    }

    ComponentName launchable(String id) {
        return current.containsKey(id) ? ComponentName.unflattenFromString(id) : null;
    }

    byte[] icon(String id) {
        ResolveInfo info = current.get(id);
        if (info == null || Thread.currentThread().isInterrupted()) return null;
        byte[] previous = cache.get(id);
        if (previous != null) return previous;
        int edge = Math.min(192, Math.max(64, Math.round(context.getResources().getDisplayMetrics().density * 60)));
        Bitmap bitmap = Bitmap.createBitmap(edge, edge, Bitmap.Config.ARGB_8888);
        try {
            Drawable d = info.loadIcon(packages);
            if (d == null || Thread.currentThread().isInterrupted() || current.get(id) != info) return null;
            d = d.mutate();
            int w = d.getIntrinsicWidth(), h = d.getIntrinsicHeight();
            int dx = w > 0 && h > w ? (edge - edge * w / h) / 2 : 0;
            int dy = h > 0 && w > h ? (edge - edge * h / w) / 2 : 0;
            d.setBounds(dx, dy, edge - dx, edge - dy);
            d.draw(new Canvas(bitmap));
            // Activity teardown and package changes can arrive during drawing.
            // Skip the PNG encoder for a result that is no longer usable.
            if (Thread.currentThread().isInterrupted() || current.get(id) != info) return null;
            ByteArrayOutputStream stream = new ByteArrayOutputStream();
            if (!bitmap.compress(Bitmap.CompressFormat.PNG, 100, stream)) return null;
            byte[] png = stream.toByteArray();
            synchronized (this) {
                if (Thread.currentThread().isInterrupted() || current.get(id) != info) return null;
                cache.put(id, png);
            }
            return png;
        } catch (RuntimeException changed) {
            return null;
        } finally {
            bitmap.recycle();
        }
    }
}
