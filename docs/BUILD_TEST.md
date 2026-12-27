# 构建、测试与安全恢复交接

本页面向下一位维护者。入口和参数以仓库当前源码为依据；命令中的待确认发布值不是可直接沿用的发行配置。只做注释、文档或本地 UI 验证时，不生成、安装、发布 APK，不启动生产服务，也不调用真实账号、聊天服务器或付费 AI。

## Wired 的独立测试

从仓库根目录运行 `pwsh -File wired/check.ps1` 检查本机有缓存的 JIMI 转场示例。首次解析依赖可加 `-Online`，完整引擎检查另加 `-Full`。Ultra 的几何测试图须先在本机生成。详见[分项目检查](../wired/README.md)和 [Ultra 构建边界](../wired/ultra/README.md)。

普通 Android 客户端的 `app.zip` 在 [pyproject.toml](../pyproject.toml) 和 [build_apk.py](../build_apk.py) 中都排除了 `wired/`。保持该目录独立，防止把桌面实验、测试工具和本机试用资源带入常规发行包。

## 1. 开始工作与解释器

普通 APK 与完整宿主共用 `build_apk.verify_apk`，从编译后的 manifest 校验应用 ID 为 `com.flet.jimi`。应用内交给系统安装前，原生更新桥还会核对包名和签名兼容性。发布时沿用原签名身份，以便 Android 将新版本覆盖到原应用并保留登录期和加密群密钥。

先读根目录 `AGENTS.md`，运行 `git status --short`，保留已有修改。工作使用 `codex/` 任务分支；重大重构前先完成语法/隔离测试并提交恢复点。不要把其他人的未提交改动混入自己的提交。不要添加 remote 或推送本仓库，除非用户要求。

在 PowerShell 中从仓库根目录执行：

```powershell
Set-Location -LiteralPath 'D:\ai code'
git status --short
$Py = (Get-Command python).Source
& $Py -c "import sys; from importlib.metadata import version; print(sys.executable); print(sys.version); print('flet=', version('flet')); print('flet-cli=', version('flet-cli'))"
```

根 `pyproject.toml` 要求 Python >= 3.12，固定 Flet **0.86.5**。交接时现场检查：系统 Python 3.12.10 中 `flet` 和 `flet-cli` 都是 0.86.5；仓库 `.venv` 没有 `flet`，不要因为目录存在就自动选它。该机器状态以后可能变化，应以以上查询为准。两份构建脚本通过 `sys.executable -m flet.cli` 启动打包，选择哪个 Python 就使用哪个环境中的 CLI。

Python 测试优先使用仓库内最新扩展源码，避免已安装 wheel 的旧副本掩盖改动：

```powershell
$Repo = (Get-Location).Path
$PreviousPythonPath = $env:PYTHONPATH
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'
$env:PYTHONPATH = (@(
    $Repo
    (Join-Path $Repo 'tests')
    (Join-Path $Repo 'extensions\jimi-liquid-glass\src')
    (Join-Path $Repo 'extensions\jimi-update-native\src')
    (Join-Path $Repo 'extensions\jimi-device-key\src')
    $PreviousPythonPath
) | Where-Object { $_ }) -join [IO.Path]::PathSeparator
New-Item -ItemType Directory -Force -Path 'D:\JIMI测试输出' | Out-Null
New-Item -ItemType Directory -Force -Path 'D:\JIMI备份' | Out-Null
```

`tests` 本身也必须在导入路径中：多个模块直接 `import test_ui_versions` / `test_liquid_contacts` 共用假页面和控件夹具。部分测试明确使用 `D:/JIMI测试输出`，少数使用 `D:/JIMI备份` 下的临时目录；不要改为 C: 保存项目备份。测试结束可用 `$env:PYTHONPATH = $PreviousPythonPath` 恢复本终端原值。

## 2. 不构建的检查

```powershell
& $Py build_apk.py --help
& $Py build_apk.py --check-only
& $Py build_remote_control.py --help
```

`build_apk.py --check-only` 检查 TOML、必需文件、资源目录、ABI 和离线语音模型，在创建 Flet 子进程之前返回。它不校验已有 APK、不验证 Android SDK，也不生成产物。

Android 推荐模型的权重、分词器和授权说明位于 `assets/models/interest-model2vec/`。普通客户端和带 Animeko 的完整客户端共用 APK 校验器，校验器从成品的 `assets/app.zip` 读取权重和分词器并核对固定版本的 SHA-256。新安装可直接离线使用，回归测试见 `tests/test_bundled_recommendation_model.py`。

端侧画像的离线回归见 `tests/test_local_portrait.py`、`tests/test_personalization.py` 和 `tests/test_search_suggestions.py`。用相同的应用安装列表、不同的前台使用时段验证真实模型的介绍及排序，再检查撤权、切换账号和另一台设备清空画像时的在途回调。Android 原生测试 `AppUsagePreferencesTest` 用合成前台事件验证跨午夜、时区、锁屏和授权边界。厂商系统实际保留的事件时长与系统授权页行为需要在对应手机验证。

画像可见性测试分别覆盖两个用户端模式和管理端。在 `tests/test_search_suggestions.py` 中确认授权设置可用且不显示画像。在 `tests/test_profile_server.py` 和 `tests/test_remote_controls_ui.py` 中验证普通账号同步响应不含管理介绍，授权管理员看到的是所选账号的已同步结论。

离线语音模型（`model.int8.onnx` 约 25 MB 与 `tokens.txt`）**不在 Git 里**，只在打包机本地：必须按 [CHAT_VOICE.md](../CHAT_VOICE.md) 复制到 `extensions/jimi-update-native/src/flutter/jimi_update_native/assets/voice_models/`。缺失时检查与打包都会报错停下，只有加 `--allow-missing-voice-model` 才继续（那种包首次用语音会在线下载）。`--check-only` 通过时会打印 `Bundled offline voice model: …`，据此确认模型真的会被打包。

