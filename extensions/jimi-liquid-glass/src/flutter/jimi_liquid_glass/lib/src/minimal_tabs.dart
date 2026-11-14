import 'package:flet/flet.dart';
import 'package:flutter/cupertino.dart';
import 'package:flutter/physics.dart';

/// A single moving thumb on the existing translucent dock. The stock Cupertino
/// control also paints a divider between each pair of unselected segments.
class MinimalTabsControl extends StatefulWidget {
  const MinimalTabsControl({super.key, required this.control});
  final Control control;

  @override
  State<MinimalTabsControl> createState() => _MinimalTabsState();
}

class _MinimalTabsState extends State<MinimalTabsControl>
    with SingleTickerProviderStateMixin {
  late int _selected = widget.control.getInt('selected_index', 0)!;
  late int _target = _selected;
  late final _position = AnimationController.unbounded(
    vsync: this,
    value: _selected.toDouble(),
  );
  bool _pressed = false;

  void _aim(int index) {
    if (_target == index) return;
    _target = index;
    if (MediaQuery.disableAnimationsOf(context)) {
      _position.value = index.toDouble();
    } else {
      _position.animateWith(
        SpringSimulation(
          const SpringDescription(
            mass: 1,
            stiffness: 503.551,
            damping: 44.8799,
          ),
          _position.value,
          index.toDouble(),
          _position.velocity,
        ),
      );
    }
  }

  void _select(int index) {
    _aim(index);
    if (_selected == index) return;
    setState(() => _selected = index);
    widget.control.updateProperties({'selected_index': index}, python: false);
    widget.control.triggerEvent('change', index);
  }

  @override
  void didUpdateWidget(MinimalTabsControl oldWidget) {
    super.didUpdateWidget(oldWidget);
    final index = widget.control.getInt('selected_index', 0)!;
    if (index != _selected) {
      _selected = index;
      _aim(index);
    }
  }

  @override
  void dispose() {
    _position.dispose();
    super.dispose();
  }

  Widget _thumb(BuildContext context, int count) {
    return Flow(
      clipBehavior: Clip.none,
      delegate: _ThumbPosition(_position, count, Directionality.of(context)),
      children: [
        AnimatedScale(
          scale: _pressed ? 0.95 : 1,
          duration: const Duration(milliseconds: 120),
          curve: Curves.easeOutCubic,
          child: DecoratedBox(
            decoration: BoxDecoration(
              color: widget.control.getColor('thumb_color', context),
              // Follow the dock's 28dp corners, inset by its 4dp shell + 3dp track.
              borderRadius: BorderRadius.circular(21),
              boxShadow: const [
                BoxShadow(
                  color: Color(0x18000000),
                  blurRadius: 3,
                  offset: Offset(0, 1),
                ),
              ],
            ),
          ),
        ),
      ],
    );
  }

  @override
  Widget build(BuildContext context) {
    final control = widget.control, tabs = control.children('controls');
    final count = tabs.length;
    if (count == 0) return const SizedBox.shrink();
    final enabled = !control.disabled;
    return LayoutControl(
      control: control,
      child: Padding(
        padding: control.getPadding('padding') ?? const EdgeInsets.all(3),
        child: LayoutBuilder(
          builder: (context, constraints) {
            final width = constraints.maxWidth;
            int at(double x) {
              final slot = (x / width * count).floor().clamp(0, count - 1);
              return Directionality.of(context) == TextDirection.rtl
                  ? count - 1 - slot
                  : slot;
            }

            void press(bool down) {
              if (_pressed != down) setState(() => _pressed = down);
            }

            return Listener(
              onPointerDown: enabled ? (_) => press(true) : null,
              onPointerUp: (_) => press(false),
              onPointerCancel: (_) => press(false),
              child: GestureDetector(
                excludeFromSemantics: true,
                onHorizontalDragStart: enabled
                    ? (d) => _aim(at(d.localPosition.dx))
                    : null,
                onHorizontalDragUpdate: enabled
                    ? (d) => _aim(at(d.localPosition.dx))
                    : null,
                onHorizontalDragEnd: enabled ? (_) => _select(_target) : null,
                onHorizontalDragCancel: () => _aim(_selected),
                child: Stack(
                  children: [
                    Positioned.fill(
                      child: IgnorePointer(child: _thumb(context, count)),
                    ),
                    Row(
                      children: [
                        for (var i = 0; i < count; i++)
                          Expanded(
                            child: Semantics(
                              selected: i == _selected,
                              inMutuallyExclusiveGroup: true,
                              child: CupertinoButton(
                                padding: EdgeInsets.zero,
                                pressedOpacity: 1,
                                minimumSize: const Size(0, 28),
                                onPressed: enabled ? () => _select(i) : null,
                                child: ControlWidget(control: tabs[i]),
                              ),
                            ),
                          ),
                      ],
                    ),
                  ],
                ),
              ),
            );
          },
        ),
      ),
    );
  }
}

/// Listen in paint so moving the thumb cannot relayout the dock or repaint its labels.
class _ThumbPosition extends FlowDelegate {
  const _ThumbPosition(this.position, this.count, this.direction)
    : super(repaint: position);

  final Animation<double> position;
  final int count;
  final TextDirection direction;

  @override
  BoxConstraints getConstraintsForChild(int i, BoxConstraints constraints) =>
      BoxConstraints.tight(
        Size(constraints.maxWidth / count, constraints.maxHeight),
      );

  @override
  void paintChildren(FlowPaintingContext context) {
    final slot = position.value.clamp(0, count - 1);
    final physicalSlot = direction == TextDirection.rtl
        ? count - 1 - slot
        : slot;
    final dx = physicalSlot * (context.size.width / count);
    context.paintChild(0, transform: Matrix4.translationValues(dx, 0, 0));
  }

  @override
  bool shouldRelayout(_ThumbPosition old) => old.count != count;

  @override
  bool shouldRepaint(_ThumbPosition old) =>
      old.position != position ||
      old.direction != direction ||
      old.count != count;
}
