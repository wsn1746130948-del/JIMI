part of 'music_library.dart';

/// This connection belongs to a personal music server, independently of
/// JIMI login and of the restricted JS plugin context. Never persist the form.
class _ConnectLibrary extends StatefulWidget {
  const _ConnectLibrary({required this.music});
  final MusicSession music;
  @override
  State<_ConnectLibrary> createState() => _ConnectLibraryState();
}

class _ConnectLibraryState extends State<_ConnectLibrary> {
  final _address = TextEditingController();
  final _key = TextEditingController();
  bool _testing = false;
  String _error = '';

  @override
  void dispose() {
    _address.dispose();
    _key.dispose();
    super.dispose();
  }

  Future<void> _connect() async {
    if (_testing) return;
    final endpoint = _address.text.trim();
    final url = Uri.tryParse(endpoint);
    if (url == null || url.scheme != 'https' || !url.host.contains('.') || url.hasQuery ||
        url.hasFragment || url.userInfo.isNotEmpty || url.port != 443 || _key.text.trim().isEmpty) {
      setState(() => _error = '请输入曲库的 HTTPS 域名地址和 API Key');
      return;
    }
    final music = widget.music;
    FocusScope.of(context).unfocus();
    final replace = music.sources.any((s)=>s.server) ? '连接成功后仅替换原个人曲库。' : '';
    if (!await _confirm(context,music,'连接 ${url.host}？',
        '将向该曲库发送专用 API Key 验证连接。可在音乐页搜索、播放自己的音乐并获取对应封面和歌词。'
        '普通搜索默认不接入。$replace','连接') || !mounted) return;
    setState(() { _testing = true; _error = ''; });
    final pending = music.call('connectLibrary', {'address':endpoint,'token':_key.text.trim()});
    _key.clear();
    final ok = await pending;
    if (!mounted || music.closed.value) return;
    if (ok == true) {
      music.inform('已连接个人曲库');
      Navigator.pop(context);
    } else {
      setState(() {
        _testing = false;
        _error = music.message.isNotEmpty ? music.message : '连接或保存失败，原来源已保留';
      });
    }
  }

  @override
  Widget build(BuildContext context) => SingleChildScrollView(
    padding: const EdgeInsets.fromLTRB(20,0,20,18),
    child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, mainAxisSize: MainAxisSize.min, children: [
      Text('连接个人曲库',style:Theme.of(context).textTheme.titleLarge),
      const SizedBox(height: 12),
      const Text('适用于支持 API Key 的 Navidrome / OpenSubsonic 服务。只播放你有权使用的曲库。'
          '使用公网 HTTPS 地址，密钥在本机加密保存。不要填写 JIMI 账号密码。'),
      const SizedBox(height: 14),
      TextField(controller:_address, enabled:!_testing, keyboardType:TextInputType.url,
        autocorrect:false, enableSuggestions:false, textInputAction:TextInputAction.next,
        decoration: const InputDecoration(labelText:'曲库地址', hintText:'https://music.example.org')),
      const SizedBox(height: 10),
      TextField(controller:_key, enabled:!_testing, obscureText:true, autocorrect:false,
        enableSuggestions:false, enableIMEPersonalizedLearning:false,
        onSubmitted: (_) => _connect(),
        decoration: const InputDecoration(labelText:'曲库专用 API Key')),
      if (_error.isNotEmpty) Text(_error,style:TextStyle(color:Theme.of(context).colorScheme.error)),
      const SizedBox(height: 18),
      FilledButton(onPressed:_testing ? null : _connect, child:Text(_testing ? '正在连接…' : '验证并连接')),
    ]),
  );
}

