package com.jimi.updatenative;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertNull;
import static org.junit.Assert.assertTrue;

import android.app.Activity;
import android.app.AppOpsManager;
import android.app.usage.UsageEvents;
import android.app.usage.UsageEvents.Event;
import android.app.usage.UsageStats;
import android.app.usage.UsageStatsManager;
import android.content.Context;
import android.content.ActivityNotFoundException;
import android.content.Intent;
import android.content.pm.ActivityInfo;
import android.content.pm.ApplicationInfo;
import android.content.pm.PackageInfo;
import android.content.pm.PackageManager;
import android.content.pm.PermissionInfo;
import android.content.pm.ResolveInfo;
import android.provider.Settings;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.TimeZone;
import java.time.LocalDate;
import java.time.ZoneId;
import java.util.concurrent.TimeUnit;
import org.junit.Test;
import org.junit.runner.RunWith;
import org.robolectric.Robolectric;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.RuntimeEnvironment;
import org.robolectric.Shadows;
import org.robolectric.annotation.Config;
import org.robolectric.annotation.Implementation;
import org.robolectric.annotation.Implements;
import org.robolectric.shadows.ShadowUsageStatsManager.UsageStatsBuilder;
import io.flutter.plugin.common.MethodChannel;

@RunWith(RobolectricTestRunner.class)
@Config(sdk = 34)
public class AppUsagePreferencesTest {
    private static final long DAY = TimeUnit.DAYS.toMillis(1);
    private static final long START = 20_000 * DAY + DAY / 2;

    private void addSystemListPermission(Activity host) {
        var packages = Shadows.shadowOf(host.getPackageManager());
        PackageInfo owner = new PackageInfo();
        owner.packageName = "system.permission.controller";
        owner.applicationInfo = new ApplicationInfo();
        owner.applicationInfo.packageName = owner.packageName;
        owner.applicationInfo.flags = ApplicationInfo.FLAG_SYSTEM;
        packages.installPackage(owner);
        PermissionInfo permission = new PermissionInfo();
        permission.name = InstalledAppAccess.PERMISSION;
        permission.packageName = owner.packageName;
        permission.protectionLevel = PermissionInfo.PROTECTION_DANGEROUS;
        packages.addPermissionInfo(permission);
        Shadows.shadowOf(RuntimeEnvironment.getApplication()).denyPermissions(InstalledAppAccess.PERMISSION);
    }

    private static final class Answer implements MethodChannel.Result {
        Object value;
        @Override public void success(Object result) { value = result; }
        @Override public void error(String code, String message, Object details) { throw new AssertionError(code); }
        @Override public void notImplemented() { throw new AssertionError(); }
    }

    @Test public void stockAndroidUsesLauncherVisibilityWithoutInventingARuntimePrompt() {
        Activity host = Robolectric.setupActivity(Activity.class);
        Answer answer = new Answer();
        new InstalledAppAccess().request(host, answer);
        assertEquals(Map.of("status", "not_required"), answer.value);
        assertNull(Shadows.shadowOf(host).getLastRequestedPermission());
    }

    @Test public void oemPromptWaitsForGrantAndChecksActualPermissionBeforeReading() {
        Activity host = Robolectric.setupActivity(Activity.class);
        addSystemListPermission(host);
        assertEquals("denied", InstalledAppAccess.status(host));
        assertNull(AppUsagePreferences.installed(host));
        InstalledAppAccess access = new InstalledAppAccess();
        Answer answer = new Answer();
        access.request(host, answer);
        var request = Shadows.shadowOf(host).getLastRequestedPermission();
        assertEquals(List.of(InstalledAppAccess.PERMISSION), List.of(request.requestedPermissions));
        assertNull(answer.value);
        Shadows.shadowOf(RuntimeEnvironment.getApplication()).grantPermissions(InstalledAppAccess.PERMISSION);
        assertTrue(access.onRequestPermissionsResult(request.requestCode, request.requestedPermissions,
                new int[]{PackageManager.PERMISSION_GRANTED}));
        assertEquals(Map.of("status", "granted"), answer.value);
        assertTrue(InstalledAppAccess.canRead(host));
    }

