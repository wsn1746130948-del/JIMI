package dev.wired.ultra;

import android.Manifest;
import android.app.Activity;
import android.content.ContentResolver;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.hardware.camera2.CameraAccessException;
import android.hardware.camera2.CameraCharacteristics;
import android.hardware.camera2.CameraManager;
import android.media.AudioManager;
import android.net.Uri;
import android.os.Handler;
import android.os.HandlerThread;
import android.os.Looper;
import android.provider.Settings;

import java.util.HashMap;
import java.util.Map;

import io.flutter.plugin.common.MethodChannel;

/** Explicit, foreground-only desktop actions. Never accept a setting key from Dart. */
final class RigControls {
    private final Activity activity;
    private final Handler main = new Handler(Looper.getMainLooper());
    private volatile Torch pending;
    private boolean closed;

    RigControls(Activity activity) { this.activity = activity; }

    private static Map<String, Object> reply(boolean ok, String message) {
        Map<String, Object> data = new HashMap<>();
        data.put("ok", ok);
        data.put("message", message);
        return data;
    }

    private boolean active() {
        return !closed && !activity.isFinishing() && !activity.isDestroyed() && activity.hasWindowFocus();
    }

    void run(String target, String operation, Integer value, MethodChannel.Result result) {
        Map<String, Object> data;
        boolean adjust = "up".equals(operation) || "down".equals(operation);
        boolean level = "brightness".equals(target) || "volume".equals(target);
        if (!active()) {
            data = reply(false, "请在 Jimi 桌面上操作。");
        } else if (target == null || operation == null ||
                (value != null && (!level || value < 0 || value > 100 ||
                        !(adjust && value > 0 || "set".equals(operation)))) ||
                ("set".equals(operation) && value == null)) {
            data = reply(false, "请指定 0 到 100 之间的百分比。");
        } else {
            try {
                switch (target) {
                    case "torch":
                        if (!operation.matches("on|off|toggle|query")) {
                            data = reply(false, "请说打开手电筒或关闭手电筒。");
                        } else if (pending != null) {
                            data = reply(false, "正在确认手电筒状态，请稍后再试。");
                        } else if (activity.checkSelfPermission(Manifest.permission.CAMERA)
                                != PackageManager.PERMISSION_GRANTED) {
                            if (!"query".equals(operation))
                                activity.requestPermissions(new String[]{Manifest.permission.CAMERA}, 5045);
                            data = reply(false, "手电筒需要相机权限。允许后请再试一次。");
                        } else {
                            pending = new Torch(operation, result);
                            pending.start();
                            return;
                        }
                        break;
                    case "volume":
                        data = volume(operation, value);
                        break;
                    case "brightness": case "rotation":
                        data = display(target, operation, value);
                        break;
                    default:
                        data = reply(false, "这项操作暂不支持。");
                }
            } catch (RuntimeException denied) {
                data = reply(false, "无法确认操作结果，请检查系统权限和设备状态。");
            }
        }
        result.success(data);
    }

    void close() {
        closed = true;
        if (pending != null) pending.finish(reply(false, "桌面已关闭。"));
    }

    // Work on the device's discrete scale so that a small nudge always moves at least one step.
    private static int desired(int current, int maximum, String op, Integer value, int step) {
        if ("set".equals(op)) return Math.round(maximum * value / 100f);
        if (value != null) step = Math.max(1, Math.round(maximum * value / 100f));
        return Math.max(0, Math.min(maximum, current + ("up".equals(op) ? step : -step)));
    }

