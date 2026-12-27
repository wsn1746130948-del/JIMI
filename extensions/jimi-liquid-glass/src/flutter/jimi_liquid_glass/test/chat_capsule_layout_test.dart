// 测试阅读说明：本文件覆盖“实际聊天布局”的回归场景。
// 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
// 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

// Render the real exported Python tree, not a second hand-built UI.
// Generate fixtures first: python tests/test_chat_capsules.py --export-layout
import 'dart:convert';
import 'dart:io';
import 'dart:ui' as ui;

import 'package:flet/flet.dart';
import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:jimi_liquid_glass/jimi_liquid_glass.dart';
import 'package:provider/provider.dart';

class ChatOfflineBackend extends FletBackend {
  ChatOfflineBackend()
    : super(
        pageUri: Uri.parse('http://127.0.0.1:1'),
        assetsDir: '../../assets',
        multiView: false,
        extensions: [Extension()],
      );
  @override
  void triggerControlEvent(Control control, String event, [dynamic data]) {}
}

void main() {
  final output = Directory('../chat-layout-check');
  final fixtures = File('${output.path}/controls.json');
  if (!fixtures.existsSync()) {
    test(
      'export Python chat fixtures before running the layout check',
      () {},
      skip: 'Run python tests/test_chat_capsules.py --export-layout first.',
    );
    return;
  }
  final cases = jsonDecode(fixtures.readAsStringSync()) as List<dynamic>;
  for (final fixture in cases) {
    final width = (fixture['width'] as num).toDouble();
    for (final (height, fontScale)
        in (width == 390 ? [(780.0, 1.0)] : [(420.0, 1.0), (560.0, 2.0)])) {
      testWidgets('${fixture['name']} at $width/$height font $fontScale', (
        tester,
      ) async {
        tester.view.physicalSize = Size(width, height);
        tester.view.devicePixelRatio = 1;
        addTearDown(tester.view.resetPhysicalSize);
        addTearDown(tester.view.resetDevicePixelRatio);
        await tester.runAsync(() async {
          final font = File('C:/Windows/Fonts/msyh.ttc');
          if (font.existsSync()) {
            final loader = FontLoader('ChatTestFont')
              ..addFont(
                font.readAsBytes().then((bytes) => ByteData.sublistView(bytes)),
              );
            await loader.load();
          }
          final icons = File(
            "${Platform.environment['FLUTTER_ROOT'] ?? '.'}/bin/cache/artifacts/material_fonts/MaterialIcons-Regular.otf",
          );
          if (icons.existsSync()) {
            final loader = FontLoader('MaterialIcons')
              ..addFont(
                icons.readAsBytes().then(
                  (bytes) => ByteData.sublistView(bytes),
                ),
              );
            await loader.load();
          }
          await LiquidProgram.capabilities();
        });
        final backend = ChatOfflineBackend();
        final root = Control.fromMap(fixture['view'], backend);
        final boundaryKey = GlobalKey();
        // Create file-backed image streams in the real async zone as well as
        // awaiting them there; otherwise FakeAsync can strand the first read.
        await tester.runAsync(() async {
          await tester.pumpWidget(
            ChangeNotifierProvider<FletBackend>.value(
              value: backend,
              child: MaterialApp(
                theme: ThemeData(
                  fontFamily: 'ChatTestFont',
                  brightness: fixture['dark']
                      ? Brightness.dark
                      : Brightness.light,
                ),
                home: MediaQuery(
                  data: MediaQueryData(
                    size: Size(width, height),
                    padding: const EdgeInsets.only(top: 32, bottom: 24),
                    viewPadding: const EdgeInsets.only(top: 32, bottom: 24),
                    textScaler: TextScaler.linear(fontScale),
                  ),
                  child: Scaffold(
                    body: RepaintBoundary(
                      key: boundaryKey,
                      child: ControlWidget(control: root),
                    ),
                  ),
                ),
              ),
            ),
          );
          final context = boundaryKey.currentContext!;
          await Future.wait(
            tester
                .widgetList<Image>(find.byType(Image))
                .map((image) => precacheImage(image.image, context)),
          );
        });
        await tester.pump(const Duration(milliseconds: 500));
        expect(tester.takeException(), isNull);
        Finder control(int id) => find.byWidgetPredicate(
          (widget) => widget is ControlWidget && widget.control.id == id,
        );
        final header = tester.getRect(control(fixture['header']));
        final composer = tester.getRect(control(fixture['composer']));
        final list = tester.getRect(control(fixture['messages']));
        expect(header.left, greaterThanOrEqualTo(0));
        expect(header.right, lessThanOrEqualTo(width));
        expect(header.top, 32); // Only controls avoid the camera/status area.
        // History has one continuous viewport; only its scrollable end padding
        // clears the overlays, so older messages can pass underneath the bars.
        expect(list.top, 0);
        expect(list.bottom, height);
        EdgeInsets messageInsets() => tester
            .renderObject<RenderSliverPadding>(
              find
                  .descendant(
                    of: control(fixture['messages']),
                    matching: find.byType(SliverPadding),
                  )
                  .first,
            )
            .padding
            .resolve(TextDirection.ltr);
        expect(messageInsets().top, closeTo(header.bottom + 10, 1));
        expect(messageInsets().bottom, closeTo(height - composer.top + 12, 1));
        final newest = tester.getRect(
          find.byKey(const ValueKey('chat-message-99-99')),
        );
        expect(newest.bottom, lessThanOrEqualTo(composer.top - 11));
        expect(list.height, greaterThan(50));
        expect(composer.bottom, lessThanOrEqualTo(height));
        // A long conversation is a native builder: offscreen Texts aren't
        // eagerly attached, and scrolling doesn't mount a glass lens per row.
        expect(find.byType(Scrollable), findsWidgets);
        expect(find.text('你好').evaluate().length, lessThan(40));
        expect(
          find.byType(LiquidSurface).evaluate().length,
          fixture['name'].toString().startsWith('liquid-') ? 4 : 0,
        );
        final position = tester
            .state<ScrollableState>(
              find
                  .descendant(
                    of: control(fixture['messages']),
                    matching: find.byType(Scrollable),
                  )
                  .first,
            )
            .position;
        // The history scrolls independently underneath the floating controls.
        await tester.dragFrom(
          Offset(width / 2, (header.bottom + composer.top) / 2),
          const Offset(0, 120),
        );
        await tester.pump(const Duration(milliseconds: 250));
        expect(position.pixels, greaterThan(0));
        if (!fixture['dark']) {
          await tester.enterText(
            find.byType(TextField),
            '第一行\n第二行\n第三行\n第四行\n第五行',
          );
          await tester.pump();
          await tester.pump();
          final grownComposer = tester.getRect(control(fixture['composer']));
          expect(grownComposer.height, greaterThan(composer.height));
          expect(
            messageInsets().bottom,
            closeTo(height - grownComposer.top + 12, 1),
          );
          expect(
            tester
                .state<ScrollableState>(
                  find
                      .descendant(
                        of: control(fixture['messages']),
                        matching: find.byType(Scrollable),
                      )
                      .first,
                )
                .position,
            same(position),
          );
          await tester.enterText(find.byType(TextField), '');
          await tester.pump();
          await tester.pump();
          expect(
            tester.getRect(control(fixture['composer'])).height,
            closeTo(composer.height, 1),
          );
          expect(
            messageInsets().bottom,
            closeTo(height - composer.top + 12, 1),
          );
        }
        await tester.dragFrom(
          Offset(width / 2, (header.bottom + composer.top) / 2),
          const Offset(0, 140),
        );
        await tester.pump(const Duration(milliseconds: 250));
        expect(tester.takeException(), isNull);
        await tester.runAsync(() async {
          final boundary =
              boundaryKey.currentContext!.findRenderObject()
                  as RenderRepaintBoundary;
          final image = await boundary.toImage(pixelRatio: 1.5);
          if (fixture['custom_photo'] == true) {
            final rgba = (await image.toByteData(
              format: ui.ImageByteFormat.rawRgba,
            ))!;
            List<int> pixel(double x, double y) {
              final offset =
                  ((y * 1.5).floor() * image.width + (x * 1.5).floor()) * 4;
              return List.generate(
                3,
                (channel) => rgba.getUint8(offset + channel),
              );
            }

            final top = pixel(width - 2, 2);
            expect(
              top[2],
              greaterThan(100),
              reason: 'The actual photo must reach the status area',
            );
            expect(
              top[2] - top[0],
              greaterThan(30),
              reason: 'No flat theme-colour band may cover the photo',
            );
            final above = pixel(width - 2, 31);
            final below = pixel(width - 2, 33);
            for (var channel = 0; channel < 3; channel++) {
              expect(
                (above[channel] - below[channel]).abs(),
                lessThan(8),
                reason:
                    'The photo/veil must be continuous across the safe-area boundary',
              );
            }
          }
          final bytes = await image.toByteData(format: ui.ImageByteFormat.png);
          await File(
            '${output.path}/${fixture['name']}-${width.toInt()}-${fontScale.toInt()}.png',
          ).writeAsBytes(bytes!.buffer.asUint8List());
          image.dispose();
        });
        await tester.pumpWidget(const SizedBox.shrink());
        await tester.pump();
        backend.dispose();
        expect(tester.takeException(), isNull);
      });
    }
  }
}
