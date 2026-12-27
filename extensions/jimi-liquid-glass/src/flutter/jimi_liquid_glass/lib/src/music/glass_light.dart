import 'dart:math' as math;
import 'dart:ui' as ui;

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/scheduler.dart';

Color mix(Color a, Color b, double t) => Color.lerp(a, b, t.clamp(0.0, 1.0))!;

/// The dark upper glass and the three light colours are chosen once per cover.
/// A neutral sleeve keeps the deep indigo of the empty player.
class GlassPalette {
  const GlassPalette(this.top, this.deep, this.bottom, this.a, this.b, this.c);
  final Color top, deep, bottom, a, b, c;
  Color get vinyl {
    final source = HSLColor.fromColor(c);
    if (source.saturation < .075) return const Color(0xff687b9a);
    return source.withSaturation((source.saturation*1.22).clamp(.50,.82)).withLightness(.57).toColor();
  }

  static const fallback = GlassPalette(Color(0xff061380), Color(0xff0a2cc9),
      Color(0xff2150ee), Color(0xff6fe6ff), Color(0xffd8a7ff), Color(0xfffcdeff));
  static const night = GlassPalette(Color(0xff273853), Color(0xff0d1526),
      Color(0xff101526), Color(0xff4776ab), Color(0xffaa798e), Color(0xff627da1));

  static Future<GlassPalette> read(Uint8List cover, {bool stage = false}) async {
    final codec = await ui.instantiateImageCodec(cover, targetWidth: 28, targetHeight: 28);
    try {
      final image = (await codec.getNextFrame()).image;
      try {
        final data = await image.toByteData();
        if (data == null) return stage ? night : fallback;
        return stage ? album(data.buffer.asUint8List()) : sample(data.buffer.asUint8List());
      } finally {
        image.dispose();
      }
    } finally {
      codec.dispose();
    }
  }

  // Weight the actual regions of the sleeve instead of picking one average
  // hue. A small, warm rim light can then survive a mostly blue photograph.
  // This runs once per cover, never in the paint loop.
  static GlassPalette album(Uint8List pixels) {
    if (pixels.length < 28 * 28 * 4) return night;
    Color band(int y0, int y1, {int start = 0, int end = 28, bool highlight = false}) {
      double r = 0, g = 0, b = 0, weights = 0;
      for (int y = y0; y < y1; y++) {
        for (int x = start; x < end; x++) {
          final i = (y*28 + x)*4;
          final red = pixels[i]/255, green = pixels[i+1]/255, blue = pixels[i+2]/255;
          final high = math.max(red, math.max(green, blue));
          final chroma = high - math.min(red, math.min(green, blue));
          final amount = (highlight ? math.pow(high, 5).toDouble() : .55 + high) *
              (.2 + chroma) * pixels[i+3]/255;
          weights += amount;
          r += red*amount;
          g += green*amount;
          b += blue*amount;
        }
      }
      if (weights < .001) return night.deep;
      return Color.from(alpha: 1, red: (r/weights).clamp(0, 1),
          green: (g/weights).clamp(0, 1), blue: (b/weights).clamp(0, 1));
    }
    final sky = band(0, 11), middle = band(8, 21), dark = band(16, 28);
    // A pink sunset and blue sea shouldn't average into a purple disc.
    // Vote on a circular hue wheel and smooth the neighbouring bins. Ignore
    // grey margins and isolated bright pixels, which are often printed text.
    final bins = List<double>.filled(36, 0);
    for (var i = 0; i+3 < pixels.length; i+=4) {
      final hsv = HSVColor.fromColor(Color.fromARGB(255,pixels[i],pixels[i+1],pixels[i+2]));
      if (hsv.value < .13 || hsv.saturation < .12) continue;
      final k = (hsv.hue/10).round()%36;
      final weight = hsv.saturation * math.sqrt(hsv.value) * pixels[i+3]/255;
      bins[k] += weight;
      bins[(k+35)%36] += weight*.52;
      bins[(k+1)%36] += weight*.52;
    }
    final best = bins.reduce(math.max);
    final index = bins.indexOf(best);
    final tint = best < 4 ? band(0,28,highlight:true) :
        HSLColor.fromAHSL(1, index*10.0, .58, .54).toColor();
    const ink = Color(0xff090d16);
    return GlassPalette(mix(sky, ink, .43), mix(middle, ink, .64), mix(dark, ink, .44),
      band(5, 25, end: 14, highlight: true), band(4, 26, start: 14, highlight: true),
      tint);
  }

