package com.jimi.updatenative;

import static org.junit.Assert.*;
import android.app.Activity;
import android.widget.FrameLayout;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.atomic.AtomicBoolean;
import javax.crypto.AEADBadTagException;
import javax.crypto.Cipher;
import org.json.JSONObject;
import org.junit.Test;
import org.junit.runner.RunWith;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.Robolectric;
import org.robolectric.annotation.Config;

@RunWith(RobolectricTestRunner.class)
@Config(sdk=33)
public class SecureGroupFilesTest {
    @Test public void latePreviewIsWipedWhenTheChatChangesInsideTheSameWindow() throws Exception {
        Activity host = Robolectric.buildActivity(Activity.class).setup().windowFocusChanged(true).get();
        FrameLayout root = new FrameLayout(host);
        host.setContentView(root);
        JSONObject file = new JSONObject().put("mime", "text/plain");
        AtomicBoolean samePage = new AtomicBoolean(true);
        byte[] visible = "fixture".getBytes(StandardCharsets.UTF_8);
        SecureGroupPreview.show(host, file, visible, samePage::get);
        assertEquals(1, root.getChildCount());
        root.removeAllViews();
        assertArrayEquals(new byte[visible.length], visible);

        byte[] late = "previous group".getBytes(StandardCharsets.UTF_8);
        samePage.set(false);
        SecureGroupPreview.show(host, file, late, samePage::get);
        assertEquals(0, root.getChildCount());
        assertArrayEquals(new byte[late.length], late);
    }

    @Test public void encryptedFilePartsCannotMoveBetweenGroupsOrChangeOrder() throws Exception {
        byte[] key = new byte[32], content = {1, 2, 3};
        byte[] cipher = SecureGroupFiles.crypt(Cipher.ENCRYPT_MODE,key,"group","blob",1,3,content);
        assertArrayEquals(content, SecureGroupFiles.crypt(Cipher.DECRYPT_MODE,key,"group","blob",1,3,cipher));
        assertThrows(AEADBadTagException.class, () -> SecureGroupFiles.crypt(Cipher.DECRYPT_MODE,key,"other","blob",1,3,cipher));
        assertThrows(AEADBadTagException.class, () -> SecureGroupFiles.crypt(Cipher.DECRYPT_MODE,key,"group","blob",2,3,cipher));
        assertThrows(AEADBadTagException.class, () -> SecureGroupFiles.crypt(Cipher.DECRYPT_MODE,key,"group","blob",1,2,cipher));
        cipher[0] ^= 1;
        assertThrows(AEADBadTagException.class, () -> SecureGroupFiles.crypt(Cipher.DECRYPT_MODE,key,"group","blob",1,3,cipher));
    }
}
