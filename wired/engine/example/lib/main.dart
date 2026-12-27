import 'dart:async';
import 'dart:math' as math;

import 'package:engine_3d/engine_3d.dart';
import 'package:engine_3d/avatar.dart';
import 'package:engine_character/engine_character.dart';
import 'package:engine_performance/engine_performance.dart'
    show PhysicsModule, BehaviorModule;
import 'character_lab.dart';
import 'package:engine_core/engine_core.dart';
import 'package:engine_adaptive/engine_adaptive.dart';
import 'package:engine_adaptive/flutter.dart';
import 'package:engine_cache/engine_cache.dart';
import 'package:engine_database/engine_database.dart';
import 'package:engine_network/engine_network.dart';
import 'package:engine_network_android/engine_network_android.dart';
import 'package:engine_resources/engine_resources.dart';
import 'package:engine_scheduler/engine_scheduler.dart';
import 'package:engine_motion/engine_motion.dart';
import 'package:engine_media/engine_media.dart';
import 'package:engine_media_android/engine_media_android.dart';
import 'package:engine_interop/engine_interop.dart';
import 'package:engine_interop/nearby_friends.dart';
import 'package:engine_interop_android/engine_interop_android.dart';
import 'package:engine_vault/engine_vault.dart';
import 'package:engine_vault_android/engine_vault_android.dart';
import 'package:engine_usage/engine_usage.dart';
import 'package:engine_usage_android/engine_usage_android.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import 'engine_manual.dart';
import 'demo_link.dart';
import 'nearby.dart';
import 'gallery.dart';
import 'model_panel.dart';
import 'playground.dart';
import 'glass_chrome.dart';
import 'glass_workbench.dart';
import 'lab_art.dart';
import 'media_panel.dart';
import 'runtime_scope.dart';
import 'optics_lab.dart';
import 'usage_screen.dart';
import 'vault_panel.dart';
import 'vault_demo_login.dart';

Future<void> main() async {
  WidgetsFlutterBinding.ensureInitialized();
  unawaited(SystemChrome.setEnabledSystemUIMode(SystemUiMode.edgeToEdge));
  runApp(AcceptanceHost(engine: await startAcceptanceEngine()));
}

/// Startup composition for the independent acceptance app. An embedding host
/// can register another implementation under any of the public capabilities.
Future<EngineCore> startAcceptanceEngine({
  EngineModule? vaultModule,
  EngineModule? motionModule,
  EngineModule? mediaModule,
  EngineModule? databaseModule,
  EngineModule? networkModule,
  bool monitorNetwork = false,
  EngineModule? cacheModule,
  EngineModule? schedulerModule,
  EngineModule? adaptiveModule,
  EngineModule? modelModule,
  EngineModule? avatarModule,
  EngineModule? behaviorModule,
  EngineModule? physicsModule,
  EngineModule? dataModule,
  EngineModule? interopModule,
}) async {
  final engine =
      EngineCore()
        ..register(modelModule ?? ModelModule())
        ..register(physicsModule ?? PhysicsModule())
        ..register(behaviorModule ?? BehaviorModule())
        ..register(avatarModule ?? AvatarModule())
        ..register(CharacterModule())
        ..register(
          vaultModule ?? VaultModule(adapter: const AndroidVaultAdapter()),
        )
        ..register(
          interopModule ??
              InteropModule(
                transports: {
                  bluetooth: AndroidInteropAdapter(),
                  practice: PracticeLink(),
                },
              ),
        )
        ..register(motionModule ?? CardMotionModule())
        ..register(databaseModule ?? DatabaseModule())
        ..register(networkModule ?? NetworkModule())
        ..register(cacheModule ?? CacheModule())
        ..register(schedulerModule ?? SchedulerModule())
        ..register(adaptiveModule ?? AdaptiveModule(createSource: FlutterBudgetSource.new))
        ..register(ResourceModule())
        ..register(
          mediaModule ?? MediaModule(createBackend: AndroidMediaBackend.new),
        )
        ..register(
          dataModule ?? EngineUsageModule(adapter: const AndroidUsageAdapter()),
        );
  if (monitorNetwork) engine.register(AndroidNetworkModule());
  await engine.start();
  return engine;
}

