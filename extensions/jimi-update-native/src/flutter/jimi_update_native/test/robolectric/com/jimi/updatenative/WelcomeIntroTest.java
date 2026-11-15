// 测试阅读说明：本文件覆盖“Welcome Intro”的回归场景。
// 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
// 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

package com.jimi.updatenative;

import android.app.Activity;
import android.app.Dialog;
import android.content.Context;
import android.graphics.Color;
import android.graphics.Matrix;
import android.graphics.SurfaceTexture;
import android.media.AudioManager;
import android.media.MediaPlayer;
import android.os.Looper;
import android.view.View;
import android.view.TextureView;
import android.widget.TextView;
import java.io.File;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.time.Duration;
import java.util.Map;
import org.junit.After;
import org.junit.Before;
import org.junit.Test;
import org.junit.runner.RunWith;
import org.robolectric.Robolectric;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.android.controller.ActivityController;
import org.robolectric.annotation.Config;
import org.robolectric.annotation.LooperMode;
import org.robolectric.shadows.ShadowMediaPlayer;
import org.robolectric.util.ReflectionHelpers;
import static org.junit.Assert.*;
import static org.robolectric.Shadows.shadowOf;

/** No real decoder, network, account state, or phone is used in these tests. */
@RunWith(RobolectricTestRunner.class)
@Config(sdk = 33)
@LooperMode(LooperMode.Mode.PAUSED)
public class WelcomeIntroTest {
    private ActivityController<Activity> owner;
    private Activity activity;
    private WelcomeIntro intro;
    private File movie;

    private static final class TrackedPlayer extends MediaPlayer {
        int starts, pauses, releases, seeks;
        int moviePosition = 12500, videoWidth = 720, videoHeight = 1280;
        int movieDuration = 20000, seekTarget = -1, seekMode = -1;
        boolean playing;
        OnSeekCompleteListener seekComplete;
        @Override public void start() { starts++; playing = true; }
        @Override public void pause() { pauses++; playing = false; }
        @Override public boolean isPlaying() { return playing; }
        @Override public int getCurrentPosition() { return moviePosition; }
        @Override public int getDuration() { return movieDuration; }
        @Override public void setOnSeekCompleteListener(OnSeekCompleteListener listener) { seekComplete = listener; }
        @Override public void seekTo(long position, int mode) { seeks++; seekTarget = (int) position; seekMode = mode; }
        @Override public void seekTo(int position) { seeks++; seekTarget = position; }
        @Override public int getVideoWidth() { return videoWidth; }
        @Override public int getVideoHeight() { return videoHeight; }
        @Override public void setVolume(float left, float right) { }
        @Override public void release() { releases++; playing = false; super.release(); }
    }

    private TrackedPlayer preparedPlayer() {
        TrackedPlayer player = new TrackedPlayer();
        ReflectionHelpers.setField(intro, "player", player);
        ReflectionHelpers.setField(intro, "prepared", true);
        return player;
    }

    private TrackedPlayer welcomePlayerAt(int position) {
        intro.show(activity, movie.getPath(), "jimi-welcome", false);
        TrackedPlayer player = preparedPlayer();
        player.movieDuration = 73800;
        player.moviePosition = position;
        ReflectionHelpers.callInstanceMethod(intro, "resume");
        ReflectionHelpers.callInstanceMethod(intro, "videoFrameRendered");
        return player;
    }

    private MediaPlayer shadowPreparedPlayer() {
        ShadowMediaPlayer.setMediaInfoProvider(source -> new ShadowMediaPlayer.MediaInfo(73800, 0));
        intro.show(activity, movie.getPath(), "jimi-welcome", false);
        ReflectionHelpers.callInstanceMethod(intro, "prepare",
                ReflectionHelpers.ClassParameter.from(SurfaceTexture.class, new SurfaceTexture(0)));
        shadowOf(Looper.getMainLooper()).idle();
        MediaPlayer player = ReflectionHelpers.getField(intro, "player");
        assertNotNull(player);
        assertTrue((boolean) ReflectionHelpers.getField(intro, "prepared"));
        return player;
    }

    private boolean welcomeCompleted() {
        return activity.getSharedPreferences("jimi_welcome", Context.MODE_PRIVATE).getBoolean("jimi-welcome", false);
    }

    @Before public void setUp() throws Exception {
        owner = Robolectric.buildActivity(Activity.class).setup().visible();
        activity = owner.get();
        activity.getSharedPreferences("jimi_welcome", Context.MODE_PRIVATE).edit().clear().commit();
        movie = new File(activity.getFilesDir(), "test-welcome.mp4");
        Files.write(movie.toPath(), new byte[]{1});
        Files.deleteIfExists(new File(movie.getParentFile(), "jimi-welcome-colors.json").toPath());
        intro = new WelcomeIntro(activity);
    }
    @After public void tearDown() {
        intro.close(false);
        owner.pause().stop().destroy();
    }

