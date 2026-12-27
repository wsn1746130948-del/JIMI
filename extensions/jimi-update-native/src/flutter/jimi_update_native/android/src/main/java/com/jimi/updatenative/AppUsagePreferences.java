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
import java.util.Locale;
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
    // it reveals neither a book, project nor topic viewed inside that app.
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

    // 这里跳转到使用情况访问设置。下面的 openInstalledSettings 对应应用列表，两种入口
    // 处理不同的系统限制。跳转成功只说明设置页已打开，回到前台还要复查实际授权。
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
        PackageManager packages = context.getPackageManager();
        Map<String, Set<String>> topics = new HashMap<>();
        Set<String> seen = new HashSet<>();
        for (ResolveInfo launcher : packages.queryIntentActivities(query, 0)) {
            if (launcher.activityInfo == null || launcher.activityInfo.applicationInfo == null) continue;
            ApplicationInfo info = launcher.activityInfo.applicationInfo;
            String name = info.packageName;
            if (name == null || name.equals(context.getPackageName()) || !seen.add(name)) continue;
            Set<String> labels = KNOWN_APPS.get(name);
            if (labels != null) {
                topics.put(name, labels);
            } else {
                String category = installedCategory(packages, launcher);
                if (category != null) topics.put(name, Collections.singleton(category));
            }
        }
        return topics;
    }

    private static String installedCategory(PackageManager packages, ResolveInfo launcher) {
        ApplicationInfo info = launcher.activityInfo.applicationInfo;
        if (Build.VERSION.SDK_INT >= 26) {
            switch (info.category) {
                case ApplicationInfo.CATEGORY_GAME: return "games";
                case ApplicationInfo.CATEGORY_SOCIAL:
                case ApplicationInfo.CATEGORY_NEWS:
                case ApplicationInfo.CATEGORY_MAPS:
                    return null;
            }
        }
        // A non-system launcher may declare no Android category at all. Identify
        // specific public activities from its display label, then discard the label.
        // Never turn an arbitrary app name/package or a private topic into model text.
        if ((info.flags & ApplicationInfo.FLAG_SYSTEM) == 0) {
            try {
                String topic = publicActivity(info.loadLabel(packages), info.packageName);
                if (topic != null) return topic;
                if (launcher.labelRes != 0 || launcher.nonLocalizedLabel != null ||
                        launcher.activityInfo.labelRes != 0 || launcher.activityInfo.nonLocalizedLabel != null) {
                    topic = publicActivity(launcher.loadLabel(packages), info.packageName);
                    if (topic != null) return topic;
                }
            } catch (RuntimeException inaccessible) {
                // A disappearing app or unreadable localized resource affects only this row.
            }
        }
        if (Build.VERSION.SDK_INT >= 26) {
            if (info.category == ApplicationInfo.CATEGORY_AUDIO) return "music";
            if (info.category == ApplicationInfo.CATEGORY_VIDEO) return "video";
        }
        return null;
    }

    private static String publicActivity(CharSequence label, String packageName) {
        if (label == null || label.length() > 128 || packageName.contentEquals(label)) return null;
        String title = label.toString().toLowerCase(Locale.ROOT);
        for (String[] activity : ACTIVITY_LABELS) {
            for (int i = 1; i < activity.length; i++) {
                if (title.contains(activity[i])) return activity[0];
            }
        }
        return null;
    }

    // Only literal activity IDs cross the Android bridge. Specific editing, reading
    // and learning tools can be recognized without keeping a growing inventory of IDs.
    private static final String[][] ACTIVITY_LABELS = {
        {"app_photo_editing", "照片编辑", "图片编辑", "修图", "snapseed", "lightroom", "photo editor"},
        {"app_video_editing", "视频剪辑", "视频编辑", "剪映", "video editor"},
        {"app_digital_drawing", "数字绘画", "绘画板", "板绘", "指绘", "像素画", "krita", "sketchbook"},
        {"app_music_creation", "编曲", "作曲", "midi sequencer"},
        {"app_instrument_practice", "乐器调音", "吉他调音", "节拍器", "吉他谱", "钢琴谱", "metronome"},
        {"app_podcasts", "播客", "podcast"},
        {"app_ebook_reading", "电子书", "微信读书", "掌阅", "小说阅读", "ebook reader"},
        {"study_languages", "背单词", "百词斩", "英语词典", "英语听力", "外语学习", "欧路词典", "language learning"},
        {"tech_programming", "编程学习", "代码编辑", "python ide", "code editor"},
        {"app_office_documents", "文档编辑", "腾讯文档", "石墨文档", "金山文档", "电子表格", "wps office",
                "microsoft word", "google docs", "libreoffice"},
        {"app_stargazing", "观星", "天文星图", "stellarium", "star walk"},
        {"food_home", "家常菜", "菜谱", "下厨房", "recipe book"},
        {"food_baking", "烘焙", "面包配方"},
        {"sports_football", "足球比分", "足球直播", "足球战术"},
        {"sports_basketball", "篮球比分", "篮球直播", "篮球战术"},
        {"travel_hiking", "徒步路线", "徒步地图", "hiking trail"}
    };

    static Map<String, Object> read(Context context, long consentSince) {
        return read(context, consentSince, false);
    }

    static Map<String, Object> read(Context context, long consentSince, boolean recentOnly) {
        final long now = System.currentTimeMillis();
        if (consentSince <= 0) return Collections.singletonMap("available", false);
        // On returning to JIMI, skip the seven-day rollup. Read enough history to
        // find the start of a valid foreground session that has just ended.
        // 授权时刻是读取下限，即使系统保留更早的记录也不回溯。recentOnly 仍需多读一个
        // 有效会话的最大时长，以便把刚结束的活动与此前的开始事件配对。
        final long start = Math.max(consentSince, now - (recentOnly
                ? TimeUnit.HOURS.toMillis(6) + RECENT_MS : LOOKBACK_MS));
        try {
            Map<String, Object> access = usageReadFailure(context);
            if (access != null) return access;
            if (start >= now) return Collections.emptyMap();
            Map<String, Set<String>> visible = launcherTopics(context);
            if (visible.isEmpty()) return checkedUsageResult(context, Collections.emptyMap());
            UsageStatsManager manager = context.getSystemService(UsageStatsManager.class);
            Map<String, Object> result = new HashMap<>();
            boolean dailyRead = false;
            if (!recentOnly) {
                try {
                    List<UsageStats> stats = manager.queryUsageStats(UsageStatsManager.INTERVAL_DAILY, start, now);
                    if (stats != null) {
                        result.putAll(summarize(stats, visible, start, now));
                        dailyRead = true;
                    }
                } catch (RuntimeException unavailableDailyStats) {
                    // Individual foreground events may still be available on this device.
                }
            }
            ForegroundPeriods periods = new ForegroundPeriods(visible, start, now, TimeZone.getDefault());
            boolean eventsRead = false;
            boolean eventsUnsupported = false;
            // Read bounded windows on the bridge worker. Android can retain fewer than seven days.
            try {
                for (long window = start; window < now; window += DAY_MS) {
                    UsageEvents batch = manager.queryEvents(window, Math.min(window + DAY_MS, now));
                    // 中间缺少整段事件时，无法判断上一个应用何时离开前台。丢弃未闭合的起点，
                    // 避免把缺失的整段时间错误计入某个主题。
                    if (batch == null) {
                        periods.forgetActivity();
                        continue;
                    }
                    UsageEvents.Event event = new UsageEvents.Event();
                    while (batch.getNextEvent(event)) {
                        periods.accept(event.getEventType(), event.getPackageName(), event.getClassName(), event.getTimeStamp());
                    }
                    eventsRead = true;
                }
            } catch (UnsupportedOperationException unsupported) {
                eventsUnsupported = true;
            } catch (RuntimeException unavailableEvents) {
                // Already completed windows can still contribute when a later window fails.
            }
            if (eventsRead) {
                if (!recentOnly) result.putAll(periods.scores());
                if (!periods.recent.isEmpty()) result.put("recent", periods.recent);
            }
            // A permanently unsupported event stream has no recent activity to return.
            // A temporary failure with neither source readable must not clear the last snapshot.
            return checkedUsageResult(context, dailyRead || eventsRead || (recentOnly && eventsUnsupported)
                    ? result : Collections.singletonMap("available", false));
        } catch (RuntimeException inaccessible) {
            return Collections.singletonMap("available", false);
        }
    }

    // 读取多个时间窗口期间用户可能撤销系统权限。返回前复查两项权限，区分明确拒绝、
    // 暂时读取失败和有效的空结果，交给上层决定是否继续使用上一份摘要。
    private static Map<String, Object> checkedUsageResult(Context context, Map<String, Object> scores) {
        Map<String, Object> failure = usageReadFailure(context);
        return failure == null ? scores : failure;
    }

    private static Map<String, Object> usageReadFailure(Context context) {
        String usage = status(context);
        String apps = InstalledAppAccess.status(context);
        if ("granted".equals(usage) && ("granted".equals(apps) || "not_required".equals(apps))) return null;
        if ("denied".equals(usage) || "denied".equals(apps) || "blocked".equals(apps)) {
            Map<String, Object> denied = new HashMap<>();
            denied.put("available", false);
            denied.put("status", "denied");
            return denied;
        }
        return Collections.singletonMap("available", false);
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
                // 同一应用内部跳转时，新页面可能先恢复，上一页的暂停事件稍后才到。
                // 两边都有组件名时需匹配具体页面，避免提前截断正在使用的前台时段。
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
