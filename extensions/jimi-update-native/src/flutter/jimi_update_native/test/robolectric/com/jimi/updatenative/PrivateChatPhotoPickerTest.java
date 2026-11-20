// 测试阅读说明：本文件覆盖“Private Chat Photo Picker”的回归场景。
// 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
// 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

package com.jimi.updatenative;

import android.Manifest;
import android.app.Activity;
import android.app.Dialog;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.graphics.Color;
import android.media.ExifInterface;
import android.os.CancellationSignal;
import android.os.Looper;
import android.database.Cursor;
import android.provider.MediaStore;
import android.view.WindowManager;
import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.DataOutputStream;
import java.io.IOException;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.charset.StandardCharsets;
import org.junit.Test;
import org.junit.runner.RunWith;
import org.robolectric.Robolectric;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.android.controller.ActivityController;
import org.robolectric.annotation.Config;
import org.robolectric.annotation.GraphicsMode;
import org.robolectric.shadows.ShadowDialog;
import static org.junit.Assert.*;
import static org.robolectric.Shadows.shadowOf;

@RunWith(RobolectricTestRunner.class)
@Config(sdk = 33)
public class PrivateChatPhotoPickerTest {
    @Test public void malformedBoundsCannotRequestAnOversizeDecode() throws Exception {
        assertEquals(4, PrivateChatPhotoPicker.sample(4200, 3800, 4096, 1600 * 1600));
        assertEquals(1, PrivateChatPhotoPicker.sample(192, 150, 192, 192 * 192));
        assertEquals(1, PrivateChatPhotoPicker.sample(256, 4096, 4096, 1024 * 1024));
        assertThrows(IOException.class, () -> PrivateChatPhotoPicker.sample(32768, 32768, 4096, 1600 * 1600));
        assertThrows(IOException.class, () -> PrivateChatPhotoPicker.sample(-1, 80, 192, 192 * 192));
        assertThrows(IOException.class, () -> PrivateChatPhotoPicker.sample(128, 128, 0, 192 * 192));
    }

    @Test @GraphicsMode(GraphicsMode.Mode.NATIVE)
    public void pixelReencodingDropsOriginalExifAndFileComments() throws Exception {
        String description = "JIMI-PRIVATE-LOCATION-TEST";
        Bitmap pixels = Bitmap.createBitmap(96, 64, Bitmap.Config.ARGB_8888);
        pixels.eraseColor(Color.CYAN);
        byte[] jpeg = PrivateChatPhotoPicker.encode(pixels, new CancellationSignal());
        byte[] ascii = (description + "\0").getBytes(StandardCharsets.US_ASCII);
        ByteBuffer tiff = ByteBuffer.allocate(26 + ascii.length).order(ByteOrder.LITTLE_ENDIAN);
        tiff.put((byte)'I').put((byte)'I').putShort((short)42).putInt(8).putShort((short)1)
                .putShort((short)0x010e).putShort((short)2).putInt(ascii.length).putInt(26).putInt(0).put(ascii);
        ByteArrayOutputStream tagged = new ByteArrayOutputStream();
        try (DataOutputStream out = new DataOutputStream(tagged)) {
            out.write(jpeg, 0, 2);
            out.writeShort(0xffe1); out.writeShort(2 + 6 + tiff.capacity());
            out.write(new byte[]{'E','x','i','f',0,0}); out.write(tiff.array());
            out.write(jpeg, 2, jpeg.length - 2);
        }
        byte[] album = tagged.toByteArray();
        assertEquals(description, new ExifInterface(new ByteArrayInputStream(album))
                .getAttribute(ExifInterface.TAG_IMAGE_DESCRIPTION));
        Bitmap decoded = BitmapFactory.decodeByteArray(album, 0, album.length);
        byte[] sent = PrivateChatPhotoPicker.encode(decoded, new CancellationSignal());
        assertTrue(sent.length <= PrivateChatWire.MAX_PHOTO);
        assertFalse(new String(sent, StandardCharsets.ISO_8859_1).contains(description));
        assertNull(new ExifInterface(new ByteArrayInputStream(sent)).getAttribute(ExifInterface.TAG_IMAGE_DESCRIPTION));
        Bitmap result = BitmapFactory.decodeByteArray(sent, 0, sent.length);
        assertEquals(96, result.getWidth());
        assertEquals(64, result.getHeight());
        assertTrue(Color.green(result.getPixel(10,10)) > 200);
        PrivateChatPhotoPicker.erase(result);
        PrivateChatPhotoPicker.erase(decoded);
        PrivateChatPhotoPicker.erase(pixels);
        assertTrue(pixels.isRecycled());
    }

    @Test public void visibleGalleryIsSecureAndCloseCannotDeliverLateGalleryResults() {
        try (ActivityController<Activity> controller = Robolectric.buildActivity(Activity.class).setup()) {
            Activity host = controller.get();
            shadowOf(host.getApplication()).grantPermissions(Manifest.permission.READ_MEDIA_IMAGES);
            // Initialize the test provider on the main thread. Its one-time
            // Robolectric native library extraction must not race shutdownNow().
            try (Cursor ignored = host.getContentResolver().query(MediaStore.Images.Media.EXTERNAL_CONTENT_URI,
                    new String[]{MediaStore.Images.Media._ID}, null, null, null)) { }
            PrivateChatPhotoPicker picker = new PrivateChatPhotoPicker(host,
                    bytes -> fail("late delivery after close"), reason -> fail("late error after close"));
            picker.open();
            Dialog dialog = ShadowDialog.getLatestDialog();
            assertNotNull(dialog);
            assertTrue((dialog.getWindow().getAttributes().flags & WindowManager.LayoutParams.FLAG_SECURE) != 0);
            assertTrue(dialog.isShowing());
            picker.close();
            shadowOf(Looper.getMainLooper()).idle();
            assertFalse(dialog.isShowing());
            picker.open();
            assertFalse(dialog.isShowing());
        }
    }
}
