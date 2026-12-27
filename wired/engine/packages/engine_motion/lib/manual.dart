/// Offline source of the Chinese engine manual. No service registration,
/// Android bridge or external connection is required to read these assets.
library;

import 'package:flutter/services.dart';

/// A chapter as stored in doc/manual. [markdown] is the complete source,
/// including the title, summary and fenced examples.
final class ManualTopic {
  ManualTopic._(this.id, this.title, this.summary, this.markdown);

  final String id;
  final String title;
  final String summary;
  final String markdown;
  // Build only after a real search. The normalized string is released with
  // the chapter, with no global text cache across host lifetimes.
  late final String _normalized = markdown.toLowerCase();

  /// Case-insensitive full-text lookup includes the example source code.
  bool matches(String query) {
    final term = query.trim();
    return term.isEmpty || _normalized.contains(term.toLowerCase());
  }
}

/// The complete manual ships as UTF-8 Flutter package assets. Read once on
/// demand in the host and keep the returned list for this reader's lifetime.
abstract final class EngineManualLibrary {
  static const chapterIds = [
    'start',
    'character',
    'fusion',
    'glass',
    'motion',
    'core',
    'usage',
    'vault',
    'extend',
    'design',
    'troubleshooting',
    'tabs',
    'model',
    'interop',
  ];

  /// A host can supply its own bundle, for instance DefaultAssetBundle.of(context).
  static Future<List<ManualTopic>> load({AssetBundle? bundle}) async {
    final assets = bundle ?? rootBundle;
    final chapters = await Future.wait(chapterIds.map((id) async {
      final source = await assets.loadString(
        'packages/engine_motion/doc/manual/$id.md',
      );
      // Only the first three lines describe the chapter. Avoid splitting
      // every code block and paragraph before the reader opens an article.
      final first = source.indexOf('\n');
      final second = source.indexOf('\n', first + 1);
      final third = source.indexOf('\n', second + 1);
      if (!source.startsWith('# ') ||
          first < 0 ||
          second < 0 ||
          third < 0 ||
          source.substring(second + 1, third).trim().isEmpty) {
        throw FormatException('Invalid manual chapter: $id');
      }
      return ManualTopic._(id, source.substring(2, first),
          source.substring(second + 1, third), source);
    }));
    return List.unmodifiable(chapters);
  }
}
