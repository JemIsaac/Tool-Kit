"""The Video Editor's viewer: shows the frame at the playhead in the project's shape, with text on top.

While playing, video frames come from Qt Multimedia and are framed (fit/fill, zoom, position, flip) and
overlaid with the text track live. When paused on a colour-graded clip, an exact frame rendered by ffmpeg
is shown instead, so what you see is what exports. Text can be dragged around right in the viewer.
"""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPixmap, QTransform
from PySide6.QtWidgets import QSizePolicy, QWidget

from ... import editor as ed
from ... import textstyle


class Viewer(QWidget):
    text_moved = Signal()           # a text was dragged to a new place (one undo step)

    def __init__(self, owner) -> None:
        super().__init__()
        self.o = owner
        self.setMinimumSize(240, 140)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.frame: QImage | None = None          # latest video frame
        self.frame_key = None                     # which clip it belongs to
        self.graded: QPixmap | None = None        # exact ffmpeg frame (paused)
        self.graded_key = None
        self.orig: QPixmap | None = None           # same frame without its grade (Color page compare)
        self.compare = False
        self._stills: dict[str, QImage] = {}
        self._titles: dict[str, QImage] = {}
        self._drag = None
        self.setMouseTracking(True)

    # ---------------------------------------------------------------- inputs
    def set_frame(self, img: QImage, key) -> None:
        self.frame, self.frame_key = img, key
        self.update()

    def set_graded(self, pm: QPixmap | None, key=None, orig: QPixmap | None = None) -> None:
        self.graded, self.graded_key, self.orig = pm, key, orig
        self.update()

    def current_image(self) -> QImage | None:
        if self.graded is not None and not self.graded.isNull():
            return self.graded.toImage()
        return None

    def original_image(self) -> QImage | None:
        return self.orig.toImage() if self.orig is not None and not self.orig.isNull() else None

    def still(self, path: str) -> QImage:
        im = self._stills.get(path)
        if im is None:
            from PySide6.QtGui import QImageReader
            r = QImageReader(path)
            r.setAutoTransform(True)
            sz = r.size()
            if sz.isValid() and max(sz.width(), sz.height()) > 2200:
                r.setScaledSize(sz.scaled(2200, 2200, Qt.KeepAspectRatio))
            im = r.read()
            if len(self._stills) > 40:
                self._stills.clear()
            self._stills[path] = im
        return im

    # ---------------------------------------------------------------- geometry
    def canvas(self) -> QRectF:
        W, H = ed.canvas_size(self.o.p)
        avail = QRectF(self.rect()).adjusted(8, 8, -8, -8)
        s = min(avail.width() / W, avail.height() / H)
        cw, ch = W * s, H * s
        return QRectF(avail.center().x() - cw / 2, avail.center().y() - ch / 2, cw, ch)

    # ---------------------------------------------------------------- painting
    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#0b0c0f"))
        cv = self.canvas()
        p.fillRect(cv, QColor("#000000"))
        p.setRenderHint(QPainter.SmoothPixmapTransform, not self.o.playing)
        p.setRenderHint(QPainter.Antialiasing)
        p.save()
        p.setClipRect(cv)
        clips = self.o.p["clips"]
        i, _src = ed.clip_at(clips, self.o.pos)
        if i >= 0 and self.o.pos <= ed.total_length(clips) + 1e-6:
            c = clips[i]
            key = self.o.grade_key(c)
            if not self.o.playing and self.graded is not None and self.graded_key == key:
                p.drawPixmap(cv.toRect(), self.graded)
                if self.compare and self.orig is not None:            # before | after
                    half = QRectF(cv.left(), cv.top(), cv.width() / 2, cv.height())
                    p.save()
                    p.setClipRect(half)
                    p.drawPixmap(cv.toRect(), self.orig)
                    p.restore()
                    p.setPen(QPen(QColor("#ffffff"), 1.5))
                    p.drawLine(QPointF(cv.center().x(), cv.top()), QPointF(cv.center().x(), cv.bottom()))
                    p.drawText(QRectF(cv.left() + 8, cv.top() + 6, 120, 18), Qt.AlignLeft, "Before")
                    p.drawText(QRectF(cv.right() - 128, cv.top() + 6, 120, 18), Qt.AlignRight, "After")
            else:
                self._draw_clip(p, c, cv)
        p.restore()
        self._draw_texts(p, cv)
        # outline of the frame
        p.setPen(QPen(QColor("#2a2f38"), 1))
        p.setBrush(Qt.NoBrush)
        p.drawRect(cv.adjusted(-0.5, -0.5, 0.5, 0.5))
        p.end()

    def _source(self, c: dict) -> QImage | None:
        if c["kind"] == "image":
            return self.still(c["path"])
        if c["kind"] == "title":
            W, H = ed.canvas_size(self.o.p, 720)
            k = f"{c['id']}|{c.get('text')}|{c.get('bg')}|{sorted((c.get('style') or {}).items())}|{W}x{H}"
            im = self._titles.get(k)
            if im is None:
                if len(self._titles) > 30:
                    self._titles.clear()
                im = textstyle.render(c.get("text") or " ", c.get("style") or textstyle.style_from("title"),
                                      W, H, bg=c.get("bg") or "#14213d")
                self._titles[k] = im
            return im
        if self.frame is not None and self.frame_key == c["path"]:
            return self.frame
        th = self.o.thumb(c["path"])
        return th.toImage() if th is not None and not th.isNull() else None

    def _draw_clip(self, p: QPainter, c: dict, cv: QRectF) -> None:
        src = self._source(c)
        if src is None or src.isNull():
            return
        if c["kind"] == "title":
            p.drawImage(cv, src)
            return
        rot = int(c.get("rotate", 0)) % 360
        t = QTransform()
        if rot:
            t.rotate(rot)
        if c.get("flip_h") or c.get("flip_v"):
            t.scale(-1 if c.get("flip_h") else 1, -1 if c.get("flip_v") else 1)
        img = src.transformed(t) if not t.isIdentity() else src
        iw, ih = img.width(), img.height()
        if iw <= 0 or ih <= 0:
            return
        s = self.o.p["settings"]
        bg = s.get("bg", "blur")
        if bg == "blur":
            small = img.scaled(24, 24, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
            fs = max(cv.width() / small.width(), cv.height() / small.height())
            bw, bh = small.width() * fs, small.height() * fs
            p.save()
            p.setRenderHint(QPainter.SmoothPixmapTransform, True)
            p.drawImage(QRectF(cv.center().x() - bw / 2, cv.center().y() - bh / 2, bw, bh), small)
            p.fillRect(cv, QColor(0, 0, 0, 40))
            p.restore()
        elif bg == "color":
            p.fillRect(cv, QColor(s.get("bg_color", "#000000")))
        fit = c.get("fit", "fit")
        k = (max if fit == "fill" else min)(cv.width() / iw, cv.height() / ih) * float(c.get("scale", 1.0) or 1)
        w, h = iw * k, ih * k
        x = cv.center().x() - w / 2 + float(c.get("pos_x", 0) or 0) * cv.width()
        y = cv.center().y() - h / 2 + float(c.get("pos_y", 0) or 0) * cv.height()
        p.drawImage(QRectF(x, y, w, h), img)

    def _active_texts(self):
        if self.o.track_state().get("text"):
            return []
        t = self.o.pos
        return [x for x in self.o.p["texts"] if x["start"] <= t < x["start"] + x["dur"]]

    def _draw_texts(self, p: QPainter, cv: QRectF) -> None:
        W, H = ed.canvas_size(self.o.p)
        k = cv.width() / W
        for tx in self._active_texts():
            st = textstyle.anim_state(tx.get("style"), self.o.pos - tx["start"], tx["dur"], W, H)
            p.save()
            p.setClipRect(cv)
            p.translate(cv.left(), cv.top())
            p.scale(k, k)
            area = textstyle.draw(p, tx["text"], tx.get("style"), W, H, st["chars"], st["opacity"], st["dx"],
                                  st["dy"], st["scale"])
            if tx["id"] in self.o.sel:
                p.setPen(QPen(QColor("#ffc531"), 2 / k, Qt.DashLine))
                p.setBrush(Qt.NoBrush)
                p.drawRect(area)
            p.restore()

    # ---------------------------------------------------------------- dragging text in the viewer
    def _text_at(self, pos: QPointF):
        cv = self.canvas()
        W, H = ed.canvas_size(self.o.p)
        k = cv.width() / W
        fx, fy = (pos.x() - cv.left()) / k, (pos.y() - cv.top()) / k
        for tx in reversed(self._active_texts()):
            _f, _l, _r, block, box, _fm = textstyle.layout(tx["text"], tx.get("style"), W, H)
            if box.united(block).adjusted(-10, -10, 10, 10).contains(QPointF(fx, fy)):
                return tx
        return None

    def mousePressEvent(self, e) -> None:
        tx = self._text_at(e.position())
        if tx is None:
            return
        self.o.select([tx["id"]])
        self.o.snapshot()
        st = tx.setdefault("style", textstyle.style_from("title"))
        self._drag = (tx, e.position(), float(st.get("x", 0.5)), float(st.get("y", 0.5)))

    def mouseMoveEvent(self, e) -> None:
        if self._drag is None:
            self.setCursor(Qt.SizeAllCursor if self._text_at(e.position()) else Qt.ArrowCursor)
            return
        tx, p0, x0, y0 = self._drag
        cv = self.canvas()
        nx = x0 + (e.position().x() - p0.x()) / cv.width()
        ny = y0 + (e.position().y() - p0.y()) / cv.height()
        if abs(nx - 0.5) < 0.012 and tx["style"].get("align", "center") == "center":
            nx = 0.5                                     # snap to the centre line
        if abs(ny - 0.5) < 0.012:
            ny = 0.5
        tx["style"]["x"], tx["style"]["y"] = max(-0.2, min(1.2, nx)), max(-0.2, min(1.2, ny))
        tx["style"].pop("pos", None)
        self.update()

    def mouseReleaseEvent(self, e) -> None:
        if self._drag is not None:
            self._drag = None
            self.text_moved.emit()
