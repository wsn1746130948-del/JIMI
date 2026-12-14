# 扩展与迁移

增加服务、替换适配器，或接入现有 Flutter 与 Flet 宿主。

## 给新的功能板块增加能力

先定义板块所需的最窄接口，再实现配套模块。例如，下面的示例通过公开接口取得一个本地标题。正式工程中可在启动清单替换提供者。

```dart
import 'package:engine_core/engine_core.dart';

abstract interface class TitleSource {
  String get title;
}

class Titles extends EngineModule implements TitleSource {
  @override
  String get id => 'local_titles';
  @override
  Version get version => Version(1, 0, 0);
  @override
  String get title => '本地曲目';
  @override
  void start(EngineContext context) {
    context.provide<TitleSource>(this);
  }
  @override
  void stop() {}
}

Future<void> main() async {
  final core = EngineCore()..register(Titles());
  await core.start();
  try {
    print(core.service<TitleSource>().title);
  } finally {
    await core.stop();
  }
}
```

## 接入同类用量数据源

实现 UsagePlatformAdapter 的 hasAccess、openSettings 和 readRecent。每次手动读取返回包含应用前台时长的 UsageSnapshot。若查询中发现撤权，抛出 UsageAccessDenied。把适配器传给 EngineUsageModule，沿用板块原本订阅的 UsageInformation。

Android 验收壳使用 engine_usage_android 和 Kotlin 桥。另一个宿主需要在自己的 FlutterEngine 注册相同协议、配置系统权限与启动项可见性。桥实现位于 example/android/app/src/main/kotlin/dev/example/engine_acceptance/。测试适配器只用于验证规则与异常。

## 迁移和版本

本次分发的 0.13.0+24 验收包沿用 dev.example.engine_acceptance 和原测试签名，可覆盖同包名同签名的 v0.4、v0.6、v0.7、v0.8、v0.8.1、v0.8.2、v0.8.3、v0.9.0、v0.10.0、v0.10.1、v0.10.2、v0.11.0 、v0.11.1 和 v0.12.0。此前单独安装的 v0.5 玻璃工作台使用 dev.example.engine_acceptance.glasslab，仍可独立打开。v0.13.0 不会覆盖这个并行试验版。工作台入口在「动效」页的「玻璃融合」右上角。

从 v0.8.3 升级，可按「互联与附近发现」接入可选配套模块。只在用户明确操作后开启会话。若宿主只按目标、完成页和转场阶段更新，可设置 MotionHost(rebuildOnTick: false)。直接读取中间权重驱动布局时保留默认值。

从 v0.8.2 升级，主模块和配套模块的登记方式不变。示例新增两种表情的选择。移植时在功能板块选择网格，保留已有的 ModelRenderer 和当前构图的 ModelController。使用私有人像以外的模型时，请一并替换纹理图集。

从 v0.7 迁移 3D 功能时，原有纯色 Mesh 可以继续使用。需要贴图的网格增加 texCoords 与 texture，保留原有 ModelRenderer 和 ModelViewport 调用。宿主负责图片解码与释放，功能板块选择模型和构图。接入流程见「3D 模型与交互」。

从 v0.4 迁移源码时保留 MotionHost、UsageInformation 与 GlassScene。需要多个独立操作共享轮廓时用 GlassFusionGroup。只需一个可拖动的吸附开关时选 GlassDock。旧的独立玻璃按钮可以继续单独使用，跨组不会自动拼合。

正式 Jimi 项目应先核对本地 Flet 与 Flutter 版本。自定义 Flutter 控件可以持有共享元素和真实背景，把目标与必要结果传给 Python，逐帧动画留在 Flutter。验收壳负责演示装配，正式 Jimi 的路由、安全区与平台桥仍需在其源码中对接。

## 给自己的程序带上手册

手册的 UTF-8 Markdown 位于 packages/engine_motion/doc/manual/。部署整个 engine_motion 包，在需要时读取已随应用打包的章节。程序启动过 Flutter 绑定后即可调用，默认读取本地 rootBundle。

```dart
import 'package:engine_motion/manual.dart';

Future<List<ManualTopic>> findGuides(String query) async {
  final topics = await EngineManualLibrary.load();
  return topics.where((topic) => topic.matches(query)).toList();
}
```

每章都有 id、title、summary 与原始 markdown。增加章节时在同一目录加入 Markdown 文件并把文件名加入 chapterIds，重建应用。首行用一级标题，空一行再放一句摘要。正文使用二级标题、分段文字和围栏代码块。
