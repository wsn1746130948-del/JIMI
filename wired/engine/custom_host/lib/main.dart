import 'dart:async';

import 'package:engine_core/host.dart';
import 'package:flutter/material.dart';

/// 一杯用 15 克咖啡粉，按 1 : 16 计算注水量。
class Recipe {
  int waterInGrams(int cups) => 15 * 16 * cups;
}

class RecipeModule extends EngineModule {
  @override
  String get id => 'coffee_recipe';
  @override
  Version get version => Version(1, 0, 0);
  @override
  void start(EngineContext context) => context.provide<Recipe>(Recipe());
  @override
  void stop() {}
}

WiredHost<Widget> coffeeHost({VoidCallback? onDispose}) =>
    WiredHost<Widget>.custom(
      modules: [RecipeModule()],
      build: (engine) => CoffeeApp(
        recipe: engine.service<Recipe>(),
        onDispose: onDispose,
      ),
    );

Future<void> main() async {
  WidgetsFlutterBinding.ensureInitialized();
  late final WiredSession<Widget> session;
  session =
      await coffeeHost(onDispose: () => unawaited(session.stop())).start();
  runApp(session.root);
}

class CoffeeApp extends StatefulWidget {
  const CoffeeApp({super.key, required this.recipe, this.onDispose});
  final Recipe recipe;
  final VoidCallback? onDispose;

  @override
  State<CoffeeApp> createState() => _CoffeeAppState();
}

class _CoffeeAppState extends State<CoffeeApp> {
  int cups = 1;

  @override
  void dispose() {
    // 会话跟随整个视图树存活，切后台时保留，卸载时释放。
    widget.onDispose?.call();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => MaterialApp(
        debugShowCheckedModeBanner: false,
        theme: ThemeData(colorSchemeSeed: const Color(0xff784934)),
        home: Scaffold(
            body: SafeArea(child: Center(child: Builder(builder: _panel)))),
      );

  Widget _panel(BuildContext context) {
    final text = Theme.of(context).textTheme;
    return SingleChildScrollView(
      padding: const EdgeInsets.all(24),
      child: Column(mainAxisSize: MainAxisSize.min, children: [
        const Icon(Icons.coffee_outlined, size: 42),
        const SizedBox(height: 18),
        Text('手冲咖啡 · $cups 杯', style: text.titleLarge),
        const Text('每杯 15 克咖啡粉，粉水比 1∶16'),
        const SizedBox(height: 24),
        AnimatedSwitcher(
          duration: MediaQuery.disableAnimationsOf(context)
              ? Duration.zero
              : const Duration(milliseconds: 240),
          transitionBuilder: (child, progress) =>
              ScaleTransition(scale: progress, child: child),
          child: Text('注水 ${widget.recipe.waterInGrams(cups)} 克',
              key: ValueKey(cups), style: text.headlineMedium),
        ),
        const SizedBox(height: 24),
        FilledButton(
          onPressed: () => setState(() => cups = cups == 1 ? 2 : 1),
          child: Text(cups == 1 ? '改为两杯' : '改为一杯'),
        ),
      ]),
    );
  }
}
