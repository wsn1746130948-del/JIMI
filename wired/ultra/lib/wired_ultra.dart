library;

import 'dart:async';
import 'dart:io' show Directory, File, FileSystemEvent, Platform;
import 'dart:math' as math;
import 'dart:ui' show ImageFilter;
import 'package:engine_core/host.dart';
import 'package:engine_motion/glass.dart';
import 'package:flutter/gestures.dart' show DragStartBehavior, computeHitSlop;
import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart'
    show PipelineOwner, RenderProxyBox, ScrollCacheExtent;
import 'package:flutter/foundation.dart' show ValueListenable;
import 'package:flutter/services.dart';

import 'aurora.dart';
import 'anime_companion.dart';
import 'device_brain.dart';
import 'guide_practice.dart';
import 'rig_host.dart';
import 'system_bars.dart';
part 'companion.dart';
part 'panels.dart';
part 'launcher_motion.dart';
part 'control_center.dart';
part 'power.dart';
part 'os_settings.dart';
part 'guide.dart';
part 'daily.dart';
part 'chat_cache.dart';
part 'media.dart';
part 'personalize.dart';
part 'shared_art.dart';

const _mint = Color(0xffb4d7ff);
const _muted = Color(0xffbfcede);
const _night = Color(0xff081424);

/// RigHomeActivity passes a private, versioned snapshot before the first
/// frame. Other hosts can still use the preferences channel.
Future<Map<String, String>> rigHomeAppearance(
    List<String> arguments, Future<Map<String, String>> Function() read) async {
  if (arguments.length == 9 &&
      arguments.first == 'rig-appearance-v4' &&
      (arguments.last == 'off' || _guideStep(arguments.last) != null)) {
    return {
      ...await rigHomeAppearance(
          ['rig-appearance-v3', ...arguments.sublist(1, 8)], read),
      'guide': arguments.last
    };
  }
  if (arguments.length == 8 &&
      arguments.first == 'rig-appearance-v3' &&
      const {'android', 'jimi'}.contains(arguments.last)) {
    return {
      ...await rigHomeAppearance(
          ['rig-appearance-v2', ...arguments.sublist(1, 7)], read),
      'controlCenter': arguments.last
    };
  }
  if (arguments.length == 7 &&
      arguments.first == 'rig-appearance-v2' &&
      const {'shade', 'home', 'power'}.contains(arguments.last)) {
    return {
      ...await rigHomeAppearance(arguments.sublist(0, 6), read),
      'entry': arguments.last
    };
  }
  if (arguments.length == 6 &&
      arguments.first == 'rig-appearance-v2' &&
      _profiles.containsKey(arguments.last)) {
    return {
      ...await rigHomeAppearance(
          ['rig-appearance-v1', ...arguments.sublist(1, 5)], read),
      'profile': arguments.last
    };
  }
  if (arguments.length == 5 &&
      arguments.first == 'rig-appearance-v1' &&
      _sections.containsKey(arguments[1]) &&
      const {'anime', 'fox'}.contains(arguments[2]) &&
      const {'on', 'off'}.contains(arguments[3])) {
    return {
      'left': arguments[1],
      'character': arguments[2],
      'customLock': arguments[3],
      'sharedArt': arguments[4],
    };
  }
  try {
    return await read().timeout(const Duration(seconds: 2));
  } on Object {
    return const {};
  }
}

/// Called by the Android AOT entrypoint instead of starting Python or accounts.
Future<void> startRigHome(
    {String? assetPackage, List<String> arguments = const []}) async {
  rigAssetPackage = assetPackage;
  WidgetsFlutterBinding.ensureInitialized();
  // RigNavigation owns the Android window, including IME restoration. A
  // second edgeToEdge request from Dart would reveal the gesture indicator.
  if (!Platform.isAndroid) {
    await SystemChrome.setEnabledSystemUIMode(SystemUiMode.edgeToEdge);
  }
  final session = await WiredHost<RigHost>.custom(
    modules: [RigHostModule()],
    build: (engine) => engine.service<RigHost>(),
  ).start();
  // The window is backed by the system wallpaper until the saved scene is ready.
  final assistant = (arguments.length >= 6 && arguments.length <= 10) &&
      arguments.first == 'rig-assist-v1';
  final appearance = await rigHomeAppearance(
      assistant ? arguments.sublist(1) : arguments, session.root.preferences);
  runApp(RigHome(
      host: session.root,
      assistant: assistant,
      appearance: appearance,
      onDispose: () => unawaited(session.stop())));
}

class RigHome extends StatelessWidget {
  const RigHome(
      {super.key,
      required this.host,
      this.assistant = false,
      this.onDispose,
      this.appearance = const {}});
  final Map<String, String> appearance;
  final bool assistant;
  final RigHost host;
  final VoidCallback? onDispose;
  @override
  Widget build(BuildContext context) => MaterialApp(
        title: 'Jimi',
        debugShowCheckedModeBanner: false,
        theme: ThemeData(
          colorScheme: ColorScheme.fromSeed(
                  seedColor: const Color(0xff38618e),
                  brightness: Brightness.dark)
              .copyWith(
                  primary: _darkAccent,
                  onPrimary: const Color(0xff062f50),
                  surface: const Color(0xff101723),
                  onSurface: const Color(0xffeff5fd),
                  secondaryContainer: const Color(0xff263b54),
                  onSecondaryContainer: const Color(0xffd6e8ff)),
          scaffoldBackgroundColor: _night,
          useMaterial3: true,
          snackBarTheme:
              const SnackBarThemeData(behavior: SnackBarBehavior.floating),
        ),
        home: _Surface(host, onDispose, appearance, assistant),
      );
}

class _Surface extends StatefulWidget {
  const _Surface(this.host, this.onDispose, this.appearance, this.assistant);
  final bool assistant;
  final Map<String, String> appearance;
  final RigHost host;
  final VoidCallback? onDispose;
  @override
  State<_Surface> createState() => _SurfaceState();
}

