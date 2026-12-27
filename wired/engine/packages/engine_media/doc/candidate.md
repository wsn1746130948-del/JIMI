# 等页面稳定后再加载媒体

视频流快速翻页时，可以先展示封面。等页面在前台、可见且转场结束，才为当前条目创建播放器。文档预览、图片放大等需要延后分配资源的场景也可以使用同一接口。

`MediaCandidate<T>` 是纯 Dart 工具。每个展示位置持有一个实例，复用到该位置卸载。没有选中条目时不运行定时器。无需单独注册模块。

## 接入

示例从本地文件读取预览数据。实际应用由宿主提供已获授权的文件和读取上限。若资源是播放器，在 `load` 中只做准备，把播放操作留给 `onChanged`，避免已滑走的视频短暂发声。

```dart
import 'dart:io';
import 'package:engine_media/engine_media.dart';

MediaCandidate<RandomAccessFile> previews(
  Map<String, File> files,
  void Function(RandomAccessFile?) show,
  void Function(Object, StackTrace) report,
) {
  return MediaCandidate<RandomAccessFile>(
    delay: const Duration(milliseconds: 320),
    load: (id) => files[id]!.open(mode: FileMode.read),
    release: (file) async {
      await file.close();
    },
    onChanged: show,
    onError: report,
  );
}
```

宿主在选中项、页面可见性、应用前后台或转场状态变化时调用一次 `update`。例如在页面状态回调中执行以下代码。

```dart
slot.update(
  selectedId,
  foreground: appIsActive,
  visible: pageIsVisible,
  settled: !transitioning,
);
```

- 任一条件不满足，或者 `selectedId` 为 `null`，立即撤销候选并清空已显示资源。恢复后重新计时。相同有效条目的重复通知不会延长等待时间。默认等待 320 毫秒，可以调整到零。
- 快速从 A 切到 B 再切回 A，只有最后一轮结果能送到界面。旧请求可能仍在运行，成功返回后自动释放，失败不会覆盖当前界面。切账号、权限范围或内容版本变化时应先清空，或改用包含版本信息的不同键。
- `value` 和 `onChanged` 给出的对象由候选器拥有。切走时先收到 `null`，随后开始释放。每次加载应返回独立资源，避免多个请求共享需要排他释放的对象。对于共享缓存，可返回引用计数句柄。
- 当前加载失败时 `onError` 收到错误和堆栈，再次提交相同条目即可重试。清理失败或展示回调抛错时也会调用 `onError`。错误回调应可在页面销毁后执行，且自身不可抛错。
- 在宿主卸载时调用 `slot.dispose()`。该方法立即禁止新的界面通知，返回的 Future 等待所有在途加载和释放。底层加载器自行处理超时和失败时的部分资源回收。不可在加载或释放回调中等待同一个候选器完成卸载。

此工具只负责延迟加载与释放，不控制用户主动启动的持续播放，也不记录浏览行为。测试使用虚拟时间，在包目录运行 `dart test test/media_candidate_test.dart`。
