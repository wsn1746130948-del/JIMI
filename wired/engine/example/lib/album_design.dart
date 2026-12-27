/// One host's visual choices. Only public engine types cross this boundary.
/// Use any of these functions independently, or replace them in your app.
library;

import 'dart:math' as math;
import 'package:engine_motion/photos.dart';
import 'package:flutter/material.dart';

const journalPaper = Color(0xfff8f5eb);
const journalInk = Color(0xff183b37);
const _rule = Color(0x40284b42);

String _number(int index) => (index + 1).toString().padLeft(2, '0');

Widget journalCatalog(BuildContext context, PhotoCatalog catalog) {
  // A photographic index. The anchor covers just the picture, leaving the
  // independently laid out title and caption outside the flight.
  return Column(
    key: const ValueKey('journal-index'),
    children: [
      const Divider(height: 1, color: journalInk),
      for (int i = 0; i < catalog.length; i++) ...[
        Padding(
          padding: const EdgeInsets.symmetric(vertical: 12),
          child: Row(
            children: [
              Expanded(
                flex: 4,
                child: AspectRatio(
                  aspectRatio: 1.09,
                  child: catalog.thumbnail(i, radius: 5, builder: _print),
                ),
              ),
              const SizedBox(width: 16),
              Expanded(flex: 5, child: _caption(catalog, i)),
            ],
          ),
        ),
        const Divider(height: 1, color: _rule),
      ],
    ],
  );
}

Widget _caption(PhotoCatalog catalog, int i) {
  final item = catalog.photoAt(i);
  return TextButton(
    key: ValueKey('journal-caption-$i'),
    onPressed: () => catalog.open(i),
    style: TextButton.styleFrom(
      foregroundColor: journalInk,
      padding: EdgeInsets.zero,
      shape: const RoundedRectangleBorder(),
      alignment: Alignment.centerLeft,
    ),
    child: Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Row(
          children: [
            Expanded(
              child: Text(
                _number(i),
                style: const TextStyle(
                  fontSize: 13,
                  letterSpacing: 1.6,
                  fontWeight: FontWeight.w700,
                  color: Color(0xff99502a),
                ),
              ),
            ),
            const Icon(Icons.north_east, size: 18),
          ],
        ),
        const SizedBox(height: 6),
        Text(
          item.title,
          style: const TextStyle(
            fontWeight: FontWeight.bold,
            fontSize: 21,
            height: 1.2,
          ),
        ),
        const SizedBox(height: 5),
        Text(
          item.caption,
          style: const TextStyle(
            fontSize: 13,
            height: 1.45,
            color: Color(0xff51655e),
          ),
        ),
      ],
    ),
  );
}

Widget _print(
  BuildContext context,
  int index,
  ViewerPhoto photo,
  Widget image,
  VoidCallback open,
) => TextButton(
  key: ValueKey('journal-thumbnail-$index'),
  onPressed: open,
  style: TextButton.styleFrom(
    padding: EdgeInsets.zero,
    shape: const RoundedRectangleBorder(),
    foregroundColor: journalPaper,
  ),
  child: Semantics(
    label: '查看照片，${photo.title}',
    child: SizedBox.expand(child: image),
  ),
);

Widget journalControls(BuildContext context, PhotoControls c) {
  final compact = MediaQuery.sizeOf(context).height < 470;
  return SafeArea(
    key: const ValueKey('journal-controls'),
    minimum: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
    child: Column(
      children: [
        const SizedBox(height: 4),
        Row(
          mainAxisAlignment: MainAxisAlignment.spaceBetween,
          children: [
            IconButton.filled(
              key: const ValueKey('journal-close'),
              style: IconButton.styleFrom(
                backgroundColor: journalPaper,
                foregroundColor: journalInk,
              ),
              tooltip: '返回相册',
              onPressed: c.close,
              icon: const Icon(Icons.arrow_back),
            ),
            IconButton.filled(
              key: const ValueKey('journal-fit'),
              style: IconButton.styleFrom(
                backgroundColor: journalPaper,
                foregroundColor: journalInk,
              ),
              tooltip: c.fitted ? '铺满屏幕' : '查看全图',
              onPressed: c.toggleFit,
              icon: Icon(
                c.fitted ? Icons.fullscreen : Icons.fit_screen_outlined,
              ),
            ),
          ],
        ),
        const Spacer(),
        Material(
          color: journalPaper,
          shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(6)),
          child: Padding(
            padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 6),
            child: Row(
              children: [
                IconButton(
                  key: const ValueKey('journal-prev'),
                  tooltip: '上一张',
                  color: journalInk,
                  onPressed: c.index == 0 ? null : () => c.select(c.index - 1),
                  icon: const Icon(Icons.chevron_left),
                ),
                Expanded(
                  child: Column(
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      FittedBox(
                        fit: BoxFit.scaleDown,
                        child: Text(
                          '${_number(c.index)}   /   ${c.length}     ${c.photo.title}',
                          style: const TextStyle(
                            color: journalInk,
                            fontSize: 17,
                            fontWeight: FontWeight.w700,
                          ),
                        ),
                      ),
                      if (!compact)
                        Text(
                          c.photo.caption,
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: const TextStyle(
                            color: Color(0xff51655e),
                            fontSize: 12,
                          ),
                        ),
                    ],
                  ),
                ),
                IconButton(
                  key: const ValueKey('journal-next'),
                  tooltip: '下一张',
                  color: journalInk,
                  onPressed:
                      c.index == c.length - 1
                          ? null
                          : () => c.select(c.index + 1),
                  icon: const Icon(Icons.chevron_right),
                ),
              ],
            ),
          ),
        ),
      ],
    ),
  );
}

/// Lift the print, pivot about its long edge and settle flat. The same frame
/// function runs in reverse, including partial and cancelled pulls.
Widget unfoldPhoto(BuildContext context, PhotoTransition frame) {
  final t = frame.progress;
  final lift =
      MediaQuery.disableAnimationsOf(context) || t == 0 || t == 1
          ? 0.0
          : math.sin(math.pi * t);
  final travel = Rect.lerp(frame.source, frame.viewport, t)!;
  final side = frame.source.center.dx <= frame.viewport.center.dx ? 1.0 : -1.0;
  final rect = travel.translate(
    side * lift * frame.viewport.width * .043,
    -lift * frame.viewport.height * .073,
  );
  final matrix =
      Matrix4.identity()
        ..setEntry(
          3,
          2,
          -.65 / frame.viewport.longestSide.clamp(1.0, double.infinity),
        )
        ..rotateY(side * .49 * lift)
        ..rotateZ(side * .084 * lift);
  return Stack(
    fit: StackFit.expand,
    children: [
      ColoredBox(color: Colors.black.withValues(alpha: t * t)),
      Positioned.fromRect(
        rect: rect,
        child: Transform(
          key: const ValueKey('journal-flight'),
          transform: matrix,
          alignment: Alignment.center,
          child: DecoratedBox(
            decoration: BoxDecoration(
              boxShadow: [
                if (lift > 0)
                  BoxShadow(
                    color: Colors.black.withValues(alpha: .30 * lift),
                    offset: Offset(0, 16 * lift),
                    blurRadius: 26 * lift,
                  ),
              ],
            ),
            child: ClipRRect(
              key: const ValueKey('journal-frame'),
              borderRadius: BorderRadius.circular(frame.sourceRadius * (1 - t)),
              child: frame.media(rect.size),
            ),
          ),
        ),
      ),
    ],
  );
}
