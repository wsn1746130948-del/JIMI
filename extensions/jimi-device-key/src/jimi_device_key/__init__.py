"""Device-bound credentials for the standalone Android administrator app."""
import flet as ft


@ft.control("JimiDeviceKey")
class JimiDeviceKey(ft.Service):
    async def identity(self) -> dict:
        value = await self._invoke_method("identity", timeout=15)
        if not isinstance(value, dict) or not value.get("public_key") or not value.get("name"):
            raise RuntimeError("无法读取 Android 设备密钥。")
        return value

    async def sign(self, challenge: str) -> str:
        value = await self._invoke_method("sign", {"challenge": challenge}, timeout=15)
        if not isinstance(value, str) or not value:
            raise RuntimeError("设备签名失败。")
        return value

    async def forget(self) -> None:
        if await self._invoke_method("forget", timeout=15) is not True:
            raise RuntimeError("未能清除本机设备密钥。")