    @Test public void onlyExistingPrivateMoviesAreAccepted() throws Exception {
        File root = new File(activity.getApplicationInfo().dataDir);
        assertEquals(movie.getCanonicalFile(), WelcomeIntro.localMovie(root, movie.getPath()));
        for (String path : new String[]{"https://example.invalid/v.mp4", "/sdcard/v.mp4", movie + ".apk", "../v.mp4", null}) {
            try { WelcomeIntro.localMovie(root, path); fail(path); } catch (java.io.IOException expected) { }
        }
    }

    @Test public void firstUseCannotEnterEarlyAndDuplicateCallsDoNotMakeNewWindows() {
        assertEquals(true, intro.show(activity, movie.getPath(), "jimi-welcome", false).get("shown"));
        Dialog first = ReflectionHelpers.getField(intro, "dialog");
        TextView start = ReflectionHelpers.getField(intro, "start");
        assertEquals(View.INVISIBLE, start.getVisibility());
        start.performClick();
        assertTrue(first.isShowing());
        assertEquals(true, intro.show(activity, movie.getPath(), "jimi-welcome", false).get("shown"));
        assertSame(first, ReflectionHelpers.getField(intro, "dialog"));
    }

    @Test public void skipAppearsOnlyAfterTenSecondsOfPresentedPlayback() {
        TrackedPlayer player = welcomePlayerAt(0);
        TextView skip = ReflectionHelpers.getField(intro, "skip");
        assertEquals(View.INVISIBLE, skip.getVisibility());
        skip.performClick();
        assertEquals(0, player.seeks);
        player.moviePosition = 9999;
        ReflectionHelpers.callInstanceMethod(intro, "videoFrameRendered");
        assertEquals(View.INVISIBLE, skip.getVisibility());
        shadowOf(Looper.getMainLooper()).idleFor(Duration.ofSeconds(30));
        assertEquals(View.INVISIBLE, skip.getVisibility());
        assertEquals(0, player.seeks);
        player.moviePosition = 10000;
        ReflectionHelpers.callInstanceMethod(intro, "videoFrameRendered");
        assertEquals(View.VISIBLE, skip.getVisibility());
        assertEquals("×", skip.getText().toString());
        assertEquals("跳到你好", skip.getContentDescription().toString());
        assertEquals(View.INVISIBLE, ((TextView) ReflectionHelpers.getField(intro, "start")).getVisibility());
        assertFalse(welcomeCompleted());
    }

    @Test public void skipSeeksOnceToTheStartOfHandwritingAndContinuesWithoutCompleting() {
        TrackedPlayer player = welcomePlayerAt(10000);
        TextView skip = ReflectionHelpers.getField(intro, "skip");
        TextView start = ReflectionHelpers.getField(intro, "start");
        skip.performClick();
        assertEquals(1, player.seeks);
        assertEquals(69800, player.seekTarget);
        assertEquals(MediaPlayer.SEEK_CLOSEST, player.seekMode);
        assertEquals(1, player.pauses);
        assertFalse(player.playing);
        assertTrue((boolean) ReflectionHelpers.getField(intro, "seeking"));
        assertTrue((boolean) ReflectionHelpers.getField(intro, "skipRequested"));
        assertFalse((boolean) ReflectionHelpers.getField(intro, "ended"));
        assertEquals(View.INVISIBLE, skip.getVisibility());
        assertEquals(View.INVISIBLE, start.getVisibility());
        skip.performClick();
        start.performClick();
        intro.onActivityResumed(activity);
        assertEquals(1, player.seeks);
        assertEquals(1, player.starts);
        assertFalse(welcomeCompleted());
        player.moviePosition = player.seekTarget;
        player.seekComplete.onSeekComplete(player);
        assertEquals(2, player.starts);
        assertTrue(player.playing);
        assertFalse((boolean) ReflectionHelpers.getField(intro, "seeking"));
        ReflectionHelpers.callInstanceMethod(intro, "videoFrameRendered");
        shadowOf(Looper.getMainLooper()).idleFor(Duration.ofMillis(250));
        skip.performClick();
        assertEquals(1, player.seeks);
        assertEquals(View.INVISIBLE, skip.getVisibility());
        assertEquals(View.INVISIBLE, start.getVisibility());
        assertFalse(welcomeCompleted());
    }

