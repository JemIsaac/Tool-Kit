"""Color page (like DaVinci Resolve's): Gallery · Viewer · Scopes on top, the clips as thumbnails in the
middle, and grading palettes underneath: Primaries (Lift/Gamma/Gain/Offset wheels), Curves, LUTs & Looks,
Effects and Sizing. Grades are stored on each clip and exported exactly as seen when paused."""
from __future__ import annotations

import copy
import json
import shutil
import uuid
from pathlib import Path

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QIcon, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (QFileDialog, QGridLayout, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
                               QMenu, QPushButton, QSplitter, QTabWidget, QVBoxLayout, QWidget)

from ... import editor as ed
from ...paths import data_dir
from .. import icons
from ..theme import MUTED
from ..widgets import Segmented
from .colortools import CurveEditor, ScopeView, WheelRow, auto_balance, histogram_y
from .widgets import Panel, SliderRow, row, section, tool_button

ADJUST = [("temperature", "Temp", -1.0, 1.0, 0.0), ("tint", "Tint", -1.0, 1.0, 0.0),
          ("contrast", "Contrast", -1.0, 1.0, 0.0), ("pivot", "Pivot", 0.1, 0.9, 0.435),
          ("md", "Mid detail", -1.0, 1.0, 0.0), ("boost", "Color boost", -1.0, 1.0, 0.0),
          ("shadows", "Shadows", -1.0, 1.0, 0.0), ("highlights", "Highlights", -1.0, 1.0, 0.0),
          ("saturation", "Saturation", -1.0, 1.0, 0.0), ("hue", "Hue", -180.0, 180.0, 0.0),
          ("exposure", "Exposure", -2.0, 2.0, 0.0)]
EFFECTS = [("denoise", "Noise reduction"), ("blur", "Blur"), ("sharpen", "Sharpen"), ("grain", "Film grain"),
           ("vignette", "Vignette")]


