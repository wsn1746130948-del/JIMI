离线中文语音模型目录（不随 Git 分发）。

两个文件与 voice_engine.dart 中 VoiceModelStore.modelFiles 完全一致：

  model.int8.onnx   26342340 字节
  tokens.txt            13366 字节

来源：sherpa-onnx-streaming-zipformer-small-ctc-zh-int8-2025-04-01
（Hugging Face: csukuangfj/sherpa-onnx-streaming-zipformer-small-ctc-zh-int8-2025-04-01，
 固定提交 a5f60fe00dcfbaf68fcc1c6b5cf53061e144d6da）

模型本体约 25 MB，已由根目录 .gitignore 排除；仓库只保留这份说明。
打包前必须把两个文件复制到本目录，`build_apk.py` 会检查并提示
（`Bundled offline voice model: model.int8.onnx, tokens.txt`）；缺失时默认报错，
只有加 `--allow-missing-voice-model` 才会出“首次在线下载模型”的包。

文件名、字节数或 SHA-256 不符时，客户端会忽略打包文件并退回在线下载，
不会把损坏的模型交给识别器。复制步骤与校验值见根目录 CHAT_VOICE.md。
