// 维护说明（职责与约束）
// 把 Flet 服务调用转给 Android 设备密钥通道，供远控绑定和挑战登录使用。
// 通道返回的公钥、签名、设备名属于协议数据；不要把私钥复制到 Dart 或 Python 设置中。

import 'package:flet/flet.dart';
import 'package:flutter/services.dart';

class Extension extends FletExtension {
  @override
  FletService? createService(Control control) =>
      control.type == 'JimiDeviceKey' ? _DeviceKeyService(control: control) : null;
}

class _DeviceKeyService extends FletService {
  _DeviceKeyService({required super.control});
  static const _channel = MethodChannel('jimi/remote_device_key');

  @override
  void init() {
    super.init();
    control.addInvokeMethodListener(_invoke);
  }

  // 审阅说明：只透传三种公开操作；挑战内容最终由 Android 固定域规则验证，Dart 不持有私钥。
  Future<dynamic> _invoke(String method, dynamic arguments) {
    switch (method) {
      case 'identity':
      case 'sign':
      case 'forget':
        return _channel.invokeMethod<dynamic>(method, arguments);
      default:
        throw ArgumentError('Unknown device key method');
    }
  }

  @override
  // 审阅说明：移除本服务注册的 Flet 调用监听，重建服务不会残留重复处理器。
  void dispose() {
    control.removeInvokeMethodListener(_invoke);
    super.dispose();
  }
}
