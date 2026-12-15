part of 'anime_companion.dart';

const rigDuskGradient = LinearGradient(
  begin: Alignment.topCenter,
  end: Alignment.bottomCenter,
  colors: [
    Color(0x55051a38),
    Color(0x00051836),
    Color(0x00051836),
    Color(0xb008162c),
  ],
  stops: [0, .35, .61, 1],
);

const rigFigureGradient = LinearGradient(
  begin: Alignment.topCenter,
  end: Alignment.bottomCenter,
  stops: [.58, .71, .82, .94, 1],
  colors: [
    Color(0x00061524),
    Color(0x3d061524),
    Color(0x900b1c31),
    Color(0x5c0b1c31),
    Color(0x660b1c31),
  ],
);

// Reuse the launcher's decoded assets. Each listener receives its own
// ImageInfo handle, which we keep only until both renders are encoded.
Future<ImageInfo> _wallpaperAsset(String path, double pixelRatio) async {
  final stream = AssetImage(path, package: rigAssetPackage)
      .resolve(ImageConfiguration(devicePixelRatio: pixelRatio));
  final ready = Completer<ImageInfo>();
  final listener = ImageStreamListener((image, _) => ready.complete(image),
      onError: ready.completeError);
  stream.addListener(listener);
  try {
    return await ready.future;
  } finally {
    stream.removeListener(listener);
  }
}

/// Renders the two system surfaces entirely from artwork. [figure] is the
/// home portrait in logical screen coordinates, excluding bottomExtension.
Future<Map<String, Uint8List>> renderRigWallpapers({
  required Size size,
  required double pixelRatio,
  required bool anime,
  Rect? figure,
}) async {
  if (!size.isFinite ||
      size.isEmpty ||
      !pixelRatio.isFinite ||
      pixelRatio <= 0) {
    throw ArgumentError('Invalid wallpaper viewport');
  }
  // Match RigWallpaper's bitmap budget while preserving the aspect ratio.
  final nativeWidth = math.max(1, (size.width * pixelRatio).round());
  final nativeHeight = math.max(1, (size.height * pixelRatio).round());
  final scale = math.min(
      1.0,
      math.min(4096 / math.max(nativeWidth, nativeHeight),
          math.sqrt(4194304 / (nativeWidth * nativeHeight))));
  final width = math.max(1, (nativeWidth * scale).floor());
  final height = math.max(1, (nativeHeight * scale).floor());
  final bounds = Offset.zero & size;
  final frame = figure != null && figure.isFinite && !figure.isEmpty
      ? figure
      : Rect.fromCenter(
          center: Offset(size.width / 2, size.height * .55),
          width: math.min(size.width, 590.0),
          height: size.height * .64,
        );
  ImageInfo? dusk, actor;

  Future<Uint8List> render({required bool lock}) async {
    final recorder = ui.PictureRecorder();
    final canvas = Canvas(recorder)
      ..scale(width / size.width, height / size.height)
      ..clipRect(bounds);
    void shade(Rect rect, LinearGradient gradient) {
      canvas.drawRect(rect, Paint()..shader = gradient.createShader(rect));
    }

    try {
      if (anime) {
        paintImage(
          canvas: canvas,
          rect: bounds,
          image: dusk!.image,
          fit: BoxFit.cover,
          filterQuality: FilterQuality.low,
        );
        shade(bounds, rigDuskGradient);
      } else {
        const Aurora().paint(canvas, size);
      }
      shade(
          bounds,
          lock
              ? const LinearGradient(
                  begin: Alignment.topCenter,
                  end: FractionalOffset(.5, .44),
                  colors: [Color(0x66061529), Color(0x00061529)],
                )
              : const LinearGradient(
                  begin: Alignment.topCenter,
                  end: FractionalOffset(.5, .16),
                  colors: [Color(0x33061529), Color(0x00061529)],
                ));
      if (anime) {
        // Shift the lock portrait below the system clock without resizing
        // the face. Extend the cel beneath the dock just like _homeLayout.
        final top = frame.top + (lock ? size.height * .09 : 0);
        canvas.save();
        canvas.translate(frame.left, top);
        _FigurePainter(
                actor!.image, 0, 0, 'idle', false, size.height - frame.bottom)
            .paint(canvas, Size(frame.width, size.height - frame.top));
        canvas.restore();
        shade(Rect.fromLTRB(frame.left, top - 7, frame.right, size.height),
            rigFigureGradient);
      }
      final picture = recorder.endRecording();
      try {
        final image = await picture.toImage(width, height);
        try {
          final png = await image.toByteData(format: ui.ImageByteFormat.png);
          if (png == null) throw StateError('Wallpaper encoding failed');
          return png.buffer.asUint8List(png.offsetInBytes, png.lengthInBytes);
        } finally {
          image.dispose();
        }
      } finally {
        picture.dispose();
      }
    } finally {
      if (recorder.isRecording) recorder.endRecording().dispose();
    }
  }

  try {
    if (anime) {
      dusk = await _wallpaperAsset('assets/dusk.png', pixelRatio);
      actor = await _wallpaperAsset('assets/frieren-full.png', pixelRatio);
    }
    // Encode in series to hold only one full-size output image at a time.
    return {
      'home': await render(lock: false),
      'lock': await render(lock: true),
    };
  } finally {
    actor?.dispose();
    dusk?.dispose();
  }
}
