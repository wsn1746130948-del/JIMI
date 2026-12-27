package com.jimi.updatenative;

import static org.junit.Assert.*;

import android.Manifest;
import android.app.Activity;
import android.content.pm.PackageManager;
import io.flutter.plugin.common.MethodChannel;
import java.util.Map;
import org.junit.Test;
import org.junit.runner.RunWith;
import org.robolectric.Robolectric;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.RuntimeEnvironment;
import org.robolectric.Shadows;
import org.robolectric.annotation.Config;

@RunWith(RobolectricTestRunner.class)
@Config(sdk = 34)
public class WeatherLocationTest {
    private static final class Answer implements MethodChannel.Result {
        Object value;
        @Override public void success(Object result) { assertNull(value); value = result; }
        @Override public void error(String code, String message, Object details) { fail(message); }
        @Override public void notImplemented() { fail(); }
    }

    @Test public void cancelledPermissionsNeverResolveTheNextLocationRequest() {
        Activity host = Robolectric.setupActivity(Activity.class);
        Shadows.shadowOf(RuntimeEnvironment.getApplication()).denyPermissions(Manifest.permission.ACCESS_COARSE_LOCATION);
        WeatherLocation location = new WeatherLocation(host);
        try {
            Answer first = new Answer(), second = new Answer();
            location.request(host, true, first);
            var old = Shadows.shadowOf(host).getLastRequestedPermission();
            location.cancel();
            assertEquals("cancelled", ((Map<?, ?>) first.value).get("reason"));
            location.request(host, true, second);
            var fresh = Shadows.shadowOf(host).getLastRequestedPermission();
            assertNotEquals(old.requestCode, fresh.requestCode);
            assertFalse(location.onRequestPermissionsResult(old.requestCode, old.requestedPermissions,
                    new int[]{PackageManager.PERMISSION_DENIED}));
            assertNull(second.value);
            assertTrue(location.onRequestPermissionsResult(fresh.requestCode, fresh.requestedPermissions,
                    new int[]{PackageManager.PERMISSION_GRANTED}));
            assertEquals("permission_denied", ((Map<?, ?>) second.value).get("reason"));
            assertFalse(location.onRequestPermissionsResult(fresh.requestCode, fresh.requestedPermissions, new int[0]));
        } finally {
            location.dispose();
        }
    }
}
