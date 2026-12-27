package com.jimi.updatenative;

import android.Manifest;
import android.animation.ValueAnimator;
import android.app.Activity;
import android.content.*;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.graphics.drawable.ColorDrawable;
import android.os.*;
import android.view.*;
import android.widget.*;
import androidx.activity.ComponentActivity;
import androidx.camera.core.*;
import androidx.camera.lifecycle.ProcessCameraProvider;
import androidx.core.content.ContextCompat;
import androidx.core.graphics.Insets;
import androidx.core.view.ViewCompat;
import androidx.core.view.WindowCompat;
import androidx.core.view.WindowInsetsCompat;
import androidx.core.view.WindowInsetsControllerCompat;
import com.google.common.util.concurrent.ListenableFuture;
import java.lang.ref.WeakReference;
import java.util.Arrays;
import java.util.UUID;
import java.util.concurrent.*;

/** All protected views, including previews, must stay in this window. Losing the window closes it. */
public final class SecureGroupActivity extends ComponentActivity {
    static final int REQUEST_GROUP_WINDOW = 0x4a67;
    static final String EXIT_REASON = "secureGroupExitReason";
    public interface AuthorizedGroups {
        boolean valid(); // A short-lived, device-bound online authorization; must be nonblocking.
        boolean permitsEnrollment();
        View openAfterFaceCheck(Activity activity);
        void release();
    }

    private static final class Grant {
        final String account, nonce = UUID.randomUUID().toString();
        final long created = SystemClock.elapsedRealtime();
        final AuthorizedGroups groups;
        final SecureGroupAppearance appearance;

        Grant(String account, AuthorizedGroups groups, SecureGroupAppearance appearance) {
            this.account = account;
            this.groups = groups;
            this.appearance = appearance;
        }
        void release() { if (groups != null) groups.release(); }
    }

    // Main thread only. Never put a credential, account or a face template into saved state or an Intent.
    private static Grant pending;
    private static WeakReference<SecureGroupActivity> visible = new WeakReference<>(null);
    private static final Handler MAIN = new Handler(Looper.getMainLooper());
    private static final Runnable EXPIRE = () -> {
        Grant expired = pending;
        pending = null;
        if (expired != null) expired.release();
    };

    public static void launch(Activity host, String account, String archiveScope) {
        launch(host, account, archiveScope, null);
    }
    public static void launch(Activity host, String account, String archiveScope, AuthorizedGroups groups) {
        launch(host, account, archiveScope, groups, SecureGroupAppearance.DEFAULT);
    }

    static void launch(Activity host, String account, String archiveScope, AuthorizedGroups groups,
                       SecureGroupAppearance appearance) {
        if (Looper.myLooper() != Looper.getMainLooper()) throw new IllegalStateException("Main thread required");
        if (account == null || account.trim().isEmpty() || archiveScope == null || archiveScope.trim().isEmpty()) {
            if (groups != null) groups.release();
            throw new IllegalArgumentException("缺少账号信息");
        }
        // 启动授权只短暂留在当前进程。Intent 仅携带匹配用的 nonce，onCreate 取走授权后
        // 立即清空 pending。系统重建窗口不能复用旧授权或还原上次显示的聊天控件。
        lockActive();
        pending = new Grant(account, groups, appearance);
        MAIN.postDelayed(EXPIRE, 15000);
        try {
            host.startActivityForResult(new Intent(host, SecureGroupActivity.class)
                    .putExtra("grant", pending.nonce), REQUEST_GROUP_WINDOW);
        } catch (RuntimeException ex) { lockActive(); throw ex; }
    }
    public static void lockActive() {
        if (Looper.myLooper() != Looper.getMainLooper()) throw new IllegalStateException("Main thread required");
        MAIN.removeCallbacks(EXPIRE);
        EXPIRE.run();
        SecureGroupActivity activity = visible.get();
        if (activity != null) activity.lockAndExit();
    }
    /** Close only the revoked device session, including a launch still queued by Android. */
    static void revoke(AuthorizedGroups owner) {
        if (owner == null) return;
        if (Looper.myLooper() != Looper.getMainLooper()) {
            MAIN.postAtFrontOfQueue(() -> revoke(owner));
            return;
        }
        // 撤销通知可能在新窗口打开后才到。分别按会话对象检查仍在排队与已显示的窗口，
        // 只清理属于被撤销授权的那一份，避免无条件关闭用户刚重新验证的窗口。
        if (pending != null && pending.groups == owner) {
            Grant invalid = pending;
            pending = null;
            MAIN.removeCallbacks(EXPIRE);
            invalid.release();
        }
        SecureGroupActivity active = visible.get();
        if (active != null && active.grant != null && active.grant.groups == owner)
            active.exitWithReason("加密群访问授权已结束，请检查连接后重新进入");
    }

