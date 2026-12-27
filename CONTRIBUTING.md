# 贡献指南 / Contributing

1. 先查[源码地图](docs/SOURCE_GUIDE.md)，在任务分支上修改原始代码。Flutter 和 Android 扩展的原件位于 `extensions/`，Flet 外壳位于 `build_templates/`。
2. 使用合成账号、临时目录和模拟服务。提交前运行与改动有关的[离线测试](docs/BUILD_TEST.md)，分别说明自动化与真机结果。
3. 提交时明确列出修改的端、行为变化、迁移步骤和回退办法。涉及协议、权限、数据存储、资源来源或构建命令时，同步更新说明。
4. 不提交部署密钥、运行数据库、真实用户数据、私人附件或构建产物。见[安全说明](SECURITY.md)。

Work in a task branch, edit original sources, and use synthetic data. Describe which clients and protocols changed, how you tested them, and any migration steps. Include only work that you are entitled to contribute.
