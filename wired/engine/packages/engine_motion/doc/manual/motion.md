# 转场与返回

让照片、播放器和普通页面共用 MotionTransitions。

## 折返与输入恢复

MotionHost 的 onSettled 用于确认最终目的地改变。快速折返或取消返回时，最终页面可能没有改变。需要解除点击拦截、释放旧页面或通知其他宿主时，使用 onTransitionEnd。它在最后一帧结束后通知当前页面，忽略已经被接管的旧目标和已卸载的宿主。点选已经静止的当前页时没有转场，不应加锁。

连续切换三个以上页面时，MotionTabStage 默认只启用目标页和权重最大的离场页内部动画。其他仍然可见的页面保留位置和画面，外层位移始终连续。如果页面必须同时播放内部动画，可传 limitBackgroundTickers: false。原生播放器和网络订阅仍需各自的生命周期管理。

flow.bind 会保留正在监听或拖动的绑定，另缓存最近使用的 32 个空闲绑定。长期持有的控制器请在组件卸载时移除监听。不要依赖长期闲置的绑定对象一直保持相同身份。

## 建立一个目标层级

启动后取出 core.service<MotionTransitions>()，传给 MotionHost。功能板块决定目的地和展示内容，动画配套模块管理每一帧。以下组件可放在现有 MaterialApp 中，依赖来自宿主启动阶段。系统返回也应交给同一个 flow。

```dart
import 'package:engine_motion/engine_motion.dart';
import 'package:flutter/material.dart';

enum ViewId { home, detail }

Widget panel(MotionTransitions transitions) {
  return MotionHost<ViewId>(
    transitions: transitions,
    initial: ViewId.home,
    parentOf: (id) => id == ViewId.home ? null : ViewId.home,
    builder: (context, flow) => PopScope<Object?>(
      canPop: !flow.canGoBack && flow.value.weight(ViewId.home) == 1,
      onPopInvokedWithResult: (didPop, _) {
        if (!didPop) flow.back();
      },
      child: Stack(
        fit: StackFit.expand,
        children: [
          Center(
            child: GlassButton(
              label: '展开',
              onPressed: () => flow.to(ViewId.detail),
            ),
          ),
          MotionPageLayer<ViewId>(
            flow: flow,
            destination: ViewId.detail,
            builder: (_) => Scaffold(
              body: Center(
                child: GlassButton(label: '返回', onPressed: flow.back),
              ),
            ),
          ),
        ],
      ),
    ),
  );
}
```

## 中途改选目标

flow.to(destination) 发起意图，flow.back() 请求当前目标的上一级。展开途中按返回时从当前位置收回。此时改选新目标，先前的请求会以 MotionOutcome.superseded 结束。宿主卸载时未完成的请求以 detached 结束。

flow.value.target 是当前意图，settled 是已提交的目标，phase 标明所处阶段。onSettled 在已提交目标改变时通知宿主，适合对齐外部导航与发送必要结果。不要用 target 记录已到达页面。

## 接入共享元素

用同一份 flow.bind 绑定目标顺序。照片给 EdgeReturnStage.controlled 传入首页、照片两站，播放器给 PlayerMotionStage 传入首页、全屏、歌词三站。共享标题和封面要保存在同一 Flutter 子树中，才能跟踪原始元素的位置。

MotionGroup 把离开中的板块排除出输入和读屏。MotionPageLayer 适合普通整页。若要验证全局关闭转场，在启动时登记 CardMotionModule.instant()，同一组页面会直接到达目标，控件的局部按压反馈由玻璃主题和系统动效设置控制。
