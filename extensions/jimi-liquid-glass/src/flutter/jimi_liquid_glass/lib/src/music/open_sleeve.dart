import 'dart:math' as math;
import 'package:flutter/material.dart';

import 'glass_light.dart';
import 'open_music.dart';

/// Original, reusable sleeve artwork for recordings supplied without covers.
/// The same small palette drives the queue thumbnail and the turntable.
class OpenSleeve extends StatelessWidget {
  const OpenSleeve({super.key,required this.track});
  final OpenTrack track;

  static Color tone(OpenTrack song) {
    final base = switch(song.genre) {
      'asian-lofi' => 8, 'jazzhop' => 29, 'activities' => 183,
      'ambient-lofi' => 248, 'chillhop' => 205, 'late-night' => 222,
      'soul-rnb' => 336, 'funk-soul' => 46, 'seasonal-weather' => 163, _ => 275,
    };
    final variation = int.tryParse(song.id.substring(0,math.min(2,song.id.length)),radix:16) ?? 0;
    return HSLColor.fromAHSL(1,(base+variation/8-16+360)%360,.61,.59).toColor();
  }

  static GlassPalette palette(OpenTrack track) {
    final t = tone(track);
    final a = HSLColor.fromColor(t);
    Color hue(double shift,double light) => a.withHue((a.hue+shift+360)%360)
        .withLightness(light).toColor();
    return GlassPalette(hue(7,.14),hue(-3,.24),hue(4,.32),
        hue(-39,.59),hue(42,.73),t);
  }

  @override
  Widget build(BuildContext context) => RepaintBoundary(child: SizedBox.expand(
    child: CustomPaint(painter:_OpenPainter(track))));
}

class _OpenPainter extends CustomPainter {
  _OpenPainter(this.track);
  final OpenTrack track;

  // Broad shapes stay legible at 42 logical pixels. Gentle differences
  // between adjacent tracks come from the same seed as the backdrop.
  void _lanterns(Canvas canvas, Color shade, Color light) {
    final line = Paint()..color=shade..style=PaintingStyle.stroke..strokeWidth=4;
    canvas.drawPath(Path()..moveTo(-10,0)..quadraticBezierTo(162,104,376,5),line);
    for (final point in const [Offset(66,122),Offset(154,109),Offset(290,114)]) {
      final small = point.dx == 154;
      canvas.save();
      canvas.translate(point.dx,point.dy);
      if (small) canvas.scale(.57);
      canvas.drawLine(const Offset(0,-101),const Offset(0,79),line);
      final shape = Rect.fromCenter(center:Offset.zero,width:68,height:85);
      canvas.drawRRect(RRect.fromRectAndRadius(shape,const Radius.circular(27)),Paint()
        ..shader = LinearGradient(colors:[const Color(0xffa42b21),light,const Color(0xffc73428)])
            .createShader(shape));
      for(final y in [-42.0,42.0]) {
        canvas.drawRect(Rect.fromCenter(center:Offset(0,y),width:38,height:8),Paint()..color=shade);
      }
      for(var y=-26.0;y<=26;y+=13) {
        canvas.drawLine(Offset(-31,y),Offset(31,y),Paint()..color=shade.withValues(alpha:.26)..strokeWidth=2);
      }
      canvas.restore();
    }
  }

  void _piano(Canvas canvas, Color shade, Color light) {
    canvas.save();
    canvas.translate(-28,203);
    canvas.rotate(-.29);
    final keys=Paint()..color=shade;
    canvas.drawRect(const Rect.fromLTWH(-8,-7,450,350),keys);
    for(var i=0;i<11;i++) {
      final x=i*41.0;
      canvas.drawRRect(RRect.fromRectAndRadius(Rect.fromLTWH(x,1,38,153),const Radius.circular(4)),
          Paint()..color=light);
    }
    for(var i=0;i<10;i++) {
      if (i%7!=2 && i%7!=6) {
        canvas.drawRRect(RRect.fromRectAndRadius(Rect.fromLTWH(i*41.0+28,0,23,91),const Radius.circular(4)),keys);
      }
    }
    canvas.restore();
  }

