package com.jimi.liquidglass;

import android.app.Activity;

/** Binary bridge for a stale direct-stream request. Only the Animeko app entry can play in this host. */
final class AnimePlayerActivity {
    private AnimePlayerActivity() {}

    public static boolean open(Activity activity, String url, String title, String referer) {
        return false;
    }
}
