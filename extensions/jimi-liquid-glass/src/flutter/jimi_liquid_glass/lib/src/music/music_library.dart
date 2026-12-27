import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import 'music_deck.dart';
import 'music_host.dart';
import 'music_names.dart';
import 'music_session.dart';
import 'open_music.dart';
import 'open_sleeve.dart';
import 'transport.dart';

part 'music_sources.dart';

Future<T?> musicSheet<T>(BuildContext context, MusicSession music, Widget child) {
  return showModalBottomSheet<T>(
    context: context, useRootNavigator: true, isScrollControlled: true, useSafeArea: true,
    showDragHandle: true, clipBehavior: Clip.antiAlias,
    shape: const RoundedRectangleBorder(borderRadius: BorderRadius.vertical(top: Radius.circular(30))),
    builder: (context) => MusicRouteGuard(session: music, child: Padding(
      padding: EdgeInsets.only(bottom: MediaQuery.viewInsetsOf(context).bottom),
      child: SafeArea(top: false, child: child),
    )),
  );
}

Future<bool> _confirm(BuildContext context, MusicSession music, String title,
    String detail, String action) async {
  final choice = await showDialog<bool>(context: context, builder: (context) =>
    MusicRouteGuard(session: music, child: AlertDialog(scrollable: true,
      title: Text(title), content: Text(detail), actions: [
        TextButton(onPressed: () => Navigator.pop(context, false), child: const Text('取消')),
        FilledButton(onPressed: () => Navigator.pop(context, true), child: Text(action)),
      ],
    )));
  return choice == true && !music.closed.value;
}

Future<void> _launch(BuildContext context, MusicSession music) async {
  if (music.closed.value) return;
  final launched = await music.call('launch');
  if (launched == true) {
    if (!music.external) await music.call('source', {'external': true});
    return;
  }
  if (context.mounted && !music.closed.value && await _confirm(context, music,
      '未找到 MusicFree', '可以使用本机歌曲，或前往 MusicFree 官方发布页自行安装。', '前往发布页')) {
    await music.call('releasePage');
  }
}

/// Both the ordinary Oxygen results and the dedicated song picker use this
/// view. The local list works without any third-party request or login.
class MusicMatches extends StatefulWidget {
  const MusicMatches({super.key, required this.music, required this.query, required this.play,
    this.compact = false, this.empty, this.more, this.submit = 0, this.addFiles,
    this.favorites = false, this.group = '', this.searchFolder, this.manageSources, this.offline});
  final MusicSession music;
  final String query;
  final ValueChanged<LibrarySong> play;
  final bool compact, favorites;
  final String group;
  final Widget? empty;
  final VoidCallback? more;
  final VoidCallback? addFiles;
  final VoidCallback? manageSources, offline;
  final ValueChanged<String>? searchFolder;
  final int submit;

  @override
  State<MusicMatches> createState() => _MusicMatchesState();
}

class _MusicMatchesState extends State<MusicMatches> {
  (int,String,String,bool,bool,int)? _sourceQuery;
  int _sourceSerial = 0;
  bool _sourceFailed = false;
  String? _lxError;
  bool _forceRetry = false;
  bool _sourceWaiting = false;
  List<LibrarySong> _providerRows = const [];
  // Keep a single view of matching rows. Progress, cover and lyric events
  // should not normalize every title or allocate fresh lists every frame.
  (int,String,String,bool,List<LibrarySong>)? _filterKey;
  List<LibrarySong> _local=const [];
  List<OpenTrack> _free=const [], _pinned=const [], _rest=const [];
  Timer? _providerTimer;
  String get _terms => widget.compact
      ? MusicNames.songCommand(widget.query) ?? MusicNames.searchWords(widget.query)
      : MusicNames.musicWords(widget.query);
  @override
  void initState() {
    super.initState();
    widget.music.addListener(_changed);
    _scheduleSource();
  }

  void _changed() {
    _scheduleSource();
    if (mounted) setState(() {});
  }