Future<void> importMusicSource(BuildContext context, MusicSession music,
    {bool duru=false,bool audius=false,bool lxOnline=false}) async {
  if (music.closed.value || !music.ready || music.picking) return;
  FocusScope.of(context).unfocus();
  final row = await music.call(lxOnline ? 'pickLxOnline' :
      audius ? 'pickAudius' : duru ? 'pickDuru' : 'pickProvider');
  if (row is! Map || !context.mounted || music.closed.value) return;
  var item = MusicSourceInfo(row);
  if (item.lx && !item.lxOnline && item.count==0) {
    // Neither file is an audio catalogue by itself. Match only the selected
    // export; the script is inspected after the final explicit confirmation.
    final choose=await _confirm(context,music,'选择洛雪歌单',
      '已识别自定义源「${item.name}」。请在洛雪桌面版的设置中导出歌曲列表，再选择 .lxmc 或 JSON 歌单。'
      '只读取曲目信息，不读取账号、设置和本机路径。','选择歌单');
    if (!choose || !context.mounted || music.closed.value) {
      await music.call('forgetCandidate');
      return;
    }
    final paired=await music.call('pickLxPlaylist',{'id':item.id});
    if (paired is! Map || paired['id']!=item.id || paired['lx']!=true ||
        !context.mounted || music.closed.value) {
      await music.call('forgetCandidate');
      return;
    }
    item=MusicSourceInfo(paired);
  }
  final sites = item.hosts.isEmpty ? '无联网权限' : item.hosts.join('\n');
  final replace = item.lyricsOnly && music.lyricProvider != null ? '会替换已有的歌词插件。\n\n' :
      !item.lyricsOnly && music.primaryMusic != null ? '将设为首选，保留其他来源。\n\n' : '';
  final detail = item.audius ? '音乐页将读取 Audius 公开周榜并提交搜歌关键词。播放时会访问平台为本曲提供的 HTTPS 音频与封面节点，可能使用移动流量。不需要填写 JIMI 密码。'
      : item.bundled ? '26 首 DURU-AI 发布的 CC0 配乐。歌名在本机搜索，选歌后从 GitHub 联网播放。'
      : item.lyricsOnly ? '这是歌词插件。启用自动匹配后，它可用歌名、歌手和时长向下列站点查询歌词，不提供音频。'
      : item.lxOnline ? '音乐页按歌名或歌手查询酷狗公开目录，洛雪适配器只显示返回完整播放地址的候选。'
      : item.lxBuiltin ? '已识别洛雪歌单。内置适配器会在本机查找歌曲，用匹配的曲目编号向对应平台查询可用录音。无需导入脚本。'
      : item.lx ? '歌单中有 ${item.count} 条曲目。仅在本机查找，匹配到的歌名、歌手、编号和版本信息会交给这个脚本，它可以访问下列站点。实际播放取决于你的曲库权限。'
      : item.script ? '只导入你信任的插件。插件会收到音乐页的搜索词，可向下列站点查询歌曲、封面、歌词和播放地址。'
      : item.listed > 0 ? '歌单共 ${item.listed} 项，可导入 ${item.count} 首含 HTTPS 地址的歌曲。'
        '不导入备份中的插件、设置和账号。播放时直接访问下列站点。'
      : '包含 ${item.count} 首歌曲。播放时会直接访问歌单中的站点。';
  final postNote = item.requestsPost
      ? '\n\n这个插件还会请求 POST 权限，可向以下站点提交 JSON 或表单。导入后可在音乐来源里单独允许。' : '';
  final agree = await _confirm(context, music, item.audius ? '启用 Audius？' : '导入「${item.name}」？',
    '$replace${detail}${item.audius || item.bundled ? "" : "请确认你有权使用此来源。"}$postNote\n\n$sites\n\n普通搜索默认不接入此来源。', item.audius ? '启用' : '导入');
  if (!agree || !context.mounted || music.closed.value) {
    await music.call('forgetCandidate');
    return;
  }
  final post = item.requestsPost && await _confirm(context, music, '允许插件发送 POST 请求？',
    '「${item.name}」可向已列出的站点提交查询数据。拒绝后仍会导入插件，但只能发 GET 请求。'
    '不会提供 JIMI 账号、聊天或个人曲库密钥。','允许');
  if (music.closed.value || !context.mounted) return;
  music.inform('正在检查音乐来源…');
  final ok = await music.call('providerChange', {'id':item.id,'ordinary':false,'post':post});
  if (music.closed.value) return;
  if (ok == true && (item.audius || item.bundled || item.lxOnline) && context.mounted && ModalRoute.of(context)?.isCurrent == true) {
    music.inform('');
    Navigator.pop(context);
  } else {
    if (ok == true) {
      music.inform('已导入音乐来源');
    } else if (music.message == '正在检查音乐来源…' || music.message.isEmpty) {
      music.inform('无法启用此来源，请检查插件兼容性');
    }
  }
}

