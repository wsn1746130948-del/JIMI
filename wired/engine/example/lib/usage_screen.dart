import 'dart:async';

import 'package:engine_motion/engine_motion.dart';
import 'package:engine_usage/usage_information.dart';
import 'package:flutter/material.dart';

import 'glass_chrome.dart';

/// Displays a read-only publication from the registered data module.
class UsageScreen extends StatefulWidget {
  const UsageScreen({
    super.key,
    required this.information,
    required this.onBack,
    required this.active,
  });

  final UsageInformation information;
  final VoidCallback onBack;

  /// True while the engine's current destination is this feature. The view
  /// may remain painted during its outgoing transition.
  final bool active;

  @override
  State<UsageScreen> createState() => _UsageScreenState();
}

class _UsageScreenState extends State<UsageScreen> with WidgetsBindingObserver {
  final _scroll = ScrollController(keepScrollOffset: false);
  late UsageSession _session;
  late StreamSubscription<UsageState> _subscription;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _bindSession();
    _updateVisibility();
  }

  void _bindSession() {
    _session = widget.information.openSession();
    _subscription = _session.changes.listen((_) {
      if (mounted) setState(() {});
    });
  }

  void _unbindSession() {
    unawaited(_subscription.cancel());
    _session.close();
  }

  void _updateVisibility() {
    final lifecycle = WidgetsBinding.instance.lifecycleState;
    unawaited(
      _session.setForeground(
        widget.active &&
            (lifecycle == null || lifecycle == AppLifecycleState.resumed),
      ),
    );
  }

  @override
  void didUpdateWidget(UsageScreen oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (!identical(oldWidget.information, widget.information)) {
      _unbindSession();
      _bindSession();
      _updateVisibility();
    } else if (oldWidget.active != widget.active) {
      _updateVisibility();
    }
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) =>
      _updateVisibility();

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _unbindSession();
    _scroll.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final publication = _session.state;
    final report = publication.report;
    final access = publication.access;
    final stateText = switch (publication.notice) {
      UsageNotice.cleared => '本次结果已清空。',
      UsageNotice.settingsUnavailable => '设备未能打开使用情况访问设置。',
      null => switch (access) {
        UsageAccess.checking => '正在检查授权…',
        UsageAccess.denied => '未授权使用情况访问。可返回继续体验动画。',
        UsageAccess.granted => publication.reading ? '正在读取本机统计…' : '已授权使用情况访问。',
        UsageAccess.unavailable => '当前无法取得系统统计或授权状态，请重新检查。',
      },
    };
    final headerHeight =
        (MediaQuery.textScalerOf(context).scale(18) * 1.4 + 38)
            .clamp(72.0, double.infinity)
            .toDouble();
    return Scaffold(
      body: GlassScene(
        theme: lightGlass,
        // A new access epoch also disposes the previous in-memory background
        // texture. It may have contained text from the previous report.
        key: ValueKey((_session, publication.revision)),
        backdropChanges: _scroll,
        backdrop: TideScene(
          gentle: true,
          child: SafeArea(
            child: Center(
              child: ConstrainedBox(
                constraints: const BoxConstraints(maxWidth: 640),
                child: CustomScrollView(
                  controller: _scroll,
                  slivers: [
                    SliverPadding(
                      padding: EdgeInsets.fromLTRB(16, headerHeight + 4, 16, 0),
                      sliver: SliverList.list(
                        children: [
                          PaperGroup(
                            child: Column(
                              crossAxisAlignment: CrossAxisAlignment.stretch,
                              children: [
                                const Text('最近 7 天的前台时长', style: _headline),
                                const SizedBox(height: 12),
                                const Text(
                                  '手动读取 Android 系统统计，查看今天及前 6 个自然日里各应用的前台时长及其类别贡献。所有计算在本机完成，结果仅在本次查看期间暂存。',
                                  style: _body,
                                ),
                                const SizedBox(height: 10),
                                const Text(
                                  '系统可能只保留部分历史，日统计的时间边界也可能有偏差。这里只能匹配当前可见的可启动应用，无法保证列全设备上的包或还原每次打开次数。',
                                  style: _secondary,
                                ),
                                const Divider(height: 26),
                                Semantics(
                                  liveRegion: true,
                                  child: Text(stateText, style: _stateStyle),
                                ),
                              ],
                            ),
                          ),
                          const SizedBox(height: 12),
                          Wrap(
                            spacing: 8,
                            runSpacing: 8,
                            children: [
                              if (access == UsageAccess.granted)
                                GlassAction(
                                  key: const ValueKey('usage-query'),
                                  icon: Icons.query_stats_rounded,
                                  label: '读取最近 7 天',
                                  prominent: true,
                                  onPressed:
                                      publication.reading
                                          ? null
                                          : _session.refresh,
                                ),
                              if (access == UsageAccess.denied ||
                                  access == UsageAccess.granted)
                                GlassAction(
                                  key: const ValueKey('usage-settings'),
                                  icon: Icons.tune_rounded,
                                  label: '前往系统设置',
                                  prominent: access == UsageAccess.denied,
                                  onPressed: _session.openSettings,
                                ),
                              if (access == UsageAccess.unavailable)
                                GlassAction(
                                  icon: Icons.refresh_rounded,
                                  label: '重新检查授权',
                                  prominent: true,
                                  onPressed: _session.checkAccess,
                                ),
                              if (publication.reading || report != null)
                                GlassAction(
                                  key: const ValueKey('usage-clear'),
                                  icon: Icons.delete_outline_rounded,
                                  label: '清空结果',
                                  onPressed: _session.clear,
                                ),
                            ],
                          ),
                          if (report != null) ..._summary(report),
                        ],
                      ),
                    ),
                    if (report != null) ..._appGroups(report),
                    const SliverToBoxAdapter(child: SizedBox(height: 32)),
                  ],
                ),
              ),
            ),
          ),
        ),
        child: SafeArea(
          child: Align(
            alignment: Alignment.topCenter,
            child: ConstrainedBox(
              constraints: const BoxConstraints(maxWidth: 640),
              child: SizedBox(
                height: headerHeight,
                child: _UsageNavigation(onBack: widget.onBack),
              ),
            ),
          ),
        ),
      ),
    );
  }

  List<Widget> _summary(UsageReport report) {
    return [
      const SizedBox(height: 20),
      PaperGroup(
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            const Text('本次查询', style: _sectionTitle),
            const SizedBox(height: 6),
            Text(
              '${_localTime(report.startMs)} 至 ${_localTime(report.endMs)}',
              style: _secondary,
            ),
            const SizedBox(height: 10),
            Text(
              report.totalForegroundMs == 0
                  ? '已授权，此窗口内没有可计量的前台用量。'
                  : '前台时长合计 ${_duration(report.totalForegroundMs)}',
              style: _stateStyle,
            ),
          ],
        ),
      ),
      const SizedBox(height: 12),
      PaperGroup(
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            const Text('类别用量', style: _sectionTitle),
            const SizedBox(height: 6),
            const Text(
              '仅根据已识别的应用包归类。展开类别可查看贡献来源。时长仅描述本次窗口内的使用情况，无法据此判断喜好。',
              style: _secondary,
            ),
            const SizedBox(height: 8),
            if (report.categories.isEmpty)
              const Text('暂无可汇总的类别用量。', style: _body),
          ],
        ),
      ),
    ];
  }

  List<Widget> _appGroups(UsageReport report) {
    return [
      for (final item in report.categories)
        _Disclosure(
          key: ValueKey('usage-category-${item.category.name}'),
          title: item.category.label,
          subtitle: _duration(item.foregroundMs),
          apps: item.apps,
        ),
      _Disclosure(
        key: const ValueKey('usage-visible-apps'),
        title: '可见的可启动应用',
        subtitle: '${report.visibleApps.length} 个应用，含零时长',
        apps: report.visibleApps,
        emptyMessage: '没有符合条件的可见应用。',
      ),
      _Disclosure(
        key: const ValueKey('usage-unmatched-apps'),
        title: '未匹配可见名称的记录',
        subtitle:
            '${report.unmatchedApps.length} 个包 · ${_duration(report.unmatchedForegroundMs)}',
        apps: report.unmatchedApps,
        emptyMessage: '没有未匹配记录。',
      ),
    ];
  }
}

