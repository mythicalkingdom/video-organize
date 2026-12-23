#!/usr/bin/env python3
"""Regenerate the icon files from icons/video_organize.svg (needs rsvg-convert and ImageMagick)."""
import os
import subprocess

ICONS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "icons")
SIZES = (16, 24, 32, 48, 64, 128, 256)

pngs = []
for size in SIZES:
    out = os.path.join(ICONS, f"video_organize-{size}.png")
    subprocess.run(["rsvg-convert", "-w", str(size), "-h", str(size),
                    os.path.join(ICONS, "video_organize.svg"), "-o", out], check=True)
    pngs.append(out)
subprocess.run(["convert", *pngs, os.path.join(ICONS, "video_organize.ico")], check=True)
print("icons written to", os.path.normpath(ICONS))
