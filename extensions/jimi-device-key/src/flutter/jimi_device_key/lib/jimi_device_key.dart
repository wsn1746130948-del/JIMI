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
  void dispose() {
    control.removeInvokeMethodListener(_invoke);
    super.dispose();
  }
}
