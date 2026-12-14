# engine_vault_android · 加密区 Android 适配器

Flutter 宿主同时依赖 `engine_core`、`engine_vault` 与本包，按[加密区契约](../engine_vault/README.md)在启动前装配。调用方只获取 `SecureVault`。适配器使用宿主实现的 `wired/vault/v1` 通道，包内提供原生源码，宿主需要显式挂载，通道缺失时返回 `unavailable`，不回退到明文存储。

```dart
import 'package:engine_core/engine_core.dart';
import 'package:engine_vault/engine_vault.dart';
import 'package:engine_vault_android/engine_vault_android.dart';

final engine = EngineCore()
  ..register(VaultModule(adapter: const AndroidVaultAdapter()));
```

| 方法 | 参数 | 结果 |
| --- | --- | --- |
| `write` | `account`、`kind`、`record`、`value`（Uint8List） | null |
| `read` | `account`、`kind`、`record` | Uint8List 或缺失时 null |
| `remove` | `account`、`kind`、`record` | null |
| `clearCredentials`、`erase` | `account` | null |

普通记录使用 `VaultKind` 对应的英文名称。口令专用 `kind=password`、`record=login`。桥接层只传本次操作所需字段，异常只保留约定错误码。禁止往日志写入通道参数、返回值、设备验证详情。

原生端须校验账号、记录、类型和长度，限定账号范围，负责加密存储、密钥管理和设备锁检查。只在应用前台且设备已解锁时读写数据。宿主通过可信认证回调调用 `signIn` 和 `autoLogin`，手动登录成功后自动保存，自动登录明确被拒绝时清掉该账号的口令与登录凭证。把 Flutter 包接入新宿主时须同步移植对应 Kotlin 实现与生命周期处理。

## 原生接线

Android API 26 及以上。在应用子工程的 android 配置中加入 `sourceSets.getByName("main").java.srcDir("../../../packages/engine_vault_android/android/src/main/kotlin")`，按实际相对路径调整。使用 Kotlin 2.2 及以上。此方式直接编入应用，不自动注册插件。

参照 [MainActivity](../../example/android/app/src/main/kotlin/dev/example/engine_acceptance/MainActivity.kt) 创建 `dev.wired.vault.VaultBridge(activity, messenger)` 并转发 onResume、onPause、close。包内 [VaultStore](android/src/main/kotlin/dev/wired/vault/VaultStore.kt) 负责认证加密和文件操作，[AndroidVaultKeys](android/src/main/kotlin/dev/wired/vault/AndroidVaultKeys.kt) 负责 Android Keystore。宿主使用单进程。验收应用不会注册到其他应用的 Keystore 空间。

从项目根目录执行 `bash example/tool/verify_vault_jvm.sh`，测试使用内存 JCE 密钥和临时目录。详细存储格式、接入和恢复边界见[加密区接入](../../docs/加密区接入.md)。

在本目录执行 `flutter pub get`、`flutter test`。测试从主模块解析公开服务后通过模拟通道验证字段、自动登录、失败码、异常响应和迟到回调。要验证锁屏、密钥失效与重启后的持久性，另在目标 Android 系统执行设备测试。
