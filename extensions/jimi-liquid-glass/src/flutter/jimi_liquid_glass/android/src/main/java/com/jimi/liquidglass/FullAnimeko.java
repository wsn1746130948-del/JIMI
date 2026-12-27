package com.jimi.liquidglass;

import android.app.Activity;
import android.content.ActivityNotFoundException;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.pm.ActivityInfo;
import android.content.pm.PackageManager;
import android.content.pm.ResolveInfo;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import java.util.HashMap;
import java.util.Map;

/** Only Animeko's Android package or JIMI's own private alias may receive a catalog link. */
final class FullAnimeko {
    static final String OFFICIAL_PACKAGE = "me.him188.ani";
    static final String ENTRY = "com.jimi.oxygen.animeko.FullAnimekoActivity";

    private static boolean usable(Activity host) {
        return host != null && !host.isFinishing() && !host.isDestroyed() && Build.VERSION.SDK_INT >= 27;
    }

    private static boolean hasEmbeddedEntry(Activity host) {
        String pkg = host.getPackageName();
        try {
            ActivityInfo entry = host.getPackageManager().getActivityInfo(new ComponentName(pkg, ENTRY), 0);
            return !entry.exported && entry.enabled && entry.applicationInfo.enabled
                    && pkg.equals(entry.packageName) && entry.applicationInfo.uid == host.getApplicationInfo().uid
                    && entry.targetActivity != null;
        } catch (PackageManager.NameNotFoundException | SecurityException ignored) {
            return false;
        }
    }

    private static Intent request(long subject, long episode) {
        if (subject == 0) return new Intent(Intent.ACTION_MAIN);
        Uri.Builder link = new Uri.Builder().scheme("ani");
        if (episode > 0) {
            link.authority("episodes").appendPath(Long.toString(episode));
        } else {
            link.authority("subjects").appendPath(Long.toString(subject)).appendQueryParameter("ep", "1");
        }
        return new Intent(Intent.ACTION_VIEW, link.build());
    }

    private static Intent officialEntry(Activity host, long id, long episode) {
        Intent intent = request(id, episode).setPackage(OFFICIAL_PACKAGE);
        if (id == 0) intent.addCategory(Intent.CATEGORY_LAUNCHER);
        try {
            ResolveInfo match = host.getPackageManager().resolveActivity(intent,
                    id == 0 ? 0 : PackageManager.MATCH_DEFAULT_ONLY);
            ActivityInfo entry = match == null ? null : match.activityInfo;
            if (entry != null && OFFICIAL_PACKAGE.equals(entry.packageName) && entry.exported
                    && entry.enabled && entry.applicationInfo.enabled) {
                return intent.setClassName(OFFICIAL_PACKAGE, entry.name);
            }
        } catch (SecurityException ignored) {
            // Package visibility or a device policy can change between queries.
        }
        return null;
    }

    static boolean available(Activity host) {
        return usable(host) && (hasEmbeddedEntry(host) || officialEntry(host, 0, 0) != null);
    }

    private static boolean start(Activity host, Intent intent) {
        try {
            host.startActivity(intent);
            return true;
        } catch (ActivityNotFoundException | SecurityException ignored) {
            return false;
        }
    }

    static boolean open(Activity host, Object id, Object episode, String shareScope) {
        // StandardMessageCodec can carry an integer as either Integer or Long.
        if (!usable(host) || !(id instanceof Integer || id instanceof Long)) return false;
        long subjectId = ((Number) id).longValue();
        if (subjectId < 0 || subjectId > Integer.MAX_VALUE) return false;
        if (episode != null && !(episode instanceof Integer || episode instanceof Long)) return false;
        long episodeId = episode == null ? 0 : ((Number) episode).longValue();
        if (episodeId < 0 || episodeId > Integer.MAX_VALUE || (episodeId > 0 && subjectId == 0)) return false;
        if (hasEmbeddedEntry(host)) {
            Intent local = request(subjectId, episodeId).setComponent(new ComponentName(host.getPackageName(), ENTRY));
            if (episodeId > 0) local.putExtra("jimi.anime.subject", (int) subjectId);
            if (shareScope != null && shareScope.matches("[0-9a-f]{64}"))
                local.putExtra("jimi.share.scope", shareScope);
            if (start(host, local)) return true;
        }
        Intent official = officialEntry(host, subjectId, episodeId);
        return official != null && start(host, official);
    }

    private static Bundle call(Context context, String authority, String method, String argument, Bundle extras) {
        if (context == null) return null;
        Uri uri = new Uri.Builder().scheme("content").authority(context.getPackageName() + authority).build();
        try {
            return context.getContentResolver().call(uri, method, argument, extras);
        } catch (IllegalArgumentException | SecurityException unavailable) {
            return null; // Standard Android shell without the integrated providers.
        }
    }

    static String search(Context context, String query) {
        if (query == null || query.trim().isEmpty() || query.length() > 100) return null;
        Bundle result = call(context, ".animeko.catalog", "search", query, null);
        return result == null ? null : result.getString("items");
    }

    static String recommend(Context context, String source, Object offset) {
        if (!("recent".equals(source) || "ranked".equals(source))
                || !(offset instanceof Integer || offset instanceof Long)) return null;
        long position = ((Number) offset).longValue();
        if (position < 0 || position >= 1000) return null;
        Bundle options = new Bundle();
        options.putInt("offset", (int) position);
        Bundle result = call(context, ".animeko.catalog", "recommend", source, options);
        return result == null ? null : result.getString("recommendations");
    }

    static String cover(Context context, Object subject, boolean thumbnail, String url) {
        if (!(subject instanceof Integer || subject instanceof Long)) return null;
        long id = ((Number) subject).longValue();
        if (id <= 0 || id > Integer.MAX_VALUE) return null;
        Bundle options = new Bundle();
        options.putBoolean("thumbnail", thumbnail);
        if (url != null && url.length() <= 1024) options.putString("cover_url", url);
        Bundle result = call(context, ".animeko.catalog", "cover", Long.toString(id), options);
        if (result == null) return null;
        String path = result.getString("image_path");
        if (path != null) {
            try {
                java.io.File file = new java.io.File(path).getCanonicalFile();
                String cache = new java.io.File(context.getCacheDir(), "image-cache/download").getCanonicalPath();
                if (file.getPath().startsWith(cache + java.io.File.separator) && file.isFile()) {
                    return "file:" + file.getPath();
                }
            } catch (java.io.IOException ignored) {
                return null;
            }
        }
        byte[] image = result.getByteArray("image");
        return image == null || image.length > 180 * 1024 ? null
                : android.util.Base64.encodeToString(image, android.util.Base64.NO_WRAP);
    }

    static Map<String, Object> takeShare(Activity host, String scope) {
        if (!usable(host) || scope == null || !scope.matches("[0-9a-f]{64}")) return null;
        Bundle row = call(host, ".animeko.share", "take", scope, null);
        if (row == null || row.getInt("subject_id") <= 0) return null;
        Map<String, Object> result = new HashMap<>();
        result.put("subject_id", row.getInt("subject_id"));
        result.put("title", row.getString("title"));
        if (row.getInt("episode_id") > 0) result.put("episode_id", row.getInt("episode_id"));
        return result;
    }

    private FullAnimeko() {}
}
