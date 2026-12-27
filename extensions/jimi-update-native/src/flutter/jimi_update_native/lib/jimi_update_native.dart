// 维护说明（职责与约束）
// 原生扩展的 Dart 公共导出入口；具体状态与资源生命周期由对应 src 实现持有。
// 新增导出需保持客户端能力探测与 Python 控件协议同步，避免仅导出类却没有注册实现。

library;

export 'src/extension.dart' show Extension;
export 'src/update_native.dart' show UpdateNativeBridge, UpdateNativeService;
