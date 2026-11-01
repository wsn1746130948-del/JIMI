import flet as ft


@ft.control("JimiLiquidDialog")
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
