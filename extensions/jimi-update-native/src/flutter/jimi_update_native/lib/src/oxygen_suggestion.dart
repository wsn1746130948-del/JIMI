import 'dart:async';
import 'dart:ui' show lerpDouble;

import 'package:flet/flet.dart';
import 'package:flutter/material.dart';

const _travelDuration = Duration(milliseconds: 290);
const _destinationDeadline = Duration(milliseconds: 900);
const _tileRadius = 10.0;
const _messageRadius = 17.0;
const _inset = 13.0;

class OxygenSuggestionStage extends StatefulWidget {
  const OxygenSuggestionStage({
    super.key,
    required this.active,
    required this.child,
  });

  final bool active;
  final Widget child;

  @override
  State<OxygenSuggestionStage> createState() => _SuggestionStageState();
}

class _SuggestionStageState extends State<OxygenSuggestionStage>
    with SingleTickerProviderStateMixin {
  final _canvas = GlobalKey();
  final token = ValueNotifier<String?>(null);
  late final AnimationController _motion;
  Rect? _origin, _destination;
  _SuggestionAppearance? _appearance;
  Timer? _deadline;

  @override
  void initState() {
    super.initState();
    _motion = AnimationController(vsync: this, duration: _travelDuration)
      ..addStatusListener((status) {
        if (status == AnimationStatus.completed) _finish();
      });
  }

  Rect? _localRect(BuildContext anchor) {
    final source = anchor.findRenderObject();
    final canvas = _canvas.currentContext?.findRenderObject();
    if (source is! RenderBox ||
        canvas is! RenderBox ||
        !source.attached ||
        !canvas.attached ||
        !source.hasSize) {
      return null;
    }
    return source.localToGlobal(Offset.zero, ancestor: canvas) & source.size;
  }

  void start(
    BuildContext anchor,
    String id,
    _SuggestionAppearance appearance,
    VoidCallback submit,
  ) {
    if (!widget.active || token.value != null) return;
    final bounds = _localRect(anchor);
    if (bounds != null && !MediaQuery.disableAnimationsOf(context)) {
      token.value = id;
      _motion.value = 0;
      setState(() {
        _origin = bounds;
        _appearance = appearance;
      });
      _deadline = Timer(_destinationDeadline, _finish);
    }
    submit();
  }

  void land(BuildContext anchor, String id) {
    if (!widget.active || id != token.value || _destination != null) return;
    final bounds = _localRect(anchor);
    if (bounds == null) return;
    _deadline?.cancel();
    setState(() => _destination = bounds);
    _motion.forward(from: 0);
  }

  void targetDetached(String id) {
    // The frame can move a keyed target while preserving the transaction.
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted && token.value == id && _destination != null) _finish();
    });
  }

  void _finish() {
    _deadline?.cancel();
    _deadline = null;
    if (!mounted || token.value == null) return;
    _motion.stop();
    token.value = null;
    setState(() {
      _origin = _destination = null;
      _appearance = null;
    });
  }

  @override
  void didUpdateWidget(covariant OxygenSuggestionStage oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (!widget.active && oldWidget.active) {
      // ValueListenableBuilders below this widget cannot be notified during its
      // parent pager's build. Cancel after that frame, when it is offscreen.
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted && !widget.active) _finish();
      });
    }
  }

  @override
  void dispose() {
    _deadline?.cancel();
    _motion.dispose();
    token.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => _SuggestionScope(
    stage: this,
    child: Stack(
      key: _canvas,
      fit: StackFit.expand,
      children: [
        widget.child,
        if (widget.active && _appearance != null && _origin != null)
          Positioned.fill(
            child: IgnorePointer(
              child: ExcludeSemantics(
                child: AnimatedBuilder(
                  animation: _motion,
                  builder: (context, _) {
                    final t = Curves.easeInOutCubicEmphasized.transform(
                      _motion.value,
                    );
                    final rect = Rect.lerp(
                      _origin!,
                      _destination ?? _origin,
                      t,
                    )!;
                    return Stack(
                      children: [
                        Positioned.fromRect(
                          key: const ValueKey('oxygen-suggestion-flight'),
                          rect: rect,
                          child: _appearance!.surface(t, flying: true),
                        ),
                      ],
                    );
                  },
                ),
              ),
            ),
          ),
      ],
    ),
  );
}

