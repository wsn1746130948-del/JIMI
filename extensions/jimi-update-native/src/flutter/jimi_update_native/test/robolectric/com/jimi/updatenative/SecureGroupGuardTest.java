package com.jimi.updatenative;

import static org.junit.Assert.*;
import static org.robolectric.Shadows.shadowOf;
import android.app.Activity;
import android.app.AlertDialog;
import android.app.Application;
import android.content.Intent;
import android.animation.ValueAnimator;
import android.graphics.Bitmap;
import android.graphics.Canvas;
import android.graphics.Color;
import android.os.Bundle;
import android.os.Looper;
import android.os.SystemClock;
import android.view.View;
import android.view.ViewGroup;
import android.view.WindowManager;
import android.widget.Button;
import android.widget.FrameLayout;
import android.widget.TextView;
import android.content.pm.PackageManager;
import org.junit.After;
import org.junit.Before;
import org.junit.Rule;
import org.junit.Test;
import org.junit.rules.TemporaryFolder;
import org.junit.runner.RunWith;
import org.robolectric.Robolectric;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.RuntimeEnvironment;
import org.robolectric.annotation.Config;
import org.robolectric.annotation.GraphicsMode;
import org.robolectric.util.ReflectionHelpers;
import org.robolectric.shadows.ShadowAlertDialog;
import java.nio.ByteBuffer;

@RunWith(RobolectricTestRunner.class)
@Config(sdk = 33)
public class SecureGroupGuardTest {
    @Rule public final TemporaryFolder temp = new TemporaryFolder();
    @Before public void normalManifestPermission() {
        shadowOf(RuntimeEnvironment.getApplication()).grantPermissions(android.Manifest.permission.HIDE_OVERLAY_WINDOWS);
    }
    private static class Grant implements SecureGroupActivity.AuthorizedGroups {
        int opens, releases;
        boolean canEnroll = true;
        long openDelay;
        public boolean valid() { return true; }
        public boolean permitsEnrollment() { return canEnroll; }
        public View openAfterFaceCheck(Activity activity) {
            opens++;
            if (openDelay > 0) SystemClock.sleep(openDelay);
            return new View(activity);
        }
        public void release() { releases++; }
    }
    private Intent launch(Grant grant) {
        Activity host = Robolectric.buildActivity(Activity.class).setup().get();
        SecureGroupActivity.launch(host,"account","archive-scope",grant);
        return shadowOf(host).getNextStartedActivity();
    }
    @After public void clear() { SecureGroupActivity.lockActive(); }

    private SecureGroupActivity lockedPreview(Grant grant) {
        SecureGroupActivity vault = Robolectric.buildActivity(SecureGroupActivity.class, launch(grant)).create().get();
        ReflectionHelpers.setField(vault, "framing", new SecureGroupFramingView(vault));
        ReflectionHelpers.setField(vault, "guardStatus", new TextView(vault));
        return vault;
    }

    private static byte[] embedding(int axis) {
        byte[] vector = new byte[512];
        ByteBuffer.wrap(vector).putFloat(axis * Float.BYTES, 1f);
        return vector;
    }

    private void accept(SecureGroupActivity vault, byte[] sample, double yaw, long now) {
        ReflectionHelpers.callInstanceMethod(vault, "acceptedFrame",
                ReflectionHelpers.ClassParameter.from(byte[].class, sample),
                ReflectionHelpers.ClassParameter.from(double.class, yaw),
                ReflectionHelpers.ClassParameter.from(long.class, now));
    }

    private void reject(SecureGroupActivity vault, SecureGroupVision.Issue issue, long now) {
        ReflectionHelpers.callInstanceMethod(vault, "rejectedFrame",
                ReflectionHelpers.ClassParameter.from(String.class, "测试帧"),
                ReflectionHelpers.ClassParameter.from(SecureGroupVision.Issue.class, issue),
                ReflectionHelpers.ClassParameter.from(long.class, now));
    }

    private SecureGroupActivity completeEntry(Grant grant) {
        SecureGroupActivity vault = Robolectric.buildActivity(SecureGroupActivity.class, launch(grant))
                .setup().windowFocusChanged(true).get();
        ReflectionHelpers.setField(vault, "accepted", true);
        ReflectionHelpers.setField(vault, "receivedFrame", true);
        ReflectionHelpers.setField(vault, "framing", new SecureGroupFramingView(vault));
        ReflectionHelpers.setField(vault, "guardStatus", new TextView(vault));
        byte[] enrolled = embedding(0);
        ReflectionHelpers.setField(vault, "template", enrolled);
        accept(vault, enrolled, 0, SystemClock.elapsedRealtime());
        SystemClock.sleep(250);
        accept(vault, enrolled, 0, SystemClock.elapsedRealtime());
        SystemClock.sleep(250);
        accept(vault, enrolled, 0, SystemClock.elapsedRealtime());
        assertTrue((boolean) ReflectionHelpers.getField(vault, "revealPending"));
        return vault;
    }

