package com.jimi.updatenative;

import static org.junit.Assert.*;
import java.nio.ByteBuffer;
import org.junit.Test;

public class SecureGroupVisionFrameTest {
    @Test public void centerLightingIsIndependentOfDarkOrBacklitBackground() {
        byte[] grid = new byte[16 * 16 * 3];
        // A centered, illuminated region fills 6% of the frame; the previous global mean is 8.
        for (int y = 6; y < 10; y++) for (int x = 6; x < 10; x++)
            java.util.Arrays.fill(grid, (y * 16 + x) * 3, (y * 16 + x + 1) * 3, (byte)128);
        SecureGroupVision.FrameLight light = SecureGroupVision.summarizeLight(grid);
        assertFalse(light.nearBlack);
        assertEquals(128, light.centerP90);
        assertTrue(light.inspectShadows());
        assertFalse(light.unlitGuide);

        // A bright wall behind a shadowed face should not decide the central exposure.
        java.util.Arrays.fill(grid, (byte)192);
        for (int y = 4; y < 12; y++)
            java.util.Arrays.fill(grid, (y * 16 + 4) * 3, (y * 16 + 12) * 3, (byte)18);
        light = SecureGroupVision.summarizeLight(grid);
        assertFalse(light.nearBlack);
        assertEquals(18, light.centerP50);
        assertEquals(18, light.centerP90);
        assertTrue(light.inspectShadows());
        assertTrue(light.unlitGuide);

        // A window covers the left half of the guide as well as the background.
        for (int y = 4; y < 12; y++)
            java.util.Arrays.fill(grid, (y * 16 + 4) * 3, (y * 16 + 8) * 3, (byte)192);
        light = SecureGroupVision.summarizeLight(grid);
        assertEquals(18, light.centerP50);
        assertEquals(192, light.centerP90);
        assertTrue(light.inspectShadows());
        assertTrue(light.unlitGuide);

        // The window fills most of the guide but the facial region itself is dark.
        java.util.Arrays.fill(grid, (byte)192);
        for (int y = 6; y < 10; y++)
            java.util.Arrays.fill(grid, (y * 16 + 6) * 3, (y * 16 + 10) * 3, (byte)18);
        light = SecureGroupVision.summarizeLight(grid);
        assertEquals(192, light.centerP50);
        assertTrue(light.inspectShadows());
        assertTrue(light.unlitGuide);
    }

    @Test public void blackDiagnosisRequiresTheWholeSceneToBeNearlyBlack() {
        byte[] grid = new byte[16 * 16 * 3];
        assertTrue(SecureGroupVision.summarizeLight(grid).nearBlack);
        java.util.Arrays.fill(grid, (byte)4);
        assertTrue(SecureGroupVision.summarizeLight(grid).nearBlack);
        grid[0] = (byte)84; // One lit patch at the edge.
        assertFalse(SecureGroupVision.summarizeLight(grid).nearBlack);
        assertEquals(4, SecureGroupVision.summarizeLight(grid).centerP90);
    }

    @Test public void distinguishASharedFaceFromAmbiguousOrSeparateDetections() {
        float[] face = {10,10,80,100, 30,40,70,40,50,60,35,85,65,85, .9f};
        float[] close = face.clone();
        close[0] += 3;
        close[5] += 2;
        assertEquals(1, SecureGroupVision.reconcileDetections(face, close));
        // A single unstable landmark does not by itself indicate a second person.
        close[8] += 25;
        assertEquals(1, SecureGroupVision.reconcileDetections(face, close));
        close[10] += 20;
        close[12] -= 20;
        assertEquals(-1, SecureGroupVision.reconcileDetections(face, close));
        close = face.clone();
        for (int i : new int[]{0,4,6,8,10,12}) close[i] += 40;
        assertEquals(-1, SecureGroupVision.reconcileDetections(face, close));
        for (int i : new int[]{0,4,6,8,10,12}) close[i] += 50;
        assertEquals(2, SecureGroupVision.reconcileDetections(face, close));
        close = face.clone();
        close[6] = Float.NaN;
        assertEquals(-1, SecureGroupVision.reconcileDetections(face, close));
    }

    @Test public void aSingleDimFaceIsNotCountedTwiceWhenOneEyeDriftsBetweenScales() {
        // Two YuNet detections from a single public MiniFAS T1 frame after simulated defocus.
        float[] full = {127.5f,118.9f,160.7f,218.6f, 217.2f,219.6f,259,227.1f,
                252.2f,263,208.2f,282.6f,240.3f,289.2f, .9f};
        float[] half = {119.5f,117.5f,171.4f,230, 187.4f,215.7f,258.6f,218.2f,
                233,261.5f,187.7f,294.1f,244.5f,294.5f, .9f};
        assertEquals(1, SecureGroupVision.reconcileDetections(full, half));
        assertEquals(1, SecureGroupVision.reconcileDetections(half, full));
    }

