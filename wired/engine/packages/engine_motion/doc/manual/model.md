# 3D 模型与交互

切换笑脸和严肃，保留视角。用 ModelModule 和 ModelViewport 接入自己的模型。

## 在手机上试一遍

打开底栏「3D」，默认显示笑脸近景。点「严肃」查看闭口表情，点「笑脸」切回。先转到侧面，再放大到能看清嘴角和下巴，切换表情时可以在同一角度、同一倍率对比。近景、全身和线框下都可以切换。

单指左右拖动看人物侧面，上下拖动改变俯仰角。快速滑动后松手，让旋转自然停下，也可以再次触摸让它立刻停下。双指开合调节大小，双击复位当前镜头。开启系统减少动态效果后，仍可拖动，松手时不再惯性旋转。

五个工具按钮中，人形或人像按钮切换全身和近景，两种构图分别记住旋转与缩放。点第二个按钮检查线框，再点一次恢复材质。加减按钮可代替双指缩放。最右侧的复位按钮重置两个镜头、关闭线框并回到近景。复位和切换底栏标签都保留当前表情。应用进程重新启动后默认显示笑脸。

## 人物素材与隐私

0.8.3+14 沿用原有笑脸。严肃脸参考九张补充照片，使用图像工具生成的正面纹理参考，并在制作阶段离线拟合头部几何。手机只显示两套预先制作的静态造型，不做关键点检测。笑脸沿用原镜框贴图与立体镜腿。严肃脸的镜圈、鼻梁架和镜腿分别建模，透明镜片未模拟光学折射。服装贴图参考海边照片生成，环境海景单独生成。侧后方和遮挡细节依据多角度照片推测，近看可能出现接缝或与真人有差异。

安装包、源码和导出模型不含原始照片与拍摄坐标，但贴图可被提取。两种表情共用一张图集，只显示一个表情仍会带上另一张脸的纹理。请私密保存。对外分发自己的应用前，替换示例人物网格、贴图和预览素材。

## 跑通一个最小模型

在 Flutter 宿主的 pubspec.yaml 中给 engine_core 和 engine_3d 分别添加指向源码 packages 下对应目录的 path 依赖。运行 flutter pub get，将下面的完整示例放进 lib/main.dart，再运行 flutter run。拖动四棱锥，观察前后面相互遮挡和光照变化。

```dart
import 'package:engine_3d/engine_3d.dart';
import 'package:engine_core/engine_core.dart';
import 'package:flutter/material.dart';

final engine = EngineCore()..register(ModelModule());

Future<void> main() async {
  WidgetsFlutterBinding.ensureInitialized();
  await engine.start();
  final renderer = engine.service<ModelRenderer>();
  runApp(MaterialApp(home: Scaffold(
    body: Center(child: Preview(renderer)),
  )));
}

class Preview extends StatefulWidget {
  const Preview(this.renderer, {super.key});
  final ModelRenderer renderer;

  @override
  State<Preview> createState() => _PreviewState();
}

class _PreviewState extends State<Preview> {
  final camera = ModelController(yaw: .5, pitch: .2);
  final mesh = Mesh(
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

  @override
  Widget build(BuildContext context) => SizedBox.square(
    dimension: 320,
    child: ModelViewport(
      renderer: widget.renderer,
      mesh: mesh,
      controller: camera,
      semanticLabel: '彩色四棱锥',
    ),
  );

  @override
  void dispose() {
    camera.dispose();
    super.dispose();
  }
}
```

## 接到已有引擎

在宿主已有的启动清单中登记一次 ModelModule()。启动后取出 ModelRenderer 传给功能板块。退出该板块时释放自行创建的控制器，若未传 controller 则视口自行管理。宿主结束引擎会话时先卸载视口，再调用 await engine.stop()。更换渲染实现时，在下一次启动时登记另一个提供 ModelRenderer 的配套模块。

## 换网格与控制视角

