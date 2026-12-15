import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

/// The launcher uses a dark wallpaper. The startup screen paints the
/// platform's current brightness until the full client takes over styling.
class JimiSystemBars extends StatelessWidget {
  const JimiSystemBars({
    super.key,
    required this.child,
    this.backgroundBrightness,
    this.transparentNavigation = false,
  });

  final Widget child;
  final Brightness? backgroundBrightness;
  final bool transparentNavigation;

  @override
  Widget build(BuildContext context) {
    final background =
        backgroundBrightness ?? MediaQuery.platformBrightnessOf(context);
    final icons =
        background == Brightness.dark ? Brightness.light : Brightness.dark;
    final status = SystemUiOverlayStyle(
      statusBarColor: Colors.transparent,
      statusBarIconBrightness: icons,
      statusBarBrightness: background,
      systemStatusBarContrastEnforced: false,
    );
    return AnnotatedRegion<SystemUiOverlayStyle>(
      value: transparentNavigation
          ? status.copyWith(
              systemNavigationBarColor: Colors.transparent,
              systemNavigationBarIconBrightness: icons,
              systemNavigationBarDividerColor: Colors.transparent,
              systemNavigationBarContrastEnforced: false,
            )
          : status,
      child: child,
    );
  }
}
