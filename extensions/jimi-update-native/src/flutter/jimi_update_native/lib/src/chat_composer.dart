// 维护说明（职责与约束）
// 聊天输入栏原生交互状态机：左侧附件菜单，右侧点按转文字／长按录音／有文本时发送。
// 原有 Flet 输入控件继续持有文本与焦点；只有最终业务事件跨 Python 边界，音频帧与动画留在原生层。
// 首次说明、模型准备、录音、转写和取消以 generation 隔离；切会话或后台化后旧结果不得覆盖新草稿。

import 'dart:async';
import 'dart:convert';
import 'dart:math' as math;

import 'package:flet/flet.dart';
import 'package:flutter/material.dart';
import 'package:flutter/scheduler.dart';
import 'package:flutter/services.dart';

import 'voice_engine.dart';

/// The existing Flet field remains mounted, including its selection, focus and
/// Python handlers. Only the surrounding interaction runs on Flutter's clock.
class ChatComposerControl extends StatelessWidget {
  const ChatComposerControl({super.key, required this.control});
  final Control control;

  @override
  Widget build(BuildContext context) => LayoutControl(
    control: control,
    child: ChatComposer(
      input: control.buildWidget('input') ?? const SizedBox.shrink(),
      mention: control.buildWidget('mention'),
      textValue: control.getString('text_value', '')!,
      sessionKey: control.getString('session_key', '')!,
      active: control.getBool('active', true)! && !control.disabled,
      voiceIntroSeen: control.getBool('voice_intro_seen', false)!,
      allowImages: control.getBool('allow_images', true)!,
      allowAudio: control.getBool('allow_audio', true)!,
      allowVideo: control.getBool('allow_video', true)!,
      allowFiles: control.getBool('allow_files', true)!,
      allowDictation: control.getBool('allow_dictation', true)!,
      mode: control.getString('mode', 'chat')!,
      hasAttachments: control.getBool('has_attachments', false)!,
      accent: control.getColor('accent', context) ?? const Color(0xff2563eb),
      onAccent: control.getColor('on_accent', context) ?? Colors.white,
      textColor:
          control.getColor('text_color', context) ?? const Color(0xff172033),
      subtext: control.getColor('subtext', context) ?? const Color(0xff738095),
      surfaceColor: control.getColor('surface_color', context) ?? Colors.white,
      dark: control.getBool('dark', false)!,
      onAction: (payload) =>
          control.triggerEvent('action', {'payload': jsonEncode(payload)}),
    ),
  );
}

enum _VoiceMode { idle, preparing, dictation, holding, finishing }

enum _ReleaseAction { voice, cancel, text }

class ChatComposer extends StatefulWidget {
  const ChatComposer({
    super.key,
    required this.input,
    required this.sessionKey,
    required this.onAction,
    this.mention,
    this.textValue = '',
    this.active = true,
    this.voiceIntroSeen = false,
    this.allowImages = true,
    this.allowAudio = true,
    this.allowVideo = true,
    this.allowFiles = true,
    this.allowDictation = true,
    this.mode = 'chat',
    this.hasAttachments = false,
    this.accent = const Color(0xff2563eb),
    this.onAccent = Colors.white,
    this.textColor = const Color(0xff172033),
    this.subtext = const Color(0xff738095),
    this.surfaceColor = Colors.white,
    this.dark = false,
    this.voiceEngine,
  });
  final Widget input;
  final Widget? mention;
  final String textValue, sessionKey;
  final String mode;
  final bool hasAttachments;
  final bool active, allowImages, dark, voiceIntroSeen;
  final bool allowAudio, allowVideo, allowFiles, allowDictation;
  final Color accent, onAccent, textColor, subtext, surfaceColor;
  final ValueChanged<Map<String, dynamic>> onAction;
  final VoiceEngine? voiceEngine;

  @override
  State<ChatComposer> createState() => _ChatComposerState();
}

