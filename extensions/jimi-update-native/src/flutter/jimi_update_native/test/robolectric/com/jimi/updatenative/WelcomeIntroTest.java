package com.jimi.updatenative;

import android.app.Activity;
import android.app.Dialog;
import android.content.Context;
import android.media.AudioManager;
import android.media.MediaPlayer;
import android.os.Looper;
import android.view.View;
import android.view.TextureView;
import android.widget.TextView;
import java.io.File;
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
        int starts, pauses, releases;
        boolean playing;
        @Override public void start() { starts++; playing = true; }
        @Override public void pause() { pauses++; playing = false; }
        @Override public boolean isPlaying() { return playing; }
        @Override public int getCurrentPosition() { return 12500; }
        @Override public void setVolume(float left, float right) { }
        @Override public void release() { releases++; playing = false; super.release(); }
    }

    private TrackedPlayer preparedPlayer() {
        TrackedPlayer player = new TrackedPlayer();
        ReflectionHelpers.setField(intro, "player", player);
        ReflectionHelpers.setField(intro, "prepared", true);
        return player;
    }

    @Before public void setUp() throws Exception {
        owner = Robolectric.buildActivity(Activity.class).setup().visible();
        activity = owner.get();
        activity.getSharedPreferences("jimi_welcome", Context.MODE_PRIVATE).edit().clear().commit();
        movie = new File(activity.getFilesDir(), "test-welcome.mp4");
        Files.write(movie.toPath(), new byte[]{1});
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

    @Test public void firstUseCannotSkipAheadAndDuplicateCallsDoNotMakeNewWindows() {
        assertEquals(true, intro.show(activity, movie.getPath(), "jimi-welcome", false).get("shown"));
        Dialog first = ReflectionHelpers.getField(intro, "dialog");
        TextView start = ReflectionHelpers.getField(intro, "start");
        assertEquals(View.INVISIBLE, start.getVisibility());
        start.performClick();
        assertTrue(first.isShowing());
        assertEquals(true, intro.show(activity, movie.getPath(), "jimi-welcome", false).get("shown"));
        assertSame(first, ReflectionHelpers.getField(intro, "dialog"));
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
}