class MusicSources extends StatelessWidget {
  const MusicSources({super.key, required this.music});
  final MusicSession music;

  Future<void> _post(BuildContext context, MusicSourceInfo source, bool allow) async {
    if (allow && !await _confirm(context,music,'允许插件发送 POST 请求？',
        '「${source.name}」将可向已确认的站点发送 JSON 或表单数据。普通搜索权限单独控制。','允许')) return;
    if (music.closed.value || !music.sources.contains(source)) return;
    await music.call('providerChange',{'id':source.id,'ordinary':source.ordinary,'post':allow});
  }

  Future<void> _allow(BuildContext context, MusicSourceInfo source, bool allow) async {
    if (allow && !await _confirm(context, music, '普通搜索也查询这个来源？',
        source.audius ? '在 Oxygen 提交的普通搜索词将发送给 Audius 查找歌曲。不会发送聊天或 AI 对话。'
          : source.server ? '在 Oxygen 提交的普通搜索词会发送到个人曲库 ${source.hosts.join("、")}。不发送聊天和 AI 对话。'
          : source.lxOnline ? '普通搜索词会发送到酷狗公开目录查找歌曲，不会发送聊天或 AI 对话。'
          : source.lx ? '仅在本机歌单中匹配普通搜索词。匹配到的曲目信息可由「${source.name}」发送给已确认的站点，不包含聊天和 AI 对话。'
          : source.script && !source.bundled ? '在 Oxygen 提交的普通搜索词会交给「${source.name}」。插件可将关键词发送给已确认的站点。不会发送聊天和 AI 对话。'
          : '在 Oxygen 提交的普通搜索词会在手机上匹配这份歌单，播放时才连接音频站点。', '允许')) return;
    if (!music.sources.contains(source) || music.closed.value) return;
    await music.call('providerChange', {'id': source.id, 'ordinary': allow});
  }

  Widget _sourceCard(BuildContext context, MusicSourceInfo item) {
    final style = Theme.of(context);
    final first = item == music.primaryMusic;
    final kind = item.audius ? '公开曲库' : item.server ? '个人曲库' : item.lyricsOnly ? '歌词插件'
        : item.bundled ? '内置配乐' : item.lxOnline ? '在线搜歌' :
          item.lx ? '洛雪音源 · ${item.count} 条' : item.script ? '音乐插件' : '${item.count} 首';
    return Padding(key:ValueKey(item.id),padding:const EdgeInsets.only(bottom:10),
      child:Material(color:style.colorScheme.surfaceContainer,
        borderRadius:BorderRadius.circular(18),clipBehavior:Clip.antiAlias,
        child:Padding(padding:const EdgeInsets.fromLTRB(14,8,8,6),
      child: Column(crossAxisAlignment:CrossAxisAlignment.stretch,children:[
        Row(children:[
          Expanded(child:Text(item.name,maxLines:2,overflow:TextOverflow.ellipsis,
            style:style.textTheme.titleMedium?.copyWith(fontWeight:FontWeight.w600))),
          if (first) Padding(padding:const EdgeInsets.symmetric(horizontal:6),child:Text('首选',
              style:style.textTheme.labelMedium?.copyWith(color:style.colorScheme.primary)))
          else if (!item.lyricsOnly)
            TextButton(onPressed:()=>music.call('providerPrefer',{'id':item.id}),child:const Text('设为首选')),
          IconButton(tooltip:'移除来源',color:style.colorScheme.error,icon:const Icon(Icons.remove_circle_outline_rounded),
            onPressed:() async {
              if (await _confirm(context,music,'移除「${item.name}」？',
                  '将停止此来源的播放并移除访问权限，保留其他来源和本机文件。','移除')
                  && music.sources.contains(item)) {
                await music.call('providerRemove',{'id':item.id});
              }
            }),
        ]),
        Text([kind,...item.hosts].join(' · '),maxLines:2,overflow:TextOverflow.ellipsis,
          style:style.textTheme.bodySmall?.copyWith(color:style.colorScheme.onSurfaceVariant)),
        if (item.requestsPost)
          SwitchListTile.adaptive(contentPadding:EdgeInsets.zero,dense:true,title:const Text('允许插件使用 POST 查询'),
              value:item.postAllowed,onChanged:(v)=>_post(context,item,v)),
        if (item.lyricsOnly)
          TextButton(onPressed:()=>musicSheet<void>(context,music,LyricSettings(music:music)),
            child:const Text('设置自动匹配歌词'))
        else SwitchListTile.adaptive(contentPadding:EdgeInsets.zero,dense:true,
          title:const Text('普通搜索也查这个来源'),value:item.ordinary,onChanged:(v)=>_allow(context,item,v)),
      ]))));
  }