    @Test public void transientPauseAndBackgroundWallTimeCannotUnlockSkip() {
        TrackedPlayer player = welcomePlayerAt(9999);
        TextView skip = ReflectionHelpers.getField(intro, "skip");
        AudioManager.OnAudioFocusChangeListener focus = ReflectionHelpers.getField(intro, "focusListener");
        focus.onAudioFocusChange(AudioManager.AUDIOFOCUS_LOSS_TRANSIENT);
        assertFalse(player.playing);
        shadowOf(Looper.getMainLooper()).idleFor(Duration.ofSeconds(30));
        assertEquals(View.INVISIBLE, skip.getVisibility());
        focus.onAudioFocusChange(AudioManager.AUDIOFOCUS_GAIN);
        intro.onActivityPaused(activity);
        shadowOf(Looper.getMainLooper()).idleFor(Duration.ofSeconds(30));
        assertEquals(View.INVISIBLE, skip.getVisibility());
        // A queued renderer callback while backgrounded must not unlock it either.
        player.moviePosition = 10000;
        ReflectionHelpers.callInstanceMethod(intro, "videoFrameRendered");
        assertEquals(View.INVISIBLE, skip.getVisibility());
        intro.onActivityResumed(activity);
        assertEquals(View.INVISIBLE, skip.getVisibility());
        ReflectionHelpers.callInstanceMethod(intro, "videoFrameRendered");
        assertEquals(View.VISIBLE, skip.getVisibility());
        assertFalse(welcomeCompleted());
    }

    @Test public void clickRechecksPlaybackPositionAndCannotRewindTheHandwriting() {
        TrackedPlayer player = welcomePlayerAt(10000);
        TextView skip = ReflectionHelpers.getField(intro, "skip");
        player.moviePosition = 9999;
        skip.performClick();
        assertEquals(0, player.seeks);
        player.moviePosition = 69800;
        skip.performClick();
        assertEquals(0, player.seeks);
        ReflectionHelpers.callInstanceMethod(intro, "videoFrameRendered");
        assertEquals(View.INVISIBLE, skip.getVisibility());
        assertFalse((boolean) ReflectionHelpers.getField(intro, "ended"));
    }

    @Test public void skippedFilmStillWaitsForRealCompletionAndStartButtonBeforeRemembering() {
        MediaPlayer player = shadowPreparedPlayer();
        shadowOf(player).setCurrentPosition(10000);
        ReflectionHelpers.callInstanceMethod(intro, "videoFrameRendered");
        TextView skip = ReflectionHelpers.getField(intro, "skip");
        TextView start = ReflectionHelpers.getField(intro, "start");
        skip.performClick();
        shadowOf(Looper.getMainLooper()).idleFor(Duration.ofMillis(100));
        assertTrue(player.isPlaying());
        assertTrue(player.getCurrentPosition() >= 69800);
        assertTrue(player.getCurrentPosition() < 73800);
        ReflectionHelpers.callInstanceMethod(intro, "videoFrameRendered");
        assertFalse((boolean) ReflectionHelpers.getField(intro, "ended"));
        assertEquals(View.INVISIBLE, start.getVisibility());
        assertFalse(welcomeCompleted());
        shadowOf(player).invokeCompletionListener();
        shadowOf(Looper.getMainLooper()).idleFor(Duration.ofMillis(100));
        assertEquals(View.INVISIBLE, skip.getVisibility());
        assertEquals(View.VISIBLE, start.getVisibility());
        assertFalse(welcomeCompleted());
        start.performClick();
        assertFalse(welcomeCompleted());
        shadowOf(Looper.getMainLooper()).idleFor(Duration.ofSeconds(1));
        assertTrue(welcomeCompleted());
        assertNull(ReflectionHelpers.getField(intro, "dialog"));
    }

    @Test public void ordinaryCompletionHidesTheVisibleSkipAndDoesNotWriteCompletion() {
        MediaPlayer player = shadowPreparedPlayer();
        shadowOf(player).setCurrentPosition(10000);
        ReflectionHelpers.callInstanceMethod(intro, "videoFrameRendered");
        TextView skip = ReflectionHelpers.getField(intro, "skip");
        assertEquals(View.VISIBLE, skip.getVisibility());
        shadowOf(player).invokeCompletionListener();
        assertEquals(View.INVISIBLE, skip.getVisibility());
        shadowOf(Looper.getMainLooper()).idleFor(Duration.ofMillis(100));
        assertEquals(View.VISIBLE, ((TextView) ReflectionHelpers.getField(intro, "start")).getVisibility());
        assertFalse(welcomeCompleted());
    }

    @Test public void backgroundDuringSkipSeekKeepsTargetAndWaitsToResume() {
        TrackedPlayer player = welcomePlayerAt(10000);
        ((TextView) ReflectionHelpers.getField(intro, "skip")).performClick();
        intro.onActivityPaused(activity);
        assertEquals(69800, (int) ReflectionHelpers.getField(intro, "position"));
        player.moviePosition = 69800;
        player.seekComplete.onSeekComplete(player);
        shadowOf(Looper.getMainLooper()).idleFor(Duration.ofSeconds(30));
        assertEquals(1, player.starts);
        assertFalse(player.playing);
        assertTrue(intro.isActive());
        intro.onActivityResumed(activity);
        assertEquals(2, player.starts);
        assertEquals(1, player.seeks);
        assertFalse(welcomeCompleted());
    }

