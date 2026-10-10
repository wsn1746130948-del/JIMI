import 'package:flet/flet.dart';
import 'package:flutter/widgets.dart';

import 'liquid_capability.dart';
import 'liquid_glass.dart';
import 'liquid_tabs.dart';
import 'liquid_contacts.dart';
import 'liquid_dialog.dart';
import 'liquid_page_frame.dart';
import 'scene_stack.dart';

class Extension extends FletExtension {
  @override
  Widget? createWidget(Key? key, Control control) {
    switch (control.type) {
      case 'JimiSceneStack':
        return SceneStackControl(key: key, control: control);
      case 'JimiLiquidPageFrame':
        return LiquidPageFrameControl(key: key, control: control);
      case 'JimiLiquidGlass':
        return LiquidGlassControl(key: key, control: control);
      case 'JimiLiquidTabs':
        return LiquidTabsControl(key: key, control: control);
      case 'JimiLiquidContacts':
        return LiquidContactsControl(key: key, control: control);
      case 'JimiLiquidDialog':
        return LiquidDialogControl(key: key, control: control);
      default:
        return null;
    }
  }

  @override
  FletService? createService(Control control) =>
      control.type == 'JimiLiquidCapability'
      ? LiquidCapabilityService(control: control)
      : null;
}