  @override
  Widget build(BuildContext context) => ListenableBuilder(listenable: music, builder: (context, _) {
    final theme = Theme.of(context);
    return SingleChildScrollView(padding: const EdgeInsets.fromLTRB(20,0,20,20),
      child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.stretch, children: [
        Row(children: [
          Expanded(child: Text('音乐来源', style: theme.textTheme.headlineSmall?.copyWith(fontWeight: FontWeight.w600))),
          IconButton(onPressed: () => Navigator.pop(context), icon: const Icon(Icons.close_rounded), tooltip:'关闭'),
        ]),
        const SizedBox(height: 10),
        if (music.sources.isNotEmpty) ...[
          if (music.audioSources.length>1)
            Padding(padding:const EdgeInsets.only(bottom:10),
              child:Text('同一录音优先使用首选来源，播放失败时自动切换。',style:theme.textTheme.bodySmall)),
          for (final item in music.sources) _sourceCard(context,item),
        ],
        if (!music.sources.any((s)=>s.lxOnline))
          ListTile(contentPadding:EdgeInsets.zero,leading:const Icon(Icons.music_note_rounded),
            title:const Text('洛雪 · 酷狗'),subtitle:const Text('恢复内置在线搜歌'),
            trailing:const Icon(Icons.add_circle_outline_rounded),
            onTap:()=>importMusicSource(context,music,lxOnline:true)),
        if (!music.sources.any((s)=>s.audius))
          ListTile(contentPadding:EdgeInsets.zero,leading:const Icon(Icons.public_rounded),
            title:const Text('Audius 在线音乐'),
            subtitle:const Text('公开曲库 · 热榜与搜索'),
            trailing:const Icon(Icons.add_circle_outline_rounded),
            onTap:()=>importMusicSource(context,music,audius:true)),
        if (music.collection.isNotEmpty)
          ListTile(contentPadding:EdgeInsets.zero,leading:const Icon(Icons.album_outlined),
            title:Text('开放曲库 · ${music.collection.length} 首'),
            subtitle:Text('人声与轻音乐 · 含 ${music.collection.values.where((s)=>s.included).length} 首离线音乐 · CC0')),
        if (!music.sources.any((s)=>s.bundled))
          ListTile(contentPadding:EdgeInsets.zero,leading:const Icon(Icons.piano_outlined),
            title:const Text('DURU 独立配乐 · 26 首'),
            subtitle:const Text('内置 MusicFree 兼容插件 · 联网播放'),
            trailing: const Icon(Icons.chevron_right_rounded),
            onTap:()=>importMusicSource(context,music,duru:true)),
        ListTile(contentPadding: EdgeInsets.zero, leading: const Icon(Icons.phone_android_rounded),
          title: const Text('本机音乐'), subtitle: const Text('由系统文件选择器授权，原文件保留在手机上'),
          trailing: IconButton(tooltip:'选择本机歌曲', onPressed: () => music.pick(), icon: const Icon(Icons.add))),
        ListTile(contentPadding: EdgeInsets.zero, leading: const Icon(Icons.folder_open_rounded),
          title: const Text('添加音乐文件夹'),
          subtitle: const Text('仅查看所选文件夹和子目录，配对同名歌词。最多保留 80 首，添加后播放第一首。'),
          trailing: const Icon(Icons.chevron_right_rounded),
          onTap: music.picking ? null : () async {
            final ok = await music.pick(folder:true);
            if (ok && context.mounted && ModalRoute.of(context)?.isCurrent == true) Navigator.pop(context);
          }),
        ListTile(contentPadding: EdgeInsets.zero, leading: const Icon(Icons.lyrics_outlined),
          title: const Text('一起添加歌曲和歌词'),
          subtitle: const Text('多选音频和同名 LRC，保留手动关联的歌词'),
          trailing: const Icon(Icons.chevron_right_rounded),
          onTap: music.picking ? null : () async {
            final ok = await music.pick(pairs:true);
            if (ok && context.mounted && ModalRoute.of(context)?.isCurrent == true) Navigator.pop(context);
          }),
        const Divider(height: 24),
        Text('可直接选择洛雪 .lxmc 或 JSON 歌单。也支持 M3U、MusicFree 和自选插件。',
            style: theme.textTheme.bodyMedium?.copyWith(color: theme.colorScheme.onSurfaceVariant, height: 1.5)),
        const SizedBox(height: 16),
        FilledButton.icon(onPressed: () => importMusicSource(context, music),
            icon: const Icon(Icons.file_open_outlined),
            label: const Text('导入歌单或插件')),
        const SizedBox(height: 6),
        OutlinedButton.icon(
          icon: const Icon(Icons.cloud_outlined),
          label: Text(music.sources.any((s)=>s.server) ? '更换个人曲库' : '连接个人曲库'),
          onPressed: () => musicSheet<void>(context, music, _ConnectLibrary(music: music))),
        if (music.message.isNotEmpty) Padding(padding: const EdgeInsets.only(top: 10),
            child: Text(music.message, textAlign: TextAlign.center)),
        const SizedBox(height: 8),
        ExpansionTile(tilePadding: EdgeInsets.zero, title: const Text('支持哪些来源？'), children: [
          Padding(padding: const EdgeInsets.only(bottom:12), child: Text(
            '可同时添加 8 个来源，包含最多一个个人曲库和一个独立歌词插件。歌单需要 HTTPS 音频直链。部分 MusicFree 插件可用，'
            '支持 HTTPS GET 及单独授权的 POST 查询，脚本上限为 1.5 MiB、125 万字符。需要专用登录、'
            '特殊请求头、未提供的模块或分段播放的插件可能无法使用。',
            style:theme.textTheme.bodyMedium?.copyWith(height:1.5, color:theme.colorScheme.onSurfaceVariant))),
        ]),
        ExpansionTile(tilePadding: EdgeInsets.zero, title: const Text('其他播放方式'), children: [
          SwitchListTile.adaptive(contentPadding: EdgeInsets.zero, title: const Text('跟随 MusicFree'),
            subtitle: const Text('可选，仅控制另一应用的当前播放'), value: music.external,
            onChanged: (value) => music.call('source', {'external':value})),
          if (music.external) TextButton(onPressed: () => _launch(context, music), child: const Text('打开 MusicFree')),
        ]),
        if (music.library.isNotEmpty) TextButton.icon(
          icon:const Icon(Icons.delete_outline_rounded),label:const Text('清空播放列表'),
          onPressed:() async {
            if (await _confirm(context,music,'清空播放列表？',
                '将清除本机选曲和关联的歌词。保留音源设置和原始文件。','清空')) {
              await music.call('clear');
            }
          }),
      ]));
  });
}