    private void freshEnvironment(SecureGroupActivity vault) {
        accept(vault, new byte[0], 0, SystemClock.elapsedRealtime());
        shadowOf(Looper.getMainLooper()).idle();
        SystemClock.sleep(160);
        accept(vault, new byte[0], 0, SystemClock.elapsedRealtime());
        shadowOf(Looper.getMainLooper()).idle();
    }

    @Test public void delayedMainThreadWaitsForFreshEnvironmentBeforeOpeningProtectedContent() {
        Grant grant = new Grant();
        SecureGroupActivity vault = completeEntry(grant);
        ViewGroup content = vault.findViewById(android.R.id.content);
        ViewGroup root = (ViewGroup)content.getChildAt(0);
        View entry = root.getChildAt(0);
        SystemClock.sleep(1100);
        shadowOf(Looper.getMainLooper()).idle();
        assertFalse(vault.isFinishing());
        assertEquals(0, grant.opens);
        assertSame(entry, root.getChildAt(0));
        assertTrue(entry.isShown());
        freshEnvironment(vault);
        assertEquals(1, grant.opens);
        assertTrue((boolean) ReflectionHelpers.getField(vault, "revealed"));
        assertEquals(View.VISIBLE, vault.findViewById(android.R.id.content).getVisibility());
    }

    @Test public void slowGroupViewPreparationKeepsExistingEntryVisibleUntilFreshEvidence() {
        Grant grant = new Grant();
        grant.openDelay = 1100;
        SecureGroupActivity vault = completeEntry(grant);
        ViewGroup content = vault.findViewById(android.R.id.content);
        ViewGroup root = (ViewGroup)content.getChildAt(0);
        View entry = root.getChildAt(0);
        shadowOf(Looper.getMainLooper()).idle();
        assertEquals(1, grant.opens);
        assertFalse(vault.isFinishing());
        assertSame(entry, root.getChildAt(0));
        assertTrue(entry.isShown());
        freshEnvironment(vault);
        assertEquals(1, grant.opens);
        assertTrue((boolean) ReflectionHelpers.getField(vault, "revealed"));
        assertEquals(View.VISIBLE, vault.findViewById(android.R.id.content).getVisibility());
    }

    @Test public void failedGroupViewCreationReportsThatIdentityAlreadyPassed() {
        Grant grant = new Grant() {
            @Override public View openAfterFaceCheck(Activity activity) {
                opens++;
                throw new IllegalStateException("synthetic fault in protected list");
            }
        };
        SecureGroupActivity vault = completeEntry(grant);
        shadowOf(Looper.getMainLooper()).idle();
        assertTrue(vault.isFinishing());
        assertEquals(1, grant.opens);
        assertEquals(1, grant.releases);
        assertEquals(Activity.RESULT_FIRST_USER, shadowOf(vault).getResultCode());
        String reason = shadowOf(vault).getResultIntent().getStringExtra("secureGroupExitReason");
        assertTrue(reason.contains("人脸核验已通过"));
        assertTrue(reason.contains("列表"));
        assertFalse(reason.contains("synthetic"));
    }

    @Test public void hostShowsFailureOnceUponResumeAndIgnoresBackOrUnrelatedResults() {
        Activity host = Robolectric.buildActivity(Activity.class).setup().get();
        JimiUpdateNativePlugin plugin = new JimiUpdateNativePlugin();
        ReflectionHelpers.setField(plugin, "activity", host);
        Application.ActivityLifecycleCallbacks lifecycle = ReflectionHelpers.getField(plugin, "messageLifecycle");
        Intent explanation = new Intent().putExtra(SecureGroupActivity.EXIT_REASON, "无法打开群列表");
        int request = SecureGroupActivity.REQUEST_GROUP_WINDOW;
        assertFalse(plugin.onActivityResult(request + 1, Activity.RESULT_FIRST_USER, explanation));
        assertTrue(plugin.onActivityResult(request, Activity.RESULT_CANCELED, null));
        lifecycle.onActivityResumed(host);
        assertNull(ShadowAlertDialog.getLatestAlertDialog());

        lifecycle.onActivityPaused(host);
        assertTrue(plugin.onActivityResult(request, Activity.RESULT_FIRST_USER, explanation));
        assertNull(ShadowAlertDialog.getLatestAlertDialog());
        lifecycle.onActivityResumed(host);
        AlertDialog notice = ShadowAlertDialog.getLatestAlertDialog();
        assertNotNull(notice);
        assertTrue(notice.isShowing());
        assertEquals("加密群提示", shadowOf(notice).getTitle());
        assertEquals("无法打开群列表", shadowOf(notice).getMessage());
        Button acknowledge = notice.getButton(AlertDialog.BUTTON_POSITIVE);
        assertEquals("我知道了", acknowledge.getText());
        acknowledge.performClick();
        shadowOf(Looper.getMainLooper()).idle();
        assertFalse(notice.isShowing());
        lifecycle.onActivityPaused(host);
        lifecycle.onActivityResumed(host);
        assertSame(notice, ShadowAlertDialog.getLatestAlertDialog());
    }

