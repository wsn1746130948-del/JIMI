import 'package:engine_character/engine_character.dart';
import 'package:engine_motion/glass.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import 'glass_chrome.dart';
import 'model_panel.dart';
import 'portrait_rig.dart';

/// The screen supplies assets, appearance and the meaning of a joint tap.
/// The registered services own the performance and the stage owns its clock.
class CharacterLab extends StatefulWidget {
  const CharacterLab({super.key, required this.service, required this.onBack});
  final CharacterService service;
  final VoidCallback onBack;
  @override
  State<CharacterLab> createState() => _CharacterLabState();
}

const _portrait = Framing(centerY: 4.42, height: 3.77, minWidth: 2.95);
const _full = Framing(centerY: 3.04, height: 6.46, minWidth: 3.8, distance: 12);
const _cream = Color(0xffffe4ac);

class _CharacterLabState extends State<CharacterLab> {
  CharacterController? _actor;
  final _stageKey = GlobalKey();
  StageBackend _backend = StageBackend.loading;
  String? _feedback;
  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    try {
      final data = await rootBundle.load(ModelPanel.texture.assetName);
      if (!mounted) return;
      final actor = widget.service.create(
        rig: buildPortraitRig(),
        bind: portraitPose,
        atlas: Uint8List.sublistView(data),
        framing: _portrait,
      );
      setState(() => _actor = actor);
    } catch (_) {
      if (mounted) setState(() => _backend = StageBackend.unavailable);
    }
  }

  @override
  void dispose() {
    _actor?.dispose();
    super.dispose();
  }

  void _touch(String bone) {
    final (action, message) = switch (bone) {
      'head' || 'neck' || 'hair' => (Act.tilt, '轻点头部 · 歪头'),
      'wrist' ||
      'shoulder' ||
      'elbow' ||
      'elbowBend' => (Act.wave, '轻点手臂 · 挥手'),
      _ => (Act.nod, '轻点身体 · 点头'),
    };
    setState(() => _feedback = message);
    _actor!.act(action);
  }

  @override
  Widget build(BuildContext context) {
    final reduced = MediaQuery.disableAnimationsOf(context);
    final actor = _actor;
    final backend = switch (_backend) {
      StageBackend.loading => '载入中',
      StageBackend.gpu => 'GLES 3',
      StageBackend.portable => '兼容渲染',
      StageBackend.unavailable => '加载失败',
    };
    final caption =
        actor?.paused == true
            ? '已暂停 · 点播放继续'
            : reduced
            ? '静态姿势 · 再点同一动作收回'
            : _feedback ?? '点触人物 · 单指引导视线 · 双指转动缩放';
    final tools =
        actor == null
            ? const SizedBox.shrink()
            : _Tools(
              actor: actor,
              onChange: () {
                if (mounted) setState(() => _feedback = null);
              },
            );
    final stage =
        actor == null
            ? const SizedBox.expand()
            : Semantics(
              key: _stageKey,
              label: '互动角色，轻点头部歪头，轻点手臂挥手，轻点身体点头',
              child: CharacterStage(
                key: const ValueKey('live-stage'),
                controller: actor,
                onBackend: (state) {
                  if (mounted) setState(() => _backend = state);
                },
                onHit: _touch,
              ),
            );
    return GlassScene(
      theme: const GlassControlTheme(
        foreground: Colors.white,
        tint: Color(0x55142c42),
      ),
      backdrop: const Stack(
        fit: StackFit.expand,
        children: [
          ColoredBox(color: Color(0xff182641)),
          Image(image: ModelPanel.coast, fit: BoxFit.cover),
          DecoratedBox(
            decoration: BoxDecoration(
              gradient: LinearGradient(
                begin: Alignment.topCenter,
                end: Alignment.bottomCenter,
                colors: [
                  Color(0xcc061629),
                  Color(0x40132c44),
                  Color(0x27192a4b),
                  Color(0xe8091528),
                  Color(0xff0a1628),
                ],
                stops: [0, .24, .56, .86, 1],
              ),
            ),
          ),
        ],
      ),
      child: SafeArea(
        child: LayoutBuilder(
          builder: (context, box) {
            final wide = box.maxHeight < 445 && box.maxWidth > box.maxHeight;
            final view = Stack(
              fit: StackFit.expand,
              children: [
                stage,
                if (_backend == StageBackend.loading)
                  const Center(
                    child: Text(
                      '正在绑定模型…',
                      style: TextStyle(color: Colors.white),
                    ),
                  ),
                if (_backend == StageBackend.unavailable)
                  const Center(
                    child: Text(
                      '模型加载失败，请返回后重试',
                      style: TextStyle(color: Colors.white),
                    ),
                  ),
                if (actor?.framing == _portrait)
                  const IgnorePointer(
                    child: DecoratedBox(
                      decoration: BoxDecoration(
                        gradient: LinearGradient(
                          begin: Alignment.topCenter,
                          end: Alignment.bottomCenter,
                          colors: [Colors.transparent, Color(0xff0c192c)],
                          stops: [.84, 1],
                        ),
                      ),
                    ),
                  ),
              ],
            );
            final bar = Padding(
              padding: const EdgeInsets.fromLTRB(12, 2, 14, 0),
              child: Row(
                children: [
                  GlassAction(
                    key: const ValueKey('live-back'),
                    icon: Icons.arrow_back_rounded,
                    hint: '返回模型',
                    dark: true,
                    onPressed: widget.onBack,
                  ),
                  const SizedBox(width: 10),
                  Expanded(
                    child: FittedBox(
                      fit: BoxFit.scaleDown,
                      alignment: Alignment.centerLeft,
                      child: Row(
                        children: [
                          const Text(
                            '角色互动',
                            style: TextStyle(
                              color: Colors.white,
                              fontSize: 22,
                              fontWeight: FontWeight.bold,
                            ),
                          ),
                          const SizedBox(width: 10),
                          Text(
                            backend,
                            style: const TextStyle(
                              color: _cream,
                              fontSize: 12,
                              letterSpacing: .8,
                            ),
                          ),
                        ],
                      ),
                    ),
                  ),
                  if (actor != null) ...[
                    if (!reduced)
                      GlassAction(
                        key: const ValueKey('live-pause'),
                        icon:
                            actor.paused
                                ? Icons.play_arrow_rounded
                                : Icons.pause_rounded,
                        hint: actor.paused ? '播放' : '暂停',
                        dark: true,
                        onPressed: () {
                          actor.pause(!actor.paused);
                          setState(() => _feedback = null);
                        },
                      ),
                    const SizedBox(width: 6),
                    GlassAction(
                      key: const ValueKey('live-reset'),
                      icon: Icons.restart_alt_rounded,
                      hint: '复位',
                      dark: true,
                      onPressed: () {
                        actor.reset();
                        setState(() => _feedback = null);
                      },
                    ),
                  ],
                ],
              ),
            );
            final bottom = Padding(
              padding: const EdgeInsets.fromLTRB(14, 5, 14, 10),
              child: Column(
                mainAxisSize: MainAxisSize.min,
                children: [
                  Semantics(
                    liveRegion: true,
                    child: FittedBox(
                      fit: BoxFit.scaleDown,
                      child: Text(
                        caption,
                        style: const TextStyle(
                          color: Color(0xffd4e1f5),
                          fontSize: 13,
                        ),
                      ),
                    ),
                  ),
                  const SizedBox(height: 8),
                  tools,
                ],
              ),
            );
            return Column(
              children: [
                bar,
                Expanded(
                  child:
                      wide
                          ? Row(
                            children: [
                              Expanded(child: view),
                              SizedBox(
                                width: box.maxWidth * .50,
                                child: SingleChildScrollView(child: bottom),
                              ),
                            ],
                          )
                          : Column(
                            children: [
                              Expanded(child: view),
                              ConstrainedBox(
                                constraints: BoxConstraints(
                                  maxHeight: box.maxHeight * .45,
                                  maxWidth: 520,
                                ),
                                child: SingleChildScrollView(child: bottom),
                              ),
                            ],
                          ),
                ),
              ],
            );
          },
        ),
      ),
    );
  }
}

