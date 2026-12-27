package com.jimi.updatenative;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertSame;
import static org.junit.Assert.assertTrue;
import static org.robolectric.Shadows.shadowOf;

import android.app.Activity;
import android.content.Intent;
import java.util.Map;
import org.junit.Test;
import org.junit.runner.RunWith;
import org.robolectric.Robolectric;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.RuntimeEnvironment;
import org.robolectric.annotation.Config;

@RunWith(RobolectricTestRunner.class)
@Config(sdk = 33)
public class SecureGroupAppearanceTest {
    @Test public void appearanceAcceptsThemeColorsAndFallsBackPerField() {
        SecureGroupAppearance appearance = SecureGroupAppearance.from(Map.of(
                "dark", true, "card", "#80212730", "accent", "#DB4B88",
                "input", "#1234", "pressed", 0x808080));
        assertTrue(appearance.dark);
        assertEquals(0x80212730, appearance.card);
        assertEquals(0xffdb4b88, appearance.accent);
        assertEquals(0xff20252e, appearance.input);
        assertEquals(0xff242a34, appearance.pressed);
        assertSame(SecureGroupAppearance.DEFAULT, SecureGroupAppearance.from(null));
    }

    @Test public void appearanceIsBoundToTheProtectedWindow() {
        shadowOf(RuntimeEnvironment.getApplication()).grantPermissions(android.Manifest.permission.HIDE_OVERLAY_WINDOWS);
        Activity host = Robolectric.buildActivity(Activity.class).setup().get();
        SecureGroupAppearance appearance = SecureGroupAppearance.from(Map.of("accent", "#DB4B88"));
        SecureGroupActivity.launch(host, "account", "archive-scope", null, appearance);
        Intent intent = shadowOf(host).getNextStartedActivity();
        var controller = Robolectric.buildActivity(SecureGroupActivity.class, intent).setup();
        try {
            assertSame(appearance, SecureGroupAppearance.forWindow(controller.get()));
            assertSame(SecureGroupAppearance.DEFAULT, SecureGroupAppearance.forWindow(host));
        } finally {
            controller.pause().stop().destroy();
        }
    }
}
