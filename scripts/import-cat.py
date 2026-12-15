#!/usr/bin/env python3
"""Cut a 3x3 cat sheet (poses on solid green) into the cat's 9 frames.

Usage: scripts/import-cat.py art/cat-sheet.png [nopaws/art]

Each cell keeps its own framing (the ducking pose sits lower on purpose), the
green is keyed out to transparency, and each frame is saved as a 350x350 webp.
Needs Pillow. See docs/art/cat-prompt.md for how the sheet is made.
"""

import sys
from pathlib import Path

from PIL import Image, ImageChops

FRAMES = ("watch", "blink", "alert", "hiss", "point", "camera", "smug", "bye", "duck")
OUT_SIZE = 350
SOLID, CLEAR = 25, 90  # green spill: up to SOLID stays opaque, from CLEAR it's gone


def key_green(cell: Image.Image) -> Image.Image:
    r, g, b = cell.convert("RGB").split()
    max_rb = ImageChops.lighter(r, b)
    spill = ImageChops.subtract(g, max_rb)  # clamps at 0
    alpha = spill.point(
        lambda s: 255 if s <= SOLID else 0 if s >= CLEAR else round(255 * (CLEAR - s) / (CLEAR - SOLID))
    )
    g = ImageChops.darker(g, max_rb)  # remove the green fringe
    return Image.merge("RGBA", (r, g, b, alpha))


def cut(sheet_path: str, out_dir: str) -> list[Path]:
    sheet = Image.open(sheet_path)
    w, h = sheet.size
    xs = [round(i * w / 3) for i in range(4)]
    ys = [round(i * h / 3) for i in range(4)]
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    written = []
    for i, name in enumerate(FRAMES):
        row, col = divmod(i, 3)
        cell = sheet.crop((xs[col], ys[row], xs[col + 1], ys[row + 1]))
        frame = key_green(cell)
        if frame.getchannel("A").getbbox() is None:
            raise SystemExit(f"cell {i + 1} ({name}) is empty")
        frame = frame.resize((OUT_SIZE, OUT_SIZE), Image.LANCZOS)
        path = out / f"{name}.webp"
        frame.save(path, "WEBP", quality=85, alpha_quality=90, method=6)
        written.append(path)
    return written


def main(argv: list[str]) -> int:
    if not 1 <= len(argv) <= 2:
        print(__doc__.strip().splitlines()[2], file=sys.stderr)
        return 2
    out_dir = argv[1] if len(argv) == 2 else str(Path(__file__).resolve().parent.parent / "nopaws" / "art")
    for path in cut(argv[0], out_dir):
        print(path)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
