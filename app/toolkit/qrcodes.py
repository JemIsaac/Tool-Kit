"""QR code generation (segno) with optional centre logo and caption (Pillow)."""
from __future__ import annotations

import io
from pathlib import Path

import segno
from segno import helpers

from .proc import ToolError


def payload(kind: str, f: dict) -> str:
    """Build the text that goes inside the QR code."""
    g = lambda k: (f.get(k) or "").strip()  # noqa: E731
    if kind == "link":
        url = g("url")
        if url and "://" not in url and "." in url:
            url = "https://" + url
        if not url:
            raise ToolError("Type or paste a link first.")
        return url
    if kind == "text":
        if not g("text"):
            raise ToolError("Type some text first.")
        return g("text")
    if kind == "wifi":
        if not g("ssid"):
            raise ToolError("Enter the Wi-Fi network name.")
        sec = f.get("security") or "WPA"
        return helpers.make_wifi_data(ssid=g("ssid"), password=g("password") or None,
                                      security=None if sec == "nopass" else sec, hidden=bool(f.get("hidden")))
    if kind == "email":
        if not g("to"):
            raise ToolError("Enter an email address.")
        return helpers.make_make_email_data(to=g("to"), subject=g("subject") or None, body=g("body") or None)
    if kind == "contact":
        name = g("name")
        if not name:
            raise ToolError("Enter a name for the contact card.")
        parts = name.split()
        vname = f"{parts[-1]};{' '.join(parts[:-1])}" if len(parts) > 1 else name
        return helpers.make_vcard_data(vname, name, email=g("email") or None, phone=g("phone") or None,
                                       org=g("org") or None, url=g("web") or None)
    raise ToolError("Unknown QR type")


def _font(size: int):
    from PIL import ImageFont
    for f in ("segoeuisb.ttf", "segoeui.ttf", "arialbd.ttf", "arial.ttf", "DejaVuSans-Bold.ttf"):
        try:
            return ImageFont.truetype(f, size)
        except OSError:
            continue
    return ImageFont.load_default()


def render(data: str, size: int = 1200, dark: str = "#000000", light: str = "#ffffff",
           logo: str | None = None, caption: str = ""):
    """Returns a PIL image of the finished QR code."""
    from PIL import Image, ImageDraw
    qr = segno.make(data, error="h" if logo else "m", micro=False)
    buf = io.BytesIO()
    modules = qr.symbol_size(scale=1, border=4)[0]
    scale = max(1, size // modules)
    qr.save(buf, kind="png", scale=scale, border=4, dark=dark, light=light)
    buf.seek(0)
    im = Image.open(buf).convert("RGB")
    if im.width != size:
        im = im.resize((size, size), Image.NEAREST)
    if logo:
        try:
            lg = Image.open(logo).convert("RGBA")
        except Exception as e:  # noqa
            raise ToolError(f"Couldn't open the logo: {e}")
        box = int(size * 0.22)
        lg.thumbnail((box, box), Image.LANCZOS)
        pad = int(size * 0.02)
        plate = Image.new("RGBA", (lg.width + pad * 2, lg.height + pad * 2), (0, 0, 0, 0))
        ImageDraw.Draw(plate).rounded_rectangle([0, 0, plate.width - 1, plate.height - 1], radius=pad, fill=light)
        plate.alpha_composite(lg, (pad, pad))
        im.paste(plate, ((size - plate.width) // 2, (size - plate.height) // 2), plate)
    if caption.strip():
        d = ImageDraw.Draw(im)
        lines = caption.strip().split("\n")
        fs = max(14, size // 16)
        while True:                      # shrink the text until every line fits
            font = _font(fs)
            boxes = [d.textbbox((0, 0), ln, font=font) for ln in lines]
            if max(b[2] - b[0] for b in boxes) <= size * 0.88 or fs <= 12:
                break
            fs -= 2
        line_h = max(b[3] - b[1] for b in boxes)
        extra = int(line_h * (len(lines) * 1.35) + size * 0.03)
        canvas = Image.new("RGB", (size, size + extra), light)
        canvas.paste(im, (0, 0))
        d = ImageDraw.Draw(canvas)
        y = size - int(size * 0.02)
        for ln, b in zip(lines, boxes):
            d.text(((size - (b[2] - b[0])) / 2 - b[0], y - b[1]), ln, font=font, fill=dark)
            y += int(line_h * 1.35)
        im = canvas
    return im


def save_png(img, path: Path) -> Path:
    img.save(str(path), "PNG", optimize=True)
    return path


def save_svg(data: str, path: Path, dark: str, light: str) -> Path:
    segno.make(data, error="m", micro=False).save(str(path), kind="svg", scale=10, border=4, dark=dark,
                                                  light=light)
    return path
