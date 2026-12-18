"""Render TransOverlay's gradient swap-arrows logo (PNG + multi-size ICO).

Run with the project's virtual environment:
    .venv\\Scripts\\python.exe scripts\\make_icons.py
Only needed after changing the logo; the generated assets are committed.
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "transoverlay" / "assets"
MASTER = 1024


def _gradient(size: int, start: tuple[int, int, int], end: tuple[int, int, int]) -> Image.Image:
    """Diagonal two-colour gradient with a very soft top-left highlight."""
    image = Image.new("RGBA", (size, size))
    pixels = image.load()
    for y in range(size):
        for x in range(size):
            t = min(1.0, max(0.0, (x + y) / (2.0 * (size - 1))))
            r = round(start[0] + (end[0] - start[0]) * t)
            g = round(start[1] + (end[1] - start[1]) * t)
            b = round(start[2] + (end[2] - start[2]) * t)
            # Soft glow near the top-left corner.
            distance = ((x - size * 0.22) ** 2 + (y - size * 0.16) ** 2) ** 0.5 / size
            glow = max(0.0, 1.0 - distance / 0.62) ** 2 * 0.16
            r = round(r + (255 - r) * glow)
            g = round(g + (255 - g) * glow)
            b = round(b + (255 - b) * glow)
            pixels[x, y] = (r, g, b, 255)
    return image


def _line(draw: ImageDraw.ImageDraw, points, fill, width: int) -> None:
    draw.line(points, fill=fill, width=width, joint="curve")
    radius = width / 2
    for x, y in (points[0], points[-1]):
        draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill=fill)


def build_master() -> Image.Image:
    s = MASTER
    canvas = _gradient(s, (86, 122, 255), (137, 87, 255))
    mask = Image.new("L", (s, s), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, s - 1, s - 1), radius=int(s * 0.235), fill=255)
    image = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    image.paste(canvas, (0, 0), mask)

    draw = ImageDraw.Draw(image)

    # Inner luminous rim for depth on large sizes.
    rim = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    ImageDraw.Draw(rim).rounded_rectangle(
        (int(s * 0.018), int(s * 0.018), s - 1 - int(s * 0.018), s - 1 - int(s * 0.018)),
        radius=int(s * 0.22),
        outline=(255, 255, 255, 46),
        width=max(2, int(s * 0.009)),
    )
    image = Image.alpha_composite(image, rim)
    draw = ImageDraw.Draw(image)

    white = (249, 251, 255, 255)
    width = int(s * 0.081)
    # Top arrow → (right)
    _line(draw, [(s * 0.235, s * 0.398), (s * 0.665, s * 0.398)], white, width)
    _line(draw, [(s * 0.585, s * 0.298), (s * 0.69, s * 0.398), (s * 0.585, s * 0.498)], white, width)
    # Bottom arrow ← (left)
    _line(draw, [(s * 0.765, s * 0.602), (s * 0.335, s * 0.602)], white, width)
    _line(draw, [(s * 0.415, s * 0.502), (s * 0.31, s * 0.602), (s * 0.415, s * 0.702)], white, width)

    # A small mint spark at the top-right adds a touch of colour and motion.
    spark = (151, 245, 231, 255)
    cx, cy, radius = s * 0.79, s * 0.235, s * 0.038
    points = []
    for index in range(8):
        import math

        angle = math.pi / 4 * index - math.pi / 2
        r = radius if index % 2 == 0 else radius * 0.36
        points.append((cx + r * math.cos(angle), cy + r * math.sin(angle)))
    draw.polygon(points, fill=spark)
    return image


def main() -> None:
    ASSETS.mkdir(parents=True, exist_ok=True)
    master = build_master()
    png256 = master.resize((256, 256), Image.Resampling.LANCZOS)
    png256.save(ASSETS / "icon.png", format="PNG", optimize=True)
    master.resize((512, 512), Image.Resampling.LANCZOS).save(
        ASSETS / "icon-512.png", format="PNG", optimize=True
    )
    png256.save(
        ASSETS / "icon.ico",
        format="ICO",
        sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (24, 24), (16, 16)],
    )
    print(f"Wrote icons to {ASSETS}")


if __name__ == "__main__":
    main()
