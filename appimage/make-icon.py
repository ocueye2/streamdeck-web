#!/usr/bin/env python3
"""Generate the StreamDeck Web app icon (256x256 PNG).

Kept as a script instead of a binary PNG in the repo so the icon is
reproducible and the GitHub push (UTF-8 files only) stays simple.
The build script runs this when assembling the AppDir.
Usage: python3 make-icon.py [output.png]
"""
import sys
from PIL import Image, ImageDraw

OUT = sys.argv[1] if len(sys.argv) > 1 else "streamdeck-web.png"
SIZE = 256

img = Image.new("RGB", (SIZE, SIZE), (17, 24, 39))
d = ImageDraw.Draw(img)

# 3x3 grid of deck buttons, like the web UI
pad, gap = 28, 12
cell = (SIZE - 2 * pad - 2 * gap) // 3
colors = [
    (59, 130, 246), (16, 185, 129), (245, 158, 11),
    (239, 68, 68), (139, 92, 246), (236, 72, 153),
    (34, 211, 238), (250, 204, 21), (74, 222, 128),
]
for i, color in enumerate(colors):
    x = pad + (i % 3) * (cell + gap)
    y = pad + (i // 3) * (cell + gap)
    d.rounded_rectangle([x, y, x + cell, y + cell], radius=14, fill=color)

img.save(OUT)
print(f"Wrote {OUT}")
