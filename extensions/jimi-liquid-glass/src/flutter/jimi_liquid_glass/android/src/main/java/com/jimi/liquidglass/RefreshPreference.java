// 维护说明（职责与约束）
// 从设备显示模式选择期望刷新率的纯决策逻辑，便于离线验证不同屏幕参数。
// 返回的是刷新率偏好，不是实际帧率保证；最终调度由系统、屏幕和绘制耗时共同决定。

package com.jimi.liquidglass;

/** Pure selection logic: never change resolution or request an invented rate. */
public final class RefreshPreference {
    private RefreshPreference() {}

    public static float highestAtResolution(int width, int height, float current,
            int[] widths, int[] heights, float[] rates) {
        // 三数组来自同一 Display.Mode 列表；只提升有限且同分辨率的候选，不切换显示尺寸。
        float best = current;
        for (int i = 0; i < rates.length; i++) {
            if (widths[i] == width && heights[i] == height
                    && Float.isFinite(rates[i]) && rates[i] > best) {
                best = rates[i];
            }
        }
        return best;
    }
}
