part of 'wired_ultra.dart';

String _mediaError(String error) => switch (error) {
      'login' => '登录后即可继续。',
      'policy' => '请先查看账号状态或确认用户协议。',
      'disabled' || 'denied' => '当前账号无法访问这项内容。',
      'session' => '账号状态已改变，请重新打开。',
      'player' => '无法打开播放器',
      'catalog' => '无法打开番剧库',
      'timeout' => '连接超时，请再试一次。',
      'unavailable' || 'start' || 'warming' => '暂时无法连接账号服务',
      'busy' => '上一项操作还在进行中。',
      _ => error.isNotEmpty ? error : '暂时无法打开。'
    };

// The launcher sees scoped item handles, never media URLs or server cursors.
class _VideoCache {
  String? session;
  final items = <String, Map<String, dynamic>>{};
  double offset = 0;
  int next = 0;
  bool inPlayer = false;
  void onBackground() {
    if (!inPlayer) clear();
  }

  void clear() {
    items.clear();
    offset = 0;
    next = 0;
    session = null;
    inPlayer = false;
  }
}

class _VideoShelf extends StatefulWidget {
  const _VideoShelf(
      {required this.host,
      required this.cache,
      required this.onAccount,
      required this.onBack});
  final RigHost host;
  final _VideoCache cache;
  final VoidCallback onAccount, onBack;
  @override
  State<_VideoShelf> createState() => _VideoShelfState();
}

