# JIMI 手机端：局部更新 + APK 差分

本次只改代码，没有生成、安装或发布 APK，没有访问线上服务。

## 生效边界

已有用户必须先安装一次包含启动器、公钥和原生安装扩展的新版 APK。此后服务端仍然选择新版 APK 发布，不必手工制作补丁。

- 普通 Python 业务/UI 模块与普通 `assets/` 资源：启动后后台只下载内容发生变化的文件，校验并保存完整快照，提示“更新已准备好，下次打开生效”。下一次启动先验证快照，真实 UI 挂载成功才提示“更新已完成”。**不会在聊天过程中替换运行中的代码。**
- Flet/Flutter、依赖、权限、原生插件、更新核心或公钥改变：下载与当前安装包匹配的 APK 差分，还原为完整且逐字节一致的签名 APK，交给 Android 系统确认安装。差分不可用、过大或失败时自动下载完整 APK。
- 只改 Android `versionName/versionCode` 不会修改已经安装的系统包信息；如必须更新系统显示版本，选服务端“仅完整APK”。程序自身 `APP_VERSION` 必须在代码中修改，后台填写的版本只用于更新弹窗显示。

没有强制静默安装、root 或辅助功能。首次需要允许 JIMI“安装未知应用”。系统安装窗口不是浏览器。老服务端没有签名接口时仍走原下载渠道。

## 服务端迁移（另一台电脑）

复制更新后的 `123.py`、`jimi_update_server.py`、`jimi_update_protocol.py`、`jimi_update_trust.json`、`requirements-server.txt` 到服务端目录；不要覆盖原用户数据库。安装服务端依赖：

```powershell
python -m pip install -r requirements-server.txt
```

本机已经生成的固定签名私钥在 **`D:\JIMI更新签名\update-signing-private.pem`**。通过你自己的安全方式复制到服务端目录旁，命名 `update-signing-private.pem`（必须在 `updates` 下载目录之外）。或者只对启动服务端的当前终端设置：

```powershell
$env:JIMI_UPDATE_SIGNING_KEY = 'D:\你的私钥目录\update-signing-private.pem'
python '123.py'
```

**不要重新生成密钥、不要放入 APK、不要发给用户、不要提交 Git。** 手机固定公钥和服务端私钥必须匹配。服务端打包成 EXE 时也要将同一份公钥 JSON 和私钥作为私有旁置文件放在 EXE 旁，或用上述环境变量指向私钥。公钥可公开，私钥不可公开。轮换公钥需要完整 APK 更新。

服务端更新发布选择“手机端”与“自动（热更新 / 差分APK）”，选择新版 APK 后发布。分析/生成差分在后台线程，不阻塞控制台。仅填外部下载链接无法分析文件或保证局部更新，继续兼容旧完整下载方式。首次发布没有历史基准时为完整 APK；保存最多三个不同 APK 基准供后续差分。

## 打包注意（本次没有执行打包）

入口仍是 `jimitalk_phone.py`，原 `--module-name jimitalk_phone.py` 不需要换。`pyproject.toml` 已加入本地 `jimi-update-native` 扩展；**必须保留三个 `jimi_update_{boot,client,protocol}.py` 和 `jimi_update_trust.json`**。不需要给手机安装 `cryptography`，它只用于服务端签名。

`[tool.flet.compile] app = false` 已关闭应用源码的随机路径预编译，旧打包命令自动读取这一项。**不要额外传 `--compile-app` 覆盖它。** 手机运行时会正常编译源代码。Flet 的 Android Python 与服务端 Python 版本可以不同；这套默认源码方案不要求服务端解析跨版本字节码。保留对历史 `.pyc` 的验证与加载支持，但历史随机路径编译包可能只能走差分 APK。

现有主题背景已经读取快照的绝对资源路径；Geist 字体也已接入。以后添加普通图片/字体资源时，用 `jimi_update_boot.asset_path('相对assets目录的文件名')` 给 Flet 传绝对路径，不要依赖 Flutter 固定在原 APK 的相对资源根。

建议在原打包命令的 `--exclude` 列表继续排除 `.git`、`build`、测试、服务端源码、数据库、密钥和备份，避免把开发文件装进手机。不要排除本地扩展源码或公钥：

```text
".git" ".venv" ".idea" ".flet" "build" "dist" "__pycache__" "tests" "123.py" "serve plus.py" "jimi_update_server.py" "jimi_update_setup.py" "requirements-server.txt" "jimitalk(refresh)*" "*.md" "*.spec" "*before*" "*_db.json" "*.pem" "*.key" "*.jks" "*.keystore"
```

APK 必须保持相同包名与 Android 签名证书，`--build-number` 继续递增。更新私钥用于发布签名，与 Android APK 签名密钥是两回事，不要混淆。真正原生变更仍需要你打包新版 APK 并发布；本机制节省用户下载量，不免除构建步骤。

## 可靠性与验证

- 签名描述符 + 固定 RSA 公钥；每份下载验证大小和 SHA-256。禁止核心、公钥或可执行资源热替换，禁止路径穿越、重复/额外代码、压缩炸弹与旧发布回放。
- 私有目录中分阶段下载/断点续传、原子切换。取消或下载失败不改变活动代码；新快照在 UI 启动前失败，下次启动退回先前已验证快照或原 APK。启动后的业务 bug 仍需发布修复，不能承诺自动识别所有错误。
- “提交安装”不是“安装完成”。重新打开时以 Android 实际安装 APK 的 SHA 判断，不写假版本号；清除应用数据后仍能识别相同已安装 APK。
- 已安装 APK 内含超限的旧构建缓存或不支持的布局时，客户端仍按受限文件流计算安装包 SHA，继续查询签名发布并允许 APK 升级；该安装包的局部更新与已有热更新快照停用。下载签名、大小、路径和哈希校验不变。替换为可正常分析的安装包后恢复局部更新；客户端解析出错不再阻断整个更新检查。
- 只删除更新引擎自己的过期快照/完整下载缓存，不删除聊天记录、收藏、账号或背景。
- 服务端发布/撤回需要管理员现有本地控制台；接口只暴露已签名列出的文件，不暴露私钥。

离线测试使用 D 盘临时数据、合成 APK 和临时测试签名，不启动生产服务、不调用 AI：

```powershell
python -W error::RuntimeWarning -m unittest discover -s tests -p 'test_*.py' -q
```

原生扩展另有 Python、Flutter mock-channel 和 Java 文件安全测试。尚未对真机安装更新、不同手机的系统安装限制或线上网络做验收；这些需要你之后自行打包后测试。应用商店对远程代码加载可能有额外要求，上架前需单独确认，不能视作已获审核许可。
