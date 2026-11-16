把离线中文语音模型放在这个目录，构建时会一起打进 APK，首次使用语音就不再提示下载。

需要的两个文件（与 voice_engine.dart 中 VoiceModelStore.modelFiles 完全一致）：

  model.int8.onnx   26342340 字节
  tokens.txt            13366 字节

来源：sherpa-onnx-streaming-zipformer-small-ctc-zh-int8-2025-04-01
（Hugging Face: csukuangfj/sherpa-onnx-streaming-zipformer-small-ctc-zh-int8-2025-04-01，
 固定提交 a5f60fe00dcfbaf68fcc1c6b5cf53061e144d6da）

文件名、字节数或 SHA-256 不符时，客户端会忽略打包文件并回退到原来的在线下载，
不会把损坏的模型交给识别器。没有放入文件时本目录只有这份说明，构建仍然正常。