class _SuggestionScope extends InheritedWidget {
  const _SuggestionScope({required this.stage, required super.child});

  final _SuggestionStageState stage;

  static _SuggestionStageState? of(BuildContext context) =>
      context.dependOnInheritedWidgetOfExactType<_SuggestionScope>()?.stage;

  @override
  bool updateShouldNotify(_SuggestionScope oldWidget) =>
      stage != oldWidget.stage;
}

class OxygenSuggestionAnchorControl extends StatefulWidget {
  const OxygenSuggestionAnchorControl({super.key, required this.control});

  final Control control;

  @override
  State<OxygenSuggestionAnchorControl> createState() =>
      _SuggestionAnchorState();
}

class _SuggestionAnchorState extends State<OxygenSuggestionAnchorControl> {
  final _anchor = GlobalKey();
  _SuggestionStageState? _targetStage;
  String? _targetId;

  @override
  void dispose() {
    final id = _targetId;
    if (id != null) _targetStage?.targetDetached(id);
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final control = widget.control;
    final id = control.getString('token', '')!;
    final stage = _SuggestionScope.of(context);
    final target = control.getBool('destination', false)!;
    final child = target
        ? (control.buildWidget('content') ?? const SizedBox.shrink())
        : _suggestion(context, stage, id);
    if (target) {
      _targetStage = stage;
      _targetId = id;
    }
    return LayoutControl(
      control: control,
      child: stage == null
          ? child
          : ValueListenableBuilder<String?>(
              valueListenable: stage.token,
              child: child,
              builder: (context, active, child) {
                final moving = id.isNotEmpty && id == active;
                if (moving && target) {
                  WidgetsBinding.instance.addPostFrameCallback((_) {
                    final anchor = _anchor.currentContext;
                    if (mounted && anchor != null) stage.land(anchor, id);
                  });
                }
                return IgnorePointer(
                  ignoring: moving,
                  child: Opacity(
                    key: _anchor,
                    opacity: moving ? 0 : 1,
                    child: child,
                  ),
                );
              },
            ),
    );
  }

  Widget _suggestion(
    BuildContext context,
    _SuggestionStageState? stage,
    String id,
  ) {
    final control = widget.control;
    final colors = Theme.of(context).colorScheme;
    final appearance = _SuggestionAppearance(
      text: control.getString('text', '')!,
      tile: control.getColor('tile', context) ?? colors.surface,
      border: control.getColor('outline', context) ?? colors.outline,
      ink: control.getColor('ink', context) ?? colors.onSurface,
      message: control.getColor('message', context) ?? colors.primary,
      messageInk: control.getColor('message_ink', context) ?? colors.onPrimary,
    );
    void submit() => control.triggerEvent('select');
    return Semantics(
      button: true,
      child: GestureDetector(
        behavior: HitTestBehavior.opaque,
        onTap: () {
          final anchor = _anchor.currentContext;
          if (stage == null || anchor == null) {
            submit();
          } else {
            stage.start(anchor, id, appearance, submit);
          }
        },
        child: appearance.surface(0),
      ),
    );
  }
}

class _SuggestionAppearance {
  const _SuggestionAppearance({
    required this.text,
    required this.tile,
    required this.border,
    required this.ink,
    required this.message,
    required this.messageInk,
  });

  final String text;
  final Color tile, border, ink, message, messageInk;

  Widget surface(double t, {bool flying = false}) {
    final radius = BorderRadius.circular(
      lerpDouble(_tileRadius, _messageRadius, t)!,
    );
    return ClipRRect(
      borderRadius: radius,
      child: DecoratedBox(
        decoration: BoxDecoration(
          color: Color.lerp(tile, message, t),
          borderRadius: radius,
          border: Border.all(color: Color.lerp(border, message, t)!),
        ),
        child: Padding(
          padding: const EdgeInsets.all(_inset),
          child: Text(
            text,
            // The final message can continue to wrap naturally. At intermediate
            // sizes the clipping rect retains a single continuous surface.
            maxLines: flying ? null : 2,
            overflow: flying ? TextOverflow.clip : TextOverflow.ellipsis,
            style: TextStyle(
              fontSize: 14,
              color: Color.lerp(ink, messageInk, t),
            ),
          ),
        ),
      ),
    );
  }
}
