/// Execute all embedded Dart examples against the local Flutter host.
/// From example/ run flutter pub get, then dart tool/verify_manual.dart.
import 'dart:io';

Future<void> main() async {
  final host = File.fromUri(Platform.script).parent.parent;
  final source = Directory.fromUri(
    host.uri.resolve('../packages/engine_motion/doc/manual/'),
  );
  final target = await Directory.fromUri(
    host.uri.resolve('tool/'),
  ).createTemp('manual_examples_');
  try {
    final found = <String>{};
    for (final entry in source.listSync().whereType<File>()) {
      if (!entry.path.endsWith('.md')) continue;
      final key = entry.uri.pathSegments.last.split('.').first;
      final content = entry.readAsStringSync().replaceAll('\r\n', '\n');
      final blocks = RegExp(
        r'^```dart\n(.*?)\n```$',
        dotAll: true,
        multiLine: true,
      ).allMatches(content);
      var index = 0;
      for (final block in blocks) {
        final name = '$key${index++}';
        if (!RegExp(r'^[a-z]+[0-9]+$').hasMatch(name))
          throw FormatException(name);
        found.add(name);
        File.fromUri(
          target.uri.resolve('$name.dart'),
        ).writeAsStringSync('${block.group(1)}\n');
      }
    }
    const expected = {
      'core0',
      'vault0',
      'design0',
      'design1',
      'design2',
      'usage0',
      'extend0',
      'extend1',
      'motion0',
      'glass0',
      'fusion0',
      'tabs0',
      'model0',
      'character0',
      'interop0',
    };
    if (!found.containsAll(expected) || found.length != expected.length) {
      throw StateError('Update the checks for the new examples: $found');
    }
    File.fromUri(
      target.uri.resolve('manual_test.dart'),
    ).writeAsStringSync(_harness);
    final file =
        'tool/${target.path.split(Platform.pathSeparator).last}/manual_test.dart';
    final runner = await Process.start(
      'flutter',
      ['test', '--no-pub', '-r', 'expanded', file],
      workingDirectory: host.path,
      runInShell: Platform.isWindows,
      mode: ProcessStartMode.inheritStdio,
    );
    exitCode = await runner.exitCode;
  } finally {
    await target.delete(recursive: true);
  }
}

