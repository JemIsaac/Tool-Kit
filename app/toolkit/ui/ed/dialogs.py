"""Project settings and Export dialogs for the Video Editor."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
                               QVBoxLayout, QWidget)

from ... import editor as ed
from ...settings import settings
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


