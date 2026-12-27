import 'package:engine_motion/glass.dart';
import 'package:engine_motion/manual.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import 'glass_chrome.dart';
import 'runtime_panel.dart';
import 'runtime_scope.dart';

/// A single scrollable document. Navigation back to the host belongs to the
/// same MotionFlow as other sections, including Android's system back action.
class EngineManual extends StatefulWidget {
  const EngineManual({super.key, required this.onBack, this.asTab = false});
  final VoidCallback onBack;

  /// In the manual tab, the host owns navigation and overlays its bar.
  final bool asTab;

  @override
  State<EngineManual> createState() => _EngineManualState();
}

class _EngineManualState extends State<EngineManual> {
  final _search = TextEditingController();
  final _scroll = ScrollController();
  final _heading = GlobalKey();
  String? _expanded;
  late Future<List<ManualTopic>> _chapters;

  @override
  void initState() {
    super.initState();
    _chapters = EngineManualLibrary.load();
  }

  @override
  void dispose() {
    _scroll.dispose();
    _search.dispose();
    super.dispose();
  }

  void _toIndex() {
    FocusScope.of(context).unfocus();
    _search.clear();
    _filter();
  }

  void _filter() {
    setState(() => _expanded = null);
    if (_scroll.hasClients) _scroll.jumpTo(0);
  }

