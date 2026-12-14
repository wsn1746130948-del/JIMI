import 'package:engine_core/engine_core.dart';
import 'package:engine_motion/engine_motion.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  test('engine stop releases owned players and restart creates a new service',
      () async {
    final module = CardMotionModule();
    final engine = EngineCore()..register(module);
    await engine.start();
    final service = engine.service<CardMotionService>();
    final early = service.createPlayerController()..dispose();
    final player = service.createPlayerController()..showLyrics();
    expect(early.isDisposed, isTrue);
    expect(player.level, PlayerLevel.lyrics);
    expect(module.version.toString(), '0.7.3');

    await engine.stop();
    expect(player.isDisposed, isTrue);
    player.showPlayer();
    expect(player.level, PlayerLevel.mini);
    expect(service.createPlayerController, throwsStateError);
    await engine.start();
    expect(
        engine.service<CardMotionService>().createPlayerController().isDisposed,
        isFalse);
    await engine.stop();
  });
}