  @override
  void didUpdateWidget(MusicMatches oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.music!=widget.music) {
      oldWidget.music.removeListener(_changed);
      widget.music.addListener(_changed);
      _sourceQuery=null;
      _filterKey=null;
      _providerRows=const [];
    }
    _scheduleSource();
  }

  // The visible tab decides who receives a search. Local results render
  // immediately; each network response fills only its own slot.
  void _scheduleSource() {
    final music = widget.music;
    final desired = (music.sourceGeneration,widget.group,widget.query.trim(),widget.compact,widget.favorites,widget.submit);
    if (_sourceQuery == desired) return;
    final command = MusicNames.songCommand(widget.query);
    final term = _terms;
    // Explicit "搜歌 …" addresses the built-in catalogue. Imported plugins
    // and private libraries still require ordinary-search consent.
    bool general(MusicSourceInfo s) => widget.compact &&
        !(command!=null && (s.audius || s.bundled || s.lxOnline));
    final available = music.audioSources.where((s) => !widget.favorites &&
        widget.group.isEmpty && (term.isNotEmpty || widget.query.trim().isEmpty) &&
        s.eligible(term,general(s))).toList();
    final submitted = _sourceQuery != null && widget.submit != _sourceQuery!.$6;
    final refresh = _forceRetry || submitted && _sourceQuery?.$3 == widget.query.trim();
    _forceRetry=false;
    _sourceQuery = desired;
    final ticket = ++_sourceSerial;
    _providerTimer?.cancel();
    if (!refresh) _providerRows = const [];
    _sourceFailed = false;
    _lxError=null;
    _sourceWaiting = available.isNotEmpty;
    if (available.isEmpty) return;
    final found = <String,List<LibrarySong>>{};
    var completed = 0;
    Future<void> load(MusicSourceInfo source) async {
      List<LibrarySong> rows;
      String? failure;
      try {
        rows = await music.sourceSongs(term,ordinary:general(source),from:source,refresh:refresh);
      } on PlatformException catch(e) {
        rows = const [];
        failure = e.code;
      }
      if (!mounted || ticket != _sourceSerial) return;
      found[source.id] = rows;
      final combined = available.expand((s) => found[s.id] ?? const <LibrarySong>[]);
      setState(() {
        _sourceFailed |= failure!=null;
        if (failure=='lxList') _lxError='洛雪歌单已变更或不可读，请重新导入';
        if (failure=='lxSource') _lxError??='洛雪来源没有返回可用的录音';
        _sourceWaiting = ++completed < available.length;
        _providerRows = mergeMusicResults(combined,term);
      });
    }
    final remote = <MusicSourceInfo>[];
    for (final source in available) {
      if (source.server || source.audius || source.script && !source.bundled) {
        remote.add(source);
      } else {
        unawaited(load(source));
      }
    }
    if (remote.isEmpty) return;
    _providerTimer = Timer(Duration(milliseconds: submitted ? 0 : widget.compact ? 100 : term.isEmpty ? 40 : 240), () {
      for (final source in remote) {
        unawaited(load(source));
      }
    });
  }

  @override
  void dispose() {
    _sourceSerial++;
    _providerTimer?.cancel();
    widget.music.removeListener(_changed);
    super.dispose();
  }

  void _openTrack(OpenTrack item, List<OpenTrack> shown) {
    final music = widget.music;
    final needsData = !music.onDevice(item);
    if (!mounted || music.closed.value || !music.collection.containsKey(item.id)) return;
    if (needsData) music.networkApproved = true; // Explicit tap on a row marked 在线.
    // Selecting an offline track never silently opts the user into mobile
    // data. The active genre, search or favorites filter becomes its queue.
    final queue = [for(final track in shown) if(needsData || music.onDevice(track)) track.id];
    widget.play(LibrarySong(-3,item.original,item.title,item.vocal ? item.singer : 'Open Lo-Fi',
        openId:item.id, order:queue, network:needsData));
  }

  void _filter(MusicSession music,String query) {
    final state=(music.catalogueRevision,query,widget.group,widget.favorites,_providerRows);
    if (_filterKey==state) return;
    _filterKey=state;
    final visibleRefs = {for (final song in _providerRows) ...[song.ref,...song.alternatives]};
    _local = rankMusicResults(music.library.where((song) =>
        (widget.group.isEmpty || widget.group == '本机' && song.source.isEmpty ||
          widget.group == '离线可听' && song.source.isEmpty) && !visibleRefs.contains(song.queueKey) &&
        (!widget.favorites || song.liked)),query,filter:true);
    final lookup=MusicQuery(query);
    final resolvedKeys={for(final row in _providerRows) if(row.releaseKey.isNotEmpty) row.releaseKey};
    _free = music.collection.values.where((item) =>
        !resolvedKeys.contains(item.id) &&
        (!widget.favorites || music.collectionLiked.contains(item.id)) &&
        (widget.group.isEmpty || widget.group == item.group || widget.group == '人声' && item.vocal ||
          widget.group == '离线可听' && music.onDevice(item)) &&
        (item.matches(query) || item.vocal && lookup.matches(item.title,item.singer,item.album))).toList();
    // A late network response must not displace an immediately playable file
    // or an exact vocal match in the first three compact results.
    bool top(OpenTrack t) => music.onDevice(t) || (query.isNotEmpty && t.vocal);
    _pinned = _free.where(top).toList();
    _rest = _pinned.isEmpty ? _free : _free.where((t)=>!top(t)).toList();
  }

  @override
  Widget build(BuildContext context) {
    final music = widget.music;
    final query = _terms;
    if (widget.query.trim().isNotEmpty && query.isEmpty) {
      return widget.empty ?? const SizedBox.shrink();
    }
    _filter(music,query);
    final local=_local,provided=_providerRows;
    final free=_free,pinned=_pinned,rest=_rest;
    final external = widget.group.isEmpty && !widget.favorites && music.external && music.hasTrack &&
        LibrarySong(-1, '', music.title, music.artist).matches(query);
    final total = local.length + provided.length + free.length + (external ? 1 : 0);
    // An explicit action only in the dedicated shelf. It is never presented as
    // a song, never fired while typing, and never receives general searches.
    final phonePlay = !widget.compact && !widget.favorites && widget.group.isEmpty &&
        (music.lxPlayer || music.phonePlayer) && query.isNotEmpty && query.length<=120
        ? TextButton.icon(icon:const Icon(Icons.open_in_new_rounded,size:18),
            onPressed:()=>music.lxPlayer ? music.playOnLx(query) : music.playOnPhone(query),
            label:Text(music.lxPlayer ? '在洛雪音乐中点播' : '用手机音乐应用点播')) : null;
    if (total == 0) {
      if (widget.compact) {
        if ((!music.ready && !music.error) || _sourceWaiting) return const SizedBox.shrink();
        if (MusicNames.songCommand(widget.query) != null && widget.more != null) {
          return TextButton.icon(onPressed: widget.more, icon: const Icon(Icons.music_note_rounded),
              label: const Text('在音乐中搜索'));
        }
        return widget.empty ?? const SizedBox.shrink();
      }
      if (!music.ready && music.error) {
        return Center(child: TextButton.icon(onPressed: music.retryOpen,
            icon: const Icon(Icons.refresh), label: const Text('重新连接播放器')));
      }
      final waiting = _sourceWaiting || !music.ready;
      final hint = _sourceFailed ? (_lxError ?? '部分曲库未能连接，暂时没有匹配的歌曲')
          : widget.favorites ? '还没有喜欢的歌曲'
          : query.isNotEmpty ? '现有曲库里没有匹配的可播放录音'
          : '还没有可播放的歌曲';
      return Center(child:SingleChildScrollView(padding:const EdgeInsets.all(12),
        child:Column(mainAxisSize:MainAxisSize.min,children:[
              if (waiting) const SizedBox.square(dimension:24,child:CircularProgressIndicator(strokeWidth:2))
              else Text(hint,textAlign:TextAlign.center),
              if (music.ready && !widget.favorites && widget.group.isEmpty) ...[
                if (query.isNotEmpty && widget.searchFolder != null)
                  TextButton.icon(icon:const Icon(Icons.folder_open_rounded),
                    onPressed:music.picking ? null : ()=>widget.searchFolder!(query),
                    label:const Text('在文件夹中查找并播放')),
                if (phonePlay!=null) phonePlay,
                Wrap(alignment:WrapAlignment.center,children:[
                  if (widget.addFiles != null)
                    TextButton(onPressed:music.picking ? null : widget.addFiles,child:const Text('添加本机歌曲')),
                  if (widget.offline != null && music.collection.values.any(music.onDevice))
                    TextButton(onPressed:widget.offline,child:const Text('离线可听')),
                  if (widget.manageSources != null)
                    TextButton(onPressed:widget.manageSources,child:const Text('音乐来源')),
                ]),
              ],
              if (_sourceFailed && !waiting) TextButton(onPressed:()=>setState((){
                _forceRetry=true;
                _sourceQuery=null;
                _scheduleSource();
              }),child:const Text('重试')),
            ])));
    }
    final theme = Theme.of(context);
    final ink = theme.colorScheme.primary;
    Widget row(String title, String subtitle, VoidCallback tap,
        {bool active = false, OpenTrack? track, int seconds=0}) {
      return ListTile(
        dense: true, horizontalTitleGap: 12, onTap: tap,
        contentPadding: const EdgeInsets.symmetric(horizontal: 12),
        leading: track != null && !widget.compact ? SizedBox.square(dimension:42,
          child:ClipRRect(borderRadius:BorderRadius.circular(9), child:OpenSleeve(track:track))) :
          Icon(active ? Icons.graphic_eq_rounded : Icons.play_circle_outline_rounded, color: ink),
        title: Text(title, style: TextStyle(fontSize: 15, fontWeight: FontWeight.w600,
            color: active ? ink : theme.colorScheme.onSurface), maxLines: 1, overflow: TextOverflow.ellipsis),
        subtitle: Text(subtitle, maxLines: 1, overflow: TextOverflow.ellipsis),
        trailing: !widget.compact ? Row(mainAxisSize: MainAxisSize.min, children:[
          if (track != null && music.onDevice(track)) Padding(padding:const EdgeInsets.only(right:5),child:Icon(
            Icons.offline_pin_rounded,size:15,color:ink)),
          if (active) Icon(music.playing?Icons.graphic_eq_rounded:Icons.play_arrow_rounded,color:ink,size:19)
          else if (seconds>0 || track!=null) Text(songTime(track?.duration ?? seconds*1000),style:TextStyle(fontSize:12,color:theme.colorScheme.onSurfaceVariant,
              fontFeatures:const [FontFeature.tabularFigures()])),
        ]) : DecoratedBox(
          decoration: BoxDecoration(color: ink.withValues(alpha: .10),
            border: Border.all(color: ink.withValues(alpha: .23)), borderRadius: BorderRadius.circular(7)),
          child: Padding(padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 3),
            child: Text('音乐', style: TextStyle(color: ink, fontSize: 12, fontWeight: FontWeight.w600))),
        ),
      );
    }
    Widget openRow(OpenTrack item) {
      final status = item.included ? '内置' : music.onDevice(item) ? '已缓存' : '在线';
      return row(item.title, '$status · ${item.original} · ${item.group}',
          () => _openTrack(item,free), active:music.key == item.id, track:item);
    }
    Widget buildRow(int i) {
      if (external && i == 0) {
        return row(music.title, 'MusicFree · ' + music.artist, () =>
            widget.play(LibrarySong(-1, '', music.title, music.artist)), active: true);
      }
      if (external) i--;
      if (i < local.length) {
        final song = local[i];
        return row(song.name, song.artist.isEmpty ? (song.source.isEmpty ? '本机歌曲' : song.source) : song.artist,
            () => widget.play(song), active: music.hasTrack && !music.external && song.index == music.index);
      }
      i -= local.length;
      if (i < pinned.length) return openRow(pinned[i]);
      i -= pinned.length;
      if (i < provided.length) {
        final song = provided[i];
        return row(song.name, music.resolving == song.ref ? '正在准备播放…' :
            [if (song.artist.isNotEmpty) song.artist, song.source,
              if (song.alternatives.isNotEmpty) '${1+song.alternatives.length} 个来源'].join(' · '),
            () => widget.play(song.withQueue(provided,
                music.audioSources.any((s)=>s.id==song.sourceId && (s.audius || s.lx || s.bundled)))),
            seconds:song.seconds,
            active: music.key==song.ref || song.alternatives.contains(music.key));
      }
      return openRow(rest[i-provided.length]);
    }
    if (!widget.compact) {
      return TweenAnimationBuilder<double>(
          key:ValueKey((widget.group,query)),tween:Tween(begin:0,end:1),
          duration:MediaQuery.disableAnimationsOf(context) ? Duration.zero : const Duration(milliseconds:155),
          curve:Curves.easeOutCubic,
          builder:(_,value,child)=>Transform.translate(offset:Offset(0,6*(1-value)),
            child:Opacity(opacity:value,child:child)),
          child:ListView.builder(keyboardDismissBehavior:ScrollViewKeyboardDismissBehavior.manual,
              itemCount:total+(phonePlay==null ? 0 : 1),
              itemBuilder:(_,i)=>i==total ? Center(child:phonePlay) : buildRow(i)));
    }
    return Material(
      color: theme.colorScheme.surfaceContainerLow.withValues(alpha: .86),
      borderRadius: BorderRadius.circular(19), clipBehavior: Clip.antiAlias,
      child: Column(mainAxisSize: MainAxisSize.min, children: [
        if (music.message.isNotEmpty && music.provider != null)
          Padding(padding: const EdgeInsets.all(10), child: Text(music.message, textAlign: TextAlign.center)),
        for (int i = 0; i < total && i < 3; i++) buildRow(i),
        if (total > 3) TextButton(onPressed: widget.more, child: const Text('查看更多歌曲')),
      ]),
    );
  }
}