const _headline = TextStyle(
  color: chromeInk,
  fontSize: 26,
  fontWeight: FontWeight.w700,
  height: 1.25,
);
const _sectionTitle = TextStyle(
  color: chromeInk,
  fontSize: 20,
  fontWeight: FontWeight.w700,
  height: 1.3,
);
const _stateStyle = TextStyle(
  color: chromeInk,
  fontSize: 16,
  fontWeight: FontWeight.w600,
  height: 1.4,
);
const _body = TextStyle(color: chromeInk, fontSize: 15, height: 1.5);
const _secondary = TextStyle(color: chromeMuted, fontSize: 14, height: 1.5);

class _UsageNavigation extends StatelessWidget {
  const _UsageNavigation({required this.onBack});
  final VoidCallback onBack;
  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.symmetric(horizontal: 16),
      child: Align(
        alignment: Alignment.centerLeft,
        child: Row(
          mainAxisSize: MainAxisSize.min,
          children: [
            GlassAction(
              key: const ValueKey('usage-back'),
              icon: Icons.arrow_back_rounded,
              hint: '返回',
              onPressed: onBack,
            ),
            const SizedBox(width: 8),
            Flexible(
              child: IgnorePointer(
                child: GlassControlSurface(
                  radius: 24,
                  tint: const Color(0x55EFF7FF),
                  child: Padding(
                    padding: const EdgeInsets.symmetric(
                      horizontal: 16,
                      vertical: 9,
                    ),
                    child: Semantics(
                      header: true,
                      child: const Text('本机用量', style: _stateStyle),
                    ),
                  ),
                ),
              ),
            ),
          ],
        ),
      ),
    );
  }
}

