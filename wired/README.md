# JIMI · Wired

[返回 JIMI](../README.md) · [Wired Engine](engine/) · [Wired Ultra](ultra/) · [转场适配器](../extensions/jimi-wired/)

这里有两个项目。想在自己的 Flutter 页面里做可打断的转场，可以从 **Wired 引擎** 的最小示例开始。想研究如何把消息入口、设备助手和快捷设置放到 Android 主屏，可以看 **Wired Ultra**。

| 项目 | 源码入口 | 最小试用 |
| --- | --- | --- |
| Wired 引擎 | [核心模块](engine/packages/engine_core/lib/engine_core.dart) · [动效模块](engine/packages/engine_motion/lib/engine_motion.dart) · [全部 20 个包](engine/packages/) | [最小宿主](engine/custom_host/) · [玻璃控件](engine/consumer/) · [3D 与媒体示例](engine/example/) |
| Wired Ultra | [Flutter 桌面](ultra/lib/wired_ultra.dart) · [Android 服务](ultra/android_src/) · [宿主接口](ultra/host/) | [测试素材](ultra/ARTWORK.md) · [交互测试](ultra/test/) · [设备与构建说明](ultra/JIMI_OS.md) |

普通 JIMI 移动版沿用自己的入口。Wired Ultra 的开发与测试不要求把它设为系统桌面。完整设备版本还需要与 JIMI 30123 配套的宿主及构建输入，未随源码分发。

## 在本机验证

从仓库根目录开始，以下命令分别在两个子目录运行。先安装 Flutter 和 Python 3。已有完整依赖缓存时可以把 `flutter pub get` 替换为 `flutter pub get --offline`。

**Wired 引擎的最小示例**

```sh
cd wired/engine/custom_host
flutter pub get
flutter test --no-pub
```

**Ultra 桌面**

```sh
cd wired/ultra
python -B tools/generate_test_assets.py
flutter pub get
dart analyze lib test
flutter test --no-pub
```

**JIMI 转场与玻璃效果联测**

在仓库根目录执行 `pwsh -File wired/check.ps1 -Online`。这会检查 [jimi-wired](../extensions/jimi-wired/) 开发包。加上 `-Full` 会先检查全部引擎模块与三个引擎示例。已缓存依赖时可去掉 `-Online`。Ultra 测试单独运行。

## 开源前的开发记录

原有 26 个本地提交在以下两个分支中保留。它们原本共用同一条历史。查看 Ultra 时，若只想看桌面本身的改动，可使用第二行的比较链接。

| 部分 | 记录 |
| --- | --- |
| [引擎和共用开发脚本](https://github.com/wsn1746130948-del/JIMI/commits/history/wired-engine) | 2026 年 12 月 14 日的引擎基线和本机检查脚本，共 2 次提交 |
| [Ultra 的独立改动](https://github.com/wsn1746130948-del/JIMI/compare/history/wired-engine...history/wired-ultra) | 2026 年 12 月 15 日至 19 日的 24 次桌面迭代，涵盖主屏、助手、动效与轻声输入 |

历史分支按原提交时间排列，公开前调整了路径和邮箱，移除了私人会话、个人模型与未授权美术。请使用 `main` 上的当前代码进行开发。它还包含引擎基线之后新增的模块、同仓库依赖路径和可公开的演示素材。存档中的设备测试描述仅适用于当时的环境。

## English

Wired Engine and Wired Ultra are maintained in the JIMI repository. Engine is a modular Dart and Flutter toolkit. Ultra is an Android home screen that uses its core and motion packages. The two commands above exercise a small Flutter host and the desktop independently. The public examples use procedural artwork. The original device build requires separate inputs and signing material. The archive contains two shared baseline commits followed by 24 Ultra commits. Use `main` for development.

JIMI 自有源码依照 [AGPL-3.0-only](../LICENSE) 分发。第三方代码和素材遵循[对应的许可和署名要求](../THIRD_PARTY.md)。
