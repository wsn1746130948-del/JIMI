# 液态玻璃界面

外观 → 界面风格的第四项为“液态玻璃”。前三项仍为经典、简约、千禧年。
界面选择、账号、主题颜色、经典导航偏好、聊天及 AI 记录保持原来的存储和业务逻辑。

## 实现边界

此应用使用 Flet/Flutter，而参考项目使用 Compose。新增的是项目内原生 Flutter
渲染扩展，不是将 Compose 的 Kotlin 文件直接导入 Python，也不是截图或透明模糊模拟。
光学及交互基于
[Kyant0/AndroidLiquidGlass](https://github.com/Kyant0/AndroidLiquidGlass/tree/65ab177e90e5c1d8c62e70cf7755841982da65f6)
固定提交移植，原始许可与署名保存在扩展目录。

- Flutter 引擎实时提供后方 GPU 纹理，圆角透镜在边缘折射真实内容。
- 七次采样色散、定向边缘高光、按压光照和内外阴影。
- 底栏的按压、连续追随手指、速度形变和松手回弹均由原生弹簧完成。
- 输入、列表、图片、消息与原有按钮事件保持原来的控制器。
- 样式切换前检查实际渲染能力并预热着色器；失败不覆盖当前界面或保存的偏好。
- 界面移动时跟踪坐标，稳定后停止额外帧时钟，静止卡片不会一直运行 Python 动画。

## 预览与以后打包

需要 Flet **0.86.5**、Flutter **3.44.8+** 和支持 shader image filter 的 **Impeller**。
普通 `flet run jimitalk_phone.py` 使用预编译的 Flet 客户端，不包含本项目自定义的
Dart 扩展；它仍可预览原三种样式，但选择液态玻璃会明确提示不支持并保留原界面。

根 `pyproject.toml` 已将扩展配置为本地开发依赖。以后正常执行 Flet 打包命令时，
Python 控件、Dart 渲染器、GLSL 着色器和许可证会一起打包，不需要修改全局 Flet 或
Flutter 安装目录。Android 支持情况由启动时的实际 GPU 检查决定，不以机型名称猜测。
Windows 自定义客户端需通过引擎启动参数 `--enable-impeller=true` 启用对应后端；
这不是 `flet build windows` 的构建选项。

本次只修改源码与本地构建配置，未生成或安装 APK，也未修改服务端。
开发前恢复点保存在 `D:/JIMI备份/JIMI_液态玻璃开发前_20261006.bundle`。

## 离线验证

Python 回归测试（不访问聊天服务器或 AI API）：

```powershell
cd "D:\ai code"
python -W error::RuntimeWarning -m unittest discover -s tests -p "test_*.py" -q
```

原生扩展测试使用 `flutter test --enable-impeller`。原生像素测试验证实际 GPU 输出，
不是只检查 CSS、透明度或数学公式；这不等于所有 Android 真机的帧率保证。
开发测试截图、Python 扩展测试包和隔离探针在 `D:/JIMI测试输出/液态玻璃_20261006/`，
不提交进 Git，也不是 APK。
