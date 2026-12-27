# Android 角色渲染适配器

`WiredGpu.kt` 是 Android 宿主与 wired 角色渲染能力之间的适配器。开发者可参照 `example/android/app/src/main/kotlin/dev/example/engine_acceptance/MainActivity.kt` 连接宿主。按目标包名调整两个文件中的包声明。每个 Flutter 引擎只接一次，接入时不需要新增网络、录音或文件访问权限。

1. 在 `configureFlutterEngine` 中通过 `WiredGpu(flutterEngine.dartExecutor.binaryMessenger, flutterEngine.renderer)` 创建并保留适配器。
2. 将 Activity 的 `onPause()` 和 `onResume()` 转给适配器。暂停期间停止提交帧，恢复时使用最后一组矩阵重画。
3. 在 `cleanUpFlutterEngine` 中先调用 `close()`，再交还 Flutter 引擎。宿主的场景组件也应在卸载时释放自己的纹理。
4. 用真实安装包检查首次展示、旋转屏幕、切换到后台再恢复、反复进出。某些手机的驱动与模拟器不同，请记录使用的实际渲染路径。

## 数据约定

功能板块调用 Dart 公开接口即可。以下是替换 Android 适配器时使用的内部通道 `wired/avatar_gpu`，使用 Flutter 的标准方法编解码器。

| 方法 | 输入 | 返回 |
| --- | --- | --- |
| create | width、height 为物理像素。atlas 为 JPEG 或 PNG 的 Uint8List。vertices 为 Float32List。indices 为三角形的 Int32List。bones 为 1 到 32 | 对应 Flutter Texture 的整数 id |
| frame | id 和 Float32List 格式的 data。顺序为表情权重、眨眼权重、卡通开关、观察投影矩阵、按注册顺序排列的骨骼蒙皮矩阵 | 成功提交后返回空值，暂挂时保留最新姿态 |
| resize | id、width、height。完成后重新发一帧 | 空值 |
| dispose | id。重复释放同一 id 安全 | 空值 |

顶点每条 27 个浮点数，依次是原位置 3、法线 3、原 UV 2、备用表情位置 3、备用 UV 2、眼睑位移 3、骨骼编号 4、骨骼权重 4、RGB 乘色 3。骨骼编号从零计，未使用的槽也填写有效编号，四个权重和为 1。UV 原点在左上方，负 U 代表纯色面。着色器在两个 UV 分别采样后按权重混色。所有矩阵均为列优先 4 × 4。每帧只传三个控制量及矩阵。

画面使用 GLES 3，独立线程和独立 EGL 上下文。每个场景只保留一帧在途，调用方应等待回执再发下一帧，避免历史帧积压。超前提交会返回 `busy`。深度缓冲优先使用 24 位，降级为 16 位。初建面积不超过 100 万像素时优先申请 4 倍多重采样，驱动不支持时使用普通采样。色彩为双面、不透明材质，模型外透明。当前的卡通开关提供分段明暗，未实现完整的 VRM 材质、透明发丝或投影系统。

纹理表面单边上限 4096、总像素不超过 4194304。单个图集压缩后最多 16 MiB，解码后每边最多 4096 像素。单个场景支持至多 262144 个拆色后的顶点和 500000 个三角形。每个 Flutter 引擎最多同时保留四个场景。实际应按设备内存和帧耗时降低分辨率和并发场景数。失败时调用方应停止发送旧帧并释放受影响的场景。

可通过 `python3 tool/gpu/verify.py` 单独测试着色器。运行环境及断言详见 [离屏测试说明](../tool/gpu/README.md)。
