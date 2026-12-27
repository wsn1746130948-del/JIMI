# Wired Ultra 测试素材

公开仓库提供可以离线生成的几何测试图。它们用于检查资源加载、图层裁切、交互位移和壁纸缩放。原始人物图与设备壁纸没有随仓库分发。

## 准备本地资源

在 `wired/ultra` 目录执行下列命令。生成器只依赖 Python 标准库，按行生成 PNG，不使用照片、网络或外部字体。

```sh
python -B tools/generate_test_assets.py
```

命令只创建缺失文件。再次执行会跳过已存在的资源，不读取、不改写其中的像素。文件名沿用历史代码中的资产约定，生成的图片只有几何图案。

| 资源路径 | 几何测试图尺寸 | 用途 |
| --- | --- | --- |
| `assets/frieren.png` | 1024 × 1536 | 对话浮窗和使用引导 |
| `assets/frieren-full.png` | 1024 × 1536 | 桌面前景及动作裁切 |
| `assets/dusk.png` | 972 × 2052 | 竖屏壁纸和缩放检查 |

需要使用自备素材时，可先在本地放好有使用权的 PNG，再运行生成器填补其余位置。只在私有工作区保留自备图片，发布前自行核实许可。提交前检查变更列表，避免把自备图、生成文件和预览截图一起提交。

## 验证

下面的离线流程需要本机已缓存对应的 Flutter SDK 和依赖，包括同级目录 `../engine/packages/` 下的 `engine_core`、`engine_motion` 源码。

```sh
flutter pub get --offline
dart analyze lib test
flutter test --no-pub
```

几何图可以检验位移、停帧与连续性。替换素材后还需要核对实际构图、遮罩和动画锚点。近景的坐标绘制见 `lib/anime_companion.dart`，桌面图层见 `lib/figure.dart`，壁纸裁切见 `lib/wallpaper.dart`。具体素材更换时不能仅凭测试图的结果判断视觉质量。
