package com.jimi.updatenative;

import android.app.Activity;
import android.app.Application;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageInfo;
import android.content.pm.PackageManager;
import android.content.pm.Signature;
import android.os.Looper;
import android.provider.Settings;
import android.system.OsConstants;
import android.system.StructStat;
import io.flutter.plugin.common.MethodCall;
import io.flutter.plugin.common.MethodChannel;
import java.io.File;
import java.io.FileDescriptor;
import java.lang.ref.WeakReference;
import java.nio.file.Files;
import java.security.MessageDigest;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.concurrent.AbstractExecutorService;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;
import org.junit.After;
import org.junit.Before;
import org.junit.Test;
import org.junit.runner.RunWith;
import org.robolectric.Robolectric;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.android.controller.ActivityController;
import org.robolectric.annotation.Config;
import org.robolectric.annotation.Implementation;
import org.robolectric.annotation.Implements;
import org.robolectric.annotation.LooperMode;
import org.robolectric.shadows.ShadowApplicationPackageManager;
import org.robolectric.shadows.ShadowLinux;
import org.robolectric.util.ReflectionHelpers;
import static org.junit.Assert.*;
import static org.robolectric.Shadows.shadowOf;

/** Synthetic bytes and PackageInstaller shadows only. No APK is built or installed. */
@RunWith(RobolectricTestRunner.class)
@Config(sdk = 27, shadows = {InstallPermissionTest.ArchivePackages.class, InstallPermissionTest.FileStats.class})
@LooperMode(LooperMode.Mode.PAUSED)
public class InstallPermissionTest {
    // Robolectric 4.16.1 implements fstat by stat(null), producing mode 0.
    // These test descriptors always refer to the synthetic regular APK fixture.
    @Implements(className = "libcore.io.Linux", isInAndroidSdk = false)
    public static class FileStats extends ShadowLinux {
        @Implementation protected StructStat fstat(FileDescriptor fd) {
            return new StructStat(1, 0, OsConstants.S_IFREG | 0600, 1, 0, 0, 0, 7, 0, 0, 0, 4096, 1);
        }
    }

    @Implements(className = "android.app.ApplicationPackageManager", isInAndroidSdk = false)
    public static class ArchivePackages extends ShadowApplicationPackageManager {
        static PackageInfo archive;
        @Implementation protected PackageInfo getPackageArchiveInfo(String path, int flags) {
            return archive;
        }
    }

    private static final class WorkQueue extends AbstractExecutorService {
        final ArrayDeque<Runnable> tasks = new ArrayDeque<>();
        boolean closed;
        @Override public void execute(Runnable task) { tasks.add(task); }
        void drain() {
            int count = 0;
            while (!tasks.isEmpty()) {
                assertTrue("unexpected work loop", ++count < 20);
                tasks.remove().run();
            }
        }
        @Override public void shutdown() { closed = true; }
        @Override public List<Runnable> shutdownNow() {
            closed = true;
            List<Runnable> pending = new ArrayList<>(tasks);
            tasks.clear();
            return pending;
        }
        @Override public boolean isShutdown() { return closed; }
        @Override public boolean isTerminated() { return closed; }
        @Override public boolean awaitTermination(long value, TimeUnit unit) { return closed; }
    }

    private static final class Reply implements MethodChannel.Result {
        Map<?, ?> value;
        @Override public void success(Object result) { value = (Map<?, ?>) result; }
        @Override public void error(String code, String message, Object details) { fail(code); }
        @Override public void notImplemented() { fail("method unavailable"); }
    }

    private ActivityController<Activity> controller;
    private Activity host;
    private Application app;
    private JimiUpdateNativePlugin plugin;
    private WorkQueue work;
    private File source;
    private String hash;

    @Before public void setup() throws Exception {
        controller = Robolectric.buildActivity(Activity.class).setup();
        host = controller.get();
        app = host.getApplication();
        InstallState.prefs(app).edit().clear().commit();
        ((AtomicBoolean) ReflectionHelpers.getStaticField(JimiUpdateNativePlugin.class, "installing")).set(false);
        ((AtomicBoolean) ReflectionHelpers.getStaticField(JimiUpdateNativePlugin.class, "resumeDeferred")).set(false);
        PackageInfo installed = host.getPackageManager().getPackageInfo(host.getPackageName(), 0);
        installed.signatures = new Signature[]{new Signature("0123456789abcdef")};
        shadowOf(host.getPackageManager()).installPackage(installed);
        ArchivePackages.archive = new PackageInfo();
        ArchivePackages.archive.packageName = host.getPackageName();
        ArchivePackages.archive.signatures = installed.signatures;
        ArchivePackages.archive.versionCode = installed.versionCode + 1;
        File folder = new File(app.getFilesDir(), "jimi_updates/apk");
        assertTrue(folder.mkdirs() || folder.isDirectory());
        source = new File(folder, "update.apk").getCanonicalFile();
        byte[] bytes = new byte[]{80, 75, 3, 4, 10, 20, 30};
        Files.write(source.toPath(), bytes);
        StringBuilder hex = new StringBuilder();
        for (byte part : MessageDigest.getInstance("SHA-256").digest(bytes)) hex.append(String.format("%02x", part & 255));
        hash = hex.toString();
        plugin = attachHost();
    }

