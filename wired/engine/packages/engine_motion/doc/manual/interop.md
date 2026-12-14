# 互联与附近发现

多个功能板块可以共用一个前台会话。使用临时代号试发申请，在另一端手动同意。

## 两台手机

双方都在「动效」页点「附近」，开启蓝牙，点「开启 10 分钟」，按需允许「附近设备」。手机需支持同时广播、扫描和 GATT 服务。保持应用在前台，返回首页或进入其他板块仍可接收提醒。连续收到同一代号的广播约 3 秒后，会出现邀请卡。先核对对方屏幕上的本机临时代号，点「发送申请」。另一端出现「同意申请」，对方确认后两端才显示互相确认。发送失败可稍候重试。忽略后本次会话不再提醒同一代号。

只有一台手机时可点「单机演练」。约 4 秒后出现模拟设备 ABC123。发出申请后由演练程序模拟同意，整个过程不调用蓝牙。演练与蓝牙互斥，需要先停止才能切换。

## 授权与边界

仅测试临时好友流程。此包没有接入正式账号库，不知道两人在 Jimi 的真实关系。每次开启生成新的 64 位随机代号，只在本次会话有效。屏幕显示末六位方便当面核对。蓝牙信号可能穿墙，代号和信令可能被截获或仿冒，不能证明身份。不要传输敏感信息。

广播只携带协议标记、临时代号和功能位。无定位、互联网、后台服务和系统悬浮窗。切入后台、主动停止或最长 10 分钟到期都会清空临时结果。要撤回授权，在 Android 的应用信息中关闭「附近设备」。拒绝后仍可单机演练。系统蓝牙设置与用量权限相互独立。

## 给另一个功能板块使用

engine_interop 是纯 Dart 配套模块。engine_interop_android 连接宿主 Kotlin 桥。先复制配套桥文件并移植 MainActivity 的调用和 BLE 清单声明。一个宿主只装配一次。下面的示例登记互联模块并为第二个功能保留位 2。启动引擎不会触发系统授权。

```dart
import 'package:engine_core/engine_core.dart';
import 'package:engine_interop/engine_interop.dart';
import 'package:engine_interop/nearby_friends.dart';
import 'package:engine_interop_android/engine_interop_android.dart';

final other = LinkCapability(2);

Future<EngineCore> install() async {
  final core = EngineCore()
    ..register(InteropModule(transports: {
      'bluetooth': AndroidInteropAdapter(),
    }));
  await core.start();
  return core;
}

Future<LinkStatus> enableFromUserAction(EngineCore core) {
  final link = core.service<Interconnection>();
  return link.open('bluetooth', {NearbyFriends.channel, other});
}

Stream<LinkSignal> listenForOtherFeature(Interconnection link) =>
    link.signals(other);

Future<bool> sendForOtherFeature(Interconnection link, LinkPeer peer) =>
    link.send(peer, other, 1);
```

宿主把本次允许发现的功能合并后调用 open。每个功能使用约定的独立单比特值，候选从 link.state.peers 读取，订阅 link.changes 并用 peer.supports(other) 过滤。双方都声明相应功能时才能收发该功能的 1 到 255 号信令。发送成功表示接收端的互联层已接收。业务确认要由独立回复表达。销毁板块时取消它的订阅，宿主管理整场会话，切到后台调用 link.close()，进程内引擎停用时等待 core.stop()。

## 接入正式好友服务

nearby_friends.dart 是按需导入的临时邀请协议。只有 relationFor 明确返回 PeerRelation.stranger 的对象才会进入提示。关系变动时调用 refreshRelations()。正式接入要由宿主验证身份，提供含自己、已有好友、黑名单、待处理和未知状态的关系来源，改用正式的申请与审批接口。临时代号不应写入账号库。新增传输方式实现 LinkTransport 并在启动时登记，主模块无需改动。

