import 'dart:async';

import 'package:engine_media/engine_media.dart';
import 'package:engine_motion/engine_motion.dart';
import 'package:flutter/material.dart';

/// The cover and the original motion example stay available before a pick.
/// No simulated clock or generated audio is used in this host.
class MediaPanel extends StatefulWidget {
  const MediaPanel({
    super.key,
    required this.media,
    required this.binding,
    required this.artwork,
    required this.previewTitle,
    required this.previewLines,
  });

  final MediaPlayback media;
  final MotionBinding binding;
  final Widget artwork;
  final String previewTitle;
  final List<String> previewLines;

  @override
  State<MediaPanel> createState() => _MediaPanelState();
}

class _MediaPanelState extends State<MediaPanel> {
  final _position = ValueNotifier(Duration.zero);
  final _line = ValueNotifier(-1);
  late final StreamSubscription<void> _updates;
  late final StreamSubscription<Duration> _samples;
  bool _picking = false;
  bool _visible = true, _onStage = false;
  MediaPlayback get media => widget.media;

  @override
  void initState() {
    super.initState();
    widget.binding.addListener(_visibility);
    _updates = media.changes.listen((_) {
      if (!mounted) return;
      _sync();
      setState(() {});
    });
    _samples = media.progress.listen((_) => _sync());
    _sync();
  }

  void _sync() {
    if (!mounted || !_visible) return;
    _position.value = media.position;
    _line.value = media.text.indexAt(media.position);
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    _onStage = TickerMode.valuesOf(context).enabled;
    _visibility();
  }

  @override
  void didUpdateWidget(MediaPanel oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.binding != widget.binding) {
      oldWidget.binding.removeListener(_visibility);
      widget.binding.addListener(_visibility);
      _visibility();
    }
  }

  // The mini bar needs title and playback state only. Native completion
  // events still advance the queue without periodic position polling.
  void _visibility() {
    final shown =
        _onStage &&
        !widget.binding.detached &&
        (widget.binding.position > 0 || widget.binding.targetLevel > 0);
    if (_visible == shown) return;
    _visible = shown;
    unawaited(media.setVisible(_visible));
    _sync();
  }

  @override
  void dispose() {
    widget.binding.removeListener(_visibility);
    unawaited(_updates.cancel());
    unawaited(_samples.cancel());
    _position.dispose();
    _line.dispose();
    super.dispose();
  }

  Future<void> _pick({bool text = false}) async {
    if (_picking) return;
    _picking = true;
    try {
      if (text) {
        await media.pickTimedText();
      } else {
        await media.pickAudio();
      }
    } catch (_) {
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text(
            text
                ? '请选择有效的 UTF-8 格式 LRC 或 SRT 文件'
                : media.queue.length >= 80
                ? '播放列表已满'
                : '无法打开音频，请重新选择本地文件',
          ),
        ),
      );
    } finally {
      _picking = false;
    }
  }

  void _toggle() {
    if (media.current == null) {
      unawaited(_pick());
    } else if (media.playing) {
      unawaited(media.pause());
    } else {
      unawaited(media.play());
    }
  }

  @override
  Widget build(BuildContext context) {
    final track = media.current;
    final cues = media.text.cues;
    final canSeek = media.duration > Duration.zero;
    final subtitle = switch (media.phase) {
      PlaybackPhase.idle => '动效示例 · 点播放选择音频',
      PlaybackPhase.preparing => '正在打开音频',
      PlaybackPhase.failed => '无法播放 · 点播放重试',
      _ =>
        track!.artist.isNotEmpty
            ? track.artist
            : '本地音频  ${media.index + 1} / ${media.queue.length}',
    };
    return PlayerMotionStage(
      binding: widget.binding,
      miniBottomInset: 76,
      artwork: widget.artwork,
      title: track?.title ?? widget.previewTitle,
      artist: subtitle,
      lyrics:
          track == null
              ? widget.previewLines
              : [for (final cue in cues) cue.text.isEmpty ? '⋯' : cue.text],
      trackDuration: canSeek ? media.duration : const Duration(milliseconds: 1),
      transport: PlayerTransport(
        playing: media.playing,
        onToggle: _toggle,
        position: _position,
        activeLine: _line,
        followActiveLine: track != null,
        onSeek: canSeek ? media.seek : null,
        onLine:
            track == null
                ? (_) => _pick()
                : (index) => media.seek(cues[index].start),
        onAdd: () => _pick(),
        onPrevious:
            media.index > 0 ? () => media.select(media.index - 1) : null,
        onNext:
            media.index + 1 < media.queue.length
                ? () => media.select(media.index + 1)
                : null,
        onImport: track != null ? () => _pick(text: true) : null,
      ),
    );
  }
}
