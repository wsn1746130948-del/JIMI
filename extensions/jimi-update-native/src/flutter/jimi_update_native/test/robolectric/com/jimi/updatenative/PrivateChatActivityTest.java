// 测试阅读说明：本文件覆盖“Private Chat Activity”的回归场景。
// 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
// 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

package com.jimi.updatenative;

import android.app.Activity;
import android.content.Intent;
import android.graphics.Bitmap;
import android.graphics.Matrix;
import android.os.Bundle;
import android.os.Looper;
import android.view.View;
import android.view.MotionEvent;
import android.view.ViewGroup;
import android.view.WindowManager;
import android.view.inputmethod.EditorInfo;
import android.widget.Button;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.ImageView;
import android.widget.ListView;
import android.widget.ProgressBar;
import android.widget.TextView;

import java.time.Duration;
import java.io.ByteArrayOutputStream;
import java.nio.charset.StandardCharsets;
import org.junit.After;
import org.junit.Before;
import org.junit.Test;
import org.junit.runner.RunWith;
import org.robolectric.Robolectric;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.android.controller.ActivityController;
import org.robolectric.annotation.Config;
import org.robolectric.annotation.GraphicsMode;
import org.robolectric.annotation.LooperMode;
import org.robolectric.shadows.ShadowToast;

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
        boolean photos = true;
        boolean emitInitial = true;
        public String myNickname() { return "水印昵称"; }
        public String myAccount() { return "fixture-account"; }
        public String peerName() { return "朋友"; }
        public void observe(PrivateChatActivity.Listener value) {
            listener = value;
            if (value != null && emitInitial) value.onState(PrivateChatActivity.Phase.INVITED, "");
        }
        public void accept() { accepted++; listener.onState(PrivateChatActivity.Phase.VERIFY, "1234-ABCD-EF00"); }
        public void confirm() { verified++; listener.onState(PrivateChatActivity.Phase.CONFIRMED_WAIT, "1234-ABCD-EF00"); }
        public boolean supportsPhotos() { return photos; }
        public boolean sendText(byte[] text) { sent = new String(text, StandardCharsets.UTF_8); return true; }
        public boolean sendPhoto(byte[] jpeg) { return photos; }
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
                (v instanceof TextView && label.contentEquals(((TextView)v).getText())) ||
                (v.getContentDescription() != null && label.contentEquals(v.getContentDescription()))))
            return type.cast(v);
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

    @Test public void firstFrameHasProtectedWaitingContentBeforeObserverReportsState() {
        session.emitInitial = false;
        PrivateChatActivity ui = show(request());
        assertTrue((ui.getWindow().getAttributes().flags & WindowManager.LayoutParams.FLAG_SECURE) != 0);
        assertNotNull(find(root(), TextView.class, "正在打开密聊"));
        assertNotNull(find(root(), ProgressBar.class, null));
        assertNull(find(root(), EditText.class, null));
        byte[] early = "not ready".getBytes(StandardCharsets.UTF_8);
        session.listener.onText(false, early);
        assertArrayEquals(new byte[early.length], early);
        find(root(), Button.class, "退出").performClick();
        assertEquals(1, session.left);
        assertNull(session.listener);
        assertTrue(ui.isFinishing());
    }

    @Test public void protocolStepsStayResponsiveAndDuplicateStatesDoNotRebuildTheCard() {
        show(request());
        assertNotNull(find(root(), TextView.class, "连接步骤 1 / 3"));
        TextView invitation = find(root(), TextView.class, "收到密聊邀请");
        session.listener.onState(PrivateChatActivity.Phase.INVITED, "");
        assertSame(invitation, find(root(), TextView.class, "收到密聊邀请"));
        find(root(), Button.class, "同意邀请").performClick();
        TextView code = find(root(), TextView.class, "1234-ABCD-EF00");
        assertNotNull(find(root(), TextView.class, "连接步骤 2 / 3"));
        session.listener.onState(PrivateChatActivity.Phase.VERIFY, "1234-ABCD-EF00");
        assertSame(code, find(root(), TextView.class, "1234-ABCD-EF00"));
        assertNull(find(root(), EditText.class, null));
        find(root(), Button.class, "已和好友核对，安全码相同").performClick();
        assertNotNull(find(root(), ProgressBar.class, null));
        assertNull(find(root(), EditText.class, null));
        session.listener.onState(PrivateChatActivity.Phase.ACTIVE, "");
        assertNotNull(find(root(), EditText.class, null));
        assertNull(find(root(), ProgressBar.class, null));
    }

    @Test public void duplicateSuppressionCannotHideAChangedSecurityCode() {
        PrivateChatActivity ui = show(request());
        find(root(), Button.class, "同意邀请").performClick();
        session.listener.onState(PrivateChatActivity.Phase.VERIFY, "FFFF-FFFF-FFFF");
        assertTrue(ui.isFinishing());
        assertNull(find(root(), EditText.class, null));
        assertEquals(1, session.left);
        assertNull(session.listener);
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
        session.listener.onText(false, "too early".getBytes(StandardCharsets.UTF_8));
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
        session.listener.onText(false, "reply".getBytes(StandardCharsets.UTF_8));
        assertEquals(2, find(root(), ListView.class, null).getCount());
        Bundle saved = new Bundle();
        screen.saveInstanceState(saved);
        assertTrue(saved.isEmpty());
        draft.setText("private draft");
        find(root(), Button.class, "退出").performClick();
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

    @Test public void peerDepartureClearsConversationAndFinishesImmediately() {
        PrivateChatActivity ui = show(request());
        acceptAndConnect();
        session.listener.onText(false, "private message".getBytes(StandardCharsets.UTF_8));
        session.listener.onState(PrivateChatActivity.Phase.CLOSED, "对方已离开");
        assertNull(find(root(), ListView.class, null));
        assertNull(find(root(), EditText.class, null));
        assertEquals("对方已离开", ShadowToast.getTextOfLatestToast());
        assertNull(session.listener);
        assertTrue(ui.isFinishing());
        assertFalse(PrivateChatActivity.isOpeningOrVisible());
    }

    @Test public void staleCallbacksAndDestructionCannotCloseNextSession() {
        PrivateChatActivity old = show(request());
        PrivateChatActivity.Listener late = session.listener;
        late.onState(PrivateChatActivity.Phase.CLOSED, "对方已离开");
        assertTrue(old.isFinishing());
        FakeSession next = new FakeSession();
        assertTrue(PrivateChatActivity.open(host.get(), next));
        Intent launch = shadowOf(host.get()).getNextStartedActivity();
        ActivityController<PrivateChatActivity> previous = screen;
        PrivateChatActivity current = show(launch);
        previous.pause().stop().destroy();
        late.onState(PrivateChatActivity.Phase.CLOSED, "旧会话回调");
        byte[] stale = "old message".getBytes(StandardCharsets.UTF_8);
        late.onText(false, stale);
        assertArrayEquals(new byte[stale.length], stale);
        assertFalse(current.isFinishing());
        assertTrue(PrivateChatActivity.isOpeningOrVisible());
        assertNotNull(next.listener);
        assertEquals(0, next.left);
        assertEquals(1, session.left);
    }

    @Test public void transportCannotOpenComposerBeforeLocalVerification() {
        show(request());
        session.listener.onState(PrivateChatActivity.Phase.ACTIVE, "");
        assertNull(find(root(), EditText.class, null));
        assertEquals(1, session.left);
    }

    @Test public void incompatiblePeerCanStillChatAndDoesNotLaunchAPicker() {
        session.photos = false;
        show(request());
        assertNull(find(root(), Button.class, "照片"));
        acceptAndConnect();
        find(root(), Button.class, "照片").performClick();
        assertNotNull(find(root(), TextView.class, "对方需要更新 JIMI 才能接收密聊照片。"));
        assertNotNull(find(root(), EditText.class, null));
    }

    @Test @GraphicsMode(GraphicsMode.Mode.NATIVE)
    public void photoPreviewTextAndIndicesAreWipedOnExitAndLatePhotoIsDiscarded() throws Exception {
        show(request());
        PrivateChatActivity.Listener late = session.listener;
        byte[] early = {11, 22};
        late.onPhoto(false, early);
        assertArrayEquals(new byte[early.length], early);
        acceptAndConnect();
        byte[] message = "private".getBytes(StandardCharsets.UTF_8);
        late.onText(false, message);
        assertArrayEquals(new byte[message.length], message);
        ListView list = find(root(), ListView.class, null);
        PrivateChatTranscript adapter = (PrivateChatTranscript)list.getAdapter();
        PrivateChatTranscript.Line text = adapter.getItem(0);
        char[] chars = text.text;
        FrameLayout oldRow = (FrameLayout)adapter.getView(0, null, list);
        assertEquals("private", ((TextView)oldRow.getChildAt(0)).getText().toString());
        byte[] jpeg = sampleJpeg();
        late.onPhoto(false, jpeg);
        PrivateChatTranscript.Line photo = adapter.getItem(1);
        awaitPhoto(photo);
        assertArrayEquals(new byte[jpeg.length], jpeg);
        Bitmap displayed = photo.bitmap;
        assertNotNull(displayed);
        View photoRow = adapter.getView(1, null, list);
        photoRow.performClick();
        ImageView preview = find(root(), ImageView.class, "关闭密聊照片");
        assertNotNull(preview);
        late.onState(PrivateChatActivity.Phase.CLOSED, "对方已离开");
        assertNull(preview.getDrawable());
        assertNull(((ImageView)((FrameLayout)photoRow).getChildAt(0)).getDrawable());
        assertTrue(displayed.isRecycled());
        assertNull(text.text);
        assertArrayEquals(new char[chars.length], chars);
        assertNull(oldRow.getTag());
        assertNull(photoRow.getTag());
        assertNull(photo.bitmap);
        assertEquals(0, adapter.getCount());
        byte[] stale = {33, 44};
        late.onPhoto(false, stale);
        assertArrayEquals(new byte[stale.length], stale);
        assertEquals(1, session.left);
    }

    private static byte[] sampleJpeg() {
        Bitmap source = Bitmap.createBitmap(10, 9, Bitmap.Config.ARGB_8888);
        source.eraseColor(0xff0077aa);
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        assertTrue(source.compress(Bitmap.CompressFormat.JPEG, 90, out));
        source.recycle();
        return out.toByteArray();
    }

    @Test public void doubleTapFitsTallPhotoToWidthAndDragReadsBothEnds() {
        PrivatePhotoView view = new PrivatePhotoView(host.get());
        Bitmap bitmap = Bitmap.createBitmap(200, 2000, Bitmap.Config.ARGB_8888);
        bitmap.setDensity(Bitmap.DENSITY_NONE);
        view.setImageBitmap(bitmap);
        view.layout(0, 0, 400, 800);
        long t = android.os.SystemClock.uptimeMillis();
        touch(view, t, t, MotionEvent.ACTION_DOWN, 200, 400);
        touch(view, t, t + 10, MotionEvent.ACTION_UP, 200, 400);
        touch(view, t + 90, t + 90, MotionEvent.ACTION_DOWN, 200, 400);
        touch(view, t + 90, t + 100, MotionEvent.ACTION_UP, 200, 400);
        float[] matrix = new float[9];
        view.getImageMatrix().getValues(matrix);
        assertEquals(2f, matrix[Matrix.MSCALE_X], .001f);
        assertEquals(0f, matrix[Matrix.MTRANS_X], .001f);
        touch(view, t + 500, t + 500, MotionEvent.ACTION_DOWN, 200, 400);
        touch(view, t + 500, t + 580, MotionEvent.ACTION_MOVE, 200, -4000);
        view.getImageMatrix().getValues(matrix);
        assertEquals(-3200f, matrix[Matrix.MTRANS_Y], .01f);
        touch(view, t + 500, t + 650, MotionEvent.ACTION_MOVE, 200, 4000);
        view.getImageMatrix().getValues(matrix);
        assertEquals(0f, matrix[Matrix.MTRANS_Y], .01f);
        touch(view, t + 500, t + 660, MotionEvent.ACTION_UP, 200, 400);
        view.setImageDrawable(null);
        bitmap.recycle();
    }

    private static void touch(View view, long start, long time, int action, int x, int y) {
        MotionEvent e = MotionEvent.obtain(start, time, action, x, y, 0);
        try { view.onTouchEvent(e); } finally { e.recycle(); }
    }

    private static void awaitPhoto(PrivateChatTranscript.Line line) throws InterruptedException {
        for (int i = 0; i < 200; i++) {
            synchronized (line) { if (line.bitmap != null) break; }
            Thread.sleep(5);
        }
        shadowOf(Looper.getMainLooper()).idle();
        assertNotNull(line.bitmap);
    }

}
