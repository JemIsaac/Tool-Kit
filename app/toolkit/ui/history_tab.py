"""History page: everything downloaded before, searchable. Actions appear when you select something."""
from __future__ import annotations

import datetime as dt
import os

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QColor, QGuiApplication
from PySide6.QtWidgets import (QAbstractItemView, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMenu,
                               QMessageBox, QPushButton, QStackedWidget, QTableWidget, QTableWidgetItem,
                               QVBoxLayout, QWidget)

from pathlib import Path

from .. import engine, fileops
from ..history import History, HistoryRow
from . import icons
from .helpmode import set_help
from .platform import open_file, reveal_in_folder
from .theme import FAINT, MUTED

COLS = ["Title", "From", "Format", "Trim", "Size", "Date"]


class DragTable(QTableWidget):
    """Table whose selected rows can be dragged out as files (a copy is made where you drop them)."""
    paths_for_drag = None

    key_handler = None

    def keyPressEvent(self, e) -> None:
        if self.key_handler and self.key_handler(e):
            return
        super().keyPressEvent(e)

    def startDrag(self, actions) -> None:
        if self.paths_for_drag:
            fileops.start_drag(self, self.paths_for_drag())


class HistoryTab(QWidget):
    redownload = Signal(object)   # HistoryRow

    def __init__(self, history: History, parent=None) -> None:
        super().__init__(parent)
        self.history = history
        self.rows: list[HistoryRow] = []
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(14)

        top = QHBoxLayout()
        top.setSpacing(10)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search by name, tool, website or link")
        self.search.setClearButtonEnabled(True)
        self.search.addAction(icons.icon("search", MUTED, 16), QLineEdit.LeadingPosition)
        self.search.setMinimumHeight(38)
        self.search.textChanged.connect(self.reload)
        set_help(self.search, "Search", "Type part of a title, a site name such as 'YouTube', or a link.")
        top.addWidget(self.search, 1)
        from PySide6.QtWidgets import QComboBox

        def mk_combo(items, tip, help_body):
            c = QComboBox()
            for v, t in items:
                c.addItem(t, v)
            c.setMinimumHeight(38)
            c.currentIndexChanged.connect(lambda _: self.reload())
            set_help(c, tip, help_body)
            top.addWidget(c)
            return c
        self.f_when = mk_combo([("any", "Any time"), ("today", "Today"), ("7", "Past 7 days"),
                                ("30", "Past 30 days"), ("year", "This year")], "When", "Only show files made in this period.")
        self.f_type = mk_combo([("any", "All types"), ("video", "Video"), ("audio", "Audio"), ("image", "Photos & images")],
                               "Type", "Only show videos, audio or images.")
        self.f_from = mk_combo([("any", "All tools"), ("download", "Downloads"), ("Video Compressor", "Video Compressor"),
                                ("Batch Converter", "Batch Converter"), ("Slideshow", "Slideshow"),
                                ("Join", "Join"), ("Split", "Split"), ("Audio Cleanup", "Audio Cleanup"),
                                ("Recorder", "Screen Recorder"), ("QR Code", "QR codes")],
                               "From", "Only show files from one tool, or everything downloaded from the web.")
        self.f_exists = QPushButton("Hide missing")
        self.f_exists.setObjectName("pill")
        self.f_exists.setCheckable(True)
        self.f_exists.toggled.connect(lambda _: self.reload())
        set_help(self.f_exists, "Hide missing", "Hides files that have since been moved or deleted.")
        top.addWidget(self.f_exists)
        lay.addLayout(top)

        self.stack = QStackedWidget()
        self.table = DragTable(0, len(COLS))
        self.table.paths_for_drag = lambda: [r.path for r in self._selected() if r.path and os.path.exists(r.path)]
        self.table.setDragEnabled(True)
        self.table.setDragDropMode(QAbstractItemView.DragOnly)
        self.table.setHorizontalHeaderLabels(COLS)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(40)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.setFocusPolicy(Qt.ClickFocus)
        self.table.key_handler = self._handle_key
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(0, QHeaderView.Stretch)
        hh.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        hh.setHighlightSections(False)
        self.table.doubleClicked.connect(lambda _: self._open())
        self.table.itemSelectionChanged.connect(self._sel_changed)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._context_menu)
        set_help(self.table, "Everything you've made",
                 "Double-click to open a file. Drag rows out to copy the files anywhere. Right-click to copy, "
                 "rename or show in folder. Greyed-out rows are files that have been moved or deleted.")
        self.stack.addWidget(self.table)
        self.empty = QLabel("Nothing here yet. Everything you make with the toolkit shows up here.")
        self.empty.setAlignment(Qt.AlignCenter)
        self.empty.setProperty("muted", True)
        self.stack.addWidget(self.empty)
        lay.addWidget(self.stack, 1)

        # action bar - only shown when something is selected
        self.actions = QWidget()
        btns = QHBoxLayout(self.actions)
        btns.setContentsMargins(0, 0, 0, 0)
        btns.setSpacing(8)
        self.sel_lbl = QLabel()
        self.sel_lbl.setProperty("muted", True)
        btns.addWidget(self.sel_lbl)
        btns.addSpacing(8)

        def mk(text, icon, fn, help_body):
            b = QPushButton(text)
            b.setIcon(icons.icon(icon, "#c9ced8", 16))
            b.setIconSize(QSize(16, 16))
            b.clicked.connect(fn)
            set_help(b, text, help_body)
            btns.addWidget(b)
            return b

        self.b_open = mk("Open", "play", self._open, "Plays the file in your default app.")
        self.b_folder = mk("Show in folder", "folder", self._folder, "Opens File Explorer with the file selected.")
        self.b_again = mk("Download again", "retry", self._again,
                          "Puts the link back in Downloads with the same format and trim settings.")
        self.b_copyfile = mk("Copy file", "copy", self._copy_files,
                             "Copies the file so you can paste it into a folder, email or Teams. Ctrl+C works too.")
        self.b_rename = mk("Rename", "pencil", self._rename, "Renames the saved file.")
        self.b_copy = mk("Copy link", "link", self._copy, "Copies the original web link.")
        btns.addStretch(1)
        self.b_del = QPushButton("Remove")
        self.b_del.setObjectName("ghost")
        self.b_del.setIcon(icons.icon("trash", MUTED, 16))
        self.b_del.clicked.connect(self._delete)
        set_help(self.b_del, "Remove from history", "Removes the entry from this list. The file itself is not deleted.")
        btns.addWidget(self.b_del)
        lay.addWidget(self.actions)

        foot = QHBoxLayout()
        self.count = QLabel()
        self.count.setProperty("faint", True)
        foot.addWidget(self.count)
        foot.addStretch(1)
        clear = QPushButton("Clear history")
        clear.setObjectName("link")
        clear.clicked.connect(self._clear)
        set_help(clear, "Clear history", "Empties this list. Your downloaded files are not touched.")
        foot.addWidget(clear)
        lay.addLayout(foot)
        self.reload()

    TOOLS = {"Video Compressor", "Batch Converter", "Slideshow", "Join", "Split", "Audio Cleanup", "Recorder",
             "QR Code"}
    KINDS = {"video": {"mp4", "mov", "mkv", "webm"}, "audio": {"mp3", "wav", "m4a", "flac", "ogg"},
             "image": {"jpg", "jpeg", "png", "webp", "svg"}}

    def _filtered(self, rows):
        if not hasattr(self, "f_when"):
            return rows
        import time as _t
        when, kind, src = self.f_when.currentData(), self.f_type.currentData(), self.f_from.currentData()
        now = _t.time()
        lt = _t.localtime(now)
        cut = {"any": 0,
               "today": _t.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1)),
               "7": now - 7 * 86400, "30": now - 30 * 86400,
               "year": _t.mktime((lt.tm_year, 1, 1, 0, 0, 0, 0, 0, -1))}[when]
        out = []
        for r in rows:
            if r.ts < cut:
                continue
            if kind != "any" and (r.fmt or "").lower() not in self.KINDS[kind]:
                continue
            if src == "download" and (r.site in self.TOOLS):
                continue
            if src not in ("any", "download") and r.site != src:
                continue
            if self.f_exists.isChecked() and not (r.path and os.path.exists(r.path)):
                continue
            out.append(r)
        return out

    def reload(self) -> None:
        self.rows = self._filtered(self.history.rows(self.search.text().strip()))
        self.table.setRowCount(len(self.rows))
        for r, row in enumerate(self.rows):
            exists = bool(row.path) and os.path.exists(row.path)
            trim = ""
            if row.trim_start is not None or row.trim_end is not None:
                trim = (f"{engine.fmt_time(row.trim_start or 0, False)} – "
                        f"{engine.fmt_time(row.trim_end, False) if row.trim_end is not None else 'end'}")
            fmt = (row.fmt or "").upper()
            if row.quality and row.fmt == "mp4":
                fmt += f" · {row.quality}"
            ts = dt.datetime.fromtimestamp(row.ts)
            today = dt.date.today()
            when = ts.strftime("%H:%M") if ts.date() == today else (
                "Yesterday" if (today - ts.date()).days == 1 else ts.strftime("%d %b %Y"))
            name = Path(row.path).stem if row.path else (row.title or "")
            vals = [name, row.site or "", fmt, trim, engine.human_size(row.size) if row.size else "", when]
            for c, v in enumerate(vals):
                it = QTableWidgetItem(v)
                if c == 0:
                    it.setToolTip(f"{row.title}\n{row.site or ''}  ·  {row.url or ''}\n{row.path}"
                                  + ("" if exists else "\n(file has been moved or deleted)"))
                    f = (row.fmt or "").lower()
                    ic = "image" if f in ("jpg", "jpeg", "png", "webp") else (
                        "music" if f in ("mp3", "wav", "m4a", "flac") else "video")
                    it.setIcon(icons.icon(ic, MUTED if exists else FAINT, 16))
                else:
                    it.setForeground(QColor(MUTED))
                if not exists:
                    it.setForeground(QColor(FAINT))
                self.table.setItem(r, c, it)
        self.count.setText(f"{len(self.rows)} file{'s' if len(self.rows) != 1 else ''}" if self.rows else "")
        self.stack.setCurrentWidget(self.table if self.rows else self.empty)
        if not self.rows and self.search.text().strip():
            self.empty.setText("No matches.")
        elif not self.rows:
            self.empty.setText("Nothing here yet. Everything you make with the toolkit shows up here.")
        self._sel_changed()

    def _selected(self) -> list[HistoryRow]:
        idx = sorted({i.row() for i in self.table.selectedIndexes()})
        return [self.rows[i] for i in idx if i < len(self.rows)]

    def _sel_changed(self) -> None:
        sel = self._selected()
        self.actions.setVisible(bool(sel))
        if not sel:
            return
        one = len(sel) == 1
        exists = one and sel[0].path and os.path.exists(sel[0].path)
        self.sel_lbl.setText(f"{len(sel)} selected" if not one else "")
        self.sel_lbl.setVisible(not one)
        self.b_open.setVisible(bool(exists))
        self.b_folder.setVisible(bool(exists))
        self.b_copy.setVisible(one and bool(sel[0].url) and sel[0].url.startswith("http"))
        any_exist = any(r.path and os.path.exists(r.path) for r in sel)
        self.b_copyfile.setVisible(any_exist)
        self.b_rename.setVisible(bool(exists))
        self.b_again.setVisible(all(r.url and r.url.startswith("http") for r in sel))

    def _context_menu(self, pos) -> None:
        if not self._selected():
            return
        m = QMenu(self)
        for b in (self.b_open, self.b_folder, self.b_copyfile, self.b_rename, self.b_again, self.b_copy):
            if b.isVisible():
                m.addAction(b.icon(), b.text(), b.click)
        m.addSeparator()
        m.addAction(self.b_del.icon(), "Remove from history", self._delete)
        m.exec(self.table.viewport().mapToGlobal(pos))

    def _handle_key(self, e) -> bool:
        if e.key() == Qt.Key_C and e.modifiers() & Qt.ControlModifier:
            self._copy_files()
        elif e.key() == Qt.Key_F2:
            self._rename()
        elif e.key() == Qt.Key_Delete:
            self._delete()
        else:
            return False
        return True

    def _copy_files(self) -> None:
        n = fileops.copy_files([r.path for r in self._selected()])
        if n:
            w = self.window()
            if hasattr(w, "toast"):
                w.toast.show_message(f"Copied {n} file{'s' if n != 1 else ''}. Paste into a folder, email or Teams.")

    def _rename(self) -> None:
        from PySide6.QtWidgets import QInputDialog
        sel = self._selected()
        if len(sel) != 1 or not os.path.exists(sel[0].path):
            return
        r = sel[0]
        new, ok = QInputDialog.getText(self, "Rename file", "New name:", text=Path(r.path).stem)
        if not ok or not new.strip():
            return
        try:
            newp = fileops.rename_file(r.path, new)
        except Exception as ex:  # noqa
            QMessageBox.warning(self, "Couldn't rename", str(ex))
            return
        self.history.update_path(r.path, newp, Path(newp).stem)
        self.reload()

    def _open(self) -> None:
        for r in self._selected()[:1]:
            if r.path and os.path.exists(r.path):
                open_file(r.path)

    def _folder(self) -> None:
        for r in self._selected()[:1]:
            reveal_in_folder(r.path)

    def _copy(self) -> None:
        for r in self._selected()[:1]:
            QGuiApplication.clipboard().setText(r.url)

    def _again(self) -> None:
        for r in self._selected():
            self.redownload.emit(r)

    def _delete(self) -> None:
        self.history.delete([r.id for r in self._selected()])
        self.reload()

    def _clear(self) -> None:
        if not self.rows:
            return
        if QMessageBox.question(self, "Clear history",
                                "Remove every entry from the history?\nYour downloaded files are not deleted."
                                ) == QMessageBox.Yes:
            self.history.clear()
            self.reload()
