import 'package:flet/flet.dart';

import 'update_native.dart';

class Extension extends FletExtension {
  @override
  FletService? createService(Control control) =>
      control.type == 'JimiUpdateNative'
      ? UpdateNativeService(control: control)
      : null;
}
