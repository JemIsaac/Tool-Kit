"""Text for the Video Editor: styles, presets, fonts, and drawing.

Drawn with Qt (QImage + QPainter), so the preview and the exported video look exactly the same and any font
installed on Windows can be used by name. Works off the UI thread too (QImage painting is thread-safe).

A style is a plain dict (saved in the project):
    font, size (fraction of the frame height), bold, italic, upper, spacing (letter spacing, % of size),
    color, align (left|center|right), x, y (0..1 of the frame: x is the centre, or the left/right edge for left/right-aligned text),
    box (none|box|rounded|pill|band|underline), box_color, box_opacity (0..1), pad (fraction of size),
    outline (0..0.2 of size), outline_color, shadow (0..1), shadow_color, glow (bool),
    anim_in (none|fade|rise|slide|pop|typewriter|blur), anim_out (none|fade|sink|slide|pop), anim_dur (s)
"""
from __future__ import annotations

import copy

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (QColor, QFont, QFontMetricsF, QImage, QPainter, QPainterPath, QPainterPathStroker,
                           QPen)

FONTS = ["Segoe UI", "Segoe UI Black", "Arial", "Arial Black", "Calibri", "Bahnschrift", "Franklin Gothic Medium",
         "Verdana", "Trebuchet MS", "Tahoma", "Georgia", "Times New Roman", "Cambria", "Palatino Linotype",
         "Impact", "Comic Sans MS", "Ink Free", "Segoe Script", "Segoe Print", "Consolas", "Courier New"]

BOXES = [("none", "No box"), ("box", "Box"), ("rounded", "Rounded box"), ("pill", "Pill"),
         ("band", "Full-width band"), ("underline", "Underline bar")]
ANIM_IN = [("none", "None"), ("fade", "Fade in"), ("rise", "Rise up"), ("slide", "Slide in"),
           ("pop", "Pop"), ("typewriter", "Typewriter"), ("blur", "Blur in")]
ANIM_OUT = [("none", "None"), ("fade", "Fade out"), ("sink", "Sink down"), ("slide", "Slide out"),
            ("pop", "Pop out")]
POSITIONS = [("center", "Centre", 0.5, 0.5), ("lower", "Lower third", 0.5, 0.78), ("bottom", "Subtitle (bottom)",
             0.5, 0.88), ("top", "Top", 0.5, 0.12), ("lowerleft", "Lower left", 0.07, 0.8),
             ("upperleft", "Top left", 0.07, 0.12)]

DEFAULT = {"font": "Segoe UI", "size": 0.075, "bold": True, "italic": False, "upper": False, "spacing": 0,
           "color": "#ffffff", "align": "center", "x": 0.5, "y": 0.5, "box": "none", "box_color": "#000000",
           "box_opacity": 0.6, "pad": 0.45, "outline": 0.0, "outline_color": "#000000", "shadow": 0.6,
           "shadow_color": "#000000", "glow": False, "anim_in": "fade", "anim_out": "fade", "anim_dur": 0.4}

# (key, name, style changes). Shown as cards in the editor's Text library.
PRESETS = [
    ("title", "Big title", {"size": 0.11, "font": "Segoe UI Black", "anim_in": "pop"}),
    ("lower", "Lower third", {"size": 0.05, "align": "left", "x": 0.07, "y": 0.8, "box": "band",
                              "box_color": "#14213d", "box_opacity": 0.85, "anim_in": "slide", "anim_out": "slide",
                              "shadow": 0}),
    ("subtitle", "Subtitle", {"size": 0.048, "bold": False, "font": "Segoe UI", "y": 0.88, "box": "rounded",
                              "box_opacity": 0.55, "shadow": 0, "anim_in": "fade", "anim_dur": 0.15}),
    ("boxed", "Boxed", {"size": 0.07, "font": "Arial Black", "color": "#111111", "box": "box",
                        "box_color": "#ffc531", "box_opacity": 1.0, "shadow": 0, "anim_in": "pop"}),
    ("outline", "Outline", {"size": 0.1, "font": "Impact", "upper": True, "outline": 0.08, "shadow": 0,
                            "anim_in": "rise"}),
    ("neon", "Neon", {"size": 0.085, "font": "Bahnschrift", "color": "#6ff7ff", "glow": True, "shadow": 0.9,
                      "shadow_color": "#00c8ff", "anim_in": "fade"}),
    ("typewriter", "Typewriter", {"size": 0.055, "font": "Consolas", "bold": False, "anim_in": "typewriter",
                                  "shadow": 0.4}),
    ("chapter", "Chapter", {"size": 0.04, "upper": True, "spacing": 30, "y": 0.12, "box": "underline",
                            "box_color": "#4c8dff", "box_opacity": 1.0, "anim_in": "rise"}),
    ("quote", "Quote", {"size": 0.065, "font": "Georgia", "bold": False, "italic": True, "anim_in": "blur"}),
    ("bubble", "Speech bubble", {"size": 0.05, "color": "#111111", "box": "pill", "box_color": "#ffffff",
                                 "box_opacity": 1.0, "shadow": 0, "y": 0.8, "anim_in": "pop", "anim_out": "pop"}),
    ("kinetic", "Kinetic", {"size": 0.12, "font": "Arial Black", "upper": True, "color": "#ffc531",
                            "anim_in": "pop", "anim_out": "pop", "anim_dur": 0.25}),
    ("credits", "Credits", {"size": 0.042, "bold": False, "anim_in": "rise", "anim_out": "fade"}),
]


