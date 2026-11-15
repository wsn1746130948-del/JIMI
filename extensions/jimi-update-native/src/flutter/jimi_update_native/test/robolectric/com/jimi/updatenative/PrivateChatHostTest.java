// Host lifecycle tests use in-process rooms only; no relay or account service is started.
package com.jimi.updatenative;

import android.app.Activity;
import android.content.Intent;
import android.os.Looper;
import java.time.Duration;
import java.util.Collections;
import org.junit.After;
import org.junit.Before;
import org.junit.Test;
import org.junit.runner.RunWith;
import org.robolectric.Robolectric;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.android.controller.ActivityController;
import org.robolectric.annotation.Config;
import org.robolectric.annotation.LooperMode;
import org.robolectric.util.ReflectionHelpers;

import static org.junit.Assert.*;
import static org.robolectric.Shadows.shadowOf;
import static org.robolectric.util.ReflectionHelpers.ClassParameter.from;

@RunWith(RobolectricTestRunner.class)
@Config(sdk = 33)
@LooperMode(LooperMode.Mode.PAUSED)
public class PrivateChatHostTest {
    private ActivityController<Activity> flutter;
    private ActivityController<PrivateChatActivity> screen;
    private PrivateChatHost host;

    @Before public void startHost() {
        flutter = Robolectric.buildActivity(Activity.class).setup();
        host = new PrivateChatHost(flutter.get());
        host.attach(flutter.get());
        // Populate room display data without configure(), which starts the relay.
        ReflectionHelpers.setField(host, "account", "alice");
        ReflectionHelpers.setField(host, "nickname", "Alice");
        ReflectionHelpers.setField(host, "friends", Collections.singletonMap("bob", "Bob"));
    }

    @After public void stop() {
        host.dispose();
        if (screen != null) screen.pause().stop().destroy();
        flutter.pause().stop().destroy();
        shadowOf(Looper.getMainLooper()).idleFor(Duration.ofSeconds(16));
    }

    private Intent open() {
        assertTrue(ReflectionHelpers.<Boolean>callInstanceMethod(host, "open",
                from(String.class, "bob"),
                from(PrivateChatActivity.Phase.class, PrivateChatActivity.Phase.WAITING)));
        return shadowOf(flutter.get()).getNextStartedActivity();
    }

    private void finishRoom() {
        ReflectionHelpers.callInstanceMethod(host, "finishRoom", from(String.class, "对方已离开"));
    }

    @Test public void departureBeforeActivityLaunchRevokesTicketAndAllowsImmediateReinvite() {
        Intent abandoned = open();
        PrivateChatActivity.Session oldRoom = ReflectionHelpers.getField(host, "room");
        assertTrue(PrivateChatActivity.isOpeningOrVisible());
        shadowOf(Looper.getMainLooper()).idleFor(Duration.ofSeconds(1));
        finishRoom();
        assertFalse(PrivateChatActivity.isOpeningOrVisible());
        assertNull(ReflectionHelpers.getField(host, "room"));

        Intent next = open();
        PrivateChatActivity.Session nextRoom = ReflectionHelpers.getField(host, "room");
        // Neither the old room, its delayed launch nor its timeout owns the new ticket.
        PrivateChatActivity.cancelPending(oldRoom);
        oldRoom.leave();
        shadowOf(Looper.getMainLooper()).idleFor(Duration.ofSeconds(14));
        assertTrue(PrivateChatActivity.isOpeningOrVisible());
        ActivityController<PrivateChatActivity> stale =
                Robolectric.buildActivity(PrivateChatActivity.class, abandoned).create();
        assertTrue(stale.get().isFinishing());
        stale.destroy();
        assertTrue(PrivateChatActivity.isOpeningOrVisible());
        screen = Robolectric.buildActivity(PrivateChatActivity.class, next).setup();
        assertFalse(screen.get().isFinishing());
        assertSame(nextRoom, ReflectionHelpers.getField(host, "room"));
        assertNull(ReflectionHelpers.getField(host, "relay"));
    }

    @Test public void detachCancelsAnUnopenedHandoffWithoutWaitingForTimeout() {
        Intent abandoned = open();
        host.detach();
        assertFalse(PrivateChatActivity.isOpeningOrVisible());
        screen = Robolectric.buildActivity(PrivateChatActivity.class, abandoned).setup();
        assertTrue(screen.get().isFinishing());
        assertNull(ReflectionHelpers.getField(host, "room"));
        assertNull(ReflectionHelpers.getField(host, "relay"));
    }
}
