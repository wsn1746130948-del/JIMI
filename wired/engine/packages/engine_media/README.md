# engine_media 0.1.0 · 播放、同步文本与延迟加载

适用于多个功能板块共享一个播放器的场景。纯 Dart 包只依赖 `engine_core`，可单独使用同步文字或预览加载工具。Android 宿主可选用[本地文件插件](../engine_media_android/README.md)。已有播放器的应用可以自己实现 `MediaBackend`，保留原有账号、播放源和登录策略。

## 在普通 wired 中体验

从源码运行 Android 验收宿主。未选文件时沿用原来的封面和动效示例。点迷你栏展开，按播放选择本地音频。点添加按钮继续选入文件，上一首、下一首在有相应条目时出现。切歌后展示系统文档名，原封面作为占位。进入歌词页选择「导入歌词或字幕」，点行跳转。切换页签时可以继续听，应用退到后台会暂停，回到前台需手动播放。

文件由用户自备。当前插件不提供网络曲库、在线歌词、外部播放器接管、后台播放服务或永久收藏。清空会话、退出进程后需重新选文件。正式手机版 JIMI 的播放器和数据保持原样。

## 装配

在宿主的 pubspec 中声明指向 `engine_core`、`engine_media` 的依赖。使用 Android 时再依赖 `engine_media_android`。下面的例子可用于已有启动入口。始终复用宿主的一个主模块。

```dart
import 'package:engine_core/engine_core.dart';
import 'package:engine_media/engine_media.dart';
import 'package:engine_media_android/engine_media_android.dart';

void installMedia(EngineCore core) {
  core.register(MediaModule(createBackend: AndroidMediaBackend.new));
}

// 主模块启动后，仅在用户主动点按时打开文档选择器。
Future<bool> choose(EngineCore core) =>
    core.service<MediaPlayback>().pickAudio();

Future<void> duringRecording(MediaPlayback media, Future<void> Function() record) async {
  final hold = media.interrupt();
  try {
    await hold.paused;
    await record();
  } finally {
    hold.release();
  }
}
```

`MediaModule` 的 ID 为 `engine_media`，兼容主模块 ^0.1.0。注册和启动不创建解码器。首次选文档或加载队列时才创建后端。宿主退出时等待 `core.stop()`。重启引擎后重新查找服务。页面单独销毁时移除监听，避免停止仍由其他板块使用的播放器。

## 公开能力

| 调用 | 约定 |
| --- | --- |
| `setQueue(items, start: 0, autoplay: true)` | 整体替换，最多 80 条，ID 非空且互异。空队列清空当前会话。Android 插件只接受本次会话主动选过的文件。 |
| `pickAudio()` | 追加并选择，重复选中同一来源会定位到已有条目。取消或迟到返回 false，失败抛出异常。返回 true 表示选入，实际解码以 phase 为准。 |
| `queue`、`index`、`current`、`select(index)` | 切歌更新加载编号，过期事件失效。自然结束后按顺序前进，最后一首停在结束状态。 |
| `play()`、`pause()`、`seek(Duration)` | 定位限制在有效时长内。解码失败后可用 play 重试。已结束的条目从头重播。 |
| `changes`、`phase`、`playing`、`blocked` | 订阅会话变化，再读取当前状态。准备、暂停、播放、完成和失败分别上报。准备阶段有 20 秒总时限，包含可见性初始化、加载命令与等待就绪。超时后调用停止接口。 |
| `progress`、`position`、`duration`、`estimatedPosition` | 位置采样单独通知。需要平滑绘制时可按需读取估算值，最多向前估算 500 毫秒，受总时长限制。 |
| `setVisible(false)` | 所有进度控件均隐藏时关闭位置采样，保留状态与结束事件。多页面共用时由宿主汇总可见性。 |
| `setForeground(false)` | 应用真正退后台时停止采样、暂停本地音频。恢复前台仅恢复可见界面的采样。 |
| `interrupt()` | 录音、朗读、视频各自持有 MediaHold，等待 paused 成功后再使用音频。失败时停止本次操作。重复释放安全，全部释放后可手动恢复。 |
| `pickTimedText()`、`attachText()`、`text` | 绑定当前文件，切歌或清空后旧选择结果无效。在支持 dart:io 的宿主上，选择器导入至少 16,384 个 UTF-16 码元的文本时，解析工作交给独立 isolate。最多缓存最近四次绑定的不同来源，仅在内存保留。 |
| `clear()` | 切换账号前调用并等待完成。使旧事件、选择器和打断凭据失效，清空队列和字幕，释放后端。其他录音或视频资源由持有方自行停止。 |

Android 端只在可见且播放时每 250 毫秒采样一次。迷你栏只显示曲名和播放状态。控件使用 `PlayerTransport` 时没有第二个模拟进度计时器。进度条在松手时才提交定位，歌词列表按时间切行，发生大跨度跳转时直接定位。参见[验收板块](../../example/lib/media_panel.dart)、[实际装配](../../example/lib/main.dart)和[受控舞台](../engine_motion/lib/src/player_motion_stage.dart)。

## 接入现有播放器

就绪事件可能早于加载命令的返回值。即使上一条加载命令一直未返回，新曲目、超时和关闭操作也会解除该次等待。自定义后端必须按编号隔离各次加载，停止后不得再激活旧解码器。此处中止等待不会强制终止外部代码。其他控制接口和资源释放操作仍需后端保证及时返回。

后端的 `load` 收到条目与唯一编号，启动准备后尽快返回。准备成功后发 `ready` 事件并携带总时长，失败发 `failed`。开始、暂停、位置、结束分别用 `playing`、`paused`、`progress` 和 `completed`。所有回调都应携带原始编号，无法中断的 IO 应由后端设置超时。暂停命令应在实际停止后完成。停止和释放要撤销采样、焦点与监听。系统选择器使用独立的可选接口 `MediaFilePicker`。

- [LRC 歌词和 SRT 字幕](doc/timed_text.md)涵盖时间补偿、双语合并、间奏、重叠区间与快进回退。
- [视频或预览稳定后再加载](doc/candidate.md)说明如何用 `MediaCandidate<T>` 延迟创建资源、丢弃迟到结果和卸载离场项目。
- JIMI 的 MusicFree 连接、云端朗读、视频观看确认与推荐归应用管理。不要把第三方播放器的生命周期强制套用在本地后端。

## 本地验证

在本目录执行 `dart pub get`、`dart analyze` 和 `dart test`。在 `example` 运行 `flutter test test/media_playback_test.dart` 可核对从选曲到歌词跳转、收起播放器、后台暂停和退出释放。该测试用隔离的通道响应，不会读取用户文件。另见 [Android 原生测试与真机核对](../engine_media_android/README.md)。