    @Test public void briefCameraDelayIsSilentButSustainedLossClosesOnce() {
        Grant grant = new Grant();
        SecureGroupActivity vault = completeEntry(grant);
        shadowOf(Looper.getMainLooper()).idle();
        assertEquals(1, grant.opens);
        Runnable watchdog = ReflectionHelpers.getField(vault, "watchdog");
        SystemClock.sleep(1100);
        watchdog.run();
        assertFalse(vault.isFinishing());
        assertEquals(View.VISIBLE, vault.findViewById(android.R.id.content).getVisibility());
        SystemClock.sleep(3000);
        watchdog.run();
        assertTrue(vault.isFinishing());
        assertEquals(1, grant.releases);
        assertEquals(Activity.RESULT_FIRST_USER, shadowOf(vault).getResultCode());
        assertTrue(shadowOf(vault).getResultIntent().getStringExtra(SecureGroupActivity.EXIT_REASON)
                .contains("摄像头画面已中断"));
    }

    @Test public void sustainedUncertainFramesCloseEvenWhileCameraStillDeliversFrames() {
        Grant grant = new Grant();
        SecureGroupActivity vault = completeEntry(grant);
        shadowOf(Looper.getMainLooper()).idle();
        assertEquals(1, grant.opens);
        Runnable watchdog = ReflectionHelpers.getField(vault, "watchdog");
        for (int i = 0; i < 8; i++) {
            reject(vault, SecureGroupVision.Issue.QUALITY, SystemClock.elapsedRealtime());
            watchdog.run();
            assertFalse(vault.isFinishing());
            assertEquals(View.VISIBLE, vault.findViewById(android.R.id.content).getVisibility());
            SystemClock.sleep(500);
        }
        reject(vault, SecureGroupVision.Issue.QUALITY, SystemClock.elapsedRealtime());
        watchdog.run();
        assertTrue(vault.isFinishing());
        assertEquals(1, grant.releases);
        assertEquals(Activity.RESULT_FIRST_USER, shadowOf(vault).getResultCode());
        assertTrue(shadowOf(vault).getResultIntent().getStringExtra(SecureGroupActivity.EXIT_REASON)
                .contains("无法确认观看环境"));
    }

    @Test public void enrollmentStoresOnlyAfterThreeIndependentLiveFrontalSamples() throws Exception {
        Grant grant = new Grant();
        SecureGroupActivity vault = lockedPreview(grant);
        SecureGroupArchive.Keys keys = new SecureGroupArchive.Keys() {
            private javax.crypto.SecretKey key;
            public javax.crypto.SecretKey find(String alias) { return key; }
            public javax.crypto.SecretKey create(String alias) {
                return key = new javax.crypto.spec.SecretKeySpec(new byte[32], "AES");
            }
            public void delete(String alias) { key = null; }
        };
        try (SecureGroupArchive archive = SecureGroupArchive.open(temp.getRoot(), "enrollment-fixture", keys, true)) {
            ReflectionHelpers.setField(vault, "enrollment", archive);
            accept(vault, embedding(0), .5, 50);
            assertNull(ReflectionHelpers.getField(vault, "candidate"));
            accept(vault, embedding(1), 0, 100);
            accept(vault, embedding(1), 0, 110);
            accept(vault, embedding(1), 0, 120);
            assertNull(archive.get("sface-int8-v1"));
            assertEquals(1, (int) ReflectionHelpers.getField(vault, "goodSamples"));
            accept(vault, embedding(1), .04, 350);
            reject(vault, SecureGroupVision.Issue.QUALITY, 570);
            assertNull(archive.get("sface-int8-v1"));
            accept(vault, embedding(1), -.02, 660);
            assertArrayEquals(embedding(1), archive.get("sface-int8-v1"));
            assertNull(ReflectionHelpers.getField(vault, "template"));
            assertTrue((boolean) ReflectionHelpers.getField(vault, "revealPending"));
        }
    }

