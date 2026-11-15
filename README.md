# JIMI 项目接手入口

这里是 JIMI 的本地源码仓库，工作目录为 `D:\ai code`。包含安卓聊天客户端、Windows 服务端、安卓远程控制端，以及它们共享的协议和原生扩展。代码不是只运行一个 Python 文件就能覆盖所有功能。

本索引于 **2026-11-16** 按当前源码整理。文档用于定位，行为以源码、测试和用户最新要求为准；旧发布记录中的版本号、分支名、服务器地址不能直接当成当前配置。

## 下一个 AI 从这里开始

1. 阅读 [AGENTS.md](AGENTS.md)，执行 `git status --short` 和 `git branch --show-current`。先辨认已有改动，不要覆盖其他任务的文件。
2. 阅读 [项目结构与修改地图](docs/ARCHITECTURE.md)，确认这次改动属于哪个端、哪一层。
3. 手机业务或动效看 [手机端技术说明](docs/MOBILE.md)；服务端、数据迁移、管理操作看 [服务端与远程控制说明](docs/SERVER_REMOTE.md)。
4. 按 [构建、测试与交付](docs/BUILD_TEST.md) 选择最小相关回归测试。先在临时数据和模拟网络上验证。
5. 源码保存、测试通过、打包成功、手机安装、线上部署是五种不同状态，交付时分别说清楚。未经要求不要启动打包、安装 APK、调用真实账号或发布更新。

只读定位命令：

```powershell
Set-Location -LiteralPath 'D:\ai code'
git status --short
git branch --show-current
git log -5 --oneline
rg -n 'class MobileUI|class LocalStore|class ApiClient' jimitalk_phone.py
rg -n 'install_remote_admin|private_relay.install|class ' '123.py'
```

## 三个端的入口

| 产品 | 编辑入口 | 主要实现 | 构建入口 |
| --- | --- | --- | --- |
| JIMI 手机客户端 | `jimitalk_phone.py` | Python/Flet 控制器；Dart/Flutter 和 Android 原生界面 | `build_apk.py`、`pyproject.toml` |
| Windows 服务端 | `123.py` | Flask API、CustomTkinter 管理窗口、多个独立服务模块 | `server plus.spec` 等既有 PyInstaller spec |
| JIMI 安卓远程控制 | `jimi_remote_control.py` | 独立 Flet 管理应用；专属管理员绑定和加密管理通道 | `build_remote_control.py` |

`jimi_remote_admin.py` 是**服务端管理接口**，不是手机控制端入口。`server plus` 是可执行文件名称之一，不要因找不到同名 `.py` 就创建替代入口。

## 详细资料

| 文档 | 用途 |
| --- | --- |
| [ARCHITECTURE](docs/ARCHITECTURE.md) | 全模块职责、数据流、目录边界、按任务找文件 |
| [MOBILE](docs/MOBILE.md) | 四种 UI、页面生命周期、原生桥接、聊天/AI/背景与动效 |
| [SERVER_REMOTE](docs/SERVER_REMOTE.md) | 服务端状态、线程与数据、管理协议、配对和权限、迁移 |
| [BUILD_TEST](docs/BUILD_TEST.md) | Python 环境、三个端构建、离线回归、原生测试、恢复点 |
| [功能开发文档.txt](功能开发文档.txt) | 给扩展功能作者的 ZIP 清单、SDK、权限、发布和示例规范 |
| [HYBRID_UPDATES](HYBRID_UPDATES.md) | 签名、热更新、APK 差分；包含按日期追加的历史说明 |
| [LIQUID_GLASS](LIQUID_GLASS.md)、[CHAT_VOICE](CHAT_VOICE.md) | 液态玻璃来源与实现、输入栏/离线语音细节 |
| [REMOTE_CONTROL](REMOTE_CONTROL.md) | 面向操作者的远程控制使用与绑定说明 |
| [UI版本说明](UI版本说明.md)、[代码回滚说明](代码回滚说明.md) | 历史设计和恢复点；不能据其中“当前/最新”字样决定今天的分支 |

## 不要改错目录

- 修改根目录业务源码和 `extensions/` 下的原始扩展。`build/python-app`、`build/flutter-packages`、`build/remote-control-source` 都是构建副本。
- `jimitalk(refresh).py` 是历史桌面客户端，`*.before-*.py` 是旧副本。用户只要求手机版时不要修改它们。
- `previews/jimi-ios-ui/dist` 是**手写静态演示源码**，虽叫 `dist`，却不是正式 iOS 客户端；[预览说明](previews/jimi-ios-ui/NOTICE.md) 明确其模拟数据与能力边界。
- 根目录 `dist/`、APK、EXE、日志、数据库、私钥和虚拟环境不是待提交源码。
- Git 仓库和项目备份留在 D 盘。备份统一使用 `D:\JIMI备份`，禁止存到 C 盘。

本次整理只补文档、注释及文档打包排除项，不以“接手整理”为名重写业务、删依赖、迁移数据库或重生成密钥。
