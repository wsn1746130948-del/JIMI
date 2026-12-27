import 'dart:async';
import 'dart:math' as math;

import 'package:engine_core/engine_core.dart';

part 'src/usage_information.dart';

/// Register once at startup. The default preserves v0.3 offline analysis while
/// reporting platform reads as unavailable until a host supplies an adapter.
final class EngineUsageModule extends EngineModule {
  EngineUsageModule({this.adapter = const _UnavailableAdapter()});
  final UsagePlatformAdapter adapter;
  _UsageInformation? _information;

  @override
  String get id => 'engine_usage';
  @override
  Version get version => Version(0, 4, 0);
  @override
  VersionConstraint get supportedCore => VersionConstraint.parse('^0.1.0');

  @override
  void start(EngineContext context) {
    const analysis = UsageAnalysisService();
    final information = _UsageInformation(adapter, analysis);
    _information = information;
    context.provide<UsageAnalysisService>(analysis);
    context.provide<UsageInformation>(information);
  }

  @override
  void stop() {
    _information?.dispose();
    _information = null;
  }
}

/// Foreground time is an observation about an app. Categories describe the
/// known tool, never the reason for opening it or the user's attributes.
enum UsageCategory {
  camera('相机工具'),
  calendar('日历工具'),
  documents('文档编辑'),
  drawing('绘图工具'),
  unknown('未分类');

  const UsageCategory(this.label);
  final String label;
}

// Exact application IDs only. Display labels, prefixes, activities and content
// are never classified. Add an entry only after checking its public identity.
const _categoryByPackage = {
  'com.android.camera2': UsageCategory.camera,
  'com.google.android.GoogleCamera': UsageCategory.camera,
  'com.google.android.calendar': UsageCategory.calendar,
  'com.google.android.apps.docs.editors.docs': UsageCategory.documents,
  'org.krita': UsageCategory.drawing,
};

// The Android adapter filters its own runtime package and the current launcher.
// Keep known framework UI out of totals even in a synthetic/imported snapshot.
const _systemUi = {
  'android',
  'com.android.systemui',
  'com.android.launcher',
  'com.android.launcher2',
  'com.android.launcher3',
  'com.android.permissioncontroller',
  'com.google.android.permissioncontroller',
};

/// One aggregate per package over the whole window. A missing label means the
/// native launcher query could not match this package to a visible name.
final class AppUsage {
  const AppUsage._(this.packageName, this.label, this.foregroundMs);

  /// Adapter input: one whole-window total. A null/blank label is unmatched.
  factory AppUsage(
      {required String packageName, String? label, required int foregroundMs}) {
    final package = packageName.trim();
    if (package.isEmpty || foregroundMs < 0) {
      throw const FormatException('Invalid package or foreground time.');
    }
    final name = label?.trim();
    return AppUsage._(
        package, name == null || name.isEmpty ? null : name, foregroundMs);
  }
  final String packageName;
  final String? label;
  final int foregroundMs;
  bool get isVisible => label != null;

  factory AppUsage._fromRow(Object? raw) {
    if (raw is! Map) throw const FormatException('Invalid usage row.');
    final package = raw['packageName'];
    final label = raw['label'];
    final duration = raw['foregroundMs'];
    if (package is! String ||
        (label != null && label is! String) ||
        duration is! int) {
      throw const FormatException('Invalid package, label or foreground time.');
    }
    return AppUsage(
        packageName: package, label: label as String?, foregroundMs: duration);
  }
}

final class UsageSnapshot {
  UsageSnapshot(
      {required this.startMs,
      required this.endMs,
      required Iterable<AppUsage> apps})
      : apps = List.unmodifiable(apps) {
    if (startMs < 0 || endMs < startMs) {
      throw const FormatException('Invalid usage window.');
    }
  }
  final int startMs;
  final int endMs;
  final List<AppUsage> apps;

  /// Decode a successful wire-format reply at the adapter boundary.
  factory UsageSnapshot.fromMap(Map<Object?, Object?> raw) {
    final start = raw['windowStartMs'];
    final end = raw['windowEndMs'];
    final rows = raw['apps'];
    if (raw['status'] != 'ok') {
      throw const FormatException('Usage data requires a successful query.');
    }
    if (start is! int || end is! int || rows is! List) {
      throw const FormatException('Invalid usage window or app list.');
    }
    return UsageSnapshot(
        startMs: start, endMs: end, apps: rows.map(AppUsage._fromRow));
  }
}

final class UsageCategoryTotal {
  UsageCategoryTotal._(this.category, List<AppUsage> contributions)
      : apps = List.unmodifiable(contributions),
        foregroundMs = _sum(contributions);
  final UsageCategory category;
  final int foregroundMs;
  final List<AppUsage> apps;
}

final class UsageReport {
  UsageReport._(this.startMs, this.endMs, List<AppUsage> visible,
      List<AppUsage> unmatched, List<UsageCategoryTotal> totals)
      : visibleApps = List.unmodifiable(visible),
        unmatchedApps = List.unmodifiable(unmatched),
        categories = List.unmodifiable(totals),
        unmatchedForegroundMs = _sum(unmatched),
        totalForegroundMs = _sum(visible) + _sum(unmatched);
  final int startMs;
  final int endMs;
  final List<AppUsage> visibleApps;
  final List<AppUsage> unmatchedApps;
  final List<UsageCategoryTotal> categories;
  final int unmatchedForegroundMs;
  final int totalForegroundMs;
}

int _sum(Iterable<AppUsage> apps) =>
    apps.fold(0, (sum, app) => sum + app.foregroundMs);

/// Stateless: the caller owns the returned report and can discard it at once.
final class UsageAnalysisService {
  const UsageAnalysisService();

  UsageReport analyze(UsageSnapshot snapshot) {
    final byPackage = <String, AppUsage>{};
    for (final app in snapshot.apps) {
      if (_systemUi.contains(app.packageName)) continue;
      final previous = byPackage[app.packageName];
      // Each row is already a whole-window total, including duplicate launcher
      // aliases. Retain the largest reported total and an available label.
      byPackage[app.packageName] = previous == null
          ? app
          : AppUsage._(app.packageName, previous.label ?? app.label,
              math.max(previous.foregroundMs, app.foregroundMs));
    }
    final sorted = byPackage.values.toList()
      ..sort((a, b) {
        final time = b.foregroundMs.compareTo(a.foregroundMs);
        return time == 0 ? a.packageName.compareTo(b.packageName) : time;
      });
    final visible = <AppUsage>[];
    final unmatched = <AppUsage>[];
    final groups = <UsageCategory, List<AppUsage>>{};
    for (final app in sorted) {
      if (!app.isVisible) {
        if (app.foregroundMs > 0) unmatched.add(app);
        continue;
      }
      visible.add(app);
      if (app.foregroundMs == 0) continue;
      final category =
          _categoryByPackage[app.packageName] ?? UsageCategory.unknown;
      (groups[category] ??= []).add(app);
    }
    final totals = [
      for (final entry in groups.entries)
        UsageCategoryTotal._(entry.key, entry.value),
    ]..sort((a, b) {
        final time = b.foregroundMs.compareTo(a.foregroundMs);
        return time == 0 ? a.category.index.compareTo(b.category.index) : time;
      });
    return UsageReport._(
        snapshot.startMs, snapshot.endMs, visible, unmatched, totals);
  }
}
