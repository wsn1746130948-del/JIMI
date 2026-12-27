# engine_media_android · 本地音频与同步文本

Android 8.0（API 26）及以上可通过系统文档选择器打开用户指定的单个音频文件，使用系统 MediaPlayer 异步准备、播放、暂停、拖动和结束。插件也能读取用户选择的本地 LRC、SRT 和带时间标签的 TXT 文件。队列、字幕时间轴和中断管理见 [engine_media](../engine_media/README.md)。

## 接入

Flutter 应用在 pubspec 中依赖同级的 `engine_core`、`engine_media`、`engine_media_android`。执行 `flutter pub get` 并重新编译 Android 宿主。标准 Flutter 自动注册 `dev.wired.media.WiredMediaPlugin`。覆盖 `configureFlutterEngine` 时保留父类注册，采用自建 FlutterEngine 时确保只注册一次。无需给 AndroidManifest 添加存储、媒体库或网络权限。验收宿主采用 JDK 17。

```dart
import 'package:engine_core/engine_core.dart';
import 'package:engine_media/engine_media.dart';
import 'package:engine_media_android/engine_media_android.dart';

Future<EngineCore> startHost() async {
  final core = EngineCore()
    ..register(MediaModule(createBackend: AndroidMediaBackend.new));
  await core.start();
  return core;
}

// 仅由用户点按选曲入口时调用。
Future<bool> selectAudio(EngineCore core) =>
    core.service<MediaPlayback>().pickAudio();
```

复用已有的 EngineCore 时只添加注册语句，在该主模块启动前完成。首次选取才打开系统通道，音频解码器在选中音频并加载时才创建。一个 Flutter 引擎同时只允许一个活动的 Android 后端，页面共享宿主提供的 `MediaPlayback`。

## 使用与释放

拖动进度条和点歌词行共用解码器定位。正在定位时暂停原位置采样，连续跳转只保留最后一个待执行的目标，确认完成后才恢复采样。单次定位 20 秒没有回执时释放当前解码器并上报失败，用户可重试。切歌和退出会取消定位计时器。

| 场景 | 宿主操作与行为 |
| --- | --- |
| 选择音频 | `await media.pickAudio()`。系统选择器限定本地、可打开的音频。用户取消返回 false。重复选同一文档复用已有条目。加载失败会报告 failed。 |
| 导入同步文本 | 当前曲目存在时调用 `await media.pickTimedText()`。选择 UTF-8 文件，允许 BOM，最多 256 KiB。在后台读取。文件名、格式、大小或文档访问异常由页面处理。 |
| 播放与定位 | `play()`、`pause()`、`seek(position)`。加载完成后通过事件报告时长。可见且播放时每 250 毫秒提供一次采样。观察 `media.progress` 只更新进度与同步文本。 |
| 离开播放器 | 若没有其他可见进度控件，调用 `setVisible(false)` 停止周期采样。切回后调用 `setVisible(true)` 获取当前进度。在同一应用内切页可保留播放。 |
| 应用进入后台 | 宿主调用 `setForeground(false)`，恢复时调用 `setForeground(true)`。原生 Activity 停止、耳机拔出或失去音频焦点也会暂停。恢复焦点后等待用户主动播放。 |
| 录音、语音或视频接管 | 通过 `final hold = media.interrupt()` 取得中断，等待 `hold.paused` 后开启其他任务，结束时在 finally 中 `hold.release()`。 |
| 退出账号或关停 | 切账号前等待 `media.clear()`，退出引擎时等待 `core.stop()`。释放播放器、焦点、监听器、文件工作线程及会话内文档索引，丢弃旧的选取和解码回调。 |

## 数据范围与限制

- 插件只使用本次后端通过 ACTION_OPEN_DOCUMENT 选择的 content URI。系统临时授权由 Android 管理。没有申请持久授权、扫描媒体库、保存播放记录、上传内容或请求在线歌词。
- 每个后端最多保留 256 个不同的本地音频引用，引擎播放列表另有 80 项限制。宿主应避免将 URI 和文件名写到日志。清空后需要重新选择文件。
- 音频兼容性和拖动精度受设备解码器、文件格式及文档提供方影响。当前只支持前台播放。系统选择器覆盖 Activity 时也可能暂停播放。此包未包含在线曲库、第三方播放器控制、锁屏控制或后台播放服务。

## 验证

在本包执行以下检查。

```powershell
flutter pub get
dart analyze
flutter test --no-pub
```

在验收宿主 `example/` 先运行 `flutter pub get`，进入 `example/android/` 后执行以下命令。Windows 中文路径下可传入路径检查参数，其他环境可省略。

```powershell
.\gradlew.bat "-Pandroid.overridePathCheck=true" :engine_media_android:compileDebugKotlin :engine_media_android:testDebugUnitTest
```

Robolectric 测试使用 API 34 模拟系统和空白文件描述符。离线复测时可将 `-Drobolectric.dependency.dir` 指向已缓存的对应 android-all-instrumented JAR 所在目录。通道测试覆盖会话、取消、迟到事件和授权范围。原生测试覆盖焦点、采样、释放、定位、撤销访问、文件大小与解码。模拟测试不验证实际设备音质或厂商文档提供方兼容性。

实机复核时使用自备的本地音频和文本，测试取消选择、快进与回退、切页、按 Home、拔出耳机、切换账号和关停。确认隐藏页无持续采样，回到前台不会自行出声。
