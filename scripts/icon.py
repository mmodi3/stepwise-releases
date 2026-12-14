# /// script
# requires-python = ">=3.12"
# dependencies = ["cairocffi", "pillow"]
# ///
"""Draws Stepwise's app icon: plan steps climbing to a checked one. Writes assets/Stepwise.icns
and assets/icon.png. Run again only to change the icon: uv run scripts/icon.py"""

import io
import math
from pathlib import Path

import cairocffi as cairo
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
SIZE = 1024


def rounded(ctx: cairo.Context, x: float, y: float, w: float, h: float, r: float) -> None:
    ctx.new_sub_path()
    ctx.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    ctx.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    ctx.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    ctx.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
    ctx.close_path()


def draw() -> bytes:
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, SIZE, SIZE)
    ctx = cairo.Context(surface)
    # Apple's grid: the shape is 824 of 1024, centred, with a soft shadow below.
    m, s = 100, 824
    ctx.save()
    rounded(ctx, m, m + 12, s, s, 185)
    ctx.set_source_rgba(0, 0, 0, 0.28)
    ctx.fill()
    ctx.restore()
    rounded(ctx, m, m, s, s, 185)
    bg = cairo.LinearGradient(0, m, 0, m + s)
    bg.add_color_stop_rgb(0, 0.13, 0.15, 0.22)
    bg.add_color_stop_rgb(1, 0.06, 0.07, 0.11)
    ctx.set_source(bg)
    ctx.fill_preserve()
    ctx.set_source_rgba(1, 1, 1, 0.07)
    ctx.set_line_width(4)
    ctx.stroke()

    # Three steps climbing to the right, joined like a plan graph.
    points = [(290, 690), (470, 540), (650, 390)]
    goal = (760, 265)
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    ctx.set_line_join(cairo.LINE_JOIN_ROUND)
    ctx.set_line_width(34)
    ctx.set_source_rgba(0.55, 0.62, 0.95, 0.55)
    ctx.move_to(*points[0])
    for p in [*points[1:], goal]:
        ctx.line_to(*p)
    ctx.stroke()
    for i, (x, y) in enumerate(points):
        shade = 0.55 + 0.15 * i
        rounded(ctx, x - 62, y - 62, 124, 124, 34)
        ctx.set_source_rgb(0.33 * shade + 0.2, 0.42 * shade + 0.25, 0.98)
        ctx.fill()
    ctx.arc(*goal, 92, 0, 2 * math.pi)
    ring = cairo.LinearGradient(goal[0], goal[1] - 92, goal[0], goal[1] + 92)
    ring.add_color_stop_rgb(0, 0.42, 0.9, 0.62)
    ring.add_color_stop_rgb(1, 0.2, 0.72, 0.45)
    ctx.set_source(ring)
    ctx.fill()
    ctx.set_source_rgb(0.05, 0.2, 0.12)
    ctx.set_line_width(30)
    ctx.move_to(goal[0] - 40, goal[1] + 2)
    ctx.line_to(goal[0] - 8, goal[1] + 34)
    ctx.line_to(goal[0] + 44, goal[1] - 30)
    ctx.stroke()
    out = io.BytesIO()
    surface.write_to_png(out)
    return out.getvalue()


def main() -> None:
    assets = ROOT / "assets"
    assets.mkdir(exist_ok=True)
    image = Image.open(io.BytesIO(draw())).convert("RGBA")
    image.save(assets / "icon.png")
    sizes = [(16, 16), (32, 32), (128, 128), (256, 256), (512, 512), (1024, 1024)]
    image.save(assets / "Stepwise.icns", sizes=sizes)
    print(assets / "Stepwise.icns")


if __name__ == "__main__":
    main()
