import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import 'gallery_data.dart';

/// A product-owned root. Only the bundled photo data is shared with the demo.
class IndependentApp extends StatelessWidget {
  const IndependentApp({super.key, required this.onExit});

  final VoidCallback onExit;

  @override
  Widget build(BuildContext context) => RepaintBoundary(
    key: const ValueKey('independent-frame'),
    child: MaterialApp(
      title: '旅行相册',
      debugShowCheckedModeBanner: false,
      theme: ThemeData(
        colorScheme: ColorScheme.fromSeed(seedColor: _rust, surface: _paper),
        scaffoldBackgroundColor: _paper,
        iconTheme: const IconThemeData(color: _ink),
      ),
      home: _Journal(onExit: onExit),
    ),
  );
}

const _paper = Color(0xfffaf6ed);
const _ink = Color(0xff21372f);
const _rust = Color(0xffac3d19);
const _cellWidth = 56.0;

class _Journal extends StatefulWidget {
  const _Journal({required this.onExit});
  final VoidCallback onExit;

  @override
  State<_Journal> createState() => _JournalState();
}

class _JournalState extends State<_Journal>
    with SingleTickerProviderStateMixin {
  // One app-owned clock. Its value is a fractional page, including during a
  // drag. A reversal starts at the rendered position instead of a page edge.
  late final _page = AnimationController(
    vsync: this,
    upperBound: galleryPhotos.length - 1.0,
  );
  final _strip = ScrollController();
  int _selected = 0;
  double _drag = 0;
  bool _still = false;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    _still = MediaQuery.disableAnimationsOf(context);
    if (_still) _page.value = _selected.toDouble();
    // Rotation can remount the strip in the other column. Use its new
    // viewport after layout rather than the previous position's dimensions.
    MediaQuery.sizeOf(context);
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted && _strip.hasClients) _centerStrip(immediate: true);
    });
  }

  void _centerStrip({bool immediate = false}) {
    final position = _strip.position;
    final x = (_selected + .5) * _cellWidth - position.viewportDimension / 2;
    final offset = x.clamp(0.0, position.maxScrollExtent);
    if (immediate || _still) {
      _strip.jumpTo(offset);
    } else {
      _strip.animateTo(
        offset,
        duration: const Duration(milliseconds: 240),
        curve: Curves.easeOutCubic,
      );
    }
  }

  void _select(int index) {
    setState(() => _selected = index.clamp(0, galleryPhotos.length - 1));
    _centerStrip();
    // Selecting a distant thumbnail skips the intervening full-size images.
    final target = _selected.toDouble();
    final distance = (target - _page.value).abs();
    if (_still || distance > 1.01 || distance == 0) {
      _page.value = target;
    } else {
      _page.animateTo(
        target,
        duration: Duration(milliseconds: (360 * distance).round()),
        curve: Curves.easeOutCubic,
      );
    }
  }

  @override
  void dispose() {
    _page.dispose();
    _strip.dispose();
    super.dispose();
  }

  Widget _spread() => LayoutBuilder(
    builder: (context, bounds) {
      return GestureDetector(
        key: const ValueKey('independent-canvas'),
        behavior: HitTestBehavior.opaque,
        onHorizontalDragStart: (_) {
          _page.stop();
          _drag = _page.value;
        },
        onHorizontalDragUpdate: (event) {
          _drag = (_drag - event.delta.dx / bounds.maxWidth).clamp(
            _page.lowerBound,
            _page.upperBound,
          );
          if (!_still) _page.value = _drag;
        },
        onHorizontalDragCancel: () => _select(_selected),
        onHorizontalDragEnd: (event) {
          final speed = event.velocity.pixelsPerSecond.dx;
          _select(
            speed.abs() < 550
                ? _drag.round()
                : speed < 0
                ? _drag.ceil()
                : _drag.floor(),
          );
        },
        child: ClipRect(
          child: AnimatedBuilder(
            animation: _page,
            builder:
                (_, _) => Stack(
                  fit: StackFit.expand,
                  children: [
                    for (
                      var i = _page.value.floor();
                      i <= _page.value.ceil();
                      i++
                    )
                      _print(i, i - _page.value),
                  ],
                ),
          ),
        ),
      );
    },
  );

  // A print tilts and recedes as it leaves the spread. Keep the full original
  // composition in view, including the square final photo.
  Widget _print(int index, double offset) => FractionalTranslation(
    key: ValueKey('independent-photo-$index'),
    translation: Offset(offset, offset.abs() * .045),
    child: Transform.rotate(
      angle: offset * .095,
      child: Transform.scale(
        scale: 1 - .13 * offset.abs(),
        child: Image.asset(
          galleryPhotos[index].asset,
          fit: BoxFit.contain,
          excludeFromSemantics: true,
          cacheWidth: galleryPhotos[index].aspectRatio == 1 ? 1440 : null,
        ),
      ),
    ),
  );

  Widget _thumbnails() => SizedBox(
    height: 64,
    child: ListView.builder(
      controller: _strip,
      scrollDirection: Axis.horizontal,
      itemExtent: _cellWidth,
      itemCount: galleryPhotos.length,
      itemBuilder: (_, i) {
        final photo = galleryPhotos[i];
        final current = i == _selected;
        return Semantics(
          button: true,
          selected: current,
          label: '第 ${i + 1} 张，${photo.title}',
          child: Padding(
            padding: const EdgeInsets.symmetric(horizontal: 2),
            child: InkWell(
              key: ValueKey('independent-thumb-$i'),
              onTap: () => _select(i),
              child: DecoratedBox(
                decoration: BoxDecoration(
                  border: current ? Border.all(color: _rust, width: 2) : null,
                ),
                child: Padding(
                  padding: const EdgeInsets.all(4),
                  child: Image.asset(
                    photo.asset,
                    cacheWidth: 144,
                    fit: BoxFit.cover,
                    excludeFromSemantics: true,
                  ),
                ),
              ),
            ),
          ),
        );
      },
    ),
  );

  Widget _details() {
    final photo = galleryPhotos[_selected];
    return Column(
      mainAxisSize: MainAxisSize.min,
      children: [
        const SizedBox(height: 12),
        Row(
          children: [
            Expanded(
              child: Semantics(
                liveRegion: true,
                child: Text(
                  photo.title,
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: const TextStyle(
                    fontSize: 26,
                    fontWeight: FontWeight.bold,
                    color: _ink,
                  ),
                ),
              ),
            ),
            IconButton(
              key: const ValueKey('independent-prev'),
              tooltip: '上一张',
              onPressed: _selected > 0 ? () => _select(_selected - 1) : null,
              icon: const Icon(Icons.arrow_back_rounded),
            ),
            IconButton(
              key: const ValueKey('independent-next'),
              tooltip: '下一张',
              onPressed:
                  _selected + 1 < galleryPhotos.length
                      ? () => _select(_selected + 1)
                      : null,
              icon: const Icon(Icons.arrow_forward_rounded),
            ),
          ],
        ),
        Align(
          alignment: Alignment.centerLeft,
          child: Text(
            photo.caption,
            style: const TextStyle(
              color: Color(0xff526159),
              fontSize: 15,
              height: 1.5,
            ),
          ),
        ),
        const SizedBox(height: 18),
        _thumbnails(),
        const SizedBox(height: 12),
      ],
    );
  }

  @override
  Widget build(BuildContext context) => PopScope<Object?>(
    canPop: false,
    onPopInvokedWithResult: (popped, _) {
      if (!popped) widget.onExit();
    },
    child: AnnotatedRegion<SystemUiOverlayStyle>(
      value: SystemUiOverlayStyle.dark,
      child: Scaffold(
        body: SafeArea(
          child: Padding(
            padding: const EdgeInsets.symmetric(horizontal: 18),
            child: Column(
              children: [
                Padding(
                  padding: const EdgeInsets.symmetric(vertical: 6),
                  child: Row(
                    children: [
                      IconButton(
                        key: const ValueKey('independent-back'),
                        onPressed: widget.onExit,
                        tooltip: '返回',
                        icon: const Icon(
                          Icons.arrow_back_ios_new_rounded,
                          size: 19,
                        ),
                      ),
                      const Expanded(
                        child: Text(
                          '旅行相册',
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: TextStyle(
                            fontSize: 18,
                            color: _ink,
                            fontWeight: FontWeight.bold,
                          ),
                        ),
                      ),
                      Flexible(
                        child: Align(
                          alignment: Alignment.centerRight,
                          child: FittedBox(
                            fit: BoxFit.scaleDown,
                            child: Text(
                              '${(_selected + 1).toString().padLeft(2, '0')}  /  ${galleryPhotos.length}',
                              style: const TextStyle(
                                color: _rust,
                                fontWeight: FontWeight.w600,
                                letterSpacing: 1,
                                fontFeatures: [FontFeature.tabularFigures()],
                              ),
                            ),
                          ),
                        ),
                      ),
                    ],
                  ),
                ),
                Expanded(
                  child: LayoutBuilder(
                    builder: (context, box) {
                      if (box.maxWidth > box.maxHeight && box.maxWidth > 460) {
                        return Row(
                          children: [
                            Expanded(child: _spread()),
                            const SizedBox(width: 24),
                            Expanded(
                              child: SingleChildScrollView(child: _details()),
                            ),
                          ],
                        );
                      }
                      return Column(
                        children: [
                          Expanded(child: _spread()),
                          ConstrainedBox(
                            constraints: BoxConstraints(
                              maxHeight: box.maxHeight * .55,
                            ),
                            child: SingleChildScrollView(child: _details()),
                          ),
                        ],
                      );
                    },
                  ),
                ),
              ],
            ),
          ),
        ),
      ),
    ),
  );
}
