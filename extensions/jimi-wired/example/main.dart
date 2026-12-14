import 'dart:async';

import 'package:engine_core/host.dart';
import 'package:engine_motion/engine_motion.dart';
import 'package:flutter/material.dart';
import 'package:jimi_liquid_glass/src/liquid_surface.dart';
import 'package:jimi_wired/jimi_wired.dart';

enum Panel { inbox, conversation }

Future<void> main() async {
  WidgetsFlutterBinding.ensureInitialized();
  late final WiredSession<Widget> session;
  session = await WiredHost<Widget>.custom(
    modules: [CardMotionModule()],
    build: (engine) => MaterialApp(
      title: 'JIMI · wired 转场预览',
      theme: ThemeData(colorSchemeSeed: const Color(0xff126860)),
      debugShowCheckedModeBanner: false,
      home: Preview(
        transitions: engine.service<MotionTransitions>(),
        onDispose: () => unawaited(session.stop()),
      ),
    ),
  ).start();
  runApp(session.root);
}

/// No Flet session, network, accounts, or device permissions.
class Preview extends StatefulWidget {
  const Preview({super.key, required this.transitions, this.onDispose});

  final MotionTransitions transitions;
  final VoidCallback? onDispose;

  @override
  State<Preview> createState() => _PreviewState();
}

class _PreviewState extends State<Preview> {
  bool reduced = false;

  @override
  void dispose() {
    widget.onDispose?.call();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => MediaQuery(
    data: MediaQuery.of(context).copyWith(
      disableAnimations: reduced || MediaQuery.disableAnimationsOf(context),
    ),
    child: _host(),
  );

  Widget _host() => JimiWiredHost<Panel>(
    transitions: widget.transitions,
    initial: Panel.inbox,
    parentOf: (panel) => panel == Panel.inbox ? null : Panel.inbox,
    builder: (context, flow) {
      final active = flow.value.target == Panel.conversation;
      final binding = flow.bind(Panel.values);
      final sign = Directionality.of(context) == TextDirection.ltr ? 1 : -1;
      return PopScope<Object?>(
        canPop: !active && flow.value.phase == MotionPhase.idle,
        onPopInvokedWithResult: (didPop, _) {
          if (!didPop && active) flow.back();
        },
        child: _Workbench(
          flow: flow,
          reduced: reduced,
          onReduced: (value) => setState(() => reduced = value),
          child: Stack(
            fit: StackFit.expand,
            children: [
              ExcludeFocus(
                excluding: active,
                child: IgnorePointer(
                  ignoring: active,
                  child: ExcludeSemantics(
                    excluding: active,
                    child: _Page(
                      title: '消息',
                      child: LiquidSurface(
                        advancedMaterial: true,
                        child: Material(
                          type: MaterialType.transparency,
                          child: ListTile(
                            key: const Key('open'),
                            leading: const CircleAvatar(
                              backgroundColor: Color(0xff225a59),
                              foregroundColor: Colors.white,
                              child: Text('林'),
                            ),
                            title: const Text('林澈'),
                            subtitle: const Text('周末去海边看日落吗？'),
                            trailing: const Icon(Icons.chevron_right),
                            onTap: () => flow.to(Panel.conversation),
                          ),
                        ),
                      ),
                    ),
                  ),
                ),
              ),
              MotionPageLayer<Panel>(
                flow: flow,
                destination: Panel.conversation,
                builder: (context) => GestureDetector(
                  key: const Key('conversation'),
                  onHorizontalDragStart: (_) => binding.beginReturn(),
                  onHorizontalDragUpdate: (event) => binding.dragBy(
                    sign * event.delta.dx / context.size!.width,
                  ),
                  onHorizontalDragCancel: () =>
                      binding.endReturn(confirm: false),
                  onHorizontalDragEnd: (event) => binding.endReturn(
                    confirm:
                        binding.returnDistance >= .35 ||
                        sign * event.velocity.pixelsPerSecond.dx > 650,
                  ),
                  child: _Page(
                    title: '林澈',
                    back: BackButton(onPressed: flow.back),
                    child: const LiquidSurface(
                      advancedMaterial: true,
                      child: Padding(
                        padding: EdgeInsets.symmetric(
                          horizontal: 20,
                          vertical: 14,
                        ),
                        child: Text('周末去海边看日落吗？'),
                      ),
                    ),
                  ),
                ),
              ),
            ],
          ),
        ),
      );
    },
  );
}

class _Workbench extends StatelessWidget {
  const _Workbench({
    required this.flow,
    required this.reduced,
    required this.onReduced,
    required this.child,
  });
  final MotionFlow<Panel> flow;
  final bool reduced;
  final ValueChanged<bool> onReduced;
  final Widget child;