/// The feature destinations and their back hierarchy belong to this host.
enum LabDestination {
  home,
  contour,
  photo,
  player,
  lyrics,
  usage,
  vault,
  nearby,
  optics,
  workbench,
  materialDetail,
  manual,
  gallery,
  galleryPhoto,
  model,
  character,
  playground,
  handbook,
}

const _tabs = [
  LabDestination.home,
  LabDestination.gallery,
  LabDestination.model,
  LabDestination.playground,
  LabDestination.handbook,
];
const _tabTargets = {
  ..._tabs,
  LabDestination.galleryPhoto,
  LabDestination.character,
};

LabDestination? _parentOf(LabDestination destination) => switch (destination) {
  LabDestination.home => null,
  LabDestination.character => LabDestination.model,
  LabDestination.galleryPhoto => LabDestination.gallery,
  LabDestination.lyrics => LabDestination.player,
  LabDestination.workbench => LabDestination.optics,
  LabDestination.materialDetail => LabDestination.workbench,
  _ => LabDestination.home,
};

SystemUiOverlayStyle labOverlayStyle({required bool darkBackdrop}) =>
    (darkBackdrop ? SystemUiOverlayStyle.light : SystemUiOverlayStyle.dark)
        .copyWith(
          statusBarColor: Colors.transparent,
          systemNavigationBarColor: Colors.transparent,
          systemNavigationBarDividerColor: Colors.transparent,
          systemNavigationBarContrastEnforced: false,
          systemStatusBarContrastEnforced: false,
        );

class AcceptanceHost extends StatefulWidget {
  AcceptanceHost({required this.engine, this.onSettled})
    : super(key: ObjectKey(engine));

  /// Owns a started engine for the lifetime of this acceptance window.
  final EngineCore engine;
  final ValueChanged<LabDestination>? onSettled;

  @override
  State<AcceptanceHost> createState() => _AcceptanceHostState();
}

