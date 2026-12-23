"""Draws the page backgrounds of the Power BI dashboard (gradients, tiles, panels, menu).  Used by build_powerbi.py.

Power BI cannot draw gradients itself, so the look comes from one picture per page; all numbers, texts and charts on top are live visuals.
One colour = one meaning: red act now, orange warning or avoidable cost, teal good, indigo neutral.
"""
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

Z, W, H = 2, 1280, 720     # drawn at double size, so it stays sharp on a projector
TILE = {"red": ("#E5133A", "#9C0029"), "orange": ("#DB6200", "#A83600"), "teal": ("#008F78", "#00524A"), "blue": ("#5B62F0", "#2F2AA0")}
ICONS = Path("C:/Windows/Fonts/SegoeIcons.ttf")     # Windows 11; without this font the page is drawn without icons
rgb = lambda h: np.array([int(h[i:i + 2], 16) for i in (1, 3, 5)], float)  # noqa: E731


def gradient(w, h, stops, angle=(1.0, .6)):
    """Linear gradient over several colours."""
    y, x = np.mgrid[0:h, 0:w]
    t = (x / max(w - 1, 1) * angle[0] + y / max(h - 1, 1) * angle[1]) / sum(angle)
    p = np.linspace(0, 1, len(stops))
    c = np.array([rgb(s) for s in stops])
    return Image.fromarray(np.stack([np.interp(t, p, c[:, i]) for i in range(3)], -1).astype("uint8"), "RGB")


def rounded(w, h, r):
    m = Image.new("L", (w * 2, h * 2), 0)
    ImageDraw.Draw(m).rounded_rectangle((0, 0, w * 2 - 1, h * 2 - 1), r * 2, fill=255)
    return m.resize((w, h), Image.LANCZOS)


def shadow(img, x, y, w, h, r, col, alpha, blur, dy):
    s = Image.new("L", img.size, 0)
    s.paste(rounded(w, h, r).point(lambda v: int(v * alpha)), (x, y + dy))
    img.paste(Image.new("RGB", img.size, tuple(int(v) for v in rgb(col))), (0, 0), s.filter(ImageFilter.GaussianBlur(blur)))


def icon(img, code, cx, cy, size, col):
    if code == "truck":     # not in the icon font
        k, d = size * Z / 20, ImageDraw.Draw(img)
        p = lambda *v: [(cx * Z + a * k, cy * Z + b * k) for a, b in v]  # noqa: E731
        d.line(p((-10, -6), (3, -6), (3, 5), (-10, 5), (-10, -6), (3, -6)), fill=col, width=round(1.5 * k), joint="curve")
        d.line(p((3, -2), (7, -2), (10, 1.5), (10, 5), (3, 5)), fill=col, width=round(1.5 * k), joint="curve")
        for a in (-5.5, 6):
            (x0, y0), (x1, y1) = p((a - 2.6, 3), (a + 2.6, 8.2))
            d.ellipse((x0, y0, x1, y1), fill=col)
        return
    if ICONS.exists():
        ImageDraw.Draw(img).text((cx * Z, cy * Z), chr(int(code, 16)), font=ImageFont.truetype(str(ICONS), size * Z), fill=col, anchor="mm")


def glass(img, x, y, w, h, r, alpha=.10):
    """Slightly lighter, see-through box."""
    x, y, w, h = (int(v * Z) for v in (x, y, w, h))
    img.paste(Image.new("RGB", (w, h), (255, 255, 255)), (x, y), rounded(w, h, r * Z).point(lambda v: int(v * alpha)))


def background(path: Path, tiles=None, panels=(), boxes=(), nav=(), active=0):
    """Without tiles: only the gradient.  tiles: (x, y, w, h, colour name, icon, main tile?); panels and boxes (filters): (x, y, w, h);
    nav: (x, y, w, h, icon) of the menu buttons.  All in page units."""
    img = gradient(W * Z, H * Z, ["#120E36", "#1E1757", "#33268C"], (1.0, .8))     # calm and dark: the bright colours belong to the data
    g = Image.new("L", img.size, 0)
    ImageDraw.Draw(g).ellipse([800 * Z, -330 * Z, 1500 * Z, 230 * Z], fill=95)
    img.paste(Image.new("RGB", img.size, (91, 98, 240)), (0, 0), g.filter(ImageFilter.GaussianBlur(90 * Z)))
    if tiles is None:
        img.save(path, optimize=True)
        return
    glass(img, 10, 12, 100, 696, 18, .07)
    for i, (x, y, w, h, code) in enumerate(nav):
        if i == active:
            shadow(img, x * Z, y * Z, w * Z, h * Z, 14 * Z, "#0A0726", .6, 6 * Z, 3 * Z)
            img.paste(gradient(w * Z, h * Z, ("#6F76FF", "#4038C8")), (x * Z, y * Z), rounded(w * Z, h * Z, 14 * Z))
        icon(img, code, x + w / 2, y + 20, 18, "#FFFFFF" if i == active else "#C9C6F5")
    for x, y, w, h in boxes:
        glass(img, x, y, w, h, 12, .13)
    for x, y, w, h in [*panels, *(t[:4] for t in tiles if not t[6])]:
        x, y, w, h = (int(v * Z) for v in (x, y, w, h))
        shadow(img, x, y, w, h, 14 * Z, "#0A0726", .40, 8 * Z, 4 * Z)
        img.paste(Image.new("RGB", (w, h), (255, 255, 255)), (x, y), rounded(w, h, 14 * Z))
    for x, y, w, h, c, code, main in tiles:
        r = 15
        if main:
            shadow(img, x * Z, y * Z, w * Z, h * Z, 14 * Z, "#0A0726", .55, 8 * Z, 4 * Z)
            img.paste(gradient(w * Z, h * Z, TILE[c]), (x * Z, y * Z), rounded(w * Z, h * Z, 14 * Z))
            glass(img, x + w - 52, y + 12, 40, 40, 20, .20)
            icon(img, code, x + w - 32, y + 32, 20, "#FFFFFF")
        else:
            cx, cy = x + w - 23, y + 48
            img.paste(gradient(2 * r * Z, 2 * r * Z, TILE[c]), ((cx - r) * Z, (cy - r) * Z), rounded(2 * r * Z, 2 * r * Z, r * Z))
            icon(img, code, cx, cy, 15, "#FFFFFF")
    for i, c in enumerate(TILE):     # colour key: dots (the words are live text)
        img.paste(gradient(12 * Z, 12 * Z, TILE[c]), (24 * Z, (453 + i * 26) * Z), rounded(12 * Z, 12 * Z, 6 * Z))
        ImageDraw.Draw(img, "RGBA").ellipse((23 * Z, (452 + i * 26) * Z, 37 * Z, (466 + i * 26) * Z), outline=(255, 255, 255, 210), width=Z)
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path, optimize=True)
