import 'dart:ui' show lerpDouble;
import 'dart:math' as math;

import 'package:flet/flet.dart';
import 'package:flutter/material.dart';

import 'oxygen_suggestion.dart';

const _headerHeight = 56.0;

Color _titleColor(Color start, Color end, double t, double opacity) {
  final color = Color.lerp(start, end, t)!;
  return color.withValues(alpha: color.a * opacity);
}

/// Page motion, title position, stacking and color all follow one scroll offset.
/// Only page changes cross the Flet bridge, irrespective of display refresh rate.
class OxygenSearchControl extends StatefulWidget {
  const OxygenSearchControl({super.key, required this.control});
  final Control control;
  @override
  State<OxygenSearchControl> createState() => _OxygenSearchControlState();
}

class _OxygenSearchControlState extends State<OxygenSearchControl> {
  late PageController pages;
  late int request;
  late bool history;
  late final ValueNotifier<int> visiblePage;
  // 对 Python 的逻辑编号固定为最近 0、小基米 1、搜索 2。禁用历史时 PageView 少一页，
  // 跳转前减去 first，报告变化和计算标题进度时加回来，避免权限变化后页签错位。
  int get first => history ? 0 : 1;

  @override
  void initState() {
    super.initState();
    history = widget.control.getBool('allow_history', true)!;
    request = widget.control.getInt('request', 0)!;
    pages = PageController(
      initialPage: widget.control.getInt('target', 2)!.clamp(first, 2) - first,
    );
    visiblePage = ValueNotifier(pages.initialPage + first);
  }

  void go(int logical) {
    if (!pages.hasClients || logical < first || logical > 2) return;
    FocusManager.instance.primaryFocus?.unfocus();
    pages.animateToPage(
      logical - first,
      duration: const Duration(milliseconds: 250),
      curve: Curves.easeOutCubic,
    );
  }

  @override
  void didUpdateWidget(covariant OxygenSearchControl oldWidget) {
    super.didUpdateWidget(oldWidget);
    // request 表示一次程序发起的导航。键盘、推荐词或回答刷新都会让控件收到更新，
    // 只看 target 会反复把用户手势拉回上一次程序选择的页面。
    final next = widget.control.getInt('request', 0)!;
    if (next == request) return;
    request = next;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) go(widget.control.getInt('target', 2)!);
    });
  }

  @override
  Widget build(BuildContext context) {
    final c = widget.control;
    final ink =
        c.getColor('ink', context) ?? Theme.of(context).colorScheme.onSurface;
    final muted = c.getColor('muted', context) ?? Colors.grey;
    final header = SafeArea(
      bottom: false,
      child: OxygenSearchHeader(
        position: pages,
        page: () => pages.hasClients && pages.position.hasContentDimensions
            ? (pages.page ?? pages.initialPage.toDouble()) + first
            : pages.initialPage.toDouble() + first,
        ink: ink,
        muted: muted,
        history: history,
        onAssistant: () => go(1),
        onHistory: () => go(0),
        assistantActions: c.buildWidget('assistant_actions'),
      ),
    );
    final floating = c.getBool('float_assistant_header', false)!;
    final media = MediaQuery.of(context);
    final headerExtent = media.padding.top + _headerHeight;

    Widget pane(String name) {
      final content = c.buildWidget(name) ?? const SizedBox.shrink();
      // 悬浮标题下，小基米需要整个高度来滚动消息，所以只把标题高度传给子页面处理首尾留白。
      // 普通搜索与最近列表直接留出顶部空间。如果再在外层统一套 Padding，聊天起点会重复下移。
      if (name == 'assistant') {
        final assistant = ValueListenableBuilder<int>(
          valueListenable: visiblePage,
          child: content,
          builder: (_, current, child) =>
              OxygenSuggestionStage(active: current == 1, child: child!),
        );
        if (!floating) return assistant;
        // The chat uses this inset for its floating quota and scroll start.
        // Painting the messages still uses the whole page behind the title.
        return MediaQuery(
          data: media.copyWith(
            padding: media.padding.copyWith(top: headerExtent),
          ),
          child: assistant,
        );
      }
      if (!floating) return content;
      return Padding(
        padding: EdgeInsets.only(top: headerExtent),
        child: content,
      );
    }

    final pager = NotificationListener<ScrollEndNotification>(
      onNotification: (event) {
        // 内层长回答和历史列表也会产生滚动结束通知。只接收当前 PageView 的结束状态，
        // 并在下一帧确认没有被新手势打断，再通知 Python 更新输入器、朗读状态和浮球位置。
        if (event.depth != 0 || event.metrics is! PageMetrics) return false;
        final page = (event.metrics as PageMetrics).page;
        if (page == null || (page - page.round()).abs() > .001) return false;
        final target = page.round() + first;
        if (target != visiblePage.value) {
          // A finger may cross the halfway point then reverse. Persist only
          // the settled page, after the final frame has finished painting.
          WidgetsBinding.instance.addPostFrameCallback((_) {
            if (!mounted ||
                !pages.hasClients ||
                !pages.position.hasContentDimensions ||
                pages.position.isScrollingNotifier.value ||
                ((pages.page ?? -1) + first - target).abs() > .001 ||
                visiblePage.value == target)
              return;
            FocusManager.instance.primaryFocus?.unfocus();
            visiblePage.value = target;
            widget.control.triggerEvent('change', {'index': target});
          });
        }
        return false;
      },
      child: PageView(
        controller: pages,
        // Lay out the neighbouring pane before its first frame becomes visible.
        allowImplicitScrolling: true,
        children: [
          if (history) pane('recent'),
          pane('assistant'),
          pane('search'),
        ],
      ),
    );
    return LayoutControl(
      control: c,
      child: floating
          ? Stack(
              fit: StackFit.expand,
              children: [
                pager,
                Positioned(top: 0, left: 0, right: 0, child: header),
              ],
            )
          : Column(
              children: [
                header,
                Expanded(child: pager),
              ],
            ),
    );
  }

  @override
  void dispose() {
    pages.dispose();
    visiblePage.dispose();
    super.dispose();
  }
}

