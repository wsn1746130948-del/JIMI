# 玻璃控件与背景

用 GlassScene 安装真实背景，保留封面和正文的清晰度。

## 安装一次场景

若新 Flutter 工程与源码里的 packages 目录同级，在 pubspec.yaml 合并以下路径依赖。须保留 engine_motion 与 engine_core 的相对位置。执行 flutter pub get，使用下方公开入口。

```yaml
dependencies:
  flutter:
    sdk: flutter
  engine_motion:
    path: ../packages/engine_motion
```

```dart
import 'package:engine_motion/glass.dart';
import 'package:flutter/material.dart';

Widget toolbar(Widget content, VoidCallback close) {
  return GlassScene(
    backdrop: content,
    child: SafeArea(
      child: Align(
        alignment: Alignment.topRight,
        child: GlassIconButton(
          icon: Icons.close,
          tooltip: '关闭',
          onPressed: close,
        ),
      ),
    ),
  );
}
```

将 toolbar 放进有明确宽高的区域，例如 Scaffold.body。backdrop 放可见的 Flutter 背景。child 放文字、照片、操作按钮和需要保持原样的媒体。多个按钮共享最近场景的背景图像。原生窗口、其他应用和单独合成的视频表面需要宿主另行提供可用的 Flutter 背景。

## 选择控件

GlassButton 适合带文字的操作，GlassIconButton 用于有读屏提示的图标，GlassChoice 表示选择状态。GlassControl 可以包装任意前景，传入 semanticLabel 说明用途。已有的滑块或拖动识别器可用 passThrough 保留原有输入处理。

GlassControlTheme 的 refraction 控制折射，specularStrength 控制边缘高光。通过局部 GlassScene 配合 copyWith 只调整一组操作。比如把媒体附近的折射降到 0.24、高光降到 0.22，同时让封面留在前景。

## 边缘和背景文字

普通模式只在迎光弧面保留局部反光。按钮和底栏中央的放大率接近原始尺寸，主要折射发生在圆角和触点周围。让前景文字保持原位，避免把按钮标签画进 backdrop。系统高对比度和键盘焦点仍有清楚的提示。

## 开销与回退

场景中的普通背景重绘会产生更新。如果内容使用独立重绘的保留图层，可把对应的 Listenable 交给 backdropChanges。它只负责通知，图像来自实际背景。使用 onCapture 观察背景修订号，静止后应停止采样。

对于浮在滚动文字上的控件，优先提供局部 captureRegion。它使用场景内逻辑坐标，需要覆盖玻璃运动范围和折射余量。区域内多个控件可在合成当前帧时共享一次采样。小于视口四分之一且按采样比例计算不超过 36 万像素的独立场景也会自动启用。不要将全屏作为显式局部区域。未裁剪的大场景会限制更新频率，快速滚动时可能滞后。

没有取样源、着色器不可用、开启高对比度或主动设置 enableRefraction 为 false 时，控件会使用轻量外观。减少动效时仍保留可用的静态材质。要判断真实渲染路径，在 GlassControl 上监听 onRefractionChanged。
