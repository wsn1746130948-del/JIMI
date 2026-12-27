package com.jimi.updatenative;

import static org.junit.Assert.*;
import static org.robolectric.Shadows.shadowOf;

import android.app.Activity;
import android.content.Intent;
import android.graphics.Color;
import android.graphics.drawable.GradientDrawable;
import android.view.View;
import android.view.ViewGroup;
import android.widget.EditText;
import android.widget.TextView;
import java.util.Map;
import org.junit.After;
import org.junit.Test;
import org.junit.runner.RunWith;
import org.robolectric.Robolectric;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.RuntimeEnvironment;
import org.robolectric.annotation.Config;
import org.robolectric.util.ReflectionHelpers;
import org.robolectric.util.ReflectionHelpers.ClassParameter;

@RunWith(RobolectricTestRunner.class)
@Config(sdk = 33)
public class SecureGroupRoomsTest {
    private static final String GROUP = "0123456789abcdef0123456789abcdef";
    private static final SecureGroupActivity.AuthorizedGroups FIXTURE_ACCESS =
            new SecureGroupActivity.AuthorizedGroups() {
                @Override public boolean valid() { return true; }
                @Override public boolean permitsEnrollment() { return false; }
                @Override public View openAfterFaceCheck(Activity host) { return null; }
                @Override public void release() { }
            };

    @After public void closeVault() { SecureGroupActivity.lockActive(); }

    private SecureGroupRooms showSyntheticRoom() {
        shadowOf(RuntimeEnvironment.getApplication())
                .grantPermissions(android.Manifest.permission.HIDE_OVERLAY_WINDOWS);
        Activity launcher = Robolectric.buildActivity(Activity.class).setup().get();
        SecureGroupActivity.launch(launcher, "fixture", "fixture", FIXTURE_ACCESS,
                SecureGroupAppearance.from(Map.of("dark", true, "text", "#F7EEF6",
                        "subtext", "#CBACC6", "accent", "#B43378", "on_accent", "#FFFFFE")));
        Intent launch = shadowOf(launcher).getNextStartedActivity();
        SecureGroupActivity host = Robolectric.buildActivity(SecureGroupActivity.class, launch).create().get();
        SecureGroupRooms room = (SecureGroupRooms) SecureGroupRooms.open(host, null);
        // Exercise the actual room layout without starting history or network work.
        ReflectionHelpers.setField(room, "busy", true);
        ReflectionHelpers.callInstanceMethod(room, "showRoom",
                ClassParameter.from(String.class, GROUP),
                ClassParameter.from(String.class, "本地群组夹具"));
        return room;
    }

    @Test public void chatUsesThemeWithSeparateHeaderAndComposer() {
        SecureGroupRooms room = showSyntheticRoom();
        View header = room.findViewWithTag("secure-group-header");
        View composer = room.findViewWithTag("secure-group-composer");
        EditText input = room.findViewWithTag("secure-group-chat-input");
        assertNotNull(header);
        assertNotNull(composer);
        assertNotSame(header, composer);
        assertNotNull(input);
        assertSame(input, composer.findViewWithTag("secure-group-chat-input"));
        assertEquals(Color.parseColor("#F7EEF6"), input.getCurrentTextColor());
        assertEquals(Color.parseColor("#CBACC6"), input.getCurrentHintTextColor());
        assertFalse(input.isSaveEnabled());
    }

    @Test public void outgoingAndIncomingBubblesUseChatPalette() {
        SecureGroupRooms room = showSyntheticRoom();
        View incoming = bubble(room, "收到", false);
        View outgoing = bubble(room, "发出", true);
        assertEquals("secure-group-incoming-message", incoming.getTag());
        assertEquals("secure-group-own-message", outgoing.getTag());

        TextView ownText = textIn(outgoing, "发出");
        TextView incomingText = textIn(incoming, "收到");
        assertNotNull(ownText);
        assertNotNull(incomingText);
        assertEquals(Color.parseColor("#FFFFFE"), ownText.getCurrentTextColor());
        assertEquals(Color.parseColor("#F7EEF6"), incomingText.getCurrentTextColor());
        assertEquals(Color.parseColor("#B43378"),
                ((GradientDrawable) ownText.getBackground()).getColor().getDefaultColor());
    }

    private static View bubble(SecureGroupRooms room, String content, boolean own) {
        return ReflectionHelpers.callInstanceMethod(room, "bubble", ClassParameter.from(String.class, content),
                ClassParameter.from(boolean.class, own), ClassParameter.from(boolean.class, false),
                ClassParameter.from(Runnable.class, null));
    }

    private static TextView textIn(View view, String content) {
        if (view instanceof TextView && content.contentEquals(((TextView) view).getText())) return (TextView) view;
        if (view instanceof ViewGroup) {
            ViewGroup container = (ViewGroup) view;
            for (int child = 0; child < container.getChildCount(); child++) {
                TextView text = textIn(container.getChildAt(child), content);
                if (text != null) return text;
            }
        }
        return null;
    }
}
