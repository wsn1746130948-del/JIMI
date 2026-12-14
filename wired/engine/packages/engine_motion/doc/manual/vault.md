# 本地加密区与自动登录

密码验证成功后自动加密保存。下次启动时，宿主在前台且设备解锁后调用 autoLogin。私聊、群聊和登录信息分开管理。

## 在手机上试

点首页 wired 旁的锁图标。点「运行本机自检」可验证本机的加密读写、账户隔离和清除。它使用两个专用演示账号，检查结束会尝试清理。页面不会显示或接收真实密码、聊天内容和密钥。

另有「重启自动登录」演示。点一次「模拟登录」，等到显示已保存。彻底退出应用进程再打开，点锁图标查看本次启动的状态。自动登录由首页启动时触发。点「退出模拟账号」后重新打开，状态应为未登录。重启演示账号独立于自检账号，保存的是随机口令和它的本机测试校验值。没有 Jimi 服务器或真实账号参与。

## 接入自己的认证接口

Flutter 工程依赖 engine_core、engine_vault、engine_vault_android。自绘应用可以完全不依赖动画模块。装配时登记 VaultModule(adapter: const AndroidVaultAdapter())。先启动主模块，按当前受信账号的内部编号获取 VaultAccount。以下示例中的 verify 必须由宿主连接自己的服务端认证器。

```dart
import 'dart:typed_data';
import 'package:engine_core/engine_core.dart';
import 'package:engine_vault/engine_vault.dart';
import 'package:engine_vault_android/engine_vault_android.dart';

Future<EngineCore> startVault() async {
  final engine = EngineCore()
    ..register(VaultModule(adapter: const AndroidVaultAdapter()));
  await engine.start();
  return engine;
}

Future<LoginResult> signIn(EngineCore engine, String uid,
    Uint8List password, Authenticate verify) async {
  try {
    return await engine.service<SecureVault>().account(uid)
        .signIn(password, verify);
  } finally {
    password.fillRange(0, password.length, 0);
  }
}

Future<LoginResult> restore(EngineCore engine, String uid,
    Authenticate verify) =>
    engine.service<SecureVault>().account(uid).autoLogin(verify);

Future<void> signOut(EngineCore engine, String uid) =>
    engine.service<SecureVault>().account(uid).clearCredentials();
```

密码只在 signIn 的回调明确返回 success 后写入。回调拿到的是临时字节，结束时清零，禁止保留、打印、拼入异常或交给 UI。不要把密码作为普通 secret 保存。只有宿主收到最终 success 后才提交登录状态。收到 missing 显示登录页。自动验证明确被拒绝时返回 rejected 并清除已保存的密码与凭证。超时、网络错误、临时锁定和需要进一步确认时返回 unavailable，保留原记录，不要反复重试。需要多因素认证时仍按服务器要求完成验证。引擎不代替服务器判定用户身份。

退出先停止本账号的新请求，清除服务端会话及宿主内存，并等待 clearCredentials 完成。此操作保留聊天资料。明确删除此设备的账号数据时才调用 erase。忘记单个密码可用 forgetPassword。切换账号时应丢弃前一个账号的句柄，使用新账号的内部 ID。调用方自行处理服务端撤销，不能把删除本机记录当成服务端注销。

## 聊天与凭证分区

按账号、VaultKind、记录编号调用 write、read 和 remove。ID 使用 1 至 128 个 ASCII 字母、数字或 ._@:-，建议使用不含个人资料的内部编号。无此记录返回 null。密码为 1 至 1024 字节，其他单条为 1 至 1048576 字节。用完可写字节后尽快清零。

credential 保存登录令牌等凭证，identityKey 用于协议需要的身份材料。privateSession 和 privateMessage 保存私聊状态和本地消息。groupKey、groupSession、groupMessage 分别保存安全群密钥、群会话与群消息。群密钥编号要包含群内版本，具体轮换由聊天协议管理。attachmentKey 存附件密钥。secret 存其他保密数据。不要将大附件本体或无法导出的密钥硬塞到这里。

## Android 宿主

把 engine_vault_android/android/src/main/kotlin 加入 Android 应用的 Kotlin 源码目录。参照验收壳 MainActivity 的配置、恢复、暂停和销毁钩子接入 VaultBridge。仅在单进程内使用一个受信平台适配器。不要把通道暴露给网页、外部应用或任意脚本。Flet 需要宿主桥接，避免把密码或聊天密钥在 Python 与 Flutter 间反复传递。

密钥由 Android Keystore 管理，密码、登录凭证与聊天数据按账号使用独立 AES 密钥。文件在不备份目录内，AES-256-GCM 绑定账号、种类和记录号。路径由密钥化摘要生成。Android 15 及以上对 AES 密钥额外要求设备已解锁。旧系统依靠前台和系统锁状态检查与应用私有目录。系统未设置安全锁时保护较弱。没有逐次验证，也不使用后台登录服务。

## 故障与边界

捕获 VaultException 并只按 code 处理。locked、not_foreground 等待解锁或回前台。key_lost、corrupt 表示记录无法可信读取，应停止使用并走账号恢复或重新建立会话。禁止静默清库、重新生成覆盖旧密钥或写明文兜底。迁移旧版数据前先验证来源，每条加密写入后读回校验，全部成功才按原宿主策略清除旧副本。

本机静态加密不能代替端到端聊天协议，也无法抵御已获得应用进程控制权的攻击者。数据大小、数量和更改时间可能可见，单条记录不能独立防止旧密文回滚。卸载、清除应用数据、密钥丢失或换机可能使本机聊天资料无法恢复，正式启用前需设计可信设备迁移与恢复流程。