class MusicLibrary extends StatefulWidget {
  const MusicLibrary({super.key, required this.music, this.query = '', this.focus = false, this.favorites = false});
  final MusicSession music;
  final String query;
  final bool focus, favorites;
  @override
  State<MusicLibrary> createState() => _MusicLibraryState();
}

class _MusicLibraryState extends State<MusicLibrary> {
  late final _field = TextEditingController(text: widget.query);
  final _inputFocus = FocusNode(debugLabel:'JIMI music query');
  late String _group = music.error && music.currentOpen != null && !widget.focus &&
      !widget.favorites && widget.query.isEmpty ? '离线可听' : '';
  MusicSession get music => widget.music;
  String get group => _query.isNotEmpty ? '' : _group;
  late String _query = widget.query.trim();
  int _attempt = 0;

  @override
  void initState() {
    super.initState();
    _field.addListener(_edited);
  }

  void _edited() {
    final value = _field.value;
    // Keep raw IME composition in the editor. Only committed text goes to
    // providers. A composition can finish without changing the string.
    if (value.isComposingRangeValid && !value.composing.isCollapsed) return;
    final text=value.text.trim();
    if (text != _query) setState(() => _query = text);
  }

  @override
  void dispose() {
    _field.removeListener(_edited);
    _inputFocus.dispose();
    _field.dispose();
    super.dispose();
  }

