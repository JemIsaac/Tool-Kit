"""Media, Fairlight (audio) and Deliver pages of the Video Editor."""
from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import QRectF, Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QImage, QPainter, QPen
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QFormLayout, QFrame, QHBoxLayout, QLabel,
                               QLineEdit, QListWidget, QListWidgetItem, QPushButton, QScrollArea, QSizePolicy,
                               QSlider, QSplitter, QVBoxLayout, QWidget)

from ... import editor as ed
from ... import engine
from ...settings import settings
from ...workers import make_pool, submit
from .. import icons
from ..widgets import NumberEdit
from .widgets import Panel, fmt_time, row, section, tool_button

try:
    from PySide6.QtMultimedia import QMediaPlayer, QVideoSink
    HAVE_MM = True
except Exception:  # noqa
    HAVE_MM = False


def _scroll(w: QWidget) -> QScrollArea:
    s = QScrollArea()
    s.setWidgetResizable(True)
    s.setFrameShape(QFrame.NoFrame)
    s.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    s.setWidget(w)
    return s


# =============================================================================== MEDIA PAGE
class SourceViewer(QWidget):
    """Plays one media file (not the timeline) so you can mark In and Out before adding it."""

    def __init__(self, page) -> None:
        super().__init__()
        self.page = page
        self.img: QImage | None = None
        self.setMinimumSize(260, 160)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#0b0c0f"))
        if self.img is not None and not self.img.isNull():
            s = self.img.size().scaled(self.size() * 0.98, Qt.KeepAspectRatio)
            r = QRectF((self.width() - s.width()) / 2, (self.height() - s.height()) / 2, s.width(), s.height())
            p.setRenderHint(QPainter.SmoothPixmapTransform)
            p.drawImage(r, self.img)
        else:
            p.setPen(QColor("#5d6470"))
            p.drawText(self.rect(), Qt.AlignCenter, "Pick a clip in the Media Pool to watch it here.\n"
                                                    "Press I and O to mark the part you want, then Insert or Append.")
        p.end()


class InOutBar(QWidget):
    """Scrub bar with In/Out marks for the source viewer."""

    def __init__(self, page) -> None:
        super().__init__()
        self.page = page
        self.setFixedHeight(22)
        self.setCursor(Qt.PointingHandCursor)

    def paintEvent(self, e) -> None:
        pg = self.page
        p = QPainter(self)
        r = QRectF(4, 6, self.width() - 8, 10)
        p.fillRect(r, QColor("#23272f"))
        d = max(0.01, pg.dur)
        if pg.mark_in is not None or pg.mark_out is not None:
            a = (pg.mark_in or 0) / d
            b = (pg.mark_out if pg.mark_out is not None else d) / d
            p.fillRect(QRectF(r.left() + a * r.width(), r.top(), (b - a) * r.width(), r.height()),
                       QColor(76, 141, 255, 120))
        x = r.left() + pg.t / d * r.width()
        p.setPen(QPen(QColor("#ff5a5f"), 2))
        p.drawLine(int(x), 2, int(x), self.height() - 2)
        p.end()

    def _seek(self, e) -> None:
        r = self.width() - 8
        self.page.seek(max(0.0, min(1.0, (e.position().x() - 4) / r)) * self.page.dur)

    mousePressEvent = _seek
    mouseMoveEvent = _seek