  void _toggle(String id) {
    FocusScope.of(context).unfocus();
    setState(() => _expanded = _expanded == id ? null : id);
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted || _expanded != id) return;
      final heading = _heading.currentContext;
      if (heading != null) Scrollable.ensureVisible(heading);
    });
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      body: TideScene(
        gentle: true,
        child: SafeArea(
          bottom: !widget.asTab,
          child: Center(
            child: ConstrainedBox(
              constraints: const BoxConstraints(maxWidth: 700),
              child: Column(
                children: [
                  Padding(
                    padding: const EdgeInsets.fromLTRB(12, 5, 12, 6),
                    child: Row(
                      children: [
                        if (!widget.asTab)
                          GlassAction(
                            key: const ValueKey('manual-back'),
                            icon: Icons.arrow_back_rounded,
                            hint: '返回首页',
                            onPressed: widget.onBack,
                          ),
                        SizedBox(width: widget.asTab ? 6 : 12, height: 48),
                        Expanded(
                          child: Semantics(
                            header: true,
                            child: Text(
                              '引擎手册',
                              style: TextStyle(
                                fontSize: 23,
                                fontWeight: FontWeight.w700,
                                color: chromeInk,
                              ),
                            ),
                          ),
                        ),
                        if (_expanded == null &&
                            RuntimeScope.maybeOf(context) != null)
                          GlassAction(
                            key: const ValueKey('runtime-checks'),
                            icon: Icons.speed_rounded,
                            hint: '运行检查',
                            onPressed: () => showRuntimePanel(context),
                          ),
                        if (_expanded != null)
                          GlassAction(
                            key: const ValueKey('manual-index'),
                            icon: Icons.format_list_bulleted_rounded,
                            hint: '返回目录',
                            onPressed: _toIndex,
                          )
                        else
                          const Text('v0.13.0  ', style: _note),
                      ],
                    ),
                  ),
                  Expanded(
                    child: FutureBuilder<List<ManualTopic>>(
                      future: _chapters,
                      builder: (context, snapshot) {
                        if (snapshot.hasError) {
                          return Center(
                            child: GlassAction(
                              icon: Icons.refresh,
                              label: '重新加载离线手册',
                              onPressed:
                                  () => setState(
                                    () =>
                                        _chapters = EngineManualLibrary.load(),
                                  ),
                            ),
                          );
                        }
                        if (!snapshot.hasData) {
                          return const Center(
                            child: Text('正在打开手册…', style: _note),
                          );
                        }
                        return _contents(snapshot.requireData);
                      },
                    ),
                  ),
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }

  Widget _contents(List<ManualTopic> chapters) {
    final query = _search.text.trim();
    final results =
        query.isEmpty
            ? chapters
            : chapters
                .where((chapter) => chapter.matches(query))
                .toList(growable: false);
    return SingleChildScrollView(
      key: const ValueKey('manual-scroll'),
      controller: _scroll,
      keyboardDismissBehavior: ScrollViewKeyboardDismissBehavior.onDrag,
      padding: EdgeInsets.fromLTRB(
        15,
        6,
        15,
        widget.asTab ? 108 + MediaQuery.paddingOf(context).bottom : 36,
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          GlassControl(
            passThrough: true,
            radius: 25,
            tint: const Color(0xB8FFFFFF),
            child: TextField(
              key: const ValueKey('manual-search'),
              controller: _search,
              onChanged: (_) => _filter(),
              textInputAction: TextInputAction.search,
              style: const TextStyle(color: chromeInk, fontSize: 16),
              decoration: InputDecoration(
                border: InputBorder.none,
                prefixIcon: const Icon(
                  Icons.search_rounded,
                  color: chromeMuted,
                ),
                hintText: '搜索章节、用法或 API',
                hintStyle: _note,
                suffixIcon:
                    _search.text.isEmpty
                        ? null
                        : GlassAction(
                          key: const ValueKey('manual-clear'),
                          icon: Icons.close_rounded,
                          hint: '清除搜索',
                          onPressed: _toIndex,
                        ),
              ),
            ),
          ),
          if (results.isEmpty)
            const Padding(
              padding: EdgeInsets.symmetric(vertical: 32),
              child: Text('没有找到相关章节，请换个关键词。', style: _note),
            ),
          for (final chapter in results) ...[
            const SizedBox(height: 10),
            KeyedSubtree(
              key: chapter.id == _expanded ? _heading : null,
              child: _TopicHeader(
                chapter: chapter,
                opened: chapter.id == _expanded,
                onTap: () => _toggle(chapter.id),
              ),
            ),
            if (chapter.id == _expanded)
              _Article(key: ValueKey(chapter.id), chapter: chapter),
          ],
        ],
      ),
    );
  }
}

const _note = TextStyle(color: chromeMuted, fontSize: 14, height: 1.42);

const _icons = {
  'start': Icons.play_circle_outline_rounded,
  'fusion': Icons.bubble_chart_outlined,
  'glass': Icons.blur_on_rounded,
  'motion': Icons.swipe_rounded,
  'core': Icons.account_tree_outlined,
  'usage': Icons.bar_chart_rounded,
  'vault': Icons.lock_outline_rounded,
  'extend': Icons.extension_outlined,
  'troubleshooting': Icons.build_outlined,
  'tabs': Icons.photo_library_outlined,
  'model': Icons.view_in_ar_rounded,
  'interop': Icons.sensors_rounded,
};

class _TopicHeader extends StatelessWidget {
  const _TopicHeader({
    required this.chapter,
    required this.opened,
    required this.onTap,
  });
  final ManualTopic chapter;
  final bool opened;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    return GlassControl(
      key: ValueKey('manual-topic-${chapter.id}'),
      semanticLabel: '${chapter.title}。${chapter.summary}',
      expanded: opened,
      onPressed: onTap,
      radius: 24,
      tint: opened ? const Color(0xB8CCDEFF) : const Color(0x9CFFFFFF),
      padding: const EdgeInsets.symmetric(horizontal: 15, vertical: 14),
      child: Row(
        children: [
          Icon(
            _icons[chapter.id] ?? Icons.menu_book_rounded,
            color: const Color(0xFF334E8F),
            size: 25,
          ),
          const SizedBox(width: 12),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  chapter.title,
                  style: const TextStyle(
                    fontSize: 18,
                    fontWeight: FontWeight.w700,
                    color: chromeInk,
                  ),
                ),
                const SizedBox(height: 3),
                Text(chapter.summary, style: _note),
              ],
            ),
          ),
          const SizedBox(width: 6),
          Icon(
            opened ? Icons.expand_less : Icons.expand_more,
            color: chromeMuted,
          ),
        ],
      ),
    );
  }
}

/// The bundled chapters use H1, summary, H2, paragraphs and fenced examples.
/// Preserve the original example text, including indentation and blank lines.
class _Article extends StatelessWidget {
  const _Article({super.key, required this.chapter});
  final ManualTopic chapter;