class _ChatComposerState extends State<ChatComposer>
    with TickerProviderStateMixin, WidgetsBindingObserver {
  final _fieldKey = GlobalKey();
  final _plusLink = LayerLink();
  late final VoiceEngine _engine;
  late final AnimationController _menuAnimation;
  late final AnimationController _waveAnimation;
  StreamSubscription<VoiceEvent>? _events;
  TextEditingController? _fieldController;
  ValueChanged<String>? _fieldOnChanged;
  TextEditingValue? _lastFieldValue;
  OverlayEntry? _menu, _recording;
  Timer? _holdTimer, _clock;
  _VoiceMode _mode = _VoiceMode.idle;
  _ReleaseAction _release = _ReleaseAction.voice;
  Offset? _pointerOrigin;
  Offset? _pointerPosition;
  int? _pointerId;
  int _generation = 0, _seconds = 0;
  bool _holdTriggered = false, _menuOpen = false;
  bool _writingRecognition = false;
  bool _holdKeyboard = false;
  int? _dictationPointer;
  bool _preparingDictation = false;
  late bool _voiceIntroSeen;
  double _level = 0, _progress = 0;
  String _text = '', _partial = '';
  String _dictationBase = '';
  DialogRoute<bool>? _downloadDialog;
  DialogRoute<bool>? _voiceIntroDialog;

  bool get _listening =>
      _mode == _VoiceMode.dictation || _mode == _VoiceMode.holding;
  bool get _busy =>
      _mode == _VoiceMode.preparing || _mode == _VoiceMode.finishing;
  bool get _hasText => _text.trim().isNotEmpty;
  bool get _search => widget.mode == 'search';
  bool get _oxygen => widget.mode == 'oxygen';
  bool get _ai => widget.mode == 'ai' || _oxygen;
  bool get _canRecordVoice => widget.mode == 'chat' && widget.allowAudio;
  bool get _canAttach => !_search && (widget.allowImages || widget.allowFiles ||
      (!_ai && (widget.allowAudio || widget.allowVideo)));
  bool get _canSend => !_search && (_hasText || widget.hasAttachments);

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _text = widget.textValue;
    _voiceIntroSeen = widget.voiceIntroSeen;
    _engine = widget.voiceEngine ?? LocalVoiceEngine();
    _events = _engine.events.listen(_onVoiceEvent);
    _menuAnimation =
        AnimationController(
            vsync: this,
            duration: const Duration(milliseconds: 220),
          )
          ..addListener(() => _menu?.markNeedsBuild())
          ..addStatusListener((status) {
            if (status == AnimationStatus.dismissed) _removeMenu();
          });
    _waveAnimation = AnimationController(
      vsync: this,
      duration: const Duration(milliseconds: 760),
    )..addListener(() => _recording?.markNeedsBuild());
    _scheduleFieldDiscovery();
  }

  // EditableText exposes its controller even when Flet's TextField state is
  // private. Listening here avoids a Python round trip for each icon change.
  // 审阅说明：挂接已有 EditableText 控制器而不替换输入框；更换控制器前解除旧监听，保留选区与焦点。
  void _scheduleFieldDiscovery() {
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted) return;
      EditableText? editable;
      void visit(Element element) {
        if (element.widget is EditableText) {
          editable = element.widget as EditableText;
        } else if (editable == null) {
          element.visitChildren(visit);
        }
      }

      _fieldKey.currentContext?.visitChildElements(visit);
      final found = editable?.controller;
      _fieldOnChanged = editable?.onChanged;
      if (found == _fieldController) return;
      _fieldController?.removeListener(_onTextChanged);
      _fieldController = found;
      _lastFieldValue = found?.value;
      found?.addListener(_onTextChanged);
      _onTextChanged();
    });
  }

  void _onTextChanged() {
    if (SchedulerBinding.instance.schedulerPhase ==
        SchedulerPhase.persistentCallbacks) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted) _onTextChanged();
      });
      return;
    }
    final value = _fieldController?.text ?? widget.textValue;
    final editing = _fieldController?.value;
    final edited = editing != _lastFieldValue;
    _lastFieldValue = editing;
    if (mounted && edited && !_writingRecognition &&
        (_mode == _VoiceMode.dictation || _mode == _VoiceMode.finishing ||
            (_mode == _VoiceMode.preparing && _preparingDictation))) {
      // A moved caret, selected range or IME composing change also hands the
      // draft back to the user, even when the visible text has not changed.
      _abort();
      // The field's normal change/selection events already synchronize this
      // edit. An extra text action would echo an older snapshot over it.
    }
    if (mounted && value != _text) {
      setState(() => _text = value);
    }
  }

  // 审阅说明：写入识别文本时暂时标记内部写入，避免文本监听把自身结果误判为用户手动修正。
  void _writeRecognition(String value, {bool partial = false}) {
    _writingRecognition = true;
    try {
      if (_fieldController?.text != value) {
        _fieldController?.value = TextEditingValue(
          text: value,
          selection: TextSelection.collapsed(offset: value.length),
        );
        // Programmatic controller writes bypass TextField.onChanged. Notify
        // the existing Flet field so its cached text cannot reset the IME on
        // the next rebuild or a delayed Python echo.
        _fieldOnChanged?.call(value);
      }
      _lastFieldValue = _fieldController?.value;
      setState(() => _text = value);
    } finally {
      _writingRecognition = false;
    }
    // 识别中间结果会不断修正。只在最终结果上发出额外的 text 动作，client_applied
    // 告诉 Python 同一份文字是否已走过输入框的同步链，防止迟到的回写移动光标。
    if (!partial) {
      _emit('text', {'text': value, 'client_applied': _fieldOnChanged != null});
    }
  }

  @override
  void didUpdateWidget(ChatComposer oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.sessionKey != widget.sessionKey ||
        !widget.allowDictation || !widget.active) {
      _dictationPointer = null;
      _holdKeyboard = false;
    }
    // A stale Python patch must not undo a local acknowledgement while its
    // persistence event is still travelling back to the controller.
    _voiceIntroSeen = _voiceIntroSeen || widget.voiceIntroSeen;
    if (oldWidget.sessionKey != widget.sessionKey ||
        (!widget.active && oldWidget.active) ||
        (oldWidget.allowDictation && !widget.allowDictation && _preparingDictation) ||
        (oldWidget.allowAudio && !widget.allowAudio &&
            (_mode == _VoiceMode.holding || (_busy && !_preparingDictation)))) {
      _abort();
    }
    if (!_canAttach && _menuOpen) _closeMenu(immediate: true);
    if (_fieldController == null) _text = widget.textValue;
    _scheduleFieldDiscovery();
    _menu?.markNeedsBuild();
  }

  @override
  // 审阅说明：离开前台即撤销录音交互和旧代次，返回前台不会自动恢复一次未完成录音。
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state != AppLifecycleState.resumed) _abort();
  }

  bool _valid(int generation) =>
      mounted && widget.active && generation == _generation;

  // session_key 标识本次输入器挂载。切换房间或重建输入框后，Python 的 ChatComposer
  // 和 SearchAIComposer 会用它拒绝旧动作。新增事件也应通过这个出口携带同一标识。
  void _emit(String action, [Map<String, dynamic> data = const {}]) {
    if (!mounted || !widget.active) return;
    widget.onAction({
      'action': action,
      'session_key': widget.sessionKey,
      ...data,
    });
  }

  void _onVoiceEvent(VoiceEvent event) {
    if (!mounted || !widget.active) return;
    switch (event.kind) {
      case VoiceEventKind.progress:
        if (_mode == _VoiceMode.preparing)
          setState(() => _progress = event.progress);
      case VoiceEventKind.partial:
      case VoiceEventKind.finalText:
        // 每条 partial 都基于开始识别时的原始草稿替换当前片段。直接追加到输入框现有内容，
        // 会把连续识别结果“你”“你好”拼成“你你好”。
        if (_listening) {
          setState(() => _partial = event.text);
          if (_mode == _VoiceMode.dictation && event.text.trim().isNotEmpty) {
            _writeRecognition(
              _dictationBase.isEmpty
                  ? event.text
                  : '$_dictationBase ${event.text}',
              partial: true,
            );
          }
        }
      case VoiceEventKind.level:
        if (_listening) {
          setState(() => _level = event.level.clamp(0, 1));
          _recording?.markNeedsBuild();
        }
      case VoiceEventKind.limit:
        if (_listening) unawaited(_finish());
      case VoiceEventKind.error:
        if (_listening || _busy) {
          _emit('error', {'message': event.text});
          _abort();
        }
    }
  }

  void _removeMenu() {
    _menu?.remove();
    _menu?.dispose();
    _menu = null;
  }

  void _closeMenu({bool immediate = false}) {
    _menuOpen = false;
    if (immediate) {
      _removeMenu();
      _menuAnimation.value = 0;
    } else {
      _menuAnimation.reverse();
    }
  }

  void _toggleMenu() {
    if (!widget.active || _listening || _busy || _voiceIntroDialog != null)
      return;
    if (_menuOpen) {
      _closeMenu();
      return;
    }
    FocusScope.of(context).unfocus();
    _menuOpen = true;
    _menu ??= OverlayEntry(builder: _buildMenu);
    if (!_menu!.mounted) Overlay.of(context).insert(_menu!);
    _menuAnimation.forward();
  }

  Widget _buildMenu(BuildContext context) {
    final value = Curves.easeOutCubic.transform(_menuAnimation.value);
    final items = <(String, String, IconData)>[
      if (widget.allowImages)
        ('image', _ai ? '照片' : '图片', Icons.image_outlined),
      if (widget.allowFiles)
        ('file', _ai ? '文档' : '文件', Icons.insert_drive_file_outlined),
      if (!_ai && widget.allowAudio) ('audio', '音频', Icons.audio_file_outlined),
      if (!_ai && widget.allowVideo) ('video', '视频', Icons.videocam_outlined),
    ];
    return Stack(
      children: [
        Positioned.fill(
          child: GestureDetector(
            behavior: HitTestBehavior.opaque,
            onTap: _closeMenu,
            child: const ColoredBox(color: Colors.transparent),
          ),
        ),
        CompositedTransformFollower(
          link: _plusLink,
          showWhenUnlinked: false,
          targetAnchor: Alignment.topLeft,
          followerAnchor: Alignment.bottomLeft,
          offset: Offset(0, -12 + 12 * (1 - value)),
          child: Opacity(
            opacity: value,
            child: Transform.scale(
              scale: .85 + .15 * value,
              alignment: Alignment.bottomLeft,
              child: Material(
                color: widget.surfaceColor,
                elevation: 12,
                shadowColor: Colors.black.withValues(alpha: .18),
                borderRadius: BorderRadius.circular(24),
                clipBehavior: Clip.antiAlias,
                child: SizedBox(
                  width: 232,
                  child: Padding(
                    padding: const EdgeInsets.all(10),
                    child: Wrap(
                      spacing: 8,
                      runSpacing: 8,
                      children: [
                        for (final item in items)
                          SizedBox(
                            width: 102,
                            height: 80,
                            child: InkWell(
                              key: ValueKey('attachment-${item.$1}'),
                              borderRadius: BorderRadius.circular(16),
                              onTap: () {
                                _closeMenu();
                                _emit(item.$1);
                              },
                              child: Column(
                                mainAxisAlignment: MainAxisAlignment.center,
                                children: [
                                  Icon(item.$3, color: widget.accent, size: 26),
                                  const SizedBox(height: 7),
                                  Text(
                                    item.$2,
                                    style: TextStyle(
                                      color: widget.textColor,
                                      fontSize: 13,
                                    ),
                                  ),
                                  if (_ai)
                                    Container(
                                      margin: const EdgeInsets.only(top: 3),
                                      padding: const EdgeInsets.symmetric(
                                        horizontal: 5,
                                        vertical: 1,
                                      ),
                                      decoration: BoxDecoration(
                                        color: const Color(0xffd9dadf),
                                        borderRadius: BorderRadius.circular(5),
                                      ),
                                      child: const Text(
                                        'Plus',
                                        style: TextStyle(
                                          color: Color(0xff202124),
                                          fontSize: 10,
                                          fontWeight: FontWeight.w700,
                                        ),
                                      ),
                                    ),
                                ],
                              ),
                            ),
                          ),
                      ],
                    ),
                  ),
                ),
              ),
            ),
          ),
        ),
      ],
    );
  }

  // 审阅说明：首次说明消耗本次手势；确认说明不隐式继续下载模型或打开麦克风。
  Future<void> _showVoiceIntro() async {
    if (_voiceIntroDialog != null || !widget.active) return;
    final generation = _generation;
    _holdTimer?.cancel();
    _pointerId = null;
    _holdTriggered = true;
    _closeMenu();
    var acknowledged = false;
    final route = DialogRoute<bool>(
      context: context,
      barrierDismissible: false,
      builder: (context) => AlertDialog(
        title: const Text('语音使用说明'),
        content: Text(
          _oxygen
              ? '按住中间的“按住说话”即可转文字，松开结束。点击键盘图标可以恢复文字输入。'
              : _canRecordVoice
              ? '点按：语音输入，自动转成文字。\n\n长按：录制并发送语音。'
              : '点按麦克风开始语音输入，再点一次结束。识别结果会填入输入框，不会自动发送。',
        ),
        actions: [
          SizedBox(
            width: double.infinity,
            child: FilledButton(
              onPressed: () {
                if (acknowledged || !_valid(generation)) return;
                acknowledged = true;
                _voiceIntroSeen = true;
                _emit('voice_intro_ack');
                Navigator.pop(context, true);
              },
              child: const Text('我知道了'),
            ),
          ),
        ],
      ),
    );
    setState(() => _voiceIntroDialog = route);
    await Navigator.of(context).push(route);
    if (_voiceIntroDialog == route) {
      if (mounted)
        setState(() => _voiceIntroDialog = null);
      else
        _voiceIntroDialog = null;
    }
    // The triggering tap/hold is consumed. Acknowledging never requests the
    // microphone, downloads a model, or resumes the original gesture.
  }

  // 审阅说明：模型在后台预热；这里只做静默下载，不再弹窗询问，也不恢复已松开的手势。
  Future<bool> _prepare(int generation) async {
    if (await _engine.isModelReady()) {
      if (!_valid(generation)) return false;
      await _engine.prepare();
      return _valid(generation);
    }
    if (_valid(generation)) _emit('info', {'message': '正在准备离线语音模型…'});
    try {
      await _engine.prepare(allowDownload: true);
    } on VoiceException catch (error) {
      if (_valid(generation)) _emit('info', {'message': error.message});
      return false;
    } catch (_) {
      if (_valid(generation))
        _emit('info', {'message': '语音模型准备失败，请稍后重试'});
      return false;
    }
    if (!_valid(generation)) return false;
    _emit('info', {
      'message': _canRecordVoice
          ? '语音已就绪，轻触转文字，长按发语音'
          : '语音已就绪，点按麦克风即可转成文字',
    });
    // A download may outlive the press. Require a fresh deliberate gesture.
    return false;
  }

  // 审阅说明：准备和录音都检查相同代次及长按指针是否仍在，防止迟到初始化启动无主录音。
  Future<void> _start({required bool holding, bool untilRelease = false}) async {
    if (!widget.active || _mode != _VoiceMode.idle) return;
    // 首次触发只解释两种交互，不继续执行原来的按压。弹窗本身会中断指针序列，
    // 确认后继续旧手势可能导致已松手却开始录音。
    if (!_voiceIntroSeen) {
      await _showVoiceIntro();
      return;
    }
    final generation = ++_generation;
    _closeMenu();
    if (holding) FocusScope.of(context).unfocus();
    _preparingDictation = !holding;
    setState(() {
      _mode = _VoiceMode.preparing;
      _progress = 0;
      _partial = '';
      _dictationBase = _fieldController?.text ?? _text;
      _seconds = 0;
      _level = 0;
      _release = _ReleaseAction.voice;
    });
    try {
      if (!await _prepare(generation)) {
        if (_valid(generation)) setState(() => _mode = _VoiceMode.idle);
        return;
      }
      // 准备模型和启动录音是两个独立的等待点。前者完成后若已松手，可以跳过启动；
      // 后者返回时麦克风可能已经在工作，此时要显式取消，不能只把状态改回空闲。
      if (!_valid(generation) || (holding && _pointerId == null) ||
          (untilRelease && _dictationPointer == null)) {
        if (_valid(generation)) setState(() => _mode = _VoiceMode.idle);
        return;
      }
      await _engine.start(dictation: !holding);
      if (!_valid(generation) || (holding && _pointerId == null) ||
          (untilRelease && _dictationPointer == null)) {
        await _engine.cancel();
        if (_valid(generation)) setState(() => _mode = _VoiceMode.idle);
        return;
      }
      HapticFeedback.lightImpact();
      setState(
        () => _mode = holding ? _VoiceMode.holding : _VoiceMode.dictation,
      );
      if (holding && _pointerPosition != null) {
        _updateRelease(_pointerPosition!);
      }
      _waveAnimation.repeat();
      _clock = Timer.periodic(const Duration(seconds: 1), (_) {
        if (!_valid(generation)) return;
        setState(() => _seconds++);
        _recording?.markNeedsBuild();
        if (_seconds >= 60) unawaited(_finish());
      });
      if (holding) {
        _recording = OverlayEntry(builder: _buildRecording);
        Overlay.of(context).insert(_recording!);
      }
    } catch (error) {
      if (_valid(generation)) {
        _emit('error', {
          'message': error is VoiceException ? error.message : '语音暂时不可用，请重试',
        });
        _abort();
      }
    }
  }

  void _pointerDown(PointerDownEvent event) {
    if (!widget.active ||
        _busy ||
        _voiceIntroDialog != null ||
        _pointerId != null)
      return;
    _pointerId = event.pointer;
    _pointerOrigin = event.position;
    _pointerPosition = event.position;
    _holdTriggered = false;
    // 只有普通聊天且没有草稿时才尝试长按录音。计时器到期后 _holdTriggered
    // 会阻止抬手再次按短按处理。Oxygen 的“按住说话”另用 _dictationPointer 追踪听写。
    if (widget.mode == 'chat' && _mode == _VoiceMode.idle && !_hasText) {
      _holdTimer = Timer(const Duration(milliseconds: 220), () {
        _holdTriggered = true;
        if (_canRecordVoice) unawaited(_start(holding: true));
      });
    }
  }

  void _pointerMove(PointerMoveEvent event) {
    if (event.pointer != _pointerId || _pointerOrigin == null) return;
    _pointerPosition = event.position;
    if (_mode == _VoiceMode.holding) {
      _updateRelease(event.position);
    } else if (!_holdTriggered &&
        (event.position - _pointerOrigin!).distance > 24) {
      _holdTimer?.cancel();
      _pointerId = null;
    }
  }

  // 上滑距离根据最初触点计算，进入备选区后才用屏幕中线区分取消和转文字。
  // 改变录音遮罩内两个区域的摆放时要同步命中规则，避免高亮选项与松手结果相反。
  void _updateRelease(Offset position) {
    final lifted =
        _pointerOrigin != null && _pointerOrigin!.dy - position.dy > 76;
    final next = !lifted
        ? _ReleaseAction.voice
        : position.dx < MediaQuery.sizeOf(context).width / 2
        ? _ReleaseAction.cancel
        : _ReleaseAction.text;
    if (next != _release) {
      HapticFeedback.selectionClick();
      setState(() => _release = next);
      _recording?.markNeedsBuild();
    }
  }

  void _pointerUp(PointerUpEvent event) {
    if (event.pointer != _pointerId) return;
    _holdTimer?.cancel();
    _pointerId = null;
    if (_mode == _VoiceMode.holding) {
      unawaited(_finish());
    } else if (!_holdTriggered) {
      _activate();
    }
  }

  void _pointerCancel(PointerCancelEvent event) {
    _holdTimer?.cancel();
    _pointerId = null;
    // Pushing our download dialog cancels the original pointer route. Keep
    // the consent dialog alive, but never resume that cancelled hold.
    if (_downloadDialog == null && _voiceIntroDialog == null) _abort();
  }

  void _activate() {
    if (!widget.active || _busy || _voiceIntroDialog != null) return;
    if (_oxygen && _holdKeyboard && !_listening) {
      setState(() => _holdKeyboard = false);
    } else if (_mode == _VoiceMode.dictation) {
      unawaited(_finish());
    } else if (_canSend) {
      _closeMenu();
      _emit('send', {'text': _fieldController?.text ?? _text});
    } else if (_oxygen && widget.allowDictation) {
      FocusScope.of(context).unfocus();
      setState(() => _holdKeyboard = true);
    } else if (widget.allowDictation) {
      unawaited(_start(holding: false));
    }
  }

  // 审阅说明：停止结果属于启动时的会话；发送语音才转移文件所有权，改发文字或取消需删除 WAV。
  Future<void> _finish() async {
    if (!_listening) return;
    final generation = _generation;
    final dictation = _mode == _VoiceMode.dictation;
    final release = _release;
    VoiceResult? completed;
    var delivered = false;
    _stopVisuals();
    setState(() => _mode = _VoiceMode.finishing);
    try {
      if (!dictation && release == _ReleaseAction.cancel) {
        await _engine.cancel();
      } else {
        final result = await _engine.stop();
        completed = result;
        if (!_valid(generation)) return;
        if (dictation || release == _ReleaseAction.text) {
          final text = result.text.trim();
          if (text.isNotEmpty) {
            // Update the same Flet controller immediately; Python receives the
            // authoritative insert-only action to keep its field in sync.
            final existing = dictation
                ? _dictationBase
                : _fieldController?.text ?? _text;
            final value = existing.isEmpty ? text : '$existing $text';
            _writeRecognition(value);
          } else {
            _emit('error', {'message': '没有识别到文字，请再试一次'});
          }
        } else if (result.path.isNotEmpty &&
            result.duration.inMilliseconds >= 600) {
          _emit('voice', {
            'path': result.path,
            'duration_ms': result.duration.inMilliseconds,
          });
          delivered = true;
        } else {
          _emit('error', {'message': '说话时间太短，请重试'});
        }
      }
    } catch (error) {
      if (_valid(generation))
        _emit('error', {
          'message': error is VoiceException ? error.message : '语音处理失败，请重试',
        });
    } finally {
      // 发送成功交给 Python 的文件由 jimi_chat_media.send_recording 收尾。
      // 转文字、录音过短或等待中页面失效时，没有下一位接收者，临时文件在这里清理。
      final path = completed?.path ?? '';
      if (!delivered && path.isNotEmpty) {
        try {
          final file = File(path);
          if (await file.exists()) await file.delete();
        } on FileSystemException {
          // A lifecycle cancellation may already have removed the temp file.
        }
      }
      if (_valid(generation)) setState(() => _mode = _VoiceMode.idle);
    }
  }

  void _stopVisuals() {
    _clock?.cancel();
    _clock = null;
    _waveAnimation.stop();
    _recording?.remove();
    _recording?.dispose();
    _recording = null;
  }

  // 审阅说明：先推进 generation，再移除浮层/对话框与定时器；引擎异步取消不再允许覆盖新草稿。
  void _abort() {
    final introOnly = _voiceIntroDialog != null && _mode == _VoiceMode.idle;
    ++_generation;
    _preparingDictation = false;
    _holdTimer?.cancel();
    _pointerId = null;
    _stopVisuals();
    _closeMenu(immediate: true);
    final dialog = _downloadDialog;
    final intro = _voiceIntroDialog;
    _downloadDialog = null;
    _voiceIntroDialog = null;
    if (intro != null && intro.isActive) {
      if (SchedulerBinding.instance.schedulerPhase ==
          SchedulerPhase.persistentCallbacks) {
        WidgetsBinding.instance.addPostFrameCallback((_) {
          if (intro.isActive) intro.navigator?.removeRoute(intro);
        });
      } else {
        intro.navigator?.removeRoute(intro);
      }
    }
    if (dialog != null && dialog.isActive) {
      if (SchedulerBinding.instance.schedulerPhase ==
          SchedulerPhase.persistentCallbacks) {
        WidgetsBinding.instance.addPostFrameCallback((_) {
          if (dialog.isActive) dialog.navigator?.removeRoute(dialog);
        });
      } else {
        dialog.navigator?.removeRoute(dialog);
      }
    }
    if (!introOnly) unawaited(_engine.cancel().catchError((Object _) {}));
    if (mounted) setState(() => _mode = _VoiceMode.idle);
  }

  Widget _wave({Color? color, double width = 74, double height = 26}) =>
      AnimatedBuilder(
        animation: _waveAnimation,
        builder: (context, child) => CustomPaint(
          size: Size(width, height),
          painter: _WavePainter(
            phase: _waveAnimation.value,
            level: _level,
            color: color ?? widget.onAccent,
          ),
        ),
      );

  Widget _buildRecording(BuildContext context) {
    final cancel = _release == _ReleaseAction.cancel;
    final convert = _release == _ReleaseAction.text;
    final color = cancel ? const Color(0xffef5f6b) : widget.accent;
    return IgnorePointer(
      child: Material(
        color: Colors.black.withValues(alpha: .68),
        child: SafeArea(
          child: LayoutBuilder(
            builder: (context, constraints) => Align(
              alignment: Alignment.bottomCenter,
              child: FittedBox(
                fit: BoxFit.scaleDown,
                alignment: Alignment.bottomCenter,
                child: SizedBox(
                  width: constraints.maxWidth,
                  child: Column(
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      AnimatedContainer(
                        key: const ValueKey('recording-wave'),
                        duration: const Duration(milliseconds: 140),
                        padding: const EdgeInsets.symmetric(
                          horizontal: 28,
                          vertical: 28,
                        ),
                        decoration: BoxDecoration(
                          color: color,
                          borderRadius: BorderRadius.circular(28),
                        ),
                        child: Column(
                          children: [
                            _wave(width: 140, height: 44, color: Colors.white),
                            const SizedBox(height: 12),
                            Text(
                              '${_seconds}s / 60s',
                              style: const TextStyle(
                                color: Colors.white,
                                fontSize: 14,
                              ),
                            ),
                          ],
                        ),
                      ),
                      const SizedBox(height: 24),
                      Text(
                        cancel
                            ? '松开取消'
                            : convert
                            ? '松开转文字'
                            : '松开发送，上滑取消或转文字',
                        style: const TextStyle(
                          color: Colors.white,
                          fontSize: 16,
                        ),
                        textAlign: TextAlign.center,
                      ),
                      const SizedBox(height: 38),
                      Row(
                        mainAxisAlignment: MainAxisAlignment.spaceEvenly,
                        children: [
                          _recordingZone(
                            '取消',
                            Icons.close_rounded,
                            cancel,
                            const Color(0xffef5f6b),
                          ),
                          _recordingZone(
                            '转文字',
                            Icons.text_fields_rounded,
                            convert,
                            widget.accent,
                          ),
                        ],
                      ),
                      // The overlay covers the viewport while the keyboard animates
                      // away. Adding viewInsets here would push controls off-screen.
                      const SizedBox(height: 100),
                    ],
                  ),
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }

  Widget _recordingZone(
    String label,
    IconData icon,
    bool selected,
    Color color,
  ) => Column(
    children: [
      AnimatedContainer(
        duration: const Duration(milliseconds: 150),
        width: selected ? 80 : 68,
        height: selected ? 80 : 68,
        decoration: BoxDecoration(
          shape: BoxShape.circle,
          color: selected ? color : Colors.white.withValues(alpha: .15),
        ),
        child: Icon(icon, color: Colors.white, size: 30),
      ),
      const SizedBox(height: 10),
      Text(label, style: const TextStyle(color: Colors.white, fontSize: 14)),
    ],
  );

  @override
  Widget build(BuildContext context) {
    final dictation = _mode == _VoiceMode.dictation;
    // 搜索框是固定高度的单行输入：麦克风必须与左侧搜索图标、文字在同一条中线上。
    // 聊天与 AI 追问可多行增高，按钮贴在底部，避免随行数上下跳动。
    final singleLine = _search;
    final label = _oxygen && _holdKeyboard ? '切换到键盘' : dictation
        ? '停止转文字'
        : _canSend
        ? '发送'
        : _canRecordVoice
        ? '轻触转文字，长按发语音'
        : '语音输入';
    return Column(
      mainAxisSize: MainAxisSize.min,
      children: [
        if (!_search && (_busy || dictation))
          Padding(
            padding: const EdgeInsets.fromLTRB(12, 6, 12, 7),
            child: Row(
              children: [
                if (_busy)
                  SizedBox(
                    width: 12,
                    height: 12,
                    child: CircularProgressIndicator(
                      strokeWidth: 2,
                      color: widget.accent,
                    ),
                  )
                else
                  Icon(Icons.mic_rounded, size: 15, color: widget.accent),
                const SizedBox(width: 8),
                Expanded(
                  child: Text(
                    _mode == _VoiceMode.preparing
                        ? '正在准备离线语音${_progress > 0 ? ' ${(_progress * 100).round()}%' : '…'}'
                        : _mode == _VoiceMode.finishing
                        ? '正在处理语音…'
                        : _partial.isNotEmpty
                        ? _partial
                        : _oxygen ? '正在听… 松开结束' : '正在听… 轻触右侧结束转文字',
                    maxLines: 2,
                    overflow: TextOverflow.ellipsis,
                    style: TextStyle(color: widget.subtext, fontSize: 12),
                  ),
                ),
              ],
            ),
          ),
        Row(
          crossAxisAlignment:
              singleLine ? CrossAxisAlignment.center : CrossAxisAlignment.end,
          children: [
            if (_canAttach)
              CompositedTransformTarget(
                link: _plusLink,
                child: SizedBox(
                  width: 46,
                  height: 48,
                  child: IconButton(
                    key: const ValueKey('composer-plus'),
                    tooltip: '添加附件',
                    onPressed: widget.active && !_busy && !_listening
                        ? _toggleMenu
                        : null,
                    icon: AnimatedBuilder(
                      animation: _menuAnimation,
                      builder: (context, child) => Transform.rotate(
                        key: const ValueKey('composer-plus-rotation'),
                        angle:
                            -math.pi /
                            4 *
                            Curves.easeInOutCubic.transform(
                              _menuAnimation.value,
                            ),
                        child: child,
                      ),
                      child: Icon(
                        Icons.add_rounded,
                        color: widget.subtext,
                        size: 28,
                      ),
                    ),
                  ),
                ),
              ),
            if (widget.mention != null) widget.mention!,
            Expanded(
              child: !_oxygen ? KeyedSubtree(key: _fieldKey, child: widget.input) :
              Stack(alignment: Alignment.center, children: [
                Offstage(offstage: _holdKeyboard, child: KeyedSubtree(key: _fieldKey, child: widget.input)),
                if (_holdKeyboard)
                  Listener(
                    behavior: HitTestBehavior.opaque,
                    onPointerDown: (event) {
                      if (_dictationPointer != null || _busy || _listening) return;
                      _dictationPointer = event.pointer;
                      unawaited(_start(holding: false, untilRelease: true));
                    },
                    onPointerUp: (event) {
                      if (event.pointer != _dictationPointer) return;
                      _dictationPointer = null;
                      if (_listening) {
                        setState(() => _holdKeyboard = false);
                        unawaited(_finish());
                      }
                    },
                    onPointerCancel: (_) {
                      _dictationPointer = null;
                      if (_downloadDialog == null && _voiceIntroDialog == null) _abort();
                    },
                    child: SizedBox(height: 46, width: double.infinity,
                        child: Center(child: Text(_listening ? '松开结束' : '按住说话',
                            style: TextStyle(color: widget.textColor, fontWeight: FontWeight.w600)))),
                  ),
              ]),
            ),
            Padding(
              padding: EdgeInsets.only(left: 2, bottom: singleLine ? 0 : 2),
              child: Semantics(
                button: true,
                label: label,
                onTap: _activate,
                child: Listener(
                  key: const ValueKey('composer-send'),
                  onPointerDown: _pointerDown,
                  onPointerMove: _pointerMove,
                  onPointerUp: _pointerUp,
                  onPointerCancel: _pointerCancel,
                  child: Tooltip(
                    message: label,
                    child: AnimatedContainer(
                      duration: const Duration(milliseconds: 160),
                      width: 46,
                      height: 44,
                      decoration: BoxDecoration(
                        color: _search
                            ? Colors.transparent
                            : widget.active
                            ? widget.accent
                            : widget.subtext,
                        borderRadius: BorderRadius.circular(16),
                      ),
                      child: Center(
                        child: _busy
                            ? SizedBox(
                                width: 19,
                                height: 19,
                                child: CircularProgressIndicator(
                                  color: _search
                                      ? widget.subtext
                                      : widget.onAccent,
                                  strokeWidth: 2,
                                ),
                              )
                            : dictation
                            ? _wave(
                                color: _search
                                    ? widget.accent
                                    : widget.onAccent,
                                width: 28,
                                height: 24,
                              )
                            : Icon(
                                _holdKeyboard ? Icons.keyboard_alt_outlined :
                                _canSend || !widget.allowDictation
                                    ? Icons.send_rounded
                                    : Icons.mic_none_rounded,
                                color: _search
                                    ? widget.subtext.withValues(alpha: .65)
                                    : widget.onAccent,
                                size: 25,
                              ),
                      ),
                    ),
                  ),
                ),
              ),
            ),
          ],
        ),
      ],
    );
  }

  @override
  // 审阅说明：解绑生命周期与文本/事件监听，并释放动画、浮层和语音引擎；没有把临时录音留给后台继续。
  void dispose() {
    ++_generation;
    WidgetsBinding.instance.removeObserver(this);
    _holdTimer?.cancel();
    _clock?.cancel();
    _fieldController?.removeListener(_onTextChanged);
    _events?.cancel();
    _removeMenu();
    _recording?.remove();
    _recording?.dispose();
    final dialog = _downloadDialog;
    final intro = _voiceIntroDialog;
    if (intro != null && intro.isActive) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (intro.isActive) intro.navigator?.removeRoute(intro);
      });
    }
    if (dialog != null && dialog.isActive) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (dialog.isActive) dialog.navigator?.removeRoute(dialog);
      });
    }
    _menuAnimation.dispose();
    _waveAnimation.dispose();
    unawaited(_engine.dispose().catchError((Object _) {}));
    super.dispose();
  }
}

class _WavePainter extends CustomPainter {
  const _WavePainter({
    required this.phase,
    required this.level,
    required this.color,
  });
  final double phase, level;
  final Color color;
  @override
  void paint(Canvas canvas, Size size) {
    final count = size.width < 40 ? 5 : 17;
    final paint = Paint()
      ..color = color
      ..strokeCap = StrokeCap.round
      ..strokeWidth = 3;
    for (var i = 0; i < count; i++) {
      final pulse = (.5 + .5 * math.sin(i * 1.7 + phase * math.pi * 2));
      final height = 4 + (size.height - 4) * (.16 + level * .84) * pulse;
      final x = (i + .5) * size.width / count;
      canvas.drawLine(
        Offset(x, (size.height - height) / 2),
        Offset(x, (size.height + height) / 2),
        paint,
      );
    }
  }

  @override
  bool shouldRepaint(_WavePainter oldDelegate) =>
      phase != oldDelegate.phase ||
      level != oldDelegate.level ||
      color != oldDelegate.color;
}
