import 'dart:math' as math;

import 'package:engine_motion/engine_motion.dart';
import 'package:engine_motion/photos.dart';
import 'package:flutter/material.dart';

import 'album_design.dart';
import 'gallery_data.dart';
export 'gallery_data.dart';

final _photos = [
  for (final item in galleryPhotos)
    ViewerPhoto(
      image:
          item.aspectRatio == 1
              ? ResizeImage(AssetImage(item.asset), width: 1560)
              : AssetImage(item.asset),
      preview: ResizeImage(AssetImage(item.asset), width: 540),
      title: item.title,
      caption: item.caption,
      aspectRatio: item.aspectRatio,
    ),
];

class GalleryPanel extends StatefulWidget {
  const GalleryPanel({
    super.key,
    required this.onBack,
    required this.binding,
    this.initialIndex = 0,
  });

  final VoidCallback onBack;
  final MotionBinding binding;
  final int initialIndex;

  @override
  State<GalleryPanel> createState() => _GalleryPanelState();
}

// Only the acceptance app offers comparison switches. Production code can
// simply pass its own functions to PhotoViewerStage at construction.
class _GalleryPanelState extends State<GalleryPanel> {
  bool _customUI = false;
  bool _customMotion = false;

  @override
  Widget build(BuildContext context) => PhotoViewerStage(
    binding: widget.binding,
    initialIndex: widget.initialIndex,
    photos: _photos,
    onClose: widget.onBack,
    controlsBuilder: _customUI ? journalControls : null,
    transitionBuilder: _customMotion ? unfoldPhoto : null,
    catalogBuilder: _album,
  );

