"""Page style and small helpers of the PDF report."""
import tempfile
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.platypus import Image, Paragraph, Table, TableStyle

ROOT = Path(__file__).resolve().parents[1]
IMG = ROOT / "docs" / "img"
W = A4[0] - 3.0 * cm

ss = getSampleStyleSheet()
BODY = ParagraphStyle("b", parent=ss["BodyText"], fontName="Helvetica", fontSize=8.6, leading=11.2, spaceAfter=3)
SMALL = ParagraphStyle("s", parent=BODY, fontSize=7.4, leading=9.2, textColor=colors.HexColor("#52514e"))
H1 = ParagraphStyle("h1", parent=BODY, fontName="Helvetica-Bold", fontSize=11.5, leading=14, spaceBefore=5, spaceAfter=3,
                    textColor=colors.HexColor("#1f4e8c"))
H2 = ParagraphStyle("h2", parent=BODY, fontName="Helvetica-Bold", fontSize=9.4, leading=12, spaceBefore=3, spaceAfter=2)
TITLE = ParagraphStyle("t", parent=BODY, fontName="Helvetica-Bold", fontSize=15, leading=18, alignment=TA_CENTER)
SUB = ParagraphStyle("st", parent=BODY, alignment=TA_CENTER, textColor=colors.HexColor("#52514e"))
CELL = ParagraphStyle("c", parent=BODY, fontSize=7.3, leading=8.9, spaceAfter=0)


def P(t, st=BODY):
    return Paragraph(t, st)


def img(path, width, max_h=None):
    from reportlab.lib.utils import ImageReader
    iw, ih = ImageReader(str(path)).getSize()
    h = width * ih / iw
    if max_h and h > max_h:
        width, h = max_h * iw / ih, max_h
    return Image(str(path), width=width, height=h)


def tbl(rows, widths, head=True):
    data = [[P(str(c), CELL) for c in r] for r in rows]
    t = Table(data, colWidths=widths, repeatRows=1)
    st = [("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#c3c2b7")), ("VALIGN", (0, 0), (-1, -1), "TOP"),
          ("LEFTPADDING", (0, 0), (-1, -1), 3), ("RIGHTPADDING", (0, 0), (-1, -1), 3),
          ("TOPPADDING", (0, 0), (-1, -1), 1.5), ("BOTTOMPADDING", (0, 0), (-1, -1), 1.5)]
    if head:
        st += [("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#d9e1f2"))]
    t.setStyle(TableStyle(st))
    return t


H1.keepWithNext = H2.keepWithNext = 1
W = A4[0] - 2.4 * cm
H1.spaceBefore, H1.spaceAfter, H2.spaceBefore, H2.spaceAfter = 4, 2, 2, 1
CELL9 = ParagraphStyle("c9", parent=CELL, fontSize=8.4, leading=10.6)


def crop(name, y0, y1, max_h, x0=0, x1=None, width=None):
    """Part of a real Grafana screenshot (pixel rows y0..y1), so the text stays readable on A4."""
    from PIL import Image as PI
    i = PI.open(IMG / name).convert("RGB")
    out = Path(tempfile.gettempdir()) / f"crop_{x0}_{y0}_{name}"
    i.crop((x0, y0, x1 or i.width, min(y1, i.height))).save(out)
    return img(out, width or W, max_h)


CAP = ParagraphStyle("cap", parent=SMALL, alignment=1, spaceBefore=0, spaceAfter=2)
BUL = ParagraphStyle("bul", parent=BODY, leftIndent=11, bulletIndent=2, spaceBefore=0, spaceAfter=1.5, fontSize=8.4, leading=10.4)
KEY = ParagraphStyle("key", parent=BODY, fontSize=9.2, leading=11.4, spaceAfter=0, textColor=colors.HexColor("#12355b"))


def key(text):
    """The one sentence to remember from a section."""
    t = Table([[P(text, KEY)]], colWidths=[W])
    t.setStyle([("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#e8f0fa")), ("LINEBEFORE", (0, 0), (0, -1), 3, colors.HexColor("#1f4e8c")),
                ("LEFTPADDING", (0, 0), (-1, -1), 8), ("TOPPADDING", (0, 0), (-1, -1), 2), ("BOTTOMPADDING", (0, 0), (-1, -1), 3.5)])
    t.spaceAfter, t.keepWithNext = 4, 1
    return t


def bul(*items):
    return [Paragraph(x, BUL, bulletText="\u2022") for x in items]


def side(left, right, lw):
    """Picture and explanation next to each other."""
    t = Table([[left, right]], colWidths=[lw, W - lw])
    t.setStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (0, 0), 0), ("RIGHTPADDING", (0, 0), (0, 0), 4), ("LEFTPADDING", (1, 0), (1, 0), 3),
                ("RIGHTPADDING", (1, 0), (1, 0), 0), ("TOPPADDING", (0, 0), (-1, -1), 1), ("BOTTOMPADDING", (0, 0), (-1, -1), 1)])
    return t


def explain(see, means, do, width=None):
    """Same three rows under every dashboard."""
    rows = [("What you see", see, "#e8f0fa"), ("What it means", means, "#fdf3dc"), ("What to do", do, "#e4f4ea")]
    t = Table([[P(f"<b>{a}</b>", CELL), P(b, CELL9)] for a, b, _ in rows], colWidths=[1.6 * cm if width else 2.6 * cm, (width or W) - (1.6 if width else 2.6) * cm])
    t.setStyle([("BACKGROUND", (0, n), (0, n), colors.HexColor(c)) for n, (_, _, c) in enumerate(rows)] +
               [("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#c3c2b7")), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 4)])
    t.spaceAfter = 3
    return t
