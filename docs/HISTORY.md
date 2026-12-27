# JIMI 早期开发记录 / Development history

[浏览 157 个主线提交](https://github.com/wsn1746130948-del/JIMI/commits/history/pre-github) · [当前版本](https://github.com/wsn1746130948-del/JIMI/tree/main) · [构建与测试](BUILD_TEST.md)

这份存档覆盖 2026 年 10 月 1 日至 12 月 20 日的本地开发。主线以界面重构前的源码快照为起点，记录了手机端、Windows 客户端、服务端和远程管理端的演进。另有三个独立的 Oxygen 开发快照，共计 160 个不同的提交。日期取自原始 Git 记录，表示本地提交时间。

## 从具体改动读起

| 日期 | 改动 |
| --- | --- |
| 10 月 1 日 | [界面重构之前的客户端和服务端](https://github.com/wsn1746130948-del/JIMI/commit/a0795f06eb08d4be0cad8037cb08ea3b144e684d) |
| 10 月 7 日 | [为支持的设备加入液态玻璃界面和回归测试](https://github.com/wsn1746130948-del/JIMI/commit/4d4088a26c7b8b4828eb37bfbeaa15e8958ee6e6) |
| 10 月 31 日 | [为远程管理增加具名管理员和操作审计](https://github.com/wsn1746130948-del/JIMI/commit/a0c914d4579d5a03309595f308da7ff6ea562e75) |
| 11 月 1 日 | [将每位管理员绑定到一台获批的安卓设备](https://github.com/wsn1746130948-del/JIMI/commit/9081debb58e60539cb3f24767313b13b1f264288) |
| 11 月 3 日 | [加入须经双方同意的临时加密私聊](https://github.com/wsn1746130948-del/JIMI/commit/72e13442f1865cc200014ba9e6815cd2404bca9f) |
| 11 月 16 日 | [聊天语音气泡与转文字入口](https://github.com/wsn1746130948-del/JIMI/commit/539230709ef669feb577cfc0888799e92347f034) |
| 11 月 19 日 | [修正播放语音时气泡上下跳动的问题](https://github.com/wsn1746130948-del/JIMI/commit/3f31604abc6db34c546074701cac26fcfbf633fe) |
| 12 月 2 日 | [Windows 桌面界面的开发快照](https://github.com/wsn1746130948-del/JIMI/commit/f30b7d366bddc7b0407d175d8f5e231746419006) |
| 12 月 20 日 | [加密群、页面生命周期和信息流拆分前的快照](https://github.com/wsn1746130948-del/JIMI/commit/8a51942797b469ebac1a4abc312644f22339bd52) |

## 三个并行的 Oxygen 快照

以下三个分支均从[同一提交](https://github.com/wsn1746130948-del/JIMI/commit/ee5149d96168f3847c03c1a3f5bdae75df09f493)分出，各自保留一份恢复点。

- [history/oxygen-player](https://github.com/wsn1746130948-del/JIMI/tree/history/oxygen-player) 保存完整宿主集成前的播放器代码。
- [history/oxygen-motion](https://github.com/wsn1746130948-del/JIMI/tree/history/oxygen-motion) 保存调整界面动效前的代码。
- [history/oxygen-media](https://github.com/wsn1746130948-del/JIMI/tree/history/oxygen-media) 保存调整信息流排序和媒体加载前的代码。

## 如何使用存档

请在 [main](https://github.com/wsn1746130948-del/JIMI/tree/main) 上开发。归档版本仅供查阅，不适合直接部署。查找某个功能时，可以打开上方的提交查看修改前后的文件，或在本地克隆中执行以下命令。

```bash
git fetch origin history/pre-github
git log --oneline FETCH_HEAD -- jimitalk_phone.py
```

公开前移除了旧凭据、部署地址、私人邮箱及不随源码发布的素材。存档保留了原始提交标题、日期和分支关系，作者与提交者信息使用本地工具的匿名标识，提交哈希因此发生变化。5 次提交只涉及本地说明、开屏影片或独立预览，过滤后保留了提交记录，文件差异为空。开发快照与历史测试说明不代表正式发布或独立复测。早期开发在本地进行，没有可迁移的 GitHub 拉取请求或评审记录。

## English

The [pre-GitHub history](https://github.com/wsn1746130948-del/JIMI/commits/history/pre-github) contains 157 local commits dated October 1 through December 20, 2026. Three additional Oxygen checkpoints share a common parent. The 160 records preserve the original titles, timestamps and ancestry. Credentials, deployment details, personal addresses and excluded assets were removed. Local tool identities were anonymized, so commit hashes changed. Five entries retain only the original record because all affected files were excluded. These dates describe local development. The archive contains no historical GitHub pull requests or reviews.

Use [main](https://github.com/wsn1746130948-del/JIMI/tree/main) for development. Historical snapshots are for reference only.