def style_from(preset: str | None = None, **changes) -> dict:
    s = copy.deepcopy(DEFAULT)
    for k, _n, ch in PRESETS:
        if k == preset:
            s.update(ch)
            s["preset"] = k
    s.update(changes)
    return s


def full(style: dict | None) -> dict:
    s = copy.deepcopy(DEFAULT)
    s.update(style or {})
    return s


def _font(s: dict, H: int) -> QFont:
    f = QFont(s["font"])
    f.setPixelSize(max(6, int(float(s["size"]) * H)))
    f.setBold(bool(s["bold"]))
    f.setItalic(bool(s["italic"]))
    if s.get("spacing"):
        f.setLetterSpacing(QFont.PercentageSpacing, 100 + float(s["spacing"]))
    f.setStyleStrategy(QFont.PreferAntialias)
    return f


def _lines(text: str, fm: QFontMetricsF, maxw: float) -> list[str]:
    out: list[str] = []
    for para in (text or " ").split("\n"):
        cur = ""
        for word in para.split(" "):
            trial = (cur + " " + word) if cur else word
            if cur and fm.horizontalAdvance(trial) > maxw:
                out.append(cur)
                cur = word
            else:
                cur = trial
        out.append(cur)
    return out or [" "]


def layout(text: str, style: dict, W: int, H: int):
    """Where everything goes: (font, lines, line rects, block rect, box rect), in frame pixels."""
    s = full(style)
    if s["upper"]:
        text = text.upper()
    font = _font(s, H)
    fm = QFontMetricsF(font)
    maxw = W * (0.9 if s["box"] != "band" else 0.86)
    lines = _lines(text, fm, maxw)
    lh = fm.height() * 1.08
    widths = [max(1.0, fm.horizontalAdvance(ln)) for ln in lines]
    bw, bh = max(widths), lh * len(lines)
    cx, cy = float(s["x"]) * W, float(s["y"]) * H
    if s["align"] == "left":                 # x is the left edge for left-aligned text
        x0 = cx
    elif s["align"] == "right":              # ...and the right edge for right-aligned text
        x0 = cx - bw
    else:
        x0 = cx - bw / 2
    y0 = cy - bh / 2
    rects = []
    for i, w in enumerate(widths):
        if s["align"] == "left":
            lx = x0
        elif s["align"] == "right":
            lx = x0 + bw - w
        else:
            lx = x0 + (bw - w) / 2
        rects.append(QRectF(lx, y0 + i * lh, w, lh))
    pad = float(s["pad"]) * fm.height()
    block = QRectF(x0, y0, bw, bh)
    if s["box"] == "band":
        box = QRectF(0, y0 - pad * 0.7, W, bh + pad * 1.4)
    elif s["box"] == "underline":
        box = QRectF(cx - min(bw, W * 0.3) / 2, y0 + bh + pad * 0.3, min(bw, W * 0.3), max(3.0, H * 0.006))
    else:
        box = block.adjusted(-pad, -pad * 0.55, pad, pad * 0.55)
    return font, lines, rects, block, box, fm


def draw(p: QPainter, text: str, style: dict, W: int, H: int, chars: int | None = None,
         opacity: float = 1.0, dx: float = 0.0, dy: float = 0.0, scale: float = 1.0) -> QRectF:
    """Draw styled text onto a frame-sized painter. chars: only show the first N characters (typewriter).
    Returns the area it covered."""
    s = full(style)
    font, lines, rects, block, box, fm = layout(text, s, W, H)
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    p.setRenderHint(QPainter.TextAntialiasing)
    p.setOpacity(max(0.0, min(1.0, opacity)))
    c = box.united(block).center()
    p.translate(c.x() + dx, c.y() + dy)
    p.scale(scale, scale)
    p.translate(-c.x(), -c.y())
    # box
    if s["box"] != "none" and float(s["box_opacity"]) > 0.01:
        bc = QColor(s["box_color"])
        bc.setAlphaF(max(0.0, min(1.0, float(s["box_opacity"]))))
        p.setPen(Qt.NoPen)
        p.setBrush(bc)
        r = {"box": 0.0, "rounded": fm.height() * 0.28, "pill": box.height() / 2,
             "band": 0.0, "underline": box.height() / 2}[s["box"]]
        p.drawRoundedRect(box, r, r)
    # text as paths (outline/glow/shadow need the shapes)
    path = QPainterPath()
    shown = len(text) if chars is None else chars
    n = 0
    for ln, r in zip(lines, rects):
        part = ln
        if chars is not None:
            part = ln[:max(0, shown - n)]
            n += len(ln) + 1
        if part:
            path.addText(QPointF(r.left(), r.top() + fm.ascent() + (r.height() - fm.height()) / 2), font, part)
    px = float(s["size"]) * H
    if float(s["shadow"]) > 0.01:
        sc = QColor(s["shadow_color"])
        layers = 6 if s["glow"] else 3
        for k in range(layers, 0, -1):
            sc.setAlphaF(min(1.0, float(s["shadow"]) * (0.22 if s["glow"] else 0.28)))
            st = QPainterPathStroker()
            st.setWidth(px * (0.05 * k if s["glow"] else 0.025 * k))
            st.setJoinStyle(Qt.RoundJoin)
            off = QPointF(0, 0) if s["glow"] else QPointF(px * 0.03, px * 0.04)
            p.fillPath(st.createStroke(path).united(path).translated(off), sc)
    if float(s["outline"]) > 0.001:
        pen = QPen(QColor(s["outline_color"]), px * float(s["outline"]) * 2, Qt.SolidLine, Qt.RoundCap,
                   Qt.RoundJoin)
        p.strokePath(path, pen)
    p.fillPath(path, QColor(s["color"]))
    p.restore()
    return box.united(block).adjusted(-px * 0.4, -px * 0.4, px * 0.4, px * 0.4)


