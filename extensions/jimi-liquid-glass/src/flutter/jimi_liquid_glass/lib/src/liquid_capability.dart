import 'package:flet/flet.dart';

import 'liquid_frame_metrics.dart';
import 'liquid_surface.dart';

class LiquidCapabilityService extends FletService {
  LiquidCapabilityService({required super.control});

  final LiquidFrameMetrics _metrics = LiquidFrameMetrics();

  @override
  void init() {
    super.init();
    control.addInvokeMethodListener(_invoke);
  }

  Future<dynamic> _invoke(String method, dynamic arguments) async {
    if (method == 'motion_capabilities') {
      return {
        'native_page_motion': true,
        'scene_snapshot_motion': true,
        'primary_motion_scope': true,
      };
    }
    if (method == 'capabilities') {
      final result = await LiquidProgram.capabilities();
      return {
        ...result,
        'native_page_motion': true,
        'scene_snapshot_motion': true,
        'primary_motion_scope': true,
      };
    }
    if (arguments != null && arguments is! Map) {
      throw ArgumentError('Frame metrics arguments must be a map');
    }
    final args = arguments as Map? ?? const {};
    if (method == 'start_frame_metrics') {
      final target = args['target_hz'] ?? 120;
      final capacity = args['max_samples'] ?? 240;
      if (target is! num || capacity is! int) {
        throw ArgumentError(
          'target_hz must be numeric; max_samples an integer',
        );
      }
      return _metrics.start(targetHz: target.toDouble(), maxSamples: capacity);
    }
    if (method == 'frame_metrics') {
      final stop = args['stop'] ?? true;
      if (stop is! bool) throw ArgumentError('stop must be a boolean');
      return _metrics.summary(stopRecording: stop);
    }
    throw StateError('Unknown liquid-glass capability method: $method');
  }

  @override
  void dispose() {
    _metrics.dispose();
    control.removeInvokeMethodListener(_invoke);
    super.dispose();
  }
}
