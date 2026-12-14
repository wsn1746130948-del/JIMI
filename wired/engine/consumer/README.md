# 独立消费端 · 双按钮融合与光栅校准

这是一个单独的 Flutter 应用入口。它通过 `../packages/engine_motion` 解析依赖，界面只导入 `package:engine_motion/glass.dart`。主项目的示例壳、Android 桥和用量授权均不参与此应用的编译。

## 运行手册中的双按钮

`lib/fusion.dart` 对应[手册中的完整代码](../packages/engine_motion/doc/manual/fusion.md)，直接调用 GlassFusionGroup。点击右侧分开，左侧合拢，或拖动按钮中途反向。执行下列命令。

```sh
flutter pub get
flutter test test/embedded_example_test.dart test/fusion_proof_test.dart
flutter run --release -t lib/fusion.dart
```

第一个测试比对手册示例，再从它的 main() 入口检查点击和位置。第二个测试测量连接处厚度、分裂间隙的透明度、移动背景在玻璃内外的偏移以及静止采样次数。

## 运行光栅校准

`lib/main.dart` 在普通 `Scaffold` 里安装一次 `GlassScene`。背景是本应用的 `CustomPainter`，绘制并移动两种颜色的光栅。前景包含 `GlassButton`、`GlassChoice` 和用一个 `Icon` 作为内容的通用 `GlassControl`。点「平移光栅」移动背景，点圆形按钮复位，「校准线」可关闭和重开竖线。按钮与图标直接共用背景，消费端无需自行截屏、传图或编写 shader。

在本目录、使用 Flutter 3.44.8 运行以下命令。

```sh
flutter pub get
dart analyze
flutter test
flutter build bundle --debug -t lib/main.dart
```

最后一条命令生成 `build/flutter_assets/`，包含从此独立入口编译出的 `kernel_blob.bin`、库的着色器与 Flutter 资源。另验证了 `flutter build bundle --release -t lib/main.dart` 生成发行用资源。交付的试用 APK 见压缩包根文档。

`test/consumer_glass_test.dart` 测量同一条源线在控件内外的位置。分别取得有竖线、无竖线两次渲染并相减，可以排除两次都存在的字体、填色和高光。还会移动背景、保持背景不动按下普通按钮，并验证图标控件的语义和键盘复位。若设置 `GLASS_CONSUMER_EVIDENCE` 为目录，测试会另存校准图；`GLASS_CONSUMER_FONT` 可指定本机中文字体用于截图。设备具备相应软件栈时，可另运行 `flutter test --enable-impeller` 比对两种渲染路径。

## 在自己的 Android 测试设备运行

`android/` 是此消费端自己的最小 Android 工程，包名 `dev.example.glass_consumer`。它只启动 Flutter 活动，无用量桥。安装目标为 Android 15 及以上。工程使用本机开发签名，发行清单移除了互联网权限。连接设备后在此目录运行以下命令。

```sh
flutter devices
flutter run --release -d <设备ID> -t lib/main.dart
```

如仅需重建独立 ARM64 样例包，执行 `flutter build apk --release --target-platform android-arm64`。输出位于 `build/app/outputs/flutter-apk/app-release.apk`。
