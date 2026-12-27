// 维护说明（职责与约束）
// 将 Flet 主页面模型投影给 Android Compose 宿主，并将原生点击映射回控件事件。
// 此层是协议适配而非第二套业务数据源；保持 ID、事件名称和 Python 侧数据字段一致。

import 'dart:async';
import 'dart:convert';
import 'dart:ui' as ui;
import 'package:flet/flet.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/gestures.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:flutter/widgets.dart';
import 'liquid_refresh_budget.dart';
import 'keyboard_fixed_viewport.dart';
import 'chat_avatar_flight.dart';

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
  String? _last;
  String? _lastShell;
  MethodChannel? _sendingChannel;
  bool _visible = false;
  bool _refreshHeld = false;
  bool _foreground = true;
  ui.Image? _avatar;
  Rect? _avatarRect;
  String _avatarId = '';
  int _avatarSerial = 0;
  bool _stagingTap = false;
  bool _avatarCovered = false;
  Timer? _unclaimedAvatar;
  String get _model => widget.control.getString('model', '{}')!;

  @override
  void initState() {
    super.initState();
    final state = WidgetsBinding.instance.lifecycleState;
    _foreground = state == null || state == AppLifecycleState.resumed;
    WidgetsBinding.instance.addObserver(this);
  }

  // 可见且前台才持有高刷新率租约；用布尔门禁保证 acquire/release 成对。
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
    if (_avatar != null) {
      if (!_visible) {
        _avatarCovered = true;
        _unclaimedAvatar?.cancel();
      } else if (_avatarCovered) {
        _avatarCovered = false;
        final serial = _avatarSerial;
        WidgetsBinding.instance.addPostFrameCallback(
          (_) => _releaseAvatar(serial),
        );
      }
    }
    _refreshPreference();
  }

  static Rect? _localRect(dynamic values) {
    if (values is! List ||
        values.length != 4 ||
        !values.every((v) => v is num && v.isFinite))
      return null;
    final rect = Rect.fromLTWH(
      (values[0] as num).toDouble(),
      (values[1] as num).toDouble(),
      (values[2] as num).toDouble(),
      (values[3] as num).toDouble(),
    );
    return rect.isEmpty ? null : rect;
  }

  // 头像图像由此 State 独占，延后一帧释放，避免本帧仍在引用已销毁 GPU 图像。
  void _dropImage() {
    final old = _avatar;
    _avatar = null;
    _avatarId = '';
    _avatarRect = null;
    _avatarCovered = false;
    _unclaimedAvatar?.cancel();
    if (old != null)
      WidgetsBinding.instance.addPostFrameCallback((_) => old.dispose());
  }

  // 先请求原生头像恢复再移除 Flutter 替身；序号淘汰旧释放请求，超时仍清本地资源。
  Future<void> _releaseAvatar(int serial) async {
    if (!mounted || serial != _avatarSerial || _avatar == null) return;
    try {
      await _channel
          ?.invokeMethod<void>('avatarMask', '')
          .timeout(const Duration(milliseconds: 140));
    } on PlatformException {
      // The platform view may already have been replaced.
    } on MissingPluginException {
      // An activity teardown can remove the per-view channel.
    } on TimeoutException {
      // The activity can be paused before committing the reveal.
    } finally {
      if (mounted && serial == _avatarSerial) setState(_dropImage);
    }
  }

  // 校验原生像素长度与尺寸上限，解码超时后迟到图像立即释放；仅可见视图接受接棒。
  Future<bool> _stageAvatar(Map capture, String id) async {
    final bytes = capture['rgba'], w = capture['width'], h = capture['height'];
    final rect = _localRect(capture['bounds']);
    if (id.isEmpty ||
        rect == null ||
        bytes is! Uint8List ||
        w is! int ||
        h is! int ||
        w < 1 ||
        h < 1 ||
        w > 512 ||
        h > 512 ||
        bytes.length != w * h * 4 ||
        _avatar != null ||
        !_visible)
      return false;
    final serial = ++_avatarSerial;
    final ready = Completer<ui.Image?>();
    final timeout = Timer(
      const Duration(milliseconds: 80),
      () => ready.complete(null),
    );
    ui.decodeImageFromPixels(bytes, w, h, ui.PixelFormat.rgba8888, (image) {
      timeout.cancel();
      if (ready.isCompleted) {
        image.dispose();
      } else {
        ready.complete(image);
      }
    });
    final image = await ready.future;
    if (image == null) return false;
    if (!mounted || serial != _avatarSerial || !_visible) {
      image.dispose();
      return false;
    }
    setState(() {
      _avatar = image;
      _avatarId = id;
      _avatarRect = rect;
    });
    // The surrogate must already have painted before the Android portrait
    // yields and before the Python route can capture its underlay.
    // 替身先完成一帧绘制，再隐藏原生源头像；期间离页则撤销接棒，避免双重头像或空白。
    await WidgetsBinding.instance.endOfFrame;
    if (!mounted || serial != _avatarSerial) return false;
    if (!_visible) {
      await _releaseAvatar(serial);
      return false;
    }
    final current = _localRect(
      await _channel
          ?.invokeMethod('avatarMask', id)
          .timeout(const Duration(milliseconds: 100), onTimeout: () => null),
    );
    if (!mounted || serial != _avatarSerial) return false;
    if (current == null || current != rect) {
      await _releaseAvatar(serial);
      return false;
    }
    _unclaimedAvatar = Timer(const Duration(seconds: 1), () {
      if (_visible && !_avatarCovered) _releaseAvatar(serial);
    });
    return true;
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    _foreground = state == AppLifecycleState.resumed;
    _refreshPreference();
  }

  // 平台视图替换时解绑旧通道；所有迟到事件同时核对 mounted、通道身份与业务 generation。
  Future<void> attachPlatformView(int id) async {
    if (!mounted) return;
    final viewGeneration = (jsonDecode(_model) as Map)['generation'];
    _channel?.setMethodCallHandler(null);
    final channel = _channel = MethodChannel('jimi/compose_primary/$id');
    _last = _lastShell = null;
    channel.setMethodCallHandler((call) async {
      if (!mounted || !identical(channel, _channel)) return;
      if (call.method == 'avatarPosition') {
        final update = call.arguments;
        if (update is Map && update['id'] == _avatarId) {
          setState(() => _avatarRect = _localRect(update['bounds']));
        }
        return;
      }
      final capture = call.method == 'chatAvatar' && call.arguments is Map
          ? call.arguments as Map
          : null;
      final json = capture == null ? call.arguments : capture['event'];
      if ((capture == null && call.method != 'action') || json is! String)
        return;
      try {
        final event = jsonDecode(json);
        if (event is! Map || event['name'] is! String) return;
        final payload = event['payload'];
        if (payload is Map && event['name'] == 'chat') {
          if (_stagingTap) return;
          final id = payload.remove('flight_id');
          if (capture != null &&
              id is String &&
              viewGeneration != null &&
              event['generation'] == viewGeneration) {
            _stagingTap = true;
            try {
              if (await _stageAvatar(capture, id)) payload['flight_id'] = id;
            } on PlatformException {
              await _releaseAvatar(_avatarSerial);
            } on MissingPluginException {
              await _releaseAvatar(_avatarSerial);
            } finally {
              _stagingTap = false;
            }
          }
          if (!mounted || !identical(channel, _channel)) return;
        }
        // 原生 bounds 相对平台视图；回传 Python 前转换为 Flutter 全局逻辑坐标供转场锚点使用。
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
    await _flush();
  }

  // 每个通道最多一个发送循环，等待期间合并到最新模型；完整内容先于轻量 shell 增量发送。
  Future<void> _flush() async {
    final channel = _channel;
    if (channel == null || identical(_sendingChannel, channel)) return;
    _sendingChannel = channel;
    try {
      while (mounted && identical(channel, _channel)) {
        final next = _model;
        if (_last != next) {
          await channel.invokeMethod('model', next);
          if (!identical(channel, _channel)) return;
          _last = next;
          _lastShell = null;
          continue;
        }
        final shell = widget.control.getString('shell_model', '')!;
        if (shell.isEmpty || shell == _lastShell) break;
        await channel.invokeMethod('shell', shell);
        if (!identical(channel, _channel)) return;
        _lastShell = shell;
      }
    } on PlatformException catch (error) {
      if (mounted && identical(channel, _channel))
        widget.control.triggerEvent('action', {
          'payload': jsonEncode({
            'generation': (jsonDecode(_model) as Map)['generation'],
            'name': 'renderer_error',
            'payload': {'message': error.code},
          }),
        });
    } finally {
      if (identical(_sendingChannel, channel)) _sendingChannel = null;
    }
  }

  @override
  void didUpdateWidget(ComposePrimaryControl oldWidget) {
    super.didUpdateWidget(oldWidget);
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
      child: KeyboardFixedViewport(
        child: Stack(
          fit: StackFit.expand,
          children: [
            if (legacy != null) RetainedPrimaryProjection(child: legacy),
            PlatformViewLink(
              viewType: 'jimi/compose_primary',
              surfaceFactory: (context, controller) => AndroidViewSurface(
                controller: controller as AndroidViewController,
                hitTestBehavior: PlatformViewHitTestBehavior.opaque,
                gestureRecognizers:
                    const <Factory<OneSequenceGestureRecognizer>>{},
              ),
              onCreatePlatformView: (params) {
                // This is a complete native scene, including its moving pages
                // and glass sampling. AndroidView's default TLHC route renders
                // that scene into a texture which Flutter must composite again.
                // Keep it in the Android hierarchy instead, so a Compose frame
                // does not wait for a second texture producer/consumer cycle.
                // Flutter's platform-view layers still put dialogs/detail routes
                // above it, and this capability is already gated to Android 13+.
                final controller =
                    PlatformViewsService.initExpensiveAndroidView(
                      id: params.id,
                      viewType: 'jimi/compose_primary',
                      layoutDirection: Directionality.of(context),
                      creationParams: {'model': _model},
                      creationParamsCodec: const StandardMessageCodec(),
                      onFocus: () => params.onFocusChanged(true),
                    );
                controller.addOnPlatformViewCreatedListener(
                  params.onPlatformViewCreated,
                );
                controller.addOnPlatformViewCreatedListener(attachPlatformView);
                controller.create();
                return controller;
              },
            ),
            if (_avatar != null && _avatarRect != null)
              Positioned.fromRect(
                rect: _avatarRect!,
                child: IgnorePointer(
                  child: ChatAvatarAnchor(
                    flightId: _avatarId,
                    destination: false,
                    child: ClipOval(
                      child: RawImage(image: _avatar, fit: BoxFit.fill),
                    ),
                  ),
                ),
              ),
          ],
        ),
      ),
    );
  }

  @override
  void dispose() {
    // 先使在途解码/隐藏回调失效，再释放图像、生命周期监听和刷新租约。
    ++_avatarSerial;
    _dropImage();
    WidgetsBinding.instance.removeObserver(this);
    if (_refreshHeld) LiquidRefreshBudget.release();
    _channel?.setMethodCallHandler(null);
    super.dispose();
  }
}

/// Keep the Flet control tree mounted for business updates, not for rendering.
/// Offstage alone still lays out all three legacy pages on every IME frame.
/// The native scene and this hidden projection retain the same unobscured size.
/// Neither rerenders its wallpaper/whole page just to move above the keyboard.
class RetainedPrimaryProjection extends StatefulWidget {
  const RetainedPrimaryProjection({super.key, required this.child});
  final Widget child;

  @override
  State<RetainedPrimaryProjection> createState() =>
      _RetainedPrimaryProjectionState();
}

// 保留旧 Flet 控件树接收业务更新，但停 ticker 并锁定键盘出现前尺寸，避免隐藏页跟随 IME 帧重排。
class _RetainedPrimaryProjectionState extends State<RetainedPrimaryProjection> {
  Size? _unobscured;

  @override
  Widget build(BuildContext context) {
    final media = MediaQuery.maybeOf(context);
    final keyboard = media?.viewInsets.bottom ?? 0;
    return LayoutBuilder(
      builder: (context, constraints) {
        final size = constraints.biggest;
        if (size.isFinite &&
            (_unobscured == null ||
                keyboard == 0 ||
                _unobscured!.width != size.width)) {
          _unobscured = size;
        }
        final retained = _unobscured;
        Widget child = TickerMode(enabled: false, child: widget.child);
        if (media != null) {
          child = MediaQuery(
            data: media.copyWith(
              viewInsets: EdgeInsets.zero,
              padding: media.viewPadding,
            ),
            child: child,
          );
        }
        return Offstage(
          offstage: true,
          child: retained == null
              ? child
              : OverflowBox(
                  alignment: Alignment.topLeft,
                  minWidth: retained.width,
                  maxWidth: retained.width,
                  minHeight: retained.height,
                  maxHeight: retained.height,
                  child: child,
                ),
        );
      },
    );
  }
}

// 能力查询失败返回空集合，由上层选择兼容 UI，不在此强行创建不支持的 Android 场景。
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
