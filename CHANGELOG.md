# 版本记录 / Changelog

## Android 3.2.0 · 30202

- 在 Oxygen 的「生活 → 搜歌」里直接按曲名或歌手搜索。内置洛雪适配器可以查询酷狗公开目录，也支持从兼容的洛雪歌单读取曲目标识。实际播放取决于平台提供的录音和访问权限。
- 全屏播放器从音乐卡片展开。悬浮球会给播放控件留出空间，切换页面时收起播放器。歌词可以上下拖动和点按定位。
- 播放中可切到后台或锁屏，使用系统媒体控件切歌、暂停和恢复。从最近任务划掉应用、退出账号或关闭音乐时停止播放。
- 内置六首可离线播放的录音，其中三首中文历史录音附带同步歌词。增加本地内嵌歌词格式支持。

构建此版本需要重新生成 Flutter 扩展和完整 Android 宿主。[构建与验证](docs/BUILD_TEST.md)列出了依赖和检查方法。

Oxygen adds built-in song discovery, background media controls and scrollable lyrics. Six recordings are available offline. See [music credits and licensing](extensions/jimi-liquid-glass/ATTRIBUTION.md).

## 首次源码发布 / Initial source snapshot

此记录按源码入口标示版本，不代表已发布相应二进制文件。四个程序使用各自的版本号。

| 组件 | 快照范围 |
| --- | --- |
| Android 3.2.0 | Hydrogen 与 Oxygen 两种模式，聊天、搜索、个性化、生活页和音乐 |
| JIMI Refresh for Windows 3.0.0 | 桌面会话、侧栏导航、搜索与个人设置 |
| Windows 服务端 | 账号与群组、内容管理、反馈、设备绑定、服务配置和签名更新 |
| Android 管理端 | 管理员设备配对、用户详情和授权操作 |

本次音乐更新加入洛雪自定义源与歌曲列表配对、按录音版本排序、脚本兼容处理和播放开始确认。可用曲目取决于用户的授权来源。

发布副本与原部署隔离。移除了默认登录信息、原部署的 AI 配置和服务地址。历史私有提交和安装包不包含在本次发布中。

This snapshot brings together the four components, their tests, and build instructions. It includes the Android music source and playlist integration. No previous private history, credentials or release binaries are included.