  static GlassPalette sample(Uint8List rgba) {
    if (rgba.isEmpty) return fallback;
    double u = 0, v = 0, weight = 0, luma = 0;
    for (var i = 0; i + 3 < rgba.length; i += 4) {
      final r = rgba[i] / 255, g = rgba[i + 1] / 255, b = rgba[i + 2] / 255;
      final chroma = math.max(r, math.max(g, b)) - math.min(r, math.min(g, b));
      final light = .25 * r + .62 * g + .13 * b;
      final w = (.3 + light) * chroma * rgba[i + 3] / 255;
      u += (r - .5 * (g + b)) * w;
      v += (g - b) * .866 * w;
      weight += w;
      luma += light;
    }
    if (weight < rgba.length * .007) return fallback;
    final hue = (math.atan2(v, u) * 180 / math.pi + 360) % 360;
    final brightness = luma * 4 / rgba.length;
    final sea = ((234 - hue) / 38).clamp(0.0, 1.0);
    final base = GlassPalette(
      mix(const Color(0xff051083), const Color(0xff041741), sea),
      mix(const Color(0xff052bcd), const Color(0xff0d3280), sea),
      mix(const Color(0xff1155fc), const Color(0xff136cc3), sea),
      mix(const Color(0xff50f4ff), const Color(0xff25d3ff), sea),
      mix(const Color(0xfff66af5), const Color(0xff9f7bf3), sea),
      mix(const Color(0xffff93ff), const Color(0xff7dbeff), sea),
    );
    Color tone(double shift, double s, double l) =>
        HSLColor.fromAHSL(1, (hue + shift + 360) % 360, s, l).toColor();
    final tinted = GlassPalette(
      tone(8, .78, .13 + .07 * brightness), tone(1, .81, .27),
      tone(0, .85, .40), tone(-37, .98, .66), tone(40, .94, .69), tone(18, .93, .81));
    final hueDistance = ((hue - 218 + 540) % 360 - 180).abs();
    return base.blend(tinted, ((hueDistance - 20) / 49).clamp(0.0, .93));
  }

  GlassPalette blend(GlassPalette p, double t) => GlassPalette(
    mix(top, p.top, t), mix(deep, p.deep, t), mix(bottom, p.bottom, t),
    mix(a, p.a, t), mix(b, p.b, t), mix(c, p.c, t));
}

/// A lamp already convolved with the frosted sheet. Both the canvas and the
/// glyph shaders sample the same profile. No readback from the GPU or full
/// screen backdrop buffer is needed to colour each letter.
class _Lamp {
  _Lamp(this.x, this.y, double radius, this.tone, double power)
      : sigma = math.sqrt(radius * radius * 1.43 + .084 * .084),
        energy = power * .93 * (1 - .084 * .084 / (radius * radius * 1.43 + .084 * .084));
  final double x, y, sigma, energy;
  final Color tone;
  static const stops = [0.0, .105, .22, .38, .56, .78, 1.0];
  static const strength = [1.0, .96, .81, .51, .21, .047, 0.0];
  double at(double px, double py) {
    final dx = px - x, dy = (py - y) / 1.623;
    final d = math.sqrt(dx * dx + dy * dy) / (3.1 * sigma);
    for (var i = 1; i < stops.length; i++) {
      if (d < stops[i]) {
        final k = (d - stops[i - 1]) / (stops[i] - stops[i - 1]);
        return energy * (strength[i - 1] * (1 - k) + strength[i] * k);
      }
    }
    return 0;
  }
}

class LightField {
  LightField(this.palette, double t) {
    final s = math.sin, c = math.cos;
    final ripple = s(t * 1.61 + .4), depth = s(t * 2.2);
    final left = .19 + .14 * s(t * 1.7 - .95) + .07 * c(t * 2.63);
    final middle = .54 + .075 * s(t * .93) + .138 * s(t * 1.36 - .39) + .062 * c(t * 2.26 + .2);
    final right = .81 + .14 * c(t * 1.83 + .27) + .06 * s(t * 2.69);
    _lamps = [
      _Lamp(.36 + .16 * s(.93*t), 1.15 + .03*ripple, .32, palette.bottom, .405),
      _Lamp(.87 + .12*c(1.42*t), 1.136 + .08*depth, .26, palette.deep, .355),
      _Lamp(left, .929 + .109*c(2.16*t), .135 + .014*ripple, palette.a, .73 + .215*s(2.42*t + .27)),
      _Lamp(right, .938 + .105*ripple, .154 + .019*depth, palette.b, .76 + .21*c(1.79*t + .8)),
      _Lamp(middle, .934 + .071*s(t*1.90+.5), .162 + .0165*c(t*2.75), palette.c, .88 + .095*c(2.16*t-.42)),
      _Lamp(.52 + .35*s(t*1.28+1.2), 1.15 - .065*c(t*2.65), .10,
          mix(palette.b, palette.a, .38+.34*ripple), .65+.26*ripple),
    ];
  }