    @Test public void mismatchDuringFirstEnrollmentWipesOnlyThisAttemptAndNeverClaimsPriorEnrollment() {
        Grant grant = new Grant();
        SecureGroupActivity vault = lockedPreview(grant);
        accept(vault, embedding(0), 0, 100);
        byte[] previous = ReflectionHelpers.getField(vault, "candidate");
        accept(vault, embedding(0), 0, 350);
        accept(vault, embedding(1), 0, 620);
        assertFalse((boolean) ReflectionHelpers.getField(vault, "revealPending"));
        assertFalse((boolean) ReflectionHelpers.getField(vault, "unsafe"));
        assertArrayEquals(new byte[512], previous);
        assertNull(ReflectionHelpers.getField(vault, "candidate"));
        shadowOf(Looper.getMainLooper()).idle();
        TextView status = ReflectionHelpers.getField(vault, "guardStatus");
        assertTrue(status.getText().toString().contains("首次录入"));
        assertFalse(status.getText().toString().contains("已录入的人脸"));

        grant.canEnroll = false;
        accept(vault, embedding(1), 0, 900);
        accept(vault, embedding(1), 0, 1150);
        accept(vault, embedding(1), 0, 1450);
        assertTrue((boolean) ReflectionHelpers.getField(vault, "unsafe"));
        assertEquals(0, grant.opens);
    }

    @Test public void registeredFaceCanRecoverFromOneMismatchWithoutOverwritingEnrollment() {
        SecureGroupActivity vault = lockedPreview(new Grant());
        byte[] enrolled = embedding(0);
        ReflectionHelpers.setField(vault, "template", enrolled);
        accept(vault, embedding(0), 0, 100);
        accept(vault, embedding(0), 0, 350);
        accept(vault, embedding(1), 0, 600);
        assertFalse((boolean) ReflectionHelpers.getField(vault, "unsafe"));
        assertFalse((boolean) ReflectionHelpers.getField(vault, "revealPending"));
        accept(vault, embedding(0), 0, 850);
        assertSame(enrolled, ReflectionHelpers.getField(vault, "template"));
        assertEquals(1, (int) ReflectionHelpers.getField(vault, "goodSamples"));
        accept(vault, embedding(0), 0, 1100);
        accept(vault, embedding(0), 0, 1350);
        assertTrue((boolean) ReflectionHelpers.getField(vault, "revealPending"));
    }

    @Test public void aSideViewAndDuplicateMismatchesCannotProveDifferentIdentity() {
        Grant grant = new Grant();
        SecureGroupActivity vault = lockedPreview(grant);
        ReflectionHelpers.setField(vault, "template", embedding(0));
        accept(vault, embedding(1), .5, 100);
        accept(vault, embedding(1), 0, 550);
        accept(vault, embedding(1), 0, 580);
        assertFalse((boolean) ReflectionHelpers.getField(vault, "unsafe"));
        accept(vault, embedding(1), 0, 1020);
        assertTrue((boolean) ReflectionHelpers.getField(vault, "unsafe"));
        assertEquals(0, grant.opens);
        shadowOf(Looper.getMainLooper()).idle();
        assertEquals(Activity.RESULT_FIRST_USER, shadowOf(vault).getResultCode());
        assertTrue(shadowOf(vault).getResultIntent().getStringExtra("secureGroupExitReason").contains("人脸"));
    }

    @Test public void aSingleBlurryFrameCanRecoverButDoesNotAdvanceLiveness() {
        Grant grant = new Grant();
        SecureGroupActivity vault = lockedPreview(grant);
        ReflectionHelpers.setField(vault, "template", embedding(0));
        accept(vault, embedding(0), 0, 100);
        accept(vault, embedding(0), 0, 350);
        reject(vault, SecureGroupVision.Issue.QUALITY, 650);
        assertEquals(2, (int) ReflectionHelpers.getField(vault, "goodSamples"));
        assertFalse((boolean) ReflectionHelpers.getField(vault, "revealPending"));
        accept(vault, embedding(0), 0, 850);
        assertTrue((boolean) ReflectionHelpers.getField(vault, "revealPending"));
        reject(vault, SecureGroupVision.Issue.CAMERA, 851);
        shadowOf(Looper.getMainLooper()).idle();
        assertTrue(vault.isFinishing());
        assertEquals(0, grant.opens);
    }

    @Test public void samplesSeparatedByLongTrackingGapCannotCompleteEnrollment() {
        SecureGroupActivity vault = lockedPreview(new Grant());
        accept(vault, embedding(0), 0, 100);
        byte[] previous = ReflectionHelpers.getField(vault, "candidate");
        accept(vault, embedding(0), 0, 350);
        accept(vault, embedding(0), 0, 2400);
        assertArrayEquals(new byte[512], previous);
        assertEquals(1, (int) ReflectionHelpers.getField(vault, "goodSamples"));
        assertFalse((boolean) ReflectionHelpers.getField(vault, "revealPending"));
        assertFalse(vault.isFinishing());
    }

    @Test public void confirmedSpoofCannotContributeToPassiveEntry() {
        Grant grant = new Grant();
        SecureGroupActivity vault = lockedPreview(grant);
        ReflectionHelpers.setField(vault, "template", embedding(0));
        accept(vault, embedding(0), 0, 100);
        reject(vault, SecureGroupVision.Issue.LIVENESS, 300);
        reject(vault, SecureGroupVision.Issue.LIVENESS, 500);
        reject(vault, SecureGroupVision.Issue.LIVENESS, 710);
        assertEquals(0, (int) ReflectionHelpers.getField(vault, "goodSamples"));
        assertFalse((boolean) ReflectionHelpers.getField(vault, "revealPending"));
        assertEquals(0, grant.opens);
    }