    private Grant grant;

    SecureGroupAppearance appearance() {
        return grant == null ? SecureGroupAppearance.DEFAULT : grant.appearance;
    }
    private FrameLayout root;
    private TextView guardStatus;
    private SecureGroupFramingView framing;
    private ProcessCameraProvider provider;
    private boolean meteringRequested;
    private ImageAnalysis analysis;
    private final ExecutorService worker = Executors.newSingleThreadExecutor();
    private volatile boolean closed, observing, revealPending, revealed;
    private volatile boolean unsafe;
    private volatile long lastCheck, lastFrameArrival;
    private long attemptStarted = -1;
    private volatile boolean retryRequired;
    private Button retryButton;
    private final SecureGroupReview review = new SecureGroupReview();
    private volatile long lastEnvironmentFrame;
    // The image's observation time controls visibility; camera and UI work can finish later.
    private static final long REVEAL_FRESHNESS_MS = 1000;
    private static final long MAX_UNVERIFIED_MS = 4000;
    private volatile long monitoringStarted;
    private View pendingContent;
    private boolean waitingForModels;
    private volatile boolean receivedFrame;
    private ValueAnimator fillFade;
    private volatile long fillStartedAt = -1;
    private float previousWindowBrightness;
    private boolean permissionDialog;
    private boolean accepted;
    private boolean focusedOnce;
    // Owned by the single analysis executor.
    private SecureGroupArchive enrollment;
    private SecureGroupVision vision;
    private byte[] template, candidate, bestSample;
    private double bestQuality;
    private long firstSample, lastCapture = -1;
    private static final long MAX_SAMPLE_GAP_MS = 1500;
    private int goodSamples;
    // Only count separate, live frontal samples against an existing enrollment.
    private long firstFrontalMismatch = -1;
    private static final long CONFIRM_MISMATCH_MS = 400;
    private String lastPrompt;
    private String lastCaptureProblem;
    private SecureGroupFramingView.Guide lastGuide;
    private long darkSince = -1;
    private boolean fillRequested;