  final GlassPalette palette;
  late final List<_Lamp> _lamps;
  late final Color base = mix(palette.top, palette.deep, .15);

  Color sample(double x, double y) {
    double r = base.r, g = base.g, b = base.b;
    for (final lamp in _lamps) {
      final k = lamp.at(x, y);
      r += (1 - r) * lamp.tone.r * k;
      g += (1 - g) * lamp.tone.g * k;
      b += (1 - b) * lamp.tone.b * k;
    }
    return Color.from(alpha: 1, red: r, green: g, blue: b);
  }

  Color tint(double x, double y, {required bool focus}) {
    final light = mix(sample(x, y), sample(x, .91), .56);
    final high = math.max(.01, math.max(light.r, math.max(light.g, light.b)));
    final hue = (light.g - light.r) / high;
    final rim = Color.from(alpha: 1,
      red: (1.38 * light.r/high - .12 - .46*hue).clamp(0, 1),
      green: (1.24 * light.g/high - .095 + .33*hue).clamp(0, 1),
      blue: (1.10 * light.b/high).clamp(0, 1));
    final energy = ((.29*light.r + .56*light.g + .15*light.b - .365) / .412).clamp(0, 1);
    return mix(rim, Colors.white, focus ? .69 + .20*energy : .14 + .35*energy);
  }

  void paint(Canvas canvas, Size size) {
    final rect = Offset.zero & size;
    canvas.drawRect(rect, Paint()..color = base);
    canvas.save();
    canvas.scale(size.width, size.height * 1.623);
    for (final lamp in _lamps) {
      final shader = ui.Gradient.radial(Offset(lamp.x, lamp.y / 1.623), lamp.sigma*3.1,
          [for (final a in _Lamp.strength) lamp.tone.withValues(alpha: a * lamp.energy)], _Lamp.stops);
      canvas.drawRect(const Rect.fromLTWH(0, 0, 1, .617), Paint()
        ..isAntiAlias = false
        ..blendMode = BlendMode.screen
        ..shader = shader);
    }
    canvas.restore();
    canvas.drawRect(rect, Paint()..color = const Color(0x07dce8ff));
  }
}

/// One ticker per visible surface, regardless of whether the lyrics are open.
/// The route below a full-screen player is muted by Flutter's TickerMode.
class GlassMotion extends ChangeNotifier {
  GlassMotion(TickerProvider vsync, {this.stage = false}) {
    if (stage) {
      _from = _target = GlassPalette.night;
      field = LightField(GlassPalette.night, 0);
    }
    _ticker = vsync.createTicker(_tick)..start();
  }
  final bool stage;
  double get phase => _phase;
  late final Ticker _ticker;
  bool playing = false, reduced = false, dark = false;
  double turns = 0, _velocity = 0;
  Color get ink => dark ? const Color(0xfff7f8fb) : const Color(0xff14161c);
  Color get accent => field.palette.vinyl;
  double _phase = 0, _fade = 1;
  int _last = 0, _request = 0;
  Duration elapsed = Duration.zero;
  GlassPalette _from = GlassPalette.fallback, _target = GlassPalette.fallback;
  LightField field = LightField(GlassPalette.fallback, 0);

  Future<void> artwork(Uint8List? bytes, {GlassPalette? fallback}) async {
    final request = ++_request;
    var palette = fallback ?? (stage ? GlassPalette.night : GlassPalette.fallback);
    if (bytes != null) {
      try {
        palette = await GlassPalette.read(bytes, stage: stage);
      } catch (_) {
        // A corrupt JPEG must not disturb audio or text.
      }
    }
    if (_request != request) return;
    _from = field.palette;
    _target = palette;
    _fade = 0;
  }

  void _tick(Duration time) {
    final ms = time.inMilliseconds;
    if (ms - _last < (reduced ? 65 : 30)) return;
    final dt = (ms - _last).clamp(0, 80) / 1000;
    elapsed = time;
    _last = ms;
    if (!reduced) _phase += dt * .90 * (playing ? 1 : .58);
    if (stage && !reduced) {
      _velocity += ((playing ? 1 : 0) - _velocity) * (1 - math.exp(-dt*8));
      turns = (turns + dt*_velocity/26) % 1;
    }
    _fade = math.min(1, _fade + dt / .88);
    field = LightField(_from.blend(_target, _fade*_fade*(3-2*_fade)), _phase);
    notifyListeners();
  }

  @override
  void dispose() {
    _request++;
    _ticker.dispose();
    super.dispose();
  }
}

class GlassBackdrop extends CustomPainter {
  GlassBackdrop(this.motion) : super(repaint: motion);
  final GlassMotion motion;
  @override
  void paint(Canvas canvas, Size size) => motion.field.paint(canvas, size);
  @override
  bool shouldRepaint(GlassBackdrop old) => old.motion != motion;
}
