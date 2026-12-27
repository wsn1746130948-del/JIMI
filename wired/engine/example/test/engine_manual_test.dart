import 'package:engine_acceptance/engine_manual.dart';
import 'package:engine_acceptance/main.dart' as app;
import 'package:engine_motion/manual.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

Finder byId(String id) => find.byKey(ValueKey(id));

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  test(
    'package ships the complete offline manual with searchable examples',
    () async {
      final topics = await EngineManualLibrary.load();
      expect(topics.map((t) => t.id), EngineManualLibrary.chapterIds);
      expect(topics.length, greaterThanOrEqualTo(12));
      final design = topics.singleWhere((t) => t.id == 'design');
      expect(design.matches('WiredStyle'), isTrue);
      expect(design.matches('WiredMotion'), isTrue);
      expect(design.matches('transitionBuilder'), isTrue);
      expect(design.matches('PhotoControls'), isTrue);
      expect(design.matches('controlsBuilder'), isTrue);
      expect(design.matches('WiredHost.custom'), isTrue);
      expect(topics.map((t) => t.title).toSet(), hasLength(topics.length));
      for (final topic in topics) {
        expect(
          topic.markdown.startsWith('# ${topic.title}\n\n${topic.summary}'),
          isTrue,
        );
        expect(topic.markdown, contains('## '));
        expect(topic.markdown.split('```').length.isOdd, isTrue);
        expect(topic.matches(topic.title), isTrue);
        expect(topic.matches('   '), isTrue);
        expect(topic.matches('no-such-example-180607'), isFalse);
        expect(topic.matches(topic.title), isTrue);
      }
      final fusion = topics.singleWhere((t) => t.id == 'fusion');
      expect(fusion.matches('  GLASSfusionaction '), isTrue);
      expect(fusion.markdown, contains('void main() => runApp('));
      final tabs = topics.singleWhere((t) => t.id == 'tabs');
      expect(tabs.title, '滑动底栏与相册');
      for (final name in [
        'GlassBottomTabs',
        'GalleryPanel',
        'PhotoViewerStage',
        'FlingDeck',
        'GlassLoupe',
        'FanMenu',
      ]) {
        expect(tabs.matches(name), isTrue);
      }
      final model = topics.singleWhere((t) => t.id == 'model');
      for (final name in [
        'ModelModule',
        'ModelRenderer',
        'ModelViewport',
        'ModelController',
        'Mesh',
      ]) {
        expect(model.matches(name), isTrue);
      }
      expect(() => topics.clear(), throwsUnsupportedError);
    },
  );

  testWidgets(
    'real entry opens offline chapters, searches, selects and copies Dart, system back returns home',
    (tester) async {
      tester.view.devicePixelRatio = 1;
      tester.view.physicalSize = const Size(390, 810);
      addTearDown(tester.view.reset);
      final messenger = tester.binding.defaultBinaryMessenger;
      String? copied;
      messenger.setMockMethodCallHandler(SystemChannels.platform, (call) async {
        if (call.method == 'Clipboard.setData') {
          copied = call.arguments['text'] as String;
        }
        return null;
      });
      addTearDown(
        () => messenger.setMockMethodCallHandler(SystemChannels.platform, null),
      );

      await app.main();
      await tester.pumpAndSettle();
      await tester.tap(byId('open-docs'));
      await tester.pumpAndSettle();
      final chapters =
          (await tester.runAsync(() => EngineManualLibrary.load()))!;
      await tester.pumpAndSettle();
      expect(find.byType(EngineManual), findsOneWidget);
      expect(find.text('引擎手册'), findsOneWidget);
      expect(byId('manual-topic-fusion'), findsOneWidget);
      await tester.enterText(byId('manual-search'), 'glassFusionActIon');
      await tester.pumpAndSettle();
      expect(byId('manual-topic-usage'), findsNothing);
      await tester.tap(byId('manual-topic-fusion'));
      await tester.pumpAndSettle();
      expect(find.text('声明一组操作'), findsOneWidget);
      expect(find.byType(SelectionArea), findsOneWidget);
      final copyButton = byId('manual-copy-fusion-0');
      await tester.ensureVisible(copyButton);
      await tester.pumpAndSettle();
      await tester.tap(copyButton);
      await tester.pumpAndSettle();
      final chapter = chapters.singleWhere((topic) => topic.id == 'fusion');
      final display = tester.widget<Text>(byId('manual-code-fusion-0'));
      expect(display.textSpan!.toPlainText(), copied);
      expect((display.textSpan! as TextSpan).children!.length, greaterThan(2));
      expect(
        copied,
        chapter.markdown.split('```dart\n').last.split('\n```').first,
      );
      expect(find.text('已复制代码'), findsOneWidget);

      await tester.tap(byId('manual-index'));
      await tester.pumpAndSettle();
      expect(byId('manual-topic-usage'), findsOneWidget);
      expect(find.text('声明一组操作'), findsNothing);
      await tester.binding.handlePopRoute();
      await tester.pumpAndSettle();
      expect(find.byType(EngineManual), findsNothing);
      expect(byId('open-docs').hitTestable(), findsOneWidget);
      await tester.pumpWidget(const SizedBox.shrink());
      await tester.pumpAndSettle();
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets(
    'manual tab scrolls its final chapter above the bar and gesture inset',
    (tester) async {
      tester.view.devicePixelRatio = 1;
      tester.view.physicalSize = const Size(380, 680);
      tester.view.padding = const FakeViewPadding(top: 30, bottom: 26);
      tester.view.viewPadding = const FakeViewPadding(top: 30, bottom: 26);
      addTearDown(tester.view.reset);
      await tester.pumpWidget(
        MaterialApp(
          home: EngineManual(
            asTab: true,
            onBack: () => fail('Host owns tab navigation'),
          ),
        ),
      );
      await tester.pumpAndSettle();
      await tester.runAsync(() => EngineManualLibrary.load());
      await tester.pumpAndSettle();
      expect(byId('manual-back'), findsNothing);
      expect(find.textContaining('v0.13.0'), findsOneWidget);
      final scroll =
          tester
              .widget<SingleChildScrollView>(byId('manual-scroll'))
              .controller!;
      final last = byId('manual-topic-${EngineManualLibrary.chapterIds.last}');
      scroll.jumpTo(scroll.position.maxScrollExtent);
      await tester.pumpAndSettle();
      expect(tester.getBottomLeft(last).dy, lessThanOrEqualTo(680 - 26 - 100));
      await tester.tap(last);
      await tester.pumpAndSettle();
      expect(byId('manual-index'), findsOneWidget);
      expect(byId('manual-copy-interop-0'), findsOneWidget);
      scroll.jumpTo(scroll.position.maxScrollExtent);
      await tester.pumpAndSettle();
      expect(
        tester.getBottomLeft(find.byType(SelectionArea)).dy,
        lessThanOrEqualTo(680 - 26 - 100),
      );
      await tester.tap(byId('manual-index'));
      await tester.pumpAndSettle();
      await tester.enterText(byId('manual-search'), 'GlassBottomTabs');
      await tester.pumpAndSettle();
      await tester.tap(byId('manual-topic-tabs'));
      await tester.pumpAndSettle();
      expect(byId('manual-copy-tabs-0'), findsOneWidget);
      expect(find.text('玩具箱的四个入口'), findsOneWidget);
      scroll.jumpTo(scroll.position.maxScrollExtent);
      await tester.pumpAndSettle();
      expect(
        tester.getBottomLeft(find.byType(SelectionArea)).dy,
        lessThanOrEqualTo(680 - 26 - 100),
      );
      await tester.tap(byId('manual-index'));
      await tester.pumpAndSettle();
      expect(byId('manual-search').hitTestable(), findsOneWidget);
      expect(scroll.offset, 0);
      await tester.pumpWidget(const SizedBox.shrink());
      await tester.pumpAndSettle();
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets(
    'narrow high-contrast reader clears empty searches, expands every chapter and can leave',
    (tester) async {
      tester.view.devicePixelRatio = 1;
      tester.view.physicalSize = const Size(320, 540);
      addTearDown(tester.view.reset);
      var backs = 0;
      await tester.pumpWidget(
        MaterialApp(
          theme: ThemeData.dark(),
          home: MediaQuery(
            data: const MediaQueryData(
              highContrast: true,
              disableAnimations: true,
              textScaler: TextScaler.linear(1.6),
            ),
            child: EngineManual(onBack: () => backs++),
          ),
        ),
      );
      await tester.pumpAndSettle();
      await tester.runAsync(() => EngineManualLibrary.load());
      await tester.pumpAndSettle();
      await tester.enterText(byId('manual-search'), 'no-such-offline-article');
      await tester.pumpAndSettle();
      expect(find.textContaining('没有找到'), findsOneWidget);
      await tester.tap(byId('manual-clear'));
      await tester.pumpAndSettle();
      for (final topic in EngineManualLibrary.chapterIds) {
        final header = byId('manual-topic-$topic');
        await tester.ensureVisible(header);
        await tester.pumpAndSettle();
        await tester.tap(header);
        await tester.pumpAndSettle();
        expect(byId('manual-index'), findsOneWidget);
        await tester.tap(byId('manual-index'));
        await tester.pumpAndSettle();
        expect(tester.takeException(), isNull);
      }
      await tester.tap(byId('manual-back'));
      expect(backs, 1);
      await tester.pumpWidget(const SizedBox.shrink());
      await tester.pumpAndSettle();
    },
  );
}
