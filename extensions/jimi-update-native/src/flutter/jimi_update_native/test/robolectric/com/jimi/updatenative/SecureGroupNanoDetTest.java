package com.jimi.updatenative;

import static org.junit.Assert.*;
import java.util.Arrays;
import java.util.Collections;
import org.junit.Test;
import org.opencv.core.Rect;
import org.opencv.core.Rect2d;

public class SecureGroupNanoDetTest {
    private final Rect camera = new Rect(52, 0, 312, 416); // 480x640 portrait letterboxed to 416.
    private static final int CENTER = 25*52 + 25;

    private static float[] classes(float phone, float competitor) {
        float[] classes = new float[80];
        classes[67] = phone;
        classes[65] = competitor;
        return classes;
    }

    private static float[] edges(int horizontal, int vertical) {
        float[] logits = new float[32];
        Arrays.fill(logits, -10f);
        logits[horizontal] = logits[16+horizontal] = 10f;
        logits[8+vertical] = logits[24+vertical] = 10f;
        return logits;
    }

    @Test public void competingCategoryAndDocumentedBackgroundStayClear() {
        // Real model outputs on a COCO non-phone object and the NASA astronaut's helmet.
        assertNull(SecureGroupVision.phoneBox(classes(.317f,.547f), edges(3,2), CENTER, 8, camera));
        assertNull(SecureGroupVision.phoneBox(classes(.351f,.272f), edges(6,4), CENTER, 8, camera));
    }

    @Test public void clearVerticalAndHorizontalPhonesBothCount() {
        assertNotNull(SecureGroupVision.phoneBox(classes(.808f,.175f), edges(3,6), CENTER, 8, camera));
        assertNotNull(SecureGroupVision.phoneBox(classes(.509f,.347f), edges(6,3), CENTER, 8, camera));
    }

    @Test public void paddingAndUnresolvedPointAreNotPhones() {
        float[] phone = classes(.8f,.1f);
        assertNull(SecureGroupVision.phoneBox(phone, edges(3,5), 25*52+2, 8, camera));
        assertNull(SecureGroupVision.phoneBox(phone, edges(0,0), CENTER, 8, camera));
    }

    @Test public void reexaminingACropMustReconfirmTheSameObject() {
        Rect2d expected = new Rect2d(.1, .2, .5, .65);
        assertTrue(SecureGroupVision.samePhone(expected, new Rect2d(.12,.21,.52,.60)));
        assertFalse(SecureGroupVision.samePhone(expected, new Rect2d(.65,.20,.22,.65)));
    }

    @Test public void missingModelHeadsGiveUnknown() {
        assertEquals(SecureGroupVision.PhoneEvidence.UNKNOWN,
                SecureGroupVision.decodePhoneOutputs(Collections.emptyList(), camera, null, null));
    }
}
