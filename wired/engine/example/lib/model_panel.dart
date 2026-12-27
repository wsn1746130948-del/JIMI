import 'dart:math' as math;
import 'package:engine_3d/engine_3d.dart';
import 'package:engine_motion/engine_motion.dart';
import 'package:flutter/material.dart';

import 'glass_chrome.dart';
import 'robot.dart';

class ModelPanel extends StatefulWidget {
  const ModelPanel({
    super.key,
    required this.renderer,
    this.onAnimate,
    this.atlas,
  });
  final ImageProvider? atlas;
  final VoidCallback? onAnimate;
  static const coast = ExactAssetImage('assets/model/dusk.webp');
  static final texture = MemoryImage(robotAtlas);
  final ModelRenderer renderer;
  @override
  State<ModelPanel> createState() => _ModelPanelState();
}

enum _Expression {
  smile('笑脸'),
  serious('严肃');

  const _Expression(this.label);
  final String label;
  Mesh get geometry => this == smile ? robotMesh : seriousRobotMesh;
}

class _ModelPanelState extends State<ModelPanel> {
  final full = ModelController(yaw: .20, pitch: .038, zoom: 1.03);
  final close = ModelController(
    yaw: .235,
    pitch: .055,
    zoom: 2.22,
    maxZoom: 3.65,
  );
  bool wire = false, portrait = true;
  _Expression _expression = _Expression.smile;
  ModelController get camera => portrait ? close : full;