class _AcceptanceHostState extends State<AcceptanceHost>
    with WidgetsBindingObserver {
  bool _windowReady = false;
  late final demoLogin = DemoLogin(widget.engine.service<SecureVault>());
  late final renderer = widget.engine.service<ModelRenderer>();
  late final transitions = widget.engine.service<MotionTransitions>();
  late final information = widget.engine.service<UsageInformation>();
  late final media = widget.engine.service<MediaPlayback>();
  late final jobs = widget.engine.service<WorkScheduler>();
  late final budget = widget.engine.service<AdaptiveBudget>();

  // This isolated guest namespace has no account store. Only test sessions
  // participate. Real applications must supply an authenticated relation lookup.
  late final friends = NearbyFriends(
    widget.engine.service<Interconnection>(),
    relationFor: (_) => PeerRelation.stranger,
  );

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted &&
          WidgetsBinding.instance.lifecycleState == AppLifecycleState.resumed &&
          demoLogin.value == DemoAuth.waiting)
        unawaited(demoLogin.restore());
    });
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state != AppLifecycleState.inactive) {
      unawaited(media.setForeground(state == AppLifecycleState.resumed));
    }
    if (state == AppLifecycleState.resumed &&
        (demoLogin.value == DemoAuth.waiting ||
            demoLogin.value == DemoAuth.unavailable)) {
      unawaited(demoLogin.restore());
    }
    if (state == AppLifecycleState.hidden ||
        state == AppLifecycleState.paused ||
        state == AppLifecycleState.detached) {
      unawaited(friends.link.close());
    }
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    demoLogin.dispose();
    unawaited(friends.dispose());
    unawaited(widget.engine.stop());
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => MaterialApp(
    debugShowCheckedModeBanner: false,
    title: 'wired',
    builder: (_, child) => StreamBuilder<BudgetState>(
      stream: budget.changes,
      initialData: budget.state,
      builder: (_, snapshot) => RuntimeScope(
        engine: widget.engine,
        state: snapshot.requireData,
        child: child!,
      ),
    ),
    theme: ThemeData(
      colorScheme: ColorScheme.fromSeed(seedColor: const Color(0xFF4460AA)),
      fontFamily: 'Roboto',
      scaffoldBackgroundColor: const Color(0xFFE5EDF6),
      splashFactory: NoSplash.splashFactory,
      dividerColor: const Color(0x24384971),
    ),
    home: MotionHost<LabDestination>(
      rebuildOnTick: false,
      transitions: transitions,
      initial: LabDestination.home,
      parentOf: _parentOf,
      onSettled: widget.onSettled,
      builder: (context, flow) {
        // Android can attach Flutter before delivering its initial window
        // metrics. Wait on the first frame only, preserving visited tabs if a
        // later resize momentarily reports zero.
        final size = MediaQuery.sizeOf(context);
        if (!_windowReady) {
          if (size.isEmpty) return const SizedBox.shrink();
          _windowReady = true;
        }
        final target = flow.value.target;
        final moving = flow.value.phase != MotionPhase.idle;
        if (jobs.interacting != moving) jobs.setInteracting(moving);
        final dark = const {
          LabDestination.model,
          LabDestination.character,
          LabDestination.galleryPhoto,
          LabDestination.photo,
          LabDestination.player,
          LabDestination.lyrics,
          LabDestination.optics,
          LabDestination.workbench,
          LabDestination.materialDetail,
        }.contains(target);
        return AnnotatedRegion<SystemUiOverlayStyle>(
          value: labOverlayStyle(darkBackdrop: dark),
          child: PopScope<Object?>(
            canPop:
                !flow.canGoBack && flow.value.weight(LabDestination.home) == 1,
            onPopInvokedWithResult: (didPop, _) {
              if (!didPop) flow.back();
            },
            child: Scaffold(
              body: RepaintBoundary(
                key: const ValueKey('acceptance-frame'),
                child: Stack(
                  fit: StackFit.expand,
                  children: [
                    _TabShell(
                      flow: flow,
                      renderer: renderer,
                      home: Stack(
                        fit: StackFit.expand,
                        children: [
                          TideScene(
                            panHeader: true,
                            child: LayoutBuilder(
                              builder: (context, constraints) {
                                final insets = MediaQuery.paddingOf(context);
                                final layout = _DeckLayout(
                                  constraints.biggest,
                                  insets,
                                );
                                return Stack(
                                  fit: StackFit.expand,
                                  children: [
                                    MotionGroup<LabDestination>(
                                      flow: flow,
                                      visibleAt: _tabTargets,
                                      child: Stack(
                                        children: [
                                          Positioned(
                                            top: insets.top,
                                            left: layout.left,
                                            right: layout.right,
                                            child: DeckHeader(
                                              nearby: NearbyButton(
                                                link: friends.link,
                                                onPressed:
                                                    () => flow.to(
                                                      LabDestination.nearby,
                                                    ),
                                              ),
                                              onVault:
                                                  () => flow.to(
                                                    LabDestination.vault,
                                                  ),
                                              onManual:
                                                  () => flow.to(
                                                    LabDestination.manual,
                                                  ),
                                              onUsage:
                                                  () => flow.to(
                                                    LabDestination.usage,
                                                  ),
                                            ),
                                          ),
                                          Positioned.fromRect(
                                            rect: layout.lens,
                                            child: OpticsTile(
                                              onOpen:
                                                  () => flow.to(
                                                    LabDestination.optics,
                                                  ),
                                            ),
                                          ),
                                        ],
                                      ),
                                    ),
                                    MotionGroup<LabDestination>(
                                      flow: flow,
                                      visibleAt: const {
                                        ..._tabTargets,
                                        LabDestination.contour,
                                      },
                                      child: SharedCardStage.controlled(
                                        binding: flow.bind(const [
                                          LabDestination.home,
                                          LabDestination.contour,
                                        ]),
                                        openLabel: '展开等高线',
                                        collapsedRect: (_) => layout.contour,
                                        title: const Text(
                                          '等高线',
                                          key: ValueKey('sample-title'),
                                          maxLines: 1,
                                        ),
                                        glass: true,
                                        glassTint: const Color(0x34D7E8FF),
                                        color: const Color(0xFFEBF2FC),
                                        collapsedRadius: 28,
                                        collapsedTitlePadding:
                                            EdgeInsets.fromLTRB(
                                              18,
                                              layout.contour.height * .5,
                                              12,
                                              0,
                                            ),
                                        expandedTitlePadding:
                                            EdgeInsets.fromLTRB(
                                              insets.left + 22,
                                              insets.top + 56,
                                              insets.right + 22,
                                              0,
                                            ),
                                        collapsedTitleStyle: const TextStyle(
                                          color: chromeInk,
                                          fontSize: 28,
                                          height: 1.15,
                                          fontWeight: FontWeight.w700,
                                        ),
                                        expandedTitleStyle: const TextStyle(
                                          color: chromeInk,
                                          fontSize: 41,
                                          height: 1.15,
                                          fontWeight: FontWeight.w700,
                                        ),
                                        collapsedBackdrop: const Stack(
                                          fit: StackFit.expand,
                                          children: [
                                            Positioned.fill(
                                              left: 88,
                                              child: ReliefArt(),
                                            ),
                                          ],
                                        ),
                                        expandedBackdrop: Stack(
                                          fit: StackFit.expand,
                                          children: [
                                            Positioned.fill(
                                              top: insets.top + 92,
                                              bottom: insets.bottom + 45,
                                              child: const ReliefArt(),
                                            ),
                                          ],
                                        ),
                                        collapsedContent: const _ContourTile(),
                                        detailContent: _ContourDetail(
                                          close: flow.back,
                                        ),
                                      ),
                                    ),
                                    MotionGroup<LabDestination>(
                                      flow: flow,
                                      visibleAt: const {
                                        ..._tabTargets,
                                        LabDestination.photo,
                                      },
                                      child: _FeaturedPhoto(
                                        flow: flow,
                                        layout: layout,
                                        insets: insets,
                                      ),
                                    ),
                                    MotionGroup<LabDestination>(
                                      flow: flow,
                                      visibleAt: const {
                                        ..._tabTargets,
                                        LabDestination.player,
                                        LabDestination.lyrics,
                                      },
                                      child: MediaPanel(
                                        media: media,
                                        binding: flow.bind(const [
                                          LabDestination.home,
                                          LabDestination.player,
                                          LabDestination.lyrics,
                                        ]),
                                        artwork: const CoastSleeve(),
                                        previewTitle: '慢海岸',
                                        previewLines: const [
                                          '潮声沿着堤岸走',
                                          '把暮色留在身后',
                                          '一束余光浮在水面',
                                          '静静向远方漂流',
                                          '等海风掠过指尖',
                                          '再听一遍，慢海岸',
                                        ],
                                      ),
                                    ),
                                  ],
                                );
                              },
                            ),
                          ),
                          MotionPageLayer<LabDestination>(
                            flow: flow,
                            destination: LabDestination.nearby,
                            builder:
                                (_) => NearbyScreen(
                                  friends: friends,
                                  onBack: flow.back,
                                ),
                          ),
                          MotionPageLayer<LabDestination>(
                            flow: flow,
                            destination: LabDestination.vault,
                            builder:
                                (_) => VaultPanel(
                                  vault: widget.engine.service<SecureVault>(),
                                  loginDemo: DemoLoginCard(login: demoLogin),
                                  onBack: flow.back,
                                ),
                          ),
                          MotionPageLayer<LabDestination>(
                            flow: flow,
                            destination: LabDestination.usage,
                            builder:
                                (_) => UsageScreen(
                                  information: information,
                                  active: target == LabDestination.usage,
                                  onBack: flow.back,
                                ),
                          ),
                          MotionPageLayer<LabDestination>(
                            flow: flow,
                            destination: LabDestination.manual,
                            builder: (_) => EngineManual(onBack: flow.back),
                          ),
                          // Keep each parent mounted under its children. One flow
                          // owns back/retarget; only the selected depth receives input.
                          MotionPageLayer<LabDestination>(
                            flow: flow,
                            destination: LabDestination.optics,
                            retainedFor: const {
                              LabDestination.workbench,
                              LabDestination.materialDetail,
                            },
                            builder:
                                (_) => OpticsLab(
                                  onBack: flow.back,
                                  onWorkbench:
                                      () => flow.to(LabDestination.workbench),
                                ),
                          ),
                          MotionPageLayer<LabDestination>(
                            flow: flow,
                            destination: LabDestination.workbench,
                            retainedFor: const {LabDestination.materialDetail},
                            builder:
                                (_) => GlassWorkbench(
                                  onBack: flow.back,
                                  onInspect:
                                      () => flow.to(
                                        LabDestination.materialDetail,
                                      ),
                                ),
                          ),
                          MotionPageLayer<LabDestination>(
                            flow: flow,
                            destination: LabDestination.materialDetail,
                            builder: (_) => WorkbenchDetail(onBack: flow.back),
                          ),
                        ],
                      ),
                    ),
                    MotionPageLayer<LabDestination>(
                      flow: flow,
                      destination: LabDestination.character,
                      builder:
                          (_) => CharacterLab(
                            service: widget.engine.service<CharacterService>(),
                            onBack: flow.back,
                          ),
                    ),
                    NearbyPrompt(friends: friends),
                  ],
                ),
              ),
            ),
          ),
        );
      },
    ),
  );
}

