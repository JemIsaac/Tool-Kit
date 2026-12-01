"""Small reusable widgets: segmented control and toast messages."""
from __future__ import annotations

from PySide6.QtCore import QEasingCurve, QPoint, QPropertyAnimation, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (QAbstractButton, QButtonGroup, QFrame, QGraphicsOpacityEffect, QHBoxLayout, QLabel,
                               QLayout, QPushButton, QSizePolicy, QWidget)


class FlowLayout(QLayout):
    """Lays widgets out left to right and wraps onto the next line when there isn't room,
    so option rows never squash or cut off their text on a small window."""

    def __init__(self, parent=None, hspacing: int = 14, vspacing: int = 10) -> None:
        super().__init__(parent)
        self._items = []
        self._h, self._v = hspacing, vspacing
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item) -> None:
        if isinstance(item, QLayout):
            self.addChildLayout(item)              # so the widgets inside it get shown
        self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, i):
        return self._items[i] if 0 <= i < len(self._items) else None

    def takeAt(self, i):
        return self._items.pop(i) if 0 <= i < len(self._items) else None

    def expandingDirections(self):
        return Qt.Orientations(0)

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, w: int) -> int:
        cache = self.__dict__.setdefault("_hfw", {})
        if w not in cache:
            cache[w] = self._do(QRect(0, 0, w, 0), True)
        return cache[w]

    def invalidate(self) -> None:
        self.__dict__["_hfw"] = {}
        super().invalidate()

    def setGeometry(self, r: QRect) -> None:
        super().setGeometry(r)
        self._do(r, False)

    def sizeHint(self) -> QSize:
        w = sum(i.sizeHint().width() for i in self._items) + self._h * max(0, len(self._items) - 1)
        h = max((i.sizeHint().height() for i in self._items), default=0)
        m = self.contentsMargins()
        return QSize(w + m.left() + m.right(), h + m.top() + m.bottom())

    def minimumSize(self) -> QSize:
        s = QSize()
        for i in self._items:
            s = s.expandedTo(i.minimumSize())
        m = self.contentsMargins()
        return s + QSize(m.left() + m.right(), m.top() + m.bottom())

    def _do(self, rect: QRect, test: bool) -> int:
        m = self.contentsMargins()
        r = rect.adjusted(m.left(), m.top(), -m.right(), -m.bottom())
        x, y, line = r.x(), r.y(), 0
        # keep a label together with the control that follows it
        groups, cur = [], []
        for it in self._items:
            if it.widget() is not None and not it.widget().isVisibleTo(self.parentWidget() or it.widget()):
                continue
            cur.append(it)
            w = it.widget()
            if not (isinstance(w, QLabel) and w.property("pair")):
                groups.append(cur)
                cur = []
        if cur:
            groups.append(cur)
        for g in groups:
            gw = sum(i.sizeHint().width() for i in g) + 8 * (len(g) - 1)
            gh = max(i.sizeHint().height() for i in g)
            if x > r.x() and x + gw > r.right() + 1:
                x, y, line = r.x(), y + line + self._v, 0
            if not test:
                gx = x
                for i in g:
                    sh = i.sizeHint()
                    i.setGeometry(QRect(QPoint(gx, y + (gh - sh.height()) // 2), sh))
                    gx += sh.width() + 8
            x += gw + self._h
            line = max(line, gh)
        return y + line - rect.y() + m.bottom()


def flow_row(*items, hspacing: int = 14) -> QWidget:
    """A wrapping row. Pass widgets; a QLabel given with property pair=True stays attached to the next widget."""
    w = QWidget()
    fl = FlowLayout(w, hspacing)
    for it in items:
        fl.addWidget(it)
    w.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Minimum)
    return w


def paired(text: str) -> QLabel:
    """A muted caption that stays on the same line as the control after it in a flow_row."""
    l = QLabel(text)
    l.setProperty("muted", True)
    l.setProperty("pair", True)
    return l


class Segmented(QFrame):
    changed = Signal(object)

    def __init__(self, options: list[tuple[object, str]], value=None, obj: str = "seg", parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("segBox" if obj == "seg" else "")
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)     # never squash the button text
        lay = QHBoxLayout(self)
        lay.setContentsMargins(3, 3, 3, 3)
        lay.setSpacing(2)
        self.group = QButtonGroup(self)
        self.buttons: dict[object, QPushButton] = {}
        for key, label in options:
            b = QPushButton(label)
            b.setObjectName(obj)
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
            self.group.addButton(b)
            self.buttons[key] = b
            lay.addWidget(b)
            b.clicked.connect(lambda _=False, k=key: self.changed.emit(k))
        self.set_value(value if value is not None else options[0][0])

    def set_value(self, key) -> None:
        if key in self.buttons:
            self.buttons[key].setChecked(True)

    def value(self):
        for k, b in self.buttons.items():
            if b.isChecked():
                return k
        return None


class Switch(QAbstractButton):
    """An on/off switch (a pill with a sliding knob)."""

    def __init__(self, on: bool = False, parent=None) -> None:
        super().__init__(parent)
        self.setCheckable(True)
        self.setChecked(bool(on))
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.TabFocus)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)

    def sizeHint(self) -> QSize:
        return QSize(44, 24)

    def paintEvent(self, _e) -> None:
        from .theme import ACCENT, BORDER
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(1, 1, self.width() - 2, self.height() - 2)
        on = self.isChecked()
        track = QColor(ACCENT if on else "#3a404b")
        if not self.isEnabled():
            track = QColor(BORDER)
        p.setPen(Qt.NoPen)
        p.setBrush(track)
        p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        d = r.height() - 6
        x = r.right() - 3 - d if on else r.left() + 3
        p.setBrush(QColor("#ffffff" if self.isEnabled() else "#6b7280"))
        p.drawEllipse(QRectF(x, r.top() + 3, d, d))
        if self.hasFocus():
            p.setPen(QColor(ACCENT))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(r.adjusted(-1, -1, 1, 1), r.height() / 2 + 1, r.height() / 2 + 1)


