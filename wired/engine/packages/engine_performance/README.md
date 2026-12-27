# wired 角色行为与次级运动

`engine_performance` 是纯 Dart 包，提供两个可独立注册的配套模块。同一应用只需创建一个主模块。两项能力均无平台依赖、定时器或后台任务。

| 配套模块 | id 与版本 | 服务 | 依赖 |
| --- | --- | --- | --- |
| `PhysicsModule` | `engine_physics` 0.1.0 | `SpringPhysics` | 主模块 ^0.1.0 |
| `BehaviorModule` | `engine_behavior` 0.1.0 | `BehaviorService` | 主模块 ^0.1.0 和 `engine_physics` ^0.1.0 |

## 接入

在宿主的 pubspec 引用同目录下的 `engine_core` 和 `engine_performance`。这里用一个短程序模拟送入帧间隔。接入已有主模块时，把两次注册放到原有启动流程，在角色出现时创建会话，在销毁时释放会话。整个应用退出时由主模块的所有者停止引擎。

```dart
import 'package:engine_core/engine_core.dart';
import 'package:engine_performance/engine_performance.dart';

Future<void> main() async {
  final core = EngineCore()
    ..register(PhysicsModule())
    ..register(BehaviorModule());
  await core.start();
  final actor = core.service<BehaviorService>().create();
  try {
    actor.setSmile(true);
    actor.look(.65, -.25);
    actor.act(Act.wave);
    for (var i = 0; i < 150; i++) {
      actor.advance(const Duration(milliseconds: 16));
      if (i == 39) {
        final pose = actor.pose;
        print([pose.yaw, pose.wave, pose.smile]);
        actor.releaseLook();
      }
    }
  } finally {
    actor.dispose();
    await core.stop();
  }
}
```

- 每个角色独享一份 `PerformanceSession`。每帧只传上次更新以来的时间增量，再取不可变的 `pose` 交给绑定层。勿累计叠加上帧的绝对角度。页面不可见时停止送帧，回来后以新的时间戳为起点，避免补算后台时长。负数增量报错，零增量保持原姿势。为限制异常停顿的计算量，单次最多推进 2 秒，按至多 5 毫秒的子步求解。
- 把屏幕或视口中的横、纵相对位置换算成 `[-1,1]` 后传给 `look(x,y)`。屏幕向右和向下为正。横纵轴超出范围会被钳制，非有限值会被拒绝。目标保持至调用 `releaseLook()`。抬手、手势取消和视图销毁时注意解除跟随。命中哪个部位和如何回应由上层配置，行为服务不读取屏幕或传感器。
- `setSmile(true)` 指定持续笑脸，传 `false` 回到严肃。动作随时可改，新的身体动作接替先前意图，抬起的手臂在新动作进行时自然回落。重复挥手会从当前高度继续抬手。眨眼独立于动作和表情。调用 `reset()` 可立即清除动作、目标、表情、弹簧速度并恢复初始姿势。
- 宿主开启减少动态效果时调用 `setReduced(true)` 并停止连续送帧。之后用户每次输入可直接取 `pose` 绘制静态反馈。同一动作点第二次可取消。恢复动态时调用 `setReduced(false)`，保留视线和表情，清除临时动作。重置角色不会更改无障碍偏好。
- `dispose()` 可重复调用。销毁后可读取最后一帧，继续发指令会抛出 `StateError`。引擎停止时所有现存服务和会话一并失效，重启后重新查找。

## 动作与数据

坐标系为 X 向右、Y 向上、Z 向观察者。下面是标准服务在初始姿势下的参考时刻。各模型需要使用自己的骨骼和形变目标适配这些控制量。

| 指令 | 动作过程 | 取样检查 |
| --- | --- | --- |
| `Act.nod` | 低头、轻微回摆、浅点第二次 | 300 毫秒 pitch 约 +0.29 弧度 |
| `Act.shake` | 左右摇头并衰减 | 230 与 540 毫秒 yaw 约 +0.32、−0.32 弧度 |
| `Act.tilt` | 歪头停留并回正 | 500 毫秒 roll 约 −0.22 弧度 |
| `Act.wave` | 约半秒抬起手臂，挥动约一秒，约 2.1 秒落下 | 630 与 880 毫秒 wrist 约 +0.94、−0.94 |
| `Act.blink` | 闭眼、短暂停留、睁开 | 80 到 100 毫秒闭合，220 毫秒复原 |

`yaw` 向角色正面画面的右侧转为正，`pitch` 低头为正，`roll` 和躯干重心角 `sway` 绕 Z 逆时针为正。以上四项均为相对绑定姿势的弧度值。`breath`、`wave`、`smile` 和 `blink` 分别表示吸气、抬手、笑容和闭眼程度，均为 0 到 1。`wrist` 是 −1 到 1 的双向挥动量。`hair` 和 `hem` 为相对头部和躯干的附加局部 Z 旋转，分别限制在 ±0.13 和 ±0.085 弧度。

角色待机时使用不同周期的呼吸、重心变化和短暂视线停留。首次自动眨眼在约 2.64 秒开始，此后间隔在 2.87 到 5.27 秒之间变化。手动眨眼会重排下一次眨眼。模型若缺少独立眼睑或腕部形变目标，可跳过对应通道。

## 替换与独立使用

宿主可以在启动时注册自己的 `EngineModule`，按原 id、兼容版本与服务类型发布替代实现。行为服务只通过 `SpringPhysics` 接口获取独立弹簧。只需物理能力时可单独注册 `PhysicsModule`。

`core.service<SpringPhysics>().spring(frequency: 2.2, damping: .43)` 创建独立的一维振子。`step(seconds, target)` 将目标视为该段内的常数，并返回新位置。输入时间单位为秒，频率范围为 0.01 到 120 Hz，阻尼比范围为 0.01 到 1。`velocity` 为每秒的位移，`reset(position)` 可清空动量。发梢与衣摆通过欠阻尼振子跟随父级运动，输出局部角度差。该实现仅覆盖简化的次级运动，完整布料、发丝碰撞、骨骼蒙皮和几何命中需由其他能力提供。

在本包目录运行 `dart pub get --offline`（已缓存依赖时）、`dart analyze` 和 `dart test`。测试包含以另一套物理实现替换默认服务、动作中断、跨帧率采样、恢复和销毁。