    @Test public void acquisitionTimeoutShowsRetryInSameLockedWindowAndDropsPreviousFrames() throws Exception {
        Grant grant = new Grant();
        SecureGroupActivity vault = lockedPreview(grant);
        TextView hint = ReflectionHelpers.callInstanceMethod(vault, "message",
                ReflectionHelpers.ClassParameter.from(String.class, "核验"),
                ReflectionHelpers.ClassParameter.from(String.class, null),
                ReflectionHelpers.ClassParameter.from(Runnable.class, null));
        ReflectionHelpers.setField(vault, "guardStatus", hint);
        ReflectionHelpers.setField(vault, "attemptStarted", 100L);
        accept(vault, embedding(0), 0, 200);
        byte[] pending = ReflectionHelpers.getField(vault, "candidate");
        assertTrue((boolean) ReflectionHelpers.callInstanceMethod(vault, "entryExpired",
                ReflectionHelpers.ClassParameter.from(long.class, 15100L)));
        ReflectionHelpers.callInstanceMethod(vault, "pauseForRetry",
                ReflectionHelpers.ClassParameter.from(String.class, "没拍清，点一下重新采集"));
        shadowOf(Looper.getMainLooper()).idle();
        Button retry = ReflectionHelpers.getField(vault, "retryButton");
        assertFalse(vault.isFinishing());
        assertEquals(View.VISIBLE, retry.getVisibility());
        assertTrue(hint.getText().toString().contains("没拍清"));
        assertArrayEquals(new byte[512], pending);
        assertTrue((boolean) ReflectionHelpers.getField(vault, "retryRequired"));
        assertEquals(0, grant.opens);
        retry.performClick();
        java.util.concurrent.ExecutorService worker = ReflectionHelpers.getField(vault, "worker");
        worker.submit(() -> {}).get(5, java.util.concurrent.TimeUnit.SECONDS);
        shadowOf(Looper.getMainLooper()).idle();
        assertEquals(View.GONE, retry.getVisibility());
        assertFalse((boolean) ReflectionHelpers.getField(vault, "retryRequired"));
        assertEquals(0, (int) ReflectionHelpers.getField(vault, "goodSamples"));
        accept(vault, embedding(0), 0, 16100);
        assertEquals(1, (int) ReflectionHelpers.getField(vault, "goodSamples"));
        assertFalse(vault.isFinishing());
        assertEquals(0, grant.opens);
    }

    @Test public void qualityWarningDoesNotExitAnOpenVaultButCameraFailureDoes() {
        SecureGroupActivity vault = lockedPreview(new Grant());
        ReflectionHelpers.setField(vault, "revealed", true);
        reject(vault, SecureGroupVision.Issue.QUALITY, 100);
        assertFalse((boolean)ReflectionHelpers.getField(vault, "unsafe"));
        assertFalse(vault.isFinishing());
        reject(vault, SecureGroupVision.Issue.CAMERA, 101);
        shadowOf(Looper.getMainLooper()).idle();
        assertTrue(vault.isFinishing());
        assertEquals(Activity.RESULT_FIRST_USER, shadowOf(vault).getResultCode());
        assertEquals("测试帧", shadowOf(vault).getResultIntent().getStringExtra("secureGroupExitReason"));
    }

    @Test public void repeatedMultipleFacesExitOnlyAfterThreeFramesAcrossTheConfirmationWindow() {
        SecureGroupActivity vault = lockedPreview(new Grant());
        ReflectionHelpers.setField(vault, "revealed", true);
        reject(vault, SecureGroupVision.Issue.MULTIPLE, 100);
        assertFalse((boolean)ReflectionHelpers.getField(vault, "unsafe"));
        reject(vault, SecureGroupVision.Issue.MULTIPLE, 300);
        assertFalse((boolean)ReflectionHelpers.getField(vault, "unsafe"));
        reject(vault, SecureGroupVision.Issue.MULTIPLE, 451);
        shadowOf(Looper.getMainLooper()).idle();
        assertTrue(vault.isFinishing());
    }

    @Test public void viewingIgnoresIdentityEmbeddingsAndContinuesWithEnvironmentFramesOnly() {
        Grant grant = new Grant();
        SecureGroupActivity vault = lockedPreview(grant);
        ReflectionHelpers.setField(vault, "template", embedding(0));
        ReflectionHelpers.setField(vault, "revealed", true);
        accept(vault, embedding(0), 0, 100);
        accept(vault, new byte[0], 0, 150);
        accept(vault, embedding(1), 0, 200);
        shadowOf(Looper.getMainLooper()).idle();
        assertFalse(vault.isFinishing());
        assertFalse((boolean)ReflectionHelpers.getField(vault, "unsafe"));
    }

