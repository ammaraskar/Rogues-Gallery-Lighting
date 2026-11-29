# /// script
# dependencies = ["pillow"]
# ///
"""Draw the background for QLC+'s 2D monitor: the two ceiling pipes, top-down.

Matches make_workspace.py: 6 m x 4 m grid, pipes at x = 1.5 m and 4.5 m.
Usage: uv run qlcplus/make_stage_2d.py qlcplus/stage-2d.png
"""
import sys

from PIL import Image, ImageDraw, ImageFont

PX_PER_M = 100
W, H = 6 * PX_PER_M, 4 * PX_PER_M
PIPES_X_M = {"LEFT PIPE": 1.5, "RIGHT PIPE": 4.5}

img = Image.new("RGB", (W, H), (24, 24, 28))
d = ImageDraw.Draw(img)
font = ImageFont.load_default(size=16)
for label, x_m in PIPES_X_M.items():
    x = int(x_m * PX_PER_M)
    d.rounded_rectangle([x - 6, 30, x + 6, H - 30], radius=6, fill=(110, 110, 120))
    d.text((x, 12), label, fill=(170, 170, 180), font=font, anchor="mm")
img.save(sys.argv[1])
