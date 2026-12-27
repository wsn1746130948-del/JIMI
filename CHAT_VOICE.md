# 聊天语音与附件

此功能用于 JIMI 手机端的好友、群聊输入框。临时加密聊天保持自己的原生输入界面。

## 使用

- 首次点按或长按麦克风都只显示操作说明：“点按：语音输入，转成文字；长按：发送语音”。点击“我知道了”后关闭并记住确认状态；这次操作不会启动录音、识别、权限请求或模型下载，下次操作才进入正常语音流程。
- 点加号打开图片、文件、音频、视频菜单；加号逆时针旋转 45 度，收起时反向恢复。
- 空草稿时点麦克风开始本地语音转文字，再点结束；文字留在草稿中，用户点击发送才发出。
- 按住麦克风约 220 毫秒进入录音，松开发送；上滑到取消区域后松开取消，到转文字区域后松开只填入草稿。
- 录音最长 60 秒；文件、音频、视频单个不超过 32 MB。照片继续沿用原图选择与现有图片发送路径。

首次实际使用需允许麦克风。识别模型会在输入栏探测到原生能力后在后台静默准备一次：打包时若把模型放进 `extensions/jimi-update-native/src/flutter/jimi_update_native/assets/voice_models/` 就直接安装，否则静默下载一次并缓存。按下麦克风时不再弹“是否下载”的确认框；模型仍未就绪时界面显示“正在准备离线语音模型…”，准备完成后需要重新点按或按住，避免迟到的下载结果突然启动录音。识别在手机本地完成；只有明确发送的语音消息才上传聊天服务端。

## 模型文件不进仓库（打包机本地准备）

模型本体约 25 MB，按 `.gitignore` 排除在 Git 之外；仓库里只有该目录的 `README.txt`。**打包前必须把两个文件复制进去**，否则 `build_apk.py` 会直接报错停下（确实要出“首次在线下载模型”的包时才加 `--allow-missing-voice-model`）。

```powershell
Set-Location -LiteralPath 'D:\ai code'
$src = 'D:\ai code\sherpa-onnx-streaming-zipformer-small-ctc-zh-int8-2025-04-01'
$dst = 'extensions\jimi-update-native\src\flutter\jimi_update_native\assets\voice_models'
Copy-Item "$src\model.int8.onnx","$src\tokens.txt" $dst -Force
python -X utf8 build_apk.py --check-only
```

`--check-only` 会打印 `Bundled offline voice model: model.int8.onnx, tokens.txt`。文件缺失、字节数不符或 SHA-256 不符时，客户端忽略打包文件并回退在线下载，所以复制后建议核对：

| 文件 | 字节数 | SHA-256 |
| --- | --- | --- |
| `model.int8.onnx` | 26342340 | `68c9c943840f7d9cf3e8a4970ba50f404feb5277f611fa82b7e72267786fa84a` |
| `tokens.txt` | 13366 | `6fed8c6c248516f38e7faa19404b57413e8ce259f1cbc1fa4aebc86eac32fdfd` |

`extensions/jimi-update-native/pyproject.toml` 必须保留 `assets/voice_models/*` 这条 `package-data`；漏登记时 pip 复制插件会跳过模型，构建成功但模型实际没进 APK。

## 语音消息气泡与转文字

- 语音消息使用紧凑的单行气泡，包含播放/暂停按钮和可左右拖动的波形进度区域。隐藏文件大小、时长与消息时间；照片等媒体消息也隐藏消息时间，文字消息保留时间。播放位置每 300 毫秒由 Python 轮询一次，波形通过缩放补间，条形与整行的布局高度固定，避免播放时气泡上下跳动。
- 长按语音消息新增“转文字”，复用同一个离线模型：只接受 JIMI 录制的 16 kHz 单声道 WAV，识别结果写回该消息并在气泡下方显示，随聊天缓存一起保存。
- 原生实现：`ChatAudioPlayer.java`（无对话框的 MediaPlayer）、`voice_engine.dart` 的 `LocalVoiceTools`（模型预热与整段转写）。

## 组件边界

- `jimi_chat_composer.py`：保留原 Flet 文本框，校验会话身份，分派最终动作，不传输音频流或逐帧动画。
- 原生扩展 `chat_composer.dart`：附件菜单、点按/长按、波形、拖动选择和页面生命周期。
- 原生扩展 `voice_engine.dart`：录音、模型（打包安装或下载）校验、独立工作线程识别、临时 WAV、整段转写。
- `jimi_chat_media.py`：附件选择、有限大小读取、待发送副本、失败重试、下载、打开、语音气泡与转文字入口。
- `jimi_chat_media_server.py` 与 `123.py`：限大小上传、会话归属检查、消息保存与附件下载。
- `ChatAttachments.java`：文件/视频的只读分享打开（音频改走气泡播放）；`ChatAudioPlayer.java`：语音气泡的无对话框播放。

模型存放于应用支持目录，与可清理的临时录音和普通附件缓存分开。待发送或发送失败的本地附件仍受保护；成功发送后无引用的副本可以清理。手动存储清理可以移除可重新下载的音频、视频与文件缓存；聊天图片仍保留原有的单独勾选规则。后台、切换聊天及离开页面会停止当前录音，不会把结果发到另一个会话。

## 模型来源

使用 sherpa-onnx 的中文流式 Zipformer-CTC 小模型：

https://k2-fsa.github.io/sherpa/onnx/pretrained_models/online-ctc/zipformer-ctc-models.html

具体模型为 `sherpa-onnx-streaming-zipformer-small-ctc-zh-int8-2025-04-01`。下载内容固定版本并校验大小与 SHA-256，不能仅因为文件名相同便加载。打包进 APK 的模型走同一条校验：文件名、字节数或摘要不符时忽略打包文件并回退到下载。模型文件大小不等于最终 APK 增量，也不代表运行时内存。模型与 sherpa-onnx 使用 Apache-2.0 许可；录音和文件打开能力还依赖各自上游包的许可。

## 发布边界

第一次加入识别引擎和录音权限需要新版 APK；Python 热更新不能给旧 APK 增加原生插件。客户端先查询原生能力，旧客户端保留兼容输入框。文件、音频、视频消息需同时更新服务端，新服务端兼容旧的文字和图片消息。

本地测试不连接真实账号、聊天服务或付费 AI；Flutter 控件测试和中文样本识别不能替代真机麦克风、输入法及实际帧率验收。
