"""Small helpers for laying out tool option strips."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QComboBox, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from ...settings import settings
from ..helpmode import set_help


def label(text: str) -> QLabel:
    l = QLabel(text)
    l.setProperty("muted", True)
    return l


def combo(options: list[tuple], key: str | None = None, default=None, width: int | None = None) -> QComboBox:
    """options = [(value, text), …]; remembers the choice under settings key."""
    c = QComboBox()
    for v, t in options:
        c.addItem(t, v)
    val = settings.raw().value(key, default) if key else default
    i = c.findData(val)
    if i < 0 and val is not None:
        i = c.findData(type(options[0][0])(val)) if options else -1
    c.setCurrentIndex(max(0, i))
    if key:
        c.currentIndexChanged.connect(lambda _: settings.set(key, c.currentData()))
    if width:
        c.setMinimumWidth(width)
    return c


def check(text: str, key: str, default: bool, help_title: str = "", help_body: str = "") -> QCheckBox:
    c = QCheckBox(text)
    c.setChecked(settings.raw().value(key, default, type=bool))
    c.toggled.connect(lambda v: settings.set(key, v))
    if help_title:
        set_help(c, help_title, help_body)
    return c


def row(*widgets, stretch: bool = True, spacing: int = 14):
    """A row of options that wraps onto the next line when the window is narrow (never cuts text off)."""
    from ..widgets import FlowLayout
    r = FlowLayout(None, spacing, 10)
    for w in widgets:
        if w is None or isinstance(w, int):
            continue
        if isinstance(w, QWidget):
            r.addWidget(w)
        else:
            r.addItem(w)
    return r


def pair(caption: str, w: QWidget) -> QHBoxLayout:
    r = QHBoxLayout()
    r.setSpacing(8)
    r.setContentsMargins(0, 0, 0, 0)
    r.addWidget(label(caption))
    r.addWidget(w)
    return r


def column(*items) -> QWidget:
    w = QWidget()
    v = QVBoxLayout(w)
    v.setContentsMargins(0, 0, 0, 0)
    v.setSpacing(12)
    for it in items:
        if isinstance(it, QWidget):
            v.addWidget(it)
        else:
            v.addLayout(it)
    return w
