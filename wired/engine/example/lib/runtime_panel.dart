import 'package:engine_adaptive/engine_adaptive.dart';
import 'package:engine_cache/engine_cache.dart';
import 'package:engine_database/engine_database.dart';
import 'package:engine_network/engine_network.dart';
import 'package:engine_resources/engine_resources.dart';
import 'package:engine_scheduler/engine_scheduler.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import 'glass_chrome.dart';
import 'runtime_scope.dart';

Future<void> showRuntimePanel(BuildContext context) =>
    showModalBottomSheet<void>(
      context: context,
      showDragHandle: true,
      backgroundColor: const Color(0xfff2f5fb),
      isScrollControlled: true,
      useSafeArea: true,
      builder: (_) => const RuntimePanel(),
    );

class RuntimePanel extends StatefulWidget {
  const RuntimePanel({super.key});
  @override
  State<RuntimePanel> createState() => _PanelState();
}

class _PanelState extends State<RuntimePanel> {
  bool _working = false;
  String? _result;

  Future<void> _check() async {
    if (_working) return;
    final engine = RuntimeScope.maybeOf(context)!.engine;
    final loader = engine.service<ResourceLoader>();
    final db = engine.service<RecordDatabase>();
    final checks = <String>[];
    setState(() {
      _working = true;
      _result = null;
    });
    // The generated scope belongs only to this invocation. No account or
    // pre-existing record is ever queried or cleared.
    final scope = 'wired.lab.${DateTime.now().microsecondsSinceEpoch}';
    try {
      int reads = 0;
      try {
        final batch = await Future.wait(
          List.generate(
            6,
            (_) => loader.load(scope, 'aurora', (token) async {
              reads++;
              final data = await rootBundle.load('assets/gallery/aurora.webp');
              token.check();
              return data.buffer.asUint8List(
                data.offsetInBytes,
                data.lengthInBytes,
              );
            }, priority: WorkPriority.interactive),
          ),
        );
        if (batch.first.isEmpty ||
            batch.any((e) => e.length != batch.first.length)) {
          throw StateError('Incomplete asset');
        }
        checks.add('6 次取图，实际读取 $reads 次');
      } finally {
        await loader.clearScope(scope);
      }
    } catch (_) {
      checks.add('资源读取未完成');
    }
    try {
      final records = db.scope('wired-acceptance', scope);
      try {
        final written = await records.upsert(const [
          StoredRecord(id: 'a', order: 1, data: {'kind': 'image'}),
          StoredRecord(id: 'b', order: 2, data: {'kind': 'audio'}),
        ]);
        final page = await records.page(limit: 1);
        final more = await records.page(limit: 1, after: page.next);
        if (written != 2 ||
            page.next == null ||
            more.next != null ||
            page.records.single.id != 'b' ||
            page.records.single.data['kind'] != 'audio' ||
            more.records.single.id != 'a' ||
            more.records.single.data['kind'] != 'image') {
          throw StateError('Unexpected cursor');
        }
      } finally {
        await records.clear();
      }
      if ((await records.page(limit: 1)).records.isNotEmpty) {
        throw StateError('Test collection was not cleared');
      }
      checks.add('SQLite 写入、翻页和清理通过');
    } on MissingPluginException {
      checks.add('当前环境未接入 Android 数据库');
    } catch (_) {
      checks.add('SQLite 检查未完成');
    }
    if (mounted)
      setState(() {
        _working = false;
        _result = checks.join('\n');
      });
  }

  @override
  Widget build(BuildContext context) {
    final view = RuntimeScope.maybeOf(context)!;
    final engine = view.engine;
    final policy = engine.service<AdaptiveBudget>();
    final cache = engine.service<ResourceCache>();
    final network = engine.service<NetworkClient>();
    final level = view.state.level;
    final mode = switch (level) {
      BudgetLevel.full => '完整',
      BudgetLevel.balanced => '均衡',
      BudgetLevel.economy => '精简',
    };
    final mib = (cache.memoryLimit / (1 << 20)).toStringAsFixed(1);
    return SafeArea(
      top: false,
      child: SingleChildScrollView(
        padding: const EdgeInsets.fromLTRB(24, 0, 24, 22),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            const Text(
              '运行检查',
              style: TextStyle(
                fontSize: 24,
                fontWeight: FontWeight.w700,
                color: chromeInk,
              ),
            ),
            const SizedBox(height: 16),
            Text(
              '$mode · 玻璃采样 ${(level.sampleScale * 100).round()}% · 缓存上限 $mib MiB',
              style: const TextStyle(color: chromeMuted),
            ),
            SwitchListTile.adaptive(
              contentPadding: EdgeInsets.zero,
              title: const Text('节省资源'),
              value: policy.lowPower,
              onChanged: (value) {
                policy.setLowPower(value);
                setState(() {});
              },
            ),
            const Divider(),
            Text(
              network.allowedOrigins.isEmpty
                  ? '离线验收，未开放网络来源'
                  : '已配置 ${network.allowedOrigins.length} 个网络来源',
            ),
            if (_result != null)
              Padding(
                padding: const EdgeInsets.only(top: 12),
                child: Text(_result!, style: const TextStyle(height: 1.6)),
              ),
            const SizedBox(height: 20),
            FilledButton(
              key: const ValueKey('runtime-local-probe'),
              onPressed: _working ? null : _check,
              child: Text(_working ? '检查中…' : '运行本地自检'),
            ),
          ],
        ),
      ),
    );
  }
}
