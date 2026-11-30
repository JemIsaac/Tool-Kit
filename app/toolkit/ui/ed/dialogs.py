"""Project settings and Export dialogs for the Video Editor."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
                               QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget)

from ... import editor as ed
from ...settings import settings
from ..widgets import NumberEdit
from .widgets import ColourButton


def _combo(options, value) -> QComboBox:
    c = QComboBox()
    for v, t in options:
        c.addItem(t, v)
    i = c.findData(value)
    if i < 0:
        for k in range(c.count()):
            try:
                if abs(float(c.itemData(k)) - float(value)) < 0.01:
                    i = k
            except (TypeError, ValueError):
                pass
    c.setCurrentIndex(max(0, i))
    return c


class ProjectSettingsDialog(QDialog):
    """Name, shape (aspect ratio), resolution, frame rate and background - like a timeline's settings."""

    def __init__(self, parent, name: str, s: dict, new: bool = False) -> None:
        super().__init__(parent)
        self.setWindowTitle("New project" if new else "Project settings")
        self.setMinimumWidth(460)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 20, 24, 18)
        lay.setSpacing(14)
        h = QLabel("New project" if new else "Project settings")
        h.setObjectName("title")
        lay.addWidget(h)
        form = QFormLayout()
        form.setSpacing(10)
        form.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.name = QLineEdit(name)
        self.name.selectAll()
        form.addRow("Name", self.name)
        self.aspect = _combo(ed.ASPECTS, s.get("aspect", "16:9"))
        form.addRow("Shape", self.aspect)
        self.res = _combo(ed.RESOLUTIONS, s.get("res", 1080))
        form.addRow("Resolution", self.res)
        self.size_lbl = QLabel()
        self.size_lbl.setProperty("muted", True)
        form.addRow("", self.size_lbl)
        self.fps = _combo([(v, f"{t} fps") for v, t in ed.FRAME_RATES], s.get("fps", 30))
        form.addRow("Frame rate", self.fps)
        bgw = QWidget()
        bl = QHBoxLayout(bgw)
        bl.setContentsMargins(0, 0, 0, 0)
        self.bg = _combo(ed.BACKGROUNDS, s.get("bg", "blur"))
        self.bg_col = ColourButton(s.get("bg_color", "#000000"))
        bl.addWidget(self.bg, 1)
        bl.addWidget(self.bg_col)
        form.addRow("Empty space", bgw)
        lay.addLayout(form)
        hint = QLabel("“Empty space” is what fills the sides when a clip is a different shape from the project, "
                      "e.g. a phone video in a widescreen project.")
        hint.setWordWrap(True)
        hint.setProperty("muted", True)
        lay.addWidget(hint)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Create" if new else "Save")
        bb.button(QDialogButtonBox.Ok).setObjectName("primary")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        for c in (self.aspect, self.res, self.bg):
            c.currentIndexChanged.connect(self._sync)
        self._sync()

    def _sync(self) -> None:
        w, h = ed.canvas_size({"settings": self.values()})
        self.size_lbl.setText(f"{w} × {h} pixels")
        self.bg_col.setVisible(self.bg.currentData() == "color")

    def values(self) -> dict:
        return {"aspect": self.aspect.currentData(), "res": int(self.res.currentData()),
                "fps": float(self.fps.currentData()), "bg": self.bg.currentData(),
                "bg_color": self.bg_col.colour()}

    def project_name(self) -> str:
        return self.name.text().strip() or "My video"


