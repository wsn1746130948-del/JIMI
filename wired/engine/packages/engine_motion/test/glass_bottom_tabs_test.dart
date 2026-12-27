import 'dart:ui' as ui;
import 'package:engine_motion/glass.dart';
import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

const _stage = ValueKey('stage');
const _items = [
  GlassTabItem(
      key: ValueKey('a'),
      label: 'Library',
      icon: Icons.book_outlined,
      selectedIcon: Icons.book),
  GlassTabItem(key: ValueKey('b'), label: 'Inbox', icon: Icons.inbox),
  GlassTabItem(key: ValueKey('c'), label: 'Explore', icon: Icons.explore),
  GlassTabItem(key: ValueKey('d'), label: 'Account', icon: Icons.person),
];
const _five = [
  GlassTabItem(key: ValueKey('motion'), label: '动效', icon: Icons.animation),
  GlassTabItem(
      key: ValueKey('photos'), label: '相册', icon: Icons.photo_library_outlined),
  GlassTabItem(
      key: ValueKey('3d'), label: '3D', icon: Icons.view_in_ar_outlined),
  GlassTabItem(key: ValueKey('toys'), label: '玩具箱', icon: Icons.toys_outlined),
  GlassTabItem(
      key: ValueKey('docs'), label: '手册', icon: Icons.menu_book_outlined),
];
final lens = find.byKey(GlassBottomTabs.lensKey);
final panel = find.byKey(GlassBottomTabs.panelKey);
Finder tab(int index) => find.byKey(_items[index].key!);

class _Host extends StatefulWidget {
  const _Host(
      {this.rtl = false,
      this.narrow = false,
      this.still = false,
      this.contrast = false,
      this.backdrop = true,
      this.accept = true});
  final bool rtl, still, contrast, backdrop, accept, narrow;
  @override
  State<_Host> createState() => _HostState();
}

class _HostState extends State<_Host> {
  int current = 0, captures = 0;
  double stripe = 48;
  final choices = <int>[];
  final preview = <double>[];
  final modes = <bool>[];
  void moveStripe() => setState(() => stripe = 278);
  void jump(int i) => setState(() => current = i);
  @override
  Widget build(BuildContext context) {
    final tabs = Center(
        child: SizedBox(
      width: widget.narrow ? 284 : 328,
      child: GlassBottomTabs(
        items: widget.narrow ? _five : _items,
        selectedIndex: current,
        onSelected: (i) {
          choices.add(i);
          if (widget.accept) jump(i);
        },
        onPreview: preview.add,
        onRefractionChanged: modes.add,
      ),
    ));
    return MaterialApp(
      home: Directionality(
        textDirection: widget.rtl ? TextDirection.rtl : TextDirection.ltr,
        child: MediaQuery(
          data: MediaQueryData(
              disableAnimations: widget.still, highContrast: widget.contrast),
          child: Center(
              child: RepaintBoundary(
                  key: _stage,
                  child: SizedBox(
                    width: widget.narrow ? 320 : 380,
                    height: 140,
                    child: widget.backdrop
                        ? GlassScene(
                            onCapture: (_) => captures++,
                            backdrop: Stack(fit: StackFit.expand, children: [
                              const ColoredBox(color: Color(0xffeaf2ff)),
                              Positioned(
                                  left: stripe,
                                  width: 5,
                                  top: 0,
                                  bottom: 0,
                                  child: const ColoredBox(
                                      color: Color(0xff211277))),
                            ]),
                            child: tabs,
                          )
                        : tabs,
                  ))),
        ),
      ),
    );
  }
}

Future<_HostState> mount(WidgetTester t, [_Host host = const _Host()]) async {
  await t.pumpWidget(host);
  await t.pumpAndSettle();
  return t.state<_HostState>(find.byType(_Host));
}

Future<void> advance(WidgetTester t) async {
  await t.pump();
  await t.pump(const Duration(milliseconds: 200));
}

