"""Small building blocks for the Video Editor panels."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QColorDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton, QSizePolicy,
                               QSlider, QVBoxLayout, QWidget)

# compact controls inside the editor (the rest of the app keeps its roomier look)
DENSE_QSS = """
QWidget#edDense QComboBox, QWidget#edDense QLineEdit, QWidget#edDense QPushButton, QWidget#edDense QToolButton,
QWidget#edDense QAbstractSpinBox { min-height: 26px; border-radius: 6px; }
QWidget#edDense QLineEdit { padding: 0 6px; }
QWidget#edDense QPushButton { padding: 0 10px; }
QWidget#edDense QLabel#sec { font-weight: 600; color: #c9ced8; padding-top: 6px; }
QFrame#edPanel { background: #16181d; border: 1px solid #23272f; border-radius: 10px; }
QFrame#edTop { background: transparent; }
QToolButton#tb { background: transparent; border-radius: 6px; min-height: 28px; min-width: 28px; padding: 0 6px; }
QToolButton#tb:hover { background: #2b303a; }
QToolButton#tb:checked { background: rgba(76,141,255,0.20); }
QSplitter::handle { background: #111317; }
QSplitter::handle:hover { background: #4c8dff; }
QTabBar::tab { background: transparent; color: #8b93a1; padding: 5px 7px; border: none; font-weight: 600; }
QTabBar::tab:selected { color: #eceef2; border-bottom: 2px solid #4c8dff; }
QTabBar::tab:hover { color: #eceef2; }
QTabWidget::pane { border: none; }
QPushButton#pageTab { background: transparent; color: #8b93a1; min-width: 96px; min-height: 30px; border-radius: 8px;
                      font-weight: 600; }
QPushButton#pageTab:hover { background: #1d2027; color: #eceef2; }
QPushButton#pageTab:checked { background: #232730; color: #ffffff; border-bottom: 2px solid #4c8dff; }
"""


def fmt_time(t: float, frames: float | None = None) -> str:
    t = max(0.0, t)
    m, s = divmod(t, 60)
    if frames:
        f = int(round((s - int(s)) * frames))
        return f"{int(m):02d}:{int(s):02d}:{min(f, int(frames) - 1):02d}"
    return f"{int(m)}:{s:04.1f}"


def section(text: str) -> QLabel:
    l = QLabel(text)
    l.setObjectName("sec")
    return l


class SliderRow(QWidget):
    """Label · slider · value. Double-click the label (or the value) to reset."""
    changed = Signal(float)        # while dragging (live)
    committed = Signal(float)      # on release / typed value (one undo step)

    def __init__(self, text: str, lo: float, hi: float, value: float = 0.0, default: float = 0.0,
                 decimals: int = 2, suffix: str = "", scale_view: float = 1.0, label_w: int = 70) -> None:
        super().__init__()
        self.lo, self.hi, self.default, self.decimals = lo, hi, default, decimals
        self.view = scale_view          # e.g. 100 to show 1.25 as 125
        self.suffix = suffix
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        self.lbl = QLabel(text)
        self.lbl.setProperty("muted", True)
        self.lbl.setFixedWidth(label_w)
        self.lbl.setToolTip("Double-click to reset")
        lay.addWidget(self.lbl)
        self.s = QSlider(Qt.Horizontal)
        self.s.setRange(0, 1000)
        self.s.setMinimumWidth(50)
        lay.addWidget(self.s, 1)
        self.e = QLineEdit()
        self.e.setFixedWidth(50)
        self.e.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        lay.addWidget(self.e)
        self._v = value
        self.set_value(value)
        self.s.valueChanged.connect(self._slid)
        self.s.sliderReleased.connect(lambda: self.committed.emit(self._v))
        self.e.editingFinished.connect(self._typed)
        self.lbl.mouseDoubleClickEvent = lambda e: self._reset()

    def _to_slider(self, v: float) -> int:
        return int(round((v - self.lo) / (self.hi - self.lo) * 1000))

    def _show(self, v: float) -> None:
        dv = v * self.view
        self.e.setText((f"{dv:.{max(0, self.decimals)}f}").rstrip("0").rstrip(".") if self.decimals else
                       f"{dv:.0f}")
        if self.suffix:
            self.e.setText(self.e.text() + self.suffix)

    def set_value(self, v: float) -> None:
        self._v = max(self.lo, min(self.hi, float(v)))
        self.s.blockSignals(True)
        self.s.setValue(self._to_slider(self._v))
        self.s.blockSignals(False)
        self._show(self._v)

    def value(self) -> float:
        return self._v

    def _slid(self, i: int) -> None:
        self._v = self.lo + (self.hi - self.lo) * i / 1000
        if abs(self._v - self.default) < (self.hi - self.lo) * 0.012:     # gentle snap to the default
            self._v = self.default
        self._show(self._v)
        self.changed.emit(self._v)
        if not self.s.isSliderDown():                                   # keyboard / click on the groove
            self.committed.emit(self._v)

    def _typed(self) -> None:
        try:
            v = float(self.e.text().replace(self.suffix, "").replace("%", "").strip()) / self.view
        except ValueError:
            self._show(self._v)
            return
        self.set_value(v)
        self.changed.emit(self._v)
        self.committed.emit(self._v)

    def _reset(self) -> None:
        self.set_value(self.default)
        self.changed.emit(self._v)
        self.committed.emit(self._v)


class ColourButton(QPushButton):
    picked = Signal(str)

    def __init__(self, colour: str = "#ffffff", alpha: bool = False) -> None:
        super().__init__()
        self.alpha = alpha
        self.setFixedSize(46, 26)
        self.setCursor(Qt.PointingHandCursor)
        self.set_colour(colour)
        self.clicked.connect(self._pick)

    def set_colour(self, c: str) -> None:
        self._c = c or "#ffffff"
        self.setStyleSheet(f"QPushButton {{ background: {self._c}; border: 1px solid #3a404c; border-radius: 6px; }}")

    def colour(self) -> str:
        return self._c

    def _pick(self) -> None:
        c = QColorDialog.getColor(QColor(self._c), self, "Choose a colour")
        if c.isValid():
            self.set_colour(c.name())
            self.picked.emit(c.name())


def row(*widgets, stretch_last: bool = False) -> QWidget:
    w = QWidget()
    l = QHBoxLayout(w)
    l.setContentsMargins(0, 0, 0, 0)
    l.setSpacing(6)
    for x in widgets:
        if isinstance(x, str):
            lb = QLabel(x)
            lb.setProperty("muted", True)
            lb.setFixedWidth(70)
            l.addWidget(lb)
        else:
            l.addWidget(x)
    if not stretch_last:
        l.addStretch(1)
    return w


def tool_button(icon_name: str, tip: str, slot=None, checkable: bool = False, text: str = ""):
    from PySide6.QtCore import QSize
    from PySide6.QtWidgets import QToolButton
    from .. import icons
    b = QToolButton()
    b.setObjectName("tb")
    b.setIcon(icons.icon(icon_name, "#c9ced8", 16))
    b.setIconSize(QSize(16, 16))
    b.setToolTip(tip)
    b.setCheckable(checkable)
    if text:
        b.setText(text)
        b.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
    if slot:
        (b.toggled if checkable else b.clicked).connect(slot)
    return b


class Panel(QFrame):
    """A rounded panel with an optional title row."""

    def __init__(self, title: str = "") -> None:
        super().__init__()
        self.setObjectName("edPanel")
        self.v = QVBoxLayout(self)
        self.v.setContentsMargins(10, 8, 10, 10)
        self.v.setSpacing(6)
        if title:
            self.head = QHBoxLayout()
            t = QLabel(title)
            t.setStyleSheet("font-weight: 600; color: #c9ced8;")
            self.head.addWidget(t)
            self.head.addStretch(1)
            self.v.addLayout(self.head)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