  Future<void> _add() async {
    if (!music.ready || music.picking) return;
    _inputFocus.unfocus();
    final added = await music.pick();
    if (mounted && added) Navigator.pop(context);
  }

  Future<void> _searchFolder(String query) async {
    if (!music.ready || music.picking || query.isEmpty) return;
    _inputFocus.unfocus();
    final added = await music.pick(folder:true, folderQuery:query);
    if (mounted && added && ModalRoute.of(context)?.isCurrent == true) {
      Navigator.pop(context);
    }
  }

  void _offline() {
    _inputFocus.unfocus();
    _field.clear();
    setState(() => _group = '离线可听');
  }

  void _sources() {
    _inputFocus.unfocus();
    musicSheet<void>(context,music,MusicSources(music:music));
  }

  // Header and filters collapse around a stable editor. Never swap its
  // element with an adjacent Padding while the platform is attaching the IME.
  Widget _fold(bool show, Widget child) => TweenAnimationBuilder<double>(
    tween:Tween(end:show ? 1.0 : 0.0),curve:Curves.easeOutCubic,
    duration:MediaQuery.disableAnimationsOf(context) ? Duration.zero : const Duration(milliseconds:170),
    child:child,builder:(_,progress,body)=>ClipRect(child:Align(
      heightFactor:progress,alignment:Alignment.topCenter,
      child:IgnorePointer(ignoring:!show,child:Opacity(opacity:progress,child:body)),
    )),
  );

