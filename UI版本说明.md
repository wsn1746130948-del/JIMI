# JIMI 新旧 UI

在「我的 → 外观」顶部点击「新版」或「旧版」。选择会保存在本地；不会退出账号或清除聊天、收藏、搜索记录、背景照片。

新版采用暖灰画布、黑白组件、统一线条图标、Geist 英文字体与系统中文字体回退。搜索框使用轻微上浮和轮廓变化，不使用彩光、渐变装饰或大幅弹跳。底栏保留真实点击与拖动，并将高亮置于图标文字下方。

旧版保留原有主题颜色、搜索彩光、底栏样式选择以及独立圆球偏好。两种 UI 共用原有聊天、搜索、AI、账号和本地缓存逻辑。

## 文件与预览

主入口为 `jimitalk_phone.py`；新增样式模块为 `jimi_modern_ui.py`。运行或复制项目时必须一起保留这两个文件和 `assets` 目录，不能只复制入口文件。

```powershell
Set-Location -LiteralPath 'D:\ai code'
flet run jimitalk_phone.py
```

本次未打包 APK，未修改电脑版或服务端，版本号未调整。默认使用新版；可在外观中随时切回旧版。

## 动效规格的对应范围

Android 程序使用 Flet/Flutter 原有路由与客户端缓动，保留功能和返回层级。不能将它表述为完全相同的闭式弹簧求解器，也未承诺所有手机都能达到 120fps。

提示词中的 1440×1440 单 HTML、纯 `seek(t)`、闭式弹簧、28 拍、首尾循环和 4 子帧渲染另做成独立的无音乐参考样片。播放器、图表和快捷命令是该样片的形态序列，不会新增为聊天软件的业务功能。

## 离线回归测试

```powershell
Set-Location -LiteralPath 'D:\ai code'
python -m py_compile jimitalk_phone.py jimi_modern_ui.py
python -m unittest discover -s tests -p test_ui_versions.py -v
```

测试使用临时本地数据，不连接真实账号、服务端或 AI 接口。桌面原生视图截图用于布局检查，不能替代安卓真机帧率和操作测试。

## 回滚

修改前的源码保存在 `ui-before-redesign-20261001` 标签。具体安全恢复方法见同目录的 `代码回滚说明.md`。仓库仅在本机，没有远端，也没有上传源码。