    @Test public void closeDuringSkipReleasesPlayerAndRejectsLateSeekAndTextureCallbacks() {
        TrackedPlayer player = welcomePlayerAt(10000);
        TextView skip = ReflectionHelpers.getField(intro, "skip");
        TextureView.SurfaceTextureListener frames = ((TextureView) ReflectionHelpers.getField(intro, "texture"))
                .getSurfaceTextureListener();
        skip.performClick();
        MediaPlayer.OnSeekCompleteListener seekComplete = player.seekComplete;
        intro.close(false);
        assertEquals(1, player.releases);
        seekComplete.onSeekComplete(player);
        frames.onSurfaceTextureUpdated(null);
        frames.onSurfaceTextureDestroyed(null);
        skip.performClick();
        shadowOf(Looper.getMainLooper()).idleFor(Duration.ofSeconds(30));
        assertEquals(1, player.starts);
        assertEquals(1, player.seeks);
        assertEquals(1, player.releases);
        assertFalse(intro.isActive());
        assertNull(ReflectionHelpers.getField(intro, "skip"));
        assertNull(ReflectionHelpers.getField(intro, "dialog"));
        assertFalse(welcomeCompleted());
    }

    @Test public void backClosesOnlyWelcomeAndDoesNotRecordCompletion() {
        TextView protectedScreen = new TextView(activity);
        protectedScreen.setText("Original policy or login screen");
        activity.setContentView(protectedScreen);
        intro.show(activity, movie.getPath(), "jimi-welcome", false);
        Dialog dialog = ReflectionHelpers.getField(intro, "dialog");
        dialog.cancel();
        shadowOf(Looper.getMainLooper()).idle();
        assertFalse(dialog.isShowing());
        assertFalse(activity.getSharedPreferences("jimi_welcome", Context.MODE_PRIVATE).getBoolean("jimi-welcome", false));
        assertTrue(protectedScreen.isAttachedToWindow());
    }

    @Test public void finishedMovieShowsRealButtonAndRememberedCompletionSkipsFutureStarts() {
        intro.show(activity, movie.getPath(), "jimi-welcome", false);
        ReflectionHelpers.setField(intro, "ended", true);
        ReflectionHelpers.setField(intro, "endFrameReady", true);
        ReflectionHelpers.callInstanceMethod(intro, "showStart");
        TextView start = ReflectionHelpers.getField(intro, "start");
        assertEquals("开始使用", start.getText().toString());
        assertEquals(View.VISIBLE, start.getVisibility());
        start.performClick();
        shadowOf(Looper.getMainLooper()).idleFor(Duration.ofSeconds(1));
        assertTrue(activity.getSharedPreferences("jimi_welcome", Context.MODE_PRIVATE).getBoolean("jimi-welcome", false));
        assertEquals(false, intro.show(activity, movie.getPath(), "jimi-welcome", false).get("shown"));
        assertEquals(true, intro.show(activity, movie.getPath(), "jimi-welcome", true).get("shown"));
    }

    @Test public void rotationRetainsSessionAndPositionRatherThanRestartingTheFilm() {
        intro.show(activity, movie.getPath(), "jimi-welcome", false);
        ReflectionHelpers.setField(intro, "position", 12500);
        Dialog first = ReflectionHelpers.getField(intro, "dialog");
        intro.detach(true);
        assertFalse(first.isShowing());
        assertNull(ReflectionHelpers.getField(intro, "dialog"));
        intro.attach(activity);
        assertNotSame(first, ReflectionHelpers.getField(intro, "dialog"));
        assertEquals(12500, (int) ReflectionHelpers.getField(intro, "position"));
    }

    @Test public void missingMovieAndInvalidEditionDoNotBlockTheHost() {
        assertEquals(false, intro.show(activity, movie + ".missing.mp4", "jimi-welcome", false).get("available"));
        assertEquals(false, intro.show(activity, movie.getPath(), "../bad", false).get("available"));
        assertNull(ReflectionHelpers.getField(intro, "dialog"));
        assertFalse(activity.isFinishing());
    }

    @Test public void missingFirstSurfaceTimesOutWithoutStrandingTheApplication() {
        intro.show(activity, movie.getPath(), "jimi-welcome", false);
        Dialog waiting = ReflectionHelpers.getField(intro, "dialog");
        shadowOf(Looper.getMainLooper()).idleFor(Duration.ofSeconds(13));
        assertFalse(waiting.isShowing());
        assertFalse(activity.getSharedPreferences("jimi_welcome", Context.MODE_PRIVATE).getBoolean("jimi-welcome", false));
        assertFalse(activity.isFinishing());
    }

