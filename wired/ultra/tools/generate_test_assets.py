"""Create neutral test fixtures for the three historical Ultra asset slots.

No art, fonts, third-party modules or network access are required. The files
are useful for checking geometry and motion, not for approving final artwork.
"""

from pathlib import Path
import struct
import zlib


ASSETS = Path(__file__).resolve().parents[1] / "assets"
SLOTS = (
    ("frieren.png", 1024, 1536, False),
    ("frieren-full.png", 1024, 1536, False),
    ("dusk.png", 972, 2052, True),
)


def chunk(kind: bytes, payload: bytes) -> bytes:
    return (struct.pack(">I", len(payload)) + kind + payload
            + struct.pack(">I", zlib.crc32(kind + payload)))


def pixels(width: int, height: int, backdrop: bool):
    """Use a horizon on the backdrop and smooth chevrons on the overlays."""
    # Smooth colour ramps keep antialiasing at joints from looking like
    # texture movement while still showing small shifts in either direction.
    waves = tuple(abs(x - 64) for x in range(128))
    for y in range(height):
        level = 90 * y // (height - 1)
        if backdrop:
            base = bytes((52 + level, 74 + level, 124 + level))
            edge = bytes((75 + level, 100 + level, 143 + level))
            split = width - abs(2 * y - height) * width // height
            row = base * (width - split) + edge * split
        else:
            tile = bytes(channel for phase in waves for channel in (
                34 + level + phase, 76 + level + phase, 178 - phase, 255))
            shift = abs(y % 256 - 128) * 4
            tile = tile[shift:] + tile[:shift]
            # A diamond on a continuous vertical ribbon. The transparent
            # margins let the tests distinguish a layer from its background.
            radius = width // 3
            margin = width // 2 - max(width // 10, radius - abs(y - radius))
            padding = bytes(margin * 4)
            body = (tile * (width // len(waves) + 1))[:(width - 2 * margin) * 4]
            row = padding + body + padding
        yield b"\0" + row  # PNG filter type 0


def fixture(width: int, height: int, backdrop: bool) -> bytes:
    header = struct.pack(">IIBBBBB", width, height, 8, 2 if backdrop else 6, 0, 0, 0)
    compressor = zlib.compressobj()
    compressed = b"".join(compressor.compress(row) for row in pixels(width, height, backdrop))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header)
            + chunk(b"IDAT", compressed + compressor.flush()) + chunk(b"IEND", b""))


def main() -> None:
    if ASSETS.resolve() != ASSETS:
        raise SystemExit("Refusing to write through a redirected assets directory")
    ASSETS.mkdir(exist_ok=True)
    for name, width, height, backdrop in SLOTS:
        path = ASSETS / name
        try:
            # Exclusive creation protects locally supplied artwork on reruns.
            with path.open("xb") as output:
                output.write(fixture(width, height, backdrop))
        except FileExistsError:
            print(f"Kept existing {name}")
        else:
            print(f"Created test pattern {name} ({width} x {height})")


if __name__ == "__main__":
    main()