/// Rectangles are local to the full screen. Insets only affect controls and
/// thumbnail slots. Every expanded surface still uses the whole stage.
class _DeckLayout {
  _DeckLayout(Size size, EdgeInsets safe) {
    final maxWidth = math.min(
      820.0,
      math.max(2.0, size.width - safe.horizontal - 28),
    );
    left = safe.left + (size.width - safe.horizontal - maxWidth) / 2;
    right = size.width - left - maxWidth;
    final top = safe.top + 60;
    final usable = math.max(48.0, size.height - safe.bottom - 172 - top);
    final wide = size.width > size.height && maxWidth > 520;
    if (wide) {
      final gap = math.min(10.0, maxWidth * .025);
      final unit = (maxWidth - gap * 2) / 10;
      contour = Rect.fromLTWH(left, top, unit * 4, usable);
      photo = Rect.fromLTWH(contour.right + gap, top, unit * 3, usable);
      lens = Rect.fromLTWH(photo.right + gap, top, unit * 3, usable);
    } else {
      const gap = 11.0;
      final first = math.max(30.0, (usable - gap) * .49);
      final second = math.max(24.0, usable - gap - first);
      final tileWidth = math.max(1.0, (maxWidth - gap) / 2);
      contour = Rect.fromLTWH(left, top, maxWidth, first);
      photo = Rect.fromLTWH(left, contour.bottom + gap, tileWidth, second);
      lens = Rect.fromLTWH(photo.right + gap, photo.top, tileWidth, second);
    }
  }
  late final double left, right;
  late final Rect contour, photo, lens;
}