class _SurfaceState extends State<_Surface>
    with SingleTickerProviderStateMixin, WidgetsBindingObserver {
  final _query = TextEditingController();
  late final _drawerScroll = _DrawerScroll(
    canPull: () =>
        mounted &&
        _index == 2 &&
        !_page.isAnimating &&
        MediaQuery.viewInsetsOf(context).bottom == 0,
    move: _dragBy,
    release: _releasePage,
  );
  late final AnimationController _page;
  late final StreamSubscription<String> _events;
  final Map<String, FutureOr<Uint8List?>> _icons = {};
  Timer? _iconWarmup;
  Timer? _pulse;
  Timer? _shadeRetry;
  Timer? _appRefresh;
  bool _inventoryDirty = false;
  bool get _ultra => _info['profile'] == 'ultra';
  bool get _save => _info['profile'] == 'save';
  int _index = 1, _generation = 0, _snapshotGeneration = 0;
  List<RigApp> _apps = [];
  List<String> _pins = [];
  Map<String, dynamic> _info = {};
  bool _loading = true, _failed = false, _saving = false, _busy = false;
  bool _inConversation = false;
  bool _floating = false;
  int? _pendingGuide;
  bool _guideCover = false, _guiding = false;

  void _startGuideWhenReady() {
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted) return;
      if (_guideCover) setState(() => _guideCover = false);
      if (_pendingGuide != null && _index == 1 && _tab == 1) {
        unawaited(_showGuide());
      }
    });
    WidgetsBinding.instance.ensureVisualUpdate();
  }

  String _left = 'life';
  int _tab = 1;
  bool _customLock = false, _warming = false;
  final _figureKey = GlobalKey();
  final _paintScene = ValueNotifier(true);
  Timer? _homeHandoff;
  bool _paused = false;

  // Quickstep shrinks and cross-fades a third-party HOME surface over the
  // stationary wallpaper. Hand off only on the system edge, with the exact
  // same image/geometry. Keep the glass sampler and live controls in Flutter.
  void _handoffHome() {
    if (_index != 1 ||
        _tab != 1 ||
        _page.value != 1 ||
        _paused ||
        _sheetContext != null ||
        _floating ||
        _ultra ||
        _character.value != 'anime' ||
        _sharedArt.isEmpty ||
        _sharedArt != _frameSignature(context)) return;
    _homeHandoff?.cancel();
    _paintScene.value = false;
    // Bridge consecutive system swipes. Android can cancel the pointer
    // stream, so also restore on an ordinary touch and on a bounded timeout.
    _homeHandoff = Timer(const Duration(milliseconds: 1750), _restoreHome);
  }

  void _restoreHome() {
    _homeHandoff?.cancel();
    _homeHandoff = null;
    _paintScene.value = !_paused;
  }

  bool _systemSwipe = false;
  bool _backgrounded = false;
  bool _profilePending = false;
  bool _androidCenter = false;
  double _pull = 0;
  final _settingsKey = GlobalKey();
  final _controlKey = GlobalKey<_ControlCenterState>();

  Future<bool> _switchCenter(bool useAndroid) async {
    if (!await host.preference(
            'controlCenter', useAndroid ? 'android' : 'jimi') ||
        !mounted) return false;
    setState(() {
      _androidCenter = useAndroid;
      _pull = 0;
    });
    return true;
  }

  String _sharedArt = '';
  int _artRequest = 0;

  Future<void> _refreshSharedArt() async {
    final request = ++_artRequest;
    String current;
    try {
      current = await host.sharedArt();
    } on PlatformException {
      current = '';
    } on MissingPluginException {
      current = '';
    }
    if (mounted && request == _artRequest && _sharedArt != current) {
      setState(() => _sharedArt = current);
    }
  }

  int _lastMinute = DateTime.now().millisecondsSinceEpoch ~/ 60000;
  final _panelKey = GlobalKey<_DailyState>();
  final _chatCache = _ChatCache();
  final _videos = _VideoCache();
  int? _videoOrigin;
  bool _launchingAnime = false;
  int _launchRequest = 0;

  void _account() => _run(() => host.jimi(const Rect.fromLTWH(0, 0, 1, 1)));

  void _cancelLaunch() {
    if (!_launchingAnime) return;
    _launchRequest++;
    setState(() => _launchingAnime = false);
    unawaited(host.cancelPanel());
    if (WidgetsBinding.instance.lifecycleState == AppLifecycleState.resumed) {
      _panelKey.currentState?.resumeAfterLibrary();
    }
  }

  void _closeVideos() {
    setState(() {
      _tab = _videoOrigin ?? 1;
      _videoOrigin = null;
    });
    _syncAudio();
  }

  Future<bool> _openMedia(String target) async {
    if (target == 'life') return host.route(target);
    if (!mounted) return false;
    if (target == 'video') {
      _cancelLaunch();
      setState(() {
        _videoOrigin ??= _tab;
        _tab = 0;
      });
      if (_index != 1) _select(1);
      _syncAudio();
      return true;
    }
    if (target != 'anime') return false;
    if (_launchingAnime) return true;
    final previous = _panelKey.currentState;
    if (previous?.pauseForLibrary() == false) {
      _tip('正在发送消息，请稍候。');
      return true;
    }
    final request = ++_launchRequest;
    setState(() => _launchingAnime = true);
    HapticFeedback.selectionClick();
    try {
      final result = await host.panel('anime');
      if (!mounted || request != _launchRequest) return true;
      final error = result['error'] as String? ?? '';
      if (result['opened'] != true) previous?.resumeAfterLibrary();
      if (error == 'login' || error == 'policy') {
        ScaffoldMessenger.of(context)
          ..hideCurrentSnackBar()
          ..showSnackBar(SnackBar(
            margin: const EdgeInsets.fromLTRB(18, 0, 18, 120),
            content: Text(_mediaError(error)),
            action: SnackBarAction(
                label: error == 'login' ? '登录' : '查看', onPressed: _account),
          ));
      } else if (error != 'cancelled' && result['opened'] != true) {
        _tip(_mediaError(error));
      }
    } on PlatformException {
      if (mounted && request == _launchRequest) {
        previous?.resumeAfterLibrary();
        _tip('暂时无法打开番剧库。');
      }
    } finally {
      if (mounted && request == _launchRequest)
        setState(() => _launchingAnime = false);
    }
    return true;
  }

  void _openTab(int index) {
    FocusManager.instance.primaryFocus?.unfocus();
    if (index == 0 && _left != 'life') {
      unawaited(_openMedia(_left));
      return;
    }
    _cancelLaunch();
    if (mounted && (index != _tab || _videoOrigin != null)) {
      setState(() {
        _videoOrigin = null;
        _tab = index;
      });
    }
    if (_index != 1) _select(1);
    _syncAudio();
  }

  Future<bool> _conversationRoute(String target) async {
    final modal = _sheetContext;
    if (!mounted || modal == null || !modal.mounted) return false;
    if (_floating) {
      setState(() => _floating = false);
      _loadApps();
    }
    Navigator.of(modal).pop();
    if (target == 'anime' || target == 'video') return _openMedia(target);
    if (target != 'chat' && target != 'life') return false;
    setState(() {
      _videoOrigin = null;
      _tab = target == 'chat' ? 2 : 0;
    });
    return true;
  }

  final _character = ValueNotifier<String>('fox');
  bool _editing = false;
  void _edit(bool editing) {
    if (mounted) {
      setState(() => _editing = editing);
      _syncAudio();
    }
  }

  BuildContext? _sheetContext;
  RigHost get host => widget.host;
  void _setLeft(String value) {
    if (mounted && _left != value) setState(() => _left = value);
  }

  Future<void> _talk() async {
    if (_inConversation || !mounted || _ultra) return;
    HapticFeedback.selectionClick();
    setState(() => _inConversation = true);
    try {
      await showModalBottomSheet<void>(
        context: context,
        useSafeArea: true,
        isScrollControlled: true,
        elevation: 0,
        shape: const RoundedRectangleBorder(
            borderRadius: BorderRadius.vertical(top: Radius.circular(32))),
        backgroundColor: Colors.transparent,
        barrierColor: widget.assistant
            ? Colors.transparent
            : _character.value == 'anime'
                ? const Color(0x66050a1b)
                : const Color(0xa8050a1b),
        builder: (sheetContext) {
          _sheetContext = sheetContext;
          return _Conversation(host, _info, _character, _setCharacter, _playing,
              _conversationRoute,
              system: widget.assistant);
        },
      );
    } finally {
      _sheetContext = null;
      if (mounted) setState(() => _inConversation = false);
      if (mounted && _floating) await SystemNavigator.pop();
    }
  }

  @override
  void initState() {
    super.initState();
    _page = AnimationController(
        vsync: this, lowerBound: 0, upperBound: 2, value: 1);
    WidgetsBinding.instance.addObserver(this);
    final prefs = widget.appearance;
    _androidCenter = prefs['controlCenter'] == 'android';
    _info = {'profile': prefs['profile'] ?? 'normal'};
    _sharedArt = prefs['sharedArt'] ?? '';
    if (_sections.containsKey(prefs['left'])) _left = prefs['left']!;
    if (prefs['character'] == 'anime') _character.value = 'anime';
    _customLock = prefs['customLock'] == 'on';
    _floating = widget.assistant;
    if (!widget.assistant) {
      _pendingGuide = _guideStep(prefs['guide']);
      if (prefs['entry'] == null || prefs['entry'] == 'home') {
        _guideCover = !_ultra && _pendingGuide != null;
        if (_guideCover) _startGuideWhenReady();
      }
    }
    if (!_floating && !_ultra && prefs['entry'] == 'shade') {
      _index = 0;
      _page.value = 0;
    }
    _events = host.events.listen((name) {
      if (name == 'homeEdge') {
        _handoffHome();
        return;
      }
      if (name == 'profileChanged') {
        _profilePending = _pulse?.isActive != true;
        if (!_profilePending) unawaited(_sync());
        return;
      }
      if (name == 'assist' && widget.assistant && !_inConversation) {
        setState(() => _floating = true);
        _talk();
      }
      if (name == 'home' || name == 'openShade' || name == 'openPower') {
        if (name == 'home' && _guiding) return;
        if (name == 'home' && _homeHandoff != null) _handoffHome();
        // Don't let the tail of an interrupted pointer gesture reopen the
        // drawer after Android already resolved that gesture as HOME.
        _systemSwipe = true;
        _cancelLaunch();
        final sheet = _sheetContext;
        if (sheet != null && sheet.mounted) {
          final route = ModalRoute.of(sheet);
          if (route != null && route.isCurrent) {
            if (!_inConversation &&
                _pulse?.isActive == true &&
                !MediaQuery.disableAnimationsOf(context)) {
              Navigator.of(sheet).pop();
            } else {
              Navigator.of(sheet).removeRoute(route);
            }
          }
        }
        if (_index != 1 || _tab != 1 || _page.value != 1 || _page.isAnimating) {
          if (name == 'home' &&
              _tab == 1 &&
              _pulse?.isActive == true &&
              !_floating &&
              !_ultra &&
              _videoOrigin == null) {
            _pull = 0;
            if (_index != 1 || !_page.isAnimating) _select(1);
            if (_pendingGuide != null) _startGuideWhenReady();
            return;
          }
          FocusManager.instance.primaryFocus?.unfocus();
          _query.clear();
          _page.value = 1;
          _clearNetworkName();
          setState(() {
            _videoOrigin = null;
            _index = _tab = 1;
            _shadeRetry?.cancel();
          });
          if (_pulse?.isActive == true) _scheduleSnapshot();
          _syncAudio();
        }
        if (name == 'openShade' && !_floating && !_ultra) _select(0);
        if (name == 'openPower' && !_floating) _openPowerPicker();
        if (name == 'home' && _pendingGuide != null) _startGuideWhenReady();
      }
      if (name == 'shadeChanged' && _index == 0 && _pulse?.isActive == true) {
        unawaited(_sync());
      }
      if (name == 'appsChanged' && !_floating) {
        _inventoryDirty = true;
        _appRefresh?.cancel();
        if (!_ultra && _pulse?.isActive == true) {
          _appRefresh = Timer(const Duration(milliseconds: 180), _refreshApps);
        }
      }
    });
    if (_floating) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted) _talk();
      });
    } else {
      if (!_ultra) _loadApps();
      if (prefs['entry'] == 'power') _openPowerPicker();
    }
    _resume();
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    if (!_floating &&
        !_ultra &&
        !_warming &&
        Platform.isAndroid &&
        _character.value == 'anime') {
      _warming = true;
      final binding = WidgetsBinding.instance;
      binding.deferFirstFrame();
      unawaited(Future.wait([
        for (final name in ['dusk', 'frieren-full'])
          precacheImage(
              AssetImage('assets/$name.png', package: rigAssetPackage), context,
              onError: (_, __) {}),
      ])
          .timeout(const Duration(milliseconds: 550), onTimeout: () => [])
          .whenComplete(binding.allowFirstFrame));
    }
  }

  // A fresh snapshot is useful when opening the controls. The desktop
  // otherwise needs just the next minute rollover and thermal checks.
  void _scheduleSnapshot() {
    _pulse?.cancel();
    final now = DateTime.now();
    final nextMinute = 60000 - now.second * 1000 - now.millisecond;
    // Hardware controls need a live reading. A resting launcher can sample
    // once at the clock rollover. System power protections run independently.
    final period = _index == 0 ? 30000 : nextMinute + 35;
    _pulse = Timer(Duration(milliseconds: period), () {
      if (!mounted) return;
      _sync();
      _scheduleSnapshot();
    });
  }

  void _resume({bool refresh = true}) {
    _pulse?.cancel();
    _refreshApps();
    if (refresh) _sync();
    _scheduleSnapshot();
    _syncAudio();
  }

  void _refreshApps() {
    _appRefresh?.cancel();
    if (!_inventoryDirty || _floating || _ultra || !mounted) return;
    _inventoryDirty = false;
    _cancelIconWarmup();
    _icons.clear();
    _loadApps();
  }

  @override
  void didHaveMemoryPressure() {
    _cancelIconWarmup();
    _releaseExtraIcons();
  }

  void _releaseExtraIcons({int warm = 0}) {
    final keep = {
      ..._pins,
      ..._apps
          .map((app) => app.id)
          .where((id) => !_pins.contains(id))
          .take(warm),
    };
    _icons.removeWhere((id, value) {
      if (keep.contains(id)) return false;
      if (value is Uint8List) {
        PaintingBinding.instance.imageCache.evict(_iconProvider(value));
      }
      return true;
    });
  }

  void _syncAudio() {
    if (Platform.isAndroid &&
        !_ultra &&
        _index == 1 &&
        _tab == 1 &&
        !_editing &&
        _pulse?.isActive == true) {
      _audioPulse ??= rigPlaybackSignal(Directory.systemTemp)
          .listen((playing) => _playing.value = playing);
    } else {
      _stopAudioPulse();
    }
  }

  StreamSubscription<bool>? _audioPulse;
  final _playing = ValueNotifier<bool>(false);

  void _stopAudioPulse() {
    _audioPulse?.cancel();
    _audioPulse = null;
    _playing.value = false;
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    _paused = state == AppLifecycleState.paused;
    _paintScene.value = !_paused && _homeHandoff == null;
    if (state == AppLifecycleState.resumed) {
      final reload = _backgrounded ||
          _profilePending ||
          _index == 0 ||
          _info['home'] == null ||
          _lastMinute != DateTime.now().millisecondsSinceEpoch ~/ 60000;
      _resume(refresh: reload);
      _profilePending = false;
      if (_backgrounded && Platform.isAndroid && !_editing) {
        unawaited(_refreshCharacter());
      }
      if (_backgrounded && _sharedArt.isNotEmpty)
        unawaited(_refreshSharedArt());
      _backgrounded = false;
    } else {
      if (_info.containsKey('wifiSsid')) {
        setState(_clearNetworkName);
      }
      _chatCache.clear();
      _cancelLaunch();
      if (!_backgrounded &&
          (state == AppLifecycleState.paused ||
              state == AppLifecycleState.hidden)) {
        _backgrounded = true;
        _videos.onBackground();
        if (_index == 1) _releaseExtraIcons(warm: conservePower(_info) ? 0 : 8);
      }
      ++_snapshotGeneration;
      _appRefresh?.cancel();
      _cancelIconWarmup();
      _pulse?.cancel();
      _shadeRetry?.cancel();
      _stopAudioPulse();
    }
  }

  // The Android assistant window and HOME share preferences but have
  // separate Flutter engines. Re-read only on resume, never during a drag.
  Future<void> _refreshCharacter() async {
    final before = _character.value;
    try {
      final value = (await host.preferences())['character'];
      if (mounted &&
          !_editing &&
          _character.value == before &&
          (value == 'anime' || value == 'fox')) _character.value = value!;
    } on PlatformException {
      // Keep the current appearance if Android is still attaching the host.
    }
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _pulse?.cancel();
    _shadeRetry?.cancel();
    _appRefresh?.cancel();
    _cancelIconWarmup();
    _audioPulse?.cancel();
    _events.cancel();
    _chatCache.clear();
    _videos.clear();
    _drawerScroll.dispose();
    _query.dispose();
    _character.dispose();
    _homeHandoff?.cancel();
    _paintScene.dispose();
    _playing.dispose();
    _page.dispose();
    widget.onDispose?.call();
    super.dispose();
  }

  void _clearNetworkName() {
    _snapshotGeneration++;
    _info = Map.of(_info)..remove('wifiSsid');
  }

  Future<void> _sync({int retries = 8}) async {
    _shadeRetry?.cancel();
    final request = ++_snapshotGeneration;
    Map<String, dynamic> status;
    try {
      status = await host.snapshot(scope: _index == 0 ? 'shade' : 'home');
    } catch (_) {
      return;
    }
    if (mounted && request == _snapshotGeneration) {
      if (_index != 0 ||
          _pulse?.isActive != true ||
          status['wifi'] != true ||
          status['wifiChanging'] == true) {
        status = Map.of(status)..remove('wifiSsid');
      }
      // Returning from Settings can precede the radio's final state. Some
      // ROMs also withhold the completion broadcast. Never poll at rest.
      if (retries == 0) {
        status = {...status}
          ..remove('wifiChanging')
          ..remove('bluetoothChanging');
      } else if (_index == 0 &&
          (status['wifiChanging'] == true ||
              status['bluetoothChanging'] == true)) {
        _shadeRetry = Timer(const Duration(milliseconds: 500), () {
          if (mounted && _index == 0 && _pulse?.isActive == true) {
            unawaited(_sync(retries: retries - 1));
          }
        });
      }
      final minute = DateTime.now().millisecondsSinceEpoch ~/ 60000;
      final wasUltra = _ultra;
      final changed = _info['profile'] != status['profile'];
      final redraw = _index == 0 ||
          (_ultra && _info['battery'] != status['battery']) ||
          changed ||
          _info['policy'] != status['policy'] ||
          _lastMinute != minute ||
          _info['home'] != status['home'] ||
          conservePower(_info) != conservePower(status) ||
          (_character.value == 'fox' &&
              (_info['charging'] != status['charging'] ||
                  _info['battery'] != status['battery'] ||
                  _info['temp'] != status['temp']));
      _lastMinute = minute;
      _info = status;
      if (_ultra != wasUltra) {
        _page.value = 1;
        _index = _tab = 1;
        _query.clear();
        _videoOrigin = null;
        if (_ultra) {
          _cancelLaunch();
          ++_generation;
          _apps = [];
          _cancelIconWarmup();
          _icons.clear();
          _chatCache.clear();
          _videos.clear();
          _inventoryDirty = true;
        } else if (!_floating) {
          _inventoryDirty = true;
          _refreshApps();
          if (_pendingGuide != null) _startGuideWhenReady();
        }
        if (_pulse?.isActive == true) _scheduleSnapshot();
        _syncAudio();
      }
      if (redraw) setState(() {});
    }
  }

  Future<void> _loadApps() async {
    final request = ++_generation;
    try {
      final entries = await host.apps();
      final saved = await host.getPins();
      if (!mounted || request != _generation) return;
      final ids = entries.map((item) => item.id).toSet();
      final preferred = <String>{
        for (final name in const ['dialer', 'messaging', 'camera', 'settings'])
          for (final item in entries)
            if (item.packageName.toLowerCase().endsWith(name)) item.id,
        ...ids,
      };
      setState(() {
        _apps = entries;
        _pins =
            (saved ?? preferred.toList()).where(ids.contains).take(4).toList();
        _loading = false;
        _failed = false;
      });
      _warmDrawerIcons();
    } catch (_) {
      if (mounted && request == _generation)
        setState(() {
          _failed = true;
          _loading = false;
        });
    }
  }

  void _tip(String message) {
    if (!mounted) return;
    // The glass dock occupies 64 dp plus spacing inside the bottom safe area.
    // Keep it interactive even while a launch error is visible.
    final keyboard = MediaQuery.viewInsetsOf(context).bottom > 0;
    final bottom = keyboard
        ? 12.0
        : 94.0 + MediaQuery.paddingOf(context).bottom.clamp(14.0, 64.0);
    ScaffoldMessenger.of(context)
      ..hideCurrentSnackBar()
      ..showSnackBar(SnackBar(
          margin: EdgeInsets.fromLTRB(14, 0, 14, bottom),
          duration: const Duration(seconds: 2),
          content: Text(message)));
  }

  Future<void> _pin(RigApp app) async {
    if (_saving) return;
    final next = [..._pins];
    final removed = next.remove(app.id);
    if (!removed && next.length >= 4) {
      _tip('桌面已满，长按已固定的应用可移除');
      return;
    }
    if (!removed) next.add(app.id);
    _saving = true;
    HapticFeedback.mediumImpact();
    try {
      if (!await host.setPins(next)) throw StateError('pins');
      if (!mounted) return;
      setState(() => _pins = next);
    } catch (_) {
      _tip('无法保存桌面布局');
    } finally {
      _saving = false;
    }
  }

  Future<void> _run(Future<bool> Function() operation,
      [String? failure]) async {
    if (_busy) return;
    _busy = true;
    HapticFeedback.lightImpact();
    try {
      if (!await operation()) _tip(failure ?? '系统暂时无法执行此操作');
    } catch (_) {
      _tip(failure ?? '此功能暂不可用');
    } finally {
      _busy = false;
    }
  }

  void _action(String name) {
    if (name == 'osSettings' || name == 'display' || name == 'sound') {
      unawaited(_osSettings(initial: name));
    } else {
      _run(() => host.action(name));
    }
  }

  void _select(int index, {double velocity = 0}) {
    if (index == _index && _page.value == index && !_page.isAnimating) return;
    if (index != 1 && _homeHandoff != null) _restoreHome();
    if (index != 2) FocusManager.instance.primaryFocus?.unfocus();
    if (index != _index) HapticFeedback.selectionClick();
    if (index != 0 && _index == 0) _clearNetworkName();
    setState(() => _index = index);
    _syncAudio();
    _shadeRetry?.cancel();
    if (index == 0) _sync();
    if (_pulse?.isActive == true) _scheduleSnapshot();
    void completed() {
      if (!mounted || _index != index || _page.value != index) return;
      if (index != 2 && _query.text.isNotEmpty) _query.clear();
      if (index == 1) _warmDrawerIcons();
    }

    final diff = index - _page.value;
    if (MediaQuery.disableAnimationsOf(context) || diff.abs() < .001) {
      _page.value = index.toDouble();
      completed();
    } else {
      final range = _page.value > 1 || index == 2
          ? _LauncherMotion.range(MediaQuery.sizeOf(context).height)
          : MediaQuery.sizeOf(context).height * .55;
      final (duration, curve) = _LauncherMotion.settle(
          diff.abs(), -velocity * diff.sign / range, _save);
      _page
          .animateTo(index.toDouble(), duration: duration, curve: curve)
          .then((_) => completed());
    }
  }

  void _dragBy(double dy) {
    if (_androidCenter &&
        _index == 1 &&
        _page.value == 1 &&
        (_pull > 0 || dy > 0)) {
      _pull = math.max(0, _pull + dy);
      return;
    }
    final height = MediaQuery.sizeOf(context).height;
    final up = _page.value > 1 || (_page.value == 1 && dy < 0);
    final distance = up ? _LauncherMotion.range(height) : height * .55;
    _page.value = (_page.value - dy / distance)
        .clamp(_index == 2 ? 1.0 : 0.0, _index == 0 ? 1.0 : 2.0);
  }

  void _releasePage(double velocity) {
    if (_pull > 0 && _index == 1 && _androidCenter) {
      final reveal = velocity > 420 || _pull >= 56 && velocity > -240;
      _pull = 0;
      if (reveal) unawaited(_showAndroidCenter());
      return;
    }
    final value = _page.value;
    final goal = velocity.abs() > (value > 1 ? 900 : 420)
        ? (velocity < 0 ? value.ceil() : value.floor())
        : value.round();
    _select(goal.clamp(0, 2), velocity: velocity);
  }

  Future<void> _showAndroidCenter() async {
    try {
      if (await host.action('quickSettings')) return;
    } on Exception {
      // An unavailable system panel must not make the pull gesture unusable.
    }
    if (!mounted || _index != 1 || _ultra) return;
    _select(0);
  }

  Rect _bounds(BuildContext context) {
    final box = context.findRenderObject() as RenderBox;
    return box.localToGlobal(Offset.zero) & box.size;
  }

  FutureOr<Uint8List?> _loadIcon(String id) {
    final cached = _icons[id];
    if (cached != null) return cached;
    late final Future<Uint8List?> pending;
    pending = Future<Uint8List?>.microtask(() => host.icon(id))
        .onError((_, __) => null)
        .then((bytes) {
      // Package replacement or a memory warning may have invalidated the
      // request while Android was rendering the icon.
      if (!mounted || !identical(_icons[id], pending)) return null;
      if (bytes == null || bytes.isEmpty) {
        _icons.remove(id);
        return null;
      }
      _icons[id] = bytes;
      return bytes;
    });
    return _icons[id] = pending;
  }

  ImageProvider _iconProvider(Uint8List bytes) =>
      ResizeImage.resizeIfNeeded(140, null, MemoryImage(bytes));

  void _cancelIconWarmup() {
    _iconWarmup?.cancel();
    _iconWarmup = null;
  }

  void _warmDrawerIcons() {
    _cancelIconWarmup();
    if (!Platform.isAndroid || _floating || conservePower(_info)) return;
    final apps =
        _apps.take(12).where((app) => !_pins.contains(app.id)).take(8).iterator;
    late Timer timer;
    bool idle() =>
        mounted &&
        identical(timer, _iconWarmup) &&
        WidgetsBinding.instance.lifecycleState == AppLifecycleState.resumed &&
        !_inventoryDirty &&
        !_inConversation &&
        !_editing &&
        !_busy &&
        !_page.isAnimating &&
        _page.value == 1 &&
        _index == 1 &&
        _tab == 1 &&
        !conservePower(_info);

    // Serialize small batches instead of competing with the first gesture,
    // the wallpaper decode, or pinned icons for both native worker threads.
    Future<void> next() async {
      if (!idle() || !apps.moveNext()) return;
      final bytes = await _loadIcon(apps.current.id);
      if (!idle()) return;
      if (bytes != null) {
        await precacheImage(_iconProvider(bytes), context, onError: (_, __) {});
      }
      if (idle()) {
        _iconWarmup = timer = Timer(const Duration(milliseconds: 90), next);
      }
    }

    _iconWarmup = timer = Timer(const Duration(milliseconds: 650), next);
  }

  // Keep the tint outside SafeArea so the clock and the page share one
  // background. Tying it to the drag also handles an interrupted swipe.
  static final _shadeBlur = ImageFilter.blur(sigmaX: 10, sigmaY: 10);

  Widget _tintPage({bool overPortrait = false}) {
    final drawer = _page.value > 1;
    final distance = (_page.value - 1).abs();
    final progress = drawer ? _LauncherMotion.scrim(distance) : distance;
    final glass = !drawer && distance > 0 && _tab == 1 && !conservePower(_info);
    final panel = drawer
        ? _LauncherMotion.surface(MediaQuery.platformBrightnessOf(context))
        : glass
            ? const Color(0x97102035)
            : const Color(0xf1101723);
    final header = overPortrait
        ? const Color(0x00061529)
        : _tab == 1
            ? const Color(0x33061529)
            : const Color(0xf4101723);
    final tint = DecoratedBox(
      key: const Key('page-tint'),
      decoration: BoxDecoration(
        gradient: LinearGradient(
          begin: Alignment.topCenter,
          end: const FractionalOffset(.5, .16),
          colors: [
            Color.lerp(header, panel, progress)!,
            Color.lerp(
                _tab == 1 ? const Color(0x00061529) : header, panel, progress)!,
          ],
        ),
      ),
    );
    if (!glass) return tint;
    // One clipped filter over a stationary scene, never one per control.
    // Leave the dock's own refraction and the app drawer out of this pass.
    return Stack(fit: StackFit.expand, children: [
      FractionallySizedBox(
        alignment: Alignment.topCenter,
        heightFactor: progress,
        child: ClipRect(
            child: BackdropFilter(
          key: const Key('shade-frost'),
          filter: _shadeBlur,
          child: const SizedBox.expand(),
        )),
      ),
      tint
    ]);
  }

  @override
  Widget build(BuildContext context) {
    if (_guideCover) return const ColoredBox(color: Colors.black);
    final keyboard = MediaQuery.viewInsetsOf(context).bottom > 0;
    return JimiSystemBars(
      backgroundBrightness: Brightness.dark,
      transparentNavigation: true,
      child: _ultra
          ? _essentialHome()
          : _floating
              ? const SizedBox.expand()
              : PopScope(
                  canPop: !_launchingAnime &&
                      _index == 1 &&
                      _tab == 1 &&
                      (widget.assistant || _info['home'] == false),
                  onPopInvokedWithResult: (popped, _) {
                    if (popped) return;
                    if (_launchingAnime) {
                      _cancelLaunch();
                    } else if (_index != 1) {
                      _select(1);
                    } else if (_videoOrigin != null) {
                      _closeVideos();
                    } else if (_tab != 1 &&
                        _panelKey.currentState?.back() != true) {
                      _openTab(1);
                    }
                  },
                  child: Scaffold(
                    backgroundColor: Colors.transparent,
                    resizeToAvoidBottomInset: _tab != 1 && _index == 1,
                    body: GestureDetector(
                      behavior: HitTestBehavior.opaque,
                      onVerticalDragDown: (d) {
                        // Reserve only the real system gesture edge. Above
                        // the edge the drawer still follows the same finger.
                        final edge = math.max(
                            MediaQuery.systemGestureInsetsOf(context).bottom,
                            MediaQuery.viewPaddingOf(context).bottom);
                        _systemSwipe = _index == 1 &&
                            _tab == 1 &&
                            _page.value == 1 &&
                            d.globalPosition.dy >=
                                MediaQuery.sizeOf(context).height - edge;
                        if (_systemSwipe) {
                          _handoffHome();
                        } else if (_homeHandoff != null) {
                          _restoreHome();
                        }
                      },
                      onVerticalDragStart: (_) {
                        if (_systemSwipe) return;
                        _pull = 0;
                        _page.stop();
                      },
                      onVerticalDragUpdate: (d) {
                        if (!_systemSwipe) _dragBy(d.delta.dy);
                      },
                      onVerticalDragEnd: (d) {
                        if (!_systemSwipe) _releasePage(d.primaryVelocity ?? 0);
                      },
                      onVerticalDragCancel: () {
                        _pull = 0;
                        if (!_systemSwipe && !_page.isAnimating)
                          _select(_index);
                      },
                      child: ValueListenableBuilder<String>(
                        valueListenable: _character,
                        builder: (context, value, _) =>
                            _scene(context, value == 'anime', keyboard),
                      ),
                    ),
                  ),
                ),
    );
  }

  Widget _wallpaper(bool illustrated) => RepaintBoundary(
        child: illustrated
            ? Stack(fit: StackFit.expand, children: [
                Image.asset('assets/dusk.png',
                    package: rigAssetPackage,
                    fit: BoxFit.cover,
                    filterQuality: FilterQuality.low),
                const DecoratedBox(
                    decoration: BoxDecoration(gradient: rigDuskGradient)),
              ])
            : const SizedBox.expand(child: CustomPaint(painter: Aurora())),
      );

  // Use identical bounds for the two planes so the actor, icons and dock
  // stay registered while a swipe is in progress. Only controls are inset.
  Widget _viewport(Widget child) => SafeArea(
      bottom: false,
      minimum: const EdgeInsets.only(top: 8),
      child: Center(
          child: ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: 590),
        child: ClipRect(child: child),
      )));

  Widget _scene(BuildContext context, bool illustrated, bool keyboard) {
    final art = illustrated && _tab == 1;
    final safeBottom = math.max(14.0, MediaQuery.viewPaddingOf(context).bottom);
    final extension = safeBottom + _dockTrackHeight + _dockPadding.vertical;
    final shared = art && _sharedArt == _frameSignature(context);
    final wallpaper = _wallpaper(illustrated);
    final sky = _ArtworkPlane(
      motion: _paintScene,
      sampleHeight: shared ? extension + _glassOverscan : null,
      child: Stack(fit: StackFit.expand, children: [
        wallpaper,
        if (art)
          const DecoratedBox(
              decoration: BoxDecoration(gradient: rigHeaderGradient)),
      ]),
    );
    final portrait = art
        ? _viewport(
            _homeLayout(true, bottomExtension: extension, shared: shared))
        : null;
    return LayoutBuilder(builder: (context, constraints) {
      final size = constraints.biggest;
      // Keep page widgets stable throughout a drag. A state update (apps,
      // telemetry, insets or preferences) creates a fresh layout and cache.
      final pages = <int, Widget>{};
      final height = math.min(size.height, extension + _glassOverscan);
      final travel =
          size.height - math.max(8.0, MediaQuery.paddingOf(context).top);
      final theme = GlassControlTheme(
          sampleScale: _save
              ? .30
              : conservePower(_info)
                  ? .34
                  : .50,
          specularStrength: _save ? .72 : 1,
          refraction: _save ? .60 : 1,
          tint: const Color(0xaa14263e));
      return AnimatedBuilder(
        animation: _page,
        builder: (context, _) {
          final position = _page.value;
          // Only the foreground icons recede. The wallpaper and illustration
          // remain in the same physical coordinates throughout a gesture.
          final top = size.height - height;
          final bright = position > 1.30 &&
              MediaQuery.platformBrightnessOf(context) == Brightness.light;
          return GlassScene(
            theme: position == 1
                ? theme
                : theme.copyWith(
                    sampleScale: position == 0 || position == 2
                        ? theme.sampleScale
                        : _save
                            ? .20
                            : .26,
                    enableRefraction: (position - 1).abs() * travel < 32),
            captureRegion: art || _tab != 1
                ? Rect.fromLTWH(0, top, size.width, height)
                : null,
            backdrop: Stack(fit: StackFit.expand, children: [
              sky,
              if (portrait != null) ...[
                // Keep the same physical anchors under the drawer, controls,
                // and system transitions. Only the active HOME accepts input.
                IgnorePointer(
                  ignoring: position != 1 || _index != 1,
                  child: ExcludeSemantics(
                    excluding: position != 1 || _index != 1,
                    child: TickerMode(enabled: position == 1, child: portrait),
                  ),
                ),
              ],
              IgnorePointer(child: _tintPage(overPortrait: art)),
            ]),
            child: JimiSystemBars(
                backgroundBrightness:
                    bright ? Brightness.light : Brightness.dark,
                transparentNavigation: true,
                child: _viewport(Stack(fit: StackFit.expand, children: [
                  for (final i in const [1, 0, 2])
                    if ((i - position).abs() < 1 || i == _index)
                      _slide(
                          i,
                          position,
                          SafeArea(
                            top: false,
                            left: false,
                            right: false,
                            minimum: const EdgeInsets.only(bottom: 14),
                            child: pages.putIfAbsent(
                                i, () => _route(i, art, keyboard)),
                          )),
                ]))),
          );
        },
      );
    });
  }

  Widget _slide(int i, double position, Widget child) {
    final p = (position - 1).abs();
    final drawer = i == 2;
    final reduced = MediaQuery.disableAnimationsOf(context);
    final active = i == _index && (i != 1 || position == 1);
    final height = MediaQuery.sizeOf(context).height;
    final range = _LauncherMotion.range(height);
    final front = RepaintBoundary(child: child);
    final Widget surface;
    if (i == 1) {
      final left = 1 - _LauncherMotion.workspace(p);
      surface = Opacity(
          opacity: 1 - left,
          child: Transform.translate(
              offset:
                  Offset(0, reduced ? 0 : (position > 1 ? -1 : 1) * 9 * left),
              child: Transform.scale(
                  scale: reduced ? 1 : 1 - .028 * left, child: front)));
    } else if (drawer) {
      // The icons follow the finger over a short path instead of the full
      // display height. Keep the grid mounted until its drag actually ends.
      surface = Transform.translate(
          offset: Offset(0, reduced ? 0 : range * (1 - p)),
          child: Opacity(opacity: _LauncherMotion.grid(p), child: front));
    } else {
      surface = FractionalTranslation(
          translation: Offset(0, reduced ? 0 : -position),
          child: ClipRRect(
              clipBehavior: position == 0 ? Clip.none : Clip.hardEdge,
              borderRadius:
                  const BorderRadius.vertical(bottom: Radius.circular(30)),
              child: ColoredBox(
                  color: Color.lerp(
                      const Color(0x00101723),
                      const Color(0xef101723),
                      _LauncherMotion.phase(position, 0, .4))!,
                  child: front)));
    }
    return IgnorePointer(
        key: ValueKey(i),
        ignoring: !active,
        child: ExcludeSemantics(
            excluding: !active,
            child: TickerMode(enabled: i == position, child: surface)));
  }

  // Only animate the entering page. Don't keep a second conversation alive
  // under HOME or move the portrait and the navigation bar with the list.
  Widget _enterTab(Widget child) {
    if (_tab == 1 && _videoOrigin == null) return child;
    final side = _videoOrigin != null ? -1 : _tab;
    return TweenAnimationBuilder<double>(
      key: ValueKey(side),
      tween: Tween(begin: 0, end: 1),
      duration: MediaQuery.disableAnimationsOf(context)
          ? Duration.zero
          : Duration(milliseconds: _save ? 160 : 235),
      curve: Curves.easeOutCubic,
      child: child,
      builder: (_, t, page) => Opacity(
          opacity: t,
          child: Transform.translate(
              offset: Offset((side == 2 ? 24 : -24) * (1 - t), 0),
              child: page)),
    );
  }

  Widget _route(int i, bool art, bool keyboard) => switch (i) {
        0 => Column(children: [
            Expanded(child: _controls()),
            _dismissHandle(controls: true),
          ]),
        2 => _drawer(keyboard),
        _ => Column(children: [
            Expanded(
                child: _enterTab(_videoOrigin != null
                    ? _VideoShelf(
                        host: host,
                        cache: _videos,
                        onBack: _closeVideos,
                        onAccount: _account)
                    : _tab != 1
                        ? _Daily(
                            key: _panelKey,
                            host: host,
                            cache: _chatCache,
                            onShortcut: _openMedia,
                            chat: _tab == 2,
                            openAccount: _account)
                        : art
                            ? Align(
                                alignment: Alignment.bottomCenter,
                                child: Padding(
                                  padding: const EdgeInsets.symmetric(
                                      horizontal: 24),
                                  child: _pinnedApps(),
                                ))
                            : _homeLayout(false))),
            if (_launchingAnime)
              const LinearProgressIndicator(minHeight: 2, color: _mint),
            if (!keyboard || _tab == 1)
              Listener(behavior: HitTestBehavior.opaque, child: _navigation()),
          ]),
      };
}
