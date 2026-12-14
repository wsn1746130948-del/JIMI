import 'package:engine_core/host.dart';
import 'package:flutter/services.dart';
import 'package:flutter/widgets.dart';

import 'independent_app.dart';

/// Alternate entry point with no import of the acceptance UI or motion package.
/// Try: flutter run -t lib/custom_main.dart
Future<WiredSession<Widget>> startIndependent({required VoidCallback onExit}) =>
    WiredHost<Widget>.custom(
      build: (_) => IndependentApp(onExit: onExit),
    ).start();

Future<void> main() async {
  WidgetsFlutterBinding.ensureInitialized();
  final session = await startIndependent(onExit: SystemNavigator.pop);
  runApp(session.root);
}
