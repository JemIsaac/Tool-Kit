"""Colour tools for the Color and Photo pages: video scopes, Lift/Gamma/Gain/Offset wheels, custom curves,
and an automatic balance. Scopes are worked out with numpy from the exact (ffmpeg-rendered) frame."""
from __future__ import annotations

import math

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QConicalGradient, QImage, QPainter, QPainterPath, QPen, QRadialGradient
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QSizePolicy, QSlider, QVBoxLayout, QWidget

SCOPES = [("waveform", "Waveform"), ("parade", "Parade"), ("vectorscope", "Vectorscope"), ("histogram", "Histogram")]


def qimage_rgb(img: QImage, max_w: int = 480) -> np.ndarray:
    """H x W x 3 uint8 array from a QImage (scaled down for speed)."""
    if img.width() > max_w:
        img = img.scaledToWidth(max_w, Qt.FastTransformation)
    img = img.convertToFormat(QImage.Format_RGB888)
    w, h, bpl = img.width(), img.height(), img.bytesPerLine()
    a = np.frombuffer(img.constBits(), np.uint8, bpl * h).reshape(h, bpl)[:, :w * 3]
    return a.reshape(h, w, 3).copy()


def _to_qimage(a: np.ndarray) -> QImage:
    a = np.ascontiguousarray(a.astype(np.uint8))
    h, w = a.shape[:2]
    return QImage(a.data, w, h, w * 3, QImage.Format_RGB888).copy()