  @override
  Widget build(BuildContext context) {
    if (MediaQuery.sizeOf(context).width < 820) return child;
    final inChat = flow.value.target == Panel.conversation;
    return Material(
      color: const Color(0xffeef2f1),
      child: Center(
        child: Row(
          mainAxisSize: MainAxisSize.min,
          children: [
            SizedBox(
              width: 320,
              child: SingleChildScrollView(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    const Text(
                      'JIMI   /   wired   v0.13.0',
                      style: TextStyle(
                        color: Color(0xff126860),
                        letterSpacing: 1.4,
                        fontWeight: FontWeight.bold,
                      ),
                    ),
                    const SizedBox(height: 12),
                    const Text(
                      '会话转场',
                      style: TextStyle(
                        fontSize: 38,
                        fontWeight: FontWeight.w700,
                      ),
                    ),
                    const SizedBox(height: 14),
                    const Text(
                      '点开右侧消息，向右拖动会话。短拖后松手可取消返回，长拖可回到列表。转场途中也能反向。',
                      style: TextStyle(height: 1.8, color: Color(0xff4b6262)),
                    ),
                    const SizedBox(height: 32),
                    ListenableBuilder(
                      listenable: flow,
                      builder: (context, _) {
                        final value = flow.value.weight(Panel.conversation);
                        return Column(
                          children: [
                            Row(
                              mainAxisAlignment: MainAxisAlignment.spaceBetween,
                              children: [
                                const Text('会话展开进度'),
                                Text('${(value * 100).round()}%'),
                              ],
                            ),
                            const SizedBox(height: 12),
                            LinearProgressIndicator(value: value, minHeight: 6),
                          ],
                        );
                      },
                    ),
                    const SizedBox(height: 12),
                    SwitchListTile(
                      contentPadding: EdgeInsets.zero,
                      title: const Text('减少动效'),
                      value: MediaQuery.disableAnimationsOf(context),
                      onChanged:
                          !reduced && MediaQuery.disableAnimationsOf(context)
                          ? null
                          : onReduced,
                    ),
                    const SizedBox(height: 18),
                    FilledButton.icon(
                      onPressed: () =>
                          flow.to(inChat ? Panel.inbox : Panel.conversation),
                      icon: Icon(
                        inChat ? Icons.arrow_back : Icons.arrow_forward,
                      ),
                      label: Text(inChat ? '返回消息' : '打开会话'),
                    ),
                    const SizedBox(height: 32),
                    const Text(
                      '本地模拟数据  ·  未连接聊天服务',
                      style: TextStyle(fontSize: 13, color: Color(0xff566867)),
                    ),
                  ],
                ),
              ),
            ),
            const SizedBox(width: 72),
            Container(
              width: 378,
              height: 740,
              margin: const EdgeInsets.symmetric(vertical: 24),
              padding: const EdgeInsets.all(8),
              decoration: BoxDecoration(
                borderRadius: BorderRadius.circular(40),
                color: const Color(0xff172e31),
                boxShadow: const [
                  BoxShadow(
                    blurRadius: 40,
                    offset: Offset(0, 18),
                    color: Color(0x33152b28),
                  ),
                ],
              ),
              child: ClipRRect(
                borderRadius: BorderRadius.circular(32),
                child: child,
              ),
            ),
          ],
        ),
      ),
    );
  }
}

class _Page extends StatelessWidget {
  const _Page({required this.title, required this.child, this.back});
  final String title;
  final Widget child;
  final Widget? back;

  @override
  Widget build(BuildContext context) => Material(
    child: DecoratedBox(
      decoration: BoxDecoration(
        gradient: LinearGradient(
          begin: Alignment.topLeft,
          end: Alignment.bottomRight,
          colors: [
            back == null ? const Color(0xffa3ded5) : const Color(0xffc4d4f7),
            const Color(0xfff6fafb),
            const Color(0xfff4e5ce),
          ],
        ),
      ),
      child: CustomPaint(
        painter: const _Coast(),
        child: SafeArea(
          child: ListView(
            padding: const EdgeInsets.all(20),
            children: [
              const Text('JIMI   /   本地预览'),
              const SizedBox(height: 18),
              Row(
                children: [
                  ?back,
                  Text(
                    title,
                    style: Theme.of(context).textTheme.headlineMedium,
                  ),
                ],
              ),
              const SizedBox(height: 24),
              Align(alignment: AlignmentDirectional.centerStart, child: child),
              if (back != null) ...[
                const SizedBox(height: 16),
                const Align(
                  alignment: AlignmentDirectional.centerEnd,
                  child: DecoratedBox(
                    decoration: BoxDecoration(
                      borderRadius: BorderRadius.all(Radius.circular(22)),
                      color: Color(0xff225a59),
                    ),
                    child: Padding(
                      padding: EdgeInsets.symmetric(
                        horizontal: 18,
                        vertical: 13,
                      ),
                      child: Text(
                        '好啊，老地方见。',
                        style: TextStyle(color: Colors.white),
                      ),
                    ),
                  ),
                ),
              ],
            ],
          ),
        ),
      ),
    ),
  );
}

class _Coast extends CustomPainter {
  const _Coast();

  @override
  void paint(Canvas canvas, Size size) {
    final w = size.width;
    final h = size.height;
    final paint = Paint()..color = const Color(0xffffc497);
    canvas.drawCircle(Offset(w * .68, h * .74), w * .12, paint);
    canvas.drawRect(
      Rect.fromLTRB(0, h * .78, w, h),
      paint..color = const Color(0xffa9d6d7),
    );
    for (var i = 0; i < 3; i++) {
      final y = h * (.69 + i * .09);
      final path = Path()
        ..moveTo(0, y)
        ..cubicTo(w * .28, y, w * .53, y + h * .24, w, y + h * .12)
        ..lineTo(w, h)
        ..lineTo(0, h)
        ..close();
      canvas.drawPath(path, paint..color = const Color(0x78225962));
    }
  }

  @override
  bool shouldRepaint(_Coast oldDelegate) => false;
}
