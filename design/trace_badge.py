#!/usr/bin/env python3
"""Traces the letters of the 2013 app's badge into vector outlines, for the redrawn badge.

The 2013 title bar (tag legacy-1.2, newtitlebar@2x.png) holds the only drawing of the badge's letters,
"Camera" and "C64", at 2 pixels to the point. Its pixels are anti-aliased, so each one says how much of
it the white letters cover: this script measures that cover, enlarges it 16 times, cuts it at half
cover, which is where the letters' edges were, and traces the result with potrace. It writes the
outlines, in the badge's points (design/svg/badge.svg), to design/badge_letters.py, which make_svgs.py
reads.

Usage: python3 design/trace_badge.py     (needs potrace, Pillow and ImageMagick's convert)
"""

import pathlib
import re
import subprocess
import sys
import tempfile

from PIL import Image

DESIGN = pathlib.Path(__file__).resolve().parent
SOURCE = "legacy-1.2:examples/SimplePhotoFilter/SimplePhotoFilter/newtitlebar@2x.png"
OUT = DESIGN / "badge_letters.py"

# Where the capsule is in the 2013 title bar, in its pixels, and in the badge's points.
CAPSULE_LEFT, CAPSULE_TOP = 200, 6
BADGE_LEFT, BADGE_TOP = 4, 3
# The capsule's taupe, and the columns of the rainbow stripes between the words.
TAUPE = (110, 99, 89)
STRIPES = range(286, 371)
# The part of the title bar traced, in its pixels, and how much it is enlarged.
CROP = (198, 4, 444, 38)
SCALE = 16


def capsule_rows(image):
    """For each row of the title bar, the columns the capsule spans, if any."""
    pixels = image.load()
    rows = {}
    for y in range(image.height):
        dark = [x for x in range(image.width) if sum(pixels[x, y]) < 340]
        if dark:
            rows[y] = (min(dark), max(dark))
    return rows


def cover(image):
    """How much of each pixel of the cropped title bar the white letters cover, from 0 to 255: inside
    the capsule, and outside the stripes."""
    pixels = image.load()
    rows = capsule_rows(image)
    left, top, right, bottom = CROP
    out = Image.new("L", (right - left, bottom - top), 0)
    taupe = sum(TAUPE)
    for y in range(top, bottom):
        if y not in rows:
            continue
        first, last = rows[y]
        for x in range(max(left, first + 2), min(right, last - 1)):
            if x in STRIPES:
                continue
            amount = (sum(pixels[x, y]) - taupe) / (765 - taupe)
            out.putpixel((x - left, y - top), max(0, min(255, round(amount * 255))))
    return out


def tokens(d):
    return re.findall(r"[MmLlCcZz]|-?\d+(?:\.\d+)?", d)


def absolute(d):
    """A potrace path's subpaths, each a list of (command, points) in absolute coordinates."""
    items = tokens(d)
    subpaths, current = [], []
    x = y = 0.0
    start = (0.0, 0.0)
    index, command = 0, None
    while index < len(items):
        item = items[index]
        if item.isalpha():
            command = item
            index += 1
            if command in "Zz":
                current.append(("Z", []))
                subpaths.append(current)
                current = []
                x, y = start
            continue
        count = {"M": 2, "m": 2, "L": 2, "l": 2, "C": 6, "c": 6}[command]
        values = [float(v) for v in items[index:index + count]]
        index += count
        relative = command.islower()
        points = [(values[i] + (x if relative else 0), values[i + 1] + (y if relative else 0))
                  for i in range(0, count, 2)]
        kind = command.upper()
        if kind == "M":
            start = points[0]
            current = [("M", points)]
            # Coordinates after a moveto are linetos.
            command = "l" if relative else "L"
        else:
            current.append((kind, points))
        x, y = points[-1]
    return subpaths


def trace():
    image = Image.open(__import__("io").BytesIO(subprocess.run(
        ["git", "-C", str(DESIGN.parent), "show", SOURCE], check=True, capture_output=True).stdout)).convert("RGB")
    with tempfile.TemporaryDirectory() as folder:
        folder = pathlib.Path(folder)
        cover(image).save(folder / "cover.png")
        subprocess.run(["convert", str(folder / "cover.png"), "-filter", "Lanczos", "-resize", f"{SCALE * 100}%",
                        "-threshold", "50%", "-negate", str(folder / "cover.pbm")], check=True)
        subprocess.run(["potrace", str(folder / "cover.pbm"), "-s", "-o", str(folder / "cover.svg"), "-t", "60",
                        "-a", "1.0", "-O", "0.2"], check=True)
        svg = (folder / "cover.svg").read_text()
    move, scale = re.search(r'translate\(([-\d.]+),([-\d.]+)\) scale\(([-\d.]+),([-\d.]+)\)', svg).group(1, 2), \
        re.search(r'scale\(([-\d.]+),([-\d.]+)\)', svg).group(1, 2)
    tx, ty = map(float, move)
    sx, sy = map(float, scale)

    def place(point):
        # Potrace's units, to the enlarged picture's pixels, to the title bar's, to the badge's points.
        u, v = tx + sx * point[0], ty + sy * point[1]
        bar_x, bar_y = CROP[0] + u / SCALE, CROP[1] + v / SCALE
        return (BADGE_LEFT + (bar_x - CAPSULE_LEFT) / 2, BADGE_TOP + (bar_y - CAPSULE_TOP) / 2)

    words = {"camera": [], "c64": []}
    for d in re.findall(r'<path d="([^"]+)"', svg):
        subpaths = absolute(d)
        placed = [[(kind, [place(p) for p in points]) for kind, points in sub] for sub in subpaths]
        left = min(p[0] for sub in placed for _, points in sub for p in points)
        text = " ".join(f"{kind}" + " ".join(f"{x:.2f} {y:.2f}" for x, y in points)
                        for sub in placed for kind, points in sub)
        words["camera" if left < 45 else "c64"].append((left, text))
    return {word: [text for _, text in sorted(paths)] for word, paths in words.items()}


def main():
    words = trace()
    lines = ['"""The badge\'s letters, traced from the 2013 title bar by design/trace_badge.py: do not edit.',
             "", "Each is an outline in the badge's points (design/svg/badge.svg), holes included, to fill by the",
             'even-odd rule."""', ""]
    for word, paths in words.items():
        lines.append(f"{word.upper()} = [")
        lines += [f'    "{text}",' for text in paths]
        lines.append("]")
        lines.append("")
    OUT.write_text("\n".join(lines))
    print(f"{OUT.relative_to(DESIGN.parent)}: " + ", ".join(f"{len(p)} outlines for {w}" for w, p in words.items()))


if __name__ == "__main__":
    sys.exit(main())
