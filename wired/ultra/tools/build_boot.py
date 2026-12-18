"""Draw the MIX 2 boot wordmark and package AOSP frames. Requires Pillow and NumPy.

Run python tools/build_boot.py from the client checkout. No device access.
The archive uses one interruptible part, no sound, clock or progress overlay.
https://android.googlesource.com/platform/frameworks/base/+/master/cmds/bootanimation/FORMAT.md
"""

from io import BytesIO
from math import cos, pi
from pathlib import Path
from zipfile import ZIP_STORED, ZipFile, ZipInfo

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont


BUILD = Path(__file__).resolve().parents[1] / "build"
SCREEN = (1080, 2160)
TRIM = (384, 1024)
ORIGIN = ((SCREEN[0] - TRIM[0]) // 2, 996)
FPS = 8
COUNT = 18
SIGNATURE = "power by Wired Ultra"
# AOSP keeps the textures of repeating parts in memory. Budget for RGBA,
# even though the source PNGs are opaque RGB.
TEXTURE_BYTES = 4 * TRIM[0] * TRIM[1] * COUNT
SCALE = 8
BAND = 168


def _mark():
    """Original geometric JIMI paths on a supersampled 328 x 102 design grid."""
    width, height = TRIM[0], BAND
    mask = Image.new("L", (width * SCALE, height * SCALE))
    pen = ImageDraw.Draw(mask)

    def point(x, y):
        return (round((x + width / 2 - 164) * SCALE),
                round((y + SCREEN[1] / 2 - ORIGIN[1] - 51) * SCALE))

    def rounded(vertices, radius=2):
        # Short quadratic fillets keep the angled strokes of the M crisp.
        path = []
        for index, (x, y) in enumerate(vertices):
            offsets = []
            for u, v in (vertices[index - 1], vertices[(index + 1) % len(vertices)]):
                length = ((u - x) ** 2 + (v - y) ** 2) ** 0.5
                scale = min(0.5, radius / length)
                offsets.append(((u - x) * scale, (v - y) * scale))
            (ax, ay), (bx, by) = offsets
            for i in range(9):
                a, b = (1 - i / 8) ** 2, (i / 8) ** 2
                path.append(point(x + a * ax + b * bx, y + a * ay + b * by))
        pen.polygon(path, fill=255)

    # The J's bowl has the same 18-pixel stroke as the two uprights.
    pen.arc((*point(0, 22), *point(80, 102)), 0, 180, fill=255, width=18 * SCALE)
    rounded([(62, 0), (80, 0), (80, 63), (62, 63)])
    rounded([(0, 58), (18, 58), (18, 63), (0, 63)])
    for x in (108, 310):
        rounded([(x, 0), (x + 18, 0), (x + 18, 101), (x, 101)])
    rounded([(154, 101), (154, 0), (174, 0), (218, 68), (262, 0), (282, 0),
             (282, 101), (264, 101), (264, 30), (224, 92), (212, 92),
             (172, 30), (172, 101)])
    return mask.resize((width, height), Image.Resampling.LANCZOS)


def _signature():
    # Render local fonts only. No font files are included in the archive.
    pairs = [
        (Path("C:/Windows/Fonts"), "segoeui.ttf", "seguisb.ttf"),
        (Path("/usr/share/fonts/truetype/dejavu"), "DejaVuSans.ttf", "DejaVuSans-Bold.ttf"),
    ]
    for base, regular, medium in pairs:
        if (base / regular).is_file() and (base / medium).is_file():
            break
    else:
        raise FileNotFoundError("Install Segoe UI or DejaVu Sans for the boot signature")
    fonts = [ImageFont.truetype(str(base / face), size=28 * SCALE)
             for face in (regular, medium)]
    canvas = Image.new("L", (TRIM[0] * SCALE, 56 * SCALE))
    pen = ImageDraw.Draw(canvas)
    x = 0
    for i, letter in enumerate(SIGNATURE):
        strong = i >= SIGNATURE.index("Wired")
        face = fonts[strong]
        pen.text((round(x), 38 * SCALE), letter, anchor="ls", font=face,
                 fill=222 if strong else 175)
        x += face.getlength(letter) + 0.55 * SCALE
    if x > (TRIM[0] - 8) * SCALE:
        raise ValueError("Boot signature exceeds trim width")
    label = canvas.crop(canvas.getbbox())
    return label.resize(tuple(round(n / SCALE) for n in label.size), Image.Resampling.LANCZOS)


def frames():
    mask = _mark()
    alpha = np.asarray(mask, dtype=np.float32)[..., None] / 255
    glow = np.asarray(mask.filter(ImageFilter.GaussianBlur(8)),
                      dtype=np.float32)[..., None] / 255
    y, x = np.mgrid[:BAND, :TRIM[0]].astype(np.float32)
    stripe = ((x - TRIM[0] / 2) + 0.42 * (y - BAND / 2)) * (2 * pi / 465)
    base = Image.new("RGB", TRIM)
    label = _signature()
    base.paste(label, ((TRIM[0] - label.width) // 2, 1974 - ORIGIN[1] - label.height // 2))
    for i in range(COUNT):
        # Periodic at COUNT, without duplicating the endpoint frame.
        phase = 2 * pi * i / COUNT
        pulse = 0.5 + 0.5 * cos(phase)
        light = ((0.5 + 0.5 * np.cos(stripe - phase)) ** 2)[..., None]
        white = np.array([219, 231, 244]) + pulse * 11 + light * [25, 16, 2]
        halo = glow * [13, 30, 51] * (0.15 + 0.25 * pulse + 0.6 * light)
        pixels = alpha * white + (1 - alpha) * halo
        tile = base.copy()
        tile.paste(Image.fromarray(np.clip(pixels.round(), 0, 255).astype(np.uint8)))
        yield tile


def build(output=BUILD):
    if TEXTURE_BYTES > 30_000_000:
        raise ValueError("Loop exceeds the decoded texture budget")
    output.mkdir(parents=True, exist_ok=True)
    animation = output / "bootanimation.zip"
    preview = output / "jimi-boot-preview.png"
    with ZipFile(animation, "w", compression=ZIP_STORED) as archive:
        # Fixed metadata and sequential physical ZIP order are intentional.
        def store(name, data):
            archive.writestr(ZipInfo(name), data, compress_type=ZIP_STORED)

        store("desc.txt", f"{SCREEN[0]} {SCREEN[1]} {FPS}\np 0 0 part0 #000000\n")
        trim = f"{TRIM[0]}x{TRIM[1]}+{ORIGIN[0]}+{ORIGIN[1]}\n"
        store("part0/trim.txt", trim * COUNT)
        for i, frame in enumerate(frames()):
            encoded = BytesIO()
            frame.save(encoded, "PNG")
            store(f"part0/{i:04d}.png", encoded.getvalue())
            if i == 0:
                screen = Image.new("RGB", SCREEN)
                screen.paste(frame, ORIGIN)
                screen.save(preview, "PNG")
    return animation, preview


def module(animation):
    """File-only Magisk overlay for the MIX 2. No services, scripts or properties."""
    archive_path = animation.with_name('JIMI-OS-boot.zip')
    with ZipFile(archive_path, 'w') as archive:
        archive.writestr(ZipInfo('module.prop'), (
            'id=jimi_os_boot\nname=JIMI OS Boot\nversion=0.4.0\nversionCode=400\n'
            'author=Wired Ultra\ndescription=JIMI OS startup animation for Mi MIX 2\n'
        ))
        archive.writestr(ZipInfo('system/product/media/bootanimation.zip'), animation.read_bytes())
    return archive_path


if __name__ == "__main__":
    animation, preview = build()
    print(module(animation))
    print(animation, animation.stat().st_size, "bytes")
    print(preview)
    print(f"{COUNT} frames, {FPS} fps, {COUNT / FPS:.2f} s, {TEXTURE_BYTES / 2**20:.2f} MiB RGBA")
