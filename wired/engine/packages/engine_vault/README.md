# engine_vault · 加密区配套模块

纯 Dart。只依赖 `engine_core`，由宿主提供可信存储适配器。登记或启动不会读取数据。使用宿主选定的稳定、不含隐私的内部账号 ID 获取句柄。账号分区不能替代登录授权。

```dart
import 'package:engine_core/engine_core.dart';
import 'package:engine_vault/engine_vault.dart';

Future<EngineCore> start(VaultAdapter adapter) async {
  final engine = EngineCore()..register(VaultModule(adapter: adapter));
  await engine.start();
  return engine;
}

VaultAccount accountFor(EngineCore engine, String accountId) =>
    engine.service<SecureVault>().account(accountId);
```

- `write(kind, recordId, bytes)`、`read(kind, recordId)`、`remove(kind, recordId)` 按账号、种类与记录 ID 区分记录。两个 ID 各限 1–128 个 ASCII 字符，允许字母、数字和 `._@:-`。普通记录 1–1,048,576 字节。仅记录缺失时读取返回 null。
- `signIn(password, authenticate)` 立即复制 1–1024 字节的输入，再向宿主验证一次。仅 `LoginResult.success` 后将副本交给平台加密保存。输错、暂时离线或验证回调抛错均不覆盖原记录。登录口令没有普通枚举入口。
- 宿主在应用前台恢复账号时调用 `autoLogin(authenticate)`。无记录返回 `missing`，不调用验证。已保存时将临时字节交给可信回调一次，用后清零。明确被拒绝（`rejected`）会清除本账号的登录口令与凭证。临时不可用（`unavailable`）或回调异常保留记录。存储错误另以 `VaultException` 报告。
- 回调由正式宿主接入自己的认证服务。不要保留、打印、传给界面或在回调里自行写入登录状态。先等待 `signIn` 或 `autoLogin` 返回成功，再提交当前账号的状态。验收时只用合成字节。仅在引擎启动时注册模块不会自动发起账号验证。
- `forgetPassword()` 只删除已记住的口令。`clearCredentials()` 删除该账号的口令和全部 `credential` 记录，保留其他记录。`erase()` 删除该账号所有种类的数据，包括密钥，须由宿主区分退出与销毁操作。
- 捕获 `VaultException`，依据 `code` 选择重试或提示。不要把设备锁定、应用处于后台、密钥不可用等错误当作空记录。平台桥见 [Android 适配器](../engine_vault_android/README.md)。

手动登录输入和普通写入字节归调用者，普通读取输出是调用者持有的新副本。用完在 `finally` 里调用 `bytes.fillRange(0, bytes.length, 0)`。模块在完成或停机时清理自己持有的可写临时缓冲。无法保证清除运行时、通道编码或系统内部的全部副本。不要记录标识、内容或用于调试的口令字符串。

同一账号的不同句柄共享当前登录尝试。发起新登录、清除登录信息或销毁该账号会立即作废上一次验证，旧回调不能把密码写回。已发出的写入与随后的清除按账号排队。停机前先等待需要完成的操作。`await engine.stop()` 撤销本轮服务及所有句柄，丢弃迟到的读取，不会回滚已交给平台的写入或删除。重启后重新获取服务。更换账号时停止消费上个账号的结果，清掉界面缓存。

本目录执行 `dart pub get` 和 `dart test`。测试使用合成字节与内存适配器，覆盖账号隔离、手动和自动登录、重启、登录失败、清除与停机竞争。Android 实现及接线见[Android 适配器](../engine_vault_android/README.md)。其他平台需提供同一契约的可信存储。