class _Tools extends StatelessWidget {
  const _Tools({required this.actor, required this.onChange});
  final CharacterController actor;
  final VoidCallback onChange;
  @override
  Widget build(BuildContext context) {
    final full = actor.framing == _full;
    Widget control(
      String id,
      String label,
      IconData icon,
      VoidCallback command, {
      bool selected = false,
    }) => Expanded(
      child: Padding(
        padding: const EdgeInsets.symmetric(horizontal: 3),
        child: LayoutBuilder(
          builder:
              (context, box) => GlassControl(
                key: ValueKey('live-$id'),
                semanticLabel: label,
                radius: 22,
                onPressed: () {
                  if (actor.paused) actor.pause(false);
                  command();
                  onChange();
                },
                surfaceSize: Size(box.maxWidth, 43),
                selected: selected,
                foregroundColor:
                    selected ? const Color(0xff152338) : Colors.white,
                tint:
                    selected
                        ? const Color(0xeaffdf9f)
                        : const Color(0x60546e8e),
                child: SizedBox(
                  height: 48,
                  child: Padding(
                    padding: const EdgeInsets.symmetric(horizontal: 8),
                    child: FittedBox(
                      fit: BoxFit.scaleDown,
                      child: Row(
                        mainAxisSize: MainAxisSize.min,
                        children: [
                          Icon(icon, size: 17),
                          const SizedBox(width: 5),
                          Text(
                            label,
                            style: const TextStyle(
                              fontSize: 15,
                              fontWeight: FontWeight.w600,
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
    );
    return Column(
      mainAxisSize: MainAxisSize.min,
      children: [
        Row(
          children: [
            control(
              'wave',
              '挥手',
              Icons.waving_hand_outlined,
              () => actor.act(Act.wave),
            ),
            control(
              'nod',
              '点头',
              Icons.unfold_more_rounded,
              () => actor.act(Act.nod),
            ),
            control(
              'shake',
              '摇头',
              Icons.swap_horiz_rounded,
              () => actor.act(Act.shake),
            ),
            control(
              'tilt',
              '歪头',
              Icons.rotate_left_rounded,
              () => actor.act(Act.tilt),
            ),
          ],
        ),
        Row(
          children: [
            control(
              'smile',
              actor.smiling ? '严肃' : '微笑',
              actor.smiling
                  ? Icons.sentiment_neutral
                  : Icons.sentiment_satisfied_alt,
              () => actor.setSmile(!actor.smiling),
              selected: actor.smiling,
            ),
            control(
              'blink',
              '眨眼',
              Icons.visibility_outlined,
              () => actor.act(Act.blink),
            ),
            control(
              'toon',
              actor.toon ? '原色' : '卡通',
              Icons.palette_outlined,
              () => actor.setToon(!actor.toon),
              selected: actor.toon,
            ),
            control(
              'crop',
              full ? '半身' : '全身',
              full ? Icons.portrait_rounded : Icons.accessibility_new,
              () => actor.frame(full ? _portrait : _full),
              selected: full,
            ),
          ],
        ),
      ],
    );
  }
}