    @Test public void interruptedOrPermanentlyDeniedPromptsNeverReportSuccess() {
        Activity host = Robolectric.setupActivity(Activity.class);
        addSystemListPermission(host);
        InstalledAppAccess access = new InstalledAppAccess();
        Answer interrupted = new Answer();
        access.request(host, interrupted);
        var old = Shadows.shadowOf(host).getLastRequestedPermission();
        access.detach();
        assertEquals(Map.of("status", "unavailable"), interrupted.value);
        Answer denied = new Answer();
        access.request(host, denied);
        var current = Shadows.shadowOf(host).getLastRequestedPermission();
        assertFalse(access.onRequestPermissionsResult(old.requestCode, old.requestedPermissions, new int[0]));
        assertNull(denied.value);
        access.onRequestPermissionsResult(current.requestCode, current.requestedPermissions,
                new int[]{PackageManager.PERMISSION_DENIED});
        assertEquals(Map.of("status", "blocked"), denied.value);
        assertNull(AppUsagePreferences.installed(host));
        Activity reopened = Robolectric.setupActivity(Activity.class);
        assertEquals("blocked", InstalledAppAccess.status(reopened.getApplicationContext()));
        Answer retry = new Answer();
        new InstalledAppAccess().request(reopened, retry);
        assertEquals(Map.of("status", "blocked"), retry.value);
        assertNull(Shadows.shadowOf(reopened).getLastRequestedPermission());
        Shadows.shadowOf(RuntimeEnvironment.getApplication()).grantPermissions(InstalledAppAccess.PERMISSION);
        assertEquals("granted", InstalledAppAccess.status(reopened));
        Shadows.shadowOf(RuntimeEnvironment.getApplication()).denyPermissions(InstalledAppAccess.PERMISSION);
        assertEquals("denied", InstalledAppAccess.status(reopened));
    }

    public static final class SettingsHost extends Activity {
        final List<Intent> attempts = new ArrayList<>();
        int missingHandlers;
        @Override public void startActivity(Intent intent) {
            attempts.add(intent);
            if (attempts.size() <= missingHandlers) throw new ActivityNotFoundException();
        }
    }

    @Test public void usageSettingsTargetsJimiThenFallsBackToUsageList() {
        SettingsHost host = Robolectric.setupActivity(SettingsHost.class);
        host.missingHandlers = 1;
        assertTrue(AppUsagePreferences.openSettings(host));
        assertEquals(2, host.attempts.size());
        assertEquals(Settings.ACTION_USAGE_ACCESS_SETTINGS, host.attempts.get(0).getAction());
        assertEquals("package:" + host.getPackageName(), host.attempts.get(0).getDataString());
        assertEquals(Settings.ACTION_USAGE_ACCESS_SETTINGS, host.attempts.get(1).getAction());
        assertNull(host.attempts.get(1).getData());
        host.attempts.clear();
        host.missingHandlers = 2;
        assertFalse(AppUsagePreferences.openSettings(host));
        host.missingHandlers = 0;
        host.attempts.clear();
        assertTrue(AppUsagePreferences.openInstalledSettings(host));
        assertEquals(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, host.attempts.get(0).getAction());
        assertEquals("package:" + host.getPackageName(), host.attempts.get(0).getDataString());
    }

    @Test public void appListSettingsFallsBackToAppManagementAndReportsMissingHandlers() {
        SettingsHost host = Robolectric.setupActivity(SettingsHost.class);
        host.missingHandlers = 1;
        assertTrue(AppUsagePreferences.openInstalledSettings(host));
        assertEquals(2, host.attempts.size());
        assertEquals(Settings.ACTION_MANAGE_APPLICATIONS_SETTINGS, host.attempts.get(1).getAction());
        assertNull(host.attempts.get(1).getData());
        host.attempts.clear();
        host.missingHandlers = 2;
        assertFalse(AppUsagePreferences.openInstalledSettings(host));
        assertEquals(2, host.attempts.size());
    }