const _harness = r"""
import 'package:engine_3d/engine_3d.dart';
import 'package:engine_motion/engine_motion.dart';
import 'package:engine_usage/engine_usage.dart';
import 'package:engine_usage_android/engine_usage_android.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'core0.dart' as core;
import 'vault0.dart' as vault;
import 'package:engine_vault/engine_vault.dart';
import 'dart:typed_data';
import 'design0.dart' as independent;
import 'design1.dart' as design;
import 'design2.dart' as album;
import 'package:engine_motion/photos.dart';
import 'extend0.dart' as titles;
import 'extend1.dart' as docs;
import 'fusion0.dart' as pair;
import 'glass0.dart' as glass;
import 'model0.dart' as model;
import 'character0.dart' as character;
import 'package:engine_character/engine_character.dart';
import 'interop0.dart' as interop;
import 'package:engine_interop/engine_interop.dart';
import 'motion0.dart' as motion;
import 'tabs0.dart' as tabs;
import 'usage0.dart' as usage;

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  test('start an independent character service',()async {
    final core=await character.startStage();
    expect(core.service<CharacterService>(),isA<CharacterService>());
    await core.stop();
  });
  test('register vault, reject manual login without storing anything', () async {
    final engine = await vault.startVault();
    final input = Uint8List.fromList([1, 2, 3]);
    final result = await vault.signIn(engine, 'fixture', input, (_) async => LoginResult.rejected);
    expect(result, LoginResult.rejected);
    expect(input, [0, 0, 0]);
    await engine.stop();
  });
  testWidgets('run the application-owned root without engine visuals', (t) async {
    const root = MaterialApp(home: Scaffold(body: Text('Reader')));
    final session = await independent.launch(root);
    await t.pumpAndSettle();
    expect(session.root, same(root));
    expect(find.byType(WiredMotion), findsNothing);
    expect(find.byType(GlassScene), findsNothing);
    await t.pumpWidget(const SizedBox.shrink());
    await session.stop();
  });
  testWidgets('pass view and transition independently', (t) async {
    design.main();
    await t.pumpAndSettle();
    await t.tap(find.text('照片说明'));
    await t.pump();
    await t.pump(const Duration(milliseconds: 80));
    final page = find.byType(BackButton);
    expect(t.getTopLeft(page).dy, greaterThan(1));
    await t.pumpAndSettle();
    expect(find.text('极光之夜'), findsOneWidget);
    await t.tap(page);
    await t.pumpAndSettle();
    expect(page, findsNothing);
    await t.pumpWidget(const SizedBox.shrink());
  });
  testWidgets('use independent photo controls and trajectory', (t) async {
    await t.pumpWidget(MaterialApp(home: Scaffold(body: MotionHost<int>(
      initial: 0, transitions: const FlutterMotionTransitions(),
      parentOf: (id) => id == 1 ? 0 : null,
      builder: (context, flow) => album.photos(flow.bind(const [0,1]),
        const [ViewerPhoto(image: AssetImage('assets/gallery/aurora.webp'),
          title: 'Aurora', aspectRatio: .8)]),
    ))));
    await t.pumpAndSettle();
    await t.tap(find.byKey(const ValueKey('gallery-thumbnail-0')));
    await t.pumpAndSettle();
    await t.tap(find.byTooltip('关闭'));
    await t.pumpAndSettle();
    expect(find.byTooltip('关闭'), findsNothing);
    await t.pumpWidget(const SizedBox.shrink());
  });
  test('register interop without prompting or transmitting', () async {
    final core = await interop.install();
    addTearDown(core.stop);
    final link = core.service<Interconnection>();
    expect(link.state.status, LinkStatus.idle);
    expect(interop.other.bit, 2);
    final sub = interop.listenForOtherFeature(link).listen((_) => fail('unexpected message'));
    await sub.cancel();
  });
  test('extension and lookup from the packaged manual', () async {
    await titles.main();
    final list = await docs.findGuides('GlassFusionAction');
    expect(list.map((topic) => topic.id), contains('fusion'));
  });
  test('register with simulated Android, check access without reading', () async {
    final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
    final channel = const AndroidUsageAdapter().channel;
    final calls = <String>[];
    messenger.setMockMethodCallHandler(channel, (call) async {
      calls.add(call.method);
      return false;
    });
    addTearDown(() => messenger.setMockMethodCallHandler(channel, null));
    final engine = await core.startEngine();
    addTearDown(engine.stop);
    final view = usage.UsageView(engine.service<UsageInformation>());
    final states = <UsageState>[];
    await view.attach(states.add);
    expect(calls, ['hasUsageAccess']);
    expect(states.first.report, isNull);
    await view.dispose();
  });
  testWidgets('open and return with the registered transitions', (t) async {
    final engine = await core.startEngine();
    await t.pumpWidget(MaterialApp(home: Scaffold(body: motion.panel(engine.service<MotionTransitions>()))));
    await t.pumpAndSettle();
    await t.tap(find.text('展开'));
    await t.pumpAndSettle();
    await t.tap(find.text('返回'));
    await t.pumpAndSettle();
    expect(find.text('展开').hitTestable(), findsOneWidget);
    await t.pumpWidget(const SizedBox.shrink());
    await engine.stop();
  });
  testWidgets('glass scene, toolbar and executable two-button entry', (t) async {
    var count = 0;
    await t.pumpWidget(MaterialApp(home: Scaffold(body:
      glass.toolbar(const ColoredBox(color: Colors.indigo), () => count++))));
    await t.pumpAndSettle();
    await t.tap(find.byType(GlassIconButton));
    await t.pumpAndSettle();
    expect(count, 1);
    pair.main();
    await t.pumpAndSettle();
    expect(find.byType(GlassFusionGroup), findsOneWidget);
    await t.tap(find.byIcon(Icons.unfold_more));
    await t.pumpAndSettle();
    expect(t.widget<GlassFusionGroup>(find.byType(GlassFusionGroup)).expanded, isTrue);
    await t.pumpWidget(const SizedBox.shrink());
  });
  testWidgets('run the standalone tabs sample, select, drag and scroll', (t) async {
    t.view.devicePixelRatio = 1;
    t.view.physicalSize = const Size(390, 810);
    addTearDown(t.view.reset);
    tabs.main();
    await t.pumpAndSettle();
    final bar = find.byType(GlassBottomTabs);
    final bounds = t.getRect(bar);
    Offset slot(int index) => Offset(
      bounds.left + bounds.width * (index + .5) / 5, bounds.center.dy);
    expect(find.text('动效 · 1'), findsOneWidget);
    await t.tapAt(slot(1));
    await t.pumpAndSettle();
    expect(find.text('相册 · 1'), findsOneWidget);
    final gesture = await t.startGesture(slot(1));
    await t.pump(const Duration(milliseconds: 100));
    for (var i = 1; i <= 12; i++) {
      await gesture.moveTo(Offset.lerp(slot(1), slot(4), i / 12)!);
      await t.pump(const Duration(milliseconds: 16));
    }
    await gesture.up();
    await t.pumpAndSettle();
    expect(t.widget<GlassBottomTabs>(bar).selectedIndex, 4);
    expect(find.text('手册 · 1'), findsOneWidget);
    await t.drag(find.byType(ListView), const Offset(0, -440));
    await t.pumpAndSettle();
    expect(find.text('手册 · 1').hitTestable(), findsNothing);
    expect(t.getRect(bar), bounds);
    await t.pumpWidget(const SizedBox.shrink());
  });
  testWidgets('run the 3D chapter, rotate the mesh and reset its camera', (t) async {
    await model.main();
    addTearDown(model.engine.stop);
    await t.pumpAndSettle();
    final view = find.byType(ModelViewport);
    final viewport = t.widget<ModelViewport>(view);
    expect(viewport.renderer, same(model.engine.service<ModelRenderer>()));
    expect(viewport.mesh.triangles, hasLength(6));
    final camera = viewport.controller!;
    final initial = camera.yaw;
    await t.drag(view, const Offset(120, 0));
    await t.pumpAndSettle();
    expect(camera.yaw, greaterThan(initial));
    await t.tap(view);
    await t.pump(const Duration(milliseconds: 70));
    await t.tap(view);
    await t.pumpAndSettle();
    expect(camera.yaw, initial);
    await t.pumpWidget(const SizedBox.shrink());
  });
}
""";