/// The full glyphs travel with the pager, without a changing clipping window.
/// Text is measured once for a layout; a drag only changes position and color.
class OxygenSearchHeader extends StatelessWidget {
  const OxygenSearchHeader({
    super.key,
    required this.position,
    required this.page,
    required this.ink,
    required this.muted,
    required this.history,
    required this.onAssistant,
    required this.onHistory,
    this.assistantActions,
  });

  final Listenable position;
  final ValueGetter<double> page;
  final Color ink, muted;
  final bool history;
  final VoidCallback onAssistant, onHistory;
  final Widget? assistantActions;

  @override
  Widget build(BuildContext context) {
    const searchStyle = TextStyle(
      fontWeight: FontWeight.w700,
      fontSize: 28,
      height: 1,
    );
    const assistantStyle = TextStyle(
      fontWeight: FontWeight.w700,
      fontSize: 23,
      height: 1,
    );
    final direction = Directionality.of(context);
    final scaler = MediaQuery.textScalerOf(context);
    double widthOf(String text, TextStyle style) {
      final painter = TextPainter(
        text: TextSpan(text: text, style: style),
        maxLines: 1,
        textDirection: direction,
        textScaler: scaler,
      )..layout();
      final width = painter.width;
      painter.dispose();
      return width;
    }

    final searchWidth = widthOf('搜索', searchStyle);
    final assistantWidth = widthOf('小基米', assistantStyle);
    return SizedBox(
      height: _headerHeight,
      width: double.infinity,
      child: LayoutBuilder(
        builder: (context, bounds) {
          final searchEnd = (bounds.maxWidth - searchWidth) / 2;
          final assistantEnd = (bounds.maxWidth - assistantWidth) / 2;
          // Separate the two moving words briefly when they pass in depth. The
          // bounded arc keeps both x positions moving right even on narrow phones.
          final arc = math.min(
            36.0,
            math.max(0.0, math.min(searchEnd - 22, assistantEnd - 14)) /
                math.pi *
                .8,
          );
          return AnimatedBuilder(
            animation: position,
            builder: (context, _) {
              // 从搜索到小基米时 t 从 0 到 1，继续向最近页移动才会增加 historyT。
              // 两段共用连续的页位置，让位移、色彩和按钮透明度都可以随手势原路退回。
              final logicalPage = page();
              final t = (2 - logicalPage).clamp(0.0, 1.0);
              final historyT = (1 - logicalPage).clamp(0.0, 1.0);
              final motion = Curves.easeInOut.transform(t);
              final separation = math.sin(motion * math.pi) * arc;
              final search = Transform.translate(
                key: const ValueKey('oxygen-title-search'),
                offset: Offset(
                  lerpDouble(22, searchEnd, motion)! + separation,
                  lerpDouble(8, 25, motion)!,
                ),
                child: IgnorePointer(
                  child: Text(
                    '搜索',
                    maxLines: 1,
                    softWrap: false,
                    style: searchStyle.copyWith(
                      color: _titleColor(
                        ink,
                        muted,
                        t,
                        (1 - historyT) * lerpDouble(1, .42, t)!,
                      ),
                    ),
                  ),
                ),
              );
              final assistant = Transform.translate(
                key: const ValueKey('oxygen-title-assistant'),
                offset: Offset(
                  lerpDouble(14, assistantEnd, motion)! - separation,
                  lerpDouble(25, 8, motion)!,
                ),
                child: IgnorePointer(
                  child: Text(
                    '小基米',
                    maxLines: 1,
                    softWrap: false,
                    style: assistantStyle.copyWith(
                      color: _titleColor(
                        muted,
                        ink,
                        t,
                        (1 - historyT) * lerpDouble(.42, 1, t)!,
                      ),
                    ),
                  ),
                ),
              );
              return Stack(
                alignment: Alignment.topLeft,
                clipBehavior: Clip.none,
                children: [
                  // 文字位置由上面的连续变换决定，这里只交换堆叠顺序。两个标题都保留，
                  // 避免在滑动中点移除文字而出现一帧的空档。标题高度和点击区改动要一起核对下方入口。
                  if (t < .5) ...[
                    assistant,
                    search,
                  ] else ...[
                    search,
                    assistant,
                  ],
                  if (historyT > 0)
                    Positioned(
                      left: 18,
                      top: 13,
                      child: IgnorePointer(
                        child: Text(
                          '最近',
                          style: TextStyle(
                            fontSize: 24,
                            fontWeight: FontWeight.w700,
                            color: ink.withValues(alpha: ink.a * historyT),
                          ),
                        ),
                      ),
                    ),
                  if (logicalPage > 1.5)
                    Positioned(
                      left: 0,
                      top: 0,
                      bottom: 0,
                      width: 105,
                      child: Semantics(
                        label: '进入小基米',
                        button: true,
                        child: GestureDetector(
                          behavior: HitTestBehavior.opaque,
                          onTap: onAssistant,
                        ),
                      ),
                    ),
                  if (history && logicalPage > .55 && logicalPage < 1.5)
                    Align(
                      alignment: Alignment.centerLeft,
                      child: IconButton(
                        tooltip: '最近对话',
                        icon: Icon(Icons.drag_handle_rounded, color: ink),
                        onPressed: onHistory,
                      ),
                    ),
                  if (assistantActions != null && t > 0 && historyT < 1)
                    Positioned(
                      top: 0,
                      bottom: 0,
                      right: 8,
                      child: Center(
                        child: IgnorePointer(
                          ignoring: (logicalPage - 1).abs() > .001,
                          child: Opacity(
                            opacity: motion * (1 - historyT),
                            child: assistantActions!,
                          ),
                        ),
                      ),
                    ),
                  if (logicalPage < .5)
                    Align(
                      alignment: Alignment.centerRight,
                      child: IconButton(
                        tooltip: '返回小基米',
                        icon: Icon(Icons.chevron_right_rounded, color: ink),
                        onPressed: onAssistant,
                      ),
                    ),
                ],
              );
            },
          );
        },
      ),
    );
  }
}