模型下载目录 `sherpa-onnx-*` 只是 assets 的来源，**必须排除**在 `app.zip` 之外：`build_apk.py` 的 `EXCLUDE_PATTERNS`、`pyproject.toml` 的 `app.exclude` 与 `cleanup.app_files` 三处都已登记。漏掉时 Flet 会把整个下载目录（含内层重复副本，约 50 MB 未压缩）打进 `app.zip`，成品 APK 会从约 110 MB 涨到 160 MB 以上。模型本体在 APK 里以 deflate 存放，实际占用约 20 MB。

管理端没有 `--check-only`。`--prepare-only` 会将白名单文件写入 `build/remote-control-source`，因此不是纯只读检查：它校验公钥、准备独立 `pyproject.toml`，不调用 Flet、不产生 APK。已有目录包含未知文件时会拒绝继续；白名单内的暂存副本会被覆盖。不要为绕过检查直接清空目录，先查明文件来源。

```powershell
# 仅在需要验证暂存步骤时运行；会写 build/remote-control-source。
& $Py build_remote_control.py --prepare-only
```

隔离测试 `tests/test_remote_control_client.py::RemoteAndroidPackagingTests` 使用临时夹具和假的 `subprocess.run`，可以检查管理端打包参数而不准备真实构建目录。

## 3. 聊天手机端 APK：仅在用户明确要求构建时

| 配置来源 | 当前职责 |
| --- | --- |
| `jimitalk_phone.py::APP_VERSION` | 程序内展示/请求携带的版本，交接时为 `2.0.0` |
| `pyproject.toml::project.version` | 项目元数据，交接时为 `2.0.0` |
| `build_apk.py::main` 的 `--version` / `--build-number` | 本次 APK 的版本参数，必须显式提供，不自动读取或修改上述两个值 |
| `pyproject.toml::tool.flet.android.target_arch` | 默认 `arm64-v8a`；`--arch` 可明确选择，`--universal` 包含三种 ABI |
| `pyproject.toml::tool.flet.dev_packages` | 从 `extensions/jimi-liquid-glass`、`extensions/jimi-update-native` 安装本地扩展 |
| `pyproject.toml::tool.flet.template` | 使用仓库内 `build_templates/flet-0.86.5/template` 外壳，不修改全局 SDK |

源码版本、Android 安装版本、服务端更新弹窗展示版本是不同字段。发布前按本次需求核对，不能通过只改命令行版本来假定 `APP_VERSION` 同步改变。顶部帮助仍有旧 `0.5.7` / `23` 示例，历史保存命令也有 `0.4.4` / `12`；它们都不是下一次发行值。`build/` 内已有 `local.properties` 或旧 APK 的版本号也只是缓存证据。

```powershell
# 必须先用本次已确认的值替换占位符；本段会实际构建 APK。
$ReleaseVersion = '<本次确认的版本，例如 x.y.z>'
$BuildNumber = '<本次确认的正整数>'
& $Py build_apk.py --version $ReleaseVersion --build-number $BuildNumber --proxy-port 7897
```

`build_apk.py::build_command` 保留 `-v --no-rich-output --skip-flutter-doctor`，以 `jimitalk_phone.py` 为入口、`jimi` 为项目、`com.flet` 为组织、`JIMI` 为产品及产物名。`main` 为子进程设置 UTF-8、`HTTP_PROXY`/`HTTPS_PROXY` 和 Gradle 的 HTTP/HTTPS 代理，默认都指向 `127.0.0.1:7897`。这是构建下载代理，不是业务服务器地址。

没有本地代理（未开 VPN）时：加 `--no-proxy`，脚本会清掉继承来的代理变量并设 `NO_PROXY=*`，避免 pip/Gradle 一直等待没人监听的 7897。此时如果 PyPI 直连不可用，再加 `--pip-index-url https://pypi.tuna.tsinghua.edu.cn/simple`（或 aliyun 镜像），镜像地址只写入构建子进程的环境变量，不改全局 pip 配置。Gradle 依赖在缓存齐全时可离线解析：先用 `--offline` 跑一次 `:jimi_update_native:compileReleaseJavaWithJavac` 即可确认。

`serious_python_android` 每次构建都会向 GitHub Releases 发带 ETag 的 GET（Python 发行包和 `libdart_bridge`），即使文件已在 `~/.flet/cache` 里；没有代理时这些任务会超时。加 `--offline-native` 可跳过它们：脚本会按 `build/flutter/pubspec.lock` 的插件版本读取 `python_versions.properties`，核对缓存文件是否存在，缺任何一项直接报错；随后幂等写入用户级 `~/.gradle/init.d/jimi-offline-native.gradle`（只在 `JIMI_OFFLINE_NATIVE=1` 时禁用那两个下载任务），并给子进程设置该环境变量。要用它，必须先有一次联网（或开代理）成功构建生成缓存；删除该 init 脚本或取消环境变量即可恢复默认行为。

默认输出为 `build/apk/JIMI.apk`。只有 Flet 返回成功，脚本才调用 `verify_apk`：检查 `assets/app.zip` 的必需文件/禁止文件/大小、编译后的 `NativeBrowserActivity` 声明、各 ABI 的 `libflutter.so`，最后调用 `jimi_update_protocol.apk_inventory` 做更新清单验证。通过检查不会自动安装或发布。

排除规则有两层，维护新文件时都要考虑：

1. `packaging_exclusions` 合并 `tool.flet.app.exclude` 和脚本规则，把根目录通配符展开成精确路径。Flet 的 CLI `--exclude` 会覆盖 TOML 列表，不能手写一份短列表而漏掉其他边界。
2. `tool.flet.cleanup.app_files` 在临时应用副本再次过滤。原始 `extensions/` 不进 `app.zip`，本地依赖会从原目录另行安装；不能因此删除扩展源目录。

