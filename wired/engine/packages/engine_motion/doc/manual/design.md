# 自定义 UI 与动效

开发者可以只改界面、只改动画，或让应用自己控制整个界面和动效。

## 在验收应用里比较

打开底栏「相册」，点开第一张照片后返回。勾选「自定义 UI」，照片会从拼图排版换成带说明的目录，全屏时会换用另一套按钮。勾选「自定义动效」，再点照片，观察翻起、展开与反向收回。两项可分别开启，翻页、缩放、下拉取消和系统返回仍使用同一份照片与导航状态。

这两个开关只为验收提供对照。开发时直接写自己的 Dart 代码。照片和选中项归功能板块管理。界面通过回调提交操作，动画根据同一份状态或进度绘制。改界面时无需重新启动服务，代码也无需引入验收应用。

## 完全由应用控制

在已有项目保留自己的 runApp、主题、路由、手势、动画控制器和渲染方式。仅依赖 engine_core，选择需要的配套模块。WiredHost.custom 原样返回 build 构造的根对象。启动器不会添加默认控件、主题、输入监听或动画时钟。下面展示宿主怎样把自己的应用交给启动入口。

```dart
import 'package:engine_core/host.dart';
import 'package:flutter/material.dart';

Future<WiredSession<Widget>> launch(Widget root) async {
  final session = await WiredHost<Widget>.custom(
    build: (_) => root,
  ).start();
  runApp(session.root);
  return session;
}
```

在 main 中先执行 WidgetsFlutterBinding.ensureInitialized()，再用 final session = await launch(const MyApp()) 启动已有的根组件。若业务要用配套模块，向 modules 传入模块列表，并在 build: (engine) 中通过 engine.service<T>() 传给对应板块。卸载根组件后再 await session.stop()。应用自己处理按键、焦点、无障碍、减少动效和资源释放。

在 example 目录执行 flutter run -t lib/custom_main.dart 即可直接运行独立旅行相册。它与验收相册共用 gallery_data.dart 中的十张照片。independent_app.dart 用自己的布局、手势和 AnimationController 实现翻页。入口没有登记动画配套模块。若要从依赖树去掉整个 engine_motion，参考源码的 custom_host 目录。

## 功能板块独立选择 UI 与动效

普通页面可以直接把自己写的组件传给 MotionPageLayer.builder。只改动画时保留原组件，传入 transitionBuilder。下面的详情页只接收关闭操作。你可以单独替换 detail、单独替换 slide，或同时替换两者。省略 transitionBuilder 时沿用原有的转场设置。

```dart
import 'package:engine_motion/engine_motion.dart';
import 'package:flutter/material.dart';

Widget detail(BuildContext context, VoidCallback back) => Material(
  color: const Color(0xfff8f5eb),
  child: SafeArea(child: Column(children: [
    Align(alignment: Alignment.topLeft, child: BackButton(onPressed: back)),
    const ListTile(title: Text('极光之夜'), subtitle: Text('雪山上空，绿光漫过夜色。')),
  ])),
);

Widget slide(BuildContext context, double t, Widget child) =>
    FractionalTranslation(
      translation: Offset(0, 1 - t),
      child: child,
    );

Widget album({required Widget Function(BuildContext, VoidCallback) view,
    WiredMotionBuilder? motion}) => MotionHost<int>(
  initial: 0,
  parentOf: (id) => id == 1 ? 0 : null,
  transitions: const FlutterMotionTransitions(),
  builder: (context, flow) => Stack(fit: StackFit.expand, children: [
    Center(child: FilledButton(
      onPressed: () => flow.to(1), child: const Text('照片说明'),
    )),
    MotionPageLayer<int>(
      flow: flow, destination: 1,
      builder: (context) => view(context, flow.back),
      transitionBuilder: motion,
    ),
  ]),
);

void main() => runApp(MaterialApp(
  home: Scaffold(body: album(view: detail, motion: slide)),
));
```

正式宿主可以把上面的 transitions 换成已注册的 engine.service<MotionTransitions>()，使用已有的导航状态和系统返回处理。需要自有导航与时钟时，直接使用上一节的入口。

## 让照片从自己的布局中展开

从 package:engine_motion/photos.dart 导入 PhotoViewerStage。下面的代码适用于已有的相册与查看器两站绑定。应用传入自己的照片列表。列表保留内置按钮，详情页使用应用提供的返回键，照片移动路径由应用定义。

