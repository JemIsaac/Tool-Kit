"""'What would you like to do?' - shown when files are dropped (or pasted) on the home page."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QSizePolicy,
                               QVBoxLayout)

from . import icons
from .hub import TOOLS
from .theme import BORDER, BORDER_STRONG, ICON, SURFACE, SURFACE_2, SURFACE_HOVER

# what each tool would do with the dropped files, by kind of file
ACTIONS = {
    "image": [("bgremove", "Remove the background"), ("convert", "Convert or resize"),
              ("slideshow", "Make a slideshow"), ("editor", "Edit in the Video Editor")],
    "media": [("editor", "Edit in the Video Editor"), ("download", "Trim or convert"), ("compress", "Make smaller"), ("convert", "Change format"),
              ("joinsplit", "Join or split"), ("cleanup", "Clean up the sound")],
    "mixed": [("editor", "Edit in the Video Editor"), ("slideshow", "Make a slideshow"),
              ("convert", "Convert everything")],
}


def actions_for(kinds: set[str]) -> list[tuple[str, str]]:
    if kinds <= {"image"}:
        return ACTIONS["image"]
    if kinds <= {"video", "audio"}:
        acts = list(ACTIONS["media"])
        if kinds == {"audio"}:
            acts = [a for a in acts if a[0] not in ("compress", "editor")]
        return acts
    return ACTIONS["mixed"]


class ChoiceCard(QFrame):
    clicked = Signal(str)

    def __init__(self, key: str, action: str) -> None:
        super().__init__()
        info = {t[0]: t for t in TOOLS}[key]
        _k, title, _blurb, icon, _kw = info
        self.key = key
        self.setCursor(Qt.PointingHandCursor)
        self.setObjectName("choice")
        self.setStyleSheet(f"QFrame#choice {{ background: {SURFACE}; border: 1px solid {BORDER}; border-radius: 12px; }}"
                           f"QFrame#choice:hover {{ border-color: {BORDER_STRONG}; background: {SURFACE_HOVER}; }}")
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(16, 12, 16, 12)
        lay.setSpacing(12)
        badge = QLabel()
        badge.setFixedSize(40, 40)
        badge.setAlignment(Qt.AlignCenter)
        badge.setStyleSheet(f"background: {SURFACE_2}; border-radius: 8px;")
        badge.setPixmap(icons.pixmap(icon, ICON, 20))
        lay.addWidget(badge, 0, Qt.AlignTop)
        v = QVBoxLayout()
        v.setSpacing(2)
        a = QLabel(action)
        a.setStyleSheet("font-size: 10.5pt; font-weight: 600;")
        a.setWordWrap(True)
        v.addWidget(a)
        t = QLabel(title)
        t.setProperty("muted", True)
        t.setWordWrap(True)
        v.addWidget(t)
        lay.addLayout(v, 1)

    def mouseReleaseEvent(self, e) -> None:
        if e.button() == Qt.LeftButton and self.rect().contains(e.position().toPoint()):
            self.clicked.emit(self.key)


class ToolPicker(QDialog):
    def __init__(self, parent, files: list[str], kinds: set[str]) -> None:
        super().__init__(parent)
        self.choice: str | None = None
        self.setWindowTitle("Choose a tool")
        self.setMinimumWidth(520)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(26, 22, 26, 20)
        lay.setSpacing(14)
        n = len(files)
        what = ("photo" if kinds <= {"image"} else "video" if kinds <= {"video"}
                else "recording" if kinds <= {"audio"} else "file")
        h = QLabel(f"What would you like to do with {'this' if n == 1 else f'these {n}'} {what}{'' if n == 1 else 's'}?")
        h.setObjectName("title")
        h.setWordWrap(True)
        lay.addWidget(h)
        names = ", ".join(Path(f).name for f in files[:3]) + (f" and {n - 3} more" if n > 3 else "")
        sub = QLabel(names)
        sub.setProperty("muted", True)
        sub.setWordWrap(True)
        lay.addWidget(sub)
        grid = QGridLayout()
        grid.setSpacing(10)
        for i, (key, action) in enumerate(actions_for(kinds)):
            card = ChoiceCard(key, action)
            card.clicked.connect(self._pick)
            grid.addWidget(card, i // 2, i % 2)
        lay.addLayout(grid)
        row = QHBoxLayout()
        row.addStretch(1)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        row.addWidget(cancel)
        lay.addLayout(row)

    def _pick(self, key: str) -> None:
        self.choice = key
        self.accept()
