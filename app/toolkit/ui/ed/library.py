"""Left panel of the Video Editor: Media pool (with folders), Text presets, Transitions and Looks."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QMimeData, QPoint, QRectF, QSize, Qt, QUrl
from PySide6.QtGui import QColor, QDrag, QFont, QIcon, QLinearGradient, QPainter, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QFileDialog, QHBoxLayout, QInputDialog, QLabel,
                               QLineEdit, QListWidget, QListWidgetItem, QMenu, QPushButton, QSplitter, QTabWidget,
                               QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from ... import editor as ed
from ... import textstyle
from .. import icons
from ..theme import MUTED
from .widgets import fmt_time, tool_button

MEDIA_MIME = "application/x-toolkit-media"
TEXT_MIME = "application/x-toolkit-textpreset"
TRANS_MIME = "application/x-toolkit-transition"
LOOK_MIME = "application/x-toolkit-look"
ROLE_ID = Qt.UserRole
LOOK_SWATCH = {"none": ("#5b6b7c", "#c9b38f"), "warm": ("#8a5a2b", "#f2c27b"), "cool": ("#2b4f7a", "#9cc8f2"),
               "vivid": ("#c0265e", "#ffd400"), "bw": ("#1c1c1c", "#e0e0e0"), "vintage": ("#5e4b35", "#d8c39a"),
               "bright": ("#7a8a9c", "#ffffff"), "soft": ("#6d7a86", "#d7dde2")}


class MediaList(QListWidget):
    def __init__(self, lib) -> None:
        super().__init__()
        self.lib = lib
        self.setViewMode(QListWidget.IconMode)
        self.setIconSize(QSize(88, 50))
        self.setGridSize(QSize(98, 84))
        self.setResizeMode(QListWidget.Adjust)
        self.setMovement(QListWidget.Static)
        self.setWordWrap(True)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDropIndicatorShown(False)
        self.setStyleSheet("QListWidget { background: transparent; border: none; }"
                           "QListWidget::item { border-radius: 6px; padding: 2px; }"
                           "QListWidget::item:selected { background: rgba(76,141,255,0.25); }")

    def startDrag(self, actions) -> None:
        ids = [it.data(ROLE_ID) for it in self.selectedItems()]
        if not ids:
            return
        md = QMimeData()
        md.setData(MEDIA_MIME, ",".join(ids).encode())
        paths = [m["path"] for m in self.lib.owner.p["media"] if m["id"] in ids]
        md.setUrls([QUrl.fromLocalFile(x) for x in paths])
        d = QDrag(self)
        d.setMimeData(md)
        it = self.selectedItems()[0]
        d.setPixmap(it.icon().pixmap(80, 45))
        self.lib.owner.dragging_media(True)
        d.exec(Qt.CopyAction | Qt.MoveAction)
        self.lib.owner.dragging_media(False)

    def dragEnterEvent(self, e) -> None:
        if e.mimeData().hasUrls() and not e.mimeData().hasFormat(MEDIA_MIME):
            e.acceptProposedAction()

    def dragMoveEvent(self, e) -> None:
        if e.mimeData().hasUrls() and not e.mimeData().hasFormat(MEDIA_MIME):
            e.acceptProposedAction()

    def dropEvent(self, e) -> None:
        files = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        if files:
            e.acceptProposedAction()
            self.lib.owner.import_files(files, self.lib.current_bin())


class BinTree(QTreeWidget):
    def __init__(self, lib) -> None:
        super().__init__()
        self.lib = lib
        self.setHeaderHidden(True)
        self.setAcceptDrops(True)
        self.setIndentation(14)
        self.setStyleSheet("QTreeWidget { background: transparent; border: none; }"
                           "QTreeWidget::item { min-height: 24px; border-radius: 5px; }"
                           "QTreeWidget::item:selected { background: rgba(76,141,255,0.25); color: #eceef2; }")

    def _bin_at(self, pos) -> str | None:
        it = self.itemAt(pos)
        return None if it is None else it.data(0, ROLE_ID)

    def dragEnterEvent(self, e) -> None:
        if e.mimeData().hasFormat(MEDIA_MIME) or e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dragMoveEvent(self, e) -> None:
        if self._bin_at(e.position().toPoint()) is not None:
            e.acceptProposedAction()
        else:
            e.ignore()

    def dropEvent(self, e) -> None:
        b = self._bin_at(e.position().toPoint())
        if b is None:
            return
        md = e.mimeData()
        e.acceptProposedAction()
        if md.hasFormat(MEDIA_MIME):
            ids = bytes(md.data(MEDIA_MIME)).decode().split(",")
            self.lib.owner.move_media(ids, b)
        else:
            self.lib.owner.import_files([u.toLocalFile() for u in md.urls() if u.isLocalFile()], b)


class DragList(QListWidget):
    """A list whose items drag a single value (text preset, transition or look)."""

    def __init__(self, mime: str, icon_size: QSize, grid: QSize) -> None:
        super().__init__()
        self.mime = mime
        self.setViewMode(QListWidget.IconMode)
        self.setIconSize(icon_size)
        self.setGridSize(grid)
        self.setResizeMode(QListWidget.Adjust)
        self.setMovement(QListWidget.Static)
        self.setWordWrap(True)
        self.setDragEnabled(True)
        self.setStyleSheet("QListWidget { background: transparent; border: none; }"
                           "QListWidget::item { border-radius: 6px; padding: 2px; }"
                           "QListWidget::item:hover { background: #232730; }"
                           "QListWidget::item:selected { background: rgba(76,141,255,0.25); }")

    def startDrag(self, actions) -> None:
        it = self.currentItem()
        if it is None:
            return
        md = QMimeData()
        md.setData(self.mime, str(it.data(ROLE_ID)).encode())
        d = QDrag(self)
        d.setMimeData(md)
        d.setPixmap(it.icon().pixmap(self.iconSize()))
        d.exec(Qt.CopyAction)


def _text_icon(key: str, name: str) -> QIcon:
    W, H = 320, 180
    pm = QPixmap(W, H)
    g = QLinearGradient(0, 0, W, H)
    g.setColorAt(0, QColor("#2a3342"))
    g.setColorAt(1, QColor("#151a22"))
    p = QPainter(pm)
    p.fillRect(pm.rect(), g)
    st = textstyle.style_from(key)
    st["size"] = 0.24
    st["x"], st["y"], st["align"] = 0.5, 0.5, "center"
    textstyle.draw(p, name, st, W, H)
    p.end()
    return QIcon(pm)


def _trans_icon(kind: str) -> QIcon:
    W, H = 160, 90
    pm = QPixmap(W, H)
    pm.fill(QColor("#151a22"))
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    a, b = QColor("#4c8dff"), QColor("#e879f9")
    if kind in ("fade", "dissolve"):
        g = QLinearGradient(0, 0, W, 0)
        g.setColorAt(0.2, a)
        g.setColorAt(0.8, b)
        p.fillRect(pm.rect(), g)
    elif kind == "fadeblack":
        g = QLinearGradient(0, 0, W, 0)
        g.setColorAt(0, a)
        g.setColorAt(0.5, QColor("#000"))
        g.setColorAt(1, b)
        p.fillRect(pm.rect(), g)
    elif kind == "circleopen":
        p.fillRect(pm.rect(), a)
        p.setBrush(b)
        p.setPen(Qt.NoPen)
        p.drawEllipse(QRectF(W / 2 - 30, H / 2 - 30, 60, 60))
    elif kind in ("slideleft", "smoothleft", "wipeleft"):
        p.fillRect(QRectF(0, 0, W * 0.55, H), a)
        p.fillRect(QRectF(W * 0.55, 0, W * 0.45, H), b)
        p.setPen(QColor("#ffffff"))
        p.drawText(QRectF(0, 0, W, H), Qt.AlignCenter, "←")
    elif kind == "slideright":
        p.fillRect(QRectF(0, 0, W * 0.45, H), b)
        p.fillRect(QRectF(W * 0.45, 0, W * 0.55, H), a)
        p.setPen(QColor("#ffffff"))
        p.drawText(QRectF(0, 0, W, H), Qt.AlignCenter, "→")
    else:
        p.fillRect(QRectF(0, 0, W / 2, H), a)
        p.fillRect(QRectF(W / 2, 0, W / 2, H), b)
    p.end()
    return QIcon(pm)


def _look_icon(key: str) -> QIcon:
    W, H = 160, 90
    pm = QPixmap(W, H)
    c1, c2 = LOOK_SWATCH.get(key, ("#555", "#aaa"))
    g = QLinearGradient(0, H, W, 0)
    g.setColorAt(0, QColor(c1))
    g.setColorAt(1, QColor(c2))
    p = QPainter(pm)
    p.fillRect(pm.rect(), g)
    p.end()
    return QIcon(pm)


class Library(QWidget):
    def __init__(self, owner) -> None:
        super().__init__()
        self.owner = owner
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.tabBar().setExpanding(False)
        self.tabs.tabBar().setUsesScrollButtons(False)
        self.tabs.setElideMode(Qt.ElideRight)
        lay.addWidget(self.tabs)

        # ---------- media pool
        mp = QWidget()
        ml = QVBoxLayout(mp)
        ml.setContentsMargins(6, 6, 6, 6)
        ml.setSpacing(6)
        bar = QHBoxLayout()
        bar.setSpacing(4)
        imp = QPushButton("Import")
        imp.setIcon(icons.icon("plus", "#ffffff", 14))
        imp.setObjectName("primary")
        imp.clicked.connect(self.browse)
        bar.addWidget(imp)
        bar.addWidget(tool_button("folder-plus", "New folder", lambda: self.new_bin()))
        self.kind = QComboBox()
        for k, t in (("all", "All"), ("video", "Video"), ("image", "Photos"), ("audio", "Audio")):
            self.kind.addItem(t, k)
        self.kind.currentIndexChanged.connect(lambda _: self.refresh_media())
        bar.addWidget(self.kind, 1)
        ml.addLayout(bar)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search media")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(lambda _: self.refresh_media())
        ml.addWidget(self.search)
        sp = QSplitter(Qt.Vertical)
        self.tree = BinTree(self)
        self.tree.currentItemChanged.connect(lambda *_: self.refresh_media())
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._bin_menu)
        self.tree.itemChanged.connect(self._bin_renamed)
        sp.addWidget(self.tree)
        self.list = MediaList(self)
        self.list.itemDoubleClicked.connect(lambda it: owner.add_media_to_timeline([it.data(ROLE_ID)]))
        self.list.currentItemChanged.connect(lambda it, _p: owner.media_selected(it.data(ROLE_ID) if it else None))
        self.list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self._media_menu)
        sp.addWidget(self.list)
        sp.setSizes([110, 400])
        sp.setChildrenCollapsible(False)
        ml.addWidget(sp, 1)
        self.empty = QLabel("Import videos, photos and music,\nor drop them here.\nMake folders to keep footage tidy.")
        self.empty.setProperty("muted", True)
        self.empty.setAlignment(Qt.AlignCenter)
        ml.addWidget(self.empty)
        self.tabs.addTab(mp, "Media")

        # ---------- text
        tp = QWidget()
        tl = QVBoxLayout(tp)
        tl.setContentsMargins(6, 6, 6, 6)
        tl.setSpacing(6)
        hint = QLabel("Click to add at the playhead, or drag onto the timeline.")
        hint.setProperty("muted", True)
        hint.setWordWrap(True)
        tl.addWidget(hint)
        self.texts = DragList(TEXT_MIME, QSize(88, 50), QSize(98, 80))
        for key, name, _ch in textstyle.PRESETS:
            it = QListWidgetItem(_text_icon(key, {"lower": "Name", "typewriter": "Type",
                                                  "bubble": "Hi!"}.get(key, name.split(" ")[0])), name)
            it.setData(ROLE_ID, key)
            self.texts.addItem(it)
        self.texts.itemClicked.connect(lambda it: owner.add_text(it.data(ROLE_ID)))
        tl.addWidget(self.texts, 1)
        b1 = QPushButton("Title card (full screen)")
        b1.setIcon(icons.icon("text", "#c9ced8", 14))
        b1.clicked.connect(owner.add_title)
        tl.addWidget(b1)
        b2 = QPushButton("Import subtitles (.srt)…")
        b2.setIcon(icons.icon("file", "#c9ced8", 14))
        b2.clicked.connect(owner.import_subtitles)
        tl.addWidget(b2)
        self.tabs.addTab(tp, "Text")

        # ---------- transitions
        trp = QWidget()
        trl = QVBoxLayout(trp)
        trl.setContentsMargins(6, 6, 6, 6)
        h2 = QLabel("Click to put on the selected clips (into the next clip), or drag onto a clip.")
        h2.setProperty("muted", True)
        h2.setWordWrap(True)
        trl.addWidget(h2)
        self.trans = DragList(TRANS_MIME, QSize(88, 50), QSize(98, 80))
        for k, t in [("none", "Straight cut")] + ed.TRANSITIONS:
            it = QListWidgetItem(_trans_icon(k), t)
            it.setData(ROLE_ID, k)
            self.trans.addItem(it)
        self.trans.itemClicked.connect(lambda it: owner.apply_transition(it.data(ROLE_ID), self.tdur.currentData()))
        trl.addWidget(self.trans, 1)
        row = QHBoxLayout()
        lb = QLabel("Length")
        lb.setProperty("muted", True)
        row.addWidget(lb)
        self.tdur = QComboBox()
        for v in (0.25, 0.5, 0.75, 1.0, 1.5, 2.0):
            self.tdur.addItem(f"{v:g} s", v)
        self.tdur.setCurrentIndex(1)
        row.addWidget(self.tdur, 1)
        allb = QPushButton("All cuts")
        allb.setToolTip("Use the selected transition between every clip")
        allb.clicked.connect(lambda: owner.apply_transition(
            (self.trans.currentItem().data(ROLE_ID) if self.trans.currentItem() else "fade"),
            self.tdur.currentData(), everywhere=True))
        row.addWidget(allb)
        trl.addLayout(row)
        self.tabs.addTab(trp, "Transitions")

        # ---------- looks (filters)
        lp = QWidget()
        lpl = QVBoxLayout(lp)
        lpl.setContentsMargins(6, 6, 6, 6)
        h3 = QLabel("Quick looks for the selected clips. Fine-tune in the Colour tab of the inspector.")
        h3.setProperty("muted", True)
        h3.setWordWrap(True)
        lpl.addWidget(h3)
        self.looks = DragList(LOOK_MIME, QSize(88, 50), QSize(98, 80))
        for k, t in ed.LOOKS:
            it = QListWidgetItem(_look_icon(k), t)
            it.setData(ROLE_ID, k)
            self.looks.addItem(it)
        self.looks.itemClicked.connect(lambda it: owner.apply_look(it.data(ROLE_ID)))
        lpl.addWidget(self.looks, 1)
        self.tabs.addTab(lp, "Looks")
        self.refresh()

    # ------------------------------------------------------------------ media pool
    def current_bin(self) -> str:
        it = self.tree.currentItem()
        return (it.data(0, ROLE_ID) or "") if it else ""

    def refresh(self) -> None:
        cur = self.current_bin()
        self.tree.blockSignals(True)
        self.tree.clear()
        root = QTreeWidgetItem(["All media"])
        root.setIcon(0, icons.icon("grid", MUTED, 14))
        root.setData(0, ROLE_ID, "")
        self.tree.addTopLevelItem(root)
        items = {"": root}
        bins = list(self.owner.p["bins"])
        guard = 0
        while bins and guard < 1000:
            guard += 1
            b = bins.pop(0)
            parent = items.get(b["parent"] or "")
            if parent is None:
                if any(x["id"] == b["parent"] for x in bins):
                    bins.append(b)
                    continue
                parent = root
            it = QTreeWidgetItem([b["name"]])
            it.setIcon(0, icons.icon("folder", "#ffb547", 14))
            it.setData(0, ROLE_ID, b["id"])
            it.setFlags(it.flags() | Qt.ItemIsEditable)
            parent.addChild(it)
            items[b["id"]] = it
        self.tree.expandAll()
        self.tree.setCurrentItem(items.get(cur, root))
        self.tree.blockSignals(False)
        self.refresh_media()

    def refresh_media(self) -> None:
        p = self.owner.p
        b = self.current_bin()
        allowed = ed.bin_descendants(p, b) if b else None
        kind = self.kind.currentData()
        q = self.search.text().strip().lower()
        used = {c.get("path") for c in p["clips"] + p["music"]}
        sel = {it.data(ROLE_ID) for it in self.list.selectedItems()}
        cur = self.list.currentItem().data(ROLE_ID) if self.list.currentItem() else None
        self.list.blockSignals(True)
        self.list.clear()
        n = 0
        for m in p["media"]:
            if allowed is not None and m.get("bin", "") not in allowed:
                continue
            if kind != "all" and m["kind"] != kind:
                continue
            if q and q not in Path(m["path"]).name.lower():
                continue
            label = Path(m["path"]).stem
            if m["kind"] in ("video", "audio") and m.get("dur"):
                label += f"\n{fmt_time(m['dur']).split('.')[0]}"
            it = QListWidgetItem(self._media_icon(m), label)
            it.setData(ROLE_ID, m["id"])
            tip = m["path"] + ("\n(missing - the file was moved or deleted)" if m.get("missing") else "")
            if m["path"] in used:
                tip += "\nUsed on the timeline"
            it.setToolTip(tip)
            if m.get("missing"):
                it.setForeground(QColor("#ff6b6b"))
            self.list.addItem(it)
            it.setSelected(m["id"] in sel)
            if m["id"] == cur:
                self.list.setCurrentItem(it)
            n += 1
        self.list.blockSignals(False)
        self.empty.setVisible(not p["media"])

    def _media_icon(self, m: dict) -> QIcon:
        W, H = 224, 126
        pm = QPixmap(W, H)
        pm.fill(QColor("#0d0f12"))
        p = QPainter(pm)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        if m["kind"] == "audio":
            g = QLinearGradient(0, 0, W, H)
            g.setColorAt(0, QColor("#1f4a3a"))
            g.setColorAt(1, QColor("#133026"))
            p.fillRect(pm.rect(), g)
            p.drawPixmap(W // 2 - 18, H // 2 - 18, icons.pixmap("music", "#7fe0b8", 36, 1.0))
        else:
            th = self.owner.thumb(m["path"])
            if th is not None and not th.isNull():
                s = th.scaled(W, H, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                p.drawPixmap((W - s.width()) // 2, (H - s.height()) // 2, s)
            else:
                p.drawPixmap(W // 2 - 16, H // 2 - 16,
                             icons.pixmap("video" if m["kind"] == "video" else "image", "#3a404c", 32, 1.0))
        if m["kind"] == "video":
            f = QFont(self.font())
            f.setPixelSize(18)
            f.setBold(True)
            p.setFont(f)
            p.fillRect(QRectF(W - 34, H - 26, 30, 22), QColor(0, 0, 0, 160))
            p.drawPixmap(W - 30, H - 24, icons.pixmap("play", "#ffffff", 18, 1.0))
        p.end()
        return QIcon(pm)

    def browse(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(self, "Import media", str(Path.home()),
                                                "Media (*.mp4 *.mov *.mkv *.avi *.webm *.m4v *.wmv *.mts *.jpg "
                                                "*.jpeg *.png *.heic *.webp *.bmp *.mp3 *.wav *.m4a *.aac *.flac "
                                                "*.ogg)")
        if files:
            self.owner.import_files(files, self.current_bin())

    def new_bin(self, parent: str | None = None) -> None:
        name, ok = QInputDialog.getText(self, "New folder", "Folder name:", text="New folder")
        if ok and name.strip():
            self.owner.snapshot()
            b = ed.new_bin(self.owner.p, name.strip(), self.current_bin() if parent is None else parent)
            self.owner.after_edit()
            self.refresh()
            self._select_bin(b["id"])

    def _select_bin(self, bid: str) -> None:
        def walk(it):
            if it.data(0, ROLE_ID) == bid:
                self.tree.setCurrentItem(it)
                return True
            return any(walk(it.child(i)) for i in range(it.childCount()))
        for i in range(self.tree.topLevelItemCount()):
            walk(self.tree.topLevelItem(i))

    def _bin_renamed(self, it: QTreeWidgetItem, _col: int) -> None:
        bid = it.data(0, ROLE_ID)
        for b in self.owner.p["bins"]:
            if b["id"] == bid and it.text(0).strip() and b["name"] != it.text(0).strip():
                self.owner.snapshot()
                b["name"] = it.text(0).strip()
                self.owner.after_edit()

    def _bin_menu(self, pos: QPoint) -> None:
        it = self.tree.itemAt(pos)
        bid = it.data(0, ROLE_ID) if it else ""
        m = QMenu(self)
        m.addAction(icons.icon("folder-plus", MUTED, 16), "New folder inside" if bid else "New folder",
                    lambda: self.new_bin(bid))
        if bid:
            m.addAction(icons.icon("pencil", MUTED, 16), "Rename", lambda: self.tree.editItem(it, 0))
            m.addAction(icons.icon("trash", MUTED, 16), "Delete folder (keeps its media)",
                        lambda: self._del_bin(bid))
        m.addSeparator()
        m.addAction(icons.icon("plus", MUTED, 16), "Import media here…", self.browse)
        m.exec(self.tree.viewport().mapToGlobal(pos))

    def _del_bin(self, bid: str) -> None:
        self.owner.snapshot()
        ed.delete_bin(self.owner.p, bid)
        self.owner.after_edit()
        self.refresh()

    def _media_menu(self, pos: QPoint) -> None:
        ids = [it.data(ROLE_ID) for it in self.list.selectedItems()]
        if not ids:
            m = QMenu(self)
            m.addAction(icons.icon("plus", MUTED, 16), "Import media…", self.browse)
            m.addAction(icons.icon("folder-plus", MUTED, 16), "New folder", lambda: self.new_bin())
            m.exec(self.list.viewport().mapToGlobal(pos))
            return
        media = [x for x in self.owner.p["media"] if x["id"] in ids]
        m = QMenu(self)
        m.addAction(icons.icon("plus", MUTED, 16), "Add to the end of the timeline",
                    lambda: self.owner.add_media_to_timeline(ids))
        m.addAction(icons.icon("playhead", MUTED, 16), "Insert at the playhead",
                    lambda: self.owner.add_media_to_timeline(ids, at=self.owner.pos))
        mv = m.addMenu(icons.icon("folder", MUTED, 16), "Move to folder")
        mv.addAction("All media (no folder)", lambda: self.owner.move_media(ids, ""))
        for b in self.owner.p["bins"]:
            mv.addAction(icons.icon("folder", "#ffb547", 14), b["name"],
                         lambda bid=b["id"]: self.owner.move_media(ids, bid))
        mv.addSeparator()
        mv.addAction(icons.icon("folder-plus", MUTED, 14), "New folder…", lambda: self._move_new(ids))
        self.owner.add_send_menu(m, [x["path"] for x in media])
        if len(media) == 1:
            from ..platform import reveal_in_folder
            m.addAction(icons.icon("folder", MUTED, 16), "Show in folder", lambda: reveal_in_folder(media[0]["path"]))
        m.addSeparator()
        m.addAction(icons.icon("trash", MUTED, 16), "Remove from project", lambda: self.owner.remove_media(ids))
        m.exec(self.list.viewport().mapToGlobal(pos))

    def _move_new(self, ids: list[str]) -> None:
        name, ok = QInputDialog.getText(self, "New folder", "Folder name:", text="New folder")
        if ok and name.strip():
            self.owner.snapshot()
            b = ed.new_bin(self.owner.p, name.strip(), "")
            self.owner.after_edit()
            self.owner.move_media(ids, b["id"])

    def update_thumb(self, path: str) -> None:
        for i in range(self.list.count()):
            it = self.list.item(i)
            m = next((x for x in self.owner.p["media"] if x["id"] == it.data(ROLE_ID)), None)
            if m and m["path"] == path:
                it.setIcon(self._media_icon(m))