const _label = TextStyle(
  fontSize: 14,
  fontWeight: FontWeight.w600,
  color: chromeMuted,
  height: 1.3,
);

class _ContourTile extends StatelessWidget {
  const _ContourTile();
  @override
  Widget build(BuildContext context) => Stack(
    fit: StackFit.expand,
    children: [
      const Positioned(top: 14, left: 18, child: Text('卡片展开', style: _label)),
      if (!MediaQuery.highContrastOf(context))
        Positioned(
          top: 12,
          right: 12,
          child: const Padding(
            padding: EdgeInsets.all(7),
            child: Icon(Icons.north_east_rounded, size: 21, color: chromeInk),
          ),
        ),
    ],
  );
}

class _ContourDetail extends StatelessWidget {
  const _ContourDetail({required this.close});
  final VoidCallback close;
  @override
  Widget build(BuildContext context) {
    final pad = MediaQuery.paddingOf(context);
    return Stack(
      fit: StackFit.expand,
      children: [
        Positioned(
          top: pad.top + 5,
          right: pad.right + 12,
          child: GlassAction(
            key: const ValueKey('detail-close'),
            icon: Icons.close_rounded,
            hint: '收回卡片',
            onPressed: close,
          ),
        ),
        Positioned(
          left: pad.left + 22,
          right: pad.right + 22,
          bottom: pad.bottom + 14,
          child: const Text(
            '下拖手柄可收回；轻拖松手可取消。',
            style: TextStyle(color: chromeInk, fontSize: 15),
          ),
        ),
      ],
    );
  }
}