    private Map<String, Object> volume(String op, Integer value) {
        AudioManager audio = activity.getSystemService(AudioManager.class);
        int stream = AudioManager.STREAM_MUSIC;
        int maximum = audio.getStreamMaxVolume(stream);
        if (maximum <= 0 || (!op.equals("query") && audio.isVolumeFixed()))
            return reply(false, "当前音频设备不支持调节媒体音量。");
        int wanted = -1;
        switch (op) {
            case "query": break;
            case "mute": case "unmute":
                audio.adjustStreamVolume(stream, op.equals("mute") ? AudioManager.ADJUST_MUTE
                        : AudioManager.ADJUST_UNMUTE, 0);
                break;
            case "up": case "down": case "set":
                wanted = desired(audio.getStreamVolume(stream), maximum, op, value, 1);
                audio.setStreamVolume(stream, wanted, 0);
                break;
            default: return reply(false, "请指定媒体音量。");
        }
        int actual = audio.getStreamVolume(stream);
        boolean muted = audio.isStreamMute(stream);
        int percent = Math.round(100f * actual / maximum);
        boolean ok = (wanted < 0 || actual == wanted) && !(muted && wanted > 0)
                && (!op.equals("mute") || muted) && (!op.equals("unmute") || !muted);
        Map<String, Object> data = reply(ok, (ok ? "" : "系统未按要求调整。") +
                (muted ? "媒体已静音。" : "媒体音量 " + percent + "%。"));
        data.put("value", percent);
        data.put("enabled", !muted);
        return data;
    }

    // LineageOS 20 uses the Android SettingsLib HLG slider. Raw Settings
    // levels 1..255 are linear light, not percentages of the visible track.
    private static int screenPercent(int raw) {
        double light = 12.0 * (Math.max(1, Math.min(raw, 255)) - 1) / 254;
        double slider = light <= 1 ? 0.5 * Math.sqrt(light)
                : 0.17883277 * Math.log(light - 0.28466892) + 0.55991073;
        return (int) Math.round(100 * slider);
    }

    private static int screenLevel(int percent) {
        double slider = percent / 100.0;
        double light = slider <= 0.5 ? 4 * slider * slider
                : Math.exp((slider - 0.55991073) / 0.17883277) + 0.28466892;
        return 1 + (int) Math.round(254 * Math.min(1, light / 12));
    }

    private Map<String, Object> display(String target, String op, Integer value) {
        boolean rotate = target.equals("rotation");
        if (!op.matches(rotate ? "on|off|query" : "up|down|set|query|auto|manual"))
            return reply(false, "暂不支持这项显示设置。");
        boolean query = op.equals("query");
        if (!query && !Settings.System.canWrite(activity)) {
            activity.startActivity(new Intent(Settings.ACTION_MANAGE_WRITE_SETTINGS,
                    Uri.parse("package:" + activity.getPackageName())));
            return reply(false, "请允许 Jimi 修改系统设置，返回后再说一次。");
        }
        ContentResolver resolver = activity.getContentResolver();
        String mode = rotate ? Settings.System.ACCELEROMETER_ROTATION : Settings.System.SCREEN_BRIGHTNESS_MODE;
        int before = Settings.System.getInt(resolver, mode, -1);
        if (before < 0) return reply(false, "无法读取系统显示设置。");
        boolean adjust = !rotate && op.matches("up|down|set");
        // A user correction in automatic mode should train Android's current
        // lux point. Only an explicit mode command may disable adaptation.
        int wanted = query || adjust ? before : (op.equals("on") || op.equals("auto") ? 1 : 0);
        int current = rotate ? 0 : Settings.System.getInt(resolver, Settings.System.SCREEN_BRIGHTNESS, -1);
        if (current < 0) return reply(false, "无法读取屏幕亮度。");
        int next = current;
        if (adjust) {
            next = screenLevel(desired(screenPercent(current), 100, op, value, 8));
            // At the dim end multiple slider positions map to one hardware step.
            if ("up".equals(op)) next = Math.min(255, Math.max(current + 1, next));
            if ("down".equals(op)) next = Math.max(1, Math.min(current - 1, next));
        }
        if (before != wanted && !Settings.System.putInt(resolver, mode, wanted))
            return reply(false, "系统没有接受本次显示设置。");
        if (adjust && current != next &&
                !Settings.System.putInt(resolver, Settings.System.SCREEN_BRIGHTNESS, next)) {
            return reply(false, "系统没有接受本次亮度调整。");
        }
        int actual = Settings.System.getInt(resolver, mode, -1);
        if (actual != wanted) return reply(false, "显示模式没有按要求改变，请检查系统设置。");
        Map<String, Object> data;
        if (rotate) {
            data = reply(true, actual == 1 ? "自动旋转已开启。" : "自动旋转已关闭。");
        } else {
            int saved = Settings.System.getInt(resolver, Settings.System.SCREEN_BRIGHTNESS, -1);
            if (saved < 0) return reply(false, "无法确认屏幕亮度。");
            int percent = screenPercent(saved);
            boolean ok = !adjust || saved == next;
            data = reply(ok, (ok ? "" : "系统未按要求调整。") +
                    "亮度 " + percent + "%" + (actual == 1 ? "（自动）" : "（手动）"));
            data.put("value", percent);
        }
        data.put("enabled", actual == 1);
        return data;
    }

