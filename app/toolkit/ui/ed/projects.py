"""The Video Editor's project window: start a new project or carry on with an earlier one."""
from __future__ import annotations

import time

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPixmap
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QMenu, QMessageBox,
                               QPushButton, QScrollArea, QSizePolicy, QVBoxLayout, QWidget)

from ... import editor as ed
from .. import icons
from ..theme import MUTED
from ..widgets import FlowLayout

CARD_W, THUMB_H = 236, 133


def _ago(t: float) -> str:
    d = max(0, time.time() - t)
    if d < 60:
        return "just now"
    if d < 3600:
        return f"{int(d // 60)} min ago"
    if d < 86400:
        return f"{int(d // 3600)} h ago"
    if d < 86400 * 7:
        n = int(d // 86400)
        return "yesterday" if n == 1 else f"{n} days ago"
    return time.strftime("%d %b %Y", time.localtime(t))


class ProjectCard(QFrame):
    open_req = Signal(str)
    menu_req = Signal(str, object)

    def __init__(self, info: dict) -> None:
        super().__init__()
        self.pid = info["id"]
        self.setObjectName("pcard")
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedWidth(CARD_W)
        self.setStyleSheet("QFrame#pcard { background: #1a1d23; border: 1px solid #23272f; border-radius: 12px; }"
                           "QFrame#pcard:hover { border-color: #e879f9; }")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 8, 8, 10)
        lay.setSpacing(6)
        th = QLabel()
        th.setFixedSize(CARD_W - 18, THUMB_H)
        th.setAlignment(Qt.AlignCenter)
        th.setStyleSheet("background: #0d0f12; border-radius: 8px;")
        pm = QPixmap(info["thumb"]) if info.get("thumb") else QPixmap()
        if not pm.isNull():
            th.setPixmap(pm.scaled(th.size(), Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
                         .copy(0, 0, th.width(), th.height()))
        else:
            th.setPixmap(icons.pixmap("film", "#3a404c", 36))
        lay.addWidget(th)
        name = QLabel(info["name"])
        name.setStyleSheet("font-weight: 600;")
        name.setWordWrap(True)
        lay.addWidget(name)
        s = info["settings"]
        L = info["length"]
        meta = QLabel(f"Edited {_ago(info['modified'])}\n{int(L // 60)}:{int(L % 60):02d} · {s['aspect']} · "
                      f"{s['res']}p · {float(s['fps']):g} fps")
        meta.setProperty("muted", True)
        lay.addWidget(meta)

    def mouseReleaseEvent(self, e) -> None:
        if e.button() == Qt.LeftButton and self.rect().contains(e.position().toPoint()):
            self.open_req.emit(self.pid)

    def contextMenuEvent(self, e) -> None:
        self.menu_req.emit(self.pid, e.globalPos())


class NewCard(QFrame):
    clicked = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("ncard")
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(CARD_W, THUMB_H + 70)
        self.setStyleSheet("QFrame#ncard { background: rgba(232,121,249,0.08); border: 1px dashed #7a4a86;"
                           " border-radius: 12px; } QFrame#ncard:hover { background: rgba(232,121,249,0.15); }")
        lay = QVBoxLayout(self)
        lay.addStretch(1)
        ic = QLabel()
        ic.setPixmap(icons.pixmap("plus", "#e879f9", 30))
        ic.setAlignment(Qt.AlignCenter)
        lay.addWidget(ic)
        t = QLabel("New project")
        t.setAlignment(Qt.AlignCenter)
        t.setStyleSheet("font-weight: 600; font-size: 11pt;")
        lay.addWidget(t)
        lay.addStretch(1)

    def mouseReleaseEvent(self, e) -> None:
        if e.button() == Qt.LeftButton:
            self.clicked.emit()


class ProjectBrowser(QWidget):
    open_project = Signal(str)
    new_project = Signal()

    def __init__(self) -> None:
        super().__init__()
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(14)
        top = QHBoxLayout()
        h = QLabel("Projects")
        h.setObjectName("title")
        top.addWidget(h)
        top.addStretch(1)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search projects")
        self.search.setClearButtonEnabled(True)
        self.search.setFixedWidth(240)
        self.search.textChanged.connect(self.reload)
        top.addWidget(self.search)
        nb = QPushButton("New project")
        nb.setObjectName("primary")
        nb.setIcon(icons.icon("plus", "#ffffff", 15))
        nb.clicked.connect(self.new_project.emit)
        top.addWidget(nb)
        root.addLayout(top)
        sub = QLabel("Open a project to keep editing, or start a new one. Projects save themselves as you work.")
        sub.setProperty("muted", True)
        sub.setWordWrap(True)
        root.addWidget(sub)
        self.host = QWidget()
        self.flow = FlowLayout(self.host, 14, 14)
        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setFrameShape(QFrame.NoFrame)
        sc.setWidget(self.host)
        sc.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        sc.setMinimumHeight(420)
        root.addWidget(sc, 1)

    def reload(self) -> None:
        while self.flow.count():
            it = self.flow.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        q = self.search.text().strip().lower()
        if not q:
            nc = NewCard()
            nc.clicked.connect(self.new_project.emit)
            self.flow.addWidget(nc)
        for info in ed.list_projects():
            if q and q not in info["name"].lower():
                continue
            c = ProjectCard(info)
            c.open_req.connect(self.open_project.emit)
            c.menu_req.connect(self._menu)
            self.flow.addWidget(c)
        self.host.updateGeometry()

    def _menu(self, pid: str, pos) -> None:
        m = QMenu(self)
        m.addAction(icons.icon("film", MUTED, 16), "Open", lambda: self.open_project.emit(pid))
        m.addAction(icons.icon("pencil", MUTED, 16), "Rename…", lambda: self._rename(pid))
        m.addAction(icons.icon("copy", MUTED, 16), "Duplicate", lambda: (ed.duplicate_project(pid), self.reload()))
        m.addSeparator()
        m.addAction(icons.icon("trash", MUTED, 16), "Delete…", lambda: self._delete(pid))
        m.exec(pos)

    def _rename(self, pid: str) -> None:
        p = ed.load_project(pid)
        name, ok = QInputDialog.getText(self, "Rename project", "Name:", text=p["name"])
        if ok and name.strip():
            p["name"] = name.strip()
            ed.save_project(p)
            self.reload()

    def _delete(self, pid: str) -> None:
        p = ed.load_project(pid)
        if QMessageBox.question(self, "Delete project",
                                f"Delete “{p['name']}”? Your video files aren't touched, only the edit.") \
                == QMessageBox.Yes:
            ed.delete_project(pid)
            self.reload()


def placeholder_thumb(size: QSize) -> QPixmap:
    pm = QPixmap(size)
    pm.fill(QColor("#0d0f12"))
    p = QPainter(pm)
    p.end()
    return pm