    @Test public void recurringIsolatedWarningsLeaveTheOriginalGroupVisibleWithoutAnOverlay() {
        Grant grant = new Grant();
        SecureGroupActivity vault = completeEntry(grant);
        shadowOf(Looper.getMainLooper()).idle();
        assertEquals(1, grant.opens);
        assertTrue((boolean)ReflectionHelpers.getField(vault, "revealed"));
        ViewGroup content = vault.findViewById(android.R.id.content);
        ViewGroup root = (ViewGroup)content.getChildAt(0);
        ViewGroup decor = (ViewGroup)vault.getWindow().getDecorView();
        int decorChildren = decor.getChildCount();
        View originalGroup = root.getChildAt(0);
        assertTrue(originalGroup.isShown());

        Runnable watchdog = ReflectionHelpers.getField(vault, "watchdog");
        for (int repeat = 0; repeat < 5; repeat++) {
            for (SecureGroupVision.Issue issue : new SecureGroupVision.Issue[]{
                    SecureGroupVision.Issue.PHONE, SecureGroupVision.Issue.MULTIPLE, SecureGroupVision.Issue.QUALITY}) {
                SystemClock.sleep(150);
                reject(vault, issue, SystemClock.elapsedRealtime());
                watchdog.run();
                shadowOf(Looper.getMainLooper()).idle();
                assertEquals(decorChildren, decor.getChildCount());
                assertSame(originalGroup, root.getChildAt(0));
                assertTrue(originalGroup.isShown());
                assertFalse(vault.isFinishing());
                assertEquals(1, grant.opens);
                freshEnvironment(vault);
            }
        }
    }

    @Test public void sustainedObstructionOrMultipleFacesBeforeFirstEntryKeepsPreviewOpen() {
        for (SecureGroupVision.Issue issue : new SecureGroupVision.Issue[]{
                SecureGroupVision.Issue.NO_FACE, SecureGroupVision.Issue.MULTIPLE}) {
            Grant grant = new Grant();
            SecureGroupActivity vault = lockedPreview(grant);
            reject(vault, issue, 100);
            reject(vault, issue, 300);
            reject(vault, issue, 500);
            shadowOf(Looper.getMainLooper()).idle();
            assertFalse(vault.isFinishing());
            assertFalse((boolean)ReflectionHelpers.getField(vault, "unsafe"));
            assertFalse((boolean)ReflectionHelpers.getField(vault, "revealPending"));
            TextView hint = ReflectionHelpers.getField(vault, "guardStatus");
            assertTrue(hint.getText().toString().contains("测试帧"));
            assertEquals(0, grant.opens);
        }
    }

    @Test public void deviceRejectingOverlayProtectionStaysLocked() {
        shadowOf(RuntimeEnvironment.getApplication()).denyPermissions(android.Manifest.permission.HIDE_OVERLAY_WINDOWS);
        Grant grant = new Grant();
        SecureGroupActivity vault = Robolectric.buildActivity(SecureGroupActivity.class,launch(grant)).create().get();
        assertTrue(vault.isFinishing());
        assertEquals(0,grant.opens);
    }

    @Test public void normalBackReturnsWithoutAnErrorToAnnounce() {
        Grant grant = new Grant();
        SecureGroupActivity vault = completeEntry(grant);
        shadowOf(Looper.getMainLooper()).idle();
        assertTrue((boolean) ReflectionHelpers.getField(vault, "revealed"));
        vault.onBackPressed();
        vault.onWindowFocusChanged(false);
        assertTrue(vault.isFinishing());
        assertEquals(Activity.RESULT_CANCELED, shadowOf(vault).getResultCode());
        assertNull(shadowOf(vault).getResultIntent());
    }

    private boolean cameraLightSample(SecureGroupActivity vault, boolean dark, long when) {
        boolean wait = ReflectionHelpers.callInstanceMethod(vault, "considerFillLight",
                ReflectionHelpers.ClassParameter.from(boolean.class, dark),
                ReflectionHelpers.ClassParameter.from(long.class, when));
        shadowOf(Looper.getMainLooper()).idle();
        return wait;
    }