  @override
  void paint(Canvas canvas,Size size) {
    final seed = int.tryParse(track.id.substring(0,math.min(7,track.id.length)),radix:16) ?? 1;
    final rnd = math.Random(seed);
    final palette = OpenSleeve.palette(track);
    final bg = mix(palette.top,const Color(0xff070a16),.39);
    final light = mix(palette.b,const Color(0xffffe9ce),.76);
    canvas.save();
    canvas.scale(size.width/360,size.height/360);
    const bounds = Rect.fromLTWH(0,0,360,360);
    canvas.clipRect(bounds);
    final thumbnail = size.width <= 64;
    canvas.drawRect(bounds,Paint()..shader = LinearGradient(begin: Alignment.topCenter,
      end:Alignment.bottomCenter, colors:[bg,palette.c,light,palette.a,bg],
      stops:const [0,.34,.59,.78,1]).createShader(bounds));
    final sun = Offset(114+rnd.nextDouble()*138,112+rnd.nextDouble()*52);
    canvas.drawCircle(sun,138,Paint()..shader=RadialGradient(colors:[
      light.withValues(alpha:.65),light.withValues(alpha:0)]).createShader(Rect.fromCircle(center:sun,radius:138)));
    canvas.drawCircle(sun,28+rnd.nextDouble()*30,Paint()..color=const Color(0xfffff5d7));
    final detail = math.Random(seed ^ 0xdca3);
    for (var i=0;i<6;i++) {
      final phase=rnd.nextDouble()*5;
      final path=Path()..moveTo(-2,362);
      for(var x=-2;x<365;x+=thumbnail ? 10 : 2) {
        final y=178+21.4*i+math.sin(x*.014+phase)*20+math.sin(x*.043+phase)*6+detail.nextDouble()*2;
        path.lineTo(x.toDouble(),y);
      }
      path..lineTo(364,362)..close();
      canvas.drawPath(path,Paint()..color=mix(palette.c,bg,.23+.145*i));
    }
    if(track.genre=='asian-lofi') {
      _lanterns(canvas,bg,light);
    } else if (track.genre=='jazzhop') {
      _piano(canvas,bg,light);
    } else if (track.genre=='funk-soul'||track.genre=='soul-rnb') {
      const center=Offset(168,246);
      canvas.drawCircle(center,148,Paint()..color=bg);
      final rings=Paint()..style=PaintingStyle.stroke..strokeWidth=2..color=light.withValues(alpha:.25);
      for(var r=64.0;r<148;r+=11) { canvas.drawCircle(center,r,rings); }
      canvas.drawCircle(center,52,Paint()..color=palette.a);
      canvas.drawCircle(center,9,Paint()..color=light);
    } else if(track.genre=='late-night'||track.genre=='activities') {
      for(var i=0;i<38;i++){
        final y=231+rnd.nextDouble()*70, x=rnd.nextDouble()*355;
        final width=5+rnd.nextDouble()*25;
        canvas.drawRect(Rect.fromLTWH(x,y,width,363-y),Paint()..color=mix(bg,Colors.black,.08+rnd.nextDouble()*.44));
        final brush=Paint()..color=light.withValues(alpha:.61);
        for(var col=2;col<width-3;col+=thumbnail ? 9 : 5) {
          for(var row=y+6;row<335;row+=8) {
            if(detail.nextDouble()>.54)canvas.drawRect(Rect.fromLTWH(x+col,row,2.4,3.1),brush);
          }
        }
      }
    }
    final brush = Paint()..color=Colors.white.withValues(alpha:.55);
    for(int i=0;i<(thumbnail ? 12 : 80);i++){
      canvas.drawCircle(Offset(rnd.nextDouble()*360,rnd.nextDouble()*110),.2+rnd.nextDouble()*.88,brush);
    }
    canvas.restore();
  }

  @override
  bool shouldRepaint(_OpenPainter oldDelegate) => oldDelegate.track.id!=track.id;
}
