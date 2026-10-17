import 'dart:convert';
import 'package:flet/flet.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';
import 'package:flutter/widgets.dart';
import 'liquid_refresh_budget.dart';

/// One native viewport owns background, pages and original Backdrop tabs.
/// Flutter only transports model changes and business actions, never animation frames.
class ComposePrimaryControl extends StatefulWidget {
  const ComposePrimaryControl({super.key, required this.control});
  final Control control;
  @override
  State<ComposePrimaryControl> createState() => _ComposePrimaryControlState();
}

class _ComposePrimaryControlState extends State<ComposePrimaryControl>
    with WidgetsBindingObserver {
  MethodChannel? _channel;
  String? _pending;
  String? _last;
  bool _sending = false;
  bool _visible = false;
  bool _refreshHeld = false;
  bool _foreground = true;
  String get _model => widget.control.getString('model', '{}')!;

  @override
  void initState() {
    super.initState();
    final state = WidgetsBinding.instance.lifecycleState;
    _foreground = state == null || state == AppLifecycleState.resumed;
    WidgetsBinding.instance.addObserver(this);
  }

  void _refreshPreference() {
    final needed = _visible && _foreground;
    if (needed == _refreshHeld) return;
    _refreshHeld = needed;
    if (needed) {
      LiquidRefreshBudget.acquire();
    } else {
      LiquidRefreshBudget.release();
    }
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    _visible = TickerMode.valuesOf(context).enabled;
    _refreshPreference();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    _foreground = state == AppLifecycleState.resumed;
    _refreshPreference();
  }

  Future<void> _created(int id) async {
    if (!mounted) return;
    _channel = MethodChannel('jimi/compose_primary/$id');
    _channel!.setMethodCallHandler((call) async {
      if (!mounted || call.method != 'action' || call.arguments is! String)
        return;
      try {
        final event = jsonDecode(call.arguments as String);
        if (event is! Map || event['name'] is! String) return;
        final payload = event['payload'];
        final bounds = payload is Map ? payload['bounds'] : null;
        if (bounds is List &&
            bounds.length == 4 &&
            bounds.every((v) => v is num)) {
          final box = context.findRenderObject();
          if (box is RenderBox && box.hasSize) {
            final origin = box.localToGlobal(Offset.zero);
            payload['bounds'] = [
              bounds[0] + origin.dx,
              bounds[1] + origin.dy,
              bounds[2],
              bounds[3],
            ];
          }
        }
        widget.control.triggerEvent('action', {'payload': jsonEncode(event)});
      } on FormatException {
        /* Reject malformed native messages. */
      }
    });
    _pending = _model;
    await _flush();
  }

  Future<void> _flush() async {
    if (_sending || _channel == null) return;
    _sending = true;
    try {
      while (mounted && _pending != null) {
        final next = _pending!;
        _pending = null;
        if (next == _last) continue;
        await _channel!.invokeMethod('model', next);
        _last = next;
      }
    } on PlatformException catch (error) {
      if (mounted)
        widget.control.triggerEvent('action', {
          'payload': jsonEncode({
            'generation': (jsonDecode(_model) as Map)['generation'],
            'name': 'renderer_error',
            'payload': {'message': error.code},
          }),
        });
    } finally {
      _sending = false;
    }
  }

  @override
  void didUpdateWidget(ComposePrimaryControl oldWidget) {
    super.didUpdateWidget(oldWidget);
    _pending = _model;
    _flush();
  }

  @override
  Widget build(BuildContext context) {
    if (kIsWeb || defaultTargetPlatform != TargetPlatform.android) {
      throw StateError('ComposePrimary requires its Android capability gate');
    }
    final legacy = widget.control.buildWidget('legacy_content');
    return LayoutControl(
      control: widget.control,
      child: Stack(
        fit: StackFit.expand,
        children: [
          if (legacy != null)
            Offstage(
              offstage: true,
              child: TickerMode(enabled: false, child: legacy),
            ),
          AndroidView(
            viewType: 'jimi/compose_primary',
            layoutDirection: Directionality.of(context),
            creationParams: {'model': _model},
            creationParamsCodec: const StandardMessageCodec(),
            onPlatformViewCreated: _created,
          ),
        ],
      ),
    );
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    if (_refreshHeld) LiquidRefreshBudget.release();
    _channel?.setMethodCallHandler(null);
    _pending = null;
    super.dispose();
  }
}

Future<Map<String, dynamic>> originalComposeCapabilities() async {
  if (kIsWeb || defaultTargetPlatform != TargetPlatform.android)
    return const {};
  try {
    final caps = await const MethodChannel(
      'jimi/liquid_glass/performance',
    ).invokeMapMethod<String, dynamic>('composeCapabilities');
    return caps ?? const {};
  } on MissingPluginException {
    return const {};
  } on PlatformException {
    return const {};
  }
}
