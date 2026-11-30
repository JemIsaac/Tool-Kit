"""The Video Editor timeline: Text track (T1), Video track (V1) and Music track (A1).

Select tool (A): click to select (Ctrl/Shift for several), drag to move, drag edges to trim.
Blade tool (B): click anywhere on a clip to cut it there. Snapping (N) pulls edges to the playhead and to
other clips. Tracks grow with the panel, so dragging the divider above the timeline makes everything bigger.
"""
from __future__ import annotations

import copy

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import QSizePolicy, QWidget

from ... import editor as ed
from .. import icons
from ..theme import ACCENT, TRIM_YELLOW
from .library import LOOK_MIME, MEDIA_MIME, TEXT_MIME, TRANS_MIME
from .widgets import fmt_time

RULER = 26
HEAD = 70
EDGE = 7
CLIP_MIME = "application/x-toolkit-clips"
TEXT_COL, TEXT_EDGE = QColor("#3b2a5c"), QColor("#7f5fd0")


class Timeline(QWidget):
    seek = Signal(float)
    drag_out = Signal(list)

    def __init__(self, owner) -> None:
        super().__init__()
        self.o = owner
        self.pps = 60.0
        self.offset = 0.0
        self.setMinimumHeight(150)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setMouseTracking(True)
        self.setAcceptDrops(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self._drag = None
        self._insert = None
        self._drop = None            # (track, time) while something is dragged over
        self._snap_line = None
        self._fit_pending = True

    @property
    def p(self) -> dict:
        return self.o.p

    # ---------------------------------------------------------------- geometry
    def tracks(self) -> dict[str, tuple[float, float]]:
        avail = max(90.0, self.height() - RULER - 6)
        if getattr(self.o, "page", "edit") == "audio":       # Fairlight: big audio lanes
            th, vh = 22.0, max(36.0, min(60.0, avail * 0.18))
            mh = max(40.0, avail - th - vh - 8)
        else:
            th = max(24.0, min(70.0, avail * 0.22))
            mh = max(28.0, min(110.0, avail * 0.30))
            vh = max(40.0, avail - th - mh - 8)
        y = RULER + 2
        out = {"text": (y, th)}
        y += th + 4
        out["video"] = (y, vh)
        y += vh + 4
        out["music"] = (y, mh)
        return out

    def track_at(self, y: float) -> str | None:
        for k, (ty, th) in self.tracks().items():
            if ty - 2 <= y <= ty + th + 2:
                return k
        return None

    def t2x(self, t: float) -> float:
        return HEAD + 10 + (t - self.offset) * self.pps

    def x2t(self, x: float) -> float:
        return max(0.0, (x - HEAD - 10) / self.pps + self.offset)

    def clip_rects(self):
        y, h = self.tracks()["video"]
        return [(c, QRectF(self.t2x(s), y, ed.clip_len(c) * self.pps, h))
                for c, s in zip(self.p["clips"], ed.starts(self.p["clips"]))]

    def text_rects(self):
        y, h = self.tracks()["text"]
        return [(t, QRectF(self.t2x(t["start"]), y, t["dur"] * self.pps, h)) for t in self.p["texts"]]

    def music_rects(self):
        y, h = self.tracks()["music"]
        return [(m, QRectF(self.t2x(m["start"]), y, (m["out"] - m["in"]) * self.pps, h)) for m in self.p["music"]]

    def end_time(self) -> float:
        ends = [ed.total_length(self.p["clips"])]
        ends += [m["start"] + m["out"] - m["in"] for m in self.p["music"]]
        ends += [t["start"] + t["dur"] for t in self.p["texts"]]
        return max(ends)

    def fit(self) -> None:
        total = max(10.0, self.end_time())
        self.pps = max(2.0, (self.width() - HEAD - 40) / (total * 1.05))
        self.offset = 0.0
        self.update()
        self.o.sync_scroll()

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        if self._fit_pending and self.width() > 300:
            self._fit_pending = False
            self.fit()

    # ---------------------------------------------------------------- snapping
    def _snap_points(self, exclude=None) -> list[float]:
        pts = [0.0, self.o.pos]
        for c, s in zip(self.p["clips"], ed.starts(self.p["clips"])):
            if c is not exclude:
                pts += [s, s + ed.clip_len(c)]
        for t in self.p["texts"]:
            if t is not exclude:
                pts += [t["start"], t["start"] + t["dur"]]
        for m in self.p["music"]:
            if m is not exclude:
                pts += [m["start"], m["start"] + m["out"] - m["in"]]
        return pts

    def snap(self, t: float, exclude=None) -> float:
        self._snap_line = None
        if not self.o.snap_on:
            return t
        best, bd = t, 9.0 / self.pps
        for s in self._snap_points(exclude):
            if abs(s - t) < bd:
                best, bd = s, abs(s - t)
        if best != t:
            self._snap_line = best
        return best

    # ---------------------------------------------------------------- painting
    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), QColor("#121418"))
        tr = self.tracks()
        fps = float(self.p["settings"].get("fps", 30))
        f = QFont(self.font())
        f.setPixelSize(10)
        p.setFont(f)
        # track backgrounds
        for k, (y, h) in tr.items():
            p.fillRect(QRectF(HEAD, y, self.width() - HEAD, h), QColor("#17191e"))
        # ruler
        steps = [1 / fps, 2 / fps, 5 / fps, 10 / fps, 0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600]
        step = next((s for s in steps if s * self.pps >= 70), 600)
        p.setPen(QColor("#5d6470"))
        t = int(self.offset / step) * step
        while self.t2x(t) < self.width():
            x = self.t2x(t)
            if x >= HEAD:
                p.drawLine(QPointF(x, RULER - 7), QPointF(x, RULER))
                label = fmt_time(t, fps) if step < 1 else fmt_time(t).split(".")[0]
                p.drawText(QPointF(x + 3, RULER - 10), label)
                for k in range(1, 5):
                    xs = self.t2x(t + step * k / 5)
                    p.drawLine(QPointF(xs, RULER - 3), QPointF(xs, RULER))
            t += step
        sel = self.o.sel
        p.setClipRect(QRectF(HEAD, 0, self.width() - HEAD, self.height()))
        io = self.p.get("inout")
        if io:                                            # In/Out range (I and O)
            x0, x1 = self.t2x(io[0]), self.t2x(io[1])
            p.fillRect(QRectF(x0, 0, x1 - x0, RULER), QColor(76, 141, 255, 70))
            p.fillRect(QRectF(x0, RULER, x1 - x0, self.height() - RULER), QColor(76, 141, 255, 14))
            p.setPen(QPen(QColor("#4c8dff"), 2))
            p.drawLine(QPointF(x0, 0), QPointF(x0, RULER))
            p.drawLine(QPointF(x1, 0), QPointF(x1, RULER))
        for mk in self.p.get("markers") or []:            # markers (M)
            x = self.t2x(mk["t"])
            p.setBrush(QColor(mk.get("color", "#4c8dff")))
            p.setPen(Qt.NoPen)
            p.drawPolygon(QPolygonF([QPointF(x - 5, 2), QPointF(x + 5, 2), QPointF(x + 5, 9), QPointF(x, 14),
                                     QPointF(x - 5, 9)]))
        # ----- video clips
        if not self.p["clips"]:
            y, h = tr["video"]
            p.setPen(QColor("#4a515e"))
            p.drawText(QRectF(HEAD, y, self.width() - HEAD, h), Qt.AlignCenter,
                       "Drag videos and photos here from the Media panel")
        for i, (c, r) in enumerate(self.clip_rects()):
            if r.right() < HEAD or r.left() > self.width():
                continue
            path = QPainterPath()
            path.addRoundedRect(r.adjusted(1, 0, -1, 0), 6, 6)
            p.save()
            p.setClipPath(path)
            if c["kind"] == "title":
                p.fillRect(r, QColor(c.get("bg", "#14213d")))
                p.setPen(QColor("#ffffff"))
                p.drawText(r.adjusted(6, 0, -6, 0), Qt.AlignCenter | Qt.TextWordWrap, c.get("text", ""))
            else:
                p.fillRect(r, QColor("#20242c"))
                pm = self.o.thumb(c["path"])
                lab_h = 16
                if pm is not None and not pm.isNull():
                    th = pm.scaledToHeight(int(r.height() - lab_h), Qt.SmoothTransformation)
                    x = r.left()
                    while x < r.right():
                        p.drawPixmap(QPointF(x, r.top()), th)
                        x += max(20, th.width())
                p.fillRect(QRectF(r.left(), r.bottom() - lab_h, r.width(), lab_h), QColor(0, 0, 0, 170))
                p.setPen(QColor("#eceef2"))
                bits = [c["path"].replace("\\", "/").split("/")[-1].rsplit(".", 1)[0]]
                if c.get("speed", 1.0) != 1.0 and c["kind"] == "video":
                    bits.append(f"{c['speed']:g}×")
                if not ed.grade_is_neutral(c.get("grade"), c.get("look", "none")):
                    bits.append("◐")
                p.drawText(r.adjusted(5, 0, -5, -2), Qt.AlignBottom | Qt.AlignLeft,
                           p.fontMetrics().elidedText("  ".join(bits), Qt.ElideRight, int(r.width() - 44)))
                p.drawText(r.adjusted(5, 0, -5, -2), Qt.AlignBottom | Qt.AlignRight, fmt_time(ed.clip_len(c)))
                if c["kind"] == "video" and c.get("mute"):
                    p.drawPixmap(QPointF(r.right() - 18, r.top() + 3), icons.pixmap("mute", "#ffffff", 13))
            p.restore()
            on = c["id"] in sel
            p.setPen(QPen(QColor(TRIM_YELLOW if on else "#2c313a"), 2.5 if on else 1))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(r.adjusted(1, 0, -1, 0), 6, 6)
            if on:
                for hx in (r.left() + 1, r.right() - 5):
                    p.fillRect(QRectF(hx, r.top() + r.height() * 0.25, 4, r.height() * 0.5), QColor(TRIM_YELLOW))
            if i < len(self.p["clips"]) - 1 and c.get("trans", 0) > 0.04:
                tw = max(8.0, min(c["trans"], ed.max_trans(self.p["clips"], i)) * self.pps)
                cx = r.right() - tw / 2
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(255, 255, 255, 40))
                p.drawRoundedRect(QRectF(r.right() - tw, r.top() + 2, tw, r.height() - 4), 4, 4)
                p.setBrush(QColor(ACCENT))
                p.drawPolygon(QPolygonF([QPointF(cx - 6, r.top() + 4), QPointF(cx + 6, r.top() + 4),
                                         QPointF(cx, r.top() + 12)]))
        # ----- text items
        y, h = tr["text"]
        if not self.p["texts"]:
            p.setPen(QColor("#4a515e"))
            p.drawText(QRectF(HEAD, y, self.width() - HEAD, h), Qt.AlignCenter, "Text: drag a style here")
        for t, r in self.text_rects():
            on = t["id"] in sel
            p.setBrush(TEXT_COL)
            p.setPen(QPen(QColor(TRIM_YELLOW) if on else TEXT_EDGE, 2.5 if on else 1))
            p.drawRoundedRect(r.adjusted(1, 1, -1, -1), 5, 5)
            p.setPen(QColor("#e7dcff"))
            p.drawText(r.adjusted(6, 0, -6, 0), Qt.AlignVCenter | Qt.AlignLeft,
                       p.fontMetrics().elidedText("T  " + t["text"].replace("\n", " "), Qt.ElideRight,
                                                  int(r.width() - 12)))
        # ----- music
        y, h = tr["music"]
        if not self.p["music"]:
            p.setPen(QColor("#4a515e"))
            p.drawText(QRectF(HEAD, y, self.width() - HEAD, h), Qt.AlignCenter, "Music: drag a song here")
        for m, r in self.music_rects():
            on = m["id"] in sel
            p.setBrush(QColor("#1d4536" if not m.get("mute") else "#2a2f36"))
            p.setPen(QPen(QColor(TRIM_YELLOW if on else "#2f6b55"), 2.5 if on else 1))
            p.drawRoundedRect(r.adjusted(1, 1, -1, -1), 6, 6)
            wave = self.o.wave(m["path"])
            if wave:
                p.save()
                p.setClipRect(r.adjusted(2, 2, -2, -2))
                n = len(wave)
                sd = max(0.01, m["src_dur"])
                p.setPen(QPen(QColor("#58c79b"), 1))
                mid = r.center().y()
                x0 = max(r.left(), HEAD)
                x1 = min(r.right(), self.width())
                step = 2
                xx = x0
                while xx < x1:
                    st = m["in"] + (xx - r.left()) / self.pps
                    k = int(st / sd * n)
                    if 0 <= k < n:
                        a = wave[k] * (r.height() / 2 - 4) * min(1.0, float(m.get("volume", 0.8)) * 1.1)
                        p.drawLine(QPointF(xx, mid - a), QPointF(xx, mid + a))
                    xx += step
                p.restore()
            p.setPen(QColor("#d5f5e7"))
            p.drawText(r.adjusted(8, 3, -8, 0), Qt.AlignTop | Qt.AlignLeft,
                       p.fontMetrics().elidedText("♪ " + m["path"].replace("\\", "/").split("/")[-1],
                                                  Qt.ElideRight, int(r.width() - 16)))
        # reorder marker
        if self._insert is not None:
            s = ed.starts(self.p["clips"])
            t_ins = s[self._insert] if self._insert < len(s) else ed.total_length(self.p["clips"])
            vy, vh = tr["video"]
            p.fillRect(QRectF(self.t2x(t_ins) - 2, vy - 4, 4, vh + 8), QColor(ACCENT))
        # drop preview
        if self._drop:
            k, t_ = self._drop
            ty, th = tr.get(k, tr["video"])
            p.fillRect(QRectF(self.t2x(t_) - 2, ty - 2, 4, th + 4), QColor("#e879f9"))
        if self._snap_line is not None and self._drag:
            p.setPen(QPen(QColor("#e879f9"), 1, Qt.DashLine))
            x = self.t2x(self._snap_line)
            p.drawLine(QPointF(x, RULER), QPointF(x, self.height()))
        p.setClipping(False)
        # track headers
        p.fillRect(QRectF(0, 0, HEAD, self.height()), QColor("#16181d"))
        p.setPen(QColor("#2a2f38"))
        p.drawLine(QPointF(HEAD, 0), QPointF(HEAD, self.height()))
        hidden = self.o.track_state()
        for k, (yy, hh) in tr.items():
            name = {"text": "T1", "video": "V1", "music": "A1"}[k]
            sub = {"text": "Text", "video": "Video", "music": "Music"}[k]
            p.setPen(QColor("#c9ced8"))
            f.setBold(True)
            p.setFont(f)
            p.drawText(QRectF(8, yy + 2, HEAD - 10, 14), Qt.AlignLeft, name)
            f.setBold(False)
            p.setFont(f)
            p.setPen(QColor("#6b7380"))
            p.drawText(QRectF(8, yy + 15, HEAD - 10, 14), Qt.AlignLeft, sub)
            ic = {"text": "eye", "video": "volume", "music": "volume"}[k]
            off = hidden.get(k)
            if off:
                ic = "mute" if k != "text" else "eye"
            p.drawPixmap(QPointF(HEAD - 22, yy + 3), icons.pixmap(ic, "#ff6b6b" if off else "#7a8290", 14))
        # playhead
        x = self.t2x(self.o.pos)
        if x >= HEAD:
            p.setPen(QPen(QColor("#ff5a5f"), 1.6))
            p.drawLine(QPointF(x, 4), QPointF(x, self.height()))
            p.setBrush(QColor("#ff5a5f"))
            p.setPen(Qt.NoPen)
            p.drawPolygon(QPolygonF([QPointF(x - 6, 2), QPointF(x + 6, 2), QPointF(x + 6, 9), QPointF(x, 14),
                                     QPointF(x - 6, 9)]))
        p.end()

    # ---------------------------------------------------------------- hit testing
    def _hit(self, pos):
        x, y = pos.x(), pos.y()
        k = self.track_at(y)
        if x < HEAD:
            return ("header", k)
        sel = self.o.sel
        if k == "video":
            for c, r in self.clip_rects():
                if r.left() - 2 <= x <= r.right() + 2:
                    if c["id"] in sel:
                        if abs(x - r.left()) <= EDGE:
                            return "trim_l", c
                        if abs(x - r.right()) <= EDGE:
                            return "trim_r", c
                    return "clip", c
        elif k == "text":
            for t, r in reversed(self.text_rects()):
                if r.left() - 2 <= x <= r.right() + 2:
                    if abs(x - r.left()) <= EDGE:
                        return "ttrim_l", t
                    if abs(x - r.right()) <= EDGE:
                        return "ttrim_r", t
                    return "text", t
        elif k == "music":
            for m, r in self.music_rects():
                if r.left() - 2 <= x <= r.right() + 2:
                    if m["id"] in sel:
                        if abs(x - r.left()) <= EDGE:
                            return "mtrim_l", m
                        if abs(x - r.right()) <= EDGE:
                            return "mtrim_r", m
                    return "music", m
        return "empty", None

    def mouseMoveEvent(self, e) -> None:
        pos = e.position()
        if self._drag is None:
            kind, _ = self._hit(pos)
            if self.o.tool == "blade" and kind in ("clip", "trim_l", "trim_r", "text", "ttrim_l", "ttrim_r",
                                                   "music", "mtrim_l", "mtrim_r"):
                self.setCursor(Qt.SplitHCursor)
            else:
                self.setCursor(Qt.SizeHorCursor if "trim" in kind else
                               Qt.OpenHandCursor if kind in ("clip", "music", "text") else Qt.ArrowCursor)
            return
        mode, obj, x0, orig = self._drag
        dt = (pos.x() - x0) / self.pps
        if mode == "seek":
            self.seek.emit(self.snap(self.x2t(pos.x())) if self.o.snap_on else self.x2t(pos.x()))
            return
        if mode == "clip":
            if pos.y() < -12:
                self._drag = None
                self._insert = None
                self.update()
                self.drag_out.emit([obj["id"]] if obj["id"] not in self.o.sel else list(self.o.sel))
                return
            if abs(pos.x() - x0) > 6:
                t = self.x2t(pos.x())
                s = ed.starts(self.p["clips"])
                self._insert = sum(1 for k, st in enumerate(s) if st + ed.clip_len(self.p["clips"][k]) / 2 < t)
                self.update()
            return
        if mode in ("trim_l", "trim_r"):
            c = obj
            sp = float(c.get("speed", 1.0)) if c["kind"] == "video" else 1.0
            lim = c.get("src_dur", 3600.0)
            starts = ed.starts(self.p["clips"])
            i = self.p["clips"].index(c)
            if mode == "trim_l":
                if c["kind"] == "video":
                    c["in"] = min(max(0.0, orig["in"] + dt * sp), c["out"] - ed.MIN_LEN)
                else:
                    c["in"] = 0.0
                    c["out"] = max(ed.MIN_LEN + 0.3, orig["out"] - dt)
            else:
                end = self.snap(starts[i] + (orig["out"] - orig["in"]) / sp + dt, c)
                c["out"] = max(c["in"] + ed.MIN_LEN, min(lim, c["in"] + (end - starts[i]) * sp))
            self.update()
            self.o.preview_clip(c, left=(mode == "trim_l"))
            return
        if mode == "text":
            st = self.snap(max(0.0, orig["start"] + dt), obj)
            end_snap = self.snap(st + obj["dur"], obj)
            if self._snap_line is not None and abs(end_snap - (st + obj["dur"])) > 1e-6:
                st = end_snap - obj["dur"]
            obj["start"] = max(0.0, st)
        elif mode == "ttrim_l":
            new = self.snap(min(orig["start"] + orig["dur"] - ed.MIN_LEN, max(0.0, orig["start"] + dt)), obj)
            obj["dur"] = orig["start"] + orig["dur"] - new
            obj["start"] = new
        elif mode == "ttrim_r":
            end = self.snap(orig["start"] + orig["dur"] + dt, obj)
            obj["dur"] = max(ed.MIN_LEN, end - obj["start"])
        elif mode == "music":
            obj["start"] = self.snap(max(0.0, orig["start"] + dt), obj)
        elif mode == "mtrim_l":
            obj["in"] = min(max(0.0, orig["in"] + dt), obj["out"] - 0.5)
            obj["start"] = max(0.0, orig["start"] + (obj["in"] - orig["in"]))
        elif mode == "mtrim_r":
            end = self.snap(orig["start"] + orig["out"] - orig["in"] + dt, obj)
            obj["out"] = max(obj["in"] + 0.5, min(obj["src_dur"], obj["in"] + end - obj["start"]))
        self.update()
        self.o.viewer_refresh()

    def mousePressEvent(self, e) -> None:
        self.setFocus()
        pos = e.position()
        kind, obj = self._hit(pos)
        if kind == "header":
            if obj:
                self.o.toggle_track(obj)
            return
        if e.button() == Qt.RightButton:
            if obj is not None and obj["id"] not in self.o.sel:
                self.o.select([obj["id"]])
            self.o.context_menu(e.globalPosition().toPoint(), obj, self.x2t(pos.x()))
            return
        if kind == "empty" or pos.y() < RULER:
            if pos.y() >= RULER and kind == "empty":
                self.o.select([])
            self._drag = ("seek", None, pos.x(), None)
            self.seek.emit(self.x2t(pos.x()))
            return
        if self.o.tool == "blade":
            self.o.blade(obj, self.x2t(pos.x()))
            return
        mods = e.modifiers()
        if mods & (Qt.ControlModifier | Qt.ShiftModifier):
            self.o.select(list(self.o.sel ^ {obj["id"]}))
        elif obj["id"] not in self.o.sel:
            self.o.select([obj["id"]])
        self.o.snapshot()
        self._drag = (kind, obj, pos.x(), copy.deepcopy(obj))

    def mouseReleaseEvent(self, e) -> None:
        d, self._drag = self._drag, None
        self._snap_line = None
        if d is None:
            return
        mode, obj = d[0], d[1]
        if mode == "clip" and self._insert is not None:
            clips = self.p["clips"]
            moving = [c for c in clips if c["id"] in self.o.sel] or [obj]
            ins = self._insert - sum(1 for c in clips[:self._insert] if c in moving)
            rest = [c for c in clips if c not in moving]
            rest[ins:ins] = moving
            self.p["clips"] = rest
        self._insert = None
        if mode != "seek":
            self.o.after_edit()
        self.update()

    def mouseDoubleClickEvent(self, e) -> None:
        kind, obj = self._hit(e.position())
        if kind in ("clip", "trim_l", "trim_r") and obj and obj["kind"] == "video":
            self.o.precise_trim(obj)
        elif kind == "text" and obj:
            self.o.focus_text_edit()

    def wheelEvent(self, e) -> None:
        d = e.angleDelta().y() or e.angleDelta().x()
        if e.modifiers() & Qt.ControlModifier or e.modifiers() & Qt.AltModifier:
            anchor = self.x2t(e.position().x())
            self.pps = max(1.0, min(800.0, self.pps * (1.2 if d > 0 else 1 / 1.2)))
            self.offset = max(0.0, anchor - (e.position().x() - HEAD - 10) / self.pps)
        else:
            self.offset = max(0.0, self.offset - d / 120 * 120 / self.pps)
        self.update()
        self.o.sync_scroll()

    # ---------------------------------------------------------------- drops
    def _accepts(self, md) -> bool:
        return any(md.hasFormat(m) for m in (MEDIA_MIME, TEXT_MIME, TRANS_MIME, LOOK_MIME)) or \
            (md.hasUrls() and not md.hasFormat(CLIP_MIME))

    def dragEnterEvent(self, e) -> None:
        if self._accepts(e.mimeData()):
            e.acceptProposedAction()

    def dragMoveEvent(self, e) -> None:
        md = e.mimeData()
        if not self._accepts(md):
            return
        e.acceptProposedAction()
        t = self.snap(self.x2t(e.position().x()))
        k = self.track_at(e.position().y()) or "video"
        if md.hasFormat(TEXT_MIME):
            k = "text"
        elif md.hasFormat(TRANS_MIME) or md.hasFormat(LOOK_MIME):
            k = "video"
        self._drop = (k, t)
        self.update()

    def dragLeaveEvent(self, e) -> None:
        self._drop = None
        self.update()

    def dropEvent(self, e) -> None:
        md = e.mimeData()
        self._drop = None
        t = self.snap(self.x2t(e.position().x()))
        k = self.track_at(e.position().y()) or "video"
        _kind, obj = self._hit(e.position())
        e.acceptProposedAction()
        if md.hasFormat(MEDIA_MIME):
            self.o.add_media_to_timeline(bytes(md.data(MEDIA_MIME)).decode().split(","), at=t, track=k)
        elif md.hasFormat(TEXT_MIME):
            self.o.add_text(bytes(md.data(TEXT_MIME)).decode(), at=t)
        elif md.hasFormat(TRANS_MIME):
            c = obj if obj in self.p["clips"] else None
            self.o.apply_transition(bytes(md.data(TRANS_MIME)).decode(), None, clip=c)
        elif md.hasFormat(LOOK_MIME):
            c = obj if obj in self.p["clips"] else None
            self.o.apply_look(bytes(md.data(LOOK_MIME)).decode(), clip=c)
        else:
            files = [u.toLocalFile() for u in md.urls() if u.isLocalFile()]
            if files:
                self.o.import_files(files, "", add_at=(t, k))
        self.update()
