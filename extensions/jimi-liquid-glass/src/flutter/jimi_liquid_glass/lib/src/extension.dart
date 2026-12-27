// 维护说明（职责与约束）
// Flet 扩展注册表：根据控件／服务类型创建项目对应的原生实现。
// 类型名称是跨 Python 与 Flutter 的协议，不可只改一端；未识别类型交回宿主处理。

import 'package:flet/flet.dart';
import 'package:flutter/widgets.dart';

import 'liquid_capability.dart';
import 'liquid_glass.dart';
import 'liquid_tabs.dart';
import 'liquid_contacts.dart';
import 'liquid_dialog.dart';
import 'liquid_page_frame.dart';
import 'primary_motion_scope.dart';
import 'scene_stack.dart';
import 'primary_pages.dart';
import 'compose_primary.dart';
import 'embedded_browser.dart';
import 'feed_video.dart';
import 'music/life_music.dart';
import 'music/music_host.dart';
import 'floating_chat.dart';
import 'keyboard_fixed_viewport.dart';
import 'header_viewport.dart';
import 'chat_avatar_flight.dart';
import 'center_tip.dart';
import 'floating_ball.dart';
import 'minimal_tabs.dart';
import 'oxygen_dock.dart';
import 'functions_grid.dart';

class Extension extends FletExtension {
  @override
  Widget? createWidget(Key? key, Control control) {
    // 注册名称与 Python @ft.control 保持逐字一致，未知类型返回 null 让宿主继续查找其他扩展。
    switch (control.type) {
      case 'JimiFloatingBall':
        return FloatingBallControl(key: key, control: control);
      case 'JimiFunctionsScene':
        return FunctionsSceneControl(key: key, control: control);
      case 'JimiFunctionsGrid':
        return FunctionsGridControl(key: key, control: control);
      case 'JimiMinimalTabs':
        return MinimalTabsControl(key: key, control: control);
      case 'JimiOxygenDock':
        return OxygenDockControl(key: key, control: control);
      case 'JimiCenterTip':
        return RootCenterTip(key: key, child: control.buildWidget('content')!);
      case 'JimiChatAvatarAnchor':
        return ChatAvatarAnchorControl(key: key, control: control);
      case 'JimiHeaderViewport':
        return HeaderViewportControl(key: key, control: control);
      case 'JimiKeyboardFixedViewport':
        return KeyboardFixedViewportControl(key: key, control: control);
      case 'JimiFloatingChat':
        return FloatingChatControl(key: key, control: control);
      case 'JimiEmbeddedBrowser':
        return EmbeddedBrowserControl(key: key, control: control);
      case 'JimiFeedVideo':
        return FeedVideoControl(key: key, control: control);
      case 'JimiLifeMusic':
        return LifeMusicControl(key: key, control: control);
      case 'JimiMusicHost':
        final scope = control.getString('music_scope', '')!;
        return LayoutControl(control: control, child: MusicHost(
          key: ValueKey(scope), scope: scope, child: control.buildWidget('content')!));
      case 'JimiComposePrimary':
        return ComposePrimaryControl(key: key, control: control);
      case 'JimiPrimaryPages':
        return PrimaryPagesControl(key: key, control: control);
      case 'JimiPrimaryMotionScope':
        return PrimaryMotionScopeControl(key: key, control: control);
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