    @Test public void preparedDecoderWithoutRenderedFrameStillTimesOut() {
        intro.show(activity, movie.getPath(), "jimi-welcome", false);
        TrackedPlayer player = preparedPlayer();
        Dialog waiting = ReflectionHelpers.getField(intro, "dialog");
        shadowOf(Looper.getMainLooper()).idleFor(Duration.ofSeconds(13));
        assertFalse(waiting.isShowing());
        assertEquals(1, player.releases);
        assertFalse((boolean) ReflectionHelpers.getField(intro, "registered"));
    }

    @Test public void buttonWaitsForAnActuallyRenderedEndingAndPresentationFrames() {
        intro.show(activity, movie.getPath(), "jimi-welcome", false);
        preparedPlayer();
        ReflectionHelpers.setField(intro, "ended", true);
        TextView start = ReflectionHelpers.getField(intro, "start");
        ReflectionHelpers.callInstanceMethod(intro, "showStart");
        assertEquals(View.INVISIBLE, start.getVisibility());
        ReflectionHelpers.callInstanceMethod(intro, "videoFrameRendered");
        assertEquals(View.INVISIBLE, start.getVisibility());
        shadowOf(Looper.getMainLooper()).idleFor(Duration.ofSeconds(1));
        assertEquals(View.VISIBLE, start.getVisibility());
        shadowOf(Looper.getMainLooper()).idleFor(Duration.ofSeconds(13));
        assertTrue(((Dialog) ReflectionHelpers.getField(intro, "dialog")).isShowing());
    }

    @Test public void backgroundSuspendsFirstFrameDeadlineUntilForegroundReturns() {
        intro.show(activity, movie.getPath(), "jimi-welcome", false);
        Dialog waiting = ReflectionHelpers.getField(intro, "dialog");
        intro.onActivityPaused(activity);
        shadowOf(Looper.getMainLooper()).idleFor(Duration.ofSeconds(30));
        assertTrue(waiting.isShowing());
        intro.onActivityResumed(activity);
        shadowOf(Looper.getMainLooper()).idleFor(Duration.ofSeconds(13));
        assertFalse(waiting.isShowing());
    }

    @Test public void focusLossPausesAndOldCallbacksCannotRestartAfterBackgroundOrClose() {
        intro.show(activity, movie.getPath(), "jimi-welcome", false);
        TrackedPlayer player = preparedPlayer();
        ReflectionHelpers.callInstanceMethod(intro, "resume");
        assertEquals(1, player.starts);
        AudioManager.OnAudioFocusChangeListener first = ReflectionHelpers.getField(intro, "focusListener");
        first.onAudioFocusChange(AudioManager.AUDIOFOCUS_LOSS_TRANSIENT);
        assertFalse(player.playing);
        ReflectionHelpers.callInstanceMethod(intro, "resume");
        assertEquals(1, player.starts);
        first.onAudioFocusChange(AudioManager.AUDIOFOCUS_GAIN);
        assertEquals(2, player.starts);
        intro.onActivityPaused(activity);
        first.onAudioFocusChange(AudioManager.AUDIOFOCUS_GAIN);
        assertEquals(2, player.starts);
        intro.onActivityResumed(activity);
        assertEquals(3, player.starts);
        first.onAudioFocusChange(AudioManager.AUDIOFOCUS_LOSS);
        assertTrue(player.playing);
        AudioManager.OnAudioFocusChangeListener current = ReflectionHelpers.getField(intro, "focusListener");
        current.onAudioFocusChange(AudioManager.AUDIOFOCUS_LOSS);
        assertEquals(1, player.releases);
        current.onAudioFocusChange(AudioManager.AUDIOFOCUS_GAIN);
        assertEquals(3, player.starts);
        assertFalse((boolean) ReflectionHelpers.getField(intro, "registered"));
        assertNull(ReflectionHelpers.getField(intro, "dialog"));
    }

    @Test public void resumeDuringRestoreSeekCannotPlayOrRevealTheWrongFrame() {
        intro.show(activity, movie.getPath(), "jimi-welcome", false);
        TrackedPlayer player = preparedPlayer();
        ReflectionHelpers.setField(intro, "seeking", true);
        intro.onActivityResumed(activity);
        assertEquals(0, player.starts);
        ReflectionHelpers.setField(intro, "ended", true);
        intro.onActivityResumed(activity);
        ReflectionHelpers.callInstanceMethod(intro, "videoFrameRendered");
        shadowOf(Looper.getMainLooper()).idleFor(Duration.ofMillis(100));
        assertEquals(0, player.starts);
        assertEquals(View.INVISIBLE, ((TextView) ReflectionHelpers.getField(intro, "start")).getVisibility());
        ReflectionHelpers.setField(intro, "seeking", false);
        intro.onActivityResumed(activity);
        assertEquals(1, player.starts);
        ReflectionHelpers.callInstanceMethod(intro, "videoFrameRendered");
        shadowOf(Looper.getMainLooper()).idleFor(Duration.ofMillis(100));
        assertEquals(View.VISIBLE, ((TextView) ReflectionHelpers.getField(intro, "start")).getVisibility());
    }

