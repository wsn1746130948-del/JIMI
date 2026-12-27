// 维护说明（职责与约束）
// Flet 控件到内嵌 Android 浏览器视图的适配，传入查询、配色并接收导航事件。
// 同一控件更新不代表新搜索；只在 URL 或明确操作变化时触发相应加载。

import 'dart:async';
import 'dart:convert';
import 'package:flet/flet.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/gestures.dart';
import 'package:flutter/services.dart';
import 'package:flutter/widgets.dart';

/// Independent of Compose, shaders and display refresh hints (Android API 24+).
Future<bool> embeddedBrowserSupported() async {
  if (kIsWeb || defaultTargetPlatform != TargetPlatform.android) return false;
  try {
    return await const MethodChannel('jimi/liquid_glass/performance')
            .invokeMethod<bool>('embeddedBrowserSupported')
            .timeout(const Duration(milliseconds: 500)) ==
        true;
  } on MissingPluginException {
    return false;
  } on PlatformException {
    return false;
  } on TimeoutException {
    return false;
  }
}

class EmbeddedBrowserControl extends StatefulWidget {
  const EmbeddedBrowserControl({super.key, required this.control});
  final Control control;
  @override
  State<EmbeddedBrowserControl> createState() => _EmbeddedBrowserControlState();
}

class _EmbeddedBrowserControlState extends State<EmbeddedBrowserControl>
    with WidgetsBindingObserver {
  MethodChannel? _channel;
  Map<String, dynamic>? _last;
  Map<String, dynamic>? _pending;
  bool _sending = false;
  bool _foreground = true;
  bool _visible = true;
  final _ready = Completer<void>();

  Map<String, dynamic> get _configuration => {
    'url': widget.control.getString('url', '')!,
    'dark': widget.control.getBool('dark', false)!,
    'bgcolor': widget.control.getString('bgcolor', '#FFFFFF')!,
    'active': _foreground && _visible,
  };

  @override
  void initState() {
    super.initState();
    final lifecycle = WidgetsBinding.instance.lifecycleState;
    _foreground = lifecycle == null || lifecycle == AppLifecycleState.resumed;
    WidgetsBinding.instance.addObserver(this);
    widget.control.addInvokeMethodListener(_invoke);
  }

  Future<dynamic> _invoke(String method, dynamic arguments) async {
    if (!const {
      'go_back',
      'reload',
      'stop',
      'navigate',
      'show_toolbar',
    }.contains(method)) {
      throw StateError('Unknown embedded browser method: $method');
    }
    await _ready.future.timeout(const Duration(seconds: 5));
    if (!mounted || _channel == null) throw StateError('Browser is closed');
    if (method == 'navigate' &&
        (arguments is! Map || arguments['url'] is! String)) {
      throw ArgumentError('navigate requires a URL string');
    }
    return _channel!
        .invokeMethod(method, arguments)
        .timeout(const Duration(seconds: 5));
  }

  void _queue() {
    _pending = _configuration;
    _flush();
  }

  void _failed() {
    if (!mounted) return;
    widget.control.triggerEvent('state', {
      'payload': jsonEncode({
        'url': '',
        'title': '',
        'progress': 1.0,
        'can_go_back': false,
        'error': '浏览组件暂不可用，请关闭后重试',
      }),
    });
  }

  Future<void> _flush() async {
    // 串行发送最新配置，快速连续更新可合并；相同 URL/可见性不重复 configure，更不会每帧刷新网页。
    if (_sending || _channel == null) return;
    _sending = true;
    try {
      while (mounted && _pending != null) {
        final next = _pending!;
        _pending = null;
        if (mapEquals(_last, next)) continue;
        await _channel!
            .invokeMethod('configure', next)
            .timeout(const Duration(seconds: 4));
        if (!mounted) break;
        _last = next;
      }
    } on PlatformException {
      _failed();
    } on MissingPluginException {
      _failed();
    } on TimeoutException {
      _failed();
    } finally {
      _sending = false;
    }
  }

  Future<void> _created(int id) async {
    // 通道绑定具体 platform-view ID；事件先校验结构再发给 Flet，网页文本不能注入控件协议。
    if (!mounted) return;
    _channel?.setMethodCallHandler(null);
    _last = null;
    _channel = MethodChannel('jimi/embedded_browser/$id');
    _channel!.setMethodCallHandler((call) async {
      if (!mounted || call.method != 'state' || call.arguments is! String)
        return;
      try {
        final data = jsonDecode(call.arguments as String);
        if (data is! Map ||
            data['url'] is! String ||
            data['title'] is! String ||
            data['progress'] is! num ||
            data['can_go_back'] is! bool ||
            data['error'] is! String ||
            (data.containsKey('toolbar_hidden') &&
                data['toolbar_hidden'] is! bool))
          return;
        widget.control.triggerEvent('state', {'payload': call.arguments});
      } on FormatException {
        // Never turn arbitrary website content into Flutter control messages.
      }
    });
    _pending = _configuration;
    await _flush();
    if (!_ready.isCompleted) _ready.complete();
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    // TickerMode 与应用前后台共同决定 active，保留的隐藏页面也必须暂停 WebView 活动。
    _visible = TickerMode.valuesOf(context).enabled;
    _queue();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    _foreground = state == AppLifecycleState.resumed;
    _queue();
  }

  @override
  void didUpdateWidget(EmbeddedBrowserControl oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (!identical(oldWidget.control, widget.control)) {
      oldWidget.control.removeInvokeMethodListener(_invoke);
      widget.control.addInvokeMethodListener(_invoke);
    }
    _queue();
  }

  @override
  Widget build(BuildContext context) {
    if (kIsWeb || defaultTargetPlatform != TargetPlatform.android) {
      return LayoutControl(
        control: widget.control,
        child: const SizedBox.shrink(),
      );
    }
    return LayoutControl(
      control: widget.control,
      child: AndroidView(
        viewType: 'jimi/embedded_browser',
        layoutDirection: Directionality.of(context),
        creationParams: {
          'bgcolor': _configuration['bgcolor'],
          'feedVideo': widget.control.getBool('feed_gestures', false)!,
        },
        creationParamsCodec: const StandardMessageCodec(),
        // Feed videos share the gesture arena with the vertical post pager.
        // Normal browser pages retain native scrolling, selection and zoom.
        gestureRecognizers: widget.control.getBool('feed_gestures', false)!
            ? {Factory<OneSequenceGestureRecognizer>(TapGestureRecognizer.new)}
            : {Factory<OneSequenceGestureRecognizer>(EagerGestureRecognizer.new)},
        onPlatformViewCreated: _created,
      ),
    );
  }

  @override
  void dispose() {
    // 拆除 Flutter 侧监听并唤醒未完成等待者；真正 WebView 的停止/销毁由 Android PlatformView 所有。
    WidgetsBinding.instance.removeObserver(this);
    widget.control.removeInvokeMethodListener(_invoke);
    _channel?.setMethodCallHandler(null);
    _channel = null;
    _pending = null;
    if (!_ready.isCompleted) _ready.complete();
    super.dispose();
  }
}
