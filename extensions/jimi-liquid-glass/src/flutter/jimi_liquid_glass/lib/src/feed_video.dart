import 'dart:async';

import 'package:flet/flet.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

const _channel = MethodChannel('jimi/feed_video');

Future<bool> feedVideoSupported() async {
  if (kIsWeb || defaultTargetPlatform != TargetPlatform.android) return false;
  try {
    return await const MethodChannel('jimi/liquid_glass/performance')
            .invokeMethod<bool>('feedVideoSupported')
            .timeout(const Duration(milliseconds: 500)) ==
        true;
  } catch (_) {
    return false;
  }
}

Future<bool> prefetchFeedVideos(String scope, List<String> urls) async {
  if (kIsWeb || defaultTargetPlatform != TargetPlatform.android) return false;
  try {
    return await _channel.invokeMethod<bool>('prefetch', {
          'cache_scope': scope,
          'urls': urls,
        }) ==
        true;
  } on PlatformException {
    return false;
  } on MissingPluginException {
    return false;
  }
}

/// A Flutter texture leaves vertical gestures to the enclosing feed pager.
/// Decoder state crosses the channel only on state changes, never per frame.
class FeedVideoControl extends StatefulWidget {
  const FeedVideoControl({super.key, required this.control});
  final Control control;

  @override
  State<FeedVideoControl> createState() => _FeedVideoControlState();
}

