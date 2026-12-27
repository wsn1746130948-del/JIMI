import 'dart:async';

import 'package:flutter/material.dart';

/// Reserve space inside the controls, leaving the album background edge to edge.
class MusicPlayerInsets extends InheritedWidget {
  const MusicPlayerInsets({super.key, required this.bottom, required super.child});
  final double bottom;
  static double of(BuildContext context) =>
      context.dependOnInheritedWidgetOfExactType<MusicPlayerInsets>()?.bottom ?? 0;
  @override
  bool updateShouldNotify(MusicPlayerInsets oldWidget) => bottom != oldWidget.bottom;
}

/// Flutter music routes and the Flet shortcuts are siblings in the root
/// overlay. Keep their coordination local to that overlay, never to an account
/// singleton. An old screen cannot close a route in a different navigator.
class MusicNavigation extends ChangeNotifier {
  static final _byOverlay = Expando<MusicNavigation>();

  static MusicNavigation of(BuildContext context) {
    final overlay = Overlay.of(context, rootOverlay: true);
    return _byOverlay[overlay] ??= MusicNavigation();
  }

  final _routes = <ModalRoute<Object?>, bool>{};
  final _balls = <Object>{};
  final _cards = <Object, Rect>{};
  bool _scheduled = false;
  int _generation = 0;

  int get generation => _generation;
  bool get hasBall => _balls.isNotEmpty;
  bool get hasPlayer => _routes.values.contains(true);
  bool get hasSheet => _routes.values.contains(false);

  // Route builders and overlay entries can mount in either order in a frame.
  // Do not notify their siblings during layout or navigator finalization.
  void _refresh() {
    if (_scheduled) return;
    _scheduled = true;
    scheduleMicrotask(() {
      _scheduled = false;
      notifyListeners();
    });
  }

  void ball(Object owner, bool present) {
    if (present ? _balls.add(owner) : _balls.remove(owner)) _refresh();
  }

  void register(ModalRoute<Object?> route, {required bool player}) {
    if (_routes[route] == player) return;
    _routes[route] = player;
    _refresh();
  }

  void unregister(ModalRoute<Object?>? route) {
    if (_routes.remove(route) != null) _refresh();
  }

  void card(Object owner, Rect? bounds) {
    if (_cards[owner] == bounds) return;
    if (bounds == null) {
      _cards.remove(owner);
    } else {
      _cards[owner] = bounds;
    }
    if (hasBall && !hasPlayer && !hasSheet) _refresh();
  }

  double clearance(Size size, EdgeInsets safe, double normal) {
    if (hasPlayer) return 12;
    final x = size.width - safe.right - 30;
    final floor = size.height - safe.bottom;
    var result = normal;
    for (final bounds in _cards.values) {
      final ball = Rect.fromLTWH(x - 24, floor - result - 48, 48, 48);
      if (!ball.overlaps(bounds.inflate(5))) continue;
      final above = floor - bounds.top + 8;
      // On very small windows the application header still has to be usable.
      if (bounds.top - safe.top >= 60) result = above;
    }
    return result;
  }

  void leaveForShortcut() {
    ++_generation;
    // Never pop an unrelated Flet dialog, account screen or a new root route.
    // The guard owns the route, not the player: audio is shared across tabs.
    for (final route in _routes.keys.toList().reversed) {
      if (route.isActive && route.isCurrent) {
        route.navigator?.removeRoute(route);
      }
    }
  }
}

/// Report the actual card bounds on scroll/resize rather than assuming a
/// weather-card height or rebuilding the music controls for every audio tick.
class MusicCardBoundary extends StatefulWidget {
  const MusicCardBoundary({super.key, required this.child});
  final Widget child;
  @override
  State<MusicCardBoundary> createState() => _MusicCardBoundaryState();
}

class _MusicCardBoundaryState extends State<MusicCardBoundary> {
  MusicNavigation? _nav;
  ScrollPosition? _position;
  bool _pending = false;
  bool _active = false;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final nav = MusicNavigation.of(context);
    if (nav != _nav) _nav?.card(this, null);
    _nav = nav;
    _active = TickerMode.valuesOf(context).enabled;
    MediaQuery.sizeOf(context);
    final position = _active ? Scrollable.maybeOf(context)?.position : null;
    if (position != _position) {
      _position?.removeListener(_measure);
      _position = position;
      position?.addListener(_measure);
    }
    if (_active) {
      _measure();
    } else {
      _nav?.card(this, null);
    }
  }

  void _measure() {
    if (_pending || !_active) return;
    _pending = true;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      _pending = false;
      if (!mounted || !_active) return;
      final box = context.findRenderObject();
      if (box is! RenderBox || !box.attached || !box.hasSize) return;
      final bounds = box.localToGlobal(Offset.zero) & box.size;
      _nav?.card(this, bounds.isFinite ? bounds : null);
    });
  }

  @override
  Widget build(BuildContext context) {
    _measure();
    return widget.child;
  }

  @override
  void dispose() {
    _position?.removeListener(_measure);
    _nav?.card(this, null);
    super.dispose();
  }
}
