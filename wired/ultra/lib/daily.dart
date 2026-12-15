part of 'wired_ultra.dart';

/// Embedded launcher pages. The host owns account checks and local persistence.
/// Never forward a draft to the full app or mark a conversation read on display.
class _Daily extends StatefulWidget {
  const _Daily(
      {super.key,
      required this.host,
      required this.chat,
      required this.cache,
      required this.onShortcut,
      required this.openAccount});
  final RigHost host;
  final bool chat;
  final _ChatCache cache;
  final Future<bool> Function(String) onShortcut;
  final VoidCallback openAccount;
  @override
  State<_Daily> createState() => _DailyState();
}

class _DailyState extends State<_Daily> with WidgetsBindingObserver {
  final _text = TextEditingController();
  final _scroll = ScrollController();
  List<Map<String, dynamic>> _tasks = [], _items = [];
  bool _loading = false, _sending = false, _saving = false;
  String _thread = '', _name = '', _error = '', _taskError = '';
  int _request = 0, _before = 0;
  bool _offline = false, _opened = false;
  String _threadAvatar = '';
  String? _session;
  bool _preview = false;
  final _legacyPhotos = _ChatPhotos();
  _ChatPhotos get _photos =>
      _session == null ? _legacyPhotos : widget.cache.photos;
  static final _photoId = RegExp(r'^[a-f0-9]{32}$');
  Timer? _refresh;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _load();
  }

  @override
  void didUpdateWidget(_Daily old) {
    super.didUpdateWidget(old);
    if (old.chat != widget.chat) {
      _reset();
      _load();
    }
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed) {
      _load();
    } else {
      if (mounted) setState(_reset);
    }
  }

  void _reset() {
    if (_loading || _sending) unawaited(widget.host.cancelPanel());
    _request++;
    _refresh?.cancel();
    _forgetThread();
    _session = null;
    _error = _taskError = '';
    _loading = _sending = false;
    _tasks = [];
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _reset();
    _text.dispose();
    _scroll.dispose();
    super.dispose();
  }

  bool back() {
    if (_thread.isEmpty) return false;
    if (!_sending) {
      setState(_reset);
      _load();
    }
    return true;
  }

  void _load() {
    if (!widget.chat) _loadTasks();
    _fetch();
  }

  // A book or video selection has priority over refreshing a list.
  // Never replace an in-flight send or lose its acknowledgement.
  bool pauseForLibrary() {
    if (_sending) return false;
    _refresh?.cancel();
    if (_loading) {
      ++_request;
      unawaited(widget.host.cancelPanel());
      setState(() {
        _loading = _preview = false;
        _error = '';
      });
    }
    return true;
  }

  void resumeAfterLibrary() {
    if (mounted && !_sending && !_loading && _thread.isEmpty) _load();
  }

  Future<void> _loadTasks() async {
    try {
      final rows = await widget.host.tasks();
      if (mounted && !widget.chat) setState(() => _tasks = rows);
    } catch (_) {
      if (mounted) setState(() => _taskError = '无法读取本机待办');
    }
  }

  Future<void> _editTask(
      {Map<String, dynamic>? item, bool remove = false}) async {
    if (_saving) return;
    final id = item?['id'] as String? ?? '';
    final content = (item?['text'] as String? ?? _text.text).trim();
    if (content.isEmpty) return;
    setState(() {
      _saving = true;
      _taskError = '';
    });
    try {
      final ok = remove
          ? await widget.host.removeTask(id)
          : await widget.host
              .saveTask(id, content, item != null && item['done'] != true);
      if (!ok) throw StateError('task');
      if (!mounted || widget.chat) return;
      if (item == null) _text.clear();
      await _loadTasks();
    } catch (_) {
      if (mounted) setState(() => _taskError = '保存失败，每条最多 180 字，最多 100 条。');
    } finally {
      if (mounted) setState(() => _saving = false);
    }
  }

  void _forgetThread() {
    _items = [];
    _thread = _threadAvatar = _name = '';
    _before = 0;
    _offline = _opened = _preview = false;
    _text.clear();
    _legacyPhotos.clear();
  }

  void _invalidate(String error) {
    widget.cache.clear();
    _session = null;
    _forgetThread();
    _error = error;
  }

  Future<String?> _currentSession() async {
    try {
      final marker = await widget.host.panelSession();
      return marker == null || marker.isEmpty ? null : marker;
    } on MissingPluginException {
      // Older hosts can display fresh replies, never cached content.
      return null;
    }
  }

  void _previewRows() {
    if (!widget.chat || _session == null) return;
    if (_items.isNotEmpty) {
      _preview = true;
      return;
    }
    final cache = widget.cache;
    if (_thread.isEmpty && cache.chats != null) {
      _items = cache.chats!;
      _preview = true;
    } else if (_thread.isNotEmpty && cache.thread == _thread) {
      _items = cache.messages;
      _offline = cache.offline;
      _preview = true;
    }
  }

  // Do not poll messages or mark them read while checking for a sign-out.
  Future<void> _checkThread(int token) async {
    String? current;
    try {
      current = await _currentSession();
    } on PlatformException {
      current = null;
    }
    if (!mounted || token != _request) return;
    if (current != _session) {
      setState(() => _invalidate('session'));
    } else {
      _refresh = Timer(const Duration(seconds: 15), () => _checkThread(token));
    }
  }

  static const _warmupDelays = [350, 700, 1200, 1800, 2500, 3000];

  Future<void> _fetch(
      {bool send = false, bool older = false, int retry = 0}) async {
    if (_sending || _loading || (older && _before <= 0)) return;
    final query = _text.text.trim();
    if (send && (!_opened || _preview || _thread.isEmpty || query.isEmpty)) {
      return;
    }
    final token = ++_request;
    final action = send
        ? 'send'
        : !widget.chat
            ? 'favorites'
            : _thread.isEmpty
                ? 'chats'
                : 'messages';
    _refresh?.cancel();
    setState(() {
      _loading = !send;
      _sending = send;
      if (!send && !older) _opened = false;
      if (retry == 0) _error = '';
    });
    try {
      final expected = await _currentSession();
      if (!mounted || token != _request) return;
      if (_thread.isNotEmpty && expected != _session) {
        _invalidate('session');
        return;
      }
      widget.cache.bind(expected);
      if (_session != expected) {
        _items = [];
        _legacyPhotos.clear();
        _session = expected;
      }
      if (!send && !older) {
        _photos.retryFailures();
        setState(() {
          _previewRows();
          if (expected == null && _thread.isEmpty && _items.isEmpty) {
            _error = 'warming';
          }
        });
      }
      final reply = await widget.host.panel(action,
          thread: _thread,
          session: expected,
          text: send ? query : null,
          before: older ? _before : null);
      if (!mounted || token != _request) return;
      final error = reply['error'] as String? ?? '';
      if (error.isNotEmpty) {
        if (send) _opened = false;
        if (const {
          'login',
          'session',
          'policy',
          'disabled',
          'locked',
          'cancelled',
          'warming',
          'start',
          'unavailable',
          'denied'
        }.contains(error)) {
          _invalidate(error == 'warming' && retry >= _warmupDelays.length
              ? '连接本机服务超时，请点击刷新。'
              : error);
          return;
        }
        if (expected != null) {
          final current = await _currentSession();
          if (!mounted || token != _request) return;
          if (current != expected) {
            _invalidate(send ? error : 'session');
            return;
          }
        }
        if (_thread.isEmpty) {
          _items = [];
        } else if (!send && !older) {
          _opened = false;
          _before = 0;
          _items = [];
          _offline = false;
        }
        _error = error;
        return;
      }
      final marker = reply['session'] as String?;
      final confirmed = marker == '' ? null : marker;
      // The service can become ready between a cold-start probe and the
      // first list response. Only a fresh, unscoped list may bind this way.
      final starting = expected == null && _thread.isEmpty;
      if ((!starting && confirmed != expected) ||
          (confirmed != null && await _currentSession() != confirmed)) {
        if (mounted && token == _request) _invalidate('session');
        return;
      }
      if (!mounted || token != _request) return;
      widget.cache.bind(confirmed);
      _session = confirmed;
      _error = '';
      final rows = [
        for (final row in reply['items'] as List? ?? const [])
          if (row is Map) Map<String, dynamic>.from(row),
      ];
      if (_thread.isEmpty) {
        _items = rows;
        if (widget.chat) widget.cache.rememberList(rows);
      } else {
        // Merge overlapping pages by identity, preserving repeated text. A
        // recall in this reply can also apply to a previously displayed row.
        final removed = (reply['recalled'] as List? ?? const []).toSet();
        final ordered = <Object, Map<String, dynamic>>{};
        for (final row in [
          if (send) ..._items,
          ...rows,
          if (older) ..._items
        ]) {
          final id = row['id'];
          if (removed.contains(id)) continue;
          ordered[id is String && id.isNotEmpty ? id : Object()] = row;
        }
        _items = ordered.values.toList();
        if (send) {
          _text.clear();
        } else {
          _opened = true;
          _offline = reply['offline'] == true || (older && _offline);
          final next = reply['before'];
          _before = reply['hasMore'] == true &&
                  next is int &&
                  next > 0 &&
                  (!older || next < _before)
              ? next
              : 0;
        }
        widget.cache.rememberTail(_thread, _items,
            isOffline: _offline, recalled: removed.isNotEmpty);
        if (!older && _scroll.hasClients) _scroll.jumpTo(0);
      }
    } catch (_) {
      if (mounted && token == _request) {
        _invalidate(send ? '结果尚未确认，请刷新会话核对后再操作。' : 'unavailable');
      }
    } finally {
      if (mounted && token == _request) {
        setState(() {
          _loading = _sending = _preview = false;
        });
        if (_error == 'warming' &&
            !send &&
            !older &&
            retry < _warmupDelays.length) {
          _refresh = Timer(Duration(milliseconds: _warmupDelays[retry]),
              () => _fetch(retry: retry + 1));
        } else if (widget.chat && _thread.isEmpty && _error.isEmpty) {
          _refresh = Timer(const Duration(seconds: 15), () => _fetch());
        } else if (_thread.isNotEmpty && _session != null) {
          _refresh =
              Timer(const Duration(seconds: 15), () => _checkThread(token));
        }
      }
    }
  }

  Widget _input({required bool chat}) => TextField(
        key: Key(chat ? 'chat-compose' : 'task-input'),
        controller: _text,
        readOnly: chat ? _sending : _saving,
        maxLength: chat ? 2000 : 180,
        minLines: 1,
        maxLines: 3,
        textInputAction: chat ? TextInputAction.newline : TextInputAction.done,
        onSubmitted: chat ? null : (_) => _editTask(),
        decoration: InputDecoration(
          filled: true,
          fillColor: const Color(0x7a203951),
          border: OutlineInputBorder(
              borderRadius: BorderRadius.circular(23),
              borderSide: BorderSide.none),
          counterText: '',
          hintText: chat ? '输入消息' : '添加一件事',
          suffixIcon: IconButton(
            key: Key(chat ? 'send-message' : 'add-task'),
            tooltip: chat ? '发送消息' : '添加待办',
            onPressed: chat
                ? (!_opened || _preview || _loading || _sending
                    ? null
                    : () => _fetch(send: true))
                : (_saving ? null : () => _editTask()),
            icon: Icon(chat ? Icons.arrow_upward_rounded : Icons.add_rounded,
                color: _mint),
          ),
        ),
      );

  Widget _feedback() {
    final reason = switch (_error) {
      'warming' => '正在连接本机服务…',
      'start' || 'unavailable' => '暂时连不上本机账号服务，请刷新重试。',
      'login' => '登录后可在这里查看自己的内容。',
      'disabled' => '当前账号尚未启用这项功能。',
      'policy' => '请先查看账号状态或确认用户协议。',
      'session' => '账号已切换，请重新加载。',
      'locked' => '解锁后可再次查看会话。',
      'denied' => '此功能或会话不可用，请刷新列表。',
      'timeout' => '读取超时，请稍后刷新。',
      'cancelled' => '本次操作已停止。',
      'busy' => '还有一项操作正在处理，请稍后刷新。',
      _ => _error,
    };
    return Padding(
        padding: const EdgeInsets.symmetric(vertical: 16),
        child: Column(children: [
          Text(reason,
              textAlign: TextAlign.center,
              style: const TextStyle(color: _muted, height: 1.55)),
          if (_error == 'login' || _error == 'policy')
            TextButton(
                onPressed: widget.openAccount,
                child: Text(_error == 'login' ? '登录 JimiRig' : '查看账号状态')),
          if (_error == 'unavailable' || _error == 'start')
            TextButton(onPressed: _load, child: const Text('重试')),
        ]));
  }

  Future<void> _shortcut(String route) async {
    FocusScope.of(context).unfocus();
    try {
      if (await widget.onShortcut(route)) return;
    } on PlatformException {
      // Remain on the launcher if Android declined the activity.
    }
    if (mounted) setState(() => _taskError = '暂时无法打开，请检查 JimiRig 的账号状态。');
  }

  Widget _life() {
    final now = DateTime.now();
    return ListView(
        key: const Key('life-content'),
        padding: const EdgeInsets.fromLTRB(20, 10, 20, 20),
        children: [
          Text(
              '${now.month} 月 ${now.day} 日   ·   星期${'一二三四五六日'[now.weekday - 1]}',
              style: const TextStyle(color: _mint, letterSpacing: 1.1)),
          const SizedBox(height: 16),
          Row(children: [
            for (final entry in const [
              ('life', '天气', Icons.wb_cloudy_outlined),
              ('video', '视频', Icons.play_circle_outline),
              ('anime', '动漫', Icons.auto_awesome_outlined),
            ])
              Expanded(
                  child: Padding(
                      padding: const EdgeInsets.symmetric(horizontal: 3),
                      child: TextButton(
                          key: Key('quick-' + entry.$1),
                          style: TextButton.styleFrom(
                              foregroundColor: Colors.white,
                              backgroundColor: const Color(0x442f597a),
                              shape: RoundedRectangleBorder(
                                  borderRadius: BorderRadius.circular(19))),
                          onPressed: () => _shortcut(entry.$1),
                          child: Column(children: [
                            Icon(entry.$3, color: _mint, size: 22),
                            const SizedBox(height: 5),
                            Text(entry.$2)
                          ])))),
          ]),
          const SizedBox(height: 20),
          Row(children: [
            const Expanded(
                child: Text('今日待办',
                    style:
                        TextStyle(fontSize: 22, fontWeight: FontWeight.w600))),
            Text(
                '${_tasks.where((row) => row['done'] == true).length} / ${_tasks.length}',
                style: const TextStyle(color: _muted)),
          ]),
          const SizedBox(height: 14),
          _input(chat: false),
          if (_taskError.isNotEmpty) Text(_taskError),
          if (_tasks.isEmpty)
            const Padding(
                padding: EdgeInsets.symmetric(vertical: 18),
                child: Text('待办只保存在这台手机上。', style: TextStyle(color: _muted))),
          for (final task in _tasks)
            ListTile(
                contentPadding: EdgeInsets.zero,
                leading: Icon(
                    task['done'] == true
                        ? Icons.check_circle_rounded
                        : Icons.circle_outlined,
                    color: task['done'] == true ? _mint : _muted),
                title: Text(task['text'] as String,
                    style: TextStyle(
                        decoration: task['done'] == true
                            ? TextDecoration.lineThrough
                            : null,
                        color: task['done'] == true ? _muted : Colors.white)),
                onTap: () => _editTask(item: task),
                trailing: IconButton(
                    tooltip: '删除待办',
                    onPressed: () => _editTask(item: task, remove: true),
                    icon: const Icon(Icons.close_rounded, size: 19))),
          const Divider(height: 36, color: Colors.white12),
          const Text('我的收藏',
              style: TextStyle(fontSize: 20, fontWeight: FontWeight.w600)),
          if (_error.isNotEmpty)
            _feedback()
          else if (_items.isEmpty && !_loading)
            const Padding(
                padding: EdgeInsets.only(top: 22),
                child: Text('暂无可显示的本机收藏。', style: TextStyle(color: _muted))),
          for (final item in _items)
            ListTile(
                contentPadding: EdgeInsets.zero,
                leading:
                    const Icon(Icons.bookmark_border_rounded, color: _mint),
                title: SelectableText(item['title'] as String? ?? ''),
                subtitle: Text(item['text'] as String? ?? '',
                    maxLines: 2, overflow: TextOverflow.ellipsis)),
        ]);
  }

  Widget _avatar(String label, Object? id, {double size = 40}) {
    final fallback = CircleAvatar(
        radius: size / 2,
        backgroundColor: const Color(0xff294965),
        child: Text(label.isEmpty ? '·' : label.characters.first,
            style: const TextStyle(color: _mint, fontSize: 15)));
    if (id is! String || !_photoId.hasMatch(id)) return fallback;
    final photo = _photos.get(id, widget.host);
    return FutureBuilder<Uint8List?>(
        key: ObjectKey(photo),
        initialData: photo.bytes,
        future: photo.future,
        builder: (context, snapshot) {
          final bytes = snapshot.data;
          if (bytes == null || bytes.isEmpty) return fallback;
          return ClipOval(
              child: Image.memory(bytes,
                  width: size,
                  height: size,
                  fit: BoxFit.cover,
                  errorBuilder: (_, __, ___) => fallback));
        });
  }

  Widget _chatList() {
    if (_error.isNotEmpty)
      return Center(
          child: SingleChildScrollView(
              padding: const EdgeInsets.symmetric(horizontal: 22),
              child: _feedback()));
    if (_items.isEmpty)
      return Center(
          child: _loading && !_preview
              ? null
              : const Text('这台手机上还没有可显示的会话。', style: TextStyle(color: _muted)));
    return ListView.builder(
        key: const Key('chat-list'),
        itemCount: _items.length,
        itemBuilder: (context, i) {
          final row = _items[i], title = row['title'] as String? ?? '';
          final unread = row['unread'] as int? ?? 0;
          return ListTile(
              contentPadding:
                  const EdgeInsets.symmetric(horizontal: 20, vertical: 5),
              leading: Badge.count(
                  count: unread,
                  isLabelVisible: unread > 0,
                  child: _avatar(title, row['avatar'])),
              title: Text(title, maxLines: 1, overflow: TextOverflow.ellipsis),
              subtitle: Text(row['text'] as String? ?? '',
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: const TextStyle(color: _muted)),
              trailing: Text(row['time'] as String? ?? '',
                  style: const TextStyle(fontSize: 12, color: _muted)),
              onTap: () {
                final id = row['id'] as String? ?? '';
                if (id.isEmpty || (_loading && !_preview)) return;
                if (_loading) {
                  // Give an explicit open priority over the list refresh.
                  ++_request;
                  _loading = _preview = false;
                  unawaited(widget.host.cancelPanel());
                }
                setState(() {
                  _thread = id;
                  _name = title;
                  _threadAvatar = row['avatar'] as String? ?? '';
                  _before = 0;
                  _offline = _opened = false;
                  _items = [];
                });
                _fetch();
              });
        });
  }

  Widget _bubble(BuildContext context, Map<String, dynamic> row) {
    final mine = row['mine'] == true;
    final sender = row['title'] as String? ?? '';
    final portrait = row['avatar'] as String? ?? '';
    final avatar = _avatar(
        mine
            ? '我'
            : sender.isEmpty
                ? _name
                : sender,
        portrait.isEmpty && !mine && sender == _name ? _threadAvatar : portrait,
        size: 34);
    return Padding(
        padding: const EdgeInsets.only(bottom: 14),
        child: Row(
            mainAxisAlignment:
                mine ? MainAxisAlignment.end : MainAxisAlignment.start,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              if (!mine) ...[avatar, const SizedBox(width: 8)],
              Flexible(
                  child: Container(
                      constraints: BoxConstraints(
                          maxWidth: MediaQuery.sizeOf(context).width * .66),
                      padding: const EdgeInsets.symmetric(
                          horizontal: 14, vertical: 10),
                      decoration: BoxDecoration(
                          color: mine
                              ? const Color(0xffb5f4e8)
                              : const Color(0xff253e57),
                          borderRadius: BorderRadius.circular(18)),
                      child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          mainAxisSize: MainAxisSize.min,
                          children: [
                            if (!mine && sender.isNotEmpty && sender != _name)
                              Text(sender,
                                  style: const TextStyle(
                                      color: _mint, fontSize: 12)),
                            SelectableText(row['text'] as String? ?? '',
                                style: TextStyle(
                                    color: mine ? _night : Colors.white,
                                    fontSize: 16)),
                            if ((row['time'] as String? ?? '').isNotEmpty)
                              Text(row['time'] as String,
                                  style: TextStyle(
                                      color: mine
                                          ? const Color(0x99081424)
                                          : _muted,
                                      fontSize: 11)),
                          ]))),
              if (mine) ...[const SizedBox(width: 8), avatar],
            ]));
  }

  Widget _messages() => Column(children: [
        if (_offline)
          const Padding(
              padding: EdgeInsets.only(bottom: 8),
              child: Text('离线记录 · 刷新可重新连接',
                  style: TextStyle(color: _muted, fontSize: 12))),
        Expanded(
            child: _items.isEmpty && _before == 0
                ? Center(
                    child: Text(
                        _loading && !_preview
                            ? ''
                            : _error.isNotEmpty
                                ? ''
                                : _offline
                                    ? '本机没有这段记录'
                                    : '还没有聊天记录',
                        style: const TextStyle(color: _muted)))
                : ListView.builder(
                    reverse: true,
                    controller: _scroll,
                    padding: const EdgeInsets.symmetric(horizontal: 14),
                    itemCount: _items.length + (_before > 0 ? 1 : 0),
                    itemBuilder: (ctx, index) {
                      if (index == _items.length) {
                        return Center(
                            child: TextButton(
                                key: const Key('chat-older'),
                                onPressed: _loading || _sending
                                    ? null
                                    : () => _fetch(older: true),
                                child: const Text('加载更早消息',
                                    style: TextStyle(color: _mint))));
                      }
                      return _bubble(ctx, _items[_items.length - 1 - index]);
                    })),
        if (_error.isNotEmpty) _feedback(),
        Padding(padding: const EdgeInsets.all(12), child: _input(chat: true)),
      ]);

  @override
  Widget build(BuildContext context) => Container(
      margin: const EdgeInsets.fromLTRB(12, 12, 12, 0),
      decoration: BoxDecoration(
          borderRadius: BorderRadius.circular(32),
          color: const Color(0xe6102039),
          border: Border.all(color: Colors.white.withAlpha(35))),
      child: Material(
          type: MaterialType.transparency,
          child: Column(children: [
            Padding(
                padding: const EdgeInsets.fromLTRB(16, 12, 10, 6),
                child: Row(children: [
                  if (_thread.isNotEmpty)
                    IconButton(
                        tooltip: '会话列表',
                        onPressed: back,
                        icon: const Icon(Icons.arrow_back_ios_new_rounded)),
                  if (_thread.isNotEmpty) ...[
                    _avatar(_name, _threadAvatar, size: 34),
                    const SizedBox(width: 10),
                  ],
                  Expanded(
                      child: Text(
                          _thread.isNotEmpty
                              ? _name
                              : widget.chat
                                  ? '聊天'
                                  : '生活',
                          style: const TextStyle(
                              fontSize: 24, fontWeight: FontWeight.w600),
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis)),
                  IconButton(
                      tooltip: '刷新',
                      onPressed: _sending || _loading ? null : _load,
                      icon: const Icon(Icons.refresh_rounded, color: _muted)),
                ])),
            SizedBox(
                height: 2,
                child: (_loading && !_preview || _sending)
                    ? const LinearProgressIndicator(minHeight: 2, color: _mint)
                    : null),
            Expanded(
                child: !widget.chat
                    ? _life()
                    : _thread.isEmpty
                        ? _chatList()
                        : _messages()),
          ])));
}
