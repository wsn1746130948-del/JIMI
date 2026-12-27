# 排查与验收

定位玻璃、转场、数据与打包问题。

## 按钮能点但玻璃没有连起来

核对操作是否属于同一个 GlassFusionGroup，按钮 id 是否唯一，紧凑端的边缘间距是否足够小。检查 GlassScene 是否提供了实际可见的背景，大小是否有限。拖动后需要将 onExpansionChanged 的终值写回 expanded。

如果 onRefractionChanged 始终返回 false，检查系统高对比度、主题的 enableRefraction 和着色器资源。把有明显直线的 Flutter 内容放进 backdrop，移动背景观察边界。若照片或标题随玻璃扭曲，把媒体主体和文字移到 child。输入后持续无故重绘时，检查上游 backdropChanges 是否一直发通知。

## 转场一半跳到旧页面

确认同一组页面共用一个 MotionHost。在回调中以 onSettled 或单次意图的完成结果决定是否提交路由。新意图接管后应忽略 superseded；页面销毁后应忽略 detached。不要在功能板块里再次 push 相同目标。

## 用量页不出数据

区分未授权、系统服务不可用、已授权未读取、成功但时长为零。确认用户已点读取，板块处于前台，Android 桥已挂在对应 FlutterEngine 上。退出后再进需要重新手动读取。故障排查可用测试适配器模拟来源，正式页面仅展示系统真实返回的结果。

## 人物贴图没有显示

在验收壳中点「重新载入人物」可重试。开发时检查宿主 pubspec.yaml 是否声明图片并重新构建。只有纯色时，确认传入了已解码的 texture。图案上下颠倒时，检查 UV 的原点是否在左上角。材质边缘拉成条纹时，检查接缝的两侧是否各有独立的顶点索引。

## 本地验证与打包

在源码根目录运行检验脚本。构建 arm64 包后，把 Android SDK 的 apksigner、apkanalyzer、zipalign 加入 PATH，再运行审计脚本。源码包中的签名配置会使用本机开发证书。

```sh
sh tool/verify.sh
cd example
flutter build apk --release --target-platform android-arm64
cd ..
python3 tool/verify_apk.py --arm64-only example/build/app/outputs/flutter-apk/app-release.apk
```

读者页面报告加载失败时，先检查 engine_motion 的 pubspec.yaml 是否包含 doc/manual/，再完整重建。仅热重载代码可能无法刷新资源清单。