    @Test public void staleTextureCallbacksAfterRotationCannotReleaseOrRevealTheNewPlayer() {
        intro.show(activity, movie.getPath(), "jimi-welcome", false);
        TextureView previous = ReflectionHelpers.getField(intro, "texture");
        TextureView.SurfaceTextureListener oldEvents = previous.getSurfaceTextureListener();
        intro.detach(true);
        intro.attach(activity);
        TrackedPlayer current = preparedPlayer();
        ReflectionHelpers.setField(intro, "ended", true);
        oldEvents.onSurfaceTextureUpdated(null);
        oldEvents.onSurfaceTextureDestroyed(null);
        assertEquals(0, current.releases);
        assertSame(current, ReflectionHelpers.getField(intro, "player"));
        assertFalse((boolean) ReflectionHelpers.getField(intro, "frameRendered"));
        assertEquals(View.INVISIBLE, ((TextView) ReflectionHelpers.getField(intro, "start")).getVisibility());
    }

    @Test public void concurrentDifferentEditionDoesNotDoubleOpenOrBorrowCompletion() {
        String upgrade = "jimi-v1_0_0", account = "jimi-v1_0_0-account_a1b2c3";
        intro.show(activity, movie.getPath(), upgrade, false);
        Dialog first = ReflectionHelpers.getField(intro, "dialog");
        Map<String, Object> busy = intro.show(activity, movie.getPath(), account, false);
        assertEquals(true, busy.get("available"));
        assertEquals(false, busy.get("shown"));
        assertEquals("welcome_in_progress", busy.get("reason"));
        assertEquals(upgrade, busy.get("active_edition"));
        assertSame(first, ReflectionHelpers.getField(intro, "dialog"));
        ReflectionHelpers.setField(intro, "ended", true);
        ReflectionHelpers.setField(intro, "endFrameReady", true);
        ReflectionHelpers.callInstanceMethod(intro, "showStart");
        ((TextView) ReflectionHelpers.getField(intro, "start")).performClick();
        // Neither key is recorded until the real button's exit completes.
        assertFalse(activity.getSharedPreferences("jimi_welcome", Context.MODE_PRIVATE).getBoolean(upgrade, false));
        assertFalse(activity.getSharedPreferences("jimi_welcome", Context.MODE_PRIVATE).getBoolean(account, false));
        shadowOf(Looper.getMainLooper()).idleFor(Duration.ofSeconds(1));
        assertTrue(activity.getSharedPreferences("jimi_welcome", Context.MODE_PRIVATE).getBoolean(upgrade, false));
        assertFalse(activity.getSharedPreferences("jimi_welcome", Context.MODE_PRIVATE).getBoolean(account, false));
        assertEquals(true, intro.show(activity, movie.getPath(), account, false).get("shown"));
        intro.close(false);
        assertFalse(activity.getSharedPreferences("jimi_welcome", Context.MODE_PRIVATE).getBoolean(account, false));
        assertEquals(false, intro.show(activity, movie.getPath(), upgrade, false).get("shown"));
    }

    @Test public void completionCannotBeWrittenBeforeTheRealStartButtonIsUsed() {
        String key = "jimi-v1_0_0-account_123";
        intro.show(activity, movie.getPath(), key, false);
        intro.close(true);
        assertFalse(activity.getSharedPreferences("jimi_welcome", Context.MODE_PRIVATE).getBoolean(key, false));
        intro.show(activity, movie.getPath(), key, false);
        ReflectionHelpers.setField(intro, "ended", true);
        ReflectionHelpers.setField(intro, "endFrameReady", true);
        ReflectionHelpers.callInstanceMethod(intro, "showStart");
        intro.close(true);
        assertFalse(activity.getSharedPreferences("jimi_welcome", Context.MODE_PRIVATE).getBoolean(key, false));
    }

    private static String sample(int time, String color) {
        return "{\"time_ms\":" + time + ",\"top\":\"" + color + "\",\"bottom\":\"" + color
                + "\",\"left\":\"" + color + "\",\"right\":\"" + color + "\"}";
    }