`*.md` 的根目录扫描不能替代对 `docs/` 整个目录的显式排除。交接文档目录需同时放入 `app.exclude` 和 `cleanup.app_files`，防止文档进入手机包。`assets/`、公开的 `jimi_update_trust.json` 及 `REQUIRED_APP_FILES` 不能被排除。

## 4. 独立 Android 管理端

入口 `jimi_remote_control.py` 与聊天手机端不同。`build_remote_control.py` 的 `prepare_project` 按 `CONTROLLER_FILES` 复制控制器、传输层、服务器连接工具、更新协议、公开信任文件和兴趣目录 `jimi_interest_catalog.py`，再生成配置。新增直接导入时检查该清单，根目录能导入的模块未必存在于独立远控包。依赖为 Flet 0.86.5 与 `jimi-device-key==0.1.0`。本地设备密钥扩展的绝对路径写入暂存 TOML，单独搬走暂存目录不能保证可构建。

```powershell
# 仅在用户明确要求构建独立管理端时；必须填本次管理端自己的发行值。
$RemoteVersion = '<本次确认的 x.y.z>'
$RemoteBuildNumber = '<本次确认的正整数>'
& $Py build_remote_control.py --version $RemoteVersion --build-number $RemoteBuildNumber --proxy-port 7897
```

管理端版本正则只接受 `x.y.z`，与聊天脚本允许预发布后缀的规则不同。`CONFIG` 中 `0.1.0` 只是生成项目的默认元数据，不能由此猜本次版本号或构建号。管理端固定 `com.jimi.remotecontrol` 包名、ARM64，产物目录为 `build/remote-control-apk`，artifact 为 `JIMI-Remote-Control`。

管理端的 JNI 覆盖为 `1.1.0`；聊天项目保持 `jni = 1.0.0`。这是两个独立项目的兼容性选择，不要为了统一写法互相复制。两个脚本都保留端口 7897 和三个既有 Flet 输出/doctor 参数，但管理端直接返回 Flet 退出码，没有调用聊天端的 `verify_apk`；聊天端必需文件清单不适用它。

## 5. Python 隔离测试与语法检查

手机端侧推荐共用仓库根目录下的 `jimi_reco/`，运行时适配器是 `jimi_reco_mobile.py`。独立试用目录中的样例、网页和测试不打入 APK。首次引入该子包要构建完整的集成 APK，旧客户端单靠根目录 Python 热更新拿不到子包。沿用下方 Python 环境，在仓库根目录做专项验证。

```powershell
# 检查演示用例和手机端导入的都是仓库根目录的正式推荐引擎。
python -B -c "import pathlib, unittest, jimi_reco as r, sys; assert pathlib.Path(r.__file__).resolve().parent == pathlib.Path('jimi_reco').resolve(); suite = unittest.defaultTestLoader.discover('previews/jimi_recommender'); sys.exit(not unittest.TextTestRunner(verbosity=0).run(suite).wasSuccessful())"
python -B -m unittest discover -s tests -p "test_*reco*.py" -q
```

构建后核对 `assets/app.zip` 中的适配器、`jimi_reco/` 全部模块以及 `assets/models/interest-model2vec` 资源。真机上分别验证列表和使用情况授权、系统撤权后返回、跨账号切换、清空后重新联网、横滑期间点击推荐以及离线首页翻页。

语法检查不应启动应用。下面使用 `ast.parse`，不导入业务模块，也不生成 `.pyc`；按本次修改扩大文件列表：

```powershell
& $Py -c "import ast; from pathlib import Path; names=('build_apk.py','build_remote_control.py','jimitalk_phone.py'); [ast.parse(Path(p).read_text(encoding='utf-8-sig'), filename=p) for p in names]; print('syntax OK')"
```

先运行与变更相关的测试，再在需要覆盖跨模块影响时跑全量。以下命令假定已完成第 1 节的解释器和 `PYTHONPATH` 设置：

```powershell
& $Py -W error::RuntimeWarning -m unittest discover -s tests -p 'test_apk_packaging.py' -q
& $Py -W error::RuntimeWarning -m unittest discover -s tests -p 'test_remote_control_client.py' -q
& $Py -W error::RuntimeWarning -m unittest discover -s tests -p 'test_ui_versions.py' -q
```

| 变更范围 | 优先检查的已有用例 |
| --- | --- |
| 主题、页面、持久化 | `test_ui_versions.py`、`test_millennium_ui.py`、`test_ui_components.py`、`test_theme_edge_cleanup.py` |
| Compose 配置与能力降级 | `test_compose_build_config.py`、`test_compose_primary.py`、`test_liquid_capability_recovery.py` |
| 输入栏、语音、媒体 | `test_chat_composer_bridge.py`、`test_chat_media.py`、`extensions/jimi-update-native/test/test_service.py` |
| 手机包筛选与公钥 | `test_apk_packaging.py`、`test_ai_config_packaging.py`、`test_launcher_template.py` |
| 独立管理端和配对 | `test_remote_control_client.py`、`test_remote_controls_ui.py`、`test_remote_accounts.py`、`test_remote_pairing.py`、`test_remote_transport.py` |
| 更新兼容与完整性 | `test_update_protocol.py`、`test_update_current_proof.py`、`test_update_client_security.py`、`test_update_boot.py` |
| 服务端生命周期/子系统 | `test_server_runtime.py`，以及本次涉及的 `test_*_server.py` / `test_*_server` 对应模块 |