class _FeaturedPhoto extends StatefulWidget {
  const _FeaturedPhoto({
    required this.flow,
    required this.layout,
    required this.insets,
  });
  final MotionFlow<LabDestination> flow;
  final _DeckLayout layout;
  final EdgeInsets insets;
  @override
  State<_FeaturedPhoto> createState() => _FeaturedPhotoState();
}

class _FeaturedPhotoState extends State<_FeaturedPhoto> {
  int current = 0;
  @override
  Widget build(BuildContext context) {
    final flow = widget.flow;
    final layout = widget.layout;
    final insets = widget.insets;
    final picture = galleryPhotos[current];
    return EdgeReturnStage.controlled(
      binding: flow.bind(const [LabDestination.home, LabDestination.photo]),
      openLabel: '展开照片',
      collapsedRect: (_) => layout.photo,
      media: Image.asset(
        picture.asset,
        key: const ValueKey('photo-media'),
        fit: BoxFit.cover,
        alignment: Alignment.center,
        gaplessPlayback: true,
        cacheWidth: picture.aspectRatio == 1 ? 1600 : null,
      ),
      title: Text(
        picture.title,
        key: const ValueKey('photo-title'),
        maxLines: 1,
      ),
      collapsedTitlePadding: EdgeInsets.fromLTRB(
        14,
        layout.photo.height < 120 ? 8 : 14,
        14,
        0,
      ),
      expandedTitlePadding: EdgeInsets.fromLTRB(
        insets.left + 22,
        insets.top + 60,
        insets.right + 22,
        0,
      ),
      collapsedTitleStyle: const TextStyle(
        color: Colors.white,
        fontSize: 21,
        shadows: [Shadow(color: Colors.black54, blurRadius: 8)],
        fontWeight: FontWeight.w600,
        height: 1.15,
      ),
      expandedTitleStyle: const TextStyle(
        color: Colors.white,
        fontSize: 36,
        shadows: [Shadow(color: Colors.black54, blurRadius: 12)],
        fontWeight: FontWeight.w700,
        height: 1.15,
      ),
      color: Colors.black,
      collapsedContent: const _PhotoTile(),
      detailContent: _PhotoDetail(
        close: flow.back,
        openAlbum: () => flow.to(LabDestination.gallery),
        selected: current,
        select: (i) => setState(() => current = i),
      ),
    );
  }
}

