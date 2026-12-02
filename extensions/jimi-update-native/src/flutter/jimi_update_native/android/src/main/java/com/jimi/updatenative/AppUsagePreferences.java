package com.jimi.updatenative;

import android.app.Activity;
import android.app.AppOpsManager;
import android.app.usage.UsageEvents;
import android.app.usage.UsageStats;
import android.app.usage.UsageStatsManager;
import android.content.ActivityNotFoundException;
import android.content.Context;
import android.content.Intent;
import android.content.pm.ApplicationInfo;
import android.content.pm.PackageManager;
import android.content.pm.ResolveInfo;
import android.net.Uri;
import android.os.Build;
import android.provider.Settings;

import java.util.Collections;
import java.util.Calendar;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.TimeZone;
import java.util.concurrent.TimeUnit;

/** Classifies visible launchers into local topic scores and recent public topic IDs. */
final class AppUsagePreferences {
    private static final long DAY_MS = TimeUnit.DAYS.toMillis(1);
    private static final long ACTIVE_DAY_MS = TimeUnit.MINUTES.toMillis(5);
    private static final long LOOKBACK_MS = 7 * DAY_MS;
    private static final long RECENT_MS = TimeUnit.MINUTES.toMillis(30);

    // Exact publisher application IDs. A reader, editor or IDE says what the app is for;
    // it reveals neither a book, project nor topic viewed inside that app. Unrecognised
    // image, productivity and social apps have no sufficiently specific purpose here.
    private static final Map<String, Set<String>> KNOWN_APPS = new HashMap<>();
    static {
        register(new String[]{"games", "game_genshin", "game_open_world", "game_rpg"}, "com.miHoYo.Yuanshen", "com.miHoYo.GenshinImpact");
        register(new String[]{"games", "game_honor_of_kings", "game_moba"}, "com.tencent.tmgp.sgame");
        register(new String[]{"games", "game_star_rail", "game_turn_based", "game_rpg"}, "com.miHoYo.hkrpg", "com.HoYoverse.hkrpgoversea");
        register(new String[]{"games", "game_minecraft", "game_sandbox"}, "com.mojang.minecraftpe", "com.netease.x19");
        register(new String[]{"games", "game_arknights", "game_strategy"}, "com.hypergryph.arknights", "com.YoStarEN.Arknights");
        register(new String[]{"games", "game_peacekeeper", "game_shooter"}, "com.tencent.tmgp.pubgmhd");
        register(new String[]{"games", "game_stardew", "game_simulation"}, "com.chucklefish.stardewvalley");
        register(new String[]{"app_ebook_reading", "app_weread"}, "com.tencent.weread");
        register(new String[]{"app_digital_drawing", "app_ibispaint"}, "jp.ne.ibis.ibispaintx.app");
        register(new String[]{"app_music_creation", "app_bandlab"}, "com.bandlab.bandlab");
        register(new String[]{"app_video_editing", "app_capcut"}, "com.lemon.lvoverseas");
        register(new String[]{"tech_programming", "app_pydroid"}, "ru.iiec.pydroid3");
        register(new String[]{"study_languages", "app_duolingo"}, "com.duolingo");
        register(new String[]{"music_classical", "app_apple_classical"}, "com.apple.android.music.classical");
        register(new String[]{"food_home", "app_xiachufang"}, "com.xiachufang");
        register(new String[]{"video", "app_bilibili"}, "tv.danmaku.bili");
        register(new String[]{"video", "app_qq_video"}, "com.tencent.qqlive");
        register(new String[]{"video", "app_iqiyi"}, "com.qiyi.video");
        register(new String[]{"music", "app_qq_music"}, "com.tencent.qqmusic");
        register(new String[]{"music", "app_netease_music"}, "com.netease.cloudmusic");
        register(new String[]{"music", "app_kugou"}, "com.kugou.android");
    }
    private static void register(String[] topics, String... packages) {
        Set<String> labels = new HashSet<>();
        Collections.addAll(labels, topics);
        for (String name : packages) KNOWN_APPS.put(name, Collections.unmodifiableSet(labels));
    }

