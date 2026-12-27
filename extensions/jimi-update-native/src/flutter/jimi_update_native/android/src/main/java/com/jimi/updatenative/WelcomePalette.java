// 维护说明（职责与约束）
// 按欢迎视频阶段选择周边背景颜色，让细长屏幕留白与视频边缘衔接。
// 颜色切换时间应与实际视频素材保持同步；素材替换后需重新核对黑场和结尾。

package com.jimi.updatenative;

import android.graphics.Color;
import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.nio.charset.StandardCharsets;
import org.json.JSONArray;
import org.json.JSONObject;

/** Small offline edge-color track; the phone never decodes a second copy of the film. */
final class WelcomePalette {
    static final int PROFILE_SAMPLES = 9;
    private static final int MAX_BYTES = 256 * 1024;
    final int durationMs;
    private final int[] times;
    private final int[][] colors;
    private final int[][] profiles;

    private WelcomePalette(int durationMs, int[] times, int[][] colors, int[][] profiles) {
        this.durationMs = durationMs;
        this.times = times;
        this.colors = colors;
        this.profiles = profiles;
    }

    static WelcomePalette load(File movie) {
        if (movie == null) return null;
        try {
            File folder = movie.getCanonicalFile().getParentFile();
            File file = new File(folder, "jimi-welcome-colors.json").getCanonicalFile();
            if (!folder.equals(file.getParentFile()) || !file.isFile()
                    || file.length() <= 0 || file.length() > MAX_BYTES) return null;
            try (FileInputStream input = new FileInputStream(file);
                    ByteArrayOutputStream bytes = new ByteArrayOutputStream()) {
                byte[] buffer = new byte[4096];
                int read;
                while ((read = input.read(buffer)) != -1) {
                    if (bytes.size() + read > MAX_BYTES) return null;
                    bytes.write(buffer, 0, read);
                }
                return parse(new String(bytes.toByteArray(), StandardCharsets.UTF_8), movie.length());
            }
        } catch (Exception ignored) { return null; }
    }

    static WelcomePalette parse(String text, long sourceBytes) {
        try {
            JSONObject object = new JSONObject(text);
            if (object.getInt("version") != 1) return null;
            if (object.has("source_bytes") && object.getLong("source_bytes") != sourceBytes) return null;
            int duration = object.getInt("duration_ms");
            JSONArray samples = object.getJSONArray("samples");
            int count = samples.length();
            if (duration <= 0 || duration > 600000 || count == 0 || count > 2048) return null;
            int[] times = new int[count];
            int[][] colors = new int[count][4];
            int[][] profiles = new int[count][4 * PROFILE_SAMPLES];
            String[] edges = {"top", "bottom", "left", "right"};
            for (int index = 0; index < count; index++) {
                JSONObject sample = samples.getJSONObject(index);
                int time = sample.getInt("time_ms");
                if ((index == 0 && time != 0) || time < 0 || time > duration
                        || (index > 0 && time <= times[index - 1])) return null;
                times[index] = time;
                for (int edge = 0; edge < 4; edge++) {
                    String value = sample.getString(edges[edge]);
                    if (!value.matches("#[0-9a-fA-F]{6}")) return null;
                    colors[index][edge] = Color.parseColor(value);
                    JSONArray profile = sample.optJSONArray(edges[edge] + "_colors");
                    if (sample.has(edges[edge] + "_colors") && (profile == null || profile.length() != PROFILE_SAMPLES)) return null;
                    for (int anchor = 0; anchor < PROFILE_SAMPLES; anchor++) {
                        String profileColor = profile == null ? value : profile.getString(anchor);
                        if (!profileColor.matches("#[0-9a-fA-F]{6}")) return null;
                        profiles[index][edge * PROFILE_SAMPLES + anchor] = Color.parseColor(profileColor);
                    }
                }
            }
            return new WelcomePalette(duration, times, colors, profiles);
        } catch (Exception ignored) { return null; }
    }

    boolean matchesDuration(int movieDurationMs) {
        return movieDurationMs > 0 && Math.abs(movieDurationMs - durationMs) <= 250;
    }

    void colorsAt(int positionMs, int[] result) {
        interpolate(positionMs, colors, result);
    }

    void edgeColorsAt(int positionMs, int[] result) {
        interpolate(positionMs, profiles, result);
    }

    private void interpolate(int positionMs, int[][] values, int[] result) {
        int low = 0, high = times.length - 1;
        while (low < high) {
            int middle = (low + high + 1) >>> 1;
            if (times[middle] <= positionMs) low = middle;
            else high = middle - 1;
        }
        int next = Math.min(low + 1, times.length - 1);
        float amount = next == low ? 0f
                : Math.max(0f, Math.min(1f, (float) (positionMs - times[low]) / (times[next] - times[low])));
        for (int index = 0; index < result.length; index++) result[index] = blend(values[low][index], values[next][index], amount);
    }

    private static int blend(int from, int to, float amount) {
        return Color.rgb(Math.round(Color.red(from) + (Color.red(to) - Color.red(from)) * amount),
                Math.round(Color.green(from) + (Color.green(to) - Color.green(from)) * amount),
                Math.round(Color.blue(from) + (Color.blue(to) - Color.blue(from)) * amount));
    }
}
