# engine_3d · 三维交互与渲染配套模块

面向 Flutter 宿主的低多边形查看器。主模块在启动阶段登记渲染服务，功能板块提供网格和界面。支持逐顶点 UV 贴图和纯色面混合，依赖 Flutter、vector_math 与同级的 engine_core，不要求 Android 权限或后台服务。

## 动态角色

`package:engine_3d/avatar.dart` 公开 AvatarRig、Joint、Skin、JointPose、AvatarModule 和渲染协议。通用蒙皮支持 32 个关节，每点最多 4 个影响。Actor 的贴图和形变由宿主提供。参考[角色接入示例](../engine_character/README.md)和[渲染适配器](../../docs/gpu24.md)。

## 在 Flutter 中接入

在宿主的 pubspec.yaml 将 engine_3d 和 engine_core 分别指向本地同级包。执行 `flutter pub get` 后导入公开入口。

```dart
import 'package:engine_3d/engine_3d.dart';
import 'package:engine_core/engine_core.dart';
import 'package:flutter/material.dart';

Future<EngineCore> start() async {
  final core = EngineCore()..register(ModelModule());
  await core.start();
  return core;
}

final pyramid = Mesh(
  vertices: const [
    Vec3(-1, 0, -1), Vec3(1, 0, -1),
    Vec3(1, 0, 1), Vec3(-1, 0, 1), Vec3(0, 2, 0),
  ],
  triangles: const [
    Triangle(0, 1, 4, Colors.blue),
    Triangle(1, 2, 4, Colors.teal),
    Triangle(2, 3, 4, Colors.cyan),
    Triangle(3, 0, 4, Colors.indigo),
    Triangle(0, 1, 2, Colors.black),
    Triangle(0, 2, 3, Colors.black),
  ],
  groundY: 0,
);

Widget modelPanel(ModelRenderer renderer) => SizedBox.square(
  dimension: 320,
  child: ModelViewport(
    renderer: renderer,
    mesh: pyramid,
    semanticLabel: '四棱锥',
  ),
);
```

由宿主调用 `core.service<ModelRenderer>()` 将渲染器传给 modelPanel。离开时先卸载功能板块，宿主结束时调用 `await core.stop()`。也可以登记自己的 EngineModule，在 start 中用 context.provide 暴露相同的 ModelRenderer 接口。每个引擎实例只登记一个服务提供方。

## 触控和控制器

- 单指拖动旋转。快速松手带惯性，重新触摸立即接管。双指缩放，双击恢复初始姿态。开启系统减少动效时关闭惯性。
- 键盘聚焦后用方向键旋转，等号键放大，减号键缩小，Home 键复位。
- 通过 `ModelController(yaw: 0, pitch: .03, zoom: 1)` 从正面观察模型。将控制器传给 ModelViewport 的 controller 参数，调用 rotateBy、zoomBy 和 reset，或用 addListener 观察 yaw、pitch、zoom。角度以弧度计，俯仰角范围为 −1.39 至 1.39，默认缩放范围为 0.65 至 2.8，可用 maxZoom 指定放大上限。控制器由创建方 dispose。未传控制器时视口自动创建和释放。
- 给视口有限宽高。透明背景可独立装饰。`wireframe: true` 显示穿透式原始三角形连线，可检查背面的网格结构。

## 大模型首次显示

0.9.0 增加可选的 `ModelViewport.preparing`。提供一个等待控件后，内置渲染器在 Android 的工作 isolate 中构建空间分割树，计算顶点法线与天空遮挡。期间手势仍可更新相机。首帧用准备完成时的相机角度绘制，切换模型时会忽略旧任务的显示请求。未提供等待控件或使用普通 `ModelRenderer` 时保留原来的同步绘制方式。

```dart
Widget preview(ModelRenderer renderer, Mesh mesh) => ModelViewport(
  renderer: renderer,
  mesh: mesh,
  preparing: const Center(child: Text('正在准备模型…')),
);
```

宿主也可以在预计使用模型时，先检查 `renderer is PreparedModelRenderer`，再调用 `await renderer.prepare(mesh)`，用 `renderer.isPrepared(mesh)` 查看状态。该接口可选，主模块的服务查找仍使用 `ModelRenderer`。相同网格复用正在运行的任务。不同网格串行准备，避免同时创建多个并发的模型准备任务。引擎停止后，进行中的计算可以结束，结果会丢弃。

