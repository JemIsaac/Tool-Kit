"""Photo page (like DaVinci Resolve's): edit stills from the Media Pool.

Viewer with a filmstrip "album" underneath, and an Inspector with Photo (transform, crop, looks,
adjustments), Effects and File tabs, a histogram, favourites/reject/stars, copy & paste edits, and
Quick Export to JPEG / PNG / TIFF / WebP. Edits are stored on the photo in the project, and travel with
it onto the timeline."""
from __future__ import annotations

import copy
import shutil
from pathlib import Path

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtGui import QIcon, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QFrame,
                               QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QPushButton,
                               QScrollArea, QSizePolicy, QSplitter, QTabWidget, QVBoxLayout, QWidget)

from ... import editor as ed
from ... import mediaops
from ...settings import settings
from ...workers import make_pool, submit
from .colortools import ScopeView
from .widgets import Panel, SliderRow, row, section, tool_button

ADJ = [("temperature", "Temp", -1, 1, 0), ("tint", "Tint", -1, 1, 0), ("exposure", "Exposure", -2, 2, 0),
       ("lift.y", "Lift", -1, 1, 0), ("gamma.y", "Gamma", -1, 1, 0), ("gain.y", "Gain", -1, 1, 0),
       ("contrast", "Contrast", -1, 1, 0), ("pivot", "Pivot", 0.1, 0.9, 0.435), ("md", "Mid detail", -1, 1, 0),
       ("shadows", "Shadows", -1, 1, 0), ("highlights", "Highlights", -1, 1, 0),
       ("saturation", "Saturation", -1, 1, 0), ("boost", "Color boost", -1, 1, 0), ("hue", "Hue", -180, 180, 0)]
FX = [("denoise", "Noise reduction"), ("sharpen", "Sharpen"), ("blur", "Blur"), ("grain", "Film grain"),
      ("vignette", "Vignette")]


def _scroll(w):
    s = QScrollArea()
    s.setWidgetResizable(True)
    s.setFrameShape(QFrame.NoFrame)
    s.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    s.setWidget(w)
    return s


class PhotoView(QLabel):
    def __init__(self) -> None:
        super().__init__()
        self.setAlignment(Qt.AlignCenter)
        self.setMinimumSize(300, 200)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setStyleSheet("background: #0b0c0f; border-radius: 8px; color: #5d6470;")
        self.pm: QPixmap | None = None
        self.setText("Pick a photo from the Media Pool or the album below.")

    def show_pm(self, pm: QPixmap | None) -> None:
        self.pm = pm
        self._fit()

    def _fit(self) -> None:
        if self.pm is None or self.pm.isNull():
            return
        self.setPixmap(self.pm.scaled(self.size() * 0.98, Qt.KeepAspectRatio, Qt.SmoothTransformation))

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        self._fit()


class QuickExport(QDialog):
    def __init__(self, parent, n: int) -> None:
        super().__init__(parent)
        self.setWindowTitle("Quick Export")
        self.setMinimumWidth(440)
        r = settings.raw()
        v = QVBoxLayout(self)
        v.setContentsMargins(22, 18, 22, 16)
        h = QLabel(f"Export {n} photo{'s' if n != 1 else ''}")
        h.setObjectName("title")
        v.addWidget(h)
        f = QFormLayout()
        self.fmt = QComboBox()
        for k, t in ed.PHOTO_FORMATS:
            self.fmt.addItem(t, k)
        self.fmt.setCurrentIndex(max(0, self.fmt.findData(r.value("ph_fmt", "jpg"))))
        f.addRow("Format", self.fmt)
        self.size = QComboBox()
        for k, t in ((0, "Full size"), (3840, "3840 px (4K)"), (2048, "2048 px"), (1600, "1600 px (web)"),
                     (1080, "1080 px (social)")):
            self.size.addItem(t, k)
        self.size.setCurrentIndex(max(0, self.size.findData(int(r.value("ph_size", 0)))))
        f.addRow("Longest side", self.size)
        self.q = QComboBox()
        for k, t in ((95, "Best"), (88, "High"), (78, "Medium (smaller)")):
            self.q.addItem(t, k)
        self.q.setCurrentIndex(max(0, self.q.findData(int(r.value("ph_q", 92)))))
        f.addRow("Quality", self.q)
        self.folder = QLineEdit(r.value("ph_folder", settings.get("output_dir")))
        b = QPushButton("…")
        b.setFixedWidth(34)
        b.clicked.connect(lambda: self.folder.setText(QFileDialog.getExistingDirectory(self, "Save to",
                                                                                      self.folder.text())
                                                      or self.folder.text()))
        f.addRow("Save to", row(self.folder, b, stretch_last=True))
        v.addLayout(f)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Export")
        bb.button(QDialogButtonBox.Ok).setObjectName("primary")
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)

    def _ok(self) -> None:
        r = settings.raw()
        r.setValue("ph_fmt", self.fmt.currentData())
        r.setValue("ph_size", self.size.currentData())
        r.setValue("ph_q", self.q.currentData())
        r.setValue("ph_folder", self.folder.text())
        self.accept()


