package dev.wired.ultra;

import android.app.Activity;
import android.content.ComponentName;
import android.content.Intent;
import android.content.pm.ActivityInfo;
import android.content.pm.PackageManager;
import android.os.Build;

import com.jimi.liquidglass.AnimePlayerActivity;

import org.json.JSONException;
import org.json.JSONObject;

import java.net.URI;

/** Only the private, authenticated client reply can supply a stream or sharing scope. */
final class RigMedia {
    private static final String LIBRARY = "com.jimi.oxygen.animeko.FullAnimekoActivity";
    private final String scope, url, title;

    private RigMedia(String scope, String url, String title) {
        this.scope = scope;
        this.url = url;
        this.title = title;
    }

    static RigMedia from(String action, JSONObject reply) throws JSONException {
        if ("anime".equals(action)) {
            String share = reply.optString("shareScope", "");
            return new RigMedia(share.matches("[0-9a-f]{64}") ? share : "", null, null);
        }
        if (!"playVideo".equals(action)) return null;
        String url = reply.getString("mediaUrl");
        URI uri = URI.create(url);
        if (url.length() > 2048 || !"https".equals(uri.getScheme()) || uri.getHost() == null
                || uri.getUserInfo() != null || uri.getRawQuery() != null || uri.getRawFragment() != null
                || !uri.getRawPath().matches("/api/oxygen/media/[1-9][0-9]{0,18}")) {
            throw new JSONException("Invalid media path");
        }
        return new RigMedia(null, url, reply.optString("mediaTitle", ""));
    }

    boolean open(Activity activity) {
        if (!activity.hasWindowFocus() || activity.isFinishing() || activity.isDestroyed()) return false;
        try {
            if (url != null) return AnimePlayerActivity.open(activity, url, title, "");
            if (Build.VERSION.SDK_INT < 27) return false;
            String pkg = activity.getPackageName();
            ComponentName entry = new ComponentName(pkg, LIBRARY);
            PackageManager manager = activity.getPackageManager();
            ActivityInfo alias = manager.getActivityInfo(entry, 0);
            if (!local(activity, alias) || alias.targetActivity == null) return false;
            if (!local(activity, manager.getActivityInfo(new ComponentName(pkg, alias.targetActivity), 0))) {
                return false;
            }
            // Start from the visible launcher. Do not bring the JIMI task to
            // the front or create an intermediate shortcut page.
            Intent intent = new Intent(Intent.ACTION_MAIN).setComponent(entry);
            if (!scope.isEmpty()) intent.putExtra("jimi.share.scope", scope);
            activity.startActivity(intent);
            return true;
        } catch (PackageManager.NameNotFoundException | RuntimeException unavailable) {
            return false;
        }
    }

    private static boolean local(Activity activity, ActivityInfo info) {
        return !info.exported && info.enabled && info.applicationInfo.enabled
                && info.applicationInfo.uid == activity.getApplicationInfo().uid
                && activity.getPackageName().equals(info.packageName);
    }
}