    @Test public void xiaomiOpensPermissionEditorForJimiAndFallsBackWhenUnavailable() {
        org.robolectric.shadows.ShadowBuild.setManufacturer("Xiaomi");
        SettingsHost host = Robolectric.setupActivity(SettingsHost.class);
        assertTrue(AppUsagePreferences.openInstalledSettings(host));
        Intent editor = host.attempts.get(0);
        assertEquals("miui.intent.action.APP_PERM_EDITOR", editor.getAction());
        assertEquals("com.miui.securitycenter", editor.getPackage());
        assertTrue(editor.hasCategory(Intent.CATEGORY_DEFAULT));
        assertEquals(host.getPackageName(), editor.getStringExtra("extra_pkgname"));
        host.attempts.clear();
        host.missingHandlers = 1;
        assertTrue(AppUsagePreferences.openInstalledSettings(host));
        assertEquals(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, host.attempts.get(1).getAction());
    }

    private static ResolveInfo launcher(String name, int category, String activity) {
        ApplicationInfo app = new ApplicationInfo();
        app.packageName = name;
        app.category = category;
        ResolveInfo row = new ResolveInfo();
        row.activityInfo = new ActivityInfo();
        row.activityInfo.applicationInfo = app;
        row.activityInfo.packageName = name;
        row.activityInfo.name = activity;
        return row;
    }