    private String installPalette() throws Exception {
        String text = "{\"version\":1,\"duration_ms\":20000,\"source_bytes\":1,\"samples\":["
                + sample(0, "#ffffff") + "," + sample(1000, "#ffffff") + ","
                + sample(2000, "#000000") + "," + sample(20000, "#000000") + "]}";
        Files.write(new File(movie.getParentFile(), "jimi-welcome-colors.json").toPath(), text.getBytes(StandardCharsets.UTF_8));
        return text;
    }

    private static int edgeColor(Object surround, int edge, int anchor) {
        int[][] colors = ReflectionHelpers.getField(surround, "colors");
        return colors[edge][anchor];
    }

    @Test public void edgeTrackInterpolatesSceneFadesAndClampsBeforeAndAfterMovie() throws Exception {
        WelcomePalette track = WelcomePalette.parse(installPalette(), 1);
        int[] colors = new int[4];
        track.colorsAt(-100, colors);
        assertArrayEquals(new int[]{Color.WHITE, Color.WHITE, Color.WHITE, Color.WHITE}, colors);
        track.colorsAt(1500, colors);
        int middle = Color.rgb(128, 128, 128);
        assertArrayEquals(new int[]{middle, middle, middle, middle}, colors);
        track.colorsAt(12500, colors);
        assertArrayEquals(new int[]{Color.BLACK, Color.BLACK, Color.BLACK, Color.BLACK}, colors);
        track.colorsAt(30000, colors);
        assertArrayEquals(new int[]{Color.BLACK, Color.BLACK, Color.BLACK, Color.BLACK}, colors);
        assertTrue(track.matchesDuration(20000));
        assertFalse(track.matchesDuration(44800));
    }

    @Test public void corruptOrStaleSidecarsFallBackWithoutBlockingWelcome() throws Exception {
        String valid = installPalette();
        assertNull(WelcomePalette.parse(valid, 100));
        assertNull(WelcomePalette.parse(valid.replace("\"version\":1", "\"version\":2"), 1));
        assertNull(WelcomePalette.parse(valid.replace("#000000", "blue"), 1));
        assertNull(WelcomePalette.parse(valid.replace("\"time_ms\":2000", "\"time_ms\":1000"), 1));
        assertNull(WelcomePalette.parse(valid.replace("\"time_ms\":0", "\"time_ms\":10"), 1));
        Files.write(new File(movie.getParentFile(), "jimi-welcome-colors.json").toPath(), "broken".getBytes(StandardCharsets.UTF_8));
        assertEquals(true, intro.show(activity, movie.getPath(), "bad-palette", false).get("shown"));
        assertNull(ReflectionHelpers.getField(intro, "palette"));
        assertTrue(((Dialog) ReflectionHelpers.getField(intro, "dialog")).isShowing());
    }

    @Test public void surroundFollowsPresentedPlaybackAndDoesNotRunAnIndependentBackgroundClock() throws Exception {
        installPalette();
        intro.show(activity, movie.getPath(), "palette-playback", false);
        TrackedPlayer player = preparedPlayer();
        player.moviePosition = 0;
        Object surround = ReflectionHelpers.getField(intro, "surround");
        assertEquals(Color.WHITE, edgeColor(surround, 0, 0));
        assertFalse(((TextureView) ReflectionHelpers.getField(intro, "texture")).isOpaque());
        player.moviePosition = 1500;
        ReflectionHelpers.callInstanceMethod(intro, "videoFrameRendered");
        assertEquals(Color.rgb(128, 128, 128), edgeColor(surround, 0, 0));
        player.moviePosition = 1510;
        ReflectionHelpers.callInstanceMethod(intro, "videoFrameRendered");
        assertEquals(1500, (int) ReflectionHelpers.getField(intro, "lastPalettePosition"));
        intro.onActivityPaused(activity);
        player.moviePosition = 10000;
        ReflectionHelpers.callInstanceMethod(intro, "videoFrameRendered");
        shadowOf(Looper.getMainLooper()).idleFor(Duration.ofSeconds(30));
        assertEquals(Color.rgb(128, 128, 128), edgeColor(surround, 0, 0));
        intro.onActivityResumed(activity);
        // Resume itself does not jump the surround ahead of the displayed frame.
        assertEquals(Color.rgb(128, 128, 128), edgeColor(surround, 0, 0));
        ReflectionHelpers.callInstanceMethod(intro, "videoFrameRendered");
        assertEquals(Color.BLACK, edgeColor(surround, 0, 0));
        player.moviePosition = 500;
        ReflectionHelpers.callInstanceMethod(intro, "videoFrameRendered");
        assertEquals(Color.WHITE, edgeColor(surround, 0, 0));
    }