```powershell
# 根 tests 的完整 Python 回归；不包含下方扩展目录或 JS/Flutter/Android 测试。
& $Py -W error::RuntimeWarning -m unittest discover -s tests -p 'test_*.py' -q
# 原生服务 Python 包装层，以模拟 _invoke_method 检查协议。
& $Py -W error::RuntimeWarning -m unittest discover -s extensions/jimi-update-native/test -p 'test_*.py' -q
# 功能 SDK 的 JavaScript 测试，若本次涉及功能桥接。
node tests/function_sdk_js_test.cjs
```

这些 Python 回归使用假页面、模拟请求或临时数据库；部分网络协议测试使用 `127.0.0.1` 的本机 HTTP/TLS 服务，并非完全没有 socket。新增测试应沿用这些夹具；不要将它们替换成真实账号和线上地址。测试导入服务端模块不等于允许运行 `123.py` 主入口。

只改 `#` 注释时，可比较修改前后的 `ast.dump(ast.parse(...), include_attributes=False)`，确认语义树不变；字符串/docstring 修改会改变 AST，不能冒充严格注释改动。测试失败先核对 Python/Flet、源码导入路径和已有脏改动，再区分真实回归与过时预期，不通过删断言解决问题。

## 6. Flutter 与 Android 原生验证：不生成 APK

Python 测试不能证明 Dart/Kotlin/Java 已编译，也不能证明真机帧率、权限流程或系统后台行为。原生任务需要已有的实际 Flutter 宿主 `build/flutter`、其依赖缓存、Android SDK 和 JDK 17。宿主不存在时不要为“测一下”擅自运行 `flet build apk`；先记录缺少环境，仍可完成 Python/静态验证。

**Gradle 必须指向仓库源码。** 常规 Flet 构建把 wheel 内插件复制到 `build/flutter-packages`，直接在旧宿主跑测试可能测试旧副本。`tests/gradle/verify_compose.init.gradle` 在 settings 阶段将 `:jimi_liquid_glass` 和存在时的 `:jimi_update_native` 重定向到仓库 `extensions/.../android`，不修改生成工程，也不修改 Flutter SDK。

```powershell
$env:SERIOUS_PYTHON_SITE_PACKAGES = Join-Path $Repo 'build\site-packages'
$env:SERIOUS_PYTHON_APP = Join-Path $Repo 'build\python-app'
$env:HTTP_PROXY = 'http://127.0.0.1:7897'
$env:HTTPS_PROXY = 'http://127.0.0.1:7897'
$env:GRADLE_OPTS = '-Dhttp.proxyHost=127.0.0.1 -Dhttp.proxyPort=7897 -Dhttps.proxyHost=127.0.0.1 -Dhttps.proxyPort=7897'
$GradleInit = Join-Path $Repo 'tests\gradle\verify_compose.init.gradle'
Push-Location -LiteralPath (Join-Path $Repo 'build\flutter\android')
try {
    & '.\gradlew.bat' -I $GradleInit `
        ':jimi_liquid_glass:verifyJimiComposeConfiguration' `
        ':jimi_liquid_glass:compileReleaseKotlinAndroid' `
        ':jimi_liquid_glass:compileReleaseJavaWithJavac' `
        ':jimi_liquid_glass:testReleaseUnitTest' `
        ':jimi_update_native:testReleaseUnitTest' `
        --console=plain
    if ($LASTEXITCODE -ne 0) { throw '原生编译/单元测试未通过，请保留错误输出定位。' }
} finally {
    Pop-Location
}
```

这里没有 `assemble`、`bundle`、`install` 或 `adb`；任务编译插件并运行本机 JUnit/Robolectric，不生成或安装手机 APK。首次执行可能下载工具链/测试依赖；本机回环网络夹具仍是允许的隔离测试。环境变量指向现有缓存目录，不是新建一套空目录就能替代依赖。

Compose 的 Gradle 入口 `android/build.gradle` 转交 `compose-android.gradle`，避免 Flutter 自动注入 Kotlin Android 插件与 KMP 冲突。遇到重复 `generatePgpKeys`、缺少 `compileSdk` 等错误，先查这条边界。清单/资源通过 `sourceSets` 显式接入，只有 Kotlin 编译成功不足以证明原生 Activity 已进入成品清单。

Flutter 控件/着色器测试需要依赖该插件的宿主，因为素材按 `packages/jimi_liquid_glass/` 名称加载。已有依赖完整时可从宿主运行：

```powershell
$GlassTest = Join-Path $Repo 'extensions\jimi-liquid-glass\src\flutter\jimi_liquid_glass\test\liquid_capability_test.dart'
Push-Location -LiteralPath (Join-Path $Repo 'build\flutter')
try {
    flutter test --enable-impeller --no-pub $GlassTest
} finally {
    Pop-Location
}
```

`--no-pub` 不会更新已解析依赖。运行前检查宿主 `.dart_tool/package_config.json` 中插件的 `rootUri`：当前生成宿主可能仍指 `build/flutter-packages`，那只验证打包副本。对最新 Dart 改动，应使用已解析到当前源码的专用依赖宿主，再跑相同命令；不要把旧副本的通过结果当成新源码验证。Gradle init 的源码重定向只影响 Android 项目，不会改 Flutter 的 package_config。更完整渲染用例及测试前提见 `extensions/jimi-liquid-glass/README.md`。

### Oxygen 音乐的隔离检查

洛雪兼容层必须随安卓扩展打包 `android/src/main/assets/jimi_music/lx_host.js` 和同目录的 `lx_builtin.js`（含上游 MIT 声明）。在仓库根目录运行 `node --test tests/music_lx_host.test.cjs tests/music_provider_host.test.cjs tests/musicfree_lyrics.test.cjs`。Android 测试过滤 `--tests '*Music*Test*'` 会同时覆盖 `LxMusicPlaylistTest`、`LxMusicSourceTest` 和 `MusicMultipleTest`。Flutter 音乐测试额外包含 `test/music_query_test.dart`。验证歌单压缩完整性、授权隔离、手动重搜、来源拒绝、错误重试、首播确认和重复切歌时过期响应失效。真机另测文件选择器双选及分步导入、重启后保留授权、脚本服务隔离、切歌、退后台和已安装安卓 LX 的点播。仅使用测试录音和获准接入的个人库，不把目录条目、Intent 投递或模拟回调计为完整播放。