```dart
import 'package:engine_motion/engine_motion.dart';
import 'package:engine_motion/photos.dart';
import 'package:flutter/material.dart';

Widget photos(MotionBinding route, List<ViewerPhoto> items) => PhotoViewerStage(
  binding: route,
  photos: items,
  catalogBuilder: (_, catalog) => SingleChildScrollView(
    child: Column(children: [
      for (var i = 0; i < catalog.length; i++)
        SizedBox(height: 180, width: double.infinity,
          child: catalog.thumbnail(i)),
    ]),
  ),
  controlsBuilder: (_, actions) => SafeArea(child: Align(
    alignment: Alignment.topLeft,
    child: IconButton.filled(tooltip: '关闭', onPressed: actions.close,
      icon: const Icon(Icons.close)),
  )),
  transitionBuilder: (_, frame) {
    final t = frame.progress;
    final rect = Rect.lerp(frame.source, frame.viewport, t)!
        .translate(0, -120 * t * (1 - t));
    return Stack(children: [
      Positioned.fromRect(rect: rect, child: ClipRRect(
        borderRadius: BorderRadius.circular(frame.sourceRadius * (1 - t)),
        child: frame.media(rect.size),
      )),
    ]);
  },
);
```

- 改目录时在 catalogBuilder 中决定图片的数量、位置和旁边的文字。每个索引保持一个挂载的 thumbnail，指定宽高。用 photoAt(i) 取出当前照片，open(i) 让旁边的标题也能打开该图。给 thumbnail 传 builder 后，应用负责内容、焦点、点击和无障碍，回调获得图片组件与打开操作。overlay 只与内置按钮配合。
- 改全屏控件时，controlsBuilder 接收 PhotoControls，包含 photo、index、length、fitted、close、toggleFit 和 select。自行处理安全区域和可读性，中间给滑动、双指缩放和单击留出命中空间。引擎跳过原控制栏、渐变和查看器玻璃背景。
- 改开合动画时传 transitionBuilder。frame.source 是实测缩略图位置，viewport 是整个舞台。progress 从 0 到 1 并支持回退。每帧只构建一次 media，给它正的有限尺寸。应用可以定义位移、透视、裁剪和背景。回调替代内置开合轨迹，翻页与缩放仍由查看器管理。手势取消时使用同一进度反向投影，减少动效时避免额外旋转。
- 省略任一项会保留相应的默认行为。相册实现见 example/lib/gallery.dart 与 album_design.dart。两者均调用公开入口。控件用法、完整自绘和功能板块接入之间可以独立选择。

## 作用范围与覆盖顺序

从 package:engine_motion/engine_motion.dart 引入完整 API。只用控件和局部动画也能引入 package:engine_motion/glass.dart。每项优先使用组件传入的参数，其次查找最近一层提供该项的 WiredStyle，未设置时采用内置效果。用 WiredStyle(inherit: false, child: ...) 在任意子树恢复内置默认值，再按需替换。不同窗口或并列区域互不干扰。

## 按钮与容器

GlassButton、GlassIconButton、GlassChoice 和 GlassControl 都接受 controlBuilder。回调得到上下文、WiredControlState、已带内边距的 child 和已经包含 child 的默认玻璃表面 builtIn。返回 child 的自定义包装，或直接返回或修饰 builtIn。两者只挂载一个。外层保留命中区域、按键、焦点、禁用和无障碍语义。自定义外观应保留足够对比和焦点提示。passThrough 模式将交互留给原组件，避免另加手势冲突。

pressure 范围为 0 到 1，strain 和 contact 的两个分量范围为 -1 到 1。还可读取 enabled、selected、hovered、focused、reduceMotion、radius、foreground、tint、passThrough。减少动效时压力和拉伸归零。普通 Flutter 子树、绘制逻辑和自定义布局都可以作为 child。需要折射时让 GlassScene 提供真实背景并保留 builtIn。自行替换表面不会自动获得折射。专用的融合轮廓、底栏光学层和 3D 网格各有独立接口。

## 独立动效

WiredMotion 的 active 决定目标进度，builder 接收上下文、0 到 1 的进度和稳定的 child。可用 Transform、ClipPath、CustomPaint 等编写任意轨迹。内置值为 280 毫秒、easeInOutCubic、以中心为基点从 0.96 倍缩放到 1 倍。首次挂载直接显示初始状态。中途反向沿当前进度返回，时长按剩余距离缩短。减少动效或 Duration.zero 直接落在目标。onEnd 仅用于本次实际完成的切换。不要在逐帧回调中发请求、写路由或另开时钟。

## 页面转场

WiredStyle 的 pageBuilder 接管作用域内的 MotionPageLayer。单页可传 transitionBuilder 单独覆盖。两个回调都接收上下文、当前可见权重 t 和页面 child。例如返回 FractionalTranslation(translation: Offset(0, 1 - t), child: child) 就能改为从下方滑入。

页面权重仍由唯一的 MotionHost 和 MotionTransitions 驱动。要改页面时长与曲线，在启动注册 CardMotionModule 时传入 FlutterMotionTransitions(duration: ..., curve: ...)。WiredStyle 上的 duration 和 curve 只用于独立的 WiredMotion。不要把页面权重再交给第二个时钟。自定义共享元素可通过 flow.bind 订阅原有进度。针对原生 Flet 的页面仍需 Flutter 扩展接入，Python 只发意图。此接口供开发者在编译时提供 Dart 代码，不下载或执行外部脚本。
