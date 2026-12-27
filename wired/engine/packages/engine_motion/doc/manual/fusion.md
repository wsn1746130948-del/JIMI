# 按钮融合与分裂

用 GlassFusionGroup 让动作收成一个按钮，或让多个常用入口共用一条圆角工具栏。

## 声明一组操作

在一个有明确宽高的 GlassScene 中放入 GlassFusionGroup。为每个 GlassFusionAction 提供稳定的 id、读屏标签 label、前景 child、点击回调以及两套矩形。compactRect 决定靠近时的位置，expandedRect 决定拉开时的位置，两者均使用控件组内的逻辑像素。

需要合并成一个可点击按钮时，给 GlassFusionGroup 传 compactActionId，例如 'toggle'。它必须等于其中一项的 id。这一项的 compactRect 决定合并后的点击区和外形，宽高相同为圆形，宽大于高为胶囊形。将其他项的 compactRect 中心放在同一个点上，展开时使用互不重叠的 expandedRect。主按钮的 onPressed 负责切换 expanded。合并时只保留主按钮，隐藏项不接收触摸、键盘焦点或读屏操作。完整示例见 example/lib/optics_lab.dart 的 _FusionPanel。

不传 compactActionId 可以保留首页「文档」和「用量」这种组合。紧凑时相邻的等高操作共享一个常规胶囊，两个入口仍然能直接用。每个可见矩形至少预留 48 × 48 的点击区。把紧凑状态的边缘间距控制在 0 到 4 像素，展开时让间距大于 spacing。给组件周围留下变形空间。位置互相重叠会让操作目标难以区分。

## 可运行的双按钮示例

把这段代码放进已有 engine_motion 依赖、启用 Material 图标的 Flutter 工程的 lib/main.dart。点两侧按钮或向外拖动，检查合拢和分开。这里的背景由 Flutter 绘制，替换为自己的图片或列表即可。

```dart
import 'package:engine_motion/glass.dart';
import 'package:flutter/material.dart';

void main() => runApp(const MaterialApp(home: PairDemo()));

class PairDemo extends StatefulWidget {
  const PairDemo({super.key});

  @override
  State<PairDemo> createState() => _PairState();
}

class _PairState extends State<PairDemo> {
  bool split = false;

  void change(bool next) {
    setState(() => split = next);
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      body: GlassScene(
        backdrop: const DecoratedBox(
          decoration: BoxDecoration(
            gradient: LinearGradient(
              colors: [Color(0xff246c92), Color(0xff251e56)],
            ),
          ),
          child: Center(
            child: Icon(Icons.waves, size: 200, color: Colors.white30),
          ),
        ),
        child: Center(
          child: SizedBox(
            width: 244,
            height: 90,
            child: GlassFusionGroup(
              expanded: split,
              onExpansionChanged: change,
              draggable: true,
              spacing: 18,
              actions: [
                GlassFusionAction(
                  id: 'join',
                  label: '合拢',
                  compactRect: const Rect.fromLTWH(65, 17, 56, 56),
                  expandedRect: const Rect.fromLTWH(16, 17, 56, 56),
                  onPressed: () => change(false),
                  child: const Icon(Icons.unfold_less),
                ),
                GlassFusionAction(
                  id: 'split',
                  label: '分开',
                  compactRect: const Rect.fromLTWH(123, 17, 56, 56),
                  expandedRect: const Rect.fromLTWH(172, 17, 56, 56),
                  onPressed: () => change(true),
                  child: const Icon(Icons.unfold_more),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}
```

## 谁负责动画

板块保存展开目标 expanded，收到 onExpansionChanged 后更新目标。引擎依据按钮位置计算共享轮廓、连接处折射和高光，跟踪按压与拖动，再用弹簧收敛。不要在板块里另建逐帧时钟。若按钮在重新排序时更换了 id，应先检查是否丢失了原控件的交互身份。

## 拖拽吸附与按压

从「动效」页打开「玻璃融合」，点右上角「工作台」。先按住计数按钮再松开，观察文字与玻璃边缘一起回弹。把星形手柄向左拖近锚点，松手吸附为一枚圆形按钮。整个圆面都能触发操作。向右拖可拆开，轻点手柄也能切换。进入「材质细节」切换底纹，再返回检查计数和吸附状态。

从 package:engine_motion/glass.dart 导入 GlassDock，放进 GlassScene 的前景。功能板块用布尔值 docked 表示是否吸附，在 onChanged 中用 setState 保存新值并传回 docked。用 handleIcon 和 anchorIcon 分别替换手柄与锚点图标。手柄接收操作，锚点仅标示吸附位置。

自定义按钮时，把文字和图标放进 GlassControl 的 child。它们默认随玻璃一起下沉、回弹，点击区域保持原位。要让播放器封面和标题始终清晰且位置稳定，把它们作为按钮外的独立前景，背景纹理则放在 GlassScene 的 backdrop 中。

## 如何验收

在「玻璃融合」点一下「分开」或向任一侧拖开。轻点两侧箭头换背景，向中间拖动箭头或轻点「合并」。收好后应当只有一颗「分开」按钮，左右旧位置不再切换背景。缓慢反向拖动，观察连接变细和分开。再分别点击每个图标，确认回调各自生效。背景不支持取样时仍应可点击。可用 onRefractionChanged 检查当前是否在使用实时折射。
