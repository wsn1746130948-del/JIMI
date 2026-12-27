# 滑动底栏与相册

接入 GlassBottomTabs，打开相册，并复用玩具箱的三种手势控件。

## 在验收包里试用

底栏有「动效」「相册」「3D」「玩具箱」「手册」五个标签。点任一项切换，或按住选中的玻璃滑块，横向拖到另一项再松手。试着在两个标签之间改变方向，观察滑块跟手移动、放手后吸附。回到「动效」，顶部「文档」仍可全屏阅读，旁边是「用量」。

## 接入滑动底栏

底栏采用 JIMI Hydrogen 的液态玻璃材质。底轨和选中镜片共用同一份经过增饱和与模糊处理的背景。按住时镜片抬起，蓝色图标随镜片裁剪，文字单独绘制。底轨高 64，镜片静止时高 56。宿主预留左右各 14、底部 10 以及系统安全区，避免裁掉按压效果。没有 GlassScene 或启用高对比度时使用实色底栏。

在「玻璃控件与背景」所述的 Flutter 工程中启用 Material 图标。把以下完整示例放进 lib/main.dart 后运行。拖动底栏切换标签，滑动列表可对照下方的真实背景。示例切换本地列表的标题和图标，实际功能板块由宿主提供。

```dart
import 'package:engine_motion/glass.dart';
import 'package:flutter/material.dart';

void main() => runApp(const MaterialApp(home: TabsDemo()));

class TabsDemo extends StatefulWidget {
  const TabsDemo({super.key});

  @override
  State<TabsDemo> createState() => _TabsState();
}

class _TabsState extends State<TabsDemo> {
  static const tabs = [
    GlassTabItem(label: '动效', icon: Icons.motion_photos_on),
    GlassTabItem(label: '相册', icon: Icons.photo_library),
    GlassTabItem(label: '3D', icon: Icons.view_in_ar),
    GlassTabItem(label: '玩具箱', icon: Icons.toys),
    GlassTabItem(label: '手册', icon: Icons.menu_book),
  ];
  final scroll = ScrollController();
  int current = 0;

  @override
  void dispose() {
    scroll.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final insets = MediaQuery.paddingOf(context);
    final size = MediaQuery.sizeOf(context);
    return Scaffold(
      body: GlassScene(
        captureRegion: Rect.fromLTRB(
          0, (size.height - insets.bottom - 138).clamp(0.0, size.height),
          size.width, size.height,
        ),
        backdropChanges: scroll,
        backdrop: ListView.builder(
          controller: scroll,
          padding: EdgeInsets.only(
            top: insets.top,
            bottom: insets.bottom + 108,
          ),
          itemCount: 32,
          itemBuilder: (_, i) => ListTile(
            leading: Icon(tabs[current].icon),
            title: Text('${tabs[current].label} · ${i + 1}'),
            trailing: const Icon(Icons.waves),
          ),
        ),
        child: SafeArea(
          child: Align(
            alignment: Alignment.bottomCenter,
            child: Padding(
              padding: const EdgeInsets.symmetric(
                horizontal: 18,
                vertical: 12,
              ),
              child: GlassBottomTabs(
                selectedIndex: current,
                items: tabs,
                onSelected: (i) => setState(() => current = i),
              ),
            ),
          ),
        ),
      ),
    );
  }
}
```

## 预览与提交

用 3 到 5 个 GlassTabItem 组成底栏。每项提供简短的 label 和 icon，可用 selectedIcon 区分选中图标。底栏高 64 个逻辑像素，周围留出伸展空间，滚动内容最后一项要能移到底栏上方。

selectedIndex 从 0 开始。onSelected 仅在选择改变时通知，宿主将结果写回当前索引。有路由时，把选择交给唯一的 MotionHost，再由当前目标映射回索引。onPreview 提供连续的浮点位置，适合预览。拖过中间项或取消手势时，不要用预览值提交路由。

GlassScene.backdrop 放实际可见的 Flutter 内容，底栏放进 child。底栏面板和滑块共享当前提交帧底部的区域。这个示例的场景占满屏幕，嵌入局部容器时用 LayoutBuilder 取得该容器的尺寸。用 onRefractionChanged 检查是否有可用折射。高对比度或缺少取样源时使用轻量外观。拖动与松手吸附参考 Kyant0/AndroidLiquidGlass 的 LiquidBottomTabs.kt，本引擎使用 Flutter 独立实现。

## 从缩略图到全屏

在「相册」点缩略图进入全屏。左右划动或点底部胶片切换，双击放大再双击复位。也可双指缩放，放大后拖动查看局部。原始倍率下向下短拖松手会取消，继续拖远可收回。验收壳使用内置照片，无需读取手机图库。

验收壳的 example/lib/gallery.dart 中，GalleryPanel 负责选择照片和排列缩略图。给它传入两站的 binding，将 onBack 接到 flow.back。可用 initialIndex 指定从哪张图开始，首张的索引是 0。

接入自己的相册时，从 package:engine_motion/photos.dart 引入 PhotoViewerStage。用 ViewerPhoto 指定图片来源 image、标题 title 和宽高比 aspectRatio。可选的 caption 提供说明，preview 为胶片栏提供小图。

将非空照片列表交给 photos，在 catalogBuilder 中用 catalog.thumbnail(index) 建立缩略图。每张图只放一个有明确宽高的缩略图，保持这些组件挂载，以便切换照片后能定位到对应的返回位置。

在同一 MotionHost 中声明相册和查看器两个目标，让查看器的父级指向相册。MotionGroup 的 visibleAt 需要同时包含两个目标。把 flow.bind 返回的「相册、查看器」两站绑定交给 PhotoViewerStage 的 binding，保留同一棵组件树，便于返回时找回原始缩略图。

## 玩具箱的四个入口

从 package:engine_motion/gestures.dart 导入以下三个组件。给每个组件明确的可用宽高。需要折射的组件放在 GlassScene.child 中。

「旅行票夹」使用 FlingDeck。将 itemCount 设为至少 2。在 itemBuilder 中用 index 构建卡片，将 advance 接给最上层卡片的点击回调。点按翻到下一张，或向左右甩出。轻拖后松手会回到原位。用 onChanged 接收切换后的索引。

「潮汐镜」使用 GlassLoupe。用 diameter 设置镜片直径，至少留 48 个逻辑像素。在镜片上起手，拖过背景对照局部放大效果。轻点镜片可回到中心。从镜片外开始滑动可滚动页面。

「扇形调色盘」使用 FanMenu，建议预留至少 240 × 170 个逻辑像素。actions 接收 2 到 4 个 FanAction。给每项提供 icon、label 和 onPressed。点击中央按钮展开菜单，点选一项后菜单收回。验收壳在回调中切换天色，自己的功能板块可以在这里执行对应操作。

「相册 · 自定义 UI 与动效」直接跳到相册。点上方两个开关，再点开同一张照片。自定义 UI 将网格换成带说明的摄影目录，并换掉全屏控件。自定义动效让相片翻起后展开。两项都可以单独启用。开发者可在「自定义 UI 与动效」一章查看接入方式。
