import 'dart:async';
import 'package:flutter/services.dart';
import 'package:engine_core/engine_core.dart';
import 'package:engine_acceptance/main.dart' as app;
import 'package:engine_acceptance/model_panel.dart';
import 'package:engine_3d/engine_3d.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

class _Delayed extends CachingAssetBundle {
  static const provider = ExactAssetImage('delayed-robot.png');
  final atlas = Completer<ByteData>();
  @override
  Future<ByteData> load(String key) {
    if (key == provider.assetName) return atlas.future;
    return rootBundle.load(key);
  }
}

void main() {
  testWidgets(
    'a pending image never exposes an untextured portrait and can be cancelled',
    (t) async {
      final core = EngineCore()..register(ModelModule());
      await core.start();
      addTearDown(core.stop);
      final bundle = _Delayed();
      await t.pumpWidget(
        MaterialApp(
          home: DefaultAssetBundle(
            bundle: bundle,
            child: ModelPanel(
              renderer: core.service<ModelRenderer>(),
              atlas: _Delayed.provider,
            ),
          ),
        ),
      );
      await t.pumpAndSettle();
      expect(find.byKey(const ValueKey('portrait-loading')), findsOneWidget);
      expect(find.byType(ModelViewport), findsNothing);
      final cfg = createLocalImageConfiguration(
        t.element(find.byType(ModelPanel)),
      );
      final key = await _Delayed.provider.obtainKey(cfg);
      expect(imageCache.statusForKey(key).pending, isTrue);
      await t.pumpWidget(const SizedBox.shrink());
      await t.pumpAndSettle();
      bundle.atlas.complete(ByteData.sublistView(ModelPanel.texture.bytes));
      for (int i = 0; i < 100 && imageCache.statusForKey(key).pending; i++) {
        await t.pump();
        await t.runAsync(
          () => Future<void>.delayed(const Duration(milliseconds: 10)),
        );
      }
      await t.pumpAndSettle();
      expect(imageCache.statusForKey(key).pending, isFalse);
      expect(imageCache.statusForKey(key).live, isFalse);
      expect(t.takeException(), isNull);
      await _Delayed.provider.evict(configuration: cfg);
    },
  );

  testWidgets(
    'cold launch with no window metrics followed by an Android phone size',
    (t) async {
      t.view.devicePixelRatio = 1;
      t.view.physicalSize = Size.zero;
      addTearDown(t.view.reset);
      await app.main();
      await t.pump();
      expect(t.takeException(), isNull);
      t.view.physicalSize = const Size(384, 640);
      await t.pumpAndSettle();
      expect(t.takeException(), isNull);
      final control = find.byKey(const ValueKey('tab-model'));
      await ModelPanel.texture.evict(
        configuration: createLocalImageConfiguration(t.element(control)),
      );
      await t.tap(control);
      await t.pumpAndSettle();
      // Decode the actual LED palette only after the tab tap.
      final pending = find.byKey(const ValueKey('portrait-loading'));
      for (int i = 0; i < 200 && pending.evaluate().isNotEmpty; i++) {
        await t.runAsync(
          () => Future<void>.delayed(const Duration(milliseconds: 10)),
        );
        await t.pump();
      }
      await t.pumpAndSettle();
      expect(find.byKey(const ValueKey('portrait-view')), findsOneWidget);
      expect(t.takeException(), isNull);
      final image =
          t
              .widget<ModelViewport>(
                find.byKey(const ValueKey('portrait-view')),
              )
              .mesh
              .texture!;
      expect(image.debugDisposed, isFalse);
      expect(image.width, 4);
      expect(image.height, 2);
      await t.pumpWidget(const SizedBox.shrink());
      await t.pumpAndSettle();
      expect(image.debugDisposed, isTrue);
      expect(t.takeException(), isNull);
    },
  );
}
