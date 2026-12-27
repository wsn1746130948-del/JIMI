# JIMI UI 历史设计记录

> 本文按开发时间保留旧设计说明，早期“三种 UI”和仅四个源文件的清单已不是完整项目。当前支持经典、简约、千禧年、液态玻璃四种主题。接手请先读 [README](README.md) 和 [手机端技术说明](docs/MOBILE.md)，以当前源码与能力探测为准。

在「我的 → 外观」点击「界面风格」设置行，通过右侧弹出的菜单选择：经典、简约、千禧年。顺序固定如此，已有选择不用重设。选择会保存在本地；不会退出账号或清除聊天、收藏、搜索记录、背景照片。

简约采用暖灰画布、黑白组件、统一线条图标、Geist 英文字体与系统中文字体回退。搜索框使用轻微上浮和轮廓变化，不使用彩光、渐变装饰或大幅弹跳。底栏保留真实点击与拖动，并将高亮置于图标文字下方。

经典保留原有主题颜色、搜索彩光、底栏样式选择以及独立圆球偏好。三种 UI 共用原有聊天、搜索、AI、账号和本地缓存逻辑。

千禧年是独立的 Y2K × Frutiger Aero 视觉：钴蓝窗口标题栏、银色斜面边框、玻璃高光按钮、方形头像框及原创立体图标，参考 Windows XP 与早期 QQ 的界面语言。固定背景现在结合蓝绿生态城市、玻璃气泡、透明地球与白色曲面玻璃建筑，整张照片带轻微柔焦。应用、好友、群聊与二级页面统一使用它，不提供更换背景的开关。保存的经典/简约照片背景、深色、主题颜色和导航样式不会被覆盖，切回后仍可使用。

千禧年「我的」底部版本号与用户协议链接直接显示在照片背景上，不单独使用内容框；文字保留小字号，协议保持蓝色，并仅加轻微文字衬光保证可读性。协议入口和底栏避让逻辑不变。

千禧年「我的」主页的个人资料与功能卡片，以及聊天主页的好友、群聊列表卡片，统一采用「界面风格」设置行的半透明底色与 18px 圆角，不再加外圈边线、斜面渐变或外围阴影。卡片尺寸、内容与原有点击动画不变；其他页面和二级菜单的内容框、导航栏、头像及其他 UI 样式均不受影响。

切换前显示无文字的原生旋转环；新布局挂载、背景解码期间保持遮罩，再淡出。重复点击会被合并为单次切换，退出和旧背景选择回调不能在切换中写入过时状态。

界面风格设置行保留视频的右锚菜单：整行可点击，但展开与收回的起点固定为右侧上下箭头的中心，不随点击位置变化。当前名称在右侧，三项逐次显现，选中项为蓝字与对勾。按下时整行缩到 97.6% 并下沉 2px，松开后回弹。弹层从箭头处的 24px 小方框向左、向下展开，横向 280ms、纵向 360ms 使用独立的客户端曲线，面板轻压后上浮，向上越过落点约 1.2px 再回到原位。尺寸展开约 360ms，文字布局固定不挤压；关闭约 320ms，保持方形比例，伴随内容模糊、淡出缩回箭头，原设置行在收回过程中同步恢复，没有末尾的小白条。靠近屏幕边缘时缩减菜单大小，为回弹留出空间，回程位移与尺寸同步，避免越界。动画层始终保持相同结构，避免切换交互包装导致原生尺寸动画丢失。这些动画由客户端运行，不逐帧通过 Python 发送位置。动画结束后才换肤。点空白或返回只关闭菜单，转屏和页面退出会清理旧浮层，避免旧动画影响新页面。

背景柔焦直接保存在素材中，不在每个常驻页面增加整屏实时模糊。所有背景使用相同资产地址与 1024px 解码提示，避免将 1024px 原图放大解码为 1440px 纹理。只有菜单收拢等短暂过渡使用局部模糊；既保留质感，也减少动画期间的额外工作。边界按整个回弹轨迹预留，防止弹层冲出屏幕。

## 文件与预览

