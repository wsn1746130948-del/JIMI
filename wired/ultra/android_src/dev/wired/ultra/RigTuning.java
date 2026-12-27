package dev.wired.ultra;

import android.app.Activity;
import android.content.ContentResolver;
import android.media.AudioManager;
import android.os.Build;
import android.provider.Settings;
import java.util.HashMap;
import java.util.Map;

/** Finite UI-only controls. Values always come back from Android, never from the requested state. */
final class RigTuning {
    static boolean handles(String name) {
        return "ringVolume".equals(name) || "alarmVolume".equals(name)
                || "haptics".equals(name) || "touchSounds".equals(name) || "sleepAfter".equals(name);
    }

    private static Map<String,Object> result(boolean ok, String message) {
        Map<String,Object> data = new HashMap<>();
        data.put("ok", ok);
        data.put("message", message);
        return data;
    }

    static Map<String,Object> change(Activity host, String name, String op, Integer value) {
        boolean query = "query".equals(op);
        boolean level = "ringVolume".equals(name) || "alarmVolume".equals(name);
        boolean timeout = "sleepAfter".equals(name);
        if (!handles(name) || op == null || (query && value != null)
                || (!query && (level || timeout) && (!"set".equals(op) || value == null))
                || (!query && !level && !timeout && (value != null || !op.matches("on|off"))))
            return result(false, "操作无效");
        try {
            if (level) {
                AudioManager audio = host.getSystemService(AudioManager.class);
                int stream = "ringVolume".equals(name) ? AudioManager.STREAM_RING : AudioManager.STREAM_ALARM;
                int max = audio.getStreamMaxVolume(stream);
                int min = Build.VERSION.SDK_INT >= 28 ? audio.getStreamMinVolume(stream) : 0;
                if (max <= min || !query && (value < 0 || value > 100 || audio.isVolumeFixed()))
                    return result(false, "当前设备不支持调节这项音量");
                int target = -1;
                if (!query) {
                    target = min + Math.round(value * (max - min) / 100f);
                    audio.setStreamVolume(stream, target, 0);
                }
                int actual = audio.getStreamVolume(stream);
                boolean ok = query || actual == target;
                Map<String,Object> data = result(ok, ok ? "已读取" : "系统限制了当前音量");
                data.put("value", Math.round(100f * Math.max(0, actual - min) / (max - min)));
                data.put("enabled", !audio.isStreamMute(stream));
                return data;
            }
            String key = timeout ? Settings.System.SCREEN_OFF_TIMEOUT : "haptics".equals(name)
                    ? Settings.System.HAPTIC_FEEDBACK_ENABLED : Settings.System.SOUND_EFFECTS_ENABLED;
            ContentResolver settings = host.getContentResolver();
            int request = "on".equals(op) ? 1 : 0;
            if (!query) {
                if (!Settings.System.canWrite(host)) return result(false, "请允许修改系统设置");
                if (timeout) {
                    if (value != 15 && value != 30 && value != 60 && value != 120
                            && value != 300 && value != 600) return result(false, "休眠时长无效");
                    request = value * 1000;
                }
                if (!Settings.System.putInt(settings, key, request)) return result(false, "系统拒绝了修改");
            }
            int actual = Settings.System.getInt(settings, key, -1);
            if (actual < 0) return result(false, "系统未提供这项设置");
            boolean ok = query || actual == request;
            Map<String,Object> data = result(ok, ok ? "已读取" : "系统未应用更改");
            if (timeout) data.put("value", actual / 1000);
            else data.put("enabled", actual == 1);
            return data;
        } catch (RuntimeException ignored) {
            return result(false, "请在系统设置中调整");
        }
    }
}