  @override
  Widget build(BuildContext context) {
    final keyboard = MediaQuery.viewInsetsOf(context).bottom > 0;
    return FractionallySizedBox(heightFactor:.90,
      child:ListenableBuilder(listenable:music,builder:(context,_)=>LayoutBuilder(
        builder:(inner,box){
          final small = box.maxHeight < 210;
          final filters = ['',if (music.collection.isNotEmpty) '离线可听',
            if (music.collection.values.any((item)=>item.vocal)) '人声',
            if (music.library.any((s)=>s.source.isEmpty)) '本机'];
          return Column(children:[
            _fold(!keyboard && !small,Padding(padding:const EdgeInsets.symmetric(horizontal:16),
              child:Row(children:[
                Expanded(child:Text(widget.favorites?'我喜欢的音乐':'音乐',
                    style:Theme.of(context).textTheme.headlineSmall,maxLines:1,overflow:TextOverflow.ellipsis)),
                if (!widget.favorites) ...[
                  IconButton(tooltip:'添加歌曲',onPressed:music.ready && !music.picking ? _add : null,
                    icon:const Icon(Icons.add_rounded)),
                  IconButton(tooltip:'音乐来源',onPressed:_sources,icon:const Icon(Icons.more_horiz_rounded)),
                ],
                IconButton(tooltip:'关闭',onPressed:()=>Navigator.pop(context),icon:const Icon(Icons.close_rounded)),
              ]))),
            Padding(key:const ValueKey('music-query-slot'),padding:const EdgeInsets.fromLTRB(16,4,16,4),
              child:ValueListenableBuilder<TextEditingValue>(valueListenable:_field,
                builder:(_,value,_)=>TextField(focusNode:_inputFocus,controller:_field,autofocus:widget.focus,
                  textInputAction:TextInputAction.search, maxLength:120,
                  onSubmitted:(text){
                    final next=text.trim();
                    setState(() { _query=next; _attempt++; });
                  },
                  decoration:InputDecoration(hintText:'搜索歌名或歌手',counterText:'',
                    prefixIcon:const Icon(Icons.search_rounded),
                    suffixIcon:value.text.isEmpty ? null : IconButton(tooltip:'清除',
                      icon:const Icon(Icons.cancel_rounded),onPressed:(){
                        _field.clear();
                        _inputFocus.requestFocus();
                      }),
                    filled:true,isDense:small,
                    border:OutlineInputBorder(borderRadius:BorderRadius.circular(22),borderSide:BorderSide.none)),
                ))),
            _fold(!keyboard && !small && !widget.favorites && _query.isEmpty && filters.length>1,
              SizedBox(height:48, child:ListView(scrollDirection:Axis.horizontal,
                padding:const EdgeInsets.symmetric(horizontal:14),
                children:[for(final value in filters)
                  Padding(padding:const EdgeInsets.only(right:7),child:Center(child:ChoiceChip(
                    showCheckmark:false,visualDensity:VisualDensity.compact,selected:group==value,
                    side:BorderSide.none,shape:const StadiumBorder(),label:Text(value.isEmpty?'全部':value),
                    onSelected:(_)=>setState(()=>_group=value),
                  ))),
                if (!widget.favorites && music.ready)
                  Center(child:ActionChip(
                    avatar:const Icon(Icons.public_rounded,size:17),
                    label:const Text('更多歌曲'),
                    tooltip:'打开 nullrights 的音乐站',
                    visualDensity:VisualDensity.compact,
                    shape:const StadiumBorder(),side:BorderSide.none,
                    onPressed:()=>unawaited(music.call('openMusicSite')),
                  )),
              ]))),
            Expanded(child:MusicMatches(music:music,query:_query,favorites:widget.favorites,group:group,
              submit:_attempt, addFiles:_add, searchFolder:_searchFolder,
              manageSources:_sources, offline:_offline, play:(song)=>Navigator.pop(context,song))),
            if (!small && music.message.isNotEmpty)
              Padding(padding:const EdgeInsets.symmetric(horizontal:16,vertical:6),
                child:Text(music.message,maxLines:2,overflow:TextOverflow.ellipsis,textAlign:TextAlign.center)),
          ]);
        })));
  }
}