def render(text: str, style: dict, W: int, H: int, chars: int | None = None, bg: str | None = None) -> QImage:
    """The text on a frame-sized transparent picture (or on a solid background colour for title cards)."""
    im = QImage(W, H, QImage.Format_ARGB32_Premultiplied)
    im.fill(QColor(bg) if bg else Qt.transparent)
    p = QPainter(im)
    draw(p, text, style, W, H, chars)
    p.end()
    return im


def anim_state(style: dict, t: float, dur: float, W: int, H: int) -> dict:
    """Animation at time t (0..dur) for the live preview: opacity, dx, dy, scale, chars, blur."""
    s = full(style)
    a = max(0.05, min(float(s["anim_dur"]), dur / 2))
    st = {"opacity": 1.0, "dx": 0.0, "dy": 0.0, "scale": 1.0, "chars": None}
    if t < a and s["anim_in"] != "none":
        k = t / a
        e = 1 - (1 - k) ** 3
        ai = s["anim_in"]
        if ai in ("fade", "blur"):
            st["opacity"] = e
        elif ai == "rise":
            st["opacity"], st["dy"] = e, (1 - e) * H * 0.06
        elif ai == "slide":
            st["opacity"], st["dx"] = e, -(1 - e) * W * 0.15
        elif ai == "pop":
            st["opacity"], st["scale"] = min(1.0, k * 2), 0.6 + 0.4 * e + 0.08 * (1 - k) * (k > 0.5)
    if s["anim_in"] == "typewriter":
        st["chars"] = int(t * typewriter_cps(s))
    rem = dur - t
    if rem < a and s["anim_out"] != "none":
        k = 1 - rem / a
        e = k ** 3
        ao = s["anim_out"]
        st["opacity"] = min(st["opacity"], 1 - e)
        if ao == "sink":
            st["dy"] += e * H * 0.06
        elif ao == "slide":
            st["dx"] += e * W * 0.15
        elif ao == "pop":
            st["scale"] *= 1 - 0.4 * e
    return st


def typewriter_cps(style: dict) -> float:
    return 22.0


def ffmpeg_motion(style: dict, start: float, dur: float) -> dict:
    """ffmpeg pieces for the export: overlay x/y offsets (expressions of t) and filters on the text picture."""
    s = full(style)
    a = max(0.05, min(float(s["anim_dur"]), dur / 2))
    S, E = start, start + dur
    pin = f"max(0,1-(t-{S:.3f})/{a:.3f})"             # 1 -> 0 during the intro
    pout = f"max(0,1-({E:.3f}-t)/{a:.3f})"            # 0 -> 1 during the outro
    dx, dy, fl = "0", "0", []
    ai, ao = s["anim_in"], s["anim_out"]
    if ai in ("fade", "rise", "slide", "pop", "blur"):
        fl.append(f"fade=t=in:st={S:.3f}:d={a:.3f}:alpha=1")
    if ao in ("fade", "sink", "slide", "pop"):
        fl.append(f"fade=t=out:st={E - a:.3f}:d={a:.3f}:alpha=1")
    if ai == "rise":
        dy = f"pow({pin},3)*H*0.06"
    elif ai == "slide":
        dx = f"-pow({pin},3)*W*0.15"
    if ao == "sink":
        dy = f"({dy})+pow({pout},3)*H*0.06"
    elif ao == "slide":
        dx = f"({dx})+pow({pout},3)*W*0.15"
    scale = None
    if ai == "pop" or ao == "pop":
        si = f"(1-0.4*pow({pin},3))" if ai == "pop" else "1"
        so = f"(1-0.4*pow({pout},3))" if ao == "pop" else "1"
        scale = f"{si}*{so}"
    if ai == "blur":
        fl.append(f"gblur=sigma=12:enable='lt(t,{S + a:.3f})'")
    return {"dx": dx, "dy": dy, "filters": fl, "scale": scale}