    // Use one short-lived worker for discovery and camera service IPC. The first
    // matching callback supplies the real initial state, including external changes.
    private final class Torch extends CameraManager.TorchCallback {
        private final String operation;
        private final MethodChannel.Result result;
        private final HandlerThread thread = new HandlerThread("rig-torch");
        private final Runnable timeout = () -> finish(reply(false, "无法确认手电筒状态，请查看系统快捷开关。"));
        private Handler worker;
        private CameraManager manager;
        private String id;
        private Boolean wanted;

        Torch(String operation, MethodChannel.Result result) {
            this.operation = operation;
            this.result = result;
        }

        void start() {
            thread.start();
            worker = new Handler(thread.getLooper());
            main.postDelayed(timeout, 3500);
            worker.post(() -> {
                try {
                    manager = activity.getSystemService(CameraManager.class);
                    for (String camera : manager.getCameraIdList()) {
                        CameraCharacteristics c = manager.getCameraCharacteristics(camera);
                        if (Boolean.TRUE.equals(c.get(CameraCharacteristics.FLASH_INFO_AVAILABLE))
                                && Integer.valueOf(CameraCharacteristics.LENS_FACING_BACK)
                                    .equals(c.get(CameraCharacteristics.LENS_FACING))) {
                            id = camera;
                            manager.registerTorchCallback(this, worker);
                            return;
                        }
                    }
                    report(reply(false, "没有找到可用的后置闪光灯。"));
                } catch (CameraAccessException | RuntimeException unavailable) {
                    report(reply(false, "无法访问闪光灯，请检查相机权限和占用情况。"));
                }
            });
        }

        @Override public void onTorchModeUnavailable(String camera) {
            if (camera.equals(id)) report(reply(false, "手电筒暂不可用，请检查相机是否被占用。"));
        }

        @Override public void onTorchModeChanged(String camera, boolean enabled) {
            if (!camera.equals(id) || pending != this) return;
            if (wanted == null) {
                wanted = operation.equals("query") ? enabled :
                        operation.equals("toggle") ? !enabled : operation.equals("on");
                if (enabled != wanted) {
                    main.post(() -> {
                        if (pending != this) return;
                        if (!active()) {
                            finish(reply(false, "请回到桌面后重试。"));
                            return;
                        }
                        worker.post(() -> {
                            if (pending != this) return;
                            try {
                                manager.setTorchMode(id, wanted);
                            } catch (CameraAccessException | RuntimeException unavailable) {
                                report(reply(false, "未能切换手电筒，请检查相机权限和占用情况。"));
                            }
                        });
                    });
                }
            }
            if (enabled == wanted) {
                Map<String, Object> data = reply(true, enabled ? "手电筒已开启。" : "手电筒已关闭。");
                data.put("enabled", enabled);
                report(data);
            }
        }

        private void report(Map<String, Object> data) { main.post(() -> finish(data)); }

        private void finish(Map<String, Object> data) {
            if (pending != this) return;
            pending = null;
            main.removeCallbacks(timeout);
            worker.post(() -> {
                try {
                    if (manager != null) manager.unregisterTorchCallback(this);
                } finally {
                    thread.quitSafely();
                }
            });
            result.success(data);
        }
    }
}