class ExportDialog(QDialog):
    """Normal export settings: name, where, format, resolution, frame rate, quality, sound."""

    def __init__(self, parent, p: dict) -> None:
        super().__init__(parent)
        self.p = p
        self.setWindowTitle("Export")
        self.setMinimumWidth(520)
        r = settings.raw()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 20, 24, 18)
        lay.setSpacing(12)
        h = QLabel("Export")
        h.setObjectName("title")
        lay.addWidget(h)
        form = QFormLayout()
        form.setSpacing(10)
        form.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.name = QLineEdit(p.get("name", "My video"))
        form.addRow("File name", self.name)
        fw = QWidget()
        fl = QHBoxLayout(fw)
        fl.setContentsMargins(0, 0, 0, 0)
        self.folder = QLineEdit(r.value("ed_ex_folder", settings.get("output_dir")))
        browse = QPushButton("Browse…")
        browse.clicked.connect(self._browse)
        fl.addWidget(self.folder, 1)
        fl.addWidget(browse)
        form.addRow("Save to", fw)
        self.fmt = _combo(ed.EXPORT_FORMATS, r.value("ed_ex_fmt", "mp4"))
        form.addRow("Format", self.fmt)
        W, H = ed.canvas_size(p)
        res_opts = [(0, f"Same as project ({W} × {H})")]
        for v, t in reversed(ed.RESOLUTIONS):
            w2, h2 = ed.canvas_size(p, v)
            if v != p["settings"].get("res"):
                res_opts.append((v, f"{t} ({w2} × {h2})"))
        self.res = _combo(res_opts, int(r.value("ed_ex_res", 0)))
        form.addRow("Resolution", self.res)
        fps0 = p["settings"].get("fps", 30)
        self.fps = _combo([(0, f"Same as project ({fps0:g} fps)")] + [(v, f"{t} fps") for v, t in ed.FRAME_RATES],
                          0)
        form.addRow("Frame rate", self.fps)
        qw = QWidget()
        ql = QHBoxLayout(qw)
        ql.setContentsMargins(0, 0, 0, 0)
        self.quality = _combo(ed.EXPORT_QUALITY, r.value("ed_ex_q", "high"))
        self.size_mb = NumberEdit(float(r.value("ed_ex_mb", 25)), 1, 4000, 0, "MB", 70)
        ql.addWidget(self.quality, 1)
        ql.addWidget(self.size_mb)
        form.addRow("Quality", qw)
        self.estimate = QLabel()
        self.estimate.setProperty("muted", True)
        form.addRow("", self.estimate)
        lay.addLayout(form)
        snd = QLabel("Sound")
        snd.setStyleSheet("font-weight: 600;")
        lay.addWidget(snd)
        self.clean = self._check("Clearer voices (Audio Cleanup: less noise, clearer speech)", "ed_ex_clean", False)
        self.norm = self._check("Even out the loudness", "ed_ex_norm", True)
        self.duck = self._check("Music dips under people talking", "ed_ex_duck", True)
        self.fades = self._check("Fade in and out at the start and end", "ed_ex_fades", True)
        for c in (self.clean, self.norm, self.duck, self.fades):
            lay.addWidget(c)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Export")
        bb.button(QDialogButtonBox.Ok).setObjectName("primary")
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        for c in (self.fmt, self.res, self.quality):
            c.currentIndexChanged.connect(self._sync)
        self.size_mb.valueChanged.connect(lambda _v: self._sync())
        self._sync()

    def _check(self, text, key, default) -> QCheckBox:
        c = QCheckBox(text)
        c.setChecked(settings.raw().value(key, default, type=bool))
        c.toggled.connect(lambda v: settings.set(key, v))
        return c

    def _browse(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Save to…", self.folder.text())
        if d:
            self.folder.setText(d)

    def _sync(self) -> None:
        audio = self.fmt.currentData() == "wav"
        for w in (self.res, self.fps, self.quality):
            w.setEnabled(not audio)
        self.size_mb.setVisible(self.quality.currentData() == "size" and not audio)
        total = ed.total_length(self.p["clips"])
        if audio:
            mb = total * 48000 * 3 * 2 / 1e6
        elif self.quality.currentData() == "size":
            mb = self.size_mb.value()
        else:
            W, H = ed.canvas_size(self.p, int(self.res.currentData()) or None)
            bpp = {"best": 0.16, "high": 0.10, "medium": 0.06, "small": 0.03}[self.quality.currentData()]
            mb = (W * H * 30 * bpp + 200_000) * total / 8e6
        self.estimate.setText(f"About {mb:,.0f} MB · {int(total // 60)}:{int(total % 60):02d} long"
                              if mb >= 1 else f"Under 1 MB · {total:.1f} s long")

    def _ok(self) -> None:
        if not Path(self.folder.text()).exists():
            try:
                Path(self.folder.text()).mkdir(parents=True, exist_ok=True)
            except OSError:
                self.folder.setFocus()
                return
        r = settings.raw()
        r.setValue("ed_ex_folder", self.folder.text())
        r.setValue("ed_ex_fmt", self.fmt.currentData())
        r.setValue("ed_ex_res", int(self.res.currentData()))
        r.setValue("ed_ex_q", self.quality.currentData())
        r.setValue("ed_ex_mb", self.size_mb.value())
        self.accept()

    def options(self) -> dict:
        return {"format": self.fmt.currentData(), "res": int(self.res.currentData()),
                "fps": float(self.fps.currentData()), "quality": self.quality.currentData(),
                "size_mb": self.size_mb.value(), "cleanup": self.clean.isChecked(),
                "normalize": self.norm.isChecked(), "duck": self.duck.isChecked(),
                "fade_ends": self.fades.isChecked()}

    def file_name(self) -> str:
        return self.name.text().strip() or "My video"

    def out_folder(self) -> str:
        return self.folder.text()
