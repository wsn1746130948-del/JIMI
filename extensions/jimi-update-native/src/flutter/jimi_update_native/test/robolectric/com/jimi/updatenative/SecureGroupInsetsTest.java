package com.jimi.updatenative;

import static org.junit.Assert.assertEquals;
import static org.robolectric.Shadows.shadowOf;

import android.app.Activity;
import android.content.Intent;
import android.graphics.Insets;
import android.view.View;
import android.view.ViewGroup;
import android.view.WindowInsets;
import org.junit.Test;
import org.junit.runner.RunWith;
import org.robolectric.Robolectric;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.RuntimeEnvironment;
import org.robolectric.annotation.Config;

@RunWith(RobolectricTestRunner.class)
@Config(sdk = 33)
public class SecureGroupInsetsTest {
    @Test public void contentAvoidsSystemBarsCutoutAndKeyboardWithoutAccumulatingPadding() {
        shadowOf(RuntimeEnvironment.getApplication()).grantPermissions(android.Manifest.permission.HIDE_OVERLAY_WINDOWS);
        Activity host = Robolectric.buildActivity(Activity.class).setup().get();
        SecureGroupActivity.launch(host, "account", "archive-scope");
        Intent intent = shadowOf(host).getNextStartedActivity();
        var controller = Robolectric.buildActivity(SecureGroupActivity.class, intent).setup();
        try {
            ViewGroup outer = controller.get().findViewById(android.R.id.content);
            View root = outer.getChildAt(0);
            // Fill light sets its rim on the outer view rather than on the inset-managed root.
            outer.setPadding(11, 4, 11, 4);
            WindowInsets systemInsets = new WindowInsets.Builder()
                    .setInsets(WindowInsets.Type.statusBars(), Insets.of(0, 28, 0, 0))
                    .setInsets(WindowInsets.Type.navigationBars(), Insets.of(0, 0, 0, 22))
                    .setInsets(WindowInsets.Type.displayCutout(), Insets.of(36, 44, 0, 0))
                    .build();
            root.dispatchApplyWindowInsets(systemInsets);
            assertEquals(36, root.getPaddingLeft());
            assertEquals(44, root.getPaddingTop());
            assertEquals(22, root.getPaddingBottom());

            root.dispatchApplyWindowInsets(new WindowInsets.Builder(systemInsets)
                    .setInsets(WindowInsets.Type.ime(), Insets.of(0, 0, 0, 300)).build());
            assertEquals(44, root.getPaddingTop());
            assertEquals(300, root.getPaddingBottom());
            root.dispatchApplyWindowInsets(systemInsets);
            assertEquals(44, root.getPaddingTop());
            assertEquals(22, root.getPaddingBottom());
            assertEquals(4, outer.getPaddingTop());
        } finally {
            controller.pause().stop().destroy();
        }
    }
}