class MediaPage(QWidget):
    def __init__(self, owner) -> None:
        super().__init__()
        self.o = owner
        self.m: dict | None = None
        self.t = 0.0
        self.dur = 0.0
        self.mark_in = self.mark_out = None
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        self.split = QSplitter(Qt.Horizontal)
        self.split.setChildrenCollapsible(False)
        self.split.setHandleWidth(6)
        root.addWidget(self.split)
        vp = Panel("Source")
        self.src = SourceViewer(self)
        vp.v.addWidget(self.src, 1)
        self.bar = InOutBar(self)
        vp.v.addWidget(self.bar)
        tr = QHBoxLayout()
        self.play_b = tool_button("play", "Play / pause (Space)", self.toggle)
        tr.addWidget(self.play_b)
        self.tc = QLabel("0:00.0")
        self.tc.setStyleSheet("font-family: Consolas, monospace; color: #c9ced8;")
        tr.addWidget(self.tc)
        tr.addStretch(1)
        tr.addWidget(tool_button("chevron-right", "Mark In (I)", self.set_in, text="In"))
        tr.addWidget(tool_button("chevron-left", "Mark Out (O)", self.set_out, text="Out"))
        tr.addWidget(tool_button("close", "Clear In and Out", self.clear_marks))
        ins = QPushButton("Insert at playhead")
        ins.clicked.connect(lambda: self.add(at_playhead=True))
        app = QPushButton("Append to end")
        app.setObjectName("primary")
        app.clicked.connect(lambda: self.add(at_playhead=False))
        tr.addWidget(ins)
        tr.addWidget(app)
        vp.v.addLayout(tr)
        self.split.addWidget(vp)
        # metadata
        mp = Panel("Metadata")
        mp.setMinimumWidth(240)
        w = QWidget()
        self.form = QFormLayout(w)
        self.form.setLabelAlignment(Qt.AlignRight)
        self.info: dict[str, QLabel] = {}
        for k in ("File", "Type", "Duration", "Resolution", "Frame rate", "Video codec", "Audio", "Size",
                  "Modified", "Folder"):
            lb = QLabel("–")
            lb.setWordWrap(True)
            lb.setTextInteractionFlags(Qt.TextSelectableByMouse)
            self.form.addRow(k, lb)
            self.info[k] = lb
        self.form.addRow(section("Notes"))
        self.f_name = QLineEdit()
        self.f_name.setPlaceholderText("Display name")
        self.f_keys = QLineEdit()
        self.f_keys.setPlaceholderText("e.g. assembly, year 7")
        self.f_notes = QLineEdit()
        self.f_rate = QComboBox()
        for v_ in range(6):
            self.f_rate.addItem("No rating" if v_ == 0 else "★" * v_, v_)
        self.f_col = QComboBox()
        for k, t in (("", "No colour"), ("#ff5a5f", "Red"), ("#ffb547", "Orange"), ("#ffc531", "Yellow"),
                     ("#3ccf8e", "Green"), ("#4c8dff", "Blue"), ("#9b7bff", "Purple")):
            self.f_col.addItem(t, k)
        for lab, wdg in (("Name", self.f_name), ("Keywords", self.f_keys), ("Comments", self.f_notes),
                         ("Rating", self.f_rate), ("Colour tag", self.f_col)):
            self.form.addRow(lab, wdg)
        for wdg in (self.f_name, self.f_keys, self.f_notes):
            wdg.editingFinished.connect(self._save_meta)
        for wdg in (self.f_rate, self.f_col):
            wdg.currentIndexChanged.connect(lambda _: self._save_meta())
        mp.v.addWidget(_scroll(w), 1)
        self.split.addWidget(mp)
        self.player = None
        self.pool = make_pool(1)
        if HAVE_MM:
            self.player = QMediaPlayer(self)
            self.sink = QVideoSink(self)
            self.player.setVideoSink(self.sink)
            self.sink.videoFrameChanged.connect(self._frame)
            self.player.positionChanged.connect(self._pos)
        self.timer = QTimer(self)

    def mount(self) -> None:
        self.split.insertWidget(0, self.o.lib_panel)
        self.o.lib_panel.show()
        self.o.restore_split(self.split, "ed_media_split", [330, 760, 300])
        self.o.library.tabs.setCurrentIndex(0)

    def leave(self) -> None:
        if self.player is not None:
            self.player.pause()

    # ---- loading a source
    def load(self, m: dict | None) -> None:
        self.m = m
        self.mark_in = self.mark_out = None
        self.t = 0.0
        self.dur = float((m or {}).get("dur") or 0)
        self.src.img = None
        if not m:
            self.src.update()
            return
        if m["kind"] == "image":
            from PySide6.QtGui import QImageReader
            r = QImageReader(m["path"])
            r.setAutoTransform(True)
            self.src.img = r.read()
            self.dur = 0
        elif m["kind"] == "video" and self.player is not None:
            self.player.setSource(QUrl.fromLocalFile(m["path"]))
            self.player.pause()
        if m["kind"] == "video":
            th = self.o.thumb(m["path"])
            if th is not None:
                self.src.img = th.toImage()
        self.src.update()
        self.bar.update()
        for wdg, k in ((self.f_name, "label"), (self.f_keys, "keywords"), (self.f_notes, "notes")):
            wdg.blockSignals(True)
            wdg.setText(m.get(k, ""))
            wdg.blockSignals(False)
        for wdg, k, d in ((self.f_rate, "rating", 0), (self.f_col, "color", "")):
            wdg.blockSignals(True)
            wdg.setCurrentIndex(max(0, wdg.findData(m.get(k, d))))
            wdg.blockSignals(False)
        path = m["path"]
        self.info["File"].setText(Path(path).name)
        self.info["Folder"].setText(str(Path(path).parent))
        self.info["Type"].setText({"video": "Video", "image": "Photo", "audio": "Audio"}.get(m["kind"], "?"))
        try:
            st = os.stat(path)
            self.info["Size"].setText(f"{st.st_size / 1e6:,.1f} MB")
            import time
            self.info["Modified"].setText(time.strftime("%d %b %Y %H:%M", time.localtime(st.st_mtime)))
        except OSError:
            self.info["Size"].setText("missing")

        def work(tok):
            if m["kind"] == "image":
                from PIL import Image
                with Image.open(path) as im:
                    return {"width": im.size[0], "height": im.size[1]}
            return engine.probe(path)

        def done(i):
            if self.m is not m:
                return
            self.info["Duration"].setText(fmt_time(i.get("duration") or 0) if m["kind"] != "image" else "–")
            self.info["Resolution"].setText(f"{i.get('width')} × {i.get('height')}" if i.get("width") else "–")
            self.info["Frame rate"].setText(f"{i['fps']:.3g} fps" if i.get("fps") else "–")
            self.info["Video codec"].setText(i.get("vcodec") or "–")
            self.info["Audio"].setText(i.get("acodec") or ("none" if m["kind"] == "video" else "–"))
        submit(self.pool, work, on_done=done, on_error=lambda e: None, parent=self)

    def _save_meta(self) -> None:
        if not self.m:
            return
        self.m["label"] = self.f_name.text().strip()
        self.m["keywords"] = self.f_keys.text().strip()
        self.m["notes"] = self.f_notes.text().strip()
        self.m["rating"] = self.f_rate.currentData()
        self.m["color"] = self.f_col.currentData()
        self.o.save_timer.start()
        self.o.library.refresh_media()

    # ---- transport
    def _frame(self, f) -> None:
        try:
            img = f.toImage()
        except Exception:
            return
        if not img.isNull():
            self.src.img = img
            self.src.update()

    def _pos(self, ms: int) -> None:
        self.t = ms / 1000
        if self.mark_out is not None and self.t >= self.mark_out and self.player.playbackState() == \
                QMediaPlayer.PlayingState:
            self.player.pause()
        self.tc.setText(fmt_time(self.t))
        self.bar.update()

    def seek(self, t: float) -> None:
        self.t = t
        if self.player is not None and self.m and self.m["kind"] == "video":
            self.player.setPosition(int(t * 1000))
        self.tc.setText(fmt_time(t))
        self.bar.update()

    def toggle(self) -> None:
        if self.player is None or not self.m or self.m["kind"] != "video":
            return
        if self.player.playbackState() == QMediaPlayer.PlayingState:
            self.player.pause()
            self.play_b.setIcon(icons.icon("play", "#c9ced8", 16))
        else:
            if self.mark_in is not None and (self.t < self.mark_in or (self.mark_out and self.t >= self.mark_out)):
                self.seek(self.mark_in)
            self.player.play()
            self.play_b.setIcon(icons.icon("pause", "#c9ced8", 16))

    def set_in(self) -> None:
        self.mark_in = self.t
        if self.mark_out is not None and self.mark_out <= self.mark_in:
            self.mark_out = None
        self.bar.update()

    def set_out(self) -> None:
        self.mark_out = self.t
        if self.mark_in is not None and self.mark_in >= self.mark_out:
            self.mark_in = None
        self.bar.update()

    def clear_marks(self) -> None:
        self.mark_in = self.mark_out = None
        self.bar.update()

    def add(self, at_playhead: bool) -> None:
        if not self.m:
            return
        rng = None
        if self.m["kind"] == "video" and (self.mark_in is not None or self.mark_out is not None):
            rng = (self.mark_in or 0.0, self.mark_out if self.mark_out is not None else self.dur)
        self.o.add_media_to_timeline([self.m["id"]], at=self.o.pos if at_playhead else None, src_range=rng)
        self.o.toast("Added to the timeline.")


