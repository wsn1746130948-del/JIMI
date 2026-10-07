import 'package:flet/flet.dart';

import 'liquid_surface.dart';

class LiquidCapabilityService extends FletService {
  LiquidCapabilityService({required super.control});

  @override
  void init() {
    super.init();
    control.addInvokeMethodListener(_invoke);
  }

  Future<dynamic> _invoke(String method, dynamic arguments) async {
    if (method != 'capabilities') {
      throw StateError('Unknown liquid-glass capability method: $method');
    }
    return LiquidProgram.capabilities();
  }

  @override
  void dispose() {
    control.removeInvokeMethodListener(_invoke);
    super.dispose();
  }
}