class PhotoPage(QWidget):
    def __init__(self, owner) -> None:
        super().__init__()
        self.o = owner
        self.m: dict | None = None
        self._loading = False
        self._live = False
        self._n = 0
        self.clip: dict | None = None
        self.pool = make_pool(1)
        self.size_of: dict[str, tuple[int, int]] = {}
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        self.split = QSplitter(Qt.Horizontal)
        self.split.setChildrenCollapsible(False)
        self.split.setHandleWidth(6)
        root.addWidget(self.split)
        # ---- centre: toolbar, viewer, album
        cp = Panel()
        tb = QHBoxLayout()
        tb.setSpacing(4)
        self.title = QLabel("")
        self.title.setStyleSheet("font-weight: 600;")
        tb.addWidget(self.title)
        tb.addStretch(1)
        self.before = tool_button("transition", "Show the original (hold to compare)", None, True, "Original")
        self.before.toggled.connect(lambda _: self.render())
        tb.addWidget(self.before)
        for icon, text, tip, fn in (("copy", "Copy", "Copy this photo's edits (Ctrl+C)", self.copy_edit),
                                    ("paste", "Paste", "Paste edits onto this photo (Ctrl+V)", self.paste_edit),
                                    ("retry", "Reset", "Reset this photo (Ctrl+R)", self.reset),
                                    ("film", "To timeline", "Add this photo, with its edits, to the timeline",
                                     self.to_timeline),
                                    ("person", "Remove BG", "Open the edited photo in the Background Remover",
                                     self.to_bg),
                                    ("export", "Quick Export", "Save edited photos as JPEG, PNG, TIFF or WebP",
                                     self.quick_export)):
            tb.addWidget(tool_button(icon, tip, fn, text=text))
        cp.v.addLayout(tb)
        self.view = PhotoView()
        cp.v.addWidget(self.view, 1)
        rate = QHBoxLayout()
        self.fav = tool_button("check", "Favourite", lambda on: self._flag("fav" if on else ""), True, "Favourite")
        self.rej = tool_button("close", "Reject", lambda on: self._flag("reject" if on else ""), True, "Reject")
        rate.addWidget(self.fav)
        rate.addWidget(self.rej)
        self.stars = QComboBox()
        for v_ in range(6):
            self.stars.addItem("☆ no stars" if v_ == 0 else "★" * v_, v_)
        self.stars.currentIndexChanged.connect(self._stars)
        rate.addWidget(self.stars)
        rate.addStretch(1)
        self.exif = QLabel("")
        self.exif.setProperty("muted", True)
        rate.addWidget(self.exif)
        cp.v.addLayout(rate)
        self.album = QListWidget()
        self.album.setFlow(QListWidget.LeftToRight)
        self.album.setWrapping(False)
        self.album.setViewMode(QListWidget.IconMode)
        self.album.setIconSize(QSize(96, 64))
        self.album.setGridSize(QSize(106, 88))
        self.album.setFixedHeight(104)
        self.album.setMovement(QListWidget.Static)
        self.album.setSelectionMode(QListWidget.ExtendedSelection)
        self.album.setStyleSheet("QListWidget { background: #121418; border-radius: 8px; }"
                                 "QListWidget::item:selected { background: rgba(76,141,255,0.3); }")
        self.album.currentItemChanged.connect(lambda it, _p: it and self.load(it.data(Qt.UserRole)))
        self.filter = QComboBox()
        for k, t in (("all", "All photos"), ("fav", "Favourites"), ("edited", "Edited"), ("reject", "Rejected")):
            self.filter.addItem(t, k)
        self.filter.currentIndexChanged.connect(lambda _: self.refresh_album())
        al = QHBoxLayout()
        al.addWidget(QLabel("Album"))
        al.addWidget(self.filter)
        al.addStretch(1)
        cp.v.addLayout(al)
        cp.v.addWidget(self.album)
        self.split.addWidget(cp)
        # ---- inspector
        ip = Panel()
        ip.setMinimumWidth(290)
        self.hist = ScopeView()
        self.hist.kind.setCurrentIndex(3)
        self.hist.setFixedHeight(140)
        ip.v.addWidget(self.hist)
        tabs = QTabWidget()
        tabs.setDocumentMode(True)
        ip.v.addWidget(tabs, 1)
        self.sl: dict[str, SliderRow] = {}
        # Photo tab
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(2, 6, 6, 6)
        v.setSpacing(6)
        v.addWidget(section("Transform"))
        rb = QHBoxLayout()
        for t, d in (("⟲ 90°", -90), ("⟳ 90°", 90)):
            b = QPushButton(t)
            b.clicked.connect(lambda _=False, d=d: self._rotate(d))
            rb.addWidget(b)
        self.fh = QPushButton("Flip ↔")
        self.fh.setCheckable(True)
        self.fh.toggled.connect(lambda x: self._set(("flip_h",), x, True))
        self.fv = QPushButton("Flip ↕")
        self.fv.setCheckable(True)
        self.fv.toggled.connect(lambda x: self._set(("flip_v",), x, True))
        rb.addWidget(self.fh)
        rb.addWidget(self.fv)
        v.addLayout(rb)
        self._slider(v, "angle", "Straighten", -45, 45, 0, ("angle",), 1, "°", 1)
        v.addWidget(section("Crop"))
        self.ratio = QComboBox()
        for k, t in ed.PHOTO_RATIOS:
            self.ratio.addItem(t, k)
        self.ratio.currentIndexChanged.connect(self._ratio)
        v.addWidget(row("Ratio", self.ratio, stretch_last=True))
        for k, n in (("l", "Left"), ("r", "Right"), ("t", "Top"), ("b", "Bottom")):
            self._slider(v, "crop_" + k, n, 0, 0.45, 0, ("crop", k), 0, "%", 100)
        v.addWidget(section("Looks"))
        self.look = QComboBox()
        for k, t in ed.LOOKS:
            self.look.addItem(t, k)
        self.look.currentIndexChanged.connect(lambda _: self._set(("look",), self.look.currentData(), True))
        auto = QPushButton("Auto balance")
        auto.clicked.connect(self.auto)
        v.addWidget(row(self.look, auto, stretch_last=True))
        v.addWidget(section("Adjustments"))
        for key, name, lo, hi, d in ADJ:
            path = ("grade",) + tuple(key.split("."))
            self._slider(v, key, name, lo, hi, d, path, 0 if hi > 2 else 0, "", 1 if hi > 2 else 100)
        v.addStretch(1)
        tabs.addTab(_scroll(w), "Photo")
        # Effects tab
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(2, 6, 6, 6)
        for key, name in FX:
            self._slider(v, key, name, 0, 1, 0, ("grade", key), 0, "", 100)
        v.addStretch(1)
        tabs.addTab(_scroll(w), "Effects")
        # File tab
        w = QWidget()
        self.ff = QFormLayout(w)
        self.ff.setLabelAlignment(Qt.AlignRight)
        self.file_info: dict[str, QLabel] = {}
        for k in ("File name", "Resolution", "Camera", "ISO", "Shutter", "Aperture", "Lens", "Taken"):
            lb = QLabel("–")
            lb.setWordWrap(True)
            self.ff.addRow(k, lb)
            self.file_info[k] = lb
        self.kw = QLineEdit()
        self.kw.setPlaceholderText("Keywords")
        self.kw.editingFinished.connect(lambda: self._meta("keywords", self.kw.text().strip()))
        self.cm = QLineEdit()
        self.cm.setPlaceholderText("Comments")
        self.cm.editingFinished.connect(lambda: self._meta("notes", self.cm.text().strip()))
        self.ff.addRow("Keywords", self.kw)
        self.ff.addRow("Comments", self.cm)
        tabs.addTab(_scroll(w), "File")
        self.split.addWidget(ip)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(120)
        self.timer.timeout.connect(self.render)
        for keys, fn in (("Ctrl+C", self.copy_edit), ("Ctrl+V", self.paste_edit), ("Ctrl+R", self.reset),
                         ("Right", lambda: self._step(1)), ("Left", lambda: self._step(-1))):
            sc = QShortcut(QKeySequence(keys), self)
            sc.setContext(Qt.WidgetWithChildrenShortcut)
            sc.activated.connect(fn)
        self.clipboard = None

    def _slider(self, v, key, name, lo, hi, d, path, dec, suf, view) -> None:
        s = SliderRow(name, lo, hi, d, d, dec, suf, view, 74)
        s.changed.connect(lambda x, path=path: self._set(path, x, False))
        s.committed.connect(lambda x, path=path: self._set(path, x, True))
        v.addWidget(s)
        self.sl[key] = s

    # ------------------------------------------------------------ mount
    def mount(self) -> None:
        self.split.insertWidget(0, self.o.lib_panel)
        self.o.lib_panel.show()
        self.o.restore_split(self.split, "ed_photo_split", [300, 780, 320])
        self.o.library.kind.setCurrentIndex(self.o.library.kind.findData("image"))
        self.o.library.tabs.setCurrentIndex(0)
        self.refresh_album()
        if self.m is None:
            first = next((m for m in self.o.p["media"] if m["kind"] == "image"), None)
            if first:
                self.load(first["id"])

    def leave(self) -> None:
        self.o.library.kind.setCurrentIndex(0)

    def photos(self) -> list[dict]:
        f = self.filter.currentData()
        out = []
        for m in self.o.p["media"]:
            if m["kind"] != "image":
                continue
            if f == "fav" and m.get("flag") != "fav" or f == "reject" and m.get("flag") != "reject":
                continue
            if f == "edited" and not m.get("edit"):
                continue
            out.append(m)
        return out

    def refresh_album(self) -> None:
        self.album.blockSignals(True)
        self.album.clear()
        for m in self.photos():
            pm = self.o.thumb(m["path"])
            mark = {"fav": " ♥", "reject": " ✕"}.get(m.get("flag", ""), "")
            it = QListWidgetItem(QIcon(pm) if pm else QIcon(), Path(m["path"]).stem[:14] + mark +
                                 (" ●" if m.get("edit") else ""))
            it.setData(Qt.UserRole, m["id"])
            self.album.addItem(it)
            if self.m is not None and m["id"] == self.m["id"]:
                it.setSelected(True)
                self.album.setCurrentItem(it)
        self.album.blockSignals(False)

    # ------------------------------------------------------------ editing
    def load(self, mid: str | None) -> None:
        m = next((x for x in self.o.p["media"] if x["id"] == mid), None)
        if m is None or m["kind"] != "image":
            return
        self.m = m
        self.title.setText(Path(m["path"]).name)
        self.album.blockSignals(True)
        for i in range(self.album.count()):
            it = self.album.item(i)
            if it.data(Qt.UserRole) == mid and not it.isSelected():
                self.album.clearSelection()
                it.setSelected(True)
                self.album.setCurrentItem(it)
        self.album.blockSignals(False)
        self._fill()
        self._exif()
        self.render()

    def edit(self) -> dict:
        return self.m.setdefault("edit", {}) if self.m else {}

    def _fill(self) -> None:
        self._loading = True
        try:
            e = (self.m or {}).get("edit") or {}
            g = e.get("grade") or {}
            for key, s in self.sl.items():
                if key.startswith("crop_"):
                    s.set_value(float((e.get("crop") or {}).get(key[5:], 0) or 0))
                elif key == "angle":
                    s.set_value(float(e.get("angle", 0) or 0))
                elif "." in key:
                    a, b = key.split(".")
                    s.set_value(float((g.get(a) or {}).get(b, 0) or 0))
                else:
                    s.set_value(float(g.get(key, 0.435 if key == "pivot" else 0) or (0.435 if key == "pivot" else 0)))
            for b_, k in ((self.fh, "flip_h"), (self.fv, "flip_v")):
                b_.blockSignals(True)
                b_.setChecked(bool(e.get(k)))
                b_.blockSignals(False)
            for c, v in ((self.look, e.get("look", "none")), (self.ratio, (e.get("crop") or {}).get("ratio", "")),
                         (self.stars, (self.m or {}).get("rating", 0))):
                c.blockSignals(True)
                c.setCurrentIndex(max(0, c.findData(v)))
                c.blockSignals(False)
            for b_, f in ((self.fav, "fav"), (self.rej, "reject")):
                b_.blockSignals(True)
                b_.setChecked((self.m or {}).get("flag") == f)
                b_.blockSignals(False)
            self.kw.setText((self.m or {}).get("keywords", ""))
            self.cm.setText((self.m or {}).get("notes", ""))
        finally:
            self._loading = False

    def _set(self, path: tuple, value, commit: bool) -> None:
        if self._loading or not self.m:
            return
        if not self._live:
            self.o.snapshot()
            self._live = True
        d = self.edit()
        for k in path[:-1]:
            if not isinstance(d.get(k), dict):
                d[k] = {}
            d = d[k]
        d[path[-1]] = value
        self.timer.start()
        if commit:
            self._live = False
            self.o.save_timer.start()
            self._sync_timeline()

    def _sync_timeline(self) -> None:
        """Photos already on the timeline follow their Photo page edits."""
        e = self.edit()
        for c in self.o.p["clips"]:
            if c.get("path") == self.m["path"]:
                for k in ("crop", "angle", "flip_h", "flip_v", "rotate", "grade", "look"):
                    if k in e:
                        c[k] = copy.deepcopy(e[k])
        self.o.tl.update()

    def _rotate(self, d: int) -> None:
        if self.m:
            self._set(("rotate",), (int(self.edit().get("rotate", 0)) + d) % 360, True)

    def _ratio(self, *_):
        if self._loading or not self.m:
            return
        k = self.ratio.currentData()
        w, h = self.size_of.get(self.m["path"], (1600, 1200))
        if int(self.edit().get("rotate", 0)) % 180:
            w, h = h, w
        cr = ed.ratio_crop(w, h, k)
        cr["ratio"] = k
        self._set(("crop",), cr, True)
        self._fill()

    def auto(self) -> None:
        if self.view.pm is None:
            return
        from .colortools import auto_balance
        bal = auto_balance(self.view.pm.toImage())
        self.o.snapshot()
        g = self.edit().setdefault("grade", {})
        g["lift"], g["gain"] = bal["lift"], bal["gain"]
        self._fill()
        self.render()
        self.o.save_timer.start()
        self._sync_timeline()

    def reset(self) -> None:
        if not self.m:
            return
        self.o.snapshot()
        self.m["edit"] = {}
        self._fill()
        self.render()
        self.o.save_timer.start()
        self._sync_timeline()

    def copy_edit(self) -> None:
        if self.m:
            self.clipboard = copy.deepcopy(self.edit())
            self.o.toast("Edits copied. Pick other photos in the album and press Ctrl+V.")

    def paste_edit(self) -> None:
        if not self.clipboard:
            return
        ids = [it.data(Qt.UserRole) for it in self.album.selectedItems()] or ([self.m["id"]] if self.m else [])
        self.o.snapshot()
        for m in self.o.p["media"]:
            if m["id"] in ids:
                m["edit"] = copy.deepcopy(self.clipboard)
        self._fill()
        self.render()
        self.refresh_album()
        self.o.save_timer.start()
        self.o.toast(f"Pasted onto {len(ids)} photo{'s' if len(ids) != 1 else ''}.")

    def _flag(self, f: str) -> None:
        if self.m and not self._loading:
            self.m["flag"] = f
            self._fill()
            self.refresh_album()
            self.o.save_timer.start()

    def _stars(self, *_):
        if self.m and not self._loading:
            self.m["rating"] = self.stars.currentData()
            self.o.save_timer.start()

    def _meta(self, k: str, v: str) -> None:
        if self.m:
            self.m[k] = v
            self.o.save_timer.start()

    def _step(self, d: int) -> None:
        r = self.album.currentRow() + d
        if 0 <= r < self.album.count():
            self.album.setCurrentRow(r)

    def _exif(self) -> None:
        for k in self.file_info:
            self.file_info[k].setText("–")
        path = self.m["path"]
        self.file_info["File name"].setText(Path(path).name)
        try:
            from PIL import ExifTags
            im = mediaops._open_image(path)
            self.size_of[path] = im.size
            self.file_info["Resolution"].setText(f"{im.size[0]} × {im.size[1]}")
            ex = im.getexif()
            tags = {ExifTags.TAGS.get(k, k): v for k, v in ex.items()}
            try:
                tags.update({ExifTags.TAGS.get(k, k): v for k, v in ex.get_ifd(0x8769).items()})
            except Exception:
                pass
            cam = " ".join(str(tags.get(k, "")) for k in ("Make", "Model")).strip()
            iso = tags.get("ISOSpeedRatings") or tags.get("PhotographicSensitivity")
            sh = tags.get("ExposureTime")
            ap = tags.get("FNumber")
            self.file_info["Camera"].setText(cam or "–")
            self.file_info["ISO"].setText(str(iso) if iso else "–")
            if sh:
                sh = float(sh)
                self.file_info["Shutter"].setText(f"1/{round(1 / sh)} s" if 0 < sh < 1 else f"{sh:g} s")
            if ap:
                self.file_info["Aperture"].setText(f"ƒ/{float(ap):.1f}")
            self.file_info["Lens"].setText(str(tags.get("LensModel", "–")))
            self.file_info["Taken"].setText(str(tags.get("DateTimeOriginal", tags.get("DateTime", "–"))))
            bits = [x for x in (cam, f"ISO {iso}" if iso else "", self.file_info["Shutter"].text(),
                                self.file_info["Aperture"].text()) if x and x != "–"]
            self.exif.setText("  ·  ".join(bits))
        except Exception:
            self.exif.setText("")

    # ------------------------------------------------------------ preview
    def render(self) -> None:
        if not self.m:
            return
        self._n += 1
        n = self._n
        edit = {} if self.before.isChecked() else copy.deepcopy(self.edit())
        path = self.m["path"]
        side = int(max(800, min(2000, max(self.view.width(), self.view.height()) * self.devicePixelRatioF())))

        def work(tok):
            if n != self._n:
                return None
            d = mediaops.work_dir("phv")
            try:
                out = ed.photo_render(path, edit, d / "v", side, "jpg", 90)
                return out.read_bytes()
            finally:
                shutil.rmtree(d, ignore_errors=True)

        def done(data):
            if n != self._n or not data:
                return
            pm = QPixmap()
            if pm.loadFromData(data):
                self.view.show_pm(pm)
                self.hist.set_image(pm.toImage())
        submit(self.pool, work, on_done=done, on_error=lambda m: self.o.toast(m.splitlines()[0][:120]), parent=self)

    # ------------------------------------------------------------ out of the page
    def to_timeline(self) -> None:
        if self.m:
            self.o.add_media_to_timeline([self.m["id"]], at=self.o.pos)
            self.o.toast("Added to the timeline with its edits.")

    def _render_to(self, m: dict, folder: str, fmt: str, size: int, q: int) -> str:
        out = ed.out_path(folder, Path(m["path"]).stem + (" (edited)" if m.get("edit") else ""), fmt)
        return str(ed.photo_render(m["path"], m.get("edit") or {}, out, size or None, fmt, q))

    def to_bg(self) -> None:
        if not self.m:
            return
        m = copy.deepcopy(self.m)

        def done(f):
            self.o.hub._send_files("bgremove", [f])
        submit(self.pool, lambda tok: self._render_to(m, str(mediaops.work_dir("phbg")), "png", 0, 95),
               on_done=done, on_error=lambda e: self.o.toast(e.splitlines()[0][:120]), parent=self)

    def quick_export(self) -> None:
        sel = [it.data(Qt.UserRole) for it in self.album.selectedItems()]
        if self.m and self.m["id"] not in sel:
            sel = [self.m["id"]]
        ms = [copy.deepcopy(m) for m in self.o.p["media"] if m["id"] in sel]
        if not ms:
            return
        d = QuickExport(self, len(ms))
        if not d.exec():
            return
        fmt, size, q, folder = d.fmt.currentData(), d.size.currentData(), d.q.currentData(), d.folder.text()
        self.o.toast(f"Exporting {len(ms)} photo{'s' if len(ms) != 1 else ''}…", ms=60000)

        def work(prog, tok):
            out = []
            for i, m in enumerate(ms):
                prog(i / len(ms), f"Photo {i + 1} of {len(ms)}")
                out.append(self._render_to(m, folder, fmt, size, q))
            return out

        def done(files):
            for f in files:
                import os
                self.o.hub.history.add(title=Path(f).stem, url="", fmt=fmt, quality="", normalized=0, path=f,
                                       size=os.path.getsize(f), site="Photo")
            self.o.toast(f"Saved {len(files)} photo{'s' if len(files) != 1 else ''} to {Path(folder).name}.",
                         "Open folder", lambda: __import__("toolkit.ui.platform", fromlist=["x"]).reveal_in_folder(
                             files[0]))
        submit(self.pool, work, on_progress=lambda f, t: None, on_done=done,
               on_error=lambda e: self.o.toast(e.splitlines()[0][:120]), parent=self)