class _FeedVideoControlState extends State<FeedVideoControl>
    with WidgetsBindingObserver {
  static int _lastId = 0;
  static final _listeners = <int, void Function(Map<dynamic, dynamic>)>{};
  int? _id, _texture;
  String? _source, _requested, _requestedScope;
  String _error = '';
  String _loadingMessage = '正在加载视频…';
  Size _size = Size.zero;
  int _quarterTurns = 0;
  bool _rendered = false;
  bool _loading = true;
  bool _playing = true;
  bool _muted = true;
  bool _visible = true;
  bool _foreground = true;
  bool _watchRequested = false;
  bool _initialPlayConsumed = false;

  @override
  void initState() {
    super.initState();
    final lifecycle = WidgetsBinding.instance.lifecycleState;
    _foreground = lifecycle == null || lifecycle == AppLifecycleState.resumed;
    WidgetsBinding.instance.addObserver(this);
    // One shared handler can outlive a route. Mount generations own their
    // listeners, so a late decoder callback cannot change a different card.
    _channel.setMethodCallHandler((call) async {
      final arguments = call.arguments;
      if (call.method == 'state' && arguments is Map) {
        _listeners[arguments['id']]?.call(arguments);
      }
    });
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    _visible = TickerMode.valuesOf(context).enabled;
    _sync();
  }

  @override
  void didUpdateWidget(FeedVideoControl oldWidget) {
    super.didUpdateWidget(oldWidget);
    _sync();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    final foreground = state == AppLifecycleState.resumed;
    if (foreground != _foreground) {
      setState(() => _foreground = foreground);
      _sync();
    }
  }

  void _sync() {
    final url = widget.control.getString('url', '')!;
    final scope = widget.control.getString('cache_scope', '')!;
    if (!_visible ||
        !_foreground ||
        !widget.control.getBool('active', true)! ||
        url.isEmpty) {
      _requested = null;
      _requestedScope = null;
      _stop();
    } else if (url != _requested || scope != _requestedScope) {
      _requested = url;
      _requestedScope = scope;
      final explicitPlay = !_initialPlayConsumed && widget.control.getBool('user_initiated', false)!;
      _initialPlayConsumed = true;
      _start(url, userInitiated: explicitPlay);
    }
  }

  Future<void> _send(String method, int id, [bool? value]) async {
    try {
      await _channel.invokeMethod<void>(method, {'id': id, 'value': value});
    } on PlatformException {
      // An obsolete texture may have been removed with an earlier page.
    } on MissingPluginException {
      // The Flutter engine may already have detached.
    }
  }

  void _stop() {
    final id = _id;
    _id = _texture = null;
    _source = null;
    _watchRequested = false;
    if (id == null) return;
    _listeners.remove(id);
    unawaited(_send('release', id));
  }

  bool get _watchEnabled => widget.control.getBool('watch_enabled', false)!;

  void _start(String url, {required bool userInitiated}) {
    _stop();
    final id = ++_lastId;
    _source = url;
    _id = id;
    _loading = _playing = _muted = true;
    _rendered = false;
    _quarterTurns = 0;
    _error = '';
    _loadingMessage = '正在加载视频…';
    _size = Size.zero;
    _watchRequested = _watchEnabled && userInitiated;
    _listeners[id] = (event) {
      if (!mounted || _id != id) return;
      if (event['state'] == 'watched') {
        if (_watchRequested && _watchEnabled && _visible && _foreground && _playing) {
          _watchRequested = false;
          widget.control.triggerEvent('watch');
        }
        return;
      }
      setState(() {
        final state = event['state'];
        _loading = state == 'loading';
        if (_loading) {
          _loadingMessage = event['message'] as String? ?? '';
          if (_loadingMessage.isEmpty) _loadingMessage = '正在加载视频…';
        }
        if (state == 'error') {
          _error = event['message'] as String? ?? '视频暂时无法播放';
          _texture = null;
        }
        _rendered = event['rendered'] == true;
        _quarterTurns = event['quarterTurns'] as int? ?? 0;
        final width = event['width'];
        final height = event['height'];
        if (width is num && height is num && width > 0 && height > 0) {
          _size = Size(width.toDouble(), height.toDouble());
        }
      });
    };
    unawaited(_open(id, url));
  }

  Future<void> _open(int id, String url) async {
    try {
      final texture = await _channel
          .invokeMethod<int>('open', {
            'id': id,
            'url': url,
            'cache_scope': widget.control.getString('cache_scope', '')!,
            'watch_enabled': _watchEnabled,
            'user_initiated': _watchRequested,
          })
          .timeout(const Duration(seconds: 5));
      if (!mounted || _id != id) return;
      if (texture == null) throw StateError('No video texture');
      if (_error.isEmpty) setState(() => _texture = texture);
    } catch (_) {
      if (!mounted || _id != id) return;
      unawaited(_send('release', id));
      setState(() {
        _loading = false;
        _error = '暂时无法打开视频';
      });
    }
  }

  void _togglePlay() {
    final id = _id;
    if (id == null || _loading || _error.isNotEmpty) return;
    setState(() => _playing = !_playing);
    _watchRequested = _watchEnabled && _playing;
    unawaited(_send('playing', id, _playing));
  }

  void _toggleSound() {
    final id = _id;
    if (id == null || _error.isNotEmpty) return;
    setState(() => _muted = !_muted);
    unawaited(_send('muted', id, _muted));
  }

  Widget _poster() {
    final url = widget.control.getString('poster_url', '')!;
    final path = widget.control.getString('poster_path', '')!;
    final network = url.isEmpty
        ? const SizedBox.shrink()
        : Image.network(
            url,
            fit: BoxFit.contain,
            cacheWidth: 720,
            errorBuilder: (_, _, _) => const SizedBox.shrink(),
          );
    if (kIsWeb || path.isEmpty) return network;
    return Image.file(
      File(path),
      fit: BoxFit.contain,
      cacheWidth: 720,
      errorBuilder: (_, _, _) => network,
    );
  }

  @override
  Widget build(BuildContext context) {
    final texture = _texture;
    final showFrame = _rendered && texture != null && !_size.isEmpty;
    return LayoutControl(
      control: widget.control,
      child: ColoredBox(
        color: const Color(0xff202b3b),
        child: Stack(
          fit: StackFit.expand,
          children: [
            if (!showFrame) _poster(),
            if (texture != null && showFrame)
              FittedBox(
                fit: BoxFit.contain,
                child: SizedBox.fromSize(
                  size: _size,
                  child: RotatedBox(
                    quarterTurns: _quarterTurns,
                    child: Texture(textureId: texture),
                  ),
                ),
              ),
            if (_id != null && _error.isEmpty)
              GestureDetector(
                behavior: HitTestBehavior.opaque,
                onTap: _togglePlay,
              ),
            if (_id != null && _loading)
              IgnorePointer(
                child: Center(
                  child: Column(
                    mainAxisSize: MainAxisSize.min,
                    spacing: 12,
                    children: [
                      const CircularProgressIndicator(
                        color: Colors.white,
                        strokeWidth: 2,
                      ),
                      Text(
                        _loadingMessage,
                        style: const TextStyle(color: Colors.white),
                      ),
                    ],
                  ),
                ),
              ),
            if (_id != null && !_loading && !_playing && _error.isEmpty)
              const IgnorePointer(
                child: Center(
                  child: Icon(
                    Icons.play_arrow_rounded,
                    color: Colors.white,
                    size: 54,
                  ),
                ),
              ),
            if (_id != null && _error.isEmpty && !_loading)
              Positioned(
                top: MediaQuery.paddingOf(context).top + 58,
                right: 12,
                child: IconButton.filledTonal(
                  tooltip: _muted ? '打开声音' : '静音',
                  onPressed: _toggleSound,
                  icon: Icon(
                    _muted
                        ? Icons.volume_off_outlined
                        : Icons.volume_up_outlined,
                  ),
                ),
              ),
            if (_id != null && _error.isNotEmpty)
              Center(
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  spacing: 12,
                  children: [
                    Text(_error, style: const TextStyle(color: Colors.white)),
                    FilledButton.tonalIcon(
                      icon: const Icon(Icons.refresh_rounded),
                      label: const Text('重试'),
                      onPressed: () {
                        final fallback = widget.control.getString('fallback_url', '')!;
                        final url = fallback.isNotEmpty ? fallback : _source;
                        if (url != null) setState(() => _start(url, userInitiated: true));
                      },
                    ),
                  ],
                ),
              ),
          ],
        ),
      ),
    );
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _stop();
    super.dispose();
  }
}