安卓音乐资源新增 3 份带同名歌词的 CC0 历史录音。核对 `open-vocals.json` 中的 `archive-7`、`archive-36` 和 `archive-42`，MP3 与 LRC 都需要随包交付。原生 `OpenMusicTest` 在无网络的数据源上逐首检查全部 6 份内置音频的长度、SHA-256 与定位。不得将其他测试曲、外部插件、账户数据或调试脚本混入安装包。

原生测试筛选 `--tests '*Music*Test*'` 包含 `MusicFolderTest`、`OpenMusicTest` 和 `LifeMusicTest`。用合成目录测试父级授权、跨账号释放和重复文件名。用隔离 WebView 检查站内播放器的初始地址、拒绝跨站和销毁。另在手机上测试打开文档树、撤销访问、站内实际播放和系统点播接收端。只有完整读取、正常解码和实际音频输出才能证明相应播放环节成功。

- Python 从 `test_weather_life`、`test_oxygen_shell`、`test_feature_flags_mobile`、`test_feature_flags_server`、`test_remote_actions` 和 `test_remote_controls_ui` 开始，复核天气、结果列表、父级开关和远控提交。
- Flutter 音乐控件用例要能从当前目录读取 `android/src/main/assets/jimi_music/open-vocals.json`。在 `extensions/jimi-liquid-glass/src/flutter/jimi_liquid_glass` 解析依赖后运行 `flutter test --enable-impeller --no-pub test/music_player_test.dart test/music_query_test.dart test/music_catalog_test.dart test/music_session_test.dart test/music_timing_test.dart test/music_lyrics_scroll_test.dart test/music_discovery_test.dart test/music_shortcuts_test.dart test/floating_ball_test.dart`。导航与悬浮球也可以在上面的依赖宿主用绝对路径单独复查。
- 此 Windows 环境的 `oxygen_dock_test.dart` 在首项几何测试之后可能卡住。可在同一依赖宿主分两次传入 `--name '^dock layers reuse geometry'` 和 `--name '^(?!dock layers reuse geometry)'`，分别运行该文件的 1 项和 7 项测试。两组都要通过。
- Gradle 用同一个 `verify_compose.init.gradle`，可指定 `:jimi_liquid_glass:testReleaseUnitTest --tests '*Music*'`。安卓测试用合成数据核对书签、隔离授权、歌词配对、来源解析、播放队列和异常响应。另用实际内置的 3 首 CC0 音频检查完整读取、定位和 SHA-256。首次需要从 Maven Central 解析 QuickJS wrapper 3.2.3 与 OkHttp 4.12.0。
- `tools/animeko_full/prepare.py::validate_music_assets` 在导出的 AAR 和最终 APK 中逐字节核对音乐资源，覆盖适配器、清单、内置录音与时间轴。`validate_music_service` 核对前台服务类型、同进程、非导出和随任务停止策略。完整宿主在成品验证阶段复查编译后的权限和组件。更新这些内容后需要重新准备原生宿主和 Flutter 扩展，不能沿用旧版的 `--resume`。
- Flutter 测试可设置环境变量 `JIMI_OPEN_MUSIC` 为上述目录中 `open-lofi.json` 的绝对路径，用完整目录替代四首测试元数据。真机另测飞行模式首播、首次在线选曲、缓存复播、GitHub 网络不通时改选离线曲、DURU 搜索与拖动、已授权来源替换、多选歌曲和同名 LRC。全程使用公开 CC0 文件或自有音频。
- 在仓库根目录用 `node --test tests/musicfree_lyrics.test.cjs tests/music_provider_host.test.cjs` 测试歌词插件与 JS 接口，网络使用替身。JVM 无法执行安卓 ARM64 JNI 库，Node 和 Robolectric 通过不代表已实测手机上的进程隔离、脚本执行与网络解码。
- 真机再验文件提供方选曲、蓝牙与耳机断开、MusicFree 连接及音频焦点、重开后书签、歌词快进和服务端关闭开关。新增原生能力须完整更新手机程序，单替换 Python 文件无法启用。 另测卡片展开与回收、全屏播放途中悬浮球跳转、锁屏、Home、耳机和通知媒体键。确认暂停、划掉任务及退出账号清理播放服务，拒绝设备权限时不阻塞本机公开录音。

#### 多音源与连续播放回归

- 安卓的 `MusicMultipleTest` 与 `MusicDeliveryTest` 跟随 `--tests '*Music*'`。覆盖旧书签恢复、来源增删、账号隔离、来源失败后的结果处理、试播拒收、录音版本、断流续读、跨域询问、暂停、切歌、连续播放时的队列替换。HTTP 用进程内响应替身。Flutter 的 `music_player_test.dart` 同时测试搜索增量合并、首选顺序、来源授权和失效弹窗。Node 继续运行两份 MusicFree 用例。
- 可选的 `JIMI_CATALOGUE_FIXTURE` 指向脱敏后的 Audius JSON。顶层为查询名到 `{data, expected}` 的映射，用 `week` 表示周榜，`expected` 为应用访问条件和节目类型过滤后的候选数。地址全部替换为 `.invalid` 测试域名，不保存签名、令牌或音频。缺省不访问外部目录。仅在固定复测样本包含周榜和已知无精确命中的「晴天 周杰伦」记录时运行对应的截图回放。可选的 `JIMI_CATALOGUE_RESULTS` 指向同一个本机测试 JSON 文件，先由 Android 测试导出无 URL 的展示字段，再供 Flutter 回放。
- 真机用自己的两份授权音源检查同一首歌的切换和完整出声。需要观察移动网络、系统省电、蓝牙和真实媒体服务器的跳转及 Range 支持。切歌后旧授权不能恢复播放，关闭普通搜索授权不能影响本机音乐。只替换 Python 文件无法启用新增的原生桥接。