class Chips(QWidget):
    """A row of option buttons, one selected (wraps onto more lines when it needs to)."""
    changed = Signal(object)

    def __init__(self, options: list[tuple[object, str]], value=None, parent=None) -> None:
        super().__init__(parent)
        lay = FlowLayout(self, 8, 8)
        lay.setContentsMargins(0, 0, 0, 0)
        self.group = QButtonGroup(self)
        self.buttons: dict[object, QPushButton] = {}
        for key, label in options:
            b = QPushButton(label)
            b.setObjectName("chip")
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            self.group.addButton(b)
            self.buttons[key] = b
            lay.addWidget(b)
            b.clicked.connect(lambda _=False, k=key: self.changed.emit(k))
        self.set_value(value)

    def set_value(self, key) -> None:
        b = self.buttons.get(key) or self.buttons.get(str(key))
        if b is not None:
            b.setChecked(True)

    def value(self):
        for k, b in self.buttons.items():
            if b.isChecked():
                return k
        return None


class Toast(QFrame):
    """A message that slides in at the bottom of the window, optionally with an action (e.g. Undo)."""

    def __init__(self, host: QWidget) -> None:
        super().__init__(host)
        self.setObjectName("toast")
        self.host = host
        lay = QHBoxLayout(self)
        lay.setContentsMargins(18, 10, 10, 10)
        lay.setSpacing(14)
        self.label = QLabel()
        lay.addWidget(self.label)
        self.btn = QPushButton()
        self.btn.setObjectName("primary")
        self.btn.setCursor(Qt.PointingHandCursor)
        lay.addWidget(self.btn)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.dismiss)
        self._cb = None
        self._on_expire = None
        self.btn.clicked.connect(self._clicked)
        self.fx = QGraphicsOpacityEffect(self)
        self.setGraphicsEffect(self.fx)
        self.anim = QPropertyAnimation(self.fx, b"opacity", self)
        self.anim.setDuration(160)
        self.anim.setEasingCurve(QEasingCurve.OutCubic)
        self.hide()

    def show_message(self, text: str, action: str | None = None, callback=None,
                     on_expire=None, ms: int = 6000) -> None:
        if self._on_expire:
            exp, self._on_expire = self._on_expire, None
            exp()
        self.label.setText(text)
        self.btn.setVisible(bool(action))
        self.btn.setText(action or "")
        self._cb = callback
        self._on_expire = on_expire
        self.adjustSize()
        self._place()
        self.show()
        self.raise_()
        self.anim.stop()
        self.anim.setStartValue(0.0)
        self.anim.setEndValue(1.0)
        self.anim.start()
        self.timer.start(ms)

    def _place(self) -> None:
        self.adjustSize()
        w = min(self.sizeHint().width(), self.host.width() - 40)
        self.resize(w, self.sizeHint().height())
        self.move((self.host.width() - w) // 2, self.host.height() - self.height() - 70)

    def _clicked(self) -> None:
        cb, self._cb = self._cb, None
        self._on_expire = None
        self.hide()
        if cb:
            cb()

    def dismiss(self) -> None:
        exp, self._on_expire = self._on_expire, None
        self.hide()
        if exp:
            exp()


class NumberEdit(QWidget):
    """A plain text box for numbers (with an optional unit) - easier to type in than a spin box."""
    valueChanged = Signal(float)

    def __init__(self, value: float, lo: float, hi: float, decimals: int = 0, suffix: str = "",
                 width: int = 90, parent=None) -> None:
        super().__init__(parent)
        from PySide6.QtCore import QLocale
        from PySide6.QtGui import QDoubleValidator
        from PySide6.QtWidgets import QLineEdit
        self.lo, self.hi, self.decimals = lo, hi, decimals
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        self.edit = QLineEdit()
        self.edit.setFixedWidth(width)
        self.edit.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        v = QDoubleValidator(lo, hi, decimals, self.edit)
        v.setNotation(QDoubleValidator.StandardNotation)
        v.setLocale(QLocale.c())
        self.edit.setValidator(v)
        lay.addWidget(self.edit)
        if suffix:
            s = QLabel(suffix)
            s.setProperty("muted", True)
            lay.addWidget(s)
        self._value = value
        self.setValue(value)
        self.edit.textEdited.connect(self._edited)
        self.edit.editingFinished.connect(self._finished)

    def value(self) -> float:
        return self._value

    def setValue(self, v: float) -> None:
        v = max(self.lo, min(self.hi, float(v)))
        self._value = v
        self.edit.setText(f"{v:.{self.decimals}f}")

    def _parse(self) -> float | None:
        try:
            return float(self.edit.text().replace(",", "."))
        except ValueError:
            return None

    def _edited(self) -> None:
        v = self._parse()
        if v is not None and self.lo <= v <= self.hi:
            self._value = v
            self.valueChanged.emit(v)

    def _finished(self) -> None:
        v = self._parse()
        self.setValue(self._value if v is None else v)
        self.valueChanged.emit(self._value)

    def setEnabled(self, on: bool) -> None:
        super().setEnabled(on)
        self.edit.setEnabled(on)


def paint_empty(view, icon_name: str, title: str, hint: str) -> None:
    """Draw the standard 'drop files here' empty state in a list's viewport (same look as every tool)."""
    from PySide6.QtGui import QColor, QFont, QPainter
    from . import icons
    vp = view.viewport()
    p = QPainter(vp)
    r = vp.rect()
    pm = icons.pixmap(icon_name, "#4a515e", 40)
    dpr = pm.devicePixelRatio() or 1
    iw = int(pm.width() / dpr)
    top = r.center().y() - 60
    p.drawPixmap(r.center().x() - iw // 2, top, pm)
    f = QFont(view.font())
    f.setPointSizeF(f.pointSizeF() * 1.25)
    f.setBold(True)
    p.setFont(f)
    p.setPen(QColor("#eceef2"))
    p.drawText(r.adjusted(20, top - r.top() + iw + 14, -20, 0), Qt.AlignHCenter | Qt.AlignTop, title)
    p.setFont(view.font())
    p.setPen(QColor("#8b93a1"))
    p.drawText(r.adjusted(30, top - r.top() + iw + 46, -30, 0), Qt.AlignHCenter | Qt.AlignTop | Qt.TextWordWrap,
               hint)
    p.end()
