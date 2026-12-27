// 测试阅读说明：本文件覆盖“Chat Attachments”的回归场景。
// 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
// 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

package com.jimi.updatenative;

import android.app.Activity;
import android.content.Intent;
import android.media.MediaPlayer;
import android.os.Looper;
import java.io.File;
import java.io.IOException;
import java.nio.file.Files;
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

@RunWith(RobolectricTestRunner.class)
@Config(sdk = 33)
@LooperMode(LooperMode.Mode.PAUSED)
public class ChatAttachmentsTest {
    private ActivityController<Activity> controller;
    private Activity activity;
    private ChatAttachments viewer;
    private File source;

    @Before public void setup() throws Exception {
        controller = Robolectric.buildActivity(Activity.class).setup();
        activity = controller.get();
        viewer = new ChatAttachments();
        File folder = new File(activity.getFilesDir(), "chat_media/scope");
        folder.mkdirs(); source = new File(folder, "fixture.wav");
        Files.write(source.toPath(), new byte[]{1, 2, 3, 4});
    }
    @After public void teardown() { viewer.stop(); controller.pause().stop().destroy(); }

    @Test public void stagesOnlyKnownPrivateAttachmentFolders() throws Exception {
        File staged = ChatAttachments.stage(activity, source.getPath(), "../../test.wav");
        assertEquals(new File(activity.getCacheDir(), "jimi_chat_attachments").getCanonicalFile(), staged.getParentFile());
        assertArrayEquals(Files.readAllBytes(source.toPath()), Files.readAllBytes(staged.toPath()));
        File unrelated = new File(activity.getFilesDir(), "settings.json");
        Files.write(unrelated.toPath(), new byte[]{1});
        try { ChatAttachments.stage(activity, unrelated.getPath(), "settings.json"); fail("private non-media source accepted"); }
        catch (IOException expected) { }
        try { ChatAttachments.stage(activity, source.getParent() + "/../missing", "missing"); fail("missing source accepted"); }
        catch (IOException expected) { }
    }

    @Test public void audioDialogOwnsPlaybackAndStopReleasesIt() throws Exception {
        ShadowMediaPlayer.setMediaInfoProvider(info -> new ShadowMediaPlayer.MediaInfo(1000, 0));
        File staged = ChatAttachments.stage(activity, source.getPath(), "voice.wav");
        assertEquals(true, viewer.open(activity, staged, "audio/wav", "语音").get("opened"));
        shadowOf(Looper.getMainLooper()).idle();
        MediaPlayer player = ReflectionHelpers.getField(viewer, "player");
        assertNotNull(player); assertTrue(player.isPlaying());
        viewer.stop();
        assertNull(ReflectionHelpers.getField(viewer, "player"));
        assertNull(ReflectionHelpers.getField(viewer, "dialog"));
        assertEquals(ShadowMediaPlayer.State.END, shadowOf(player).getState());
        viewer.stop();
    }

    @Test public void externalViewerReceivesOnlyReadPermissionForContentUri() throws Exception {
        String authority = activity.getPackageName() + ".jimi.chatattachments";
        android.content.pm.ProviderInfo provider = activity.getPackageManager().resolveContentProvider(authority,
                android.content.pm.PackageManager.GET_META_DATA);
        assertNotNull(provider);
        assertEquals(ChatAttachmentProvider.class.getName(), provider.name);
        assertFalse(provider.exported); assertTrue(provider.grantUriPermissions);
        assertEquals(R.xml.chat_attachment_paths, provider.metaData.getInt("android.support.FILE_PROVIDER_PATHS"));
        // FileProvider itself assumes Android '/' paths and cannot resolve Windows host temp paths.
        // Exercise our real grant constructor using the provider's registered content authority.
        Intent view = ChatAttachments.viewIntent(android.net.Uri.parse("content://" + authority + "/chat_attachments/fixture.mp4"),
                "video/mp4", "视频");
        assertEquals("content", view.getData().getScheme());
        assertEquals("video/mp4", view.getType());
        assertNotEquals(0, view.getFlags() & Intent.FLAG_GRANT_READ_URI_PERMISSION);
        assertEquals(0, view.getFlags() & Intent.FLAG_GRANT_WRITE_URI_PERMISSION);
    }

    @Test public void speechPauseDuringPrepareStaysPausedAndResumesAtSamePosition() throws Exception {
        ShadowMediaPlayer.setMediaInfoProvider(info -> new ShadowMediaPlayer.MediaInfo(10000, 1000));
        ChatAudioPlayer speech = new ChatAudioPlayer();
        try {
            assertEquals(true, speech.open(activity, source.getCanonicalPath()).get("available"));
            assertTrue(speech.owns(source.getCanonicalPath()));
            assertTrue(speech.owns(new File(source.getParentFile(), "./" + source.getName()).getPath()));
            assertFalse(speech.owns(source.getCanonicalPath() + ".old"));
            speech.command("pause", 0);
            shadowOf(Looper.getMainLooper()).idleFor(java.time.Duration.ofMillis(1200));
            assertEquals(true, speech.state().get("ready"));
            assertEquals(false, speech.state().get("playing"));
            assertEquals(false, speech.state().get("completed"));
            speech.command("play", 0);
            assertEquals(true, speech.state().get("playing"));
            shadowOf(Looper.getMainLooper()).idleFor(java.time.Duration.ofMillis(500));
            Object position = speech.command("pause", 0).get("position");
            shadowOf(Looper.getMainLooper()).idleFor(java.time.Duration.ofMillis(500));
            assertEquals(position, speech.state().get("position"));
            assertEquals(position, speech.command("play", 0).get("position"));
            shadowOf(Looper.getMainLooper()).idleFor(java.time.Duration.ofMillis(10050));
            assertEquals(false, speech.state().get("playing"));
            assertEquals(true, speech.state().get("completed"));
            assertEquals(false, speech.open(activity, source.getCanonicalPath()).get("completed"));
        } finally { speech.stop(); }
    }

    @Test public void bubbleStopReleasesPlayerBeforeAsyncPreparationCompletes() throws Exception {
        ShadowMediaPlayer.setMediaInfoProvider(info -> new ShadowMediaPlayer.MediaInfo(1000, 1000));
        ChatAudioPlayer bubble = new ChatAudioPlayer();
        try {
            assertEquals(true, bubble.open(activity, source.getPath()).get("available"));
            MediaPlayer pending = ReflectionHelpers.getField(bubble, "player");
            assertNotNull(pending);
            assertEquals(false, bubble.state().get("ready"));
            assertEquals(true, bubble.command("stop", 0).get("available"));
            assertNull(ReflectionHelpers.getField(bubble, "player"));
            assertEquals(ShadowMediaPlayer.State.END, shadowOf(pending).getState());
            shadowOf(Looper.getMainLooper()).idleFor(java.time.Duration.ofSeconds(2));
            assertEquals(false, bubble.state().get("playing"));
            assertEquals(false, bubble.state().get("ready"));
            bubble.command("stop", 0);
        } finally { bubble.stop(); }
    }
}