    @SuppressWarnings("deprecation")
    static String status(Context context) {
        if (context == null || context.getSystemService(UsageStatsManager.class) == null) return "unavailable";
        AppOpsManager operations = context.getSystemService(AppOpsManager.class);
        if (operations == null) return "unavailable";
        try {
            int mode = operations.checkOpNoThrow(AppOpsManager.OPSTR_GET_USAGE_STATS,
                    context.getApplicationInfo().uid, context.getPackageName());
            boolean granted = mode == AppOpsManager.MODE_ALLOWED || (mode == AppOpsManager.MODE_DEFAULT
                    && context.checkSelfPermission(android.Manifest.permission.PACKAGE_USAGE_STATS)
                    == PackageManager.PERMISSION_GRANTED);
            return granted ? "granted" : "denied";
        } catch (RuntimeException inaccessible) {
            return "unavailable";
        }
    }

    static boolean openSettings(Activity host) {
        if (host == null || host.isFinishing() || host.isDestroyed()) return false;
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q
                && launch(host, new Intent(Settings.ACTION_USAGE_ACCESS_SETTINGS, packageUri(host)))) return true;
        return launch(host, new Intent(Settings.ACTION_USAGE_ACCESS_SETTINGS));
    }

    static boolean openInstalledSettings(Activity host) {
        if (host == null || host.isFinishing() || host.isDestroyed()) return false;
        if ("xiaomi".equalsIgnoreCase(Build.MANUFACTURER) || "xiaomi".equalsIgnoreCase(Build.BRAND)
                || "redmi".equalsIgnoreCase(Build.BRAND) || "poco".equalsIgnoreCase(Build.BRAND)) {
            Intent editor = new Intent("miui.intent.action.APP_PERM_EDITOR")
                    .setPackage("com.miui.securitycenter")
                    .addCategory(Intent.CATEGORY_DEFAULT)
                    .putExtra("extra_pkgname", host.getPackageName());
            if (launch(host, editor)) return true;
        }
        if (launch(host, new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, packageUri(host)))) return true;
        return launch(host, new Intent(Settings.ACTION_MANAGE_APPLICATIONS_SETTINGS));
    }

    private static Uri packageUri(Activity host) {
        return Uri.fromParts("package", host.getPackageName(), null);
    }

    private static boolean launch(Activity host, Intent intent) {
        try {
            host.startActivity(intent);
            return true;
        } catch (ActivityNotFoundException | SecurityException inaccessible) {
            return false;
        }
    }

    /** Query launchers in the current Android profile. This path never touches UsageStatsManager. */
    static Map<String, Double> installed(Context context) {
        if (!InstalledAppAccess.canRead(context)) return null;
        try {
            Map<String, Integer> counts = new HashMap<>();
            for (Set<String> topics : launcherTopics(context).values()) {
                for (String topic : topics) counts.merge(topic, 1, Integer::sum);
            }
            Map<String, Double> scores = new HashMap<>();
            counts.forEach((topic, count) -> scores.put(topic, Math.min(count / 3.0, 1.0)));
            return scores;
        } catch (RuntimeException inaccessible) {
            return null;
        }
    }

    private static Map<String, Set<String>> launcherTopics(Context context) {
        Intent query = new Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER);
        Map<String, Set<String>> topics = new HashMap<>();
        for (ResolveInfo launcher : context.getPackageManager().queryIntentActivities(query, 0)) {
            if (launcher.activityInfo == null || launcher.activityInfo.applicationInfo == null) continue;
            ApplicationInfo info = launcher.activityInfo.applicationInfo;
            String name = info.packageName;
            if (name == null || name.equals(context.getPackageName()) || topics.containsKey(name)) continue;
            Set<String> labels = KNOWN_APPS.get(name);
            if (labels != null) {
                topics.put(name, labels);
            } else {
                String category = installedCategory(info);
                if (category != null) topics.put(name, Collections.singleton(category));
            }
        }
        return topics;
    }

    private static String installedCategory(ApplicationInfo info) {
        if (Build.VERSION.SDK_INT >= 26) {
            switch (info.category) {
                case ApplicationInfo.CATEGORY_GAME: return "games";
                case ApplicationInfo.CATEGORY_AUDIO: return "music";
                case ApplicationInfo.CATEGORY_VIDEO: return "video";
            }
        }
        return null;
    }

    static Map<String, Object> read(Context context, long consentSince) {
        return read(context, consentSince, false);
    }

    static Map<String, Object> read(Context context, long consentSince, boolean recentOnly) {
        final long now = System.currentTimeMillis();
        if (consentSince <= 0 || consentSince >= now || !"granted".equals(status(context))
                || !InstalledAppAccess.canRead(context)) {
            return Collections.emptyMap();
        }
        // On returning to JIMI, skip the seven-day rollup. Read enough history to
        // find the start of a valid foreground session that has just ended.
        final long start = Math.max(consentSince, now - (recentOnly
                ? TimeUnit.HOURS.toMillis(6) + RECENT_MS : LOOKBACK_MS));
        try {
            Map<String, Set<String>> visible = launcherTopics(context);
            if (visible.isEmpty()) return Collections.emptyMap();
            UsageStatsManager manager = context.getSystemService(UsageStatsManager.class);
            Map<String, Object> result = new HashMap<>();
            if (!recentOnly) {
                try {
                    List<UsageStats> stats = manager.queryUsageStats(UsageStatsManager.INTERVAL_DAILY, start, now);
                    result.putAll(summarize(stats, visible, start, now));
                } catch (RuntimeException unavailableDailyStats) {
                    // Individual foreground events may still be available on this device.
                }
            }
            ForegroundPeriods periods = new ForegroundPeriods(visible, start, now, TimeZone.getDefault());
            // Read bounded windows on the bridge worker. Android can retain fewer than seven days.
            try {
                for (long window = start; window < now; window += DAY_MS) {
                    UsageEvents batch = manager.queryEvents(window, Math.min(window + DAY_MS, now));
                    if (batch == null) {
                        periods.forgetActivity();
                        continue;
                    }
                    UsageEvents.Event event = new UsageEvents.Event();
                    while (batch.getNextEvent(event)) {
                        periods.accept(event.getEventType(), event.getPackageName(), event.getClassName(), event.getTimeStamp());
                    }
                }
                if (!recentOnly) result.putAll(periods.scores());
                if (!periods.recent.isEmpty()) result.put("recent", periods.recent);
            } catch (RuntimeException unavailableEvents) {
                // Some hosts expose daily stats but no events. Daily totals cannot establish an hour.
            }
            return InstalledAppAccess.canRead(context) && "granted".equals(status(context))
                    ? result : Collections.emptyMap();
        } catch (RuntimeException inaccessible) {
            return Collections.emptyMap();
        }
    }

    static Map<String, Double> summarize(List<UsageStats> stats, Map<String, Set<String>> visible,
            long start, long now) {
        if (stats == null) return Collections.emptyMap();
        Map<String, Map<Long, Long>> daily = new HashMap<>();
        Calendar calendar = Calendar.getInstance();
        for (UsageStats row : stats) {
            Set<String> topics = visible.get(row.getPackageName());
            long first = row.getFirstTimeStamp();
            long lastUsed = row.getLastTimeUsed();
            // A system daily bucket may overlap the requested range. Avoid imported
            // pre-consent activity by discarding the overlapping first bucket whole.
            if (topics == null || first < start || lastUsed < first || lastUsed > now) continue;
            long foreground = Math.min(DAY_MS, row.getTotalTimeInForeground());
            if (foreground <= 0) continue;
            calendar.setTimeInMillis(first);
            long day = localDay(calendar);
            for (String topic : topics) {
                daily.computeIfAbsent(topic, key -> new HashMap<>())
                    .merge(day, foreground, (a, b) -> Math.min(DAY_MS, a + b));
            }
        }
        return scoreDays(daily);
    }

    private static long localDay(Calendar calendar) {
        return calendar.get(Calendar.YEAR) * 400L + calendar.get(Calendar.DAY_OF_YEAR);
    }

    private static Map<String, Double> scoreDays(Map<String, Map<Long, Long>> daily) {
        Map<String, Double> scores = new HashMap<>();
        daily.forEach((category, days) -> {
            long active = days.values().stream().filter(duration -> duration >= ACTIVE_DAY_MS).count();
            if (active >= 2) {
                long sustained = days.values().stream().filter(duration -> duration >= TimeUnit.MINUTES.toMillis(30)).count();
                scores.put(category, Math.min(1.0, active / 5.0 + sustained / 20.0));
            }
        });
        return scores;
    }

    /** Brief or unfinished activity and a single unusual day do not establish a routine. */
    static final class ForegroundPeriods {
        private static final String[] SLOTS = {"night", "morning", "afternoon", "evening"};
        private final Map<String, Set<String>> visible;
        private final Map<String, Map<Long, Long>> totals = new HashMap<>();
        final Map<String, Long> recent = new HashMap<>();
        private final Calendar calendar;
        private final long start, end;
        private String active, activity;
        // Android may resume before it reports that the keyguard has gone away.
        // Remember the resumed component, but measure only its visible, unlocked intervals.
        private long began = -1, last;
        private boolean screenOff, locked;

        ForegroundPeriods(Map<String, Set<String>> visible, long start, long end, TimeZone zone) {
            this.visible = visible;
            this.start = start;
            this.end = end;
            calendar = Calendar.getInstance(zone);
        }

        void forgetActivity() {
            active = activity = null;
            began = -1;
        }

        void accept(int type, String name, String component, long at) {
            if (at < start || at > end || at < last) return;
            last = at;
            switch (type) {
                case UsageEvents.Event.SCREEN_NON_INTERACTIVE:
                    finishVisibleInterval(at);
                    screenOff = true;
                    break;
                case UsageEvents.Event.SCREEN_INTERACTIVE:
                    screenOff = false;
                    beginIfVisible(at);
                    break;
                case UsageEvents.Event.KEYGUARD_SHOWN:
                    finishVisibleInterval(at);
                    locked = true;
                    break;
                case UsageEvents.Event.KEYGUARD_HIDDEN:
                    locked = false;
                    beginIfVisible(at);
                    break;
                case UsageEvents.Event.DEVICE_SHUTDOWN:
                case UsageEvents.Event.DEVICE_STARTUP:
                    // Shutdown timestamp may be the last flush, not the moment activity ended.
                    forgetActivity();
                    screenOff = locked = false;
                    break;
                case UsageEvents.Event.ACTIVITY_RESUMED:  // Same value as pre-29 MOVE_TO_FOREGROUND.
                    if (name == null || !name.equals(active)) {
                        finishVisibleInterval(at);
                        forgetActivity();
                        if (name == null || !visible.containsKey(name)) return;
                        active = name;
                    }
                    activity = component;
                    beginIfVisible(at);
                    break;
                case UsageEvents.Event.ACTIVITY_PAUSED:
                case UsageEvents.Event.ACTIVITY_STOPPED:
                    if (active != null && active.equals(name) &&
                            (activity == null || component == null || activity.equals(component))) {
                        finishVisibleInterval(at);
                        forgetActivity();
                    }
                    break;
                default:
                    break;
            }
        }

        private void beginIfVisible(long at) {
            if (active != null && began < 0 && !locked && !screenOff) began = at;
        }

        private void finishVisibleInterval(long at) {
            if (began < 0) return;
            Set<String> topics = visible.get(active);
            long from = began;
            began = -1;
            long duration = at - from;
            if (duration < TimeUnit.MINUTES.toMillis(1) || duration > TimeUnit.HOURS.toMillis(6)) return;
            if (at >= end - RECENT_MS) {
                // Keep only the most recent attention per approved topic. No application IDs,
                // event trail, or sub-minute times are exposed to the recommendation engine.
                long minute = at - at % TimeUnit.MINUTES.toMillis(1);
                if (minute >= start) for (String topic : topics) recent.put(topic, minute);
            }
            for (long cursor = from; cursor < at;) {
                calendar.setTimeInMillis(cursor);
                int slot = calendar.get(Calendar.HOUR_OF_DAY) / 6;
                long day = localDay(calendar);
                if (slot == 3) calendar.add(Calendar.DAY_OF_YEAR, 1);
                calendar.set(Calendar.HOUR_OF_DAY, ((slot + 1) * 6) % 24);
                calendar.set(Calendar.MINUTE, 0);
                calendar.set(Calendar.SECOND, 0);
                calendar.set(Calendar.MILLISECOND, 0);
                long boundary = Math.min(at, calendar.getTimeInMillis());
                if (boundary <= cursor) return;
                for (String topic : topics) {
                    String key = "slot:" + SLOTS[slot] + ":" + topic;
                    totals.computeIfAbsent(key, unused -> new HashMap<>())
                            .merge(day, boundary - cursor, Long::sum);
                }
                cursor = boundary;
            }
        }

        Map<String, Double> scores() {
            return scoreDays(totals);
        }
    }

    private AppUsagePreferences() {}
}
