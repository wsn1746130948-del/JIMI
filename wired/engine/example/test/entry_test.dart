import 'dart:io';
import 'dart:ui' as ui;

import 'package:engine_acceptance/main.dart' as app;
import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  final captureDir = Platform.environment['MOTION_CAPTURE_DIR'];

  setUpAll(() async {
    if (captureDir == null) return;
    // Widget tests default to Ahem. Load a font with Chinese glyphs only for
    // the optional rendered evidence. Android uses the device fonts.
    final fontPath = Platform.environment['MOTION_CAPTURE_FONT'];
    if (fontPath == null) {
      throw StateError('MOTION_CAPTURE_FONT must point to a CJK TTF or OTF.');
    }
    final loader = FontLoader('Roboto')
      ..addFont(File(fontPath).readAsBytes().then(ByteData.sublistView));
    final icons = FontLoader('MaterialIcons')
      ..addFont(rootBundle.load('fonts/MaterialIcons-Regular.otf'));
    await Future.wait([loader.load(), icons.load()]);
  });

  testWidgets(
    'main opens the original title, reverses on system back, and closes from detail',
    (tester) async {
      tester.view.devicePixelRatio = 1;
      tester.view.physicalSize = const Size(390, 760);
      addTearDown(tester.view.resetPhysicalSize);
      addTearDown(tester.view.resetDevicePixelRatio);
      await app.main();
      await tester.pumpAndSettle();
      final title = find.byKey(const ValueKey('sample-title'));
      final original = tester.element(title);
      final start = tester.getTopLeft(title);
      expect(find.text('卡片展开'), findsOneWidget);
      if (captureDir != null) {
        final photo = find.byKey(const ValueKey('photo-media'));
        await tester.runAsync(
          () => precacheImage(
            tester.widget<Image>(photo).image,
            tester.element(photo),
          ),
        );
        await tester.pumpAndSettle();
        await _capture(tester, captureDir, '01-card');
      }

      await tester.tapAt(tester.getTopLeft(title) + const Offset(8, 12));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 210));
      final middle = tester.getTopLeft(title);
      expect(middle.dy, lessThan(start.dy));
      expect(tester.element(title), same(original));
      if (captureDir != null) await _capture(tester, captureDir, '02-opening');
      await tester.pumpAndSettle();
      final end = tester.getTopLeft(title);
      expect(end.dy, lessThan(middle.dy));
      expect(tester.element(title), same(original));
      expect(title, findsOneWidget);
      if (captureDir != null) await _capture(tester, captureDir, '03-detail');

      await tester.tap(find.byKey(const ValueKey('detail-close')));
      await tester.pumpAndSettle();
      expect(tester.getTopLeft(title), start);
      expect(tester.element(title), same(original));

      await tester.tapAt(tester.getTopLeft(title) + const Offset(8, 12));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 210));
      expect(tester.getTopLeft(title), middle);
      await tester.binding.handlePopRoute();
      await tester.pumpAndSettle();
      expect(tester.getTopLeft(title), start);
      expect(tester.element(title), same(original));
      await tester.pumpWidget(const SizedBox.shrink());
      await tester.pumpAndSettle();
      expect(tester.takeException(), isNull);
    },
  );
}

Future<void> _capture(
  WidgetTester tester,
  String directory,
  String name,
) async {
  final frame = tester.renderObject<RenderRepaintBoundary>(
    find.byKey(const ValueKey('acceptance-frame')),
  );
  await tester.runAsync(() async {
    final image = await frame.toImage(pixelRatio: 2);
    try {
      final bytes = await image.toByteData(format: ui.ImageByteFormat.png);
      final file = File('$directory/$name.png');
      await file.parent.create(recursive: true);
      await file.writeAsBytes(
        bytes!.buffer.asUint8List(bytes.offsetInBytes, bytes.lengthInBytes),
      );
    } finally {
      image.dispose();
    }
  });
}