    @Override protected void onCreate(Bundle state) {
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_SECURE);
        super.onCreate(null); // Never restore decrypted widgets or a previous authorization.
        if (Build.VERSION.SDK_INT >= 33) setRecentsScreenshotEnabled(false);
        root = new FrameLayout(this);
        root.setSaveFromParentEnabled(false);
        root.setSaveEnabled(false);
        root.setBackgroundColor(Color.BLACK);
        WindowCompat.setDecorFitsSystemWindows(getWindow(), false);
        getWindow().setStatusBarColor(Color.BLACK);
        // 这个受保护窗口独立处理系统栏、屏幕开孔和键盘区域。调整标题高度时先查根容器
        // 已应用的安全边距，子页不应再按固定状态栏高度补一层。
        ViewCompat.setOnApplyWindowInsetsListener(root, (view, insets) -> {
            Insets safe = insets.getInsets(WindowInsetsCompat.Type.systemBars()
                    | WindowInsetsCompat.Type.displayCutout() | WindowInsetsCompat.Type.ime());
            // The outer content view has independent padding for the camera fill light.
            view.setPadding(safe.left, safe.top, safe.right, safe.bottom);
            return insets;
        });
        setContentView(root);
        WindowCompat.getInsetsController(getWindow(), root).setAppearanceLightStatusBars(false);
        View container = findViewById(android.R.id.content);
        if (Build.VERSION.SDK_INT >= 26) container.setImportantForAutofill(View.IMPORTANT_FOR_AUTOFILL_NO_EXCLUDE_DESCENDANTS);
        if (Build.VERSION.SDK_INT >= 29) container.setImportantForContentCapture(View.IMPORTANT_FOR_CONTENT_CAPTURE_NO_EXCLUDE_DESCENDANTS);
        String nonce = getIntent().getStringExtra("grant");
        if (state != null || pending == null || !pending.nonce.equals(nonce) ||
                SystemClock.elapsedRealtime()-pending.created >= 15000) { lockAndExit(); return; }
        grant = pending;
        pending = null;
        MAIN.removeCallbacks(EXPIRE);
        visible = new WeakReference<>(this);
        if (Build.VERSION.SDK_INT >= 31) {
            try { getWindow().setHideOverlayWindows(true); }
            catch (SecurityException denied) { lockAndExit(); return; }
        }
        if (!authorized()) {
            message("当前设备尚未获得加密群访问授权", "返回", this::lockAndExit);
            return;
        }
        message("请正对前置摄像头，稍等片刻即可。首次使用会在本机加密保存人脸特征，以后进入时核对。看群时前摄只检查观看人数和其他手机。", "继续", this::begin);
    }

    private TextView message(String text, String label, Runnable action) {
        root.removeAllViews();
        LinearLayout box = new LinearLayout(this);
        box.setGravity(Gravity.CENTER);
        box.setPadding(48,32,48,32);
        box.setOrientation(LinearLayout.VERTICAL);
        if (framing != null) {
            android.util.DisplayMetrics metrics = getResources().getDisplayMetrics();
            int height = Math.min(Math.round(376 * metrics.density), Math.round(metrics.heightPixels * .46f));
            LinearLayout.LayoutParams size = new LinearLayout.LayoutParams(-1, height);
            size.bottomMargin = Math.round(12 * metrics.density);
            box.addView(framing, size);
        }
        TextView status = new TextView(this);
        status.setText(text); status.setTextColor(Color.WHITE); status.setTextSize(18);
        status.setGravity(Gravity.CENTER);
        if (framing != null) status.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        box.addView(status);
        if (framing != null) {
            retryButton = new Button(this);
            retryButton.setText("重新采集");
            retryButton.setVisibility(View.GONE);
            retryButton.setOnClickListener(v -> retryCapture());
            box.addView(retryButton);
        }
        if (label != null) {
            Button button = new Button(this); button.setText(label); button.setOnClickListener(v -> action.run());
            box.addView(button);
        }
        root.addView(box, new FrameLayout.LayoutParams(-1,-1));
        return status;
    }

    private boolean authorized() { return grant != null && grant.groups != null && grant.groups.valid(); }

    private void failCheck(String reason) {
        unsafe = true;
        MAIN.postAtFrontOfQueue(() -> exitWithReason(reason));
    }

    private void exitWithReason(String reason) {
        if (closed) return;
        setResult(Activity.RESULT_FIRST_USER, new Intent().putExtra(EXIT_REASON, reason));
        lockAndExit();
    }

    private void begin() {
        if (accepted || closed || !authorized()) { lockAndExit(); return; }
        accepted = true;
        if (checkSelfPermission(Manifest.permission.CAMERA) != PackageManager.PERMISSION_GRANTED) {
            permissionDialog = true;
            requestPermissions(new String[]{Manifest.permission.CAMERA}, 4021);
        } else startGuard();
    }
    @Override public void onRequestPermissionsResult(int code, String[] permissions, int[] results) {
        super.onRequestPermissionsResult(code,permissions,results);
        if (code != 4021 || !permissionDialog) return;
        permissionDialog = false;
        if (closed || results.length != 1 || results[0] != PackageManager.PERMISSION_GRANTED) {
            exitWithReason("加密群需要前置摄像头权限，请在应用权限中允许使用相机"); return;
        }
        startGuard();
    }
    private void startGuard() {
        framing = new SecureGroupFramingView(this);
        guardStatus = message("正在准备本机人脸核验…", "返回", this::lockAndExit);
        waitingForModels = true;
        lastCheck = SystemClock.elapsedRealtime();
        MAIN.post(watchdog);
        worker.execute(() -> {
            if (closed || unsafe) return;
            try {
                enrollment = SecureGroupArchive.openEnrollment(this, grant.account);
                template = enrollment.get("sface-int8-v1");
                if (template != null && !SecureGroupVision.matches(template, template)) {
                    failCheck("本机保存的人脸资料无法读取，请检查账号和设备"); return;
                }
                if (template == null && !grant.groups.permitsEnrollment()) {
                    failCheck("当前设备无法录入人脸，请重新验证账号"); return;
                }
            } catch (Exception | LinkageError ex) {
                failCheck("无法打开本机的人脸核验数据，请解锁手机后重试"); return;
            }
            if (closed || unsafe) return;
            try {
                vision = new SecureGroupVision(getAssets());
                MAIN.post(this::openCamera);
            } catch (Exception | LinkageError ex) {
                failCheck("本机人脸核验模型加载失败，请重新打开加密群");
            }
        });
    }

    private void openCamera() {
        if (closed || unsafe) return;
        if (!authorized()) { exitWithReason("本次访问授权已失效，请重新进入加密群"); return; }
        waitingForModels = false;
        guardStatus.setText(entryInstruction("正在打开前置摄像头…"));
        lastCheck = SystemClock.elapsedRealtime();
        try {
            ListenableFuture<ProcessCameraProvider> future = ProcessCameraProvider.getInstance(this);
            future.addListener(() -> {
                if (closed || unsafe) return;
                try {
                    bindCamera(future.get());
                } catch (Exception | LinkageError ex) {
                    exitWithReason("无法启动前置摄像头，请检查相机权限和占用情况");
                }
            }, ContextCompat.getMainExecutor(this));
        } catch (RuntimeException | LinkageError ex) {
            exitWithReason("无法启动前置摄像头，请检查相机权限和占用情况");
        }
    }

    private void bindCamera(ProcessCameraProvider cameraProvider) {
        provider = cameraProvider;
        analysis = new ImageAnalysis.Builder()
                .setTargetResolution(new android.util.Size(640,480))
                .setTargetRotation(getWindowManager().getDefaultDisplay().getRotation())
                .setOutputImageFormat(ImageAnalysis.OUTPUT_IMAGE_FORMAT_RGBA_8888)
                .setBackpressureStrategy(ImageAnalysis.STRATEGY_KEEP_ONLY_LATEST).build();
        analysis.setAnalyzer(worker, this::inspect);
        Camera camera = provider.bindToLifecycle(this,CameraSelector.DEFAULT_FRONT_CAMERA,analysis);
        camera.getCameraInfo().getCameraState().observe(this, cameraState -> {
            if (cameraState.getError() != null ||
                    (observing && cameraState.getType() != CameraState.Type.OPEN)) {
                exitWithReason("前置摄像头已中断，请关闭占用相机的应用后重试");
            } else if (cameraState.getType() == CameraState.Type.OPEN && !closed && !unsafe && !meteringRequested) {
                meteringRequested = true;
                requestCenterMetering(camera);
            }
        });
    }

    /** Meter once where the face guide is drawn. Rotation and selfie mirroring preserve its center. */
    static void requestCenterMetering(Camera camera) {
        try {
            MeteringPoint center = new SurfaceOrientedMeteringPointFactory(1f, 1f).createPoint(.5f, .5f, .25f);
            CameraInfo info = camera.getCameraInfo();
            int mode = 0;
            // A combined capability probe reports success when only one region is supported.
            for (int candidate : new int[]{FocusMeteringAction.FLAG_AE, FocusMeteringAction.FLAG_AF}) {
                if (info.isFocusMeteringSupported(new FocusMeteringAction.Builder(center, candidate).build()))
                    mode |= candidate;
            }
            if (mode == 0) return;
            // CameraX restores default regions and continuous AF after the short startup period.
            FocusMeteringAction action = new FocusMeteringAction.Builder(center, mode)
                    .setAutoCancelDuration(3, TimeUnit.SECONDS).build();
            camera.getCameraControl().startFocusAndMetering(action);
        } catch (RuntimeException | LinkageError unsupported) {
            // The device can still run its standard automatic camera controls.
        }
    }

    private final Runnable watchdog = new Runnable() {
        @Override public void run() {
            if (closed || unsafe) return;
            if (!authorized()) { exitWithReason("本次访问授权已失效，请重新进入加密群"); return; }
            boolean viewing = revealed || revealPending;
            long limit = viewing ? MAX_UNVERIFIED_MS : waitingForModels ? 45000 : 15000;
            long now = SystemClock.elapsedRealtime();
            long heartbeat = viewing ? lastEnvironmentFrame : receivedFrame ? lastFrameArrival : lastCheck;
            if (now - heartbeat >= limit) {
                String reason = waitingForModels ? "本机人脸核验准备超时，请重新进入加密群"
                        : receivedFrame ? "前置摄像头画面已中断，请重新进入加密群"
                        : "前置摄像头没有返回画面，请检查系统相机开关和占用情况";
                exitWithReason(reason); return;
            }
            long unsettled = review.unsettledSince;
            if (viewing && (now - Math.max(monitoringStarted, lastCheck) >= MAX_UNVERIFIED_MS
                    || (unsettled >= 0 && now - unsettled >= MAX_UNVERIFIED_MS))) {
                exitWithReason("暂时无法确认观看环境，请重新进入"); return;
            }
            MAIN.postDelayed(this, 100);
        }
    };

    private void inspect(ImageProxy frame) {
        byte[] sample = null;
        try {
            if (closed || unsafe) return;
            if (!authorized()) { failCheck("本次访问授权已失效，请重新进入加密群"); return; }
            long now = SystemClock.elapsedRealtime();
            lastFrameArrival = now;
            if (!receivedFrame) {
                attemptStarted = lastCheck = now;
                receivedFrame = true;
                prompt("请将整张脸放入椭圆框，正对屏幕");
            }
            long capture = frame.getImageInfo().getTimestamp();
            if (capture <= lastCapture) { failCheck("前置摄像头画面已中断，请重试"); return; }
            lastCapture = capture;
            if (retryRequired) return;
            if (entryExpired(now)) {
                pauseForRetry("没拍清，点一下重新采集");
                return;
            }
            boolean checkingEntry = !revealed && !revealPending;
            sample = vision.inspect(frame, checkingEntry, checkingEntry ? framing : null);
            if (closed) return;
            if (!revealed && !revealPending && considerFillLight(vision.needsFillLight(), now) && sample != null) {
                // Keep the vault locked. Do not enroll or compare a first sample from
                // before the screen actually illuminated the user and exposure settled.
                vision.discardWarmupTracking();
                prompt("正在调整前摄曝光，请保持正对屏幕");
                return;
            }
            if (sample == null) {
                rejectedFrame(vision.guidance(), vision.issue(), now);
            } else acceptedFrame(sample, vision.yaw, now);
            if (!revealed && !revealPending && goodSamples == 0) vision.discardWarmupTracking();
        } catch (Exception | LinkageError ex) { failCheck("无法处理摄像头画面，请重新打开加密群"); }
        finally {
            if (sample != null) Arrays.fill(sample, (byte)0);
            frame.close();
        }
    }

    private boolean entryExpired(long now) {
        return !revealed && !revealPending && !retryRequired && attemptStarted >= 0
                && now - attemptStarted >= 15000;
    }

    private void resetSamples() {
        if (candidate != null) Arrays.fill(candidate, (byte)0);
        if (bestSample != null) Arrays.fill(bestSample, (byte)0);
        candidate = null;
        bestSample = null;
        bestQuality = Double.NEGATIVE_INFINITY;
        firstSample = 0;
        goodSamples = 0;
        if (vision != null) vision.discardWarmupTracking();
    }

    // Only the camera worker advances or restarts a capture attempt.
    private void pauseForRetry(String reason) {
        retryRequired = true;
        resetSamples();
        firstFrontalMismatch = -1;
        review.reset();
        String instruction = entryInstruction(lastCaptureProblem == null
                ? reason : lastCaptureProblem + "\n调整后点一下重新采集");
        MAIN.post(() -> {
            if (closed || unsafe || !retryRequired) return;
            framing.stop();
            guardStatus.setText(instruction);
            if (retryButton != null) retryButton.setVisibility(View.VISIBLE);
        });
    }

    private void retryCapture() {
        if (closed || unsafe || !retryRequired) return;
        if (!authorized()) { exitWithReason("本次访问授权已失效，请重新进入加密群"); return; }
        if (retryButton != null) retryButton.setVisibility(View.GONE);
        ViewGroup parent = (ViewGroup)framing.getParent();
        SecureGroupFramingView fresh = new SecureGroupFramingView(this);
        if (parent != null) {
            int index = parent.indexOfChild(framing);
            ViewGroup.LayoutParams layout = framing.getLayoutParams();
            parent.removeView(framing);
            parent.addView(fresh, index, layout);
        }
        framing = fresh;
        worker.execute(() -> {
            if (closed || unsafe || !retryRequired) return;
            attemptStarted = SystemClock.elapsedRealtime();
            lastPrompt = null;
            lastCaptureProblem = null;
            retryRequired = false;
            prompt("请正对镜头，正在自动采集");
        });
    }

    private void entryMismatch(long now) {
        resetSamples();
        if (template == null) {
            // Enrollment has no prior identity to compare against. Never save the mismatching
            // frame, relabel it as the candidate, or keep any step from the previous person.
            captureProblem("这次采集的面部特征不稳定，请正对镜头重新录入");
            return;
        }
        if (firstFrontalMismatch < 0 || now - firstFrontalMismatch > MAX_SAMPLE_GAP_MS) firstFrontalMismatch = now;
        else if (now - firstFrontalMismatch >= CONFIRM_MISMATCH_MS) {
            failCheck("连续核验均未匹配本机已录入的人脸，请由本人重试"); return;
        }
        captureProblem("请正对镜头并保持片刻，正在重新核验");
    }

    private void rejectedFrame(String reason, SecureGroupVision.Issue issue, long now) {
        if (issue == SecureGroupVision.Issue.CAMERA) { failCheck(reason); return; }
        if (retryRequired) return;
        boolean viewing = revealed || revealPending;
        if (viewing) lastEnvironmentFrame = SystemClock.elapsedRealtime();
        boolean confirmed = review.observe(issue, now);
        if (confirmed) {
            if (viewing) { failCheck(reason); return; }
            resetSamples();
            firstFrontalMismatch = -1;
            captureProblem(reason);
            return;
        }
        if (viewing) return;
        if (goodSamples > 0 && now - lastCheck > MAX_SAMPLE_GAP_MS) resetSamples();
        captureProblem(issue == SecureGroupVision.Issue.QUALITY || issue == SecureGroupVision.Issue.NO_FACE
                ? reason : "正在重新采样，请保持手机平稳");
    }

    private void acceptedFrame(byte[] sample, double yaw, long now) throws java.security.GeneralSecurityException, java.io.IOException {
        if (closed || unsafe || retryRequired) return;
        if (revealed || revealPending) {
            lastEnvironmentFrame = SystemClock.elapsedRealtime();
            if (!review.clearFrame(now)) return;
            lastCheck = now;
            if (revealPending) MAIN.post(this::reveal);
            return;
        }
        review.reset();
        if (!SecureGroupVision.isFrontal(yaw)) {
            captureProblem("请自然正对镜头"); return;
        }
        if (sample.length == 0 || !SecureGroupVision.matches(sample, sample)) {
            captureProblem("暂时没拍清，请正对镜头并保持片刻"); return;
        }
        if (goodSamples > 0 && now - lastCheck > MAX_SAMPLE_GAP_MS) resetSamples();
        byte[] reference = template != null ? template : candidate;
        if (reference != null && !SecureGroupVision.matches(reference, sample)) {
            entryMismatch(now); return;
        }
        firstFrontalMismatch = -1;
        lastCaptureProblem = null;
        if (goodSamples > 0 && now - lastCheck < 150) return;
        if (goodSamples == 0) firstSample = now;
        if (template == null) {
            // The first face anchors the entire attempt; replacing the best-quality sample
            // must never move the comparison target from person to person.
            if (candidate == null) candidate = sample.clone();
            double quality = vision == null ? 0 : vision.sampleQuality();
            if (bestSample == null || quality > bestQuality) {
                if (bestSample != null) Arrays.fill(bestSample, (byte)0);
                bestSample = sample.clone();
                bestQuality = quality;
            }
        }
        goodSamples++;
        observing = true;
        lastCheck = now;
        if (goodSamples < 3 || now - firstSample < 450) {
            prompt("已找到正脸，正在核验，请保持片刻", SecureGroupFramingView.Guide.HOLD);
            return;
        }
        if (template == null) {
            synchronized (this) {
                if (closed || unsafe) return;
                if (!authorized() || !grant.groups.permitsEnrollment()) {
                    failCheck("本次访问授权已失效，请重新进入加密群"); return;
                }
                try {
                    if (!enrollment.putIfAbsent("sface-int8-v1", bestSample)) {
                        failCheck("本机已有此账号的人脸资料，请重新进入核验"); return;
                    }
                } catch (java.security.GeneralSecurityException | java.io.IOException | RuntimeException ex) {
                    failCheck("未能加密保存本机人脸资料，请检查存储空间和设备解锁状态后重试"); return;
                }
            }
        }
        // The stored template remains in the account's encrypted enrollment archive.
        // No embeddings are used while viewing groups.
        if (template != null) Arrays.fill(template, (byte)0);
        template = null;
        resetSamples();
        // Start the monitoring deadline after enrollment storage. Opening still requires
        // a fresh camera observation, even if Keystore took a long time to return.
        monitoringStarted = SystemClock.elapsedRealtime();
        lastEnvironmentFrame = monitoringStarted;
        revealPending = true;
        MAIN.post(this::reveal);
    }

    /** Gives auto-exposure a moment before the first identity sample, never during active monitoring. */
    private boolean considerFillLight(boolean dark, long now) {
        if (!fillRequested) {
            if (!dark) { darkSince = -1; return false; }
            if (darkSince < 0) darkSince = now;
            if (now - darkSince >= 700) {
                fillRequested = true;
                MAIN.post(this::enableFillLight);
            }
        }
        long litAt = fillStartedAt;
        return goodSamples == 0 && (litAt < 0 || now - litAt < 800);
    }

    private void enableFillLight() {
        if (closed || unsafe || fillFade != null || !authorized()) return;
        // Reserve the rim on the window's content parent. Even a full-window photo
        // stays inside it, and the light never overlays the camera pixels or buttons.
        ViewGroup content = findViewById(android.R.id.content);
        float density = getResources().getDisplayMetrics().density;
        int side = Math.round(20 * density), edge = Math.round(8 * density);
        ColorDrawable light = new ColorDrawable(Color.BLACK);
        content.setBackground(light);
        content.setPadding(content.getPaddingLeft() + side, content.getPaddingTop() + edge,
                content.getPaddingRight() + side, content.getPaddingBottom() + edge);
        WindowManager.LayoutParams attrs = getWindow().getAttributes();
        previousWindowBrightness = attrs.screenBrightness;
        attrs.screenBrightness = Math.max(.85f, previousWindowBrightness);
        getWindow().setAttributes(attrs);
        fillFade = ValueAnimator.ofArgb(Color.BLACK, Color.rgb(255, 246, 234));
        fillFade.setDuration(600);
        fillFade.addUpdateListener(anim -> light.setColor((int)anim.getAnimatedValue()));
        fillStartedAt = SystemClock.elapsedRealtime();
        fillFade.start();
    }

    private void prompt(String text) {
        prompt(text, SecureGroupFramingView.Guide.ALIGN);
    }

    private void captureProblem(String hint) {
        lastCaptureProblem = hint;
        prompt(hint);
    }

    private String entryInstruction(String hint) {
        return (template == null ? "首次录入人脸" : "核验本机已录入的人脸") + "\n" + hint;
    }

    private void prompt(String text, SecureGroupFramingView.Guide guide) {
        if (guide == lastGuide && text.equals(lastPrompt)) return;
        lastPrompt = text;
        lastGuide = guide;
        String instruction = entryInstruction(text);
        MAIN.post(() -> {
            if (!closed && !unsafe && !revealed && !retryRequired) {
                framing.setGuide(guide);
                guardStatus.setText(instruction);
            }
        });
    }
    // 创建群列表与真正展示是两个时刻。构建视图的间隙可能失去焦点或收到授权撤销，
    // 挂载前仍要复查。pendingContent 在此期间不应提前加入可见的视图树。
    private void reveal() {
        if (closed || revealed || unsafe) return;
        if (!authorized()) { exitWithReason("本次访问授权已失效，请重新进入加密群"); return; }
        if (!revealPending || !hasWindowFocus()) {
            exitWithReason("本次核验已中断，请重新进入加密群"); return;
        }
        if (!environmentReady()) return;
        try {
            if (pendingContent == null) pendingContent = grant.groups.openAfterFaceCheck(this);
            // Preparing the view can overlap a rejected frame on the camera worker.
            if (closed || unsafe) return;
            if (!authorized()) { exitWithReason("本次访问授权已失效，请重新进入加密群"); return; }
            if (!hasWindowFocus()) { exitWithReason("本次核验已中断，请重新进入加密群"); return; }
            if (pendingContent == null) { exitWithReason("人脸核验已通过，但加密群列表未能打开，请重试"); return; }
            if (!environmentReady()) return;
            pendingContent.setSaveFromParentEnabled(false);
            framing.stop();
            SecureGroupAppearance appearance = appearance();
            root.setBackgroundColor(appearance.bg);
            getWindow().setStatusBarColor(appearance.bg);
            getWindow().setNavigationBarColor(appearance.bg);
            WindowInsetsControllerCompat bars = WindowCompat.getInsetsController(getWindow(), root);
            bars.setAppearanceLightStatusBars(!appearance.dark);
            bars.setAppearanceLightNavigationBars(!appearance.dark);
            root.removeAllViews();
            guardStatus = null;
            root.addView(pendingContent);
            pendingContent = null;
            revealed = true;
            revealPending = false;
        } catch (RuntimeException ex) {
            if (!closed && !unsafe) exitWithReason("人脸核验已通过，但加密群列表未能打开，请重试");
        }
    }

    private boolean environmentReady() {
        return review.unsettledSince < 0 && SystemClock.elapsedRealtime() - lastCheck < REVEAL_FRESHNESS_MS;
    }

    @Override public void onWindowFocusChanged(boolean focus) {
        super.onWindowFocusChanged(focus);
        if (focus) focusedOnce = true;
        else if (focusedOnce && !permissionDialog) lockOnInterruption();
    }
    @Override protected void onPause() {
        if (!permissionDialog) lockOnInterruption();
        super.onPause();
    }
    private void lockOnInterruption() {
        if (accepted && !isFinishing())
            exitWithReason("加密群窗口已失去焦点，已保护内容。请回到应用后重新进入。");
        else lockAndExit();
    }
    @Override protected void onStop() {
        // Some permission controllers cover the whole activity during the first camera request.
        if (!permissionDialog) lockAndExit();
        super.onStop();
    }
    @Override protected void onSaveInstanceState(Bundle outState) { /* Ephemeral session; restore locked. */ }
    @Override protected void onDestroy() { lockAndExit(); super.onDestroy(); }

    // 失焦、中止和销毁都可能到达这里。先隐藏整个内容树并标记已关闭，再取消回调、
    // 释放本次访问授权。退出查看窗口和注销登录账号的归档清理属于不同生命周期。
    private void lockAndExit() {
        if (closed) return;
        unsafe = true;
        ViewGroup content = root == null ? null : findViewById(android.R.id.content);
        if (content != null) content.setVisibility(View.INVISIBLE);
        synchronized (this) { closed = true; }
        if (fillFade != null) {
            fillFade.removeAllUpdateListeners();
            fillFade.cancel();
            fillFade = null;
            WindowManager.LayoutParams attrs = getWindow().getAttributes();
            attrs.screenBrightness = previousWindowBrightness;
            getWindow().setAttributes(attrs);
        }
        if (framing != null) framing.stop();
        pendingContent = null;
        if (root != null) {
            // Hide the entire window content first, including an in-window attachment overlay.
            if (content != null) {
                content.removeAllViews();
            }
            root.removeAllViews();
        }
        MAIN.removeCallbacks(watchdog);
        if (visible.get() == this) visible.clear();
        if (analysis != null) {
            analysis.clearAnalyzer();
            if (provider != null) provider.unbind(analysis);
        }
        if (grant != null) grant.release();
        worker.execute(() -> {
            resetSamples();
            if (template != null) Arrays.fill(template,(byte)0);
            if (enrollment != null) enrollment.close();
            vision = null;
        });
        worker.shutdown();
        if (!isFinishing()) finish();
    }
}
