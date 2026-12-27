# 海岸机器人绑定

这套绑定只属于验收壳。通用的骨骼、蒙皮与命中检测位于 `package:engine_3d/avatar.dart`，控制姿态来自 `package:engine_performance/engine_performance.dart`。两个包都不需要导入验收壳。现有低模仍是原人物，未重新生成人物照片。

## 绑定文件

- [robot.dart](../example/lib/robot.dart) 定义关节、机器人的几何体和 LED 调色板。
- `robotMesh` 和 `seriousRobotMesh` 对应两套表情，顶点顺序保持一致。
- `buildRobotRig()` 将静态构件装配为可转头、挥手与眨眼的模型。

示例网格有 3,458 个顶点、6,764 个三角形。关节定义集中在 `_joints`。

| 关节 | 动作及命中区域 |
| --- | --- |
| root | 固定机器人底座 |
| spine | 控制机身 |
| neck、head | 控制转头和面板朝向 |
| antenna、belt | 天线和腰部附件 |
| shoulder、elbow、wrist | 驱动手臂和手腕 |

## 更换模型时的注意事项

1. 使用 X 向右、Y 向上、Z 向观察者的静止坐标。绑定枢轴写绝对位置，父节点排在子节点之前。每个顶点最多四个权重，权重和为一。模型比例、关节名称、触摸映射由开发者设定。
2. 两个表情的顶点序号、三角形、UV 切缝和材质类型要一一对应。先混合位置，再加入眨眼位移和蒙皮。图集上各自采样后混合颜色，可避免跨图块取到其他区域。
3. 调整造型时一并检查眨眼偏移和触摸区域。
4. 新增贴图、网格或骨骼前请确认有权分发相关素材。

在 `example/` 下运行 `flutter test test/portrait_rig_test.dart`，检查骨骼、表情和交互。