    @Test
    public void launcherListHasNoUsageGrantDependencyAndCountsUniquePackagesOnly() {
        Context context = RuntimeEnvironment.getApplication();
        Intent intent = new Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER);
        var pm = Shadows.shadowOf(context.getPackageManager());
        for (ResolveInfo row : List.of(
                launcher("test.game", ApplicationInfo.CATEGORY_GAME, "One"),
                launcher("test.game", ApplicationInfo.CATEGORY_GAME, "Two"),
                launcher("com.netease.cloudmusic", ApplicationInfo.CATEGORY_UNDEFINED, "Three"),
                launcher("test.private", ApplicationInfo.CATEGORY_UNDEFINED, "Four"),
                launcher(context.getPackageName(), ApplicationInfo.CATEGORY_AUDIO, "Five"))) {
            pm.addResolveInfoForIntent(intent, row);
        }
        Shadows.shadowOf(context.getSystemService(AppOpsManager.class)).setMode(
                AppOpsManager.OPSTR_GET_USAGE_STATS, context.getApplicationInfo().uid,
                context.getPackageName(), AppOpsManager.MODE_IGNORED);
        assertEquals("denied", AppUsagePreferences.status(context));
        assertEquals(Map.of("games", 1.0 / 3, "music", 1.0 / 3, "app_netease_music", 1.0 / 3),
                AppUsagePreferences.installed(context));
    }

    private static UsageStats usage(String name, int day, long foregroundMinutes) {
        long start = 20_000 * DAY + day * DAY;
        return UsageStatsBuilder.newBuilder().setPackageName(name)
                .setFirstTimeStamp(start).setLastTimeStamp(start + DAY)
                .setLastTimeUsed(start + 15 * TimeUnit.HOURS.toMillis(1))
                .setTotalTimeInForeground(TimeUnit.MINUTES.toMillis(foregroundMinutes)).build();
    }

    @Test public void unknownLaunchersContributeOnlyAllowlistedActivitiesUsingLocalLabels() {
        Context context = RuntimeEnvironment.getApplication();
        Intent query = new Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER);
        var pm = Shadows.shadowOf(context.getPackageManager());
        String[][] cases = {
            {"fixture.reader", "离线电子书阅读器"}, {"fixture.photo", "照片编辑工具"},
            {"fixture.kitchen", "家常菜谱"}, {"fixture.band", "METRONOME"},
            {"fixture.lesson", "英语听力训练"}, {"fixture.walk", "周末徒步路线"},
            {"fixture.charts", "天文星图"}, {"fixture.private", "一段私人文字"},
            {"fixture.podcast", "fixture.podcast"}, {"fixture.office", "WPS Office"}
        };
        for (String[] item : cases) {
            ResolveInfo row = launcher(item[0], ApplicationInfo.CATEGORY_UNDEFINED, "Launcher");
            row.activityInfo.applicationInfo.nonLocalizedLabel = item[1];
            pm.addResolveInfoForIntent(query, row);
        }
        ResolveInfo social = launcher("fixture.social", ApplicationInfo.CATEGORY_SOCIAL, "Feed");
        social.activityInfo.applicationInfo.nonLocalizedLabel = "朋友的照片编辑圈";
        pm.addResolveInfoForIntent(query, social);
        ResolveInfo activityLabel = launcher("fixture.audio", ApplicationInfo.CATEGORY_AUDIO, "Listen");
        activityLabel.activityInfo.nonLocalizedLabel = "播客播放器";
        pm.addResolveInfoForIntent(query, activityLabel);
        double one = 1.0 / 3;
        assertEquals(Map.of("app_ebook_reading", one, "app_photo_editing", one, "food_home", one,
                "app_instrument_practice", one, "study_languages", one, "travel_hiking", one,
                "app_stargazing", one, "app_podcasts", one, "app_office_documents", one),
                AppUsagePreferences.installed(context));
    }

    @Test
    public void countsOnlyRepeatedPermittedForegroundUsageAfterConsent() {
        Map<String, Double> scores = AppUsagePreferences.summarize(List.of(
                usage("allowed.old-music", 0, 40),
                usage("allowed.old-music", 1, 40),
                usage("allowed.game-a", 1, 3), usage("allowed.game-b", 1, 3),
                usage("allowed.game-b", 2, 8),
                usage("allowed.video", 1, 20), usage("allowed.video", 2, 1),
                usage("private.app", 1, 45), usage("private.app", 2, 45),
                usage("allowed.future", 5, 50), usage("allowed.future", 6, 50)
            ), Map.of("allowed.old-music", Set.of("music"), "allowed.game-a", Set.of("games"),
                "allowed.game-b", Set.of("games"), "allowed.video", Set.of("video"),
                "allowed.future", Set.of("music")), START, START + 3 * DAY);
        assertEquals(Map.of("games", .4), scores);
    }

    @Test public void knownGamesYieldTitleAndGenreWithoutExportingPackages() {
        Context context = RuntimeEnvironment.getApplication();
        Intent query = new Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER);
        var packages = Shadows.shadowOf(context.getPackageManager());
        for (String activity : List.of("One", "Two")) packages.addResolveInfoForIntent(query,
                launcher("com.miHoYo.Yuanshen", ApplicationInfo.CATEGORY_GAME, activity));
        Map<String, Double> summary = AppUsagePreferences.installed(context);
        assertEquals(Map.of("games", 1.0 / 3, "game_genshin", 1.0 / 3,
                "game_open_world", 1.0 / 3, "game_rpg", 1.0 / 3), summary);
        Map<String, Double> usage = AppUsagePreferences.summarize(List.of(
                usage("fixture", 1, 35), usage("fixture", 2, 45), usage("other", 2, 300)),
                Map.of("fixture", summary.keySet()), START, START + 3 * DAY);
        assertEquals(Map.of("games", .5, "game_genshin", .5, "game_rpg", .5, "game_open_world", .5), usage);
    }

    @Test public void windowsUseLocalTimeAcrossMidnightAndDaylightSavingRollback() {
        ZoneId zone = ZoneId.of("America/New_York");
        LocalDate first = LocalDate.of(2026, 10, 31);
        var periods = new AppUsagePreferences.ForegroundPeriods(Map.of("game", Set.of("game_genshin")),
                first.atStartOfDay(zone).toInstant().toEpochMilli(),
                first.plusDays(3).atStartOfDay(zone).toInstant().toEpochMilli(), TimeZone.getTimeZone(zone));
        for (int offset = 0; offset < 2; offset++) {
            LocalDate date = first.plusDays(offset);
            long morning = date.atTime(1, 55).atZone(zone).withEarlierOffsetAtOverlap().toInstant().toEpochMilli();
            periods.accept(Event.ACTIVITY_RESUMED, "game", "A", morning);
            periods.accept(Event.ACTIVITY_PAUSED, "game", "A", morning + TimeUnit.MINUTES.toMillis(10));
            long night = date.atTime(23, 52).atZone(zone).toInstant().toEpochMilli();
            periods.accept(Event.ACTIVITY_RESUMED, "game", "A", night);
            periods.accept(Event.ACTIVITY_PAUSED, "game", "A", night + TimeUnit.MINUTES.toMillis(16));
        }
        assertEquals(Map.of("slot:night:game_genshin", .6, "slot:evening:game_genshin", .4), periods.scores());
    }

    @Test public void onlyUnlockedVisibleTimeCountsThroughActivityTransitions() {
        long minute = TimeUnit.MINUTES.toMillis(1);
        var periods = new AppUsagePreferences.ForegroundPeriods(Map.of("reader", Set.of("app_weread")),
                START, START + 2 * DAY, TimeZone.getTimeZone("UTC"));
        for (long day : List.of(START, START + DAY)) {
            periods.accept(Event.KEYGUARD_SHOWN, null, null, day);
            periods.accept(Event.SCREEN_NON_INTERACTIVE, null, null, day);
            periods.accept(Event.ACTIVITY_RESUMED, "reader", "List", day + minute);
            periods.accept(Event.SCREEN_INTERACTIVE, null, null, day + 60 * minute);
            periods.accept(Event.KEYGUARD_HIDDEN, null, null, day + 65 * minute);
            periods.accept(Event.ACTIVITY_RESUMED, "reader", "Book", day + 67 * minute);
            periods.accept(Event.ACTIVITY_PAUSED, "reader", "List", day + 67 * minute);
            // No matching PAUSED: another app taking foreground closes the previous interval.
            periods.accept(Event.ACTIVITY_RESUMED, "unclassified", "Other", day + 71 * minute);
            periods.accept(Event.ACTIVITY_RESUMED, "reader", "Book", day + 90 * minute);
            periods.accept(Event.DEVICE_SHUTDOWN, null, null, day + 180 * minute);
        }
        assertEquals(Map.of("slot:afternoon:app_weread", .4), periods.scores());
    }

    @Test public void recentlyCompletedForegroundUseReturnsOnlyApprovedTopicsAtMinutePrecision() {
        long minute = TimeUnit.MINUTES.toMillis(1);
        long now = START + 100 * minute;
        var periods = new AppUsagePreferences.ForegroundPeriods(
                Map.of("game", Set.of("game_moba", "game_honor_of_kings"), "music-app", Set.of("music")),
                START, now, TimeZone.getTimeZone("UTC"));
        periods.accept(Event.ACTIVITY_RESUMED, "music-app", "Song", START);
        periods.accept(Event.ACTIVITY_PAUSED, "music-app", "Song", START + 5 * minute);
        periods.accept(Event.ACTIVITY_RESUMED, "game", "Match", now - 15 * minute);
        periods.accept(Event.ACTIVITY_RESUMED, "private.unknown", "", now - 3 * minute + 123);
        periods.accept(Event.ACTIVITY_RESUMED, "music-app", "", now - minute);
        periods.accept(Event.ACTIVITY_PAUSED, "music-app", "", now - 45_000);
        assertEquals(Map.of("game_moba", now - 3 * minute, "game_honor_of_kings", now - 3 * minute),
                periods.recent);
        assertTrue(periods.scores().isEmpty());
    }

    @Test public void usageServiceAppliesConsentRangeAndGrantToEventOnlyDevices() {
        Context context = RuntimeEnvironment.getApplication();
        Intent query = new Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER);
        Shadows.shadowOf(context.getPackageManager()).addResolveInfoForIntent(query,
                launcher("com.tencent.weread", ApplicationInfo.CATEGORY_UNDEFINED, "Books"));
        var events = Shadows.shadowOf(context.getSystemService(UsageStatsManager.class));
        var ops = Shadows.shadowOf(context.getSystemService(AppOpsManager.class));
        String pkg = context.getPackageName();
        int uid = context.getApplicationInfo().uid;
        ZoneId zone = ZoneId.systemDefault();
        LocalDate today = java.time.Instant.ofEpochMilli(System.currentTimeMillis()).atZone(zone).toLocalDate();
        for (int ago : List.of(3, 2, 1)) {
            long at = today.minusDays(ago).atTime(19, 15).atZone(zone).toInstant().toEpochMilli();
            events.addEvent("com.tencent.weread", at, Event.ACTIVITY_RESUMED);
            events.addEvent("com.tencent.weread", at + TimeUnit.MINUTES.toMillis(8), Event.ACTIVITY_PAUSED);
        }
        long cutoff = today.minusDays(2).atStartOfDay(zone).toInstant().toEpochMilli();
        ops.setMode(AppOpsManager.OPSTR_GET_USAGE_STATS, uid, pkg, AppOpsManager.MODE_ALLOWED);
        assertEquals(Map.of("slot:evening:app_weread", .4, "slot:evening:app_ebook_reading", .4),
                AppUsagePreferences.read(context, cutoff));
        assertTrue(AppUsagePreferences.read(context, cutoff + DAY).isEmpty());
        assertEquals(Map.of("available", false), AppUsagePreferences.read(context, 0));
        ops.setMode(AppOpsManager.OPSTR_GET_USAGE_STATS, uid, pkg, AppOpsManager.MODE_IGNORED);
        assertEquals(Map.of("available", false, "status", "denied"), AppUsagePreferences.read(context, cutoff));
    }

    @Implements(UsageStatsManager.class)
    public static class PartialStats {
        static List<UsageStats> daily;
        static boolean unsupported;

        @Implementation protected List<UsageStats> queryUsageStats(int interval, long start, long end) {
            return daily;
        }

        @Implementation protected UsageEvents queryEvents(long start, long end) {
            if (unsupported) throw new UnsupportedOperationException();
            return null;
        }
    }

    @Test @Config(shadows = PartialStats.class)
    public void unavailableServiceAndReadableEmptyDayHaveDifferentBridgeResults() {
        Context context = RuntimeEnvironment.getApplication();
        Intent query = new Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER);
        Shadows.shadowOf(context.getPackageManager()).addResolveInfoForIntent(query,
                launcher("com.tencent.weread", ApplicationInfo.CATEGORY_UNDEFINED, "Books"));
        Shadows.shadowOf(context.getSystemService(AppOpsManager.class)).setMode(AppOpsManager.OPSTR_GET_USAGE_STATS,
                context.getApplicationInfo().uid, context.getPackageName(), AppOpsManager.MODE_ALLOWED);
        long cutoff = System.currentTimeMillis() - DAY;
        PartialStats.daily = null;
        PartialStats.unsupported = false;
        assertEquals(Map.of("available", false), AppUsagePreferences.read(context, cutoff));
        assertEquals(Map.of("available", false), AppUsagePreferences.read(context, cutoff, true));
        PartialStats.daily = List.of();
        assertEquals(Map.of(), AppUsagePreferences.read(context, cutoff));
        PartialStats.unsupported = true;
        assertEquals(Map.of(), AppUsagePreferences.read(context, cutoff, true));
    }
}