# =============================================================================== FAIRLIGHT (AUDIO) PAGE
class Strip(QFrame):
    """One mixer channel: EQ, dynamics, fader, mute/solo."""

    def __init__(self, page, key: str, title: str, master: bool = False) -> None:
        super().__init__()
        self.page, self.key, self.master = page, key, master
        self.setObjectName("strip")
        self.setStyleSheet("QFrame#strip { background: #1b1e24; border: 1px solid #262a32; border-radius: 10px; }")
        self.setFixedWidth(150)
        v = QVBoxLayout(self)
        v.setContentsMargins(8, 8, 8, 8)
        v.setSpacing(5)
        t = QLabel(title)
        t.setAlignment(Qt.AlignCenter)
        t.setStyleSheet("font-weight: 600;")
        v.addWidget(t)
        self.w: dict = {}
        if not master:
            v.addWidget(section("EQ"))
            eq = QHBoxLayout()
            for k, lab in (("eq_low", "Low"), ("eq_mid", "Mid"), ("eq_high", "High")):
                col = QVBoxLayout()
                s = QSlider(Qt.Vertical)
                s.setRange(-12, 12)
                s.setFixedHeight(70)
                s.setToolTip(f"{lab}: −12 to +12 dB (double-click the label to reset)")
                s.valueChanged.connect(lambda x, k=k: self._live(k, float(x)))
                s.sliderReleased.connect(lambda k=k, s=s: self.page.set(self.key, k, float(s.value())))
                col.addWidget(s, 0, Qt.AlignHCenter)
                lb = QLabel(lab)
                lb.setAlignment(Qt.AlignCenter)
                lb.setProperty("muted", True)
                lb.mouseDoubleClickEvent = lambda e, s=s, k=k: (s.setValue(0), self.page.set(self.key, k, 0.0))
                col.addWidget(lb)
                eq.addLayout(col)
                self.w[k] = s
            v.addLayout(eq)
            self.w["comp"] = QCheckBox("Compressor")
            self.w["comp"].setToolTip("Evens out loud and quiet parts")
            v.addWidget(self.w["comp"])
            if key == "clips":
                self.w["clean"] = QCheckBox("Voice clean-up")
                self.w["clean"].setToolTip("Audio Cleanup: less noise and hum, clearer speech")
                v.addWidget(self.w["clean"])
            for k in ("comp", "clean"):
                if k in self.w:
                    self.w[k].toggled.connect(lambda x, k=k: self.page.set(self.key, k, x))
        else:
            v.addWidget(section("Loudness"))
            self.w["lufs"] = QComboBox()
            for val, t_ in ((-14, "−14 LUFS (YouTube)"), (-16, "−16 LUFS (web, default)"), (-18, "−18 LUFS"),
                            (-23, "−23 LUFS (broadcast)")):
                self.w["lufs"].addItem(t_, val)
            self.w["lufs"].currentIndexChanged.connect(
                lambda _: self.page.set(self.key, "lufs", self.w["lufs"].currentData()))
            v.addWidget(self.w["lufs"])
            self.w["limiter"] = QCheckBox("Limiter")
            self.w["limiter"].toggled.connect(lambda x: self.page.set(self.key, "limiter", x))
            v.addWidget(self.w["limiter"])
        v.addStretch(1)
        self.db = QLabel("0.0 dB")
        self.db.setAlignment(Qt.AlignCenter)
        self.db.setStyleSheet("font-family: Consolas, monospace;")
        v.addWidget(self.db)
        self.fader = QSlider(Qt.Vertical)
        self.fader.setRange(-400, 120)
        self.fader.setMinimumHeight(120)
        self.fader.valueChanged.connect(lambda x: self.db.setText(f"{x / 10:+.1f} dB"))
        self.fader.sliderReleased.connect(lambda: self.page.set(self.key, "db", self.fader.value() / 10))
        self.fader.mouseDoubleClickEvent = lambda e: (self.fader.setValue(0), self.page.set(self.key, "db", 0.0))
        v.addWidget(self.fader, 1, Qt.AlignHCenter)
        if not master:
            ms = QHBoxLayout()
            for k, t_ in (("mute", "M"), ("solo", "S")):
                b = QPushButton(t_)
                b.setCheckable(True)
                b.setFixedWidth(40)
                b.setToolTip("Mute" if k == "mute" else "Solo (only hear this)")
                b.setStyleSheet("QPushButton:checked { background: %s; color: #111; }" %
                                ("#ff5a5f" if k == "mute" else "#ffc531"))
                b.toggled.connect(lambda x, k=k: self.page.set(self.key, k, x))
                ms.addWidget(b)
                self.w[k] = b
            v.addLayout(ms)

    def _live(self, k: str, val: float) -> None:
        pass

    def load(self, d: dict) -> None:
        for k, wdg in self.w.items():
            wdg.blockSignals(True)
            if isinstance(wdg, QSlider):
                wdg.setValue(int(d.get(k, 0) or 0))
            elif isinstance(wdg, QComboBox):
                wdg.setCurrentIndex(max(0, wdg.findData(d.get(k, -16))))
            else:
                wdg.setChecked(bool(d.get(k, k == "limiter")))
            wdg.blockSignals(False)
        self.fader.blockSignals(True)
        self.fader.setValue(int(round(float(d.get("db", 0) or 0) * 10)))
        self.fader.blockSignals(False)
        self.db.setText(f"{float(d.get('db', 0) or 0):+.1f} dB")


