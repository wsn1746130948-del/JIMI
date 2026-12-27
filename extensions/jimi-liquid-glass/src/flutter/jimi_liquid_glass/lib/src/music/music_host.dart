import 'package:flutter/material.dart';

import 'music_session.dart';
import 'music_navigation.dart';

/// Keep the same native player across all five tabs. A new account, a switch to
/// Hydrogen, or disabling Music destroys the owner, including any open routes.
class MusicHost extends StatefulWidget {
  const MusicHost({super.key, required this.scope, required this.child});
  final String scope;
  final Widget child;

  static MusicSession? of(BuildContext context, String scope) {
    final host = context.findAncestorStateOfType<_MusicHostState>();
    if (host == null || host.widget.scope != scope) return null;
    return host._session ??= (MusicSession(scope)..confirmSite = host._confirmSite);
  }

  @override
  State<MusicHost> createState() => _MusicHostState();
}

class _MusicHostState extends State<MusicHost> {
  MusicSession? _session;

  Future<bool> _confirmSite(MusicSourceInfo source, String hostname) async {
    final session = _session;
    if (!mounted || session == null || session.closed.value) return false;
    final answer = await showDialog<bool>(context:context,builder:(sheet) =>
      MusicRouteGuard(session:session,child:AlertDialog(
        scrollable:true,title:const Text('允许连接音频站点？'),
        content:Column(crossAxisAlignment:CrossAxisAlignment.start,mainAxisSize:MainAxisSize.min,children:[
          Text('「${source.name}」需要从以下站点播放音频'),
          const SizedBox(height:12),
          Text(hostname,textDirection:TextDirection.ltr,style:const TextStyle(fontWeight:FontWeight.bold)),
          const SizedBox(height:12),
          const Text('仅允许此来源在本次会话读取音频，不扩大插件查询权限。切换账号或关闭播放器会话后失效。'),
        ]),
        actions:[
          TextButton(onPressed:()=>Navigator.pop(sheet,false),child:const Text('不允许')),
          FilledButton(onPressed:()=>Navigator.pop(sheet,true),child:const Text('允许播放')),
        ],
      )));
    return answer == true && mounted && _session == session;
  }

  @override
  Widget build(BuildContext context) => widget.child;

  @override
  void dispose() {
    _session?.dispose();
    super.dispose();
  }
}

/// A modal is inserted in the Navigator's overlay, not under the Oxygen tab.
/// Remove just that route if its account or feature disappears underneath it.
class MusicRouteGuard extends StatefulWidget {
  const MusicRouteGuard({super.key, required this.session, required this.child, this.player = false});
  final MusicSession session;
  final Widget child;
  final bool player;

  @override
  State<MusicRouteGuard> createState() => _MusicRouteGuardState();
}

class _MusicRouteGuardState extends State<MusicRouteGuard> {
  ModalRoute<Object?>? _route;
  MusicNavigation? _nav;
  bool _closing = false;

  @override
  void initState() {
    super.initState();
    if (!widget.session.closed.value) {
      widget.session.attach(playback: false);
      widget.session.closed.addListener(_close);
    }
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final next = ModalRoute.of(context);
    final nav = MusicNavigation.of(context);
    if (next != _route || nav != _nav) _nav?.unregister(_route);
    _route = next;
    _nav = nav;
    if (next != null) nav.register(next, player: widget.player);
    if (widget.session.closed.value) _close();
  }

  void _close() {
    if (_closing) return;
    _closing = true;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      final route = _route;
      if (mounted && route != null && route.isActive) route.navigator?.removeRoute(route);
    });
  }

  @override
  Widget build(BuildContext context) {
    if (_closing) return const SizedBox.shrink();
    if (!widget.player) return widget.child;
    return ListenableBuilder(listenable: _nav!, child: widget.child,
      builder: (_, child) => MusicPlayerInsets(
        bottom: _nav!.hasBall ? 54 : 0, child: child!));
  }

  @override
  void dispose() {
    _nav?.unregister(_route);
    widget.session.closed.removeListener(_close);
    widget.session.detach();
    super.dispose();
  }
}
