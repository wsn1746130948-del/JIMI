# JIMI 项目接手入口

仓库包含安卓聊天客户端、Windows 聊天客户端、Windows 服务端、安卓远程控制端，以及它们共享的协议和原生扩展。示例工作目录为 `D:\ai code`，可以换成自己的路径。

**已经知道要改什么？** 打开[按任务读源码](../docs/SOURCE_GUIDE.md)，从现象找到入口、实际执行代码和对应的回归测试。文档用函数名定位，旧发布记录里的版本号、分支名和服务器地址需要重新核对。

## 开发者和 AI 从这里开始

1. 阅读 [贡献指南](../CONTRIBUTING.md)，执行 `git status --short` 和 `git branch --show-current`。先辨认已有改动，不要覆盖其他任务的文件。
2. 阅读 [项目结构与修改地图](../docs/ARCHITECTURE.md)，确认这次改动属于哪个端、哪一层。
3. 手机业务或动效看 [手机端技术说明](../docs/MOBILE.md)；服务端、数据迁移、管理操作看 [服务端与远程控制说明](../docs/SERVER_REMOTE.md)。
4. 按 [构建、测试与交付](../docs/BUILD_TEST.md) 选择最小相关回归测试。先在临时数据和模拟网络上验证。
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

## 四个程序的入口

| 产品 | 编辑入口 | 主要实现 | 构建入口 |
| --- | --- | --- | --- |
| JIMI 手机客户端 | [jimitalk_phone.py](../jimitalk_phone.py) | Python/Flet 管理业务，Dart/Flutter 和 Android 负责原生界面 | 完整番剧集成用 [tools/animeko_full/run.py](../tools/animeko_full/run.py)，常规入口为 [build_apk.py](../build_apk.py) |
| JIMI Refresh Windows 客户端 | [jimitalk(refresh).py](../jimitalk%28refresh%29.py) | PySide6 侧栏、桌面会话和 `jimi_desktop_*.py` | [jimitalk(refresh).spec](../jimitalk%28refresh%29.spec) 与 [Windows 番剧组件](../tools/animeko_desktop/README.md) |
| Windows 服务端 | `123.py` | Flask API、CustomTkinter 管理窗口、多个独立服务模块 | `server plus.spec` 等既有 PyInstaller spec |
| JIMI 安卓远程控制 | `jimi_remote_control.py` | 独立 Flet 管理应用；专属管理员绑定和加密管理通道 | `build_remote_control.py` |

`jimi_remote_admin.py` 是**服务端管理接口**，不是手机控制端入口。`server plus` 是可执行文件名称之一，不要因找不到同名 `.py` 就创建替代入口。

## 详细资料

| 文档 | 用途 |
| --- | --- |
| [ARCHITECTURE](../docs/ARCHITECTURE.md) | 全模块职责、数据流、目录边界、按任务找文件 |
| [SOURCE_GUIDE](../docs/SOURCE_GUIDE.md) | 从具体需求追踪调用、修改位置、异常分支和测试。包括推荐词、朗读、液态玻璃、远控及发布 |
| [MOBILE](../docs/MOBILE.md) | 四种 UI、页面生命周期、原生桥接、聊天/AI/背景与动效 |
| [SERVER_REMOTE](../docs/SERVER_REMOTE.md) | 服务端状态、线程与数据、管理协议、配对和权限、迁移 |
| [BUILD_TEST](../docs/BUILD_TEST.md) | Python 环境、各端构建、离线回归、原生测试、恢复点 |
| [功能开发文档.txt](../功能开发文档.txt) | 给扩展功能作者的 ZIP 清单、SDK、权限、发布和示例规范 |
| [HYBRID_UPDATES](../HYBRID_UPDATES.md) | 签名、热更新、APK 差分和历史说明 |
| [LIQUID_GLASS](../LIQUID_GLASS.md)、[CHAT_VOICE](../CHAT_VOICE.md) | 液态玻璃来源与实现、输入栏和离线语音细节 |
| [REMOTE_CONTROL](../REMOTE_CONTROL.md) | 远程控制使用和绑定说明 |
| [UI版本说明](../UI版本说明.md) | 历史设计记录。使用前请核对当前分支 |

## 不要改错目录

- 修改根目录业务源码和 `extensions/` 下的原始扩展。`build/python-app`、`build/flutter-packages`、`build/remote-control-source` 都是构建副本。
- `jimitalk(refresh).py` 是 Windows 客户端的现行入口，`*.before-*.py` 才是旧副本。手机专属任务不改桌面入口。
- 本仓库面向 Android 和 Windows，不发布设计预览及私人图片。
- 根目录 `dist/`、APK、EXE、日志、数据库、私钥和虚拟环境不是待提交源码。
- 将项目备份保存在仓库外，避免将历史私密配置提交到共享分支。

修改前先读所在函数与相邻注释。改动跨进程字段、存储归属、启动方式或原生能力时，同步维护对应的交接文档与离线测试。
