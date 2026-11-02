package com.jimi.updatenative;

import android.app.Activity;
import android.content.Intent;
import android.os.Bundle;
import android.os.Looper;
import android.view.View;
import android.view.ViewGroup;
import android.view.WindowManager;
import android.view.inputmethod.EditorInfo;
import android.widget.Button;
import android.widget.EditText;
import android.widget.ListView;
import android.widget.TextView;

import java.time.Duration;
import org.junit.After;
import org.junit.Before;
import org.junit.Test;
import org.junit.runner.RunWith;
import org.robolectric.Robolectric;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.android.controller.ActivityController;
import org.robolectric.annotation.Config;
import org.robolectric.annotation.LooperMode;

import static org.junit.Assert.*;
import static org.robolectric.Shadows.shadowOf;

@RunWith(RobolectricTestRunner.class)
@Config(sdk = 33)
@LooperMode(LooperMode.Mode.PAUSED)
public class PrivateChatActivityTest {
    private final FakeSession session = new FakeSession();
    private ActivityController<Activity> host;
    private ActivityController<PrivateChatActivity> screen;

    static class FakeSession implements PrivateChatActivity.Session {
        PrivateChatActivity.Listener listener;
        int accepted, verified, left;
        String sent;
        public String myNickname() { return "水印昵称"; }
        public String myAccount() { return "fixture-account"; }
        public String peerName() { return "朋友"; }
        public void observe(PrivateChatActivity.Listener value) {
            listener = value;
            if (value != null) value.onState(PrivateChatActivity.Phase.INVITED, "");
        }
        public void accept() { accepted++; listener.onState(PrivateChatActivity.Phase.VERIFY, "1234-ABCD-EF00"); }
        public void confirm() { verified++; listener.onState(PrivateChatActivity.Phase.CONFIRMED_WAIT, "1234-ABCD-EF00"); }
        public void send(String text) { sent = text; listener.onText(true, text); }
        public void leave() { left++; }
    }

    @Before public void startHost() {
        host = Robolectric.buildActivity(Activity.class).setup();
    }
    @After public void stop() {
        if (screen != null) screen.pause().stop().destroy();
        host.pause().stop().destroy();
        shadowOf(Looper.getMainLooper()).idleFor(Duration.ofSeconds(16));
    }
    private Intent request() {
        assertTrue(PrivateChatActivity.open(host.get(), session));
        return shadowOf(host.get()).getNextStartedActivity();
    }
    private PrivateChatActivity show(Intent i) {
        screen = Robolectric.buildActivity(PrivateChatActivity.class, i).setup();
        return screen.get();
    }
    private static <T extends View> T find(View v, Class<T> type, String label) {
        if (type.isInstance(v) && (label == null ||
                (v instanceof TextView && label.contentEquals(((TextView)v).getText())))) return type.cast(v);
        if (v instanceof ViewGroup group) {
            for (int i = 0; i < group.getChildCount(); i++) {
                T result = find(group.getChildAt(i), type, label);
                if (result != null) return result;
            }
        }
        return null;
    }
    private View root() { return screen.get().getWindow().getDecorView(); }
    private void acceptAndConnect() {
        find(root(), Button.class, "同意邀请").performClick();
        find(root(), Button.class, "已和好友核对，安全码相同").performClick();
        session.listener.onState(PrivateChatActivity.Phase.ACTIVE, "");
    }

    @Test public void singleUseTicketSecureWindowAndMutualVerificationGate() {
        Intent launch = request();
        assertEquals(1, launch.getExtras().size());
        assertFalse(launch.getExtras().toString().contains(session.myAccount()));
        assertFalse(PrivateChatActivity.open(host.get(), new FakeSession()));
        PrivateChatActivity ui = show(launch);
        assertTrue((ui.getWindow().getAttributes().flags & WindowManager.LayoutParams.FLAG_SECURE) != 0);
        assertNotNull(find(root(), PrivateChatActivity.Watermark.class, null));
        assertNull(find(root(), EditText.class, null));
        session.listener.onText(false, "too early");
        find(root(), Button.class, "同意邀请").performClick();
        assertEquals(1, session.accepted);
        assertNotNull(find(root(), TextView.class, "1234-ABCD-EF00"));
        find(root(), Button.class, "已和好友核对，安全码相同").performClick();
        assertEquals(1, session.verified);
        assertNull(find(root(), EditText.class, null));
        session.listener.onState(PrivateChatActivity.Phase.ACTIVE, "");
        EditText draft = find(root(), EditText.class, null);
        assertNotNull(draft);
        assertFalse(draft.isSaveEnabled());
        assertTrue((draft.getImeOptions() & EditorInfo.IME_FLAG_NO_PERSONALIZED_LEARNING) != 0);
        draft.setText("a message");
        find(root(), Button.class, "发送").performClick();
        assertEquals("a message", session.sent);
        assertEquals("", draft.getText().toString());
        session.listener.onText(false, "reply");
        assertEquals(2, find(root(), ListView.class, null).getCount());
        Bundle saved = new Bundle();
        screen.saveInstanceState(saved);
        assertTrue(saved.isEmpty());
        draft.setText("private draft");
        ui.onBackPressed();
        assertEquals("", draft.getText().toString());
        assertNull(find(root(), EditText.class, null));
        assertEquals(1, session.left);
        assertNull(session.listener);
        assertFalse(PrivateChatActivity.isOpeningOrVisible());
    }

    @Test public void backgroundDisposesSessionAndStaleIntentCannotRestore() {
        Intent ticket = request();
        Intent copy = new Intent(ticket);
        show(ticket);
        acceptAndConnect();
        screen.pause().stop().destroy();
        screen = null;
        assertEquals(1, session.left);
        assertTrue(show(copy).isFinishing());
        assertNull(find(root(), EditText.class, null));
        assertEquals(1, session.left);
    }

    @Test public void unopenedHandoffExpiresAndDeclineLeavesImmediately() {
        request();
        shadowOf(Looper.getMainLooper()).idleFor(Duration.ofSeconds(16));
        assertFalse(PrivateChatActivity.isOpeningOrVisible());
        assertEquals(1, session.left);
        show(request());
        find(root(), Button.class, "拒绝").performClick();
        assertEquals(2, session.left);
    }

    @Test public void peerDepartureClearsConversationBeforeShowingBriefReason() {
        PrivateChatActivity ui = show(request());
        acceptAndConnect();
        session.listener.onText(false, "private message");
        session.listener.onState(PrivateChatActivity.Phase.CLOSED, "对方已离开");
        assertNull(find(root(), ListView.class, null));
        assertNull(find(root(), EditText.class, null));
        assertNotNull(find(root(), TextView.class, "对方已离开"));
        assertNull(session.listener);
        shadowOf(Looper.getMainLooper()).idleFor(Duration.ofSeconds(2));
        assertTrue(ui.isFinishing());
    }

    @Test public void transportCannotOpenComposerBeforeLocalVerification() {
        show(request());
        session.listener.onState(PrivateChatActivity.Phase.ACTIVE, "");
        assertNull(find(root(), EditText.class, null));
        assertEquals(1, session.left);
    }
}