def render_scope(kind: str, rgb: np.ndarray, W: int = 360, H: int = 220) -> QImage:
    out = np.zeros((H, W, 3), np.float32)
    if rgb is None or rgb.size == 0:
        return _to_qimage(out)
    h, w = rgb.shape[:2]
    if kind in ("waveform", "parade"):
        chans = [(0.2126 * rgb[..., 0] + 0.7152 * rgb[..., 1] + 0.0722 * rgb[..., 2], (0.75, 1.0, 0.8))] \
            if kind == "waveform" else [(rgb[..., i].astype(np.float32), col) for i, col in
                                        enumerate(((1, .25, .25), (.3, 1, .3), (.35, .5, 1)))]
        n = len(chans)
        cw = W // n
        for k, (ch, col) in enumerate(chans):
            xs = (np.arange(w) * cw // w).astype(np.int32)
            ys = (H - 1 - ch.astype(np.int32) * (H - 1) // 255)
            acc = np.zeros((H, cw), np.float32)
            np.add.at(acc, (ys.ravel(), np.broadcast_to(xs, ch.shape).ravel()), 1)
            acc = np.clip(acc / (h / H * 0.9 + 1e-6), 0, 1) ** 0.55
            for i in range(3):
                out[:, k * cw:(k + 1) * cw, i] += acc * col[i]
        for lv in (0, 25, 50, 75, 100):                       # graticule
            y = int((1 - lv / 100) * (H - 1))
            out[y, :, :] = np.maximum(out[y, :, :], 0.18)
    elif kind == "vectorscope":
        r, g, b = (rgb[..., i].astype(np.float32) / 255 for i in range(3))
        y = 0.2126 * r + 0.7152 * g + 0.0722 * b
        cb, cr = (b - y) / 1.8556, (r - y) / 1.5748
        S = min(W, H)
        ox, oy = (W - S) // 2, (H - S) // 2
        xs = np.clip(((cb * 1.6 + 0.5) * (S - 1)).astype(np.int32), 0, S - 1)
        ys = np.clip(((0.5 - cr * 1.6) * (S - 1)).astype(np.int32), 0, S - 1)
        acc = np.zeros((S, S), np.float32)
        np.add.at(acc, (ys.ravel(), xs.ravel()), 1)
        acc = np.clip(acc / (acc.max() * 0.08 + 1e-6), 0, 1) ** 0.6
        out[oy:oy + S, ox:ox + S, :] = acc[..., None] * np.array([0.8, 1.0, 0.85])
    else:                                                    # histogram
        for i, col in enumerate(((1, .3, .3), (.3, 1, .3), (.4, .55, 1))):
            hist = np.bincount(rgb[..., i].ravel(), minlength=256).astype(np.float32)
            hist = hist / (hist.max() + 1e-6)
            xs = (np.arange(256) * (W - 1) // 255)
            for x0, v in zip(xs, hist):
                top = int(H - 1 - v * (H - 6))
                out[top:H, x0:x0 + max(1, W // 256 + 1), :] += np.array(col) * 0.45
    return _to_qimage(np.clip(out * 255, 0, 255))


class ScopeView(QWidget):
    def __init__(self) -> None:
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        self.kind = QComboBox()
        for k, t in SCOPES:
            self.kind.addItem(t, k)
        self.kind.currentIndexChanged.connect(lambda _: self._redraw())
        lay.addWidget(self.kind)
        self.view = QLabel()
        self.view.setAlignment(Qt.AlignCenter)
        self.view.setMinimumSize(200, 140)
        self.view.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.view.setStyleSheet("background: #050607; border-radius: 6px;")
        lay.addWidget(self.view, 1)
        self.rgb = None

    def set_image(self, img: QImage | None) -> None:
        self.rgb = qimage_rgb(img) if img is not None and not img.isNull() else None
        self._redraw()

    def _redraw(self) -> None:
        from PySide6.QtGui import QPixmap
        W, H = max(200, self.view.width()), max(120, self.view.height())
        im = render_scope(self.kind.currentData(), self.rgb, W, H)
        if self.kind.currentData() == "vectorscope":
            p = QPainter(im)
            p.setRenderHint(QPainter.Antialiasing)
            S = min(W, H)
            c = QPointF(W / 2, H / 2)
            p.setPen(QPen(QColor(255, 255, 255, 50), 1))
            p.drawEllipse(c, S / 2 - 2, S / 2 - 2)
            p.drawLine(QPointF(c.x(), c.y() - S / 2), QPointF(c.x(), c.y() + S / 2))
            p.drawLine(QPointF(c.x() - S / 2, c.y()), QPointF(c.x() + S / 2, c.y()))
            # skin tone line (about 123 degrees)
            p.setPen(QPen(QColor(255, 200, 150, 90), 1, Qt.DashLine))
            a = math.radians(123)
            p.drawLine(c, QPointF(c.x() + math.cos(a) * S / 2, c.y() - math.sin(a) * S / 2))
            for name, (r, g, b) in (("R", (1, 0, 0)), ("G", (0, 1, 0)), ("B", (0, 0, 1)), ("Cy", (0, 1, 1)),
                                    ("Mg", (1, 0, 1)), ("Yl", (1, 1, 0))):
                y = 0.2126 * r + 0.7152 * g + 0.0722 * b
                cb, cr = (b - y) / 1.8556 * 1.6 * 0.75, (r - y) / 1.5748 * 1.6 * 0.75
                pt = QPointF(c.x() + cb * S, c.y() - cr * S)
                p.setPen(QColor(255, 255, 255, 120))
                p.drawRect(QRectF(pt.x() - 4, pt.y() - 4, 8, 8))
                p.drawText(pt + QPointF(6, -4), name)
            p.end()
        self.view.setPixmap(QPixmap.fromImage(im))

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        self._redraw()


# ======================================================================== colour wheels
def rgb_from_vector(x: float, y: float) -> tuple[float, float, float]:
    """A puck position (-1..1 in the colour plane) to r, g, b balance offsets that keep brightness."""
    cb, cr = x * 0.5, y * 0.5
    r = 1.5748 * cr
    g = -0.1873 * cb - 0.4681 * cr
    b = 1.8556 * cb
    return r, g, b


def vector_from_rgb(r: float, g: float, b: float) -> tuple[float, float]:
    y = 0.2126 * r + 0.7152 * g + 0.0722 * b
    return (b - y) / 1.8556 / 0.5, (r - y) / 1.5748 / 0.5


class ColorWheel(QWidget):
    """Resolve-style balance wheel with a master ring slider below: drag the puck to tint shadows /
    midtones / highlights, drag the slider for brightness. Double-click to reset."""
    changed = Signal(dict)      # live
    committed = Signal(dict)

    def __init__(self, title: str, scale: float = 0.25) -> None:
        super().__init__()
        self.title = title
        self.scale = scale                  # how strong a full push of the puck is
        self.vals = {"r": 0.0, "g": 0.0, "b": 0.0, "y": 0.0}
        self._drag = False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2)
        t = QLabel(title)
        t.setAlignment(Qt.AlignCenter)
        t.setStyleSheet("color: #c9ced8; font-weight: 600;")
        lay.addWidget(t)
        self.area = QWidget()
        self.area.setMinimumSize(110, 110)
        self.area.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        lay.addWidget(self.area, 1)
        self.master = QSlider(Qt.Horizontal)
        self.master.setRange(-100, 100)
        self.master.valueChanged.connect(self._master)
        self.master.sliderReleased.connect(lambda: self.committed.emit(dict(self.vals)))
        lay.addWidget(self.master)
        self.nums = QLabel()
        self.nums.setAlignment(Qt.AlignCenter)
        self.nums.setStyleSheet("font-family: Consolas, monospace; font-size: 8pt; color: #8b93a1;")
        lay.addWidget(self.nums)
        self.area.paintEvent = self._paint
        self.area.mousePressEvent = self._press
        self.area.mouseMoveEvent = self._move
        self.area.mouseReleaseEvent = self._release
        self.area.mouseDoubleClickEvent = lambda e: self.reset()
        self._sync_nums()

    def set_values(self, v: dict | None) -> None:
        v = v or {}
        self.vals = {k: float(v.get(k, 0) or 0) for k in "rgby"}
        self.master.blockSignals(True)
        self.master.setValue(int(round(self.vals["y"] * 100)))
        self.master.blockSignals(False)
        self._sync_nums()
        self.area.update()

    def reset(self) -> None:
        self.set_values({})
        self.committed.emit(dict(self.vals))

    def _sync_nums(self) -> None:
        v = self.vals
        self.nums.setText(f"Y {v['y']:+.2f}  R {v['r']:+.2f}  G {v['g']:+.2f}  B {v['b']:+.2f}")

    def _geom(self):
        r = min(self.area.width(), self.area.height()) / 2 - 6
        return QPointF(self.area.width() / 2, self.area.height() / 2), r

    def _paint(self, e) -> None:
        p = QPainter(self.area)
        p.setRenderHint(QPainter.Antialiasing)
        c, r = self._geom()
        cg = QConicalGradient(c, 0)
        for k in range(13):
            a = k / 12
            col = QColor.fromHsvF((0.25 - a + 1) % 1.0, 0.75, 0.85)
            cg.setColorAt(a, col)
        p.setPen(Qt.NoPen)
        p.setBrush(cg)
        p.drawEllipse(c, r, r)
        rg = QRadialGradient(c, r)
        rg.setColorAt(0, QColor(30, 32, 38, 255))
        rg.setColorAt(0.82, QColor(30, 32, 38, 235))
        rg.setColorAt(1, QColor(30, 32, 38, 0))
        p.setBrush(rg)
        p.drawEllipse(c, r - 3, r - 3)
        p.setPen(QPen(QColor(255, 255, 255, 40), 1))
        p.drawLine(QPointF(c.x() - r, c.y()), QPointF(c.x() + r, c.y()))
        p.drawLine(QPointF(c.x(), c.y() - r), QPointF(c.x(), c.y() + r))
        x, y = vector_from_rgb(self.vals["r"], self.vals["g"], self.vals["b"])
        k = (r - 8) / self.scale
        pt = QPointF(c.x() + x * k, c.y() - y * k)
        p.setPen(QPen(QColor("#ffffff"), 2))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(pt, 6, 6)
        p.end()

    def _set_from(self, pos) -> None:
        c, r = self._geom()
        k = (r - 8) / self.scale
        x, y = (pos.x() - c.x()) / k, -(pos.y() - c.y()) / k
        d = math.hypot(x, y)
        if d > self.scale:
            x, y = x / d * self.scale, y / d * self.scale
        rr, gg, bb = rgb_from_vector(x, y)
        self.vals.update(r=rr, g=gg, b=bb)
        self._sync_nums()
        self.area.update()
        self.changed.emit(dict(self.vals))

    def _press(self, e) -> None:
        self._drag = True
        self._origin = e.position()
        self._start = dict(self.vals)

    def _move(self, e) -> None:
        if not self._drag:
            return
        # relative, fine-grained dragging (like a trackball)
        c, r = self._geom()
        k = (r - 8) / self.scale
        x0, y0 = vector_from_rgb(self._start["r"], self._start["g"], self._start["b"])
        fine = 0.35 if e.modifiers() & Qt.ShiftModifier else 1.0
        dx, dy = (e.position().x() - self._origin.x()) * fine, (e.position().y() - self._origin.y()) * fine
        self._set_from(QPointF(c.x() + x0 * k + dx, c.y() - y0 * k + dy))

    def _release(self, e) -> None:
        if self._drag:
            self._drag = False
            self.committed.emit(dict(self.vals))

    def _master(self, v: int) -> None:
        self.vals["y"] = v / 100
        self._sync_nums()
        self.changed.emit(dict(self.vals))
        if not self.master.isSliderDown():
            self.committed.emit(dict(self.vals))


# ======================================================================== custom curves
class CurveEditor(QWidget):
    """Custom curves (Y, R, G, B): click to add a point, drag to move, right-click or double-click a point
    to remove it."""
    committed = Signal(dict)

    COLORS = {"y": "#dfe3ea", "r": "#ff5a5f", "g": "#3ccf8e", "b": "#4c8dff"}

    def __init__(self) -> None:
        super().__init__()
        self.setMinimumSize(200, 160)
        self.curves = {k: [[0.0, 0.0], [1.0, 1.0]] for k in "yrgb"}
        self.ch = "y"
        self._drag = None
        self.hist = None

    def set_curves(self, c: dict | None) -> None:
        self.curves = {k: [list(p) for p in ((c or {}).get(k) or [[0.0, 0.0], [1.0, 1.0]])] for k in "yrgb"}
        self.update()

    def set_channel(self, ch: str) -> None:
        self.ch = ch
        self.update()

    def _rect(self) -> QRectF:
        s = min(self.width(), self.height()) - 12
        return QRectF((self.width() - s) / 2, 6, s, s)

    def _to_px(self, x, y):
        r = self._rect()
        return QPointF(r.left() + x * r.width(), r.bottom() - y * r.height())

    def _from_px(self, pos):
        r = self._rect()
        return (min(1.0, max(0.0, (pos.x() - r.left()) / r.width())),
                min(1.0, max(0.0, (r.bottom() - pos.y()) / r.height())))

    @staticmethod
    def interp(pts, n: int = 64):
        pts = sorted(pts)
        xs = np.array([p[0] for p in pts])
        ys = np.array([p[1] for p in pts])
        t = np.linspace(0, 1, n)
        return t, np.interp(t, xs, ys)

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = self._rect()
        p.fillRect(r, QColor("#0d0f12"))
        if self.hist is not None:
            h = self.hist / (self.hist.max() + 1e-6)
            path = QPainterPath(QPointF(r.left(), r.bottom()))
            for i, v in enumerate(h):
                path.lineTo(r.left() + i / (len(h) - 1) * r.width(), r.bottom() - v * r.height() * 0.9)
            path.lineTo(r.right(), r.bottom())
            p.fillPath(path, QColor(255, 255, 255, 22))
        p.setPen(QPen(QColor(255, 255, 255, 25), 1))
        for k in range(1, 4):
            p.drawLine(QPointF(r.left() + r.width() * k / 4, r.top()), QPointF(r.left() + r.width() * k / 4, r.bottom()))
            p.drawLine(QPointF(r.left(), r.top() + r.height() * k / 4), QPointF(r.right(), r.top() + r.height() * k / 4))
        p.drawLine(r.bottomLeft(), r.topRight())
        for ch in "yrgb":
            if ch == self.ch:
                continue
            pts = self.curves[ch]
            if pts != [[0.0, 0.0], [1.0, 1.0]]:
                self._draw_curve(p, ch, 1, 70)
        self._draw_curve(p, self.ch, 2, 255)
        for x, y in self.curves[self.ch]:
            p.setBrush(QColor(self.COLORS[self.ch]))
            p.setPen(QPen(QColor("#000000"), 1))
            p.drawEllipse(self._to_px(x, y), 4.5, 4.5)
        p.end()

    def _draw_curve(self, p, ch, w, alpha):
        t, v = self.interp(self.curves[ch])
        col = QColor(self.COLORS[ch])
        col.setAlpha(alpha)
        p.setPen(QPen(col, w))
        path = QPainterPath(self._to_px(t[0], v[0]))
        for x, y in zip(t[1:], v[1:]):
            path.lineTo(self._to_px(x, y))
        p.drawPath(path)

    def _hit(self, pos):
        for i, (x, y) in enumerate(self.curves[self.ch]):
            q = self._to_px(x, y)
            if abs(q.x() - pos.x()) < 8 and abs(q.y() - pos.y()) < 8:
                return i
        return None

    def mousePressEvent(self, e) -> None:
        i = self._hit(e.position())
        pts = self.curves[self.ch]
        if e.button() == Qt.RightButton:
            if i is not None and 0 < i < len(pts) - 1:
                pts.pop(i)
                self.update()
                self.committed.emit(self.curves)
            return
        if i is None:
            x, y = self._from_px(e.position())
            pts.append([x, y])
            pts.sort()
            i = pts.index([x, y])
        self._drag = i

    def mouseMoveEvent(self, e) -> None:
        if self._drag is None:
            return
        pts = self.curves[self.ch]
        x, y = self._from_px(e.position())
        i = self._drag
        if i == 0:
            x = 0.0
        elif i == len(pts) - 1:
            x = 1.0
        else:
            x = min(max(x, pts[i - 1][0] + 0.01), pts[i + 1][0] - 0.01)
        pts[i] = [x, y]
        self.update()

    def mouseReleaseEvent(self, e) -> None:
        if self._drag is not None:
            self._drag = None
            self.committed.emit(self.curves)

    def mouseDoubleClickEvent(self, e) -> None:
        i = self._hit(e.position())
        pts = self.curves[self.ch]
        if i is not None and 0 < i < len(pts) - 1:
            pts.pop(i)
        elif i is None:
            self.curves[self.ch] = [[0.0, 0.0], [1.0, 1.0]]
        self.update()
        self.committed.emit(self.curves)


def auto_balance(img: QImage) -> dict:
    """Automatic colour: stretch each channel's black and white points (lift/gain) and neutralise casts."""
    a = qimage_rgb(img, 640).astype(np.float32) / 255
    lift, gain = {"y": 0.0}, {"y": 0.0}
    for i, ch in enumerate("rgb"):
        lo, hi = np.percentile(a[..., i], 0.5), np.percentile(a[..., i], 99.5)
        lo, hi = min(lo, 0.35), max(hi, lo + 0.3)
        L = -2 * lo / max(0.05, 1 - lo)
        G = 1 / max(0.05, hi + 0.5 * L * (1 - hi))
        lift[ch] = round(float(max(-1.0, min(1.0, L))), 3)
        gain[ch] = round(float(max(-0.9, min(1.5, G - 1))), 3)
    return {"lift": lift, "gain": gain}


def histogram_y(img: QImage) -> np.ndarray:
    a = qimage_rgb(img, 320)
    y = (0.2126 * a[..., 0] + 0.7152 * a[..., 1] + 0.0722 * a[..., 2]).astype(np.uint8)
    return np.bincount(y.ravel(), minlength=256).astype(np.float32)


class WheelRow(QWidget):
    """Lift · Gamma · Gain · Offset side by side."""
    committed = Signal(str, dict)
    changed = Signal(str, dict)

    def __init__(self) -> None:
        super().__init__()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)
        self.wheels = {}
        for key, title, sc in (("lift", "Lift", 0.25), ("gamma", "Gamma", 0.25), ("gain", "Gain", 0.3),
                               ("offset", "Offset", 0.2)):
            w = ColorWheel(title, sc)
            w.committed.connect(lambda v, key=key: self.committed.emit(key, v))
            w.changed.connect(lambda v, key=key: self.changed.emit(key, v))
            lay.addWidget(w)
            self.wheels[key] = w