class _VideoShelfState extends State<_VideoShelf> with WidgetsBindingObserver {
  _VideoCache get cache => widget.cache;
  final _scroll = ScrollController(keepScrollOffset: false);
  bool _visible = false, _loading = true;
  int _request = 0;
  String _error = '', _playing = '';

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _scroll.addListener(_save);
    // Allow the previous tab to withdraw its request before reading the feed.
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) _restore();
    });
  }

  void _save() {
    if (_visible && _scroll.hasClients) cache.offset = _scroll.offset;
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed) {
      _restore();
    } else {
      _suspend();
    }
  }

  void _suspend() {
    _request++;
    if (_loading || _playing.isNotEmpty) unawaited(widget.host.cancelPanel());
    _visible = _loading = false;
    _playing = _error = '';
    if (mounted) setState(() {});
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    if (_loading || _playing.isNotEmpty) unawaited(widget.host.cancelPanel());
    _request++;
    _scroll.dispose();
    super.dispose();
  }

  Future<void> _restore() async {
    final generation = ++_request;
    cache.inPlayer = false;
    setState(() => _loading = true);
    if (cache.session != null) {
      String? current;
      try {
        current = await widget.host.panelSession();
      } on PlatformException {
        current = null;
      }
      if (!mounted || _request != generation) return;
      if (current != null && current == cache.session) {
        final offset = cache.offset;
        setState(() {
          _visible = true;
          _loading = false;
        });
        WidgetsBinding.instance.addPostFrameCallback((_) {
          if (mounted && generation == _request && _scroll.hasClients) {
            _scroll.jumpTo(offset.clamp(0.0, _scroll.position.maxScrollExtent));
          }
        });
        return;
      }
      cache.clear();
    }
    _loading = false;
    await _read();
  }

  Future<void> _read({bool more = false, String play = ''}) async {
    if (_loading || _playing.isNotEmpty) return;
    if (more && cache.next <= 0) return;
    final generation = ++_request;
    final session = cache.session;
    setState(() {
      _error = '';
      _playing = play;
      _loading = play.isEmpty;
      cache.inPlayer = play.isNotEmpty;
    });
    try {
      final reply = await widget.host.panel(
          play.isEmpty ? 'videos' : 'playVideo',
          thread: play,
          before: more ? cache.next : null,
          session: session);
      if (!mounted || generation != _request) return;
      final error = reply['error'] as String? ?? '';
      final token = reply['session'];
      if (error.isNotEmpty ||
          token is! String ||
          token.isEmpty ||
          (session != null && session != token)) {
        _error = error.isEmpty ? 'session' : error;
        if (const {
          'denied',
          'login',
          'policy',
          'session',
          'disabled',
          'start',
          'unavailable'
        }.contains(_error)) {
          cache.clear();
          _visible = false;
        }
        return;
      }
      if (play.isNotEmpty) {
        if (reply['opened'] != true) _error = 'player';
        return;
      }
      if (!more) cache.clear();
      cache.session = token;
      for (final row in reply['items'] as List? ?? const []) {
        if (row is Map && row['id'] is String && cache.items.length < 192) {
          cache.items[row['id'] as String] = Map<String, dynamic>.from(row);
        }
      }
      final next = reply['before'];
      cache.next = reply['hasMore'] == true &&
              next is int &&
              next > 0 &&
              cache.items.length < 192
          ? next
          : 0;
      _visible = true;
      if (!more && _scroll.hasClients) _scroll.jumpTo(0);
    } on PlatformException {
      if (mounted && generation == _request) _error = 'unavailable';
    } finally {
      if (mounted && generation == _request)
        setState(() {
          if (_error.isNotEmpty) cache.inPlayer = false;
          _loading = false;
          _playing = '';
        });
    }
  }

  Widget _row(Map<String, dynamic> item) {
    final id = item['id'] as String;
    final subtitle = [item['text'], item['time']]
        .whereType<String>()
        .where((s) => s.isNotEmpty)
        .join('   ·   ');
    return ListTile(
      key: ValueKey('video-$id'),
      contentPadding: const EdgeInsets.symmetric(vertical: 7),
      leading: CircleAvatar(
          backgroundColor: Colors.white12,
          child: _playing == id
              ? const SizedBox.square(
                  dimension: 17,
                  child: CircularProgressIndicator(strokeWidth: 2))
              : const Icon(Icons.play_arrow_rounded, color: Colors.white)),
      title: Text(item['title'] as String? ?? '视频',
          maxLines: 2, overflow: TextOverflow.ellipsis),
      subtitle: subtitle.isEmpty
          ? null
          : Text(subtitle,
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              style: const TextStyle(color: _muted, fontSize: 12)),
      onTap: _loading || _playing.isNotEmpty ? null : () => _read(play: id),
    );
  }

  @override
  Widget build(BuildContext context) {
    final items = _visible
        ? cache.items.values.toList(growable: false)
        : const <Map<String, dynamic>>[];
    return Column(key: const Key('video-shelf'), children: [
      Padding(
          padding: const EdgeInsets.fromLTRB(8, 4, 12, 12),
          child: Row(children: [
            IconButton(
                tooltip: '返回',
                onPressed: widget.onBack,
                icon: const Icon(Icons.arrow_back_rounded)),
            const Expanded(
                child: Text('视频',
                    style:
                        TextStyle(fontSize: 24, fontWeight: FontWeight.w600))),
            IconButton(
                key: const Key('video-refresh'),
                tooltip: '刷新视频',
                onPressed: _loading ? null : () => _read(),
                icon: const Icon(Icons.refresh_rounded))
          ])),
      if (_loading) const LinearProgressIndicator(minHeight: 2, color: _mint),
      if (_error.isNotEmpty)
        Padding(
            padding: const EdgeInsets.symmetric(horizontal: 20, vertical: 12),
            child: Column(children: [
              if (_error != 'login') Text(_mediaError(_error)),
              if (_error == 'policy' || _error == 'login')
                TextButton(
                    onPressed: widget.onAccount,
                    child: Text(_error == 'login' ? '登录' : '查看账号状态'))
              else
                TextButton(onPressed: () => _read(), child: const Text('重新加载'))
            ])),
      Expanded(
          child: Material(
              type: MaterialType.transparency,
              child: ListView.separated(
                  separatorBuilder: (_, i) => i + 1 == items.length
                      ? const SizedBox.shrink()
                      : const Divider(
                          height: 1, indent: 56, color: Colors.white12),
                  controller: _scroll,
                  padding:
                      const EdgeInsets.symmetric(horizontal: 18, vertical: 4),
                  itemCount: items.length + 1,
                  itemBuilder: (_, index) {
                    if (index < items.length) return _row(items[index]);
                    return Column(children: [
                      if (!_loading && items.isEmpty && _error.isEmpty)
                        const Padding(
                            padding: EdgeInsets.all(24), child: Text('暂无推荐视频')),
                      if (_visible && cache.next > 0 && !_loading)
                        TextButton(
                            key: const Key('video-more'),
                            onPressed: () => _read(more: true),
                            child: const Text('加载更多')),
                    ]);
                  }))),
    ]);
  }
}