    private JimiUpdateNativePlugin attachHost() {
        JimiUpdateNativePlugin attached = new JimiUpdateNativePlugin();
        work = new WorkQueue();
        ReflectionHelpers.setField(attached, "context", app);
        ReflectionHelpers.setField(attached, "activity", host);
        ReflectionHelpers.setField(attached, "worker", work);
        ReflectionHelpers.setField(attached, "generation", 1);
        ReflectionHelpers.setField(attached, "hostResumed", true);
        ReflectionHelpers.setStaticField(JimiUpdateNativePlugin.class, "currentHost", new WeakReference<>(attached));
        return attached;
    }

    private void permission(boolean enabled) {
        shadowOf(host.getPackageManager()).setCanRequestPackageInstalls(enabled);
    }

    private void resume() {
        Application.ActivityLifecycleCallbacks callbacks = ReflectionHelpers.getField(plugin, "messageLifecycle");
        callbacks.onActivityResumed(host);
    }

    @After public void teardown() {
        plugin.onDetachedFromEngine(null);
        ((AtomicBoolean) ReflectionHelpers.getStaticField(JimiUpdateNativePlugin.class, "installing")).set(false);
        ((AtomicBoolean) ReflectionHelpers.getStaticField(JimiUpdateNativePlugin.class, "resumeDeferred")).set(false);
        ArchivePackages.archive = null;
        controller.pause().stop().destroy();
    }

    @Test public void grantingPermissionContinuesTheVerifiedDownloadOnce() {
        permission(false);
        Reply answer = new Reply();
        plugin.onMethodCall(new MethodCall("install_apk", Map.of("path", source.getPath(), "expected_sha256", hash)), answer);
        work.drain();
        shadowOf(Looper.getMainLooper()).idle();
        assertEquals(answer.value.toString(), "permission_required", answer.value.get("status"));
        assertEquals(true, answer.value.get("permission_resume_supported"));
        Intent settings = shadowOf(host).getNextStartedActivity();
        assertEquals(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES, settings.getAction());
        assertEquals(source.getPath(), InstallState.prefs(app).getString("pending_path", ""));
        permission(true);
        resume();
        resume();
        work.drain();
        shadowOf(Looper.getMainLooper()).idle();
        assertEquals(InstallState.read(app).toString(), "submitted", InstallState.read(app).get("status"));
        assertEquals(1, host.getPackageManager().getPackageInstaller().getAllSessions().size());
        assertFalse(InstallState.prefs(app).contains("pending_path"));
        resume();
        work.drain();
        assertEquals(1, host.getPackageManager().getPackageInstaller().getAllSessions().size());
    }

    @Test public void deniedPermissionWaitsWithoutRepeatedlyOpeningSettings() {
        InstallState.awaitingPermission(app, source.getPath(), hash);
        permission(false);
        resume();
        work.drain();
        assertNull(shadowOf(host).getNextStartedActivity());
        assertEquals("permission_required", InstallState.read(app).get("status"));
        assertTrue(work.tasks.isEmpty());
    }

    @Test public void restoredPreparationRevalidatesBytesBeforeAnySession() throws Exception {
        InstallState.awaitingPermission(app, source.getPath(), hash);
        assertNotNull(InstallState.claimPending(app));
        Files.write(source.toPath(), new byte[]{1, 2, 3});
        permission(true);
        plugin = attachHost();
        resume();
        work.drain();
        assertEquals("failure", InstallState.read(app).get("status"));
        assertTrue(host.getPackageManager().getPackageInstaller().getAllSessions().isEmpty());
        assertFalse(InstallState.prefs(app).contains("pending_path"));
    }

    @Test public void returningWhileThePreviousWorkerIsBusySchedulesOneContinuation() {
        InstallState.awaitingPermission(app, source.getPath(), hash);
        permission(true);
        ((AtomicBoolean) ReflectionHelpers.getStaticField(JimiUpdateNativePlugin.class, "installing")).set(true);
        resume();
        assertTrue(work.tasks.isEmpty());
        ReflectionHelpers.callInstanceMethod(plugin, "releaseInstallLatch");
        shadowOf(Looper.getMainLooper()).idle();
        work.drain();
        assertEquals(InstallState.read(app).toString(), "submitted", InstallState.read(app).get("status"));
        assertEquals(1, host.getPackageManager().getPackageInstaller().getAllSessions().size());
    }

    @Test public void oldPermissionRequestsExpireAndReleaseTheirPrivatePath() {
        InstallState.awaitingPermission(app, source.getPath(), hash);
        InstallState.prefs(app).edit().putLong("pending_at", System.currentTimeMillis() - TimeUnit.HOURS.toMillis(25)).commit();
        permission(true);
        resume();
        work.drain();
        assertEquals("failure", InstallState.read(app).get("status"));
        assertEquals("permission_request_expired", InstallState.read(app).get("reason"));
        assertFalse(InstallState.prefs(app).contains("pending_path"));
        assertEquals(true, InstallState.read(app).get("permission_resume_supported"));
    }
}