  Iterable<Widget> _blocks() sync* {
    final raw = chapter.markdown.split('\n').skip(3).join('\n');
    final parts = raw.split('```');
    for (var i = 0; i < parts.length; i++) {
      if (i.isOdd) {
        final lines = parts[i].split('\n');
        yield _Example(
          id: '${chapter.id}-${i ~/ 2}',
          language: lines.first,
          source: lines.skip(1).join('\n').trimRight(),
        );
        continue;
      }
      for (final text in parts[i].trim().split('\n\n')) {
        if (text.isEmpty) continue;
        final heading = text.startsWith('## ');
        yield Padding(
          padding: EdgeInsets.only(top: heading ? 11 : 0, bottom: 10),
          child: Semantics(
            header: heading,
            child: Text(
              heading ? text.substring(3) : text,
              style: TextStyle(
                color: chromeInk,
                fontSize: heading ? 19 : 16,
                fontWeight: heading ? FontWeight.w700 : FontWeight.w400,
                height: heading ? 1.3 : 1.65,
              ),
            ),
          ),
        );
      }
    }
  }

  @override
  Widget build(BuildContext context) => Padding(
    padding: const EdgeInsets.only(top: 6),
    child: PaperGroup(
      padding: const EdgeInsets.fromLTRB(17, 10, 17, 9),
      child: SelectionArea(
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: _blocks().toList(),
        ),
      ),
    ),
  );
}

class _Example extends StatelessWidget {
  const _Example({
    required this.id,
    required this.source,
    required this.language,
  });
  final String id;
  final String source;
  final String language;

  // The shipped Dart samples use single-quoted strings. Keep the source and
  // whitespace untouched so copying a selection gives the same text as Copy.
  static final _tokens = RegExp(
    r"'[^'\n]*'|\b(?:import|class|enum|abstract|interface|extends|implements|const|final|void|return|async|await|try|finally|true|false)\b",
  );

  TextSpan _highlight() {
    if (language != 'dart') return TextSpan(text: source);
    final spans = <TextSpan>[];
    var start = 0;
    for (final token in _tokens.allMatches(source)) {
      if (token.start != start) {
        spans.add(TextSpan(text: source.substring(start, token.start)));
      }
      final text = token.group(0)!;
      spans.add(
        TextSpan(
          text: text,
          style: TextStyle(
            color:
                text.startsWith("'")
                    ? const Color(0xff92e8c8)
                    : const Color(0xffb4c9ff),
          ),
        ),
      );
      start = token.end;
    }
    spans.add(TextSpan(text: source.substring(start)));
    return TextSpan(children: spans);
  }

  Future<void> _copy(BuildContext context) async {
    var notice = '已复制代码';
    try {
      await Clipboard.setData(ClipboardData(text: source));
    } on PlatformException {
      notice = '无法写入剪贴板，请长按选中代码。';
    }
    if (!context.mounted) return;
    ScaffoldMessenger.of(context)
      ..hideCurrentSnackBar()
      ..showSnackBar(
        SnackBar(content: Text(notice), duration: const Duration(seconds: 2)),
      );
  }

  @override
  Widget build(BuildContext context) => Padding(
    padding: const EdgeInsets.only(bottom: 16),
    child: Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Row(
          children: [
            Expanded(child: Text(language.toUpperCase(), style: _note)),
            GlassAction(
              key: ValueKey('manual-copy-$id'),
              icon: Icons.copy_rounded,
              hint: '复制代码',
              onPressed: () => _copy(context),
            ),
          ],
        ),
        const SizedBox(height: 4),
        DecoratedBox(
          decoration: BoxDecoration(
            color: const Color(0xff17263e),
            borderRadius: BorderRadius.circular(14),
          ),
          child: SingleChildScrollView(
            scrollDirection: Axis.horizontal,
            padding: const EdgeInsets.all(14),
            child: Text.rich(
              _highlight(),
              key: ValueKey('manual-code-$id'),
              style: const TextStyle(
                color: Color(0xffe3f2ff),
                fontFamily: 'monospace',
                fontSize: 13,
                height: 1.55,
              ),
            ),
          ),
        ),
      ],
    ),
  );
}