class LyricSettings extends StatefulWidget {
  const LyricSettings({super.key, required this.music});
  final MusicSession music;
  @override
  State<LyricSettings> createState() => _LyricSettingsState();
}

class _LyricSettingsState extends State<LyricSettings> {
  MusicSession get music => widget.music;
  late final _title = TextEditingController(text: music.taggedTitle);
  late final _artist = TextEditingController(text: music.artist);
  late String _key = music.key;
  @override
  void dispose() {
    _title.dispose();
    _artist.dispose();
    super.dispose();
  }

  Future<void> _enable(bool enable) async {
    final selected = music.key;
    if (enable && !await _confirm(context, music, '自动匹配同步歌词？',
        '使用歌词服务查询当前歌曲的时间轴。仅发送歌名、歌手、专辑和时长，'
        '不发送音乐文件或 JIMI 账号。可随时关闭。', '开启')) return;
    if (!mounted || music.closed.value || selected != music.key) return;
    await music.call('online', {'value': enable, 'publicTrack':music.publicTrack});
  }

  @override
  Widget build(BuildContext context) => ListenableBuilder(listenable: music, builder: (context, _) {
    if (_key != music.key) {
      _key = music.key;
      _title.text = music.taggedTitle;
      _artist.text = music.artist;
    }
    final delta = music.delayMs;
    return SingleChildScrollView(padding: const EdgeInsets.fromLTRB(20, 0, 20, 18), child: Column(
      mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.stretch, children: [
        Text(music.title, maxLines: 1, overflow: TextOverflow.ellipsis,
            style: Theme.of(context).textTheme.titleLarge),
        MusicProgress(music: music),
        Text(music.lyricStatus),
        if (music.lyrics.cues.isNotEmpty) Row(mainAxisAlignment: MainAxisAlignment.spaceBetween, children: [
          TextButton(onPressed: () => music.correct(delta - 200), child: const Text('提前 0.2 秒')),
          TextButton(onPressed: () => music.correct(0), child: Text((delta/1000).toStringAsFixed(1) + ' 秒')),
          TextButton(onPressed: () => music.correct(delta + 200), child: const Text('延后 0.2 秒')),
        ]),
        SwitchListTile.adaptive(contentPadding: EdgeInsets.zero, title: const Text('自动匹配歌词'),
            subtitle:Text(music.publicTrack ? '公开歌曲 · 使用歌名、歌手和时长匹配' : '本机歌曲和个人曲库'),
            onChanged: _enable, value: music.online),
        if (music.online && !music.hasBound && music.lyrics.cues.isEmpty) ...[
          TextField(controller: _title, decoration: const InputDecoration(labelText: '歌名')),
          TextField(controller: _artist, decoration: const InputDecoration(labelText: '歌手')),
          TextButton(onPressed: music.looking ? null : () => music.lookup(_title.text, _artist.text),
              child: const Text('重新匹配')),
        ],
        if (music.message.isNotEmpty) Padding(padding: const EdgeInsets.symmetric(vertical: 6),
            child: Text(music.message, style: TextStyle(color: Theme.of(context).colorScheme.error))),
        FilledButton.tonalIcon(onPressed: music.picking || !music.hasTrack ? null : () => music.pick(lrc: true),
          icon: const Icon(Icons.lyrics_outlined), label: const Text('导入本地歌词（LRC / TXT）')),
        if (music.hasBound) TextButton(onPressed: music.unbind, child: const Text('解除歌词关联')),
      ],
    ));
  });
}