    @Test public void fillLightRequiresSustainedDarknessAndRestoresWindowOnExit() {
        Grant grant = new Grant();
        SecureGroupActivity vault = Robolectric.buildActivity(SecureGroupActivity.class, launch(grant)).create().get();
        ViewGroup region = vault.findViewById(android.R.id.content);
        int before = region.getPaddingLeft();
        float brightness = vault.getWindow().getAttributes().screenBrightness;
        assertTrue(cameraLightSample(vault,true,100));
        assertFalse(cameraLightSample(vault,false,500));
        cameraLightSample(vault,true,700);
        cameraLightSample(vault,true,1200);
        assertEquals(before, region.getPaddingLeft());
        cameraLightSample(vault,true,1500);
        int litPadding = region.getPaddingLeft();
        assertTrue(litPadding > before);
        assertTrue(vault.getWindow().getAttributes().screenBrightness >= .85f);
        ValueAnimator fade = ReflectionHelpers.getField(vault, "fillFade");
        long litAt = ReflectionHelpers.getField(vault, "fillStartedAt");
        assertTrue(cameraLightSample(vault,true,litAt + 400));
        assertFalse(cameraLightSample(vault,true,litAt + 900));
        ReflectionHelpers.setField(vault, "goodSamples", 1);
        assertFalse(cameraLightSample(vault,true,litAt + 450));
        fade.end();
        assertEquals(Color.rgb(255,246,234),
                ((android.graphics.drawable.ColorDrawable)region.getBackground()).getColor());
        cameraLightSample(vault,false,2400);
        cameraLightSample(vault,true,4000);
        assertEquals(litPadding,region.getPaddingLeft());
        assertEquals(0,grant.opens);
        SecureGroupActivity.lockActive();
        ReflectionHelpers.callInstanceMethod(vault, "enableFillLight");
        assertEquals(brightness, vault.getWindow().getAttributes().screenBrightness, 0f);
        assertTrue(vault.isFinishing());
    }

    @Test public void pendingCameraThumbnailCannotReappearAfterClosingThePreview() {
        SecureGroupFramingView preview = new SecureGroupFramingView(RuntimeEnvironment.getApplication());
        byte[] pixels = new byte[]{32,64,96,(byte)255};
        ReflectionHelpers.setField(preview, "pixels", pixels);
        ReflectionHelpers.callInstanceMethod(preview, "display",
                ReflectionHelpers.ClassParameter.from(int.class, 1), ReflectionHelpers.ClassParameter.from(int.class, 1));
        assertNotNull(preview.getDrawable());
        assertArrayEquals(new byte[4], pixels);

        preview.stop();
        assertNull(preview.getDrawable());
        pixels[0] = 100;
        ReflectionHelpers.callInstanceMethod(preview, "display",
                ReflectionHelpers.ClassParameter.from(int.class, 1), ReflectionHelpers.ClassParameter.from(int.class, 1));
        assertNull(preview.getDrawable());
        assertArrayEquals(new byte[4], pixels);
    }

    private static Bitmap drawPreview(FrameLayout host) {
        Bitmap result = Bitmap.createBitmap(host.getWidth(), host.getHeight(), Bitmap.Config.ARGB_8888);
        host.draw(new Canvas(result)); // Include the child's transform, as the user sees it.
        return result;
    }

    private static boolean lightMark(int color) {
        return Math.min(Color.red(color), Math.min(Color.green(color), Color.blue(color))) > 195;
    }

    @Test @GraphicsMode(GraphicsMode.Mode.NATIVE)
    public void passiveCaptureShowsAMirroredSelfieAndAVisibleFaceOutline() {
        FrameLayout host = new FrameLayout(RuntimeEnvironment.getApplication());
        SecureGroupFramingView preview = new SecureGroupFramingView(host.getContext());
        host.addView(preview, new FrameLayout.LayoutParams(-1, -1));
        // An asymmetric synthetic camera frame lets us check preview mirroring without using a face.
        int w = 12, h = 16;
        byte[] pixels = new byte[w * h * 4];
        for (int i = 0; i < w * h; i++) {
            pixels[4 * i + (i % w < w / 2 ? 0 : 2)] = 90;
            pixels[4 * i + 3] = (byte)255;
        }
        ReflectionHelpers.setField(preview, "pixels", pixels);
        ReflectionHelpers.callInstanceMethod(preview, "display",
                ReflectionHelpers.ClassParameter.from(int.class, w), ReflectionHelpers.ClassParameter.from(int.class, h));
        host.measure(View.MeasureSpec.makeMeasureSpec(240, View.MeasureSpec.EXACTLY),
                View.MeasureSpec.makeMeasureSpec(320, View.MeasureSpec.EXACTLY));
        host.layout(0, 0, 240, 320);
        preview.setGuide(SecureGroupFramingView.Guide.ALIGN);
        Bitmap align = drawPreview(host);
        int leftCheek = align.getPixel(90, 175), rightCheek = align.getPixel(150, 175);
        Bitmap input = ReflectionHelpers.getField(preview, "displayed");
        assertNotEquals(leftCheek, rightCheek);
        assertEquals("screen left shows camera right", input.getPixel(w - 1, h / 2), leftCheek);
        assertEquals("screen right shows camera left", input.getPixel(0, h / 2), rightCheek);
        boolean west = false, east = false, north = false, south = false;
        for (int x = 0; x < 120; x++) {
            west |= lightMark(align.getPixel(x, 160));
            east |= lightMark(align.getPixel(239 - x, 160));
        }
        for (int y = 0; y < 160; y++) {
            north |= lightMark(align.getPixel(120, y));
            south |= lightMark(align.getPixel(120, 319 - y));
        }
        assertTrue("visible outline around the face", west && east && north && south);
        assertFalse(lightMark(align.getPixel(120, 160)));

        preview.setGuide(SecureGroupFramingView.Guide.HOLD);
        assertFalse(drawPreview(host).sameAs(Bitmap.createBitmap(240, 320, Bitmap.Config.ARGB_8888)));
        preview.stop();
        Bitmap cleared = drawPreview(host);
        assertTrue(cleared.sameAs(Bitmap.createBitmap(240, 320, Bitmap.Config.ARGB_8888)));
    }