工作 isolate 只接收几何数据、贴图尺寸和光照选项。贴图解码、宿主构造原始网格及 Canvas 录制仍在原有路径。使用含不可传递对象的自定义顶点时，视口在准备失败后回到同步绘制。小模型通常无需创建工作 isolate。

## 组织模型

用 Vec3 表示位置，X 向右，Y 向上，Z 正向朝向处于零旋转的观察者。Triangle 的前三个参数索引从 0 开始，第四个参数为不透明面色。纯色面使用双面平面着色，贴图面使用平滑顶点光照。顶点与三角形均在构造时复制并锁定。空网格、越界索引、不合法数值和零面积三角形会给出参数错误。可选 groundY 给出接触阴影高度。

focus 默认为包围盒中心，radius 默认为顶点距焦点的最大值。可微调焦点和半径进行构图，半径需至少覆盖最大距离的三分之一。默认距离为半径的 5.6 倍，单位半径在焦平面上占视口短边的 45.5%。正向水平旋转将前方顶点移向右侧。

## 贴图与混合材质

从 `dart:ui` 导入 `ui.Image`，将本地资源解码一次，让宿主持有该图片。下例用一张贴图覆盖四边形。所需的其余导入与上文一致。

```dart
import 'dart:ui' as ui;
import 'package:engine_3d/engine_3d.dart';
import 'package:flutter/material.dart';

Mesh texturedPanel(ui.Image image) => Mesh(
  vertices: const [
    Vec3(-1, 1, 0), Vec3(1, 1, 0),
    Vec3(1, -1, 0), Vec3(-1, -1, 0),
  ],
  triangles: const [
    Triangle(0, 1, 2, Colors.white),
    Triangle(0, 2, 3, Colors.white),
  ],
  texture: image,
  texCoords: const [
    Vec2(0, 0), Vec2(1, 0), Vec2(1, 1), Vec2(0, 1),
  ],
);
```

- 每个顶点对应一个归一化坐标 `Vec2(u, v)`。左上角是 (0, 0)，右下角是 (1, 1)。UV 接缝处的空间位置可相同，但索引必须分开。
- 在同一网格里混用纯色面时，将相应三角形的三个顶点都标记为 `Vec2.untextured`，即 `Vec2(-1, 0)`。只传坐标而不传图片时，所有面使用原有纯色。传入图片时务必同时传坐标。
- 默认模式的贴图面以三角形颜色作为乘色。照片通常使用白色，其他颜色会给图片染色。共享顶点处按照相邻三角形面积计算平滑法线。相机移动时视角、光照及遮挡会随之改变，默认模式的亮度系数限制在 0.88 到 1.00。
- `Mesh` 借用图片，宿主保留图片句柄至所有使用该图的视口卸载，最后调用 `image.dispose()`。需要换图时将新图绑定到新网格，待旧视口停止使用再释放旧图。引擎按需创建、释放单帧着色器及顶点提交对象，不会提前释放宿主图片。

## 可选人像光照

对带照片纹理的立体模型，在创建网格时选择 `MeshLighting.portrait`。以下示例借用已解码的图集，将同一份带 UV 的几何数据绑定到人像预设。相机、手势及渲染服务的调用方式保持不变。

```dart
Mesh litPortrait(Mesh source, ui.Image atlas) => Mesh(
  vertices: source.vertices,
  triangles: source.triangles,
  texCoords: source.texCoords,
  texture: atlas,
  lighting: MeshLighting.portrait,
  focus: source.focus,
  radius: source.radius,
  groundY: source.groundY,
);
```

- 省略 lighting 时使用 `MeshLighting.standard`。两种模式下纯色面都沿用原有着色。
- 人像预设对所有贴图面生效。画面左上方的暖主光、天空补光、右侧偏冷的轮廓光和柔和高光根据顶点法线及观察角度变化。保持三角形颜色为白色，避免额外染色。暗侧乘以衰减系数，亮侧只使用纹理每个颜色通道剩余的亮度空间，减轻额头、眼镜和牙齿泛白。
- 首次绘制会把网格顶点向上半球 12 个方向投影，估算例如下颌对颈部的天光遮挡。这个结果在模型空间缓存，随网格一起转动。几何位置重合且法线相近的 UV 接缝会平滑过渡，明显折角会保留。使用同一张图集即可，无额外深度贴图资源。
- 建议使用 Y 轴向上、几何细节充足、光线均匀的模型。稀疏顶点可能漏掉局部遮挡。预设无法消除照片原有阴影或重建被遮挡的纹理，也不进行实时投影追踪、皮肤识别或分区材质分析。

