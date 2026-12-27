// 维护说明（职责与约束）
// 管理员手机的设备身份桥：在 Android Keystore 中生成并持有签名私钥，只把公钥与设备名交给上层。
// 签名入口仅接受规定格式的登录挑战，避免成为可签任意数据的通用接口；forget 用于解绑后的本地密钥清理。
// MethodChannel 使用后台任务队列；handle 的同步锁防止并发创建或删除同一别名。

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
        // 设备绑定不依赖某个 Activity。通道随 Flutter 引擎注册，密钥操作放到后台队列，
        // 避免设备首次创建密钥时阻塞配对界面的输入与动画。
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

    // 审阅说明：跨方法同步保护同一 Keystore 别名，避免 identity 创建与 forget 删除发生交错。
    private static synchronized void handle(Context context, MethodCall call, MethodChannel.Result result) {
        try {
            KeyStore store = KeyStore.getInstance(STORE);
            store.load(null);
            switch (call.method) {
                case "identity":
                    // 同一安装重复查询 identity 要返回同一身份，只有别名不存在时才创建密钥。
                    // name 帮助管理员认出待绑定手机，设备名称可能相同或被改动，不能拿它代替公钥。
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
                // 审阅说明：签名只接受固定登录域及 64 位挑战，私钥不导出，也不提供任意数据签名能力。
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
                // 审阅说明：删除本机绑定私钥不等于服务端解绑；绑定状态仍由上层业务流程管理。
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
