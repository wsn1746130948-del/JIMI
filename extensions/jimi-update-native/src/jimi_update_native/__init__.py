# 维护说明（职责与约束）
# 此模块定义原生扩展的 Python 公共入口和导出对象，供应用及打包器发现本地插件。
# 保持公开类名与 Dart／Android 注册名称一致；导入模块不应自动创建业务连接或读取用户数据。

from .service import UpdateNative

__all__ = ["UpdateNative"]