  // Each expression and framing gets a stable Mesh identity for the renderer’s
  // visibility cache. All four views borrow one atlas while this tab is open.
  ImageStream? _stream;
  ImageInfo? _atlas;
  final _views = <(_Expression, bool), Mesh>{};
  bool _failed = false;
  late final _listener = ImageStreamListener(_loaded, onError: _loadError);

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    if (TickerMode.valuesOf(context).enabled) {
      if (_stream == null) _load();
    } else {
      // MotionTabStage retains visited panels offstage. Keep camera state
      // but return the borrowed texture once this tab is completely hidden.
      _release();
    }
  }

  void _load() {
    _stream?.removeListener(_listener);
    _failed = false;
    _stream = (widget.atlas ?? ModelPanel.texture).resolve(
      createLocalImageConfiguration(context),
    );
    _stream!.addListener(_listener);
  }

  void _loadError(Object error, StackTrace? stack) {
    if (mounted) setState(() => _failed = true);
  }

  void _loaded(ImageInfo info, bool synchronous) {
    if (!mounted || _stream == null) {
      info.dispose();
      return;
    }
    final old = _atlas;
    setState(() {
      _atlas = info;
      _views.clear();
      _failed = false;
    });
    if (old != null)
      WidgetsBinding.instance.addPostFrameCallback((_) => old.dispose());
  }

  Mesh? get _mesh {
    final atlas = _atlas;
    if (atlas == null) return null;
    return _views.putIfAbsent((_expression, portrait), () {
      final source = _expression.geometry;
      return Mesh(
        vertices: source.vertices,
        triangles: source.triangles,
        texCoords: source.texCoords,
        texture: atlas.image,
        lighting: MeshLighting.portrait,
        focus: portrait ? const Vec3(0, 5.50, .12) : source.focus,
        radius: portrait ? 1.92 : source.radius,
        groundY: source.groundY,
      );
    });
  }

  void _release() {
    _stream?.removeListener(_listener);
    _stream = null;
    _views.clear();
    _atlas?.dispose();
    _atlas = null;
  }

  @override
  void dispose() {
    _release();
    full.dispose();
    close.dispose();
    super.dispose();
  }

  Widget _choice(_Expression expression, double width) {
    final selected = expression == _expression;
    return SizedBox(
      width: width,
      height: 48,
      child: GlassControl(
        key: ValueKey('portrait-${expression.name}'),
        semanticLabel: expression.label,
        selected: selected,
        onPressed: () {
          if (!selected) setState(() => _expression = expression);
        },
        radius: 24,
        surfaceSize: Size(width, 40),
        tint: selected ? const Color(0xcce2f0ff) : const Color(0x501b3250),
        foregroundColor: selected ? const Color(0xff102643) : Colors.white,
        child: Center(
          child: Padding(
            padding: const EdgeInsets.symmetric(horizontal: 7),
            child: FittedBox(
              fit: BoxFit.scaleDown,
              child: Row(
                mainAxisSize: MainAxisSize.min,
                children: [
                  if (selected) ...[
                    const Icon(Icons.check_rounded, size: 16),
                    const SizedBox(width: 3),
                  ],
                  Text(
                    expression.label,
                    style: TextStyle(
                      fontSize: 15,
                      fontWeight: selected ? FontWeight.w700 : FontWeight.w500,
                    ),
                  ),
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }

  Widget _header() => LayoutBuilder(
    builder: (context, box) {
      final width = (box.maxWidth * .215).clamp(64.0, 84.0);
      final title = FittedBox(
        fit: BoxFit.scaleDown,
        child: Text(
          wire ? '线框视图' : '海岸机器人',
          style: const TextStyle(
            fontSize: 25,
            fontWeight: FontWeight.w700,
            color: Colors.white,
          ),
        ),
      );
      const hint = FittedBox(
        fit: BoxFit.scaleDown,
        child: Text(
          '单指旋转 · 双指缩放 · 双击复位',
          style: TextStyle(fontSize: 13, color: Color(0xffd2e0f8)),
        ),
      );
      final choices = Wrap(
        spacing: 6,
        children: [for (final item in _Expression.values) _choice(item, width)],
      );
      if (box.maxWidth < 245) {
        return Column(
          mainAxisSize: MainAxisSize.min,
          children: [title, hint, choices],
        );
      }
      final stackHint =
          box.maxWidth < 336 || MediaQuery.textScalerOf(context).scale(13) > 15;
      return Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        mainAxisSize: MainAxisSize.min,
        children: [
          Row(
            children: [
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  mainAxisSize: MainAxisSize.min,
                  children: [title, if (!stackHint) hint],
                ),
              ),
              const SizedBox(width: 8),
              choices,
            ],
          ),
          if (stackHint) hint,
        ],
      );
    },
  );

  @override
  Widget build(BuildContext context) {
    final safe = MediaQuery.paddingOf(context);
    final compact = MediaQuery.sizeOf(context).height - safe.vertical < 470;
    final animate =
        widget.onAnimate == null
            ? const SizedBox.shrink()
            : Padding(
              padding: const EdgeInsets.only(top: 4),
              child: GlassControl(
                key: const ValueKey('portrait-live'),
                semanticLabel: '角色互动',
                onPressed: widget.onAnimate!,
                radius: 24,
                foregroundColor: const Color(0xff162540),
                tint: const Color(0xe4ffdfa2),
                surfaceSize: const Size(155, 44),
                child: const SizedBox(
                  width: 155,
                  height: 48,
                  child: Row(
                    mainAxisAlignment: MainAxisAlignment.center,
                    children: [
                      Icon(Icons.waving_hand_rounded, size: 19),
                      SizedBox(width: 8),
                      Flexible(
                        child: FittedBox(
                          child: Text(
                            '角色互动',
                            style: TextStyle(
                              fontWeight: FontWeight.w700,
                              fontSize: 16,
                            ),
                          ),
                        ),
                      ),
                      SizedBox(width: 6),
                      Icon(Icons.chevron_right_rounded, size: 20),
                    ],
                  ),
                ),
              ),
            );
    final controls =
        _atlas == null
            ? const <Widget>[SizedBox(height: 48)]
            : <Widget>[
              GlassAction(
                key: const ValueKey('portrait-crop'),
                icon:
                    portrait
                        ? Icons.accessibility_new
                        : Icons.portrait_outlined,
                hint: portrait ? '看全身' : '看近景',
                onPressed: () => setState(() => portrait = !portrait),
                dark: true,
              ),
              GlassAction(
                key: const ValueKey('portrait-wire'),
                icon: wire ? Icons.view_in_ar_rounded : Icons.grid_4x4_rounded,
                hint: wire ? '还原材质' : '显示线框',
                onPressed: () => setState(() => wire = !wire),
                dark: true,
              ),
              GlassAction(
                key: const ValueKey('portrait-out'),
                icon: Icons.remove,
                hint: '缩小',
                onPressed: () => camera.zoomBy(.82),
                dark: true,
              ),
              GlassAction(
                key: const ValueKey('portrait-in'),
                icon: Icons.add,
                hint: '放大',
                onPressed: () => camera.zoomBy(1 / .82),
                dark: true,
              ),
              GlassAction(
                key: const ValueKey('portrait-reset'),
                icon: Icons.restart_alt,
                hint: '恢复机器人近景',
                onPressed:
                    () => setState(() {
                      portrait = true;
                      wire = false;
                      full.reset();
                      close.reset();
                    }),
                dark: true,
              ),
            ];
    final mesh = _mesh;
    final stage =
        mesh == null
            ? Center(
              child:
                  _failed
                      ? GlassAction(
                        key: const ValueKey('portrait-retry'),
                        icon: Icons.refresh,
                        label: '重新载入机器人',
                        dark: true,
                        onPressed: () {
                          _load();
                          setState(() {});
                        },
                      )
                      : const Text(
                        '正在载入机器人…',
                        key: ValueKey('portrait-loading'),
                        style: TextStyle(color: Colors.white),
                      ),
            )
            : ModelViewport(
              key: const ValueKey('portrait-view'),
              renderer: widget.renderer,
              preparing: const Center(
                child: Text(
                  '正在准备模型…',
                  key: ValueKey('portrait-loading'),
                  style: TextStyle(color: Colors.white),
                ),
              ),
              mesh: mesh,
              controller: camera,
              wireframe: wire,
              semanticLabel:
                  portrait
                      ? '海岸机器人，${_expression.label}，机器人近景'
                      : '海岸机器人，${_expression.label}，三维机器人全身',
            );
    return GlassScene(
      theme: const GlassControlTheme(
        foreground: Colors.white,
        tint: Color(0x49142542),
      ),
      backdrop: const _Coast(),
      child: Padding(
        padding: EdgeInsets.fromLTRB(
          safe.left,
          safe.top + 6,
          safe.right,
          safe.bottom + 92,
        ),
        child:
            compact
                ? Row(
                  children: [
                    Expanded(
                      child: LayoutBuilder(
                        builder: (context, box) {
                          final width = math.max(
                            box.maxWidth,
                            math.min(box.maxHeight * .962, box.maxWidth * 1.55),
                          );
                          final extra = portrait ? 152.0 : 0.0;
                          final compactWidth =
                              portrait
                                  ? math.min(width, box.maxHeight * 1.24)
                                  : width;
                          return ClipRect(
                            clipper: _LowerEdge(extra),
                            child: OverflowBox(
                              minWidth: compactWidth,
                              maxWidth: compactWidth,
                              minHeight: box.maxHeight + 2 * extra,
                              maxHeight: box.maxHeight + 2 * extra,
                              child: stage,
                            ),
                          );
                        },
                      ),
                    ),
                    SizedBox(
                      width: math.min(
                        290,
                        (MediaQuery.sizeOf(context).width - safe.horizontal) *
                            .53,
                      ),
                      child: Padding(
                        padding: const EdgeInsets.symmetric(horizontal: 8),
                        child: SingleChildScrollView(
                          child: Column(
                            children: [
                              _header(),
                              animate,
                              const SizedBox(height: 16),
                              Wrap(
                                spacing: 7,
                                runSpacing: 6,
                                alignment: WrapAlignment.center,
                                children: controls,
                              ),
                            ],
                          ),
                        ),
                      ),
                    ),
                  ],
                )
                : Column(
                  children: [
                    Padding(
                      padding: const EdgeInsets.fromLTRB(22, 3, 16, 4),
                      child: Align(
                        alignment: Alignment.centerLeft,
                        child: _header(),
                      ),
                    ),
                    Expanded(
                      child: LayoutBuilder(
                        builder: (context, box) {
                          final width = math.max(
                            box.maxWidth,
                            math.min(box.maxHeight * .962, box.maxWidth * 1.55),
                          );
                          // The bust reaches behind the controls. Keep the
                          // hit area in the stage, away from the tab bar.
                          final bleed = portrait ? 210.0 + safe.bottom : 0.0;
                          final height = box.maxHeight + bleed * 2;
                          return ClipRect(
                            clipper: _LowerEdge(bleed),
                            child: OverflowBox(
                              minWidth: width,
                              maxWidth: width,
                              minHeight: height,
                              maxHeight: height,
                              child: stage,
                            ),
                          );
                        },
                      ),
                    ),
                    animate,
                    Padding(
                      padding: const EdgeInsets.only(top: 6),
                      child: Wrap(
                        spacing: 8,
                        runSpacing: 4,
                        alignment: WrapAlignment.center,
                        children: controls,
                      ),
                    ),
                  ],
                ),
      ),
    );
  }
}

class _Coast extends StatelessWidget {
  const _Coast();
  @override
  Widget build(BuildContext context) {
    return Stack(
      fit: StackFit.expand,
      children: [
        const ColoredBox(color: Color(0xff26354b)),
        Image(
          image: ModelPanel.coast,
          fit: BoxFit.cover,
          filterQuality: FilterQuality.medium,
        ),
        const DecoratedBox(
          decoration: BoxDecoration(
            gradient: LinearGradient(
              begin: Alignment.topCenter,
              end: Alignment.bottomCenter,
              colors: [
                Color(0x900e1b31),
                Color(0x100a1123),
                Color(0x00000000),
                Color(0x15081628),
                Color(0x97131a24),
              ],
              stops: [0, .19, .53, .79, 1],
            ),
          ),
        ),
      ],
    );
  }
}

class _LowerEdge extends CustomClipper<Rect> {
  const _LowerEdge(this.extra);
  final double extra;
  @override
  Rect getClip(Size size) =>
      Rect.fromLTWH(0, 0, size.width, size.height + extra);
  @override
  bool shouldReclip(_LowerEdge old) => old.extra != extra;
}
