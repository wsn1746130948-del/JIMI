# 准备独立开发环境 / Setup

建议先运行[首页的离线测试](../README.md)，然后再准备自有服务和资源。下文的部署步骤只适用于新的独立环境。不要用新密钥、空账号库或示例域名覆盖现有部署。

## 连接与账号

- [连接配置](../jimi_server_connection.py) 的两条线路使用文档保留地址。Python 的默认地址可由环境变量 `JIMITALK_SERVER_URL` 指定。完整接入时同时核对直连、中继、[后台收信](../extensions/jimi-update-native/src/flutter/jimi_update_native/android/src/main/java/com/jimi/updatenative/BackgroundMessageService.java) 以及 [HTTPS 部署示例](deploy/vps-direct/Caddyfile.secure-groups)。可在仓库内搜索 `192.0.2.10` 和 `relay.example.invalid` 找到对应占位符。请保留原生音乐请求层与脚本层的自有主机访问限制。
- [123.py](../123.py) 是可执行服务入口，导入时也会启动服务。首次使用全新数据目录，不附带默认登录账号。请自行注册测试账号，需要管理端时在本地管理窗口创建管理员并执行设备绑定。
- 在管理员界面配置自己的 AI 提供商。发布副本未内置可用令牌。客户端本地配置缓存使用本次安装的密钥。不要共享本地缓存、环境配置或生产数据。

## 初始化新部署的信任关系

只在新环境中执行一次。先确定私钥路径在仓库外且只有服务器运行账号和管理员可以访问。在仓库根目录使用已安装服务端依赖的 Python。

```powershell
$env:JIMI_UPDATE_SIGNING_KEY = 'D:\JIMI-secrets\update-signing-private.pem'
New-Item -ItemType Directory -Force -Path 'D:\JIMI-secrets' | Out-Null
python .\jimi_update_setup.py --private-key $env:JIMI_UPDATE_SIGNING_KEY --public-key .\jimi_update_trust.json
```

在服务进程中也要配置 `JIMI_UPDATE_SIGNING_KEY`。使用同一份公钥构建客户端和管理端，离线备份私钥。APK 签名另行管理。版本更新和服务迁移请保留原密钥，详见[更新说明](../HYBRID_UPDATES.md)。

## 构建前准备资源

下表中的扩展目录 `U` 指 [jimi_update_native](../extensions/jimi-update-native/src/flutter/jimi_update_native/)。模型版本、来源和校验值以对应说明为准。某些历史文档描述的是开发者本机完整资源，当前源码仓库没有这些二进制文件。

| 目标位置 | 需补充的内容 |
| --- | --- |
| `assets/app_icons/`、`assets/backgrounds/` | 自有的 `classic.png`、`cat.png` 和 `millennium-aero-ref-soft.png` |
| `assets/intro/` | 自有的 `jimi-welcome.mp4` 与配套的 `jimi-welcome-colors.json` |
| `U/android/src/main/res/drawable-nodpi/` | `jimi_cat_launcher_art.png` |
| [兴趣模型](../assets/models/interest-model2vec/NOTICE.txt) | `model.safetensors` 和 `tokenizer.json` |
| [本机生成模型](../extensions/jimi-update-native/src/flutter/jimi_update_native/android/src/main/assets/models/minimind2/NOTICE.txt) | `Q4-MiniMind2.gguf` |
| [离线语音](../extensions/jimi-update-native/src/flutter/jimi_update_native/assets/voice_models/README.txt) | `model.int8.onnx` 和 `tokens.txt` |
| [加密群本机核验](../extensions/jimi-update-native/src/flutter/jimi_update_native/android/src/main/assets/secure_group_models/NOTICE.txt) | YuNet、SFace INT8、MiniFASNetV2 和 NanoDet 对应的 ONNX 文件 |

如需完整番剧集成，请另行准备上游源码，核对[第三方许可](../THIRD_PARTY.md)。继续阅读[各端构建参数与测试](BUILD_TEST.md)。示例中的盘符、工具路径和版本号请按自己的机器调整。

## English

Run the [offline checks](../README.en.md) first. This snapshot uses placeholders for server addresses and contains no production accounts, trust keys or model weights. Replace both endpoints and check the Android background service and music host restrictions. Create one signing identity per new deployment, store the private key outside the repository, and use the matching public trust file for clients. Preserve the original identity when upgrading. Supply the resources listed above before packaging.