    @Test public void rotationRetainsLoadedTrackAndDarkSurroundInsteadOfFlashingDefaultWhite() throws Exception {
        installPalette();
        intro.show(activity, movie.getPath(), "palette-rotate", false);
        preparedPlayer();
        ReflectionHelpers.callInstanceMethod(intro, "videoFrameRendered");
        Object track = ReflectionHelpers.getField(intro, "palette");
        intro.detach(true);
        Files.delete(new File(movie.getParentFile(), "jimi-welcome-colors.json").toPath());
        intro.attach(activity);
        assertSame(track, ReflectionHelpers.getField(intro, "palette"));
        Object surround = ReflectionHelpers.getField(intro, "surround");
        assertEquals(Color.BLACK, edgeColor(surround, 0, 0));
        assertEquals(Color.BLACK, edgeColor(surround, 1, 0));
        assertEquals(12500, (int) ReflectionHelpers.getField(intro, "lastPalettePosition"));
    }

    @Test public void containFitRetainsEveryPixelAndChangesSurroundAxisForWideScreens() throws Exception {
        installPalette();
        intro.show(activity, movie.getPath(), "palette-fit", false);
        preparedPlayer();
        TextureView video = ReflectionHelpers.getField(intro, "texture");
        Object surround = ReflectionHelpers.getField(intro, "surround");
        video.layout(0, 0, 1080, 2400);
        ReflectionHelpers.callInstanceMethod(intro, "fitVideo");
        float[] values = new float[9];
        video.getTransform(new Matrix()).getValues(values);
        assertEquals(1f, values[Matrix.MSCALE_X], 0.0001f);
        assertEquals(0.8f, values[Matrix.MSCALE_Y], 0.0001f);
        assertEquals(1920f, (float) ReflectionHelpers.getField(surround, "fittedHeight"), 0.01f);
        assertTrue((boolean) ReflectionHelpers.getField(surround, "vertical"));
        video.layout(0, 0, 2400, 1080);
        ReflectionHelpers.callInstanceMethod(intro, "fitVideo");
        video.getTransform(new Matrix()).getValues(values);
        assertEquals(0.253125f, values[Matrix.MSCALE_X], 0.0001f);
        assertEquals(1f, values[Matrix.MSCALE_Y], 0.0001f);
        assertFalse((boolean) ReflectionHelpers.getField(surround, "vertical"));
    }

    @Test public void spatialEdgeProfilesRetainBlueToBlackGradientAndInterpolateEveryAnchor() {
        String profile = "[\"#0000ff\",\"#0000e0\",\"#0000c0\",\"#0000a0\",\"#000080\","
                + "\"#000060\",\"#000040\",\"#000020\",\"#000000\"]";
        String start = sample(0, "#000080").replace("}", ",\"bottom_colors\":" + profile + "}");
        String end = sample(1000, "#000000");
        String text = "{\"version\":1,\"duration_ms\":1000,\"samples\":[" + start + "," + end + "]}";
        WelcomePalette track = WelcomePalette.parse(text, 1);
        int[] edges = new int[4 * WelcomePalette.PROFILE_SAMPLES];
        track.edgeColorsAt(0, edges);
        assertEquals(Color.BLUE, edges[9]);
        assertEquals(Color.rgb(0, 0, 128), edges[13]);
        assertEquals(Color.BLACK, edges[17]);
        // Missing optional profiles use that edge's legacy average color.
        assertEquals(Color.rgb(0, 0, 128), edges[0]);
        track.edgeColorsAt(500, edges);
        WelcomeIntro.SurroundDrawable surround = new WelcomeIntro.SurroundDrawable();
        surround.fit(1080, 2400, 1080, 1920);
        surround.setColors(edges);
        assertEquals(Color.rgb(0, 0, 128), edgeColor(surround, 1, 0));
        assertEquals(Color.rgb(0, 0, 64), edgeColor(surround, 1, 4));
        assertEquals(Color.BLACK, edgeColor(surround, 1, 8));
        assertNull(WelcomePalette.parse(text.replace(profile, "[\"#000000\"]"), 1));
    }

    @Test public void packagedWelcomeMovieAndItsActualSpatialTrackRemainCompatible() {
        File folder = new File(System.getProperty("user.dir"));
        File packaged = null;
        while (folder != null) {
            File candidate = new File(folder, "assets/intro/jimi-welcome.mp4");
            if (candidate.isFile()) { packaged = candidate; break; }
            folder = folder.getParentFile();
        }
        assertNotNull("Run this integration test within the JIMI checkout", packaged);
        WelcomePalette track = WelcomePalette.load(packaged);
        assertNotNull("Published color track must fit its size limit and match the exact movie byte size", track);
        assertTrue(track.matchesDuration(73800));
        int[] edges = new int[4 * WelcomePalette.PROFILE_SAMPLES];
        for (int time = 0; time <= track.durationMs; time += 100) {
            track.edgeColorsAt(time, edges);
            for (int color : edges) assertEquals(255, Color.alpha(color));
        }
    }
}