Mesh 使用 Vec3 顶点和 Triangle 三角形。初始角度设为零时，X 向右，Y 向上，Z 正方向朝向观察者。每个三角形取三个从 0 开始的顶点索引和一种不透明颜色。避免重合顶点或三个顶点共线。默认围绕包围盒中心旋转，也可指定 focus 和 radius 进行构图，groundY 指定地面阴影的高度。

模型视口需要有限的宽高。调用 camera.rotateBy(.2, 0) 可水平旋转 0.2 弧度，camera.zoomBy(1.2) 放大到当前的 1.2 倍，camera.reset() 复原。缩放下限为 0.65。ModelController 的 maxZoom 默认为 2.8，示例为近景单独设为 3.65。也可在键盘聚焦后按方向键旋转，用等号和减号键缩放，按 Home 复位。给视口设置 wireframe 为 true 时会显示背面的连线，便于检查网格。

## 在自己的板块切换表情

示例在 example/lib/portrait_mesh.dart 中为笑脸和严肃分别提供 portraitMesh 和 seriousPortraitMesh。两个网格共用身体，各自使用对应的头部曲面和 UV。表情名称和选择逻辑属于示例板块。宿主可以用相同方式切换自有模型的不同姿态。

在 example/lib/model_panel.dart 中，功能板块为当前表情选取近景或全身网格。切换时，更新 ModelViewport 的 mesh，保留当前的 controller、wireframe 与 renderer。请勿在每次 build 时重新创建相机或解码图片。在 example 目录执行 flutter test test/portrait_entry_test.dart 可检查表情切换。

## 为网格接入 UV 贴图

1. 在宿主 pubspec.yaml 的 flutter.assets 下声明本地贴图。参考 example/lib/model_panel.dart，使用 ExactAssetImage 解析 assets/model/portrait.jpg。宿主取得 ImageInfo 后，将其中的 image 作为 Mesh 的 texture 参数。
2. 在 texCoords 中为每个顶点按相同顺序提供一个 Vec2(u, v)。左上角为 (0, 0)，右下角为 (1, 1)。每个三角面的三个坐标决定该面取用图中的哪一区域。照片通常搭配 Colors.white，其他面色会给贴图染色。
3. 同一 Mesh 可混用纯色面。将该面三个顶点的坐标全部设为 Vec2.untextured。相邻面需要不同 UV 或材质时，复制接缝处的顶点，分别引用新的索引。传入 texture 时必须同时传入完整的 texCoords。
4. 将 Mesh 交给 ModelViewport。近景和全身可用不同的 focus 与 radius，共享同一张解码后的贴图。切换表情时，在同一构图中保持这两个参数一致。
5. Mesh 借用图片，由宿主管理生命周期。停止使用贴图后移除 ImageStreamListener，待最后一个使用它的视口不再绘制时释放 ImageInfo。换图时先绑定新网格，等旧帧结束后再释放旧图片。示例切出 3D 页后保留相机状态，重新进入时再次解析贴图。

## 启用人像光照

在创建 Mesh 时传入 lighting: MeshLighting.portrait。它适用于有颜色纹理的人物，也可用于其他不透明模型。渲染器利用几何体估算上方各个方向的遮蔽，在相机转动时按法线更新主光、环境光与边缘亮度。下巴下方与领口附近的面受到遮挡时会变暗。法线在同位置的 UV 接缝处平滑处理。

近景和全身使用的每个 Mesh 都要选用该预设。默认的 MeshLighting.standard 保持普通渲染。该算法不分离照片里的原有阴影或反光，也没有模拟皮肤内部的光散射。宿主要根据自己的素材选择光照方案。模型始终需要对应的 UV 和贴图。示例背后的海景单独铺在场景底层。

## 适用范围

默认渲染器支持静态三角网格、单张不透明贴图、纯色面、透视和遮挡。贴图面使用平滑顶点光照。首次绘制会构建空间分割树，请跨帧复用同一个 Mesh。超出分割预算时局部切换到深度排序，交叉面可能有遮挡误差。近距离查看较大的斜面时，纹理可能出现透视偏差，细分三角形有助于减小偏差。当前未内置透明混合、骨骼和 glTF 文件解析。宿主可先把模型转换成顶点、三角面与对应的 UV 贴图。