#### 曲库匹配和个人曲库复测

运行 Flutter 的 `test/music_catalog_test.dart`，同时覆盖 `music_session_test.dart`、`music_player_test.dart` 与 `music_timing_test.dart`。默认不访问外部曲库。可选环境变量 `JIMI_MUSIC_AUDIT` 指向本机 48 首基准的离线元数据目录，包含 `refs.json` 和 `lrclib-summary.jsonl`。只回放 v2 曲目摘要，使用合成时间轴验证匹配，另查没有音频时界面不展示资料卡。不能将检索命中、同步歌词标志或试听记录计为整曲播放成功。键盘测试同时覆盖 Flet 宿主、横屏、小屏和输入法组合状态。

`MusicLibraryServerTest` 使用进程内拦截器返回合成数据，验证只读查询、封面地址、API Key 作用域、加密恢复、错误拒绝、完整读取一秒静音 WAV、Range 定位与歌词时间轴。真机复核要使用有权访问的个人曲库，检查系统密钥、重启恢复、切账号、拖动定位、耳机播放、撤销密钥和移除来源后的表现。不要把个人曲库链接、访问凭证、音乐文件或真实歌词提交进测试目录。

### JIMI 同包集成 Animeko 的安卓构建

完整宿主使用 AGP 9.1.1。音乐插件的 QuickJS Android 3.2.3 附带全局保留原生方法的规则，会连带保留 JNA 的桌面窗口适配器，导致 R8 报缺少 `java.awt.Component`。`tools/animeko_full/prepare.py` 仅对该 AAR 使用 [AGP 的依赖规则筛选](https://developer.android.com/blog/posts/configure-and-troubleshoot-r8-keep-rules)，并在生成的 `jimi-proguard.pro` 保留 `com.whl.quickjs.**` 的 JNI 接口。升级 QuickJS 或 AGP 时应检查依赖自带的规则和最终 APK 里的隔离服务及 ARM64 库。宿主生成规则改变后需要新的 `--work` 目录。

Hydrogen 和 Oxygen 是同一个 JIMI 应用里的模式，共用一个安装包和应用 ID `com.flet.jimi`。包含 Oxygen 原版选源与 BT 的构建入口为 `tools/animeko_full/run.py`，将 JIMI 的 Flutter、Python 和本地插件接入 Animeko 安卓手机工程。中间文件默认位于 `build/animeko-full`，验证成功的最终安装包统一输出到原有的 `build/apk/JIMI.apk`，并更新旁边的 SHA-1 文件。集成版限 arm64、Android 8.1（API 27）及以上。APK 使用与已装 JIMI 相同的签名身份才能覆盖升级。

从项目根目录运行。先设置 `$Jdk17` 为构建原有 JIMI 的 JDK 路径，`$Jbr21` 为 JetBrains JDK 21 路径。当前项目的默认中间目录 `D:\ai code\build\animeko-full` 满足 Windows 上 aapt2 对纯 ASCII 路径的要求。首次运行会下载官方 v6.4.1，并核对提交 `0aec07af6b4e04ff2a500170ea93368a7ee7ac25`。已有干净的本地源码可用 `--upstream` 指定。Gradle 构建需要 Android SDK 37。

```powershell
python tools/animeko_full/run.py --version 3.0.0 --build-number 30000 --flutter-jdk $Jdk17 --animeko-jdk $Jbr21 --proxy-port 7897
```

每次准备构建时，Flet 将命令中的版本号和构建号交给 Flutter 的 `--config-only` 步骤，更新 Android 配置后再交给 Gradle 导出。若导出版本与请求版本不符且尚未生成宿主工程，直接重跑原命令即可，已有 Gradle 缓存可复用。

部分 Kotlin 库会在 APK 的 `META-INF/` 中生成带有组名和模块名的 `.kotlin_module` 元数据文件，例如 `META-INF/me.him188.ani:app-data.kotlin_module`。更新协议仅在读取外层 APK 和计算 APK 字节差分时接受这一特定格式，不将这些成员解包到 Windows 文件系统。应用快照、Python 运行库和差分补丁 ZIP 的路径规则继续拒绝冒号、目录上跳和其他危险路径。修改更新协议后，必须把新源码重新装入 APK，再校验最终成品。

2026-11-20 实际构建完成三端验证。JIMI 为 `3.0.0 / 30001`，包名 `com.flet.jimi`，最终 APK 为 129,979,085 字节。远控为 `0.1.3 / 7`，包名 `com.jimi.remotecontrol`，最终 APK 为 54,903,103 字节。两个 APK 均经 `apksigner verify` 验证，并与各自备份旧包比对证书，另核对版本、ARM64 和 SHA-1 文件。JIMI 成品中更新协议、天气与悬浮球源码已与工作区原文逐字比对。Windows 服务端 PyInstaller 返回成功，生成 46,872,849 字节的 x64 GUI EXE，静态归档检查包含修复后的更新协议及必需模块。此记录覆盖构建与产物检查，真机交互、联网和线上升级需另行验收。

本次完整构建日志在 `build/animeko-full/build-30001.log`，更新协议修复后的重新封装及最终校验在 `build/animeko-full/final-build-30001.log`。远控日志为 `build/remote-control-verification.log`，服务端日志为 `build/server-plus-verification.log`。本次使用的中间工程位于 `build/animeko-full/release-30001`，下载缓存仍复用 `build/animeko-full/gradle-cache`，同一源码重试可沿用该工作目录和发布参数并加 `--resume`。

默认任务编译代码、合并安卓清单、检查重复依赖与原生库。Windows 上 JBR、Gradle 分发包及缓存也应放在纯 ASCII 实体路径，指向中文目录的联接可能导致 Kotlin DSL 解析失败。准备阶段会核验 Flet 的 app.zip 以及原生插件来源。已准备好源码、仅重试 Gradle 时，加 `--resume` 并使用相同工作目录和版本参数。修改客户端源码后应重新准备。要正式生成安装包才加 `--apk`；签名沿用既有 JIMI 的 `FLET_ANDROID_SIGNING_*` 环境配置。发行前需核对上游 AGPL-3.0 许可及对应源码交付。

最终 APK 校验会读取编译后的清单，检查私有番剧 Activity 和 Compose Multiplatform 的 `AndroidContextProvider` 同属 `:jimi_animeko`。后者为该进程初始化字符串和图片读取环境。验收时先在仅装 JIMI 的手机上打开番剧库，再安装官方独立版，点同一张番剧卡对照启动路径。两次使用相同的订阅、条目、集数与线路，分别核查界面显示、选源、首播和返回。

集成版的语音输入和 Animeko 使用不同版本的 ONNX Runtime。准备脚本校验已锁定的 arm64 语音库后，将它和两个调用方的库名配对改为 `libjimi_sherpa.so`，让 Animeko 的 Java JNI 继续加载自己的 `libonnxruntime.so`。升级 Sherpa 后若摘要变化，需重新核对导入、导出及符号版本，并在同一台手机上测试语音识别和播放。直接用 Gradle 的 `pickFirst` 保留其中一个版本会丢失另一方所需的接口。

### JIMI Refresh Windows 客户端与 Animeko

Windows 客户端入口为 `jimitalk(refresh).py`，PyInstaller 配置为 `jimitalk(refresh).spec`。原有单文件产物名称仍为 `jimitalk(refresh).exe`。PyInstaller 使用自己的 PySide6 钩子收集 Qt WebEngine 和 WebChannel，并嵌入公开的 `jimi_update_trust.json` 供小功能验签。离线检查使用测试夹具，避免执行会启动后台任务的客户端主入口。

打包后执行 `Start-Process -FilePath $JimiExe -ArgumentList '--check-runtime' -WindowStyle Hidden -Wait -PassThru`，退出码应为 0。该模式验证成品中的 QtCore、Windows 平台插件、WebEngine 和 OpenSSL，并在登录和后台服务之前退出。QtCore 使用 Windows 提供的 ICU。打包时从 DLL 搜索路径排除 Codex 宿主的原生依赖，验包同时拒绝夹带的 `icuuc.dll`。

在单独的 64 位 Windows Python 3.12 或更新环境中安装 `requirements-desktop.txt`。以下命令检查依赖和信任文件，不启动界面或生成 EXE。

```powershell
python -m pip install -r requirements-desktop.txt
python tools/build_jimi_windows.py --check-only
```

若只需要重建主程序，可运行 `python -m PyInstaller 'jimitalk(refresh).spec'`，单文件产物位于 `dist/`。

包含 Oxygen 看番功能的 Windows 发布物需要先生成 Animeko 6.4.1 的伴随应用镜像。它使用带 `jmods/jcef.jmod` 的 Windows JetBrains Runtime SDK 21，以及 Animeko 所需的本机工具链。x64 构建需要 MSVC、CMake 和 vcpkg 依赖。Android 构建用的 JBR SDK 如果缺少 JCEF，不能用于该桌面任务。源码准备与 Windows 跳转桥见 [Animeko Windows 伴随程序](../tools/animeko_desktop/README.md)。

```powershell
$AnimekoUpstream = 'D:\path\to\animeko'
$AnimekoJbr = 'D:\path\to\jbrsdk_jcef-21'

python tools/animeko_desktop/prepare.py --upstream $AnimekoUpstream --work 'D:\jimi-animeko-win-src' --jdk $AnimekoJbr --output 'D:\jimi-animeko-win-image'
python tools/build_jimi_windows.py --upstream $AnimekoUpstream --animeko 'D:\jimi-animeko-win-image' --output 'D:\JIMI-Windows'
```

发布目录和 ZIP 各包含主 EXE、同级 `Animeko/` 与修改版 Animeko 的对应源代码压缩包。Animeko 的程序、运行时和许可文件必须一起解压到同一发布目录，用户双击 JIMI 的主 EXE 即可。打包脚本验证两个程序的架构一致、伴随镜像具备剧集跳转标记，并核对主 EXE 中的 Qt WebEngine 资源及信任文件。已有通过这些检查的最新单文件 EXE 时，可用 `--desktop-exe` 跳过 PyInstaller。伴随程序的更新随完整 Windows 发布 ZIP 交付，现有主 EXE 更新通道只替换主程序。

## 7. Windows 服务端产物与更新边界

正式的 `server plus.spec` 单文件 Windows 服务端自带 Word 排版组件。上传格式为 Word 97–2003 `.doc` 和 Word `.docx`。DOC 通过随包的 b2xtranslator 转换；所需 .NET Framework 4.x 由 Windows 提供。服务端随后使用 ReportLab 排版及 PDFium 生成协议预览。VPS 无需单独下载办公套件或字体。手机远控和电脑管理窗口复用同一导入流程，已发布的页面和用户同意记录沿用原有存储。

首次在打包电脑上构建时，在仓库根目录执行：

```powershell
$env:PYTHONUTF8 = '1'
$deps = Join-Path (Get-Location) 'build/server-package-deps'
python -m pip install -r requirements-server.txt --target $deps
$env:PYTHONPATH = "$(Get-Location);$deps"
python tools/policy_doc/prepare.py
python tools/policy_doc/prepare_fonts.py
python -m PyInstaller --noconfirm --workpath build/server-word-work --distpath build/server-word-release 'server plus.spec'
```

DOC 转换器源码、构建工具、Android 开源项目的 Droid Sans Fallback 字体和版权文件均按固定版本校验。已有构建缓存后，两个准备脚本都支持 `--offline`。打包配置只收集转换器及其两份许可/来源文件、字体及其许可、ReportLab 许可和实际运行依赖。正式构建强制要求 EXE **小于 100,000,000 字节**。确认 Word 测试、EXE 内文件和大小都通过后，将临时输出目录中的 `server plus.exe` 复制到交付目录；替换旧产物前先备份到 D 盘。

`requirements-server.txt` 是服务端依赖清单。视频预览与压缩使用 `imageio-ffmpeg`，请用打包时的 Python 安装该清单。三个服务端 spec 会收集该依赖自带的 FFmpeg 及归属说明，VPS 可以直接运行打好的 EXE。三个 spec 都以 `123.py` 为入口。

| spec | `EXE.name` | 显式 `collect_all` |
| --- | --- | --- |
| `serve plus.spec` | `serve plus` | `customtkinter`、`cryptography` |
| `serve  plus.spec`（两个空格） | `serve  plus` | `customtkinter`、`zhipuai` |
| `server plus.spec` | `server plus` | `customtkinter` |

这些配置不是可互换的别名。服务端部署/打包另行核对目标、依赖和外置配置；文档检查不应运行 EXE 或服务主入口。`collect_all` 不能用来把项目数据库、管理员凭据或签名私钥一起收集进产物。

普通 Python UI/业务模块与普通 `assets/` 可在底层兼容时进入已签名热快照，下次启动才生效。Dart、Kotlin/Java、Shader、依赖、权限、清单、更新核心、公钥等变更可能改变底层兼容指纹，需要 APK 路径（可以下载差分后还原 APK）；**“UI 改动”不等于“无需重新安装”**。判定实现从 `jimi_update_protocol.apk_inventory`、`jimi_update_client.py`、`jimi_update_boot.py` 读起，流程见根 `HYBRID_UPDATES.md`。

公开信任文件 `jimi_update_trust.json` 与服务端私钥的职责不同。保留既有签名身份，不重新生成密钥“修复”验证失败；私钥和管理 TLS 材料不进入 APK、EXE、Git、截图或测试日志。不要以源码/测试通过代替实际发布验证。

## 8. 备份、提交与恢复

项目备份只放 `D:\JIMI备份` 或用户批准的其他非 C: 目录。Git bundle 只包含已提交的 Git 对象，不保存未提交修改、未跟踪文件和忽略的数据；已有改动须另行识别并保全。以下只示范新建有时间戳的 bundle，不覆盖旧备份：

```powershell
$BackupRoot = 'D:\JIMI备份'
New-Item -ItemType Directory -Force -Path $BackupRoot | Out-Null
$Bundle = Join-Path $BackupRoot ('JIMI_恢复点_' + (Get-Date -Format 'yyyyMMdd_HHmmss_fff') + '.bundle')
git bundle create $Bundle --all
git bundle verify $Bundle
```

改版前源码标签为 `ui-before-redesign-20261001`。可用 `git show` 阅读，或在 `D:\JIMI备份` 下新建独立 worktree 查看；不要把当前有改动的工作树直接切回旧版。恢复应按文件/提交审阅，在任务分支上应用需要的修复。未经用户明确授权禁止 `git reset --hard`、`git clean` 或覆盖用户修改。

提交前执行 `git diff --check`、语法检查、相关隔离 UI 测试，并再次查看 `git status --short` 与暂存差异。数据库、账号数据、凭据、日志、构建输出、虚拟环境不得提交；`.gitignore` 只是辅助，仍要审阅实际暂存列表。报告测试名称、通过/失败和未验证的层级，不把“没运行”记为“通过”。

## Android 随包模型

### Android 小基米云端朗读

构建不再下载、校验或编译 Qwen3-TTS 离线权重及 JNI。普通和 Animeko 宿主构建都排除旧模型、专用库和服务端的 `speech_services_db.json`，即使开发机仍留有旧文件。语音转文字和 MiniMind 推荐继续随包提供。升级旧安装需要更新原生 APK，单独替换 Python 资源无法移除旧壳内的模型或清理它在应用私有目录解包的副本。

同时部署新版服务端及 HTTPS 代理规则，详见 [后台文档](SERVER_REMOTE.md#小基米回答朗读)。远控沿用动态 AI 管理表单。云端语音默认关闭，管理员设置密钥并启用后才会调用。执行 `test_assistant_speech_server`、`test_assistant_speech_playback`、`test_ai_model_preferences`、`test_ai_provider_server` 和 `test_remote_actions` 等离线测试可验证配置与播放流程。正式启用前还需在测试账号和获准的供应商环境验证 HTTPS、实际音色、首段延迟、切换与中途停播。

### MiniMind2 本地推荐

Android 扩展的 `android/src/main/assets/models/minimind2/` 随完整原生客户端分发 MiniMind2 Q4、来源说明和许可证。权重为 63,656,672 字节。构建完成后的 APK 检查会从 APK 外层的 `assets/models/minimind2/Q4-MiniMind2.gguf` 读取并核对 SHA-256。Python 热更新的单文件限制仍为 32 MiB。首次交付此功能需要包含新原生桥、模型与 llama 运行库的 APK 或相应的 APK 差分更新。Android Studio SDK 需提供 NDK 和 CMake 3.22.1。

用 `tests/test_local_questions.py` 检查普通聊天、应用权限和历史重置边界，另用 `tests/test_profile_server.py` 检查跨端去重和管理员查看。真机验收需在飞行模式下打开已有授权账号的小基米欢迎页，检查首次推理延迟、切页时的帧率和退出后内存。随后用同一款游戏、两种不同的本人表达验证推荐的方向。