class _PhotoTile extends StatelessWidget {
  const _PhotoTile();
  @override
  Widget build(BuildContext context) => const Stack(
    fit: StackFit.expand,
    children: [
      Align(
        alignment: Alignment.bottomCenter,
        child: DecoratedBox(
          decoration: BoxDecoration(
            gradient: LinearGradient(
              begin: Alignment.topCenter,
              end: Alignment.bottomCenter,
              colors: [Colors.transparent, Color(0xCC000000)],
            ),
          ),
          child: Padding(
            padding: EdgeInsets.fromLTRB(14, 20, 10, 14),
            child: Row(
              children: [
                Icon(Icons.swipe_right_rounded, size: 16, color: Colors.white),
                SizedBox(width: 5),
                Flexible(
                  child: Text(
                    '精选摄影',
                    style: TextStyle(
                      fontSize: 14,
                      color: Colors.white,
                      fontWeight: FontWeight.w600,
                    ),
                  ),
                ),
              ],
            ),
          ),
        ),
      ),
    ],
  );
}

class _PhotoDetail extends StatelessWidget {
  const _PhotoDetail({
    required this.close,
    required this.openAlbum,
    required this.selected,
    required this.select,
  });
  final VoidCallback close, openAlbum;
  final int selected;
  final ValueChanged<int> select;
  @override
  Widget build(BuildContext context) {
    final pad = MediaQuery.paddingOf(context);
    return Stack(
      fit: StackFit.expand,
      children: [
        Positioned(
          right: pad.right + 12,
          top: pad.top + 5,
          child: GlassAction(
            key: const ValueKey('photo-close'),
            icon: Icons.close_rounded,
            hint: '收回照片',
            dark: true,
            onPressed: close,
          ),
        ),
        Positioned(
          left: 0,
          right: 0,
          bottom: 0,
          child: DecoratedBox(
            decoration: const BoxDecoration(
              gradient: LinearGradient(
                begin: Alignment.topCenter,
                end: Alignment.bottomCenter,
                colors: [Colors.transparent, Color(0xC0000510)],
              ),
            ),
            child: Padding(
              padding: EdgeInsets.fromLTRB(
                pad.left + 16,
                22,
                pad.right + 16,
                pad.bottom + 14,
              ),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  Row(
                    children: [
                      const Expanded(
                        child: Text(
                          '左缘滑回',
                          style: TextStyle(color: Colors.white, fontSize: 14),
                        ),
                      ),
                      GlassAction(
                        key: const ValueKey('featured-more'),
                        icon: Icons.photo_library_outlined,
                        label: '浏览相册',
                        dark: true,
                        onPressed: openAlbum,
                      ),
                    ],
                  ),
                  const SizedBox(height: 8),
                  SizedBox(
                    height: 62,
                    child: ListView.separated(
                      padding: const EdgeInsets.symmetric(horizontal: 3),
                      itemCount: galleryPhotos.length,
                      scrollDirection: Axis.horizontal,
                      separatorBuilder: (_, _) => const SizedBox(width: 8),
                      itemBuilder: (context, i) {
                        final photo = galleryPhotos[i];
                        return GlassControl(
                          key: ValueKey('featured-$i'),
                          semanticLabel: photo.title,
                          onPressed: () => select(i),
                          selected: i == selected,
                          radius: 15,
                          child: Container(
                            width: 52,
                            padding: const EdgeInsets.all(3),
                            decoration: BoxDecoration(
                              borderRadius: BorderRadius.circular(15),
                              border: Border.all(
                                width: 2,
                                color:
                                    i == selected
                                        ? Colors.white
                                        : Colors.transparent,
                              ),
                            ),
                            child: ClipRRect(
                              borderRadius: BorderRadius.circular(10),
                              child: Image.asset(
                                photo.asset,
                                cacheWidth: 135,
                                fit: BoxFit.cover,
                              ),
                            ),
                          ),
                        );
                      },
                    ),
                  ),
                ],
              ),
            ),
          ),
        ),
      ],
    );
  }
}