主入口为 `jimitalk_phone.py`；样式与选择器模块为 `jimi_modern_ui.py`、`jimi_millennium_ui.py` 和 `jimi_ui_picker.py`。运行、复制或打包项目时必须一起保留这四个文件和 `assets` 目录，不能只复制入口文件。

```powershell
Set-Location -LiteralPath 'D:\ai code'
flet run jimitalk_phone.py
```

本次未打包 APK，未修改电脑版或服务端，版本号未调整。没有设置过 UI 的用户仍默认使用简约，已保存的选择不变。

## 2026-10-01 聊天与导航修复

聊天进出时保持同一画布颜色，不再用整块浅色卡片覆盖联系人列表；卡片文字与聊天正文按展开/收拢进度交接，联系人列表不重新挂载。简约底栏拖动直接跟随手指位置，图标、文字与高亮同步更新，松手后再进行吸附动画。

## 2026-10-04 二级页面完整缩略展开

三种风格的账号、外观、用户详情、聊天等二级页面，在入口区域内以完整视口的缩略版开始，内容淡入并与外框同步放大，不再裁切全尺寸页面来模拟展开。聊天入口的旧卡片预览在首次展开提交时就退出，不会一直覆盖到动画后半段。完整正文使用同一条单调尺寸/位移曲线，微量回弹由外框的独立视觉缩放提供，避免文字被挤压或放大过冲造成裁切。

动画稳定后保留原生尺寸约束与动画包装，只让画布适应视口，不拆换消息列表、输入控件或其包装。尚未展开完成就返回时，直接反向缩回入口，旋转屏幕后也按当前视口恢复入口的位置与尺寸。已完成进入的既有收回动画、图片全屏进出、底栏以及业务逻辑不变。

此轮 89 项离线回归通过；新增完整缩略几何与取消转场测试，覆盖三种风格、旋转、嵌套、重复内容替换、快速返回和停止/清理保护。原生桌面截图显示展开途中页头、正文与底部输入条一起缩放；三种风格在动画途中滚动至 500px，进入完成后均保持原位置，并可正常缩回。测试输出位于 `D:\JIMI测试输出\二级缩略展开_20261004`，不代表安卓真机帧率测试。未制作 APK。

经典主界面统一按实际底栏高度预留空间：独立圆球样式预留 143px（包含上浮范围与间隙），普通底栏至少 112px。我的改用有明确视口的滚动列表，用户协议入口可完整滑到导航栏上方。搜索公告可滚动，低高度横屏下搜索操作与结果分别有滚动区域；横竖屏切换只调整已有控件的布局，不清空输入、结果或 AI 上下文。

## 动效规格的对应范围

Android 程序使用 Flet/Flutter 原有路由与客户端缓动，保留功能和返回层级。不能将它表述为完全相同的闭式弹簧求解器，也未承诺所有手机都能达到 120fps。

提示词中的 1440×1440 单 HTML、纯 `seek(t)`、闭式弹簧、28 拍、首尾循环和 4 子帧渲染另做成独立的无音乐参考样片。播放器、图表和快捷命令是该样片的形态序列，不会新增为聊天软件的业务功能。

## 离线回归测试

```powershell
Set-Location -LiteralPath 'D:\ai code'
python -m py_compile jimitalk_phone.py jimi_modern_ui.py jimi_millennium_ui.py jimi_ui_picker.py
python -m unittest discover -s tests -p 'test_*.py' -v
```

测试使用临时本地数据，不连接真实账号、服务端或 AI 接口。桌面原生视图截图用于布局检查，不能替代安卓真机帧率和操作测试。

2026-10-03 背景与曲线动效优化后的离线回归共 68 项通过。新的原生 Flet 预览截图位于 `D:\JIMI测试输出\背景动效_20261003`，涵盖三种样式的主界面、外观、聊天、菜单开合及无文字加载遮罩。动画采样仅用于查看布局和开合，不是手机帧率测试；不使用真实账号，也没有制作 APK。

## 回滚