    @Test public void entryYawUsesValidLandmarksAndIsIndependentOfCameraRoll() {
        float[] face = {0,0,160,160, 40,50,90,50,80,75,49,104,82,104, .72f};
        assertEquals(.30, SecureGroupVision.alignedYaw(face, 160, 160), .0001);
        // Simulate camera roll while looking in the same direction.
        for (int i = 4; i < 14; i += 2) {
            double x = face[i] - 80, y = face[i+1] - 80, a = Math.toRadians(18);
            face[i] = (float)(80 + Math.cos(a) * x - Math.sin(a) * y);
            face[i+1] = (float)(80 + Math.sin(a) * x + Math.cos(a) * y);
        }
        assertEquals(.30, SecureGroupVision.alignedYaw(face, 160, 160), .0001);
    }

    @Test public void invalidOrClippedLandmarksCannotBeUsedForAnIdentitySample() {
        float[] face = {0,0,160,160, 40,50,90,50,65,75,49,104,82,104, .99f};
        for (float[] change : new float[][]{{6,45}, {8,170}, {9,145}, {12,50}, {4,Float.NaN}, {14,.60f}}) {
            float[] bad = face.clone();
            bad[(int)change[0]] = change[1];
            assertTrue(Double.isNaN(SecureGroupVision.alignedYaw(bad,160,160)));
        }
    }

    @Test public void passiveEntryAllowsSmallNaturalDeviationsWithoutAskingForATurn() {
        for (double yaw : new double[]{-.24, -.12, 0, .12, .24})
            assertTrue(SecureGroupVision.isFrontal(yaw));
        for (double yaw : new double[]{-.31, .31, Double.NaN, Double.POSITIVE_INFINITY})
            assertFalse(SecureGroupVision.isFrontal(yaw));
    }

    @Test public void inconclusiveLivenessCanRequestAnotherFrameButCannotAuthorize() {
        assertEquals(SecureGroupVision.LiveFrame.ACCEPT, livenessAt(.801));
        assertEquals(SecureGroupVision.LiveFrame.RECAPTURE, livenessAt(.799));
        assertEquals(SecureGroupVision.LiveFrame.RECAPTURE, livenessAt(.201));
        assertEquals(SecureGroupVision.LiveFrame.REJECT, livenessAt(.199));
        for (float[] result : new float[][]{{5,0,0}, {0,0,5}, {}, {0,Float.NaN,0}}) {
            assertEquals(SecureGroupVision.LiveFrame.REJECT, SecureGroupVision.classifyLiveness(result));
        }
    }

    private static SecureGroupVision.LiveFrame livenessAt(double probability) {
        float liveLogit = (float)Math.log(2 * probability / (1 - probability));
        return SecureGroupVision.classifyLiveness(new float[]{0,liveLogit,0});
    }

    @Test public void entryIdentityChecksNormalizedCosineOnBothSidesOfTheBoundary() {
        byte[] reference = ByteBuffer.allocate(512).putFloat(1).array();
        for (float cosine : new float[]{.449f, .451f}) {
            byte[] sample = ByteBuffer.allocate(512).putFloat(cosine)
                    .putFloat((float)Math.sqrt(1 - cosine*cosine)).array();
            assertEquals(cosine > .45f, SecureGroupVision.matches(reference, sample));
            assertEquals(cosine > .45f, SecureGroupVision.matches(sample, reference));
        }
    }

    @Test public void cameraPlanesRespectStartStrideAndShortLastRow() {
        // 4x4 luma, two padding bytes per row except the last. Interleaved VU
        // chroma planes share a buffer and begin at different byte offsets.
        ByteBuffer y = ByteBuffer.wrap(new byte[]{
                42, 1,2,3,4,42,42, 5,6,7,8,42,42, 9,10,11,12,42,42, 13,14,15,16});
        y.position(1);
        ByteBuffer v = ByteBuffer.allocateDirect(9);
        v.put(new byte[]{31,21,32,22,42,33,23,34,24}).flip();
        ByteBuffer u = v.duplicate();
        u.position(1);
        byte[] out = new byte[24];
        assertTrue(SecureGroupVision.copyPlane(y,6,1,4,4,out,0));
        assertTrue(SecureGroupVision.copyPlane(u,5,2,2,2,out,16));
        assertTrue(SecureGroupVision.copyPlane(v,5,2,2,2,out,20));
        assertArrayEquals(new byte[]{1,2,3,4,5,6,7,8,9,10,11,12,13,14,15,16,
                21,22,23,24,31,32,33,34},out);
        assertEquals(1, y.position()); assertEquals(1, u.position()); assertEquals(0, v.position());
    }

    @Test public void truncatedOrInvalidFramesFailBeforeCopying() {
        byte[] out = new byte[4];
        ByteBuffer truncated = ByteBuffer.wrap(new byte[]{10,0,11,0,12,0});
        assertFalse(SecureGroupVision.copyPlane(truncated,4,2,2,2,out,0));
        assertFalse(SecureGroupVision.copyPlane(truncated,1,2,2,2,out,0));
        assertFalse(SecureGroupVision.copyPlane(truncated,3,1,2,2,out,2));
        assertArrayEquals(new byte[4],out);
    }
}