class _TabShell extends StatelessWidget {
  const _TabShell({
    required this.flow,
    required this.home,
    required this.renderer,
  });
  final MotionFlow<LabDestination> flow;
  final Widget home;
  final ModelRenderer renderer;
  @override
  Widget build(BuildContext context) {
    final safe = MediaQuery.paddingOf(context);
    final screen = MediaQuery.sizeOf(context);
    final keyboard = MediaQuery.viewInsetsOf(context).bottom > 0;
    final selected = _tabs.indexOf(flow.value.target);
    final roots =
        LabDestination.values
            .where((d) => !_tabTargets.contains(d) || d == LabDestination.home)
            .toSet();
    return GlassScene(
      key: const ValueKey('navigation-scene'),
      theme: lightGlass.copyWith(sampleScale: RuntimeScope.scaleOf(context)),
      captureRegion: Rect.fromLTRB(
        0,
        math.max(0, screen.height - safe.bottom - 138),
        screen.width,
        screen.height,
      ),
      backdrop: MotionTabStage<LabDestination>(
        flow: flow,
        pages: [
          MotionTabPage(destinations: roots, child: home),
          MotionTabPage(
            destinations: const {
              LabDestination.gallery,
              LabDestination.galleryPhoto,
            },
            child: GalleryPanel(
              onBack: flow.back,
              binding: flow.bind(const [
                LabDestination.gallery,
                LabDestination.galleryPhoto,
              ]),
            ),
          ),
          MotionTabPage(
            destinations: const {
              LabDestination.model,
              LabDestination.character,
            },
            child: ModelPanel(
              renderer: renderer,
              onAnimate: () => flow.to(LabDestination.character),
            ),
          ),
          MotionTabPage(
            destinations: const {LabDestination.playground},
            child: PlaygroundPanel(
              onGallery: () => flow.to(LabDestination.gallery),
            ),
          ),
          MotionTabPage(
            destinations: const {LabDestination.handbook},
            child: EngineManual(asTab: true, onBack: flow.back),
          ),
        ],
      ),
      child:
          keyboard
              ? const SizedBox.shrink()
              : MotionTabBarLayer<LabDestination>(
                flow: flow,
                visibleAt: _tabs.toSet(),
                child: Padding(
                  padding: EdgeInsets.only(
                    bottom: safe.bottom + 10,
                    left: safe.left + 14,
                    right: safe.right + 14,
                  ),
                  child: Align(
                    alignment: Alignment.bottomCenter,
                    child: ConstrainedBox(
                      constraints: const BoxConstraints(maxWidth: 510),
                      child: GlassBottomTabs(
                        key: const ValueKey('bottom-tabs'),
                        selectedIndex:
                            selected >= 0
                                ? selected
                                : (flow.value.target ==
                                        LabDestination.galleryPhoto
                                    ? 1
                                    : 0),
                        onSelected: (i) {
                          FocusManager.instance.primaryFocus?.unfocus();
                          flow.to(_tabs[i]);
                        },
                        items: const [
                          GlassTabItem(
                            key: ValueKey('tab-home'),
                            label: '动效',
                            icon: Icons.auto_awesome_outlined,
                            selectedIcon: Icons.auto_awesome,
                          ),
                          GlassTabItem(
                            key: ValueKey('tab-gallery'),
                            label: '相册',
                            icon: Icons.photo_library_outlined,
                            selectedIcon: Icons.photo_library,
                          ),
                          GlassTabItem(
                            key: ValueKey('tab-model'),
                            label: '3D',
                            icon: Icons.view_in_ar_rounded,
                            selectedIcon: Icons.view_in_ar_rounded,
                          ),
                          GlassTabItem(
                            key: ValueKey('tab-playground'),
                            label: '玩具箱',
                            icon: Icons.toys_outlined,
                            selectedIcon: Icons.toys,
                          ),
                          GlassTabItem(
                            key: ValueKey('tab-manual'),
                            label: '手册',
                            icon: Icons.menu_book_outlined,
                            selectedIcon: Icons.menu_book_rounded,
                          ),
                        ],
                      ),
                    ),
                  ),
                ),
              ),
    );
  }
}
