package com.jimi.updatenative;

import static org.junit.Assert.*;
import androidx.camera.core.*;
import java.lang.reflect.InvocationHandler;
import java.lang.reflect.Proxy;
import java.util.ArrayList;
import java.util.List;
import org.junit.Test;
import org.junit.runner.RunWith;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.annotation.Config;

@RunWith(RobolectricTestRunner.class)
@Config(sdk = 33)
public class SecureGroupMeteringTest {
    private static <T> T stub(Class<T> type, InvocationHandler handler) {
        return type.cast(Proxy.newProxyInstance(type.getClassLoader(), new Class<?>[]{type}, handler));
    }

    private List<FocusMeteringAction> start(boolean hasAe, boolean hasAf, boolean cameraClosing) {
        List<FocusMeteringAction> requests = new ArrayList<>();
        CameraInfo info = stub(CameraInfo.class, (proxy, method, args) -> {
            assertEquals("isFocusMeteringSupported", method.getName());
            FocusMeteringAction query = (FocusMeteringAction)args[0];
            return hasAe && !query.getMeteringPointsAe().isEmpty() || hasAf && !query.getMeteringPointsAf().isEmpty();
        });
        CameraControl control = stub(CameraControl.class, (proxy, method, args) -> {
            assertEquals("startFocusAndMetering", method.getName());
            requests.add((FocusMeteringAction)args[0]);
            if (cameraClosing) throw new IllegalStateException("camera is closing");
            return null;
        });
        Camera camera = stub(Camera.class, (proxy, method, args) ->
                method.getName().equals("getCameraInfo") ? info : control);
        SecureGroupActivity.requestCenterMetering(camera);
        return requests;
    }

    @Test public void requestsShortCenteredMeteringOnSupportedLenses() {
        FocusMeteringAction action = start(true, true, false).get(0);
        MeteringPoint center = action.getMeteringPointsAe().get(0);
        assertSame(center, action.getMeteringPointsAf().get(0));
        assertEquals(.5f, center.getX(), .0001f);
        assertEquals(.5f, center.getY(), .0001f);
        assertEquals(.25f, center.getSize(), .0001f);
        assertEquals(3000L, action.getAutoCancelDurationInMillis());
    }

    @Test public void fixedFocusFrontCameraUsesExposureOnly() {
        FocusMeteringAction action = start(true, false, false).get(0);
        assertTrue(action.getMeteringPointsAf().isEmpty());
        assertEquals(1, action.getMeteringPointsAe().size());
    }

    @Test public void unsupportedOrClosingLensCanContinueWithoutMetering() {
        assertTrue(start(false, false, false).isEmpty());
        assertEquals(1, start(true, true, true).size());
    }
}
