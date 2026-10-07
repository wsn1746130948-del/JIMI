package com.jimi.liquidglass;

/** Pure selection logic: never change resolution or request an invented rate. */
public final class RefreshPreference {
    private RefreshPreference() {}

    public static float highestAtResolution(int width, int height, float current,
            int[] widths, int[] heights, float[] rates) {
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
