# 维护说明（职责与约束）
# 此模块定义原生扩展的 Python 公共入口和导出对象，供应用及打包器发现本地插件。
# 保持公开类名与 Dart／Android 注册名称一致；导入模块不应自动创建业务连接或读取用户数据。

"""Device-bound credentials for the standalone Android administrator app."""
import flet as ft


@ft.control("JimiDeviceKey")
class JimiDeviceKey(ft.Service):
    # 审阅说明：只接收公钥与设备显示名；生成和保存私钥均留在 Android Keystore。
    async def identity(self) -> dict:
        value = await self._invoke_method("identity", timeout=15)
        if not isinstance(value, dict) or not value.get("public_key") or not value.get("name"):
            raise RuntimeError("无法读取 Android 设备密钥。")
        return value

    # 审阅说明：向原生端传递服务端挑战并等待签名，既不在 Python 复制私钥，也不自行构造绑定成功状态。
    async def sign(self, challenge: str) -> str:
        value = await self._invoke_method("sign", {"challenge": challenge}, timeout=15)
        if not isinstance(value, str) or not value:
            raise RuntimeError("设备签名失败。")
        return value

    # 审阅说明：等待原生明确确认删除本地密钥；服务端解绑仍由独立账号流程处理。
    async def forget(self) -> None:
        if await self._invoke_method("forget", timeout=15) is not True:
            raise RuntimeError("未能清除本机设备密钥。")