void main() {
  testWidgets(
      'Hydrogen glass has a neutral seat, blue map and 40% shell in both themes',
      (t) async {
    for (final dark in [false, true]) {
      final modes = <bool>[];
      await t.pumpWidget(MaterialApp(
        theme: dark ? ThemeData.dark() : ThemeData.light(),
        themeAnimationDuration: Duration.zero,
        home: Center(
          child: RepaintBoundary(
            key: _stage,
            child: SizedBox(
              width: 328,
              height: 64,
              child: GlassScene(
                backdrop: const ColoredBox(color: Color(0xff808080)),
                child: GlassBottomTabs(
                  key: ValueKey(dark),
                  selectedIndex: 0,
                  onSelected: (_) {},
                  onRefractionChanged: modes.add,
                  items: _items,
                ),
              ),
            ),
          ),
        ),
      ));
      for (var i = 0; i < 30 && !modes.contains(true); i++) {
        await t.runAsync(
            () => Future<void>.delayed(const Duration(milliseconds: 12)));
        await t.pump(const Duration(milliseconds: 16));
      }
      await t.pumpAndSettle();
      expect(modes.last, isTrue);
      final stage = t.renderObject<RenderRepaintBoundary>(find.byKey(_stage));
      final pixels = (await t.runAsync(() async {
        final image = await stage.toImage();
        try {
          return await image.toByteData(format: ui.ImageByteFormat.rawRgba);
        } finally {
          image.dispose();
        }
      }))!;
      // Mid-gray is invariant under saturation. Probe above the glyphs,
      // away from the two rims, to isolate shell tint and the 10% seat.
      for (var channel = 0; channel < 3; channel++) {
        int sample(int x) => pixels.getUint8(4 * (328 * 9 + x) + channel);
        expect(sample(124), closeTo(dark ? 84 : 177, 3));
        expect(sample(44), closeTo(dark ? 101 : 159, 3));
      }
      final icon = t.widget<Icon>(find.byIcon(Icons.book));
      expect(
          icon.color, dark ? const Color(0xff0091ff) : const Color(0xff0088ff));
      expect(t.getSemantics(tab(0)).getSemanticsData().label, 'Library');
      await t.pumpWidget(const SizedBox.shrink());
    }
  });

  testWidgets(
      'a zero-size first window defers input until metrics arrive and recovers on resize',
      (t) async {
    final selected = <int>[];
    Widget constrained(double w, double h) => MaterialApp(
        home: Center(
            child: SizedBox(
                width: w,
                height: h,
                child: GlassBottomTabs(
                    items: _items,
                    selectedIndex: 0,
                    onSelected: selected.add))));
    for (final size in [
      Size.zero,
      const Size(8, 64),
      const Size(340, 0),
      const Size(340, 64),
      Size.zero,
      const Size(340, 64)
    ]) {
      await t.pumpWidget(constrained(size.width, size.height));
      await t.pumpAndSettle();
      expect(t.takeException(), isNull);
      if (size.width > 8 && size.height > 0) {
        await t.tap(tab(1));
        await t.pumpAndSettle();
      } else {
        expect(tab(1), findsNothing);
      }
    }
    expect(selected, [1, 1]);
  });

  testWidgets(
      'five labelled tabs remain accessible at 320 dp including both gutters',
      (t) async {
    final h = await mount(t, const _Host(narrow: true));
    final bounds = t.getRect(find.byKey(_stage));
    expect(t.getSize(panel).width, 284);
    for (int i = 0; i < _five.length; i++) {
      final item = _five[i];
      final target = find.byKey(item.key!);
      expect(t.getSemantics(target).getSemanticsData().label, item.label);
      expect(t.getSize(target).width, closeTo(55.2, .01));
      final gesture = await t.startGesture(t.getCenter(target));
      await advance(t);
      final text = t.getRect(find.text(item.label));
      expect(t.getRect(lens).contains(text.topLeft), isTrue);
      expect(t.getRect(lens).contains(text.bottomRight), isTrue);
      if (i == 0 || i == 4) {
        await gesture.moveBy(Offset(i == 0 ? -95 : 95, 0));
        await t.pump();
        for (final finder in [lens, panel]) {
          final painted = t.getRect(finder).inflate(7);
          expect(painted.left, greaterThanOrEqualTo(bounds.left - .001));
          expect(painted.right, lessThanOrEqualTo(bounds.right + .001));
        }
      }
      await gesture.up();
      await t.pumpAndSettle();
      expect(h.current, i);
    }
    expect(h.choices, [1, 2, 3, 4]);
  });

  testWidgets(
      'full width, elevated lens, near-stop snap and no extra scene capture',
      (t) async {
    final h = await mount(t);
    expect(t.getSize(panel), const Size(328, 64));
    final initial = t.getRect(lens);
    expect(initial.size, const Size(80, 56));
    final count = h.captures;
    final ink = t.getRect(find.text('Library'));
    final g = await t.startGesture(initial.center);
    await advance(t);
    expect(t.getRect(lens).top, lessThan(t.getRect(panel).top - 3));
    expect(t.getRect(lens).bottom, greaterThan(t.getRect(panel).bottom + 3));
    expect(t.getRect(find.text('Library')).width, greaterThan(ink.width));
    final width = t.getSize(lens).width;
    await g.moveBy(const Offset(126, 0)); // 1.575
    await t.pump();
    expect(t.getSize(lens).width, greaterThan(width + 5));
    expect(h.preview.last, closeTo(1.575, .01));
    expect(h.choices, isEmpty);
    await g.up();
    await t.pumpAndSettle();
    expect(h.choices, [2]);
    expect(h.preview.last, 2);
    expect(t.getCenter(lens), t.getCenter(tab(2)));
    expect(t.getSize(lens), initial.size);
    expect(t.binding.hasScheduledFrame, false);
    expect(h.captures, count);
  });

  testWidgets(
      'overscroll is damped, instant reversal and late pointer cancellation restores selection',
      (t) async {
    final h = await mount(t);
    final original = t.getRect(panel);
    final g = await t.startGesture(t.getCenter(tab(0)));
    await advance(t);
    await g.moveBy(const Offset(-210, 0));
    await t.pump();
    expect(
        t.getCenter(panel).dx - original.center.dx, inInclusiveRange(-5, -2));
    await g.moveBy(const Offset(143, 0));
    await t.pump();
    expect(h.preview.last, closeTo(143 / 80, .001));
    await g.cancel();
    await t.pumpAndSettle();
    expect(h.choices, isEmpty);
    expect(t.getRect(panel), original);
    expect(h.preview.last, 0);
    expect(t.getCenter(lens), t.getCenter(tab(0)));
  });

  testWidgets(
      'tap redirects in flight without an intermediate commit; owner can reject',
      (t) async {
    final h = await mount(t);
    await t.tap(tab(3));
    await t.pump();
    await t.pump(const Duration(milliseconds: 60));
    final partial = t.getCenter(lens);
    expect(partial.dx,
        inExclusiveRange(t.getCenter(tab(0)).dx, t.getCenter(tab(3)).dx));
    await t.tap(tab(0));
    await t.pump();
    expect(t.getCenter(lens), partial);
    await t.pumpAndSettle();
    expect(h.choices, [3, 0]);
    expect(t.getCenter(lens), t.getCenter(tab(0)));
    await t.pumpWidget(const _Host(accept: false));
    await t.tap(tab(2));
    await t.pumpAndSettle();
    expect(h.choices, [3, 0, 2]);
    expect(t.getCenter(lens), t.getCenter(tab(0)));
  });

  testWidgets('RTL keeps logical ordering; host change interrupts a drag',
      (t) async {
    final h = await mount(t, const _Host(rtl: true));
    expect(t.getCenter(tab(0)).dx, greaterThan(t.getCenter(tab(1)).dx));
    await t.drag(tab(0), const Offset(-90, 0));
    await t.pumpAndSettle();
    expect(h.choices, [1]);
    final g = await t.startGesture(t.getCenter(tab(1)));
    await g.moveBy(const Offset(-140, 0));
    await t.pump();
    h.jump(0);
    await t.pump();
    await g.up();
    await t.pumpAndSettle();
    expect(h.choices, [1]);
    expect(t.getCenter(lens), t.getCenter(tab(0)));
  });

  testWidgets('reduced motion, keyboard and accessible selection in fallback',
      (t) async {
    final h = await mount(t, const _Host(backdrop: false, still: true));
    expect(h.modes.last, false);
    final first = t.getSemantics(tab(0)).getSemanticsData();
    expect(first.label, 'Library');
    expect(first.role, ui.SemanticsRole.tab);
    expect(first.flagsCollection.isSelected, ui.Tristate.isTrue);
    expect(first.hasAction(ui.SemanticsAction.tap), isTrue);
    await t.sendKeyEvent(LogicalKeyboardKey.tab);
    await t.pump();
    await t.sendKeyEvent(LogicalKeyboardKey.tab);
    await t.pump();
    await t.sendKeyEvent(LogicalKeyboardKey.enter);
    await t.pumpAndSettle();
    expect(h.choices, [1]);
    final initial = t.getRect(lens);
    final g = await t.startGesture(t.getCenter(tab(1)));
    await g.moveBy(const Offset(84, 0));
    await advance(t);
    expect(t.getRect(lens), initial);
    await g.up();
    await t.pump();
    expect(t.getCenter(lens), t.getCenter(tab(2)));
    await t.pumpWidget(const _Host(contrast: true));
    await t.pumpAndSettle();
    expect(h.modes.last, false);
    final last = await t.startGesture(t.getCenter(tab(2)));
    await last.moveBy(const Offset(70, 0));
    await t.pumpWidget(const SizedBox.shrink());
    await last.cancel();
    await t.pumpAndSettle();
    expect(t.takeException(), isNull);
  });
  testWidgets(
      'dropped frames do not strand the raised lens after repeated taps',
      (t) async {
    final h = await mount(t);
    final base = t.getSize(lens);
    for (final index in [1, 2, 0, 3]) {
      await t.tap(tab(index));
      await t.pump();
      await t.pump(const Duration(milliseconds: 28));
    }
    await t.pump(const Duration(seconds: 2));
    await t.pumpAndSettle();
    expect(h.choices, [1, 2, 0, 3]);
    expect(h.preview.last, 3);
    expect(t.getSize(lens), base);
    expect(t.getCenter(lens), t.getCenter(tab(3)));
    expect(t.binding.hasScheduledFrame, false);
  });

  testWidgets(
      'selected lens bends a changing source stripe, never distorts foreground',
      (t) async {
    final h = await mount(t);
    for (int i = 0; i < 20 && !h.modes.contains(true); i++) {
      await t.runAsync(
          () => Future<void>.delayed(const Duration(milliseconds: 25)));
      await t.pumpAndSettle();
    }
    expect(h.modes.last, true);
    Future<Uint8List> capture() async {
      final target = t.renderObject<RenderRepaintBoundary>(find.byKey(_stage));
      return (await t.runAsync(() async {
        final frame = await target.toImage();
        try {
          return (await frame.toByteData(format: ui.ImageByteFormat.rawRgba))!
              .buffer
              .asUint8List();
        } finally {
          frame.dispose();
        }
      }))!;
    }

    final ink = t.getRect(find.text('Library'));
    final a = await capture();
    h.moveStripe();
    await t.pumpAndSettle();
    final b = await capture();
    int delta(int x, int y) {
      final i = 4 * (y * 380 + x);
      return (a[i] - b[i]).abs();
    }

    // Source stripe occupies x=48..52. Compare with an otherwise identical
    // scene after moving it away, so static tint and glyphs cancel out.
    expect(delta(50, 10), greaterThan(150));
    expect(delta(45, 10), 0);
    // The source center is x=50. The shoulder must deflect the stripe
    // farther than the face, but neither may enlarge it into a second glyph.
    double centroid(int y) {
      var sum = 0, moment = 0;
      for (int x = 38; x <= 60; x++) {
        sum += delta(x, y);
        moment += delta(x, y) * x;
      }
      expect(sum, greaterThan(180));
      return moment / sum;
    }

    final direct = centroid(10);
    final shoulder = centroid(44);
    final face = centroid(65);
    expect(direct, closeTo(50, .1));
    expect(direct - shoulder, inExclusiveRange(1.0, 3.0));
    expect(direct - face, inExclusiveRange(.15, 1.0));
    expect(face - shoulder, greaterThan(.55));
    expect(t.getRect(find.text('Library')), ink);
    expect(t.binding.hasScheduledFrame, false);
  });
}
