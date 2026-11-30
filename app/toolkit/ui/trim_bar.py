"""Apple-Photos-style trim bar: a filmstrip (or waveform) with yellow drag handles."""
from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QCursor, QFont, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QSizePolicy, QWidget

from ..engine import fmt_time
from .theme import TRIM_YELLOW

HANDLE_W = 16
LABEL_H = 22
STRIP_H = 64
MIN_SEL = 0.1


class TrimBar(QWidget):
    startChanged = Signal(float)
    endChanged = Signal(float)
    seekRequested = Signal(float)
    dragStarted = Signal(str)       # "start" | "end" | "playhead"
    dragFinished = Signal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.duration = 0.0
        self.start = 0.0
        self.end = 0.0
        self.position = 0.0
        self.frames: dict[int, QPixmap] = {}
        self.frame_count = 0
        self.peaks: list[float] = []
        self._drag: str | None = None
        self._grab_offset = 0.0
        self._hover: str | None = None
        self.setMinimumHeight(LABEL_H + STRIP_H + 6)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.PointingHandCursor)

    # ------------------------------------------------------------ data
    def set_duration(self, d: float) -> None:
        self.duration = max(0.0, d)
        self.start = 0.0
        self.end = self.duration
        self.update()

    def set_range(self, start: float, end: float) -> None:
        self.start = max(0.0, min(start, self.duration))
        self.end = max(self.start, min(end, self.duration))
        self.update()

    def set_position(self, p: float) -> None:
        self.position = max(0.0, min(p, self.duration))
        self.update()

    def set_frame_count(self, n: int) -> None:
        self.frame_count = n
        self.update()

    def set_frame(self, idx: int, pix: QPixmap) -> None:
        self.frames[idx] = pix
        self.update()

    def set_peaks(self, peaks: list[float]) -> None:
        self.peaks = peaks
        self.update()

    # ------------------------------------------------------------ geometry
    def _track(self) -> QRectF:
        return QRectF(HANDLE_W, LABEL_H, max(1.0, self.width() - 2 * HANDLE_W), STRIP_H)

    def t2x(self, t: float) -> float:
        tr = self._track()
        if self.duration <= 0:
            return tr.left()
        return tr.left() + tr.width() * (t / self.duration)

    def x2t(self, x: float) -> float:
        tr = self._track()
        if tr.width() <= 0:
            return 0.0
        return max(0.0, min(self.duration, (x - tr.left()) / tr.width() * self.duration))

    def _hit(self, x: float, y: float) -> str | None:
        xs, xe = self.t2x(self.start), self.t2x(self.end)
        if xs - HANDLE_W - 4 <= x <= xs + 4:
            return "start"
        if xe - 4 <= x <= xe + HANDLE_W + 4:
            return "end"
        if self._track().adjusted(-HANDLE_W, -LABEL_H, HANDLE_W, 0).contains(QPointF(x, y)):
            return "playhead"
        return None

    # ------------------------------------------------------------ mouse
    def mousePressEvent(self, e) -> None:
        if e.button() != Qt.LeftButton or self.duration <= 0:
            return
        x = e.position().x()
        hit = self._hit(x, e.position().y())
        if hit is None:
            return
        self._drag = hit
        if hit == "start":
            self._grab_offset = x - self.t2x(self.start)
        elif hit == "end":
            self._grab_offset = x - self.t2x(self.end)
        else:
            self._grab_offset = 0.0
        self.dragStarted.emit(hit)
        self._apply_drag(x)

    def mouseMoveEvent(self, e) -> None:
        x = e.position().x()
        if self._drag:
            self._apply_drag(x)
            return
        hit = self._hit(x, e.position().y())
        if hit != self._hover:
            self._hover = hit
            self.setCursor(QCursor(Qt.SizeHorCursor if hit in ("start", "end") else Qt.PointingHandCursor))
            self.update()

    def mouseReleaseEvent(self, e) -> None:
        if self._drag:
            d = self._drag
            self._drag = None
            self.dragFinished.emit(d)
            self.update()

    def leaveEvent(self, e) -> None:
        self._hover = None
        self.update()

    def _apply_drag(self, x: float) -> None:
        if self._drag == "start":
            t = self.x2t(x - self._grab_offset)
            t = min(t, self.end - MIN_SEL)
            self.start = max(0.0, t)
            self.position = self.start
            self.startChanged.emit(self.start)
            self.seekRequested.emit(self.start)
        elif self._drag == "end":
            t = self.x2t(x - self._grab_offset)
            t = max(t, self.start + MIN_SEL)
            self.end = min(self.duration, t)
            self.position = self.end
            self.endChanged.emit(self.end)
            self.seekRequested.emit(self.end)
        elif self._drag == "playhead":
            self.position = self.x2t(x)
            self.seekRequested.emit(self.position)
        self.update()

    def wheelEvent(self, e) -> None:
        # scroll to nudge the playhead (0.1s per notch, Shift = 1s)
        if self.duration <= 0:
            return
        step = 1.0 if e.modifiers() & Qt.ShiftModifier else 0.1
        delta = step if e.angleDelta().y() < 0 or e.angleDelta().x() > 0 else -step
        self.position = max(0.0, min(self.duration, self.position + delta))
        self.seekRequested.emit(self.position)
        self.update()

    # ------------------------------------------------------------ paint
    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        tr = self._track()
        radius = 6.0

        # background strip
        clip = QPainterPath()
        clip.addRoundedRect(tr, radius, radius)
        p.save()
        p.setClipPath(clip)
        p.fillRect(tr, QColor("#0d0f12"))
        if self.frame_count and self.frames:
            self._paint_filmstrip(p, tr)
        elif self.peaks:
            self._paint_waveform(p, tr)
        elif self.duration > 0:
            p.setPen(QColor("#5d6470"))
            p.drawText(tr, Qt.AlignCenter, "Loading preview…")

        # dim outside selection
        if self.duration > 0:
            xs, xe = self.t2x(self.start), self.t2x(self.end)
            dim = QColor(0, 0, 0, 165)
            p.fillRect(QRectF(tr.left(), tr.top(), xs - tr.left(), tr.height()), dim)
            p.fillRect(QRectF(xe, tr.top(), tr.right() - xe, tr.height()), dim)
        p.restore()

        if self.duration <= 0:
            return

        xs, xe = self.t2x(self.start), self.t2x(self.end)
        yellow = QColor(TRIM_YELLOW)
        frame = QRectF(xs - HANDLE_W, tr.top() - 2, (xe - xs) + 2 * HANDLE_W, tr.height() + 4)

        # yellow frame (rounded outer, with inner cut-out)
        outer = QPainterPath()
        outer.addRoundedRect(frame, 7, 7)
        inner = QPainterPath()
        inner.addRect(QRectF(xs, tr.top() + 1.5, max(0.0, xe - xs), tr.height() - 3))
        p.fillPath(outer.subtracted(inner), yellow)

        # chevrons on handles
        pen = QPen(QColor("#2b2410"), 2.4, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        p.setPen(pen)
        cy = tr.center().y()
        for cx, direction in ((xs - HANDLE_W / 2, -1), (xe + HANDLE_W / 2, 1)):
            p.drawPolyline([QPointF(cx - 2.5 * direction, cy - 6), QPointF(cx + 2.5 * direction, cy),
                            QPointF(cx - 2.5 * direction, cy + 6)])

        # playhead
        px = self.t2x(self.position)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(0, 0, 0, 120))
        p.drawRoundedRect(QRectF(px - 2.5, tr.top() - 5, 5, tr.height() + 10), 2.5, 2.5)
        p.setBrush(QColor("white"))
        p.drawRoundedRect(QRectF(px - 1.5, tr.top() - 4, 3, tr.height() + 8), 1.5, 1.5)

        # time labels above handles while dragging / hovering, else selection length
        f = QFont(self.font())
        f.setPointSizeF(8.5)
        f.setBold(True)
        p.setFont(f)
        show = self._drag or self._hover
        if show in ("start", "end"):
            t = self.start if show == "start" else self.end
            x = xs - HANDLE_W / 2 if show == "start" else xe + HANDLE_W / 2
            self._label(p, x, fmt_time(t), yellow, QColor("#2b2410"))
        elif show == "playhead" and self._drag:
            self._label(p, px, fmt_time(self.position), QColor("white"), QColor("#111"))
        p.end()

    def _label(self, p: QPainter, x: float, text: str, bg: QColor, fg: QColor) -> None:
        fm = p.fontMetrics()
        w = fm.horizontalAdvance(text) + 14
        h = LABEL_H - 5
        left = max(0.0, min(self.width() - w, x - w / 2))
        r = QRectF(left, 1, w, h)
        p.setPen(Qt.NoPen)
        p.setBrush(bg)
        p.drawRoundedRect(r, h / 2, h / 2)
        p.setPen(fg)
        p.drawText(r, Qt.AlignCenter, text)

    def _paint_filmstrip(self, p: QPainter, tr: QRectF) -> None:
        any_pix = next(iter(self.frames.values()))
        aspect = any_pix.width() / max(1, any_pix.height())
        tile_w = max(24.0, tr.height() * aspect)
        tiles = max(1, int(math.ceil(tr.width() / tile_w)))
        for i in range(tiles):
            x = tr.left() + i * tile_w
            # pick the frame closest to the time under the middle of this tile
            t_frac = min(1.0, (i * tile_w + tile_w / 2) / tr.width())
            idx = min(self.frame_count - 1, int(round(t_frac * (self.frame_count - 1))))
            pix = self.frames.get(idx)
            if pix is None:
                # nearest loaded frame
                loaded = sorted(self.frames, key=lambda k: abs(k - idx))
                pix = self.frames[loaded[0]] if loaded else None
            target = QRectF(x, tr.top(), tile_w, tr.height())
            if pix:
                p.drawPixmap(target, pix, QRectF(pix.rect()))
            p.fillRect(QRectF(x + tile_w - 1, tr.top(), 1, tr.height()), QColor(0, 0, 0, 90))

    def _paint_waveform(self, p: QPainter, tr: QRectF) -> None:
        n = len(self.peaks)
        bar = 3.0
        gap = 1.0
        count = max(1, int(tr.width() / (bar + gap)))
        mid = tr.center().y()
        p.setPen(Qt.NoPen)
        for i in range(count):
            frac = i / max(1, count - 1)
            # take max of the peaks under this bar
            a = int(frac * (n - 1))
            b = min(n, a + max(1, n // count))
            v = max(self.peaks[a:b] or [0.0])
            h = max(2.0, v * (tr.height() - 10))
            x = tr.left() + i * (bar + gap)
            t = frac * self.duration
            inside = self.start <= t <= self.end
            p.setBrush(QColor("#d9dde4") if inside else QColor("#59606c"))
            p.drawRoundedRect(QRectF(x, mid - h / 2, bar, h), 1.2, 1.2)