class _Disclosure extends StatefulWidget {
  const _Disclosure({
    super.key,
    required this.title,
    required this.subtitle,
    required this.apps,
    this.emptyMessage = '暂无可汇总的类别用量。',
  });
  final String title;
  final String subtitle;
  final List<AppUsage> apps;
  final String emptyMessage;

  @override
  State<_Disclosure> createState() => _DisclosureState();
}

class _DisclosureState extends State<_Disclosure> {
  bool _expanded = false;

  @override
  Widget build(BuildContext context) => SliverPadding(
    padding: const EdgeInsets.fromLTRB(16, 10, 16, 0),
    sliver: SliverMainAxisGroup(
      slivers: [
        SliverToBoxAdapter(
          child: GlassControl(
            expanded: _expanded,
            semanticLabel: '${widget.title}，${widget.subtitle}',
            onPressed: () => setState(() => _expanded = !_expanded),
            radius: 22,
            tint: const Color(0x35E3F1F8),
            padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 12),
            child: Row(
              children: [
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(widget.title, style: _stateStyle),
                      Text(widget.subtitle, style: _secondary),
                    ],
                  ),
                ),
                Icon(
                  _expanded
                      ? Icons.keyboard_arrow_up_rounded
                      : Icons.keyboard_arrow_down_rounded,
                  color: chromeInk,
                ),
              ],
            ),
          ),
        ),
        if (_expanded)
          SliverPadding(
            padding: const EdgeInsets.only(top: 5),
            sliver: DecoratedSliver(
              // Same outline as PaperGroup, spanning a single lazy sliver.
              decoration: BoxDecoration(
                color:
                    MediaQuery.highContrastOf(context)
                        ? Colors.white
                        : const Color(0xEFFFFFFF),
                border: Border.all(color: const Color(0xCCFFFFFF)),
                borderRadius: BorderRadius.circular(26),
              ),
              sliver: SliverPadding(
                padding: const EdgeInsets.all(8),
                sliver: _rows(),
              ),
            ),
          ),
      ],
    ),
  );

  Widget _rows() {
    final apps = widget.apps;
    if (apps.isEmpty) {
      return SliverToBoxAdapter(child: Text(widget.emptyMessage, style: _body));
    }
    // Every group has either named apps or unmatched packages. Measure one
    // prototype at the current text scale so large jumps skip intermediate rows.
    return SliverPrototypeExtentList.builder(
      prototypeItem: _AppRow.prototype(apps.first.isVisible),
      itemCount: apps.length,
      addAutomaticKeepAlives: false,
      addSemanticIndexes: false,
      itemBuilder: (_, index) => _AppRow(apps[index]),
    );
  }
}

class _AppRow extends StatelessWidget {
  _AppRow(AppUsage app) : _app = app, _named = app.isVisible;
  const _AppRow.prototype(this._named) : _app = null;

  final AppUsage? _app;
  final bool _named;

  @override
  Widget build(BuildContext context) {
    final app = _app;
    final stacked =
        MediaQuery.textScalerOf(context).scale(16) * 21 >
        MediaQuery.sizeOf(context).width;
    final package =
        _named
            ? Text(
              app?.packageName ?? ' ',
              style: _secondary,
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
            )
            : null;
    final duration = FittedBox(
      fit: BoxFit.scaleDown,
      child: Text(
        app == null ? ' ' : _duration(app.foregroundMs),
        style: _stateStyle,
      ),
    );
    final tile = ListTile(
      contentPadding: const EdgeInsets.symmetric(horizontal: 8),
      title: Text(
        app?.label ?? app?.packageName ?? ' ',
        style: _body,
        maxLines: 1,
        overflow: TextOverflow.ellipsis,
      ),
      subtitle:
          stacked
              ? Column(
                mainAxisSize: MainAxisSize.min,
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [if (package != null) package, duration],
              )
              : package,
      trailing: stacked ? null : duration,
    );
    if (app == null) return tile;
    // Show unabridged identifiers on long press. Text already contributes
    // their full strings to the semantics tree, even when space is limited.
    return Tooltip(
      message: _named ? '${app.label}\n${app.packageName}' : app.packageName,
      excludeFromSemantics: true,
      child: tile,
    );
  }
}

String _duration(int ms) {
  if (ms == 0) return '0 秒';
  if (ms < 1000) return '不足 1 秒';
  final seconds = ms ~/ 1000;
  if (seconds < 60) return '$seconds 秒';
  final minutes = seconds ~/ 60;
  if (minutes < 60) return '$minutes 分 ${seconds % 60} 秒';
  return '${minutes ~/ 60} 小时 ${minutes % 60} 分';
}

String _localTime(int ms) {
  final t = DateTime.fromMillisecondsSinceEpoch(ms);
  final minute = t.minute.toString().padLeft(2, '0');
  return '${t.year}/${t.month}/${t.day} ${t.hour}:$minute';
}
