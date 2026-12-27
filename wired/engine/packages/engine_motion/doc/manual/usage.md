# 用量与授权

用 UsageInformation 请求一次本机报告，订阅只读结果。

## 手机上的授权流程

从「动效」页顶部点「用量」打开本机用量，阅读用途，点「前往系统设置」。在 Android 使用情况访问页中找到「wired」，自行选择是否开启。返回后点「读取最近 7 天」才会读取统计。系统可能限制侧载应用或缺少授权入口，拒绝权限仍可使用其他功能。

窗口覆盖今天和此前六个自然日，历史长度、时间桶与可见的应用受系统限制。归类依据是已确认的包名和可见的启动项。未匹配到可见名称的用量另列。前台时长不能说明用户的喜好，也不能还原每次启动。

## 功能板块只消费状态

启动时从主模块取 UsageInformation，传给用量功能板块。为每次查看打开一个会话，监听 changes 的同时读取初始 state。下方示例的 attach 只检查授权，不发起查询。

```dart
import 'dart:async';
import 'package:engine_usage/usage_information.dart';

class UsageView {
  UsageView(UsageInformation info) : session = info.openSession();
  final UsageSession session;
  StreamSubscription<UsageState>? _subscription;

  Future<void> attach(void Function(UsageState) render) async {
    _subscription = session.changes.listen(render);
    render(session.state);
    await session.setForeground(true);
  }

  Future<void> onReadPressed() => session.refresh();

  Future<void> dispose() async {
    session.close();
    await _subscription?.cancel();
  }
}
```

将设置按钮接到 openSettings()，清空按钮接到 clear()。只有 state.access 为 granted 并且没有正在进行的查询时，才启用读取按钮。访问 state.report 查看 categories、visibleApps 和 unmatchedApps。报告为空表示没有当前结果；有报告且 totalForegroundMs 为零表示已查询但没有可计量时长。

## 离开与撤权

离开板块或进入后台时传 setForeground(false)，回来再传 true。前台展示结果时，配套模块定时复查授权。清空、失去前台或检测到撤权后，旧报告及尚未完成的请求失效。读取结果的控件可用 state.revision 作为背景图层的键，及时释放旧纹理。

报告只在本次查看期间保留。撤权可再次进入系统设置关闭访问。系统自身保存的用量历史由 Android 管理。此验收壳无网络权限，离线材料和动效不依赖本机用量。