千禧年 UI 首版修改前的提交为 `86856af`，首版恢复标签为 `ui-millennium-v1-20261003`；本次背景与曲线动效优化前的提交为 `ae31fd0`，完成后的标签为 `ui-aero-motion-v2-20261003`。更早的最初 UI 仍保存在 `ui-before-redesign-20261001` 标签。具体安全恢复方法见同目录的 `代码回滚说明.md`。仓库仅在本机，没有远端，也没有上传源码。

2026-10-04 的菜单箭头起点与连续收回修复，修改前提交为 `4e61fcb`，完成标签为 `ui-picker-arrow-return-20261004`。Git 备份仍在 `D:\JIMI备份`，修复前后分别为 `JIMI_箭头返回修复前_20261004.bundle` 与 `JIMI_箭头返回修复后_20261004.bundle`。用户自行修改的 `0.5.1-mobile` 版本号与「用户」称呼保持不变，未纳入此次 UI 提交；另存了修复前入口文件在同一 D 盘备份目录，以便连同本地改动恢复。此轮通过 76 项离线测试与原生 Flet 截图检查，没有构建 APK 或更改打包配置。

二级页面缩略展开修改前提交为 `c82aff8`，完成标签为 `ui-secondary-miniature-20261004`。备份为 `D:\JIMI备份\JIMI_二级缩略展开修复前_20261004.bundle` 和 `JIMI_二级缩略展开修复后_20261004.bundle`；用户原有的版本号与称呼改动仍单独保留，没有纳入此次 UI 提交。

## 默认背景素材

路径：`assets/backgrounds/millennium-aero-ref-soft.png`，根据用户的三张风格参考，用内置 imagegen 工具生成原创场景，再用同一工具只增加整体轻微模糊。不会把参考图里的黑边、社交界面、文字或水印带入程序。旧素材已从安装资产移除，仍保存在 `ae31fd0` 和 D 盘独立 Git 备份中，可以恢复。

生成提示词：

> Use case: stylized-concept. Asset type: fixed portrait background for an Android chat application, original early-2000s Frutiger Aero wallpaper. Create a new polished optimistic eco-futurist photographic/3D composite, 1024x1536 portrait. Visual references described: saturated cobalt/cyan blue sky with soft white clouds, green park and a clean glass-city skyline; translucent spherical glass bubbles and a faint globe; bright white flowing modern glass architecture with lime-green plants and blue reflective floors; fresh lime leaves and water droplets with an eco-world feeling. Combine these into one coherent spacious scene, not a collage or screenshots: a futuristic luminous white curved-glass eco pavilion bordering a turquoise reflective lake and vibrant green lawn, glass city far in the background, soft clouds and a large faint translucent blue-green globe/bubble in the upper sky, a few clear glass water bubbles and fresh leaves near the lower edges. Perspective with generous calm center and upper sky for overlaid app cards; keep city and architecture peripheral rather than a giant central object. High brightness, vivid but balanced cobalt/cyan and spring green, pristine glass reflections, airy depth, restrained 2005 nature-plus-technology optimism, unmistakably Frutiger Aero rather than plain landscape. Apply subtle uniform photographic Gaussian-like soft-focus of about 2 to 3 pixels at 1024px width: recognizable shapes and glass highlights remain, no heavy frosted wash. Full bleed edge-to-edge, no black bars. No UI, mobile chrome, captions, text, labels, people, watermark, logos or branding. Original artwork, do not reproduce a specific Windows wallpaper or exact existing image.

定向柔焦编辑提示词：

> Use case: precise-object-edit. Edit target: the supplied original portrait Frutiger Aero wallpaper. Make ONE change only: add a clearly visible but LIGHT uniform Gaussian photographic blur across the ENTIRE image, approximately a 3.5px Gaussian radius at the existing 1024px width. This is a soft, lightly defocused app wallpaper, NOT a frosted or heavily blurred wash. Blur sky, clouds, globe, glass city, pavilion and water as well as leaves; do not leave the background architecture razor sharp. Preserve the EXACT original image composition, palette, all objects, geometry, lighting, crop, framing and portrait dimensions. Retain vivid blue/green, bubbles, big translucent globe and readable overall silhouettes. No new objects, no altered architecture, no added UI, no text, no sharpening. Output only the same wallpaper with this uniform subtle blur applied.