class AudioPage(QWidget):
    def __init__(self, owner) -> None:
        super().__init__()
        self.o = owner
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        self.split = QSplitter(Qt.Horizontal)
        self.split.setChildrenCollapsible(False)
        self.split.setHandleWidth(6)
        root.addWidget(self.split)
        mp = Panel("Mixer")
        mp.setMinimumWidth(500)
        strips = QHBoxLayout()
        strips.setSpacing(8)
        self.strips = {k: Strip(self, k, t, k == "master") for k, t in
                       (("clips", "A1 · Clip sound"), ("music", "A2 · Music"), ("master", "Bus 1 · Master"))}
        for s in self.strips.values():
            strips.addWidget(s)
        strips.addStretch(1)
        mp.v.addLayout(strips, 1)
        mp.v.addWidget(section("Loudness meter"))
        self.meter = QLabel("Measure the finished mix to see its loudness (LUFS) and peak.")
        self.meter.setWordWrap(True)
        self.meter.setProperty("muted", True)
        mb = QPushButton("Measure loudness")
        mb.setIcon(icons.icon("wave", "#c9ced8", 14))
        mb.clicked.connect(self.measure)
        mp.v.addWidget(row(mb, self.meter, stretch_last=True))
        self.split.addWidget(mp)
        self.pool = make_pool(1)

    def mount(self) -> None:
        self.split.insertWidget(0, self.o.tl_panel)
        self.o.restore_split(self.split, "ed_audio_split", [800, 520])
        self.refresh()

    def mix(self) -> dict:
        return self.o.p.setdefault("mix", {})

    def set(self, key: str, k: str, val) -> None:
        self.o.snapshot()
        self.mix().setdefault(key, {})[k] = val
        self.o.after_edit()

    def refresh(self) -> None:
        for k, s in self.strips.items():
            s.load(self.mix().get(k) or {})

    def measure(self) -> None:
        if not self.o.p["clips"]:
            return
        import copy
        p = copy.deepcopy(self.o.p)
        self.meter.setText("Measuring… (this plays the whole mix through ffmpeg)")
        submit(self.pool, lambda prog, tok: ed.measure_loudness(p, prog, tok),
               on_progress=lambda f, t: self.meter.setText(f"Measuring… {int(f * 100)}%"),
               on_done=self._measured, on_error=lambda m: self.meter.setText(m.splitlines()[0][:120]), parent=self)

    def _measured(self, r: dict) -> None:
        tgt = float((self.mix().get("master") or {}).get("lufs", -16))
        lufs = r.get("lufs")
        ok = lufs is not None and abs(lufs - tgt) < 1.5
        self.meter.setText(f"Integrated {lufs} LUFS (target {tgt:g}) · Range {r.get('lra')} LU · "
                           f"Peak {r.get('peak')} dBFS  {'✓ on target' if ok else ''}")


