# 同步歌词与字幕

`TimedText` 接收宿主已取得的 LRC 或 SRT 字符串，解析后可在任意媒体位置查询。纯 Dart 即可使用，解析器不联网、不读取文件、不创建定时器。统一从 `package:engine_media/engine_media.dart` 导入。

## 接入播放页

```dart
import 'package:engine_media/engine_media.dart';

void attachExample(MediaPlayback player) {
  // 宿主已经选定当前媒体。这里只用自拟的站内播报文字。
  final track = TimedText.parseLrc('[00:01.5]请靠右站立\n[00:03]\n[00:05]到站');
  player.attachText(track);
}

void renderText(MediaPlayback player, void Function(String) display) {
  final position = player.estimatedPosition;
  final cue = player.text.cueAt(position);
  display(cue?.text ?? '');
}
```

也可用 `TimedText.parseSrt(source)` 解析字幕。异步选文件时可调用 `player.pickTimedText()`，由播放服务核对当前媒体是否仍对应这次导入。若自行加载，请在挂载前核对账号、媒体和这次播放请求，切换后丢弃已过期的结果。

监听 `player.changes` 处理曲目、暂停和文本更换，监听 `player.progress` 获取位置变化。只在文本或当前行发生变化时重绘字幕区域。离开页面时取消订阅。

## 查询规则

| 接口 | 返回值 |
| --- | --- |
| `cues` | 时间有序的只读区间列表。每个 `TimedCue` 包含 `start`、`end` 和 `text`，起点包含在内，终点排除在外。 |
| `indexAt(position)` | 当前区间下标。没有区间时返回 −1。 |
| `cueAt(position)` | 当前区间。首次显示之前、SRT 间隔和末尾返回 `null`。LRC 空白行保留为空字符串，用于取消上一行高亮。 |
| `nextChangeAfter(position)` | 下一处字幕开始或清空的绝对媒体时间，之后没有变化返回 `null`。 |

三个查询方法均使用二分查找，接受可选参数 `delay`。位置、终点和偏移均使用 `Duration`。正的手动 `delay` 延后文字，LRC 文件中的正 `[offset:100]` 则代表提前 100 毫秒。快进、回退或调节偏移后直接按新位置查询，无需重建文本。

需要更精细地切换字幕时，`nextChangeAfter` 可指导下一次刷新。它返回媒体时间，不代表真实世界中过多少毫秒就一定播放到该处。遇到暂停、缓冲、倍速更改和跳转时应取消旧计划，用新的播放器位置重新计算。

## 格式与边界

- LRC 支持同一行多个时间标签、1 至 3 位小数、文件偏移和同一时间的两行去重文字。增强 LRC 的词级时间标签会移除，当前按整行显示。最后一行保留至播放结束，若需要提前清除，添加带时间标签的空行。
- SRT 支持可选序号、多行文字、逗号或小数点分隔的毫秒字段。字幕块之间以空行分隔。时间重叠时合并去重，短字幕结束后仍有效的长字幕继续显示。请按纯文本渲染。
- 输入最多 262,144 个 UTF-16 代码单元。单行 LRC 或单段 SRT 正文超过 2,048 个代码单元时跳过。无有效时间码时返回 `TimedText.empty`。
- 最多 5,000 个 LRC 时间标签或有效 SRT 区间，单行 LRC 最多 64 个标签，SRT 同时生效最多 8 段。展开后的正文最多 1,048,576 个 UTF-16 代码单元。超过这些总量或并发限制时整份返回 `TimedText.empty`。

在 `packages/engine_media` 执行 `dart test test/timed_text_test.dart`，覆盖中途跳转、双语、间奏、重叠、毫秒边界与异常输入。
