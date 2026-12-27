package com.jimi.updatenative;

import static org.junit.Assert.assertArrayEquals;
import static org.junit.Assert.assertEquals;
import org.junit.Test;

public class SecureGroupYuvColorTest {
    @Test public void neutralShadowsSurviveTheI420VideoRangeDecoder() {
        for (int level = 0; level <= 255; level++) {
            byte[] plane = block(level, 128, 128);
            SecureGroupVision.prepareFullRangeForOpenCv(plane, 4);
            // OpenCV expands 16..235 to 0..255. With neutral chroma this is R=G=B.
            int decoded = Math.round(((plane[0] & 255) - 16) * (255f / 219f));
            assertEquals(level, decoded, 1);
            assertEquals(128, plane[4] & 255);
            assertEquals(128, plane[5] & 255);
        }
    }

    @Test public void saturatedPrimariesKeepCorrectLumaAndSeparateChromaPlanes() {
        int[][] samples = {
                {76, 85, 255, 81, 90, 240},   // red
                {150, 44, 21, 145, 54, 34},    // green
                {29, 255, 107, 41, 240, 110}   // blue
        };
        for (int[] s : samples) {
            byte[] plane = block(s[0], s[1], s[2]);
            SecureGroupVision.prepareFullRangeForOpenCv(plane, 4);
            assertArrayEquals(block(s[3], s[4], s[5]), plane);
        }
    }

    private static byte[] block(int y, int u, int v) {
        return new byte[]{(byte)y, (byte)y, (byte)y, (byte)y, (byte)u, (byte)v};
    }
}
