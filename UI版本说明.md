# JIMI 三种 UI

在「我的 → 外观」点击「界面风格」设置行，通过右侧弹出的菜单选择：经典、简约、千禧年。顺序固定如此，已有选择不用重设。选择会保存在本地；不会退出账号或清除聊天、收藏、搜索记录、背景照片。

简约采用暖灰画布、黑白组件、统一线条图标、Geist 英文字体与系统中文字体回退。搜索框使用轻微上浮和轮廓变化，不使用彩光、渐变装饰或大幅弹跳。底栏保留真实点击与拖动，并将高亮置于图标文字下方。

经典保留原有主题颜色、搜索彩光、底栏样式选择以及独立圆球偏好。三种 UI 共用原有聊天、搜索、AI、账号和本地缓存逻辑。

千禧年是独立的 Y2K × Frutiger Aero 视觉：钴蓝窗口标题栏、银色斜面边框、玻璃高光按钮、方形头像框及原创立体图标，参考 Windows XP 与早期 QQ 的界面语言。只使用内置蓝天、草地、湖水背景；应用、好友、群聊与二级页面统一使用它，不提供更换背景的开关。保存的经典/简约照片背景、深色、主题颜色和导航样式不会被覆盖，切回后仍可使用。

切换前显示无文字的原生旋转环；新布局挂载、背景解码期间保持遮罩，再淡出。重复点击会被合并为单次切换，退出和旧背景选择回调不能在切换中写入过时状态。

界面风格设置行与提供的视频对应：整行可点击，当前名称在右侧；菜单从右侧向左下展开并轻微回弹，三项逐次显现，选中项为蓝字与对勾。关闭时先收拢、模糊和淡出，再开始换肤。点空白或返回只关闭菜单，转屏和页面退出会清理旧浮层，避免旧动画影响新页面。菜单展开约 360ms，收拢约 150ms，动画端点交给客户端插值，不用 Python 逐帧传送位置。

## 文件与预览

主入口为 `jimitalk_phone.py`；样式与选择器模块为 `jimi_modern_ui.py`、`jimi_millennium_ui.py` 和 `jimi_ui_picker.py`。运行、复制或打包项目时必须一起保留这四个文件和 `assets` 目录，不能只复制入口文件。

```powershell
Set-Location -LiteralPath 'D:\ai code'
flet run jimitalk_phone.py
```

本次未打包 APK，未修改电脑版或服务端，版本号未调整。没有设置过 UI 的用户仍默认使用简约，已保存的选择不变。

## 2026-10-01 聊天与导航修复

聊天进出时保持同一画布颜色，不再用整块浅色卡片覆盖联系人列表；卡片文字与聊天正文按展开/收拢进度交接，联系人列表不重新挂载。简约底栏拖动直接跟随手指位置，图标、文字与高亮同步更新，松手后再进行吸附动画。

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

2026-10-03 的离线回归共 61 项通过。原生 Flet 预览截图位于 `D:\JIMI测试输出\千禧年UI_20261003`，涵盖三种样式的主界面、外观、聊天、菜单开合及无文字加载遮罩；不使用真实账号，也没有制作 APK。

## 回滚

本次千禧年 UI 修改前的提交为 `86856af`；完成后的恢复标签为 `ui-millennium-v1-20261003`。更早的最初 UI 仍保存在 `ui-before-redesign-20261001` 标签。具体安全恢复方法见同目录的 `代码回滚说明.md`。仓库仅在本机，没有远端，也没有上传源码。

## 默认背景素材

路径：`assets/backgrounds/millennium-aero.png`，内置 imagegen 工具生成的原创素材，不是复制 Windows Bliss 摄影作品。生成提示词：

> Original early-2000s Frutiger Aero / Windows XP-era optimistic nature-tech wallpaper, portrait 1024×1536. Clean cobalt/cyan blue sky, soft white cumulus clouds, low spring-green rolling hills and a calm turquoise clear lake reflecting the sky; sunlight from the upper left, airy atmospheric depth, subtle watery lenslike highlights. Calm crop-friendly center with simple upper sky for interface panels; realistic nature with restrained polished 2000s wallpaper aesthetic. No UI, words, logos, watermark, people or buildings; do not reproduce Microsoft's Bliss photograph.
