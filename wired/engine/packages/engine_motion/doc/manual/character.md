# 角色互动与骨骼驱动

用已有低模体验角色的连续动作与触摸反馈。手机上点底栏「3D」，再点「角色互动」。全程离线，不需要权限。

## 操作

- 轻点人物的头、身体或画面右侧手臂，分别触发歪头、点头、挥手。点到背景不会触发动作。
- 单指在画面上拖动，头颈朝目标转动。松手后回到待机。双指平移可转动相机，捏合可缩放。
- 先点「微笑」再点「挥手」，抬手过半时点「摇头」。观察手臂收回、头部接管和笑脸保持。表情和眨眼有独立通道。
- 点「卡通」切换分段明暗，点「全身」检查下摆。右上角可以暂停或复位。系统减少动态时改为静态姿势选择，再点同一动作可收回。

## 启动装配

宿主添加 engine_core、engine_performance、engine_3d 和 engine_character 四个本地包依赖。四个配套模块分别注册到同一个主模块。静态网格查看器才需要另外注册 ModelModule。验收壳同时保留两个入口。

```dart
import 'package:engine_core/engine_core.dart';
import 'package:engine_character/engine_character.dart';
import 'package:engine_3d/avatar.dart';
import 'package:engine_performance/engine_performance.dart';

Future<EngineCore> startStage() async {
  final core = EngineCore()
    ..register(PhysicsModule())
    ..register(BehaviorModule())
    ..register(AvatarModule())
    ..register(CharacterModule());
  await core.start();
  return core;
}
```

启动成功后解析 core.service<CharacterService>()。把对象注入功能板块。主模块只做登记、校验和生命周期管理。行为依赖物理。角色配套模块依赖行为与动态渲染。开发者可以在启动时替换同 ID、匹配版本和公开服务类型的实现。

## 绑定自己的角色

用 service.create(rig: rig, bind: poseMap, atlas: bytes, framing: framing) 得到 CharacterController，放到页面状态里。每个视口创建自己的控制器。atlas 是完整 PNG 或 JPEG 字节。Framing 用模型坐标指定中心高度、可见高度和最小宽度。传入 CharacterStage(controller: actor, onHit: handleJoint)，页面销毁时 actor.dispose()，宿主结束时 await core.stop()。

AvatarRig 持有静止网格、关节树、各点权重、另一表情目标位置和纹理坐标、闭眼偏移。没有表情的模型可以复用原坐标并传零偏移。Joint 的枢轴是静止时的世界坐标，父下标小于子下标，根为 -1。每点最多四个权重，总和为 1。PoseMap 将 PoseFrame 转为同顺序的 JointPose 列表，角度以弧度计。只在模型绑定层处理不同角色的关节位置、动作范围和权重。参考 example/lib/portrait_rig.dart。

开发者能单独设计按钮和触摸映射。常用指令有 actor.act(Act.wave)、actor.look(x, y)、actor.releaseLook()、actor.setSmile(true)、actor.pause(true)、actor.setToon(true)、actor.reset()。look 使用画面归一化坐标，左上角为 (-1,-1)，右下角为 (1,1)。onHit 接收当前可见三角形上权重最大的关节名。需要自定义手势时传 interactive: false，在外部调用控制器。

## 显示与性能

Android GLES 3 适配器参考 example/android 下的 WiredGpu.kt 和 MainActivity.kt。网格与纹理在创建表面时上传，每帧只发矩阵和表情控制值。在途帧上限为一帧，出现积压只保留最新姿态。maxFps 控制目标上限，实际速度取决于设备。切到后台或隐藏视口后停止计时并释放表面，回到前台从当前姿态重新提交。

没有 Android 适配器、图形上下文不可用或显式登记 AvatarModule(enableGpu: false) 时走 Flutter 兼容绘制，最高 24 帧每秒，三角面按中心深度排序，相交处可能出现遮挡误差。onBackend 可用来标示当前路径。GLES 3 表示实际使用的接口，模拟器可能软件执行。

这版保留原人物和肖像贴图，补了手的几何。眼睛随头转，眨眼为眼周变形，尚无独立眼球。两种表情源照片中的眼镜不完全一致，切换时可能短暂重影。头发与下摆采用局部关节弹簧，未做布料碰撞。当前接受已绑定的 AvatarRig，尚无通用 VRM 导入、自动绑骨、语音、对话和联网服务。
