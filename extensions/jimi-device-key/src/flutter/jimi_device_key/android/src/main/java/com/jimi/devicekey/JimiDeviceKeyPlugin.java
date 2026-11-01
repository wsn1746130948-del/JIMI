package com.jimi.devicekey;

import android.content.Context;
import android.os.Build;
import android.provider.Settings;
import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyProperties;
import android.util.Base64;
import io.flutter.embedding.engine.plugins.FlutterPlugin;
import io.flutter.plugin.common.BinaryMessenger;
import io.flutter.plugin.common.MethodCall;
import io.flutter.plugin.common.MethodChannel;
import io.flutter.plugin.common.StandardMethodCodec;
import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.security.KeyPairGenerator;
import java.security.KeyStore;
import java.security.PrivateKey;
import java.security.Signature;
import java.security.spec.ECGenParameterSpec;
import java.util.HashMap;
import java.util.Map;

public final class JimiDeviceKeyPlugin implements FlutterPlugin {
    private static final String STORE = "AndroidKeyStore";
    private static final String ALIAS = "jimi.remote.admin.device.v1";
    private static final String LOGIN_CHALLENGE = "JIMI-REMOTE-DEVICE-LOGIN-V1\n[0-9a-f]{64}";
    private MethodChannel channel;

    @Override public void onAttachedToEngine(FlutterPluginBinding binding) {
        BinaryMessenger messenger = binding.getBinaryMessenger();
        Context context = binding.getApplicationContext();
        channel = new MethodChannel(messenger, "jimi/remote_device_key",
                StandardMethodCodec.INSTANCE, messenger.makeBackgroundTaskQueue());
        channel.setMethodCallHandler((call, result) -> handle(context, call, result));
    }

    @Override public void onDetachedFromEngine(FlutterPluginBinding binding) {
        channel.setMethodCallHandler(null);
    }

    private static String deviceName(Context context) {
        try {
            String name = Settings.Global.getString(context.getContentResolver(), "device_name");
            if (name != null && !name.trim().isEmpty()) return name.trim();
        } catch (SecurityException ignored) {
            // Some devices expose only their model to ordinary applications.
        }
        return Build.MODEL == null || Build.MODEL.trim().isEmpty() ? "Android" : Build.MODEL;
    }

    private static synchronized void handle(Context context, MethodCall call, MethodChannel.Result result) {
        try {
            KeyStore store = KeyStore.getInstance(STORE);
            store.load(null);
            switch (call.method) {
                case "identity":
                    if (!store.containsAlias(ALIAS)) {
                        KeyPairGenerator generator = KeyPairGenerator.getInstance(KeyProperties.KEY_ALGORITHM_EC, STORE);
                        generator.initialize(new KeyGenParameterSpec.Builder(ALIAS, KeyProperties.PURPOSE_SIGN)
                                .setAlgorithmParameterSpec(new ECGenParameterSpec("secp256r1"))
                                .setDigests(KeyProperties.DIGEST_SHA256).build());
                        generator.generateKeyPair();
                    }
                    Map<String, String> identity = new HashMap<>();
                    identity.put("public_key", Base64.encodeToString(
                            store.getCertificate(ALIAS).getPublicKey().getEncoded(), Base64.NO_WRAP));
                    identity.put("name", deviceName(context));
                    result.success(identity);
                    return;
                case "sign":
                    String challenge = call.argument("challenge");
                    if (challenge == null || !challenge.matches(LOGIN_CHALLENGE)) {
                        throw new GeneralSecurityException("Invalid challenge");
                    }
                    Signature signature = Signature.getInstance("SHA256withECDSA");
                    signature.initSign((PrivateKey) store.getKey(ALIAS, null));
                    signature.update(challenge.getBytes(StandardCharsets.US_ASCII));
                    result.success(Base64.encodeToString(signature.sign(), Base64.NO_WRAP));
                    return;
                case "forget":
                    store.deleteEntry(ALIAS);
                    result.success(true);
                    return;
                default:
                    result.notImplemented();
            }
        } catch (Exception e) {
            result.error("device_key_unavailable", "Android 设备密钥操作失败，请解锁手机后重试。", null);
        }
    }
}
