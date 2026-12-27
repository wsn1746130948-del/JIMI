# 依赖与许可 / Third-party notices

本快照保留已有第三方文件的许可和署名。以下索引方便核对来源。若要重新分发源代码或安装包，请按实际包含的文件和依赖检查各自的许可。第三方许可仅适用于相应的材料。

| 组件 | 来源和随附说明 |
| --- | --- |
| 液态玻璃 | Kyant 的 AndroidLiquidGlass 移植。见 [Apache 2.0](extensions/jimi-liquid-glass/LICENSE)、[修改与署名](extensions/jimi-liquid-glass/ATTRIBUTION.md) 和 [Android 来源记录](extensions/jimi-liquid-glass/src/flutter/jimi_liquid_glass/android/upstream/PROVENANCE.json) |
| Flet | [Flet 0.86.5 模板许可](build_templates/flet-0.86.5/LICENSE) 及 [Flet Python 包许可](https://github.com/flet-dev/flet/blob/v0.86.5/packages/flet/LICENSE) |
| 番剧桥接 | [桌面桥接源码](tools/animeko_desktop/JimiDesktopEpisodeBridge.kt) 带 AGPL 标记。见 [Animeko 上游](https://github.com/open-ani/animeko/blob/0aec07af6b4e04ff2a500170ea93368a7ee7ac25/LICENSE.txt) 和 [GNU AGPL v3 全文](LICENSES/AGPL-3.0.txt)。构建脚本生成的桥接文件和外部检出版本也应按各自的标注核对 |
| 字体和城市数据 | [字体 OFL](assets/fonts/OFL.txt) 和 [ChinaGeoJson 数据的 MIT 声明](jimi_desktop_weather_regions.py) |
| 模型和推理引擎 | [兴趣模型说明](assets/models/interest-model2vec/NOTICE.txt)、[MiniMind2 说明](extensions/jimi-update-native/src/flutter/jimi_update_native/android/src/main/assets/models/minimind2/NOTICE.txt)、[安全模型](extensions/jimi-update-native/src/flutter/jimi_update_native/android/src/main/assets/secure_group_models/)、[原生依赖许可](extensions/jimi-update-native/src/flutter/jimi_update_native/android/src/main/assets/third_party/) 和 [语音模型说明](extensions/jimi-update-native/src/flutter/jimi_update_native/assets/voice_models/README.txt)。模型权重由部署者另行准备 |
| 音乐 | [音频来源及许可](extensions/jimi-liquid-glass/ATTRIBUTION.md)列明六首内置 CC0 录音及时间轴的来源。外接曲库、用户脚本与在线录音按各自授权使用 |
| 洛雪适配 | [内置适配器](extensions/jimi-liquid-glass/src/flutter/jimi_liquid_glass/android/src/main/assets/jimi_music/lx_builtin.js)保留 [lyswhut/lx-music-source](https://github.com/lyswhut/lx-music-source) 的 MIT 许可和署名 |
| 文档处理 | [Word 文档工具说明](tools/policy_doc/NOTICE.txt) |
| Wired 玻璃效果 | [engine_motion 的来源与移植说明](wired/engine/packages/engine_motion/NOTICE) 和 [Apache 2.0](wired/engine/packages/engine_motion/LICENSE) |
| Wired 示例 | [图片来源](wired/engine/docs/图片来源.md)中的 Unsplash 相册与 NASA / Bill Anders 地出照片各自保留原有权利。示例机器人由程序构造，Ultra 另有[本机几何测试图生成器](wired/ultra/ARTWORK.md) |
| Gradle Wrapper | 两个 Android 示例保留了 Gradle Wrapper 脚本、校验过的引导 JAR 及发行包校验值。参见 [Gradle 版本校验表](https://gradle.org/release-checksums/) 和 [Apache 2.0](wired/engine/packages/engine_motion/LICENSE) |

Third-party code, data, fonts and samples keep their respective licenses. Check the notices with the exact versions and components you distribute, including generated integrations. Model weights, third-party source plugins and commercial music catalogs are not part of this snapshot.