  Widget _switch(String id, String label, bool enabled, VoidCallback toggle) {
    final ink = _customUI ? journalInk : const Color(0xff1a3560);
    return Expanded(
      child: GlassControl(
        key: ValueKey(id),
        semanticLabel: label,
        toggled: enabled,
        controlBuilder: (context, state, content, glass) {
          if (!state.selected) return glass;
          return Transform.scale(
            scale: 1 - .028 * state.pressure,
            child: DecoratedBox(
              decoration: BoxDecoration(
                color: ink,
                borderRadius: BorderRadius.circular(state.radius),
                border:
                    state.focused
                        ? Border.all(color: const Color(0xffdf944c), width: 2)
                        : null,
              ),
              child: content,
            ),
          );
        },
        onPressed: toggle,
        radius: 24,
        tint: enabled ? ink : const Color(0x64ffffff),
        foregroundColor: enabled ? Colors.white : ink,
        child: SizedBox(
          height: 48,
          child: Padding(
            padding: const EdgeInsets.symmetric(horizontal: 10),
            child: Row(
              mainAxisAlignment: MainAxisAlignment.center,
              children: [
                Icon(
                  enabled ? Icons.check_circle_rounded : Icons.circle_outlined,
                  size: 18,
                ),
                const SizedBox(width: 6),
                Flexible(
                  child: FittedBox(
                    fit: BoxFit.scaleDown,
                    child: Text(
                      label,
                      style: const TextStyle(
                        fontWeight: FontWeight.w600,
                        fontSize: 15,
                      ),
                    ),
                  ),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }

  Widget _album(BuildContext context, PhotoCatalog catalog) {
    final safe = MediaQuery.paddingOf(context);
    final display = MediaQuery.sizeOf(context);
    final album = DecoratedBox(
      decoration:
          _customUI
              ? const BoxDecoration(color: journalPaper)
              : const BoxDecoration(
                gradient: LinearGradient(
                  begin: Alignment.topLeft,
                  end: Alignment.bottomRight,
                  colors: [
                    Color(0xFFF7F9FF),
                    Color(0xFFECEFFF),
                    Color(0xFFDBF4F2),
                  ],
                ),
              ),
      child: SingleChildScrollView(
        key: PageStorageKey(_customUI ? 'gallery-journal' : 'gallery-grid'),
        padding: EdgeInsets.fromLTRB(
          safe.left + 16,
          safe.top + 8,
          safe.right + 16,
          safe.bottom + 98,
        ),
        child: Align(
          alignment: Alignment.topCenter,
          child: ConstrainedBox(
            constraints: const BoxConstraints(maxWidth: 700),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                Row(
                  children: [
                    Expanded(
                      child: Text(
                        '相册',
                        style: TextStyle(
                          color:
                              _customUI ? journalInk : const Color(0xff15223f),
                          fontSize: 30,
                          fontWeight: FontWeight.w700,
                        ),
                      ),
                    ),
                    Text(
                      '${catalog.length} 张照片',
                      style: TextStyle(
                        fontSize: 15,
                        fontWeight: FontWeight.w500,
                        color: _customUI ? journalInk : const Color(0xFF4F6482),
                      ),
                    ),
                  ],
                ),
                const SizedBox(height: 5),
                Row(
                  children: [
                    _switch(
                      'gallery-ui',
                      '自定义 UI',
                      _customUI,
                      () => setState(() => _customUI = !_customUI),
                    ),
                    const SizedBox(width: 9),
                    _switch(
                      'gallery-motion',
                      '自定义动效',
                      _customMotion,
                      () => setState(() => _customMotion = !_customMotion),
                    ),
                  ],
                ),
                const SizedBox(height: 12),
                if (_customUI)
                  journalCatalog(context, catalog)
                else ...[
                  SizedBox(
                    height: math.min(
                      370.0,
                      math.max(
                        148.0,
                        (display.height - safe.vertical) * .403 - 43,
                      ),
                    ),
                    child: catalog.thumbnail(
                      0,
                      radius: 28,
                      overlay: const _Legend(0, featured: true),
                    ),
                  ),
                  const SizedBox(height: 10),
                  for (int row = 0; row < 3; row++) ...[
                    AspectRatio(
                      aspectRatio: 1.18,
                      child: Row(
                        crossAxisAlignment: CrossAxisAlignment.stretch,
                        textDirection:
                            row.isOdd ? TextDirection.rtl : TextDirection.ltr,
                        children: [
                          Expanded(
                            flex: 56,
                            child: catalog.thumbnail(
                              1 + row * 3,
                              overlay: _Legend(1 + row * 3),
                            ),
                          ),
                          const SizedBox(width: 10),
                          Expanded(
                            flex: 44,
                            child: Column(
                              children: [
                                Expanded(
                                  child: catalog.thumbnail(
                                    2 + row * 3,
                                    radius: 19,
                                    overlay: _Legend(2 + row * 3, small: true),
                                  ),
                                ),
                                const SizedBox(height: 10),
                                Expanded(
                                  child: catalog.thumbnail(
                                    3 + row * 3,
                                    radius: 19,
                                    overlay: _Legend(3 + row * 3, small: true),
                                  ),
                                ),
                              ],
                            ),
                          ),
                        ],
                      ),
                    ),
                    if (row != 2) const SizedBox(height: 10),
                  ],
                ],
              ],
            ),
          ),
        ),
      ),
    );
    if (!_customUI) return album;
    // Leave the last rows scrollable behind the host's floating tab bar.
    return Stack(
      fit: StackFit.expand,
      children: [
        album,
        Positioned(
          left: 0,
          right: 0,
          bottom: 0,
          height: safe.bottom + 112,
          child: const IgnorePointer(
            child: DecoratedBox(
              decoration: BoxDecoration(
                gradient: LinearGradient(
                  begin: Alignment.topCenter,
                  end: Alignment.bottomCenter,
                  colors: [Color(0x00f8f5eb), Color(0xecf8f5eb), journalPaper],
                  stops: [0, .42, 1],
                ),
              ),
            ),
          ),
        ),
      ],
    );
  }
}

class _Legend extends StatelessWidget {
  const _Legend(this.index, {this.featured = false, this.small = false});
  final int index;
  final bool featured, small;

  @override
  Widget build(BuildContext context) => DecoratedBox(
    decoration: const BoxDecoration(
      gradient: LinearGradient(
        begin: Alignment.topCenter,
        end: Alignment.bottomCenter,
        colors: [Colors.transparent, Color(0x00132236), Color(0xA309101F)],
        stops: [0, .55, 1],
      ),
    ),
    child: Padding(
      padding: EdgeInsets.all(
        featured
            ? 20
            : small
            ? 11
            : 14,
      ),
      child: Align(
        alignment: Alignment.bottomLeft,
        child: FittedBox(
          fit: BoxFit.scaleDown,
          child: Text(
            galleryPhotos[index].title,
            style: TextStyle(
              color: Colors.white,
              fontSize:
                  featured
                      ? 29
                      : small
                      ? 16
                      : 20,
              fontWeight: FontWeight.w600,
              letterSpacing: -.45,
            ),
          ),
        ),
      ),
    ),
  );
}