# =============================================================================== DELIVER PAGE
PRESETS = [
    ("custom", "Custom", {}),
    ("yt1080", "YouTube 1080p", {"format": "mp4", "codec": "h264", "res": 1080, "quality": "high"}),
    ("yt4k", "YouTube 4K", {"format": "mp4", "codec": "h264", "res": 2160, "quality": "high"}),
    ("vimeo", "Vimeo 1080p", {"format": "mp4", "codec": "h264", "res": 1080, "quality": "best"}),
    ("assembly", "Assembly screen", {"format": "mp4", "codec": "h264", "res": 1080, "quality": "best"}),
    ("teams", "Teams / SharePoint", {"format": "mp4", "codec": "h264", "res": 1080, "quality": "medium"}),
    ("web", "School website 720p", {"format": "mp4", "codec": "h264", "res": 720, "quality": "medium"}),
    ("email", "Email (25 MB)", {"format": "mp4", "codec": "h264", "res": 720, "quality": "size", "size_mb": 24}),
    ("hevc", "H.265 small file", {"format": "mp4", "codec": "h265", "res": 0, "quality": "high"}),
    ("master", "Master (MOV, best)", {"format": "mov", "codec": "h264", "res": 0, "quality": "best"}),
    ("wav", "Audio only (WAV)", {"format": "wav"}),
]