## 工作方式和限制

在首次绘制时按面平面划分空间，并分割跨越平面的多边形。旋转时按相机所在半空间从远到近遍历，投影三维坐标，计算主光、补光和轮廓光，使用 Flutter Canvas 批量提交顶点。请尽量复用同一个 Mesh 对象，避免每次 build 重建分割树。静止后渲染器不启动持续帧循环。

分割平面切过贴图三角形时，用相同的三维边长比例插值 UV 和法线，确保新切口两边共用采样点。按深度顺序批量绘制连续的同类材质，在纯色与纹理切换处、或到达 60,000 个三角形角点时分批。单批内对共享同一采样点、同一面色及法线朝向的贴图顶点只做一次投影和着色，用索引保持原绘制顺序。缓冲区按一批的上限循环复用。局部深度排序每帧只为每个面计算一次深度。

适用于静态网格和单张不透明贴图。Flutter Canvas 对每个投影后三角形内部的纹理坐标做线性插值，较大或倾斜的三角形在近景可能出现透视偏差。轮廓精细处应适当细分。首次构树耗时取决于拓扑复杂度。单个分支超过 18,000 个面、空间分割预算耗尽或树深达到 96 时，该分支改用局部深度排序，复杂相交面可能出现遮挡误差。未实现透明混合、骨骼、碰撞或 glTF 文件解析，宿主负责将模型转换为顶点、三角形和可选贴图。

## 本地验证

在本目录运行 `flutter pub get`、`dart analyze` 和 `flutter test --no-pub`。测试覆盖交叉面可见性、投影、UV 方向、混合材质切口、人像预设的暖光和冷色轮廓、照片明暗层次、天光遮挡、分批绘制、手势、键盘、减弱动效及释放。真机流畅度需按目标设备和模型单独实测。

在源码包的 `example/` 目录执行下列命令可单独测量两种表情的绘图指令录制耗时。第二条命令额外报告异步预处理耗时。

```sh
flutter test --no-pub -r expanded tool/portrait_benchmark_test.dart
PORTRAIT_PREPARE=1 flutter test --no-pub -r expanded tool/portrait_benchmark_test.dart
```

每种表情先预热 24 帧，再旋转一周测 72 帧，输出第 50 和第 95 百分位数，单位为微秒。计时从 `renderer.paint` 到 `endRecording()`，不包括 GPU 执行、屏幕合成和输入延迟。可将环境变量 `PORTRAIT_RGBA` 指向本地已建的私密目录，每种表情保存 6 帧 520×890 的 RGBA 数据以便逐字节比对。默认不保存文件。

## 在同一进程对比两个版本的旋转开销

本次优化保留了投影、光照参数和三角形顺序。对分割后含 n 个顶点的凸多边形，原先按扇形三角形的全部 3 × (n − 2) 个角点查询采样索引，现在只需 n 次。纯色面也只投影 n 个点。若一整个扇形会超出批次容量，将在该多边形开始前提交上一批。光照计算对归一化数值和整数颜色通道分别限幅。

线框模式下，填充绘制完成后复用已有的顶点暂存空间。顶点数小于原始三角形角点数且能放入这个空间时，每个原始顶点只需投影一次。否则仍逐角点投影。示例笑脸每帧额外的线框投影从 53,400 次减少至 10,080 次，严肃脸从 53,748 次减少至 9,979 次。这里仅统计线框叠加层，不包含填充和照明。

解压保留的 v0.11.0 源码，在新版本的 `packages/engine_3d` 内执行下列命令。将第一行替换成上版的实际路径。脚本需要完整源码树内的示例网格与贴图，并且只应使用可信的旧版本源码。

```sh
previous="/path/to/wired_v0.11.0/packages/engine_3d/lib"
flutter pub get
sh tool/compare_rotation.sh "$previous"
WIRE=1 sh tool/compare_rotation.sh "$previous"
```

工具会将旧版源码副本和测试模板放入包内临时构建目录，用同一 Flutter 测试进程分别预处理两份网格，交替调整新版与旧版每帧的绘制顺序。每种表情预热 24 帧后测量 72 帧，每隔 6 帧检查全部 520 × 890 像素的 RGBA 字节。不写出图片或人物纹理。两次命令合计比较 48 对帧。运行时间仅包含绘图指令录制，预处理、图片解码和像素对照均不在计时内。测试机负载和运行模式会影响结果，不能用来换算 Android 真机帧率。