    @Test public void fullScreenPermissionPromptKeepsEntryLockedUntilAndroidAnswers() {
        shadowOf(RuntimeEnvironment.getApplication()).denyPermissions(android.Manifest.permission.CAMERA);
        Grant grant = new Grant();
        var controller = Robolectric.buildActivity(SecureGroupActivity.class, launch(grant)).setup();
        SecureGroupActivity vault = controller.get();
        ViewGroup container = vault.findViewById(android.R.id.content);
        ViewGroup root = (ViewGroup)container.getChildAt(0);
        ViewGroup intro = (ViewGroup)root.getChildAt(0);
        ((Button)intro.getChildAt(1)).performClick();
        vault.onWindowFocusChanged(false);
        controller.pause().stop();
        assertFalse(vault.isFinishing());
        assertEquals(0, grant.opens);
        vault.onRequestPermissionsResult(4021, new String[]{android.Manifest.permission.CAMERA},
                new int[]{PackageManager.PERMISSION_DENIED});
        assertTrue(vault.isFinishing());
        assertEquals(1, grant.releases);
        assertEquals(0, grant.opens);
    }

    @Test public void secureFlagPrecedesUiAndFocusLossReturnsToOrdinaryActivity() {
        Grant grant = new Grant();
        Intent intent = launch(grant);
        SecureGroupActivity vault = Robolectric.buildActivity(SecureGroupActivity.class,intent).create().get();
        assertFalse(vault.isFinishing());
        assertTrue((vault.getWindow().getAttributes().flags & WindowManager.LayoutParams.FLAG_SECURE) != 0);
        ViewGroup content = vault.findViewById(android.R.id.content);
        content.addView(new View(vault)); // Same-window photo/detail overlay.
        vault.onWindowFocusChanged(true);
        vault.onWindowFocusChanged(false);
        assertTrue(vault.isFinishing());
        assertEquals(View.INVISIBLE, content.getVisibility());
        assertEquals(0, content.getChildCount());
        assertEquals(0, grant.opens);
        assertEquals(1, grant.releases);
        SecureGroupActivity replay = Robolectric.buildActivity(SecureGroupActivity.class,intent).create().get();
        assertTrue(replay.isFinishing());
    }
    @Test public void pendingIntentCannotResurrectGrantAfterAccountSwitch() {
        Grant grant = new Grant();
        Intent intent = launch(grant);
        SecureGroupActivity.lockActive();
        SecureGroupActivity vault = Robolectric.buildActivity(SecureGroupActivity.class,intent).create().get();
        assertTrue(vault.isFinishing());
        assertEquals(0, grant.opens);
        assertEquals(1, grant.releases);
    }
    @Test public void revocationBelongsOnlyToOriginatingDeviceSession() {
        Grant grant = new Grant();
        SecureGroupActivity vault = Robolectric.buildActivity(SecureGroupActivity.class,launch(grant)).create().get();
        SecureGroupActivity.revoke(new Grant());
        assertFalse(vault.isFinishing());
        SecureGroupActivity.revoke(grant);
        assertTrue(vault.isFinishing());
        assertEquals(1,grant.releases);
        SecureGroupActivity.revoke(grant);
        assertEquals(1,grant.releases);
    }
    @Test public void restoredActivityCannotReusePendingGrant() {
        Grant grant = new Grant();
        SecureGroupActivity vault = Robolectric.buildActivity(SecureGroupActivity.class,launch(grant))
                .create(new Bundle()).get();
        assertTrue(vault.isFinishing());
        assertEquals(0, grant.opens);
    }
    @Test public void differentAndMalformedEmbeddingsFailClosed() {
        byte[] a = new byte[512], b = new byte[512];
        ByteBuffer.wrap(a).putFloat(1);
        ByteBuffer.wrap(b).putFloat(4,1);
        assertTrue(SecureGroupVision.matches(a,a));
        assertFalse(SecureGroupVision.matches(a,b));
        assertFalse(SecureGroupVision.matches(new byte[512],new byte[512]));
        assertFalse(SecureGroupVision.matches(a,null));
        ByteBuffer.wrap(b).putFloat(Float.NaN);
        assertFalse(SecureGroupVision.matches(a,b));
    }
}