class DeliverPage(QWidget):
    def __init__(self, owner) -> None:
        super().__init__()
        self.o = owner
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        self.split = QSplitter(Qt.Horizontal)
        self.split.setChildrenCollapsible(False)
        self.split.setHandleWidth(6)
        root.addWidget(self.split)
        # ---- render settings
        sp = Panel("Render Settings")
        sp.setMinimumWidth(300)
        self.presets = QListWidget()
        self.presets.setFixedHeight(150)
        for k, t, _o in PRESETS:
            it = QListWidgetItem(t)
            it.setData(Qt.UserRole, k)
            self.presets.addItem(it)
        self.presets.currentItemChanged.connect(self._preset)
        sp.v.addWidget(self.presets)
        w = QWidget()
        f = QFormLayout(w)
        f.setLabelAlignment(Qt.AlignRight)
        r = settings.raw()
        self.name = QLineEdit()
        f.addRow("File name", self.name)
        self.folder = QLineEdit(r.value("ed_ex_folder", settings.get("output_dir")))
        br = QPushButton("…")
        br.setFixedWidth(34)
        br.clicked.connect(self._browse)
        f.addRow("Location", row(self.folder, br, stretch_last=True))
        self.fmt = self._combo(ed.EXPORT_FORMATS)
        f.addRow("Format", self.fmt)
        self.codec = self._combo([("h264", "H.264 (plays everywhere)"), ("h265", "H.265 / HEVC (smaller)")])
        f.addRow("Codec", self.codec)
        self.res = self._combo([(0, "Timeline resolution")] + [(v, t) for v, t in reversed(ed.RESOLUTIONS)])
        f.addRow("Resolution", self.res)
        self.fps = self._combo([(0, "Timeline frame rate")] + [(v, f"{t} fps") for v, t in ed.FRAME_RATES])
        f.addRow("Frame rate", self.fps)
        self.quality = self._combo(ed.EXPORT_QUALITY)
        self.mb = NumberEdit(25, 1, 4000, 0, "MB", 64)
        f.addRow("Quality", row(self.quality, self.mb, stretch_last=True))
        self.rng = self._combo([("all", "Entire timeline"), ("inout", "In/Out range (I and O on the timeline)")])
        f.addRow("Render", self.rng)
        self.clean = QCheckBox("Clearer voices")
        self.norm = QCheckBox("Normalise loudness (Audio page target)")
        self.duck = QCheckBox("Music dips under talking")
        self.fades = QCheckBox("Fade in and out at the ends")
        for c, k, d in ((self.clean, "ed_ex_clean", False), (self.norm, "ed_ex_norm", True),
                        (self.duck, "ed_ex_duck", True), (self.fades, "ed_ex_fades", True)):
            c.setChecked(r.value(k, d, type=bool))
            c.toggled.connect(lambda v, k=k: settings.set(k, v))
            f.addRow("", c)
        self.est = QLabel()
        self.est.setProperty("muted", True)
        f.addRow("", self.est)
        sp.v.addWidget(_scroll(w), 1)
        add = QPushButton("Add to Render Queue")
        add.setObjectName("primary")
        add.setIcon(icons.icon("plus", "#ffffff", 14))
        add.clicked.connect(self.add_job)
        sp.v.addWidget(add)
        self.split.addWidget(sp)
        # ---- centre: viewer + timeline
        self.centre = QSplitter(Qt.Vertical)
        self.centre.setChildrenCollapsible(False)
        self.centre.setHandleWidth(6)
        self.split.addWidget(self.centre)
        # ---- render queue
        qp = Panel("Render Queue")
        qp.setMinimumWidth(280)
        self.queue = QVBoxLayout()
        self.queue.setSpacing(6)
        qh = QWidget()
        ql = QVBoxLayout(qh)
        ql.setContentsMargins(0, 0, 0, 0)
        ql.addLayout(self.queue)
        ql.addStretch(1)
        qp.v.addWidget(_scroll(qh), 1)
        self.empty = QLabel("Add jobs with the settings on the left, then Render All. You can keep editing "
                            "while they render.")
        self.empty.setWordWrap(True)
        self.empty.setProperty("muted", True)
        qp.v.addWidget(self.empty)
        rall = QPushButton("Render All")
        rall.setObjectName("primary")
        rall.setIcon(icons.icon("export", "#ffffff", 14))
        rall.clicked.connect(self.render_all)
        qp.v.addWidget(rall)
        self.split.addWidget(qp)
        for c in (self.fmt, self.res, self.quality, self.codec):
            c.currentIndexChanged.connect(lambda _: self._sync())
        self.mb.valueChanged.connect(lambda _v: self._sync())
        self.presets.setCurrentRow(1)

    def _combo(self, opts) -> QComboBox:
        c = QComboBox()
        for v, t in opts:
            c.addItem(t, v)
        return c

    def mount(self) -> None:
        self.centre.insertWidget(0, self.o.vp)
        self.centre.insertWidget(1, self.o.tl_panel)
        self.o.restore_split(self.split, "ed_del_split", [330, 760, 320])
        self.o.restore_split(self.centre, "ed_del_centre", [420, 260])
        if not self.name.text().strip():
            self.name.setText(self.o.p.get("name", "My video"))
        self._sync()

    def _browse(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Render to…", self.folder.text())
        if d:
            self.folder.setText(d)

    def _preset(self, it, _prev=None) -> None:
        if it is None:
            return
        o = next(x[2] for x in PRESETS if x[0] == it.data(Qt.UserRole))
        for wdg, k in ((self.fmt, "format"), (self.codec, "codec"), (self.res, "res"), (self.quality, "quality")):
            if k in o:
                wdg.setCurrentIndex(max(0, wdg.findData(o[k])))
        if "size_mb" in o:
            self.mb.setValue(o["size_mb"])
        self._sync()

    def _sync(self) -> None:
        audio = self.fmt.currentData() == "wav"
        for wdg in (self.codec, self.res, self.fps, self.quality):
            wdg.setEnabled(not audio)
        self.mb.setVisible(self.quality.currentData() == "size" and not audio)
        p = self.o.p
        total = ed.total_length(p["clips"])
        io = p.get("inout")
        if self.rng.currentData() == "inout" and io:
            total = max(0.0, io[1] - io[0])
        if audio:
            mb = total * 48000 * 3 * 2 / 1e6
        elif self.quality.currentData() == "size":
            mb = self.mb.value()
        else:
            W, H = ed.canvas_size(p, int(self.res.currentData()) or None)
            bpp = {"best": 0.16, "high": 0.10, "medium": 0.06, "small": 0.03}[self.quality.currentData()]
            if self.codec.currentData() == "h265":
                bpp *= 0.6
            mb = (W * H * 30 * bpp + 200_000) * total / 8e6
        W, H = ed.canvas_size(p, int(self.res.currentData()) or None)
        self.est.setText(f"{'' if audio else f'{W} × {H} · '}{fmt_time(total)} · about {mb:,.0f} MB")

    def options(self) -> dict:
        io = self.o.p.get("inout")
        return {"format": self.fmt.currentData(), "codec": self.codec.currentData(),
                "res": int(self.res.currentData()), "fps": float(self.fps.currentData()),
                "quality": self.quality.currentData(), "size_mb": self.mb.value(),
                "cleanup": self.clean.isChecked(), "normalize": self.norm.isChecked(),
                "duck": self.duck.isChecked(), "fade_ends": self.fades.isChecked(),
                "range": tuple(io) if self.rng.currentData() == "inout" and io else None}

    def add_job(self) -> None:
        if not self.o.p["clips"]:
            self.o.toast("The timeline is empty.")
            return
        folder = self.folder.text().strip() or settings.get("output_dir")
        settings.set("ed_ex_folder", folder)
        name = self.name.text().strip() or self.o.p.get("name", "My video")
        preset = self.presets.currentItem().text() if self.presets.currentItem() else "Custom"
        card = self.o.queue_job(self.options(), name, folder, preset)
        self.queue.insertWidget(self.queue.count(), card)
        self.empty.hide()

    def render_all(self) -> None:
        n = 0
        for i in range(self.queue.count()):
            w = self.queue.itemAt(i).widget()
            if w is not None and w.job.state == "ready":
                w.start_req.emit(w.job)
                n += 1
        if not n:
            self.o.toast("Nothing waiting in the Render Queue.")
