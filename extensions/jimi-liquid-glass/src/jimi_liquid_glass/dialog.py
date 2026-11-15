# 维护说明（职责与约束）
# 玻璃弹窗的 Python 控件协议，向原生层提供内容、定位与打开／关闭状态。
# 保持属性命名和 Dart 渲染器一致，默认值应允许未启用新能力的客户端继续工作。

import flet as ft


@ft.control("JimiLiquidDialog")
# 复用 AlertDialog 的内容/操作/关闭事件协议；这里只声明视觉属性，不改变按钮业务与会话生命周期。
class LiquidDialog(ft.AlertDialog):
    """AlertDialog contract rendered with one live native refractive surface.

    Title, content, actions and dismissal retain their original Flet controls.
    Mount only after the native liquid-glass capability probe succeeds.
    ``bgcolor`` is the glass tint, rather than an opaque Material panel.
    """

    dark: bool = False
    blur_radius: float = 8.0
    saturation: float = 1.5
    lens_height: float = 28.0
    lens_amount: float = 28.0
    dispersion: bool = False
    advanced_material: bool = False
    # Opt-in compact forms: one viewport, with actions over a gradual footer.
    floating_actions: bool = False
    # The same layout can retain the ordinary surface of other UI styles.
    glass_enabled: bool = True
    # Hybrid-composed Android pixels cannot be filtered by Flutter. A dialog
    # above that primary scene uses the same live wallpaper as its optical
    # source, without copying native cards or freezing the screen.
    backdrop: ft.Control | None = None
