# JIMI

[English](README.en.md) · [开发指南](docs/LOCAL_DEVELOPMENT.md) · [构建与测试](docs/BUILD_TEST.md) · [版本记录](CHANGELOG.md)

JIMI 是一套面向 Android 和 Windows 的即时通信工具。你可以在同一个账号下使用私聊、群聊、联网搜索、AI 对话和收藏，也可以自行部署服务端并从手机管理。

安卓客户端提供 Hydrogen 和 Oxygen 两种模式。Hydrogen 保留聊天、搜索和个人设置。Oxygen 另有生活、信息流和音乐入口。两种模式共用账号和本机数据。

## 从哪里开始

| 程序 | 入口 | 主要技术 |
| --- | --- | --- |
| Android 客户端 | [jimitalk_phone.py](jimitalk_phone.py) | Python、Flet、Flutter、Kotlin |
| Windows 客户端 | [jimitalk(refresh).py](jimitalk%28refresh%29.py) | Python、PySide6 |
| Windows 服务端 | [123.py](123.py) | Flask、CustomTkinter |
| Android 管理端 | [jimi_remote_control.py](jimi_remote_control.py) | Flet、设备绑定与管理接口 |

先阅读[架构图和数据流](docs/ARCHITECTURE.md)。如果准备修改某项功能，可以直接查[源码索引](docs/SOURCE_GUIDE.md)。[服务端与管理端说明](docs/SERVER_REMOTE.md)解释了账号、权限和存储位置。

## Wired 系列

JIMI 仓库同时维护两个可单独测试的项目。

- **[Wired 引擎](wired/engine/)** 提供 20 个 Dart 和 Flutter 包。可以从转场、玻璃控件和 3D 交互开始，也可以只用缓存、调度或媒体播放模块。[JIMI 转场示例](extensions/jimi-wired/)展示了如何让动画和玻璃效果跟随同一个进度。
- **[Wired Ultra](wired/ultra/)** 是 JIMI 的 Android 桌面实验。它把设备助手、消息入口和快捷设置带到主屏。公开版可以离线运行桌面测试，完整安装包仍需匹配的 30123 宿主。

[项目入口、版本和提交记录](wired/README.md)

## 先在本机验证

在 Windows PowerShell 进入仓库根目录，使用 Python 3.12 和 Node.js 运行一组无需登录的测试。

```powershell
py -3.12 -m venv .venv
$py = ".\.venv\Scripts\python.exe"
& $py -m pip install -r requirements-server.txt -r requirements-desktop.txt beautifulsoup4==4.14.3 soupsieve==2.8.3
$env:PYTHONUTF8 = "1"
$env:PYTHONPATH = "$PWD;$PWD\tests;$PWD\extensions\jimi-liquid-glass\src;$PWD\extensions\jimi-update-native\src"
& $py -B -m unittest -q test_source_installation test_server_connection test_account_access_server
node --test tests/music_lx_host.test.cjs tests/music_provider_host.test.cjs tests/musicfree_lyrics.test.cjs
```

## 在自己的环境中运行

这是源码快照。部署前请先读[配置与资源清单](docs/SETUP.md)。仓库没有预置登录账号、生产地址、签名私钥、用户数据库或第三方 AI 凭据。模型权重、品牌图像和开屏宣传片由部署者单独准备。请勿把此快照直接覆盖到正在运行的服务端或已签名发行版。

音乐功能可使用本机文件、个人曲库和兼容的授权来源。歌曲目录中的记录不保证当前账号拥有播放权限。详见[手机端说明](docs/MOBILE.md)。

## 参与维护

[贡献指南](CONTRIBUTING.md) · [安全与隐私](SECURITY.md) · [第三方组件与许可范围](THIRD_PARTY.md)

## 开源许可

本仓库中的 JIMI 自有源代码采用 [GNU Affero 通用公共许可证第 3 版](LICENSE)（`AGPL-3.0-only`）。第三方代码、字体、数据和音频示例等材料保留各自的许可和署名，详见[第三方说明](THIRD_PARTY.md)。

如果你修改了受本许可约束的程序并通过网络向用户提供交互服务，请按[第 13 条](LICENSE)在显著位置向这些用户提供免费获取该版本对应源码的方式。
