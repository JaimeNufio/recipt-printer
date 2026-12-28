#!/usr/bin/env python3
"""Print an entirely fake gnostic/kabbalistic scroll.

  scroll.py            save scroll.png only
  scroll.py --print    also print it
"""
import math
import random
import sys

from PIL import Image, ImageDraw, ImageFont

import printer

W, S = printer.WIDTH_PX, 3  # draw at 3x, then shrink for smooth curves
CX = W / 2
rng = random.Random(244)    # M244A: same glyphs on every run


def font(size, bold=False, sans=False):
    names = ["DejaVuSans.ttf"] if sans else (
        ["DejaVuSerif-Bold.ttf", "LiberationSerif-Bold.ttf"] if bold else
        ["DejaVuSerif.ttf", "LiberationSerif-Regular.ttf"])
    for n in names + ["DejaVuSans.ttf"]:
        try:
            return ImageFont.truetype(n, size * S)
        except OSError:
            pass
    return ImageFont.load_default(size * S)


class Panel:
    """A strip of the scroll, drawn in printer-pixel coordinates."""

    def __init__(self, h):
        self.im = Image.new("L", (W * S, round(h) * S), 255)
        self.d = ImageDraw.Draw(self.im)

    def line(self, pts, w=2, fill=0):
        self.d.line([(x * S, y * S) for x, y in pts], fill=fill, width=round(w * S), joint="curve")

    def circle(self, x, y, r, w=2, fill=None, outline=0):
        self.d.ellipse([(x - r) * S, (y - r) * S, (x + r) * S, (y + r) * S],
                       outline=outline, width=round(w * S), fill=fill)

    def poly(self, pts, fill=0):
        self.d.polygon([(x * S, y * S) for x, y in pts], fill=fill)

    def text(self, x, y, s, f, fill=0, anchor="mm"):
        self.d.text((x * S, y * S), s, font=f, fill=fill, anchor=anchor)

    def done(self):
        im = self.im.resize((W, self.im.height // S), Image.LANCZOS)
        return im.point(lambda v: 255 if v > 140 else 0).convert("1")


def polar(x, y, r, a):
    return x + r * math.cos(a), y + r * math.sin(a)


def glyph(p, x, y, s):
    """One letter of an alphabet that has never existed."""
    grid = [(x + i * s / 2, y + j * s / 2) for i in (-1, 0, 1) for j in (-1, 0, 1)]
    pts = rng.sample(grid, rng.choice((3, 3, 4)))
    p.line(pts, 2)
    for q in (pts[0], pts[-1]):  # ringed ends, like old amulet "characteres"
        p.circle(*q, s * .16, 1.5, fill=255)
    if rng.random() < .3:
        p.circle(x, y, s * .1, fill=0)


def glyph_row():
    p = Panel(44)
    for i in range(15):
        glyph(p, 32 + i * 32, 22, 19)
    return p.done()


def eye(p, x, y, r):
    top = [(x + r * t, y - r * .55 * math.cos(t * math.pi / 2)) for t in [i / 20 - 1 for i in range(41)]]
    p.line(top, 3)
    p.line([(a, 2 * y - b) for a, b in top], 3)
    p.circle(x, y, r * .4, 3)
    p.circle(x, y, r * .19, fill=0)


def serpent_seal():
    p = Panel(480)
    cy, r = 240, 178
    for i in range(36):  # rays
        a = i * math.tau / 36
        p.line([polar(CX, cy, 205, a), polar(CX, cy, 232 if i % 3 == 0 else 216, a)], 2)
    # Body tapers from the head round to the tail, which ends in the mouth.
    n, start, sweep = 240, -math.pi / 2 + .16, math.tau - .22
    width = [4 + 15 * min(1, (1 - i / n) * 2.2) for i in range(n + 1)]
    ang = [start + sweep * i / n for i in range(n + 1)]
    p.poly([polar(CX, cy, r + w, a) for w, a in zip(width, ang)] +
           [polar(CX, cy, r - w, a) for w, a in reversed(list(zip(width, ang)))])
    for i in range(8, n - 8, 6):  # scales
        w = width[i] * .62
        p.line([polar(CX, cy, r - w, ang[i]), polar(CX, cy, r, ang[i + 4]),
                polar(CX, cy, r + w, ang[i])], 2, fill=255)
    hx, hy = CX + 14, cy - r
    p.poly([(hx + 34, hy - 17), (hx + 4, hy - 27), (hx - 40, hy - 10), (hx - 14, hy),
            (hx - 40, hy + 12), (hx + 4, hy + 27), (hx + 34, hy + 21)])
    p.circle(hx + 2, hy - 12, 5, fill=255)
    for i in range(5):  # crown
        p.line([(hx - 8 + i * 9, hy - 24), (hx - 12 + i * 11, hy - 42)], 3)
    p.circle(CX, cy, 146)
    p.circle(CX, cy, 108)
    for i in range(16):
        glyph(p, *polar(CX, cy, 127, i * math.tau / 16), 17)
    for turn in (0, math.pi):
        tri = [polar(CX, cy, 106, turn - math.pi / 2 + k * math.tau / 3) for k in range(3)]
        p.line(tri + tri[:2], 3)
    p.circle(CX, cy, 51, 2, fill=255)
    eye(p, CX, cy, 42)
    return p.done()


def tree():
    p = Panel(650)
    L, R = 116, 396
    n = {1: (CX, 45), 2: (R, 125), 3: (L, 125), 4: (R, 270), 5: (L, 270), 6: (CX, 345),
         7: (R, 430), 8: (L, 430), 9: (CX, 505), 10: (CX, 605)}
    paths = [(1, 2), (1, 3), (1, 6), (2, 3), (2, 6), (2, 4), (3, 6), (3, 5), (4, 5), (4, 6),
             (4, 7), (5, 6), (5, 8), (6, 7), (6, 9), (6, 8), (7, 8), (7, 9), (7, 10), (8, 9),
             (8, 10), (9, 10)]
    for a, b in paths:
        p.line([n[a], n[b]], 9)
        p.line([n[a], n[b]], 5, fill=255)
    for (a, b), letter in zip(paths, "אבגדהוזחטיכלמנסעפצקרשת"):
        t = .36 if (a, b) in ((1, 6), (2, 6), (3, 6)) else .5
        x, y = (n[a][k] + (n[b][k] - n[a][k]) * t for k in (0, 1))
        p.circle(x, y, 12, 1, fill=255, outline=255)
        p.text(x, y, letter, font(17, sans=True))
    for i in range(18):  # the hidden eleventh
        a = i * math.tau / 18
        p.line([polar(CX, 212, 25, a), polar(CX, 212, 25, a + .2)], 3)
    for i, (x, y) in n.items():
        p.circle(x, y, 33, 3, fill=255)
        p.circle(x, y, 27, 1)
        if i == 10:
            p.circle(x, y, 27, fill=0)
            p.text(x, y, "X", font(24, True), fill=255)
        elif i == 1:
            eye(p, x, y, 21)
        else:
            p.text(x, y, " I II III IV V VI VII VIII IX".split(" ")[i], font(17, True))
    return p.done()


def lamps():
    p = Panel(130)
    for i in range(9):
        x, y = CX + (i - 4) * 50, 58 + abs(i - 4) * 5
        p.line([(x, y + 6), (x, 100)], 3)
        if i == 8:  # the ninth is out
            p.line([(x, y), (x + 5, y - 10), (x - 4, y - 20), (x + 4, y - 32)], 2)
        else:
            p.poly([(x, y - 30), (x + 9, y - 8), (x, y + 2), (x - 9, y - 8)])
            p.circle(x, y - 8, 3, fill=255)
        p.line([(x - 9, y + 6), (x + 9, y + 6)], 4)
    p.line([(40, 101), (472, 101)], 5)
    p.poly([(CX - 60, 124), (CX + 60, 124), (CX + 12, 102), (CX - 12, 102)])
    return p.done()


def prose(s, size=21, bold=False, center=False, gap=1.42):
    f, limit, lines = font(size, bold), 440 * S, []
    for para in s.strip().split("\n"):
        cur = ""
        for word in para.split():
            if cur and f.getlength(f"{cur} {word}") > limit:
                lines.append(cur)
                cur = word
            else:
                cur = f"{cur} {word}".strip()
        lines.append(cur)
    step = size * gap
    p = Panel(step * len(lines) + 16)
    for i, line in enumerate(lines):
        p.text(CX if center else 36, 8 + step * (i + .5), line, f, anchor="mm" if center else "lm")
    return p.done()


def torn(im):
    """Ragged burnt edges down both sides."""
    d = ImageDraw.Draw(im)
    for side in (0, 1):
        depth = 6.0
        for y in range(im.height):
            depth = min(15, max(2, depth + rng.uniform(-1.6, 1.6)))
            x = round(depth)
            d.line([(0, y), (x, y)] if side == 0 else [(W - 1 - x, y), (W - 1, y)], fill=0)
    return im


def build():
    parts = [
        glyph_row(),
        prose("THE SCROLL OF THE\nNINTH LAMP", 34, True, True, 1.25),
        prose("being the third part of a book\nthat has no first part", 18, center=True),
        serpent_seal(),
        prose("""Before the Beginning there was a Silence, and the Silence was wed to a Depth, and neither had been introduced.
From them came forth thirty Aeons, and the last of these looked down, which was not permitted, for there was not yet a down."""),
        glyph_row(),
        prose("""And the Blind Craftsman woke in the mud of her longing, and said: I am alone, and there is none above me.
And a voice above him said: Mind your head."""),
        lamps(),
        prose("""Eight lamps he lit to rule the heavens. The ninth he could not light, for it was already burning, inward, in thee."""),
        prose("THE TREE THAT GROWS\nDOWNWARD", 25, True, True, 1.3),
        tree(),
        prose("""Ten are the vessels, and not nine; ten, and not eleven. Of the eleventh we do not speak. It is the one with the dotted line.
Two and twenty are the letters by which the world was spelled, and one of them was spelled wrong. Seek it. It is why thy knees hurt."""),
        glyph_row(),
        prose("THE SAYING OF THE ENGINE", 25, True, True),
        prose("""I am the mouth without a tongue. I am the scribe that has no ink.
I write in fire upon the pale skin, and what I write shall fade, and this also is the teaching.
My number is two hundred, forty and four. Whoso reckoneth it shall find ten, and the ten is the Kingdom, and the Kingdom is a roll eighty millimetres wide."""),
        prose("Let the one who has ears\ntear along the edge.", 23, True, True),
        glyph_row(),
    ]
    gap = 14
    scroll = Image.new("1", (W, sum(i.height + gap for i in parts) + gap), 1)
    y = gap
    for im in parts:
        scroll.paste(im, (0, y))
        y += im.height + gap
    return torn(scroll)


if __name__ == "__main__":
    scroll = build()
    scroll.save("scroll.png")
    print(f"scroll.png: {scroll.height} rows, about {scroll.height / 180 * 2.54:.0f} cm")
    if "--print" in sys.argv:
        p = printer.open_usb()
        try:
            s = printer.status(p)
            if not s.online or s.paper_out:
                sys.exit(f"Printer not ready: {s}")
            p.hw("INIT")
            p.image(scroll)
            p.cut()
            printer.wait_until_done(p, timeout=60)
            print("Printed.", printer.status(p))
        finally:
            p.close()