class ColorPage(QWidget):
    def __init__(self, owner) -> None:
        super().__init__()
        self.o = owner
        self._loading = False
        self._live = False
        self.clipboard: dict | None = None
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        self.vsplit = QSplitter(Qt.Vertical)
        self.vsplit.setChildrenCollapsible(False)
        self.vsplit.setHandleWidth(6)
        root.addWidget(self.vsplit)
        # ---- top: gallery | viewer | scopes
        self.top = QSplitter(Qt.Horizontal)
        self.top.setChildrenCollapsible(False)
        self.top.setHandleWidth(6)
        gp = Panel("Gallery")
        gp.setMinimumWidth(170)
        grab = tool_button("camera", "Grab a still of this grade (Ctrl+Alt+G)", self.grab_still)
        gp.head.addWidget(grab)
        self.gallery = QListWidget()
        self.gallery.setViewMode(QListWidget.IconMode)
        self.gallery.setIconSize(QSize(128, 72))
        self.gallery.setGridSize(QSize(138, 98))
        self.gallery.setResizeMode(QListWidget.Adjust)
        self.gallery.setMovement(QListWidget.Static)
        self.gallery.setStyleSheet("QListWidget { background: transparent; border: none; }")
        self.gallery.itemDoubleClicked.connect(lambda it: self.apply_still(it.data(Qt.UserRole)))
        self.gallery.setContextMenuPolicy(Qt.CustomContextMenu)
        self.gallery.customContextMenuRequested.connect(self._gallery_menu)
        gp.v.addWidget(self.gallery, 1)
        tip = QLabel("Double-click a still to copy its grade onto the selected clips.")
        tip.setWordWrap(True)
        tip.setProperty("muted", True)
        gp.v.addWidget(tip)
        self.top.addWidget(gp)
        self.viewer_slot = 1
        sp = Panel("Scopes")
        sp.setMinimumWidth(220)
        self.scopes = ScopeView()
        sp.v.addWidget(self.scopes, 1)
        self.top.addWidget(sp)
        self.vsplit.addWidget(self.top)
        # ---- clip thumbnails
        cp = Panel()
        cp.setMinimumHeight(122)
        cp.setMaximumHeight(150)
        self.strip = QListWidget()
        self.strip.setFlow(QListWidget.LeftToRight)
        self.strip.setWrapping(False)
        self.strip.setViewMode(QListWidget.IconMode)
        self.strip.setIconSize(QSize(112, 63))
        self.strip.setGridSize(QSize(124, 96))
        self.strip.setMinimumHeight(104)
        self.strip.setMovement(QListWidget.Static)
        self.strip.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.strip.setSelectionMode(QListWidget.ExtendedSelection)
        self.strip.setStyleSheet("QListWidget { background: transparent; border: none; }"
                                 "QListWidget::item:selected { background: rgba(255,197,49,0.22); }")
        self.strip.itemSelectionChanged.connect(self._strip_selected)
        cp.v.addWidget(self.strip)
        self.vsplit.addWidget(cp)
        # ---- palettes
        pp = Panel()
        bar = QHBoxLayout()
        bar.setSpacing(4)
        self.clip_lbl = QLabel("")
        self.clip_lbl.setStyleSheet("font-weight: 600;")
        bar.addWidget(self.clip_lbl)
        bar.addStretch(1)
        for icon, text, tip_, fn in (("sparkle", "Auto", "Automatic colour balance for this clip", self.auto),
                                     ("copy", "Copy", "Copy this grade (Ctrl+C)", self.copy_grade),
                                     ("paste", "Paste", "Paste the grade onto the selected clips (Ctrl+V)",
                                      self.paste_grade),
                                     ("grid", "All clips", "Use this grade on every clip", self.grade_all),
                                     ("retry", "Reset", "Reset this clip's grade", self.reset)):
            bar.addWidget(tool_button(icon, tip_, fn, text=text))
        self.split_b = tool_button("transition", "Before / after split in the viewer", self._split, True,
                                   "Compare")
        bar.addWidget(self.split_b)
        pp.v.addLayout(bar)
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        pp.v.addWidget(self.tabs, 1)
        self._build_primaries()
        self._build_curves()
        self._build_luts()
        self._build_effects()
        self._build_sizing()
        self.vsplit.addWidget(pp)
        for keys, fn in (("Ctrl+C", self.copy_grade), ("Ctrl+V", self.paste_grade),
                         ("Ctrl+Alt+G", self.grab_still)):
            sc = QShortcut(QKeySequence(keys), self)
            sc.setContext(Qt.WidgetWithChildrenShortcut)
            sc.activated.connect(fn)

    # ------------------------------------------------------------ mounting the shared viewer
    def mount(self) -> None:
        self.top.insertWidget(self.viewer_slot, self.o.vp)
        self.o.restore_split(self.top, "ed_col_top", [230, 760, 330])
        self.o.restore_split(self.vsplit, "ed_col_v", [430, 110, 330])
        self.refresh()

    # ------------------------------------------------------------ palettes
    def _grid_sliders(self, keys, cols: int = 3) -> tuple[QWidget, dict]:
        w = QWidget()
        gl = QGridLayout(w)
        gl.setContentsMargins(0, 4, 0, 0)
        gl.setHorizontalSpacing(18)
        gl.setVerticalSpacing(6)
        out = {}
        for i, (key, name, lo, hi, d) in enumerate(keys):
            dec = 0 if hi > 2 else 2
            s = SliderRow(name, lo, hi, d, d, dec, "", 1.0 if hi > 2 else 100.0, 80)
            s.changed.connect(lambda v, key=key: self._set(("grade", key), v, False))
            s.committed.connect(lambda v, key=key: self._set(("grade", key), v, True))
            gl.addWidget(s, i // cols, i % cols)
            out[key] = s
        return w, out

    def _build_primaries(self) -> None:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(4, 6, 4, 4)
        self.wheels = WheelRow()
        self.wheels.changed.connect(lambda k, val: self._set(("grade", k), val, False))
        self.wheels.committed.connect(lambda k, val: self._set(("grade", k), val, True))
        v.addWidget(self.wheels, 1)
        g, self.adj = self._grid_sliders(ADJUST, 4)
        v.addWidget(g)
        self.tabs.addTab(w, "Primaries")

    def _build_curves(self) -> None:
        w = QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(4, 6, 4, 4)
        self.curve = CurveEditor()
        self.curve.committed.connect(lambda c: self._set(("grade", "curves"), copy.deepcopy(c), True))
        h.addWidget(self.curve, 1)
        side = QVBoxLayout()
        self.cch = Segmented([("y", "Y"), ("r", "R"), ("g", "G"), ("b", "B")], "y")
        self.cch.changed.connect(self.curve.set_channel)
        side.addWidget(self.cch)
        tip = QLabel("Click to add a point and drag it. Right-click a point to remove it. Double-click the "
                     "background to reset this channel.")
        tip.setWordWrap(True)
        tip.setProperty("muted", True)
        side.addWidget(tip)
        rs = QPushButton("Reset all curves")
        rs.clicked.connect(lambda: self._set(("grade", "curves"), {}, True))
        side.addWidget(rs)
        side.addStretch(1)
        h.addLayout(side)
        self.tabs.addTab(w, "Curves")

    def _build_luts(self) -> None:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(4, 6, 4, 4)
        v.addWidget(section("LUT"))
        self.lut_lbl = QLabel("No LUT")
        self.lut_lbl.setProperty("muted", True)
        lb = QPushButton("Load a .cube LUT…")
        lb.clicked.connect(self._load_lut)
        cl = QPushButton("Remove")
        cl.clicked.connect(lambda: self._set(("grade", "lut"), "", True))
        v.addWidget(row(lb, cl, self.lut_lbl))
        v.addWidget(section("Looks"))
        looks = QWidget()
        gl = QGridLayout(looks)
        gl.setContentsMargins(0, 0, 0, 0)
        for i, (k, t) in enumerate(ed.LOOKS):
            b = QPushButton(t)
            b.clicked.connect(lambda _=False, k=k: self._set(("look",), k, True))
            gl.addWidget(b, i // 4, i % 4)
        v.addWidget(looks)
        v.addStretch(1)
        self.tabs.addTab(w, "LUTs && Looks")

    def _build_effects(self) -> None:
        g, self.fx = self._grid_sliders([(k, n, 0.0, 1.0, 0.0) for k, n in EFFECTS], 2)
        w = QWidget()
        v = QVBoxLayout(w)
        v.addWidget(g)
        v.addStretch(1)
        self.tabs.addTab(w, "Effects")

    def _build_sizing(self) -> None:
        w = QWidget()
        gl = QGridLayout(w)
        gl.setHorizontalSpacing(18)
        self.sz = {}
        for i, (key, name, lo, hi, d, view, suf) in enumerate(
                [("scale", "Zoom", 0.5, 4.0, 1.0, 100, "%"), ("pos_x", "Pan", -1.0, 1.0, 0.0, 100, "%"),
                 ("pos_y", "Tilt", -1.0, 1.0, 0.0, 100, "%"), ("angle", "Straighten", -45.0, 45.0, 0.0, 1, "°")]):
            s = SliderRow(name, lo, hi, d, d, 0 if view == 100 else 1, suf, view, 80)
            s.changed.connect(lambda v, key=key: self._set((key,), v, False))
            s.committed.connect(lambda v, key=key: self._set((key,), v, True))
            gl.addWidget(s, i // 2, i % 2)
            self.sz[key] = s
        for i, (key, name) in enumerate((("l", "Crop left"), ("r", "Crop right"), ("t", "Crop top"),
                                         ("b", "Crop bottom"))):
            s = SliderRow(name, 0.0, 0.45, 0.0, 0.0, 0, "%", 100, 80)
            s.changed.connect(lambda v, key=key: self._set(("crop", key), v, False))
            s.committed.connect(lambda v, key=key: self._set(("crop", key), v, True))
            gl.addWidget(s, 2 + i // 2, i % 2)
            self.sz["crop_" + key] = s
        self.fit = Segmented([("fit", "Fit"), ("fill", "Fill")], "fit")
        self.fit.changed.connect(lambda k: self._set(("fit",), k, True))
        gl.addWidget(row("Framing", self.fit), 4, 0)
        self.tabs.addTab(w, "Sizing")

    # ------------------------------------------------------------ target clips
    def current(self) -> dict | None:
        clips = self.o.p["clips"]
        for c in clips:
            if c["id"] in self.o.sel and c["kind"] != "title":
                return c
        i, _ = ed.clip_at(clips, self.o.pos)
        if i >= 0 and clips[i]["kind"] != "title":
            return clips[i]
        return None

    def targets(self) -> list[dict]:
        sel = [c for c in self.o.p["clips"] if c["id"] in self.o.sel and c["kind"] != "title"]
        if sel:
            return sel
        c = self.current()
        return [c] if c else []

    def _set(self, path: tuple, value, commit: bool) -> None:
        if self._loading:
            return
        items = self.targets()
        if not items:
            return
        if not self._live:
            self.o.snapshot()
            self._live = True
        for c in items:
            d = c
            for k in path[:-1]:
                if not isinstance(d.get(k), dict):
                    d[k] = {}
                d = d[k]
            d[path[-1]] = copy.deepcopy(value)
        if commit:
            self._live = False
            self.o.after_edit()
        else:
            self.o.viewer_refresh()

    # ------------------------------------------------------------ actions
    def auto(self) -> None:
        img = self.o.viewer.original_image() or self.o.viewer.current_image()
        if img is None:
            self.o.toast("Pause on the clip first, so there's a frame to look at.")
            return
        bal = auto_balance(img)
        self.o.snapshot()
        for c in self.targets():
            g = c.setdefault("grade", {})
            g["lift"], g["gain"] = bal["lift"], bal["gain"]
        self.o.after_edit()
        self.o.toast("Balanced the blacks, whites and colour cast.", "Undo", self.o.undo)

    def copy_grade(self) -> None:
        c = self.current()
        if c:
            self.clipboard = {k: copy.deepcopy(c.get(k)) for k in ("grade", "look")}
            self.o.toast("Grade copied. Select clips and press Ctrl+V to paste it.")

    def paste_grade(self) -> None:
        if not self.clipboard:
            return
        self.o.snapshot()
        for c in self.targets():
            for k, v in self.clipboard.items():
                c[k] = copy.deepcopy(v)
        self.o.after_edit()

    def grade_all(self) -> None:
        c = self.current()
        if not c:
            return
        self.o.snapshot()
        for x in self.o.p["clips"]:
            if x["kind"] != "title" and x is not c:
                x["grade"], x["look"] = copy.deepcopy(c.get("grade") or {}), c.get("look", "none")
        self.o.after_edit()
        self.o.toast("Every clip now has this grade.", "Undo", self.o.undo)

    def reset(self) -> None:
        self.o.snapshot()
        for c in self.targets():
            c["grade"], c["look"] = {}, "none"
        self.o.after_edit()

    def _split(self, on: bool) -> None:
        self.o.viewer.compare = on
        self.o.viewer.update()
        self.o.exact_timer.start()

    def _load_lut(self) -> None:
        f, _ = QFileDialog.getOpenFileName(self, "Load a LUT", str(Path.home()), "LUT (*.cube *.3dl *.dat *.m3d)")
        if not f:
            return
        d = data_dir() / "luts"
        d.mkdir(parents=True, exist_ok=True)
        dst = d / Path(f).name
        try:
            if Path(f).resolve() != dst.resolve():
                shutil.copy2(f, dst)
        except OSError:
            dst = Path(f)
        self._set(("grade", "lut"), str(dst), True)

    # ------------------------------------------------------------ gallery
    def _gallery_dir(self) -> Path:
        d = data_dir() / "gallery"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def grab_still(self) -> None:
        c = self.current()
        img = self.o.viewer.current_image()
        if not c or img is None:
            self.o.toast("Pause on a clip to grab a still.")
            return
        sid = uuid.uuid4().hex[:8]
        f = self._gallery_dir() / f"{sid}.jpg"
        img.scaledToWidth(320, Qt.SmoothTransformation).save(str(f), "JPG", 88)
        self.o.p.setdefault("gallery", []).append({"id": sid, "file": str(f), "grade": copy.deepcopy(c.get("grade")),
                                                   "look": c.get("look", "none"),
                                                   "name": f"Still {len(self.o.p['gallery']) + 1}"})
        self.o.save_timer.start()
        self.refresh_gallery()

    def apply_still(self, sid: str) -> None:
        st = next((s for s in self.o.p.get("gallery", []) if s["id"] == sid), None)
        if not st:
            return
        self.o.snapshot()
        for c in self.targets():
            c["grade"], c["look"] = copy.deepcopy(st.get("grade") or {}), st.get("look", "none")
        self.o.after_edit()

    def _gallery_menu(self, pos) -> None:
        it = self.gallery.itemAt(pos)
        if not it:
            return
        sid = it.data(Qt.UserRole)
        m = QMenu(self)
        m.addAction(icons.icon("paste", MUTED, 16), "Apply grade to selected clips", lambda: self.apply_still(sid))
        m.addAction(icons.icon("trash", MUTED, 16), "Delete still", lambda: self._del_still(sid))
        m.exec(self.gallery.viewport().mapToGlobal(pos))

    def _del_still(self, sid: str) -> None:
        self.o.p["gallery"] = [s for s in self.o.p.get("gallery", []) if s["id"] != sid]
        self.o.save_timer.start()
        self.refresh_gallery()

    def refresh_gallery(self) -> None:
        self.gallery.clear()
        for s in self.o.p.get("gallery", []):
            it = QListWidgetItem(QIcon(QPixmap(s["file"])), s.get("name", "Still"))
            it.setData(Qt.UserRole, s["id"])
            self.gallery.addItem(it)

    # ------------------------------------------------------------ refresh
    def _strip_selected(self) -> None:
        if self._loading:
            return
        ids = [it.data(Qt.UserRole) for it in self.strip.selectedItems()]
        if not ids:
            return
        self.o.select(ids)
        clips = self.o.p["clips"]
        st = ed.starts(clips)
        for c, s in zip(clips, st):
            if c["id"] == ids[-1]:
                self.o.seek(s + ed.clip_len(c) / 2)
        self.refresh(strip=False)

    def refresh(self, strip: bool = True) -> None:
        self._loading = True
        try:
            if strip:
                self.strip.clear()
                for n, c in enumerate(self.o.p["clips"], 1):
                    if c["kind"] == "title":
                        continue
                    pm = self.o.thumb(c["path"])
                    graded = not ed.grade_is_neutral(c.get("grade"), c.get("look", "none"))
                    it = QListWidgetItem(QIcon(pm) if pm else QIcon(), f"{n:02d}{'  ◐' if graded else ''}")
                    it.setData(Qt.UserRole, c["id"])
                    self.strip.addItem(it)
                    it.setSelected(c["id"] in self.o.sel)
                self.refresh_gallery()
            c = self.current()
            self.clip_lbl.setText(("Clip: " + Path(c["path"]).name) if c else "No clip under the playhead")
            g = (c or {}).get("grade") or {}
            for k, w in self.wheels.wheels.items():
                w.set_values(g.get(k))
            for key, s in {**self.adj, **self.fx}.items():
                d = 0.435 if key == "pivot" else 0.0
                s.set_value(float(g.get(key, d) if g.get(key) is not None else d))
            self.curve.set_curves(g.get("curves"))
            self.lut_lbl.setText(Path(g["lut"]).name if g.get("lut") else "No LUT")
            for key in ("scale", "pos_x", "pos_y", "angle"):
                self.sz[key].set_value(float((c or {}).get(key, 1.0 if key == "scale" else 0.0) or
                                             (1.0 if key == "scale" else 0.0)))
            cr = (c or {}).get("crop") or {}
            for k in "lrtb":
                self.sz["crop_" + k].set_value(float(cr.get(k, 0) or 0))
            self.fit.set_value((c or {}).get("fit", "fit"))
        finally:
            self._loading = False
            self._live = False

    def frame_ready(self, img) -> None:
        """A new exact frame arrived: update the scopes and the curves' histogram."""
        if not self.isVisible() or img is None:
            return
        self.scopes.set_image(img)
        self.curve.hist = histogram_y(img)
        self.curve.update()


def grade_json(c: dict) -> str:
    return json.dumps([c.get("grade"), c.get("look")], sort_keys=True)
