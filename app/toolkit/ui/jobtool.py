"""Building blocks shared by the file-based tools (Compressor, Converter, Audio Cleanup…).

A JobTool is: a strip of tool options, a list of files (JobCards), and a footer.
Finished files can be dragged out, copied, renamed, opened or shown in Explorer."""
from __future__ import annotations

import itertools
import os
from pathlib import Path

from PySide6.QtCore import QObject, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QApplication, QFileDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QMenu,
                               QMessageBox, QProgressBar, QPushButton, QScrollArea, QSizePolicy,
                               QStackedWidget, QToolButton, QVBoxLayout, QWidget)

from .. import engine, fileops, mediaops
from ..settings import settings
from ..workers import make_pool, submit
from . import icons
from .helpmode import set_help
from .platform import open_file, open_folder, reveal_in_folder
from .theme import DANGER, FAINT, MUTED, SUCCESS

_ids = itertools.count(1)
KIND_ICON = {"image": "image", "video": "video", "audio": "music", "other": "file"}


class Job(QObject):
    changed = Signal()

    def __init__(self, path: str) -> None:
        super().__init__()
        self.id = next(_ids)
        self.path = path
        self.kind = mediaops.kind_of(path)
        self.name = Path(path).stem          # output name (editable before processing)
        self.state = "ready"
        self.status = ""
        self.progress = 0.0
        self.outputs: list[str] = []
        self.error: str | None = None
        self.handle = None
        self.thumb: QPixmap | None = None
        self.info = ""
        self.extra: dict = {}

    @property
    def busy(self) -> bool:
        return self.state in ("waiting", "working")

    @property
    def path_obj(self) -> Path:
        return Path(self.path)

    def set(self, state: str, status: str | None = None, progress: float | None = None) -> None:
        self.state = state
        if status is not None:
            self.status = status
        if progress is not None:
            self.progress = progress
        self.changed.emit()


class RenameEdit(QLineEdit):
    """Inline rename box: Enter saves, Esc cancels."""
    done = Signal(str)
    cancelled = Signal()

    def keyPressEvent(self, e) -> None:
        if e.key() == Qt.Key_Escape:
            self.cancelled.emit()
            return
        super().keyPressEvent(e)

    def focusOutEvent(self, e) -> None:
        super().focusOutEvent(e)
        if self.isVisible():
            self.done.emit(self.text())


class FileTitle(QStackedWidget):
    """A title label that turns into a text box for renaming (double-click or F2)."""
    renamed = Signal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.label = QLabel()
        self.label.setObjectName("h2")
        self.label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.edit = RenameEdit()
        self.edit.setStyleSheet("font-size: 11pt; font-weight: 600; min-height: 26px;")
        self.addWidget(self.label)
        self.addWidget(self.edit)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setFixedHeight(28)
        self._full = ""
        self.edit.done.connect(self._finish)
        self.edit.cancelled.connect(lambda: self.setCurrentWidget(self.label))
        self.editable = True

    def set_text(self, text: str) -> None:
        self._full = text
        self.label.setToolTip(text)
        self._elide()

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        self._elide()

    def _elide(self) -> None:
        self.label.setText(self.label.fontMetrics().elidedText(self._full, Qt.ElideRight, max(60, self.width())))

    def start_edit(self) -> None:
        if not self.editable:
            return
        self.edit.setText(self._full)
        self.setCurrentWidget(self.edit)
        self.edit.setFocus()
        self.edit.selectAll()

    def _finish(self, text: str) -> None:
        if self.currentWidget() is not self.edit:
            return
        self.setCurrentWidget(self.label)
        text = text.strip()
        if text and text != self._full:
            self.renamed.emit(text)

    def mouseDoubleClickEvent(self, e) -> None:
        self.start_edit()


def file_menu(parent, paths: list[str], on_rename=None, on_remove=None, extra=None) -> QMenu:
    """The standard right-click menu for finished files."""
    m = QMenu(parent)
    files = fileops.existing(paths)
    one = files[0] if len(files) == 1 else None
    if one:
        m.addAction(icons.icon("play", MUTED, 16), "Open", lambda: open_file(one))
    if files:
        m.addAction(icons.icon("folder", MUTED, 16), "Show in folder", lambda: reveal_in_folder(files[0]))
        m.addSeparator()
        label = "Copy file" if one else f"Copy {len(files)} files"
        m.addAction(icons.icon("copy", MUTED, 16), label + "\tCtrl+C", lambda: fileops.copy_files(files))
        if one:
            m.addAction(icons.icon("link", MUTED, 16), "Copy file path", lambda: fileops.copy_path(one))
        if one and on_rename:
            m.addAction(icons.icon("pencil", MUTED, 16), "Rename…\tF2", on_rename)
        win = parent.window() if parent is not None else None
        media = [f for f in files if mediaops.kind_of(f) in ("video", "image")]
        if media and hasattr(win, "send_to_editor"):
            m.addAction(icons.icon("film", MUTED, 16), "Edit in Video Editor", lambda: win.send_to_editor(media))
    for item in extra or []:
        if item is None:
            m.addSeparator()
        else:
            m.addAction(*item)
    if on_remove:
        m.addSeparator()
        m.addAction(icons.icon("trash", MUTED, 16), "Remove from list", on_remove)
    return m


class DragMixin:
    """Lets a card start an OS drag of its finished files."""
    _press_pos = None

    def drag_paths(self) -> list[str]:
        return []

    def drag_pixmap(self):
        return None

    def mousePressEvent(self, e) -> None:
        if e.button() == Qt.LeftButton:
            self._press_pos = e.position().toPoint()
            self._dragged = False
        super().mousePressEvent(e)
        e.accept()

    def clicked_plain(self, modifiers) -> None:
        pass

    def mouseMoveEvent(self, e) -> None:
        if self._press_pos is not None and e.buttons() & Qt.LeftButton:
            if (e.position().toPoint() - self._press_pos).manhattanLength() > QApplication.startDragDistance():
                paths = self.drag_paths()
                self._press_pos = None
                self._dragged = True
                if paths:
                    fileops.start_drag(self, paths, self.drag_pixmap())
                    return
        super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e) -> None:
        if e.button() == Qt.LeftButton and self._press_pos is not None and not getattr(self, "_dragged", False):
            self.clicked_plain(e.modifiers())
        self._press_pos = None
        super().mouseReleaseEvent(e)


class JobCard(DragMixin, QFrame):
    start_req = Signal(object)
    cancel_req = Signal(object)
    remove_req = Signal(object)
    renamed = Signal(object, str, str)    # job, old path, new path
    select_req = Signal(object, object)   # job, keyboard modifiers
    redo_req = Signal(object)

    def __init__(self, job: Job, verb: str = "Start", parent=None, can_redo: bool = True) -> None:
        super().__init__(parent)
        self.job = job
        self.can_redo = can_redo
        self.verb = verb
        self.setObjectName("card")
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setFocusPolicy(Qt.ClickFocus)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 12, 14, 12)
        lay.setSpacing(16)
        self.thumb = QLabel()
        self.thumb.setFixedSize(88, 56)
        self.thumb.setAlignment(Qt.AlignCenter)
        self.thumb.setStyleSheet("background: #0d0f12; border-radius: 9px;")
        lay.addWidget(self.thumb)
        mid = QVBoxLayout()
        mid.setSpacing(3)
        self.title = FileTitle()
        self.title.renamed.connect(self._rename)
        set_help(self.title, "File name", "Double-click (or press F2) to rename. Before processing this sets the "
                                          "new file's name; afterwards it renames the saved file.")
        mid.addWidget(self.title)
        self.sub = QLabel()
        self.sub.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        mid.addWidget(self.sub)
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setRange(0, 1000)
        self.bar.hide()
        mid.addSpacing(4)
        mid.addWidget(self.bar)
        lay.addLayout(mid, 1)
        self.redo_btn = QPushButton("Redo")
        self.redo_btn.setIcon(icons.icon("retry", "#c9ced8", 14))
        self.redo_btn.setCursor(Qt.PointingHandCursor)
        self.redo_btn.clicked.connect(lambda: self.redo_req.emit(self.job))
        set_help(self.redo_btn, "Redo", "Change the settings above, then click Redo to make this file again with "
                                        "them. The new file replaces this one and keeps its name.")
        self.redo_btn.hide()
        lay.addWidget(self.redo_btn)
        self.action = QPushButton()
        self.action.setMinimumWidth(104)
        self.action.setCursor(Qt.PointingHandCursor)
        self.action.clicked.connect(self._action)
        lay.addWidget(self.action)
        self.more = QToolButton()
        self.more.setObjectName("small")
        self.more.setIcon(icons.icon("more", MUTED, 18))
        self.more.setIconSize(QSize(18, 18))
        self.more.setCursor(Qt.PointingHandCursor)
        self.more.clicked.connect(lambda: self._menu().exec(self.more.mapToGlobal(self.more.rect().bottomLeft())))
        set_help(self.more, "More", "Open, show in folder, copy the file, rename, or remove from the list. "
                                    "Right-clicking the card does the same.")
        lay.addWidget(self.more)
        self._t = QTimer(self)
        self._t.setSingleShot(True)
        self._t.setInterval(120)
        self._t.timeout.connect(self.refresh)
        self._last = job.state
        job.changed.connect(self._kick)
        self.refresh()

    # drag / menus ----------------------------------------------------
    def drag_paths(self) -> list[str]:
        return self.job.outputs if self.job.state == "done" else []

    def clicked_plain(self, modifiers) -> None:
        self.select_req.emit(self.job, modifiers)

    def set_selected(self, on: bool) -> None:
        if self.property("selected") != on:
            self.setProperty("selected", on)
            self.setStyleSheet("QFrame#card { border: 1px solid rgba(76,141,255,0.8); "
                               "background: rgba(76,141,255,0.10); }" if on else "")

    def drag_pixmap(self):
        return self.job.thumb

    def _menu(self) -> QMenu:
        j = self.job
        if j.state == "done":
            extra = [(icons.icon("retry", MUTED, 16), "Redo with the current settings",
                      lambda: self.redo_req.emit(j))] if self.can_redo else None
            return file_menu(self, j.outputs, on_rename=self.title.start_edit if len(j.outputs) == 1 else None,
                             on_remove=lambda: self.remove_req.emit(j), extra=extra)
        m = QMenu(self)
        if not j.busy:
            m.addAction(icons.icon("pencil", MUTED, 16), "Set output name…\tF2", self.title.start_edit)
            m.addAction(icons.icon("folder", MUTED, 16), "Show original", lambda: reveal_in_folder(j.path))
        if j.state == "error" and j.error:
            m.addAction(icons.icon("help", MUTED, 16), "Why did it fail?",
                        lambda: QMessageBox.information(self, "What went wrong", j.error))
        m.addSeparator()
        m.addAction(icons.icon("trash", MUTED, 16), "Remove from list", lambda: self.remove_req.emit(j))
        return m

    def contextMenuEvent(self, e) -> None:
        self._menu().exec(e.globalPos())

    def keyPressEvent(self, e) -> None:
        if e.key() == Qt.Key_F2:
            self.title.start_edit()
        elif e.key() == Qt.Key_C and e.modifiers() & Qt.ControlModifier:
            if fileops.copy_files(self.job.outputs):
                self.window().toast.show_message("Copied. Paste it anywhere.")
        else:
            super().keyPressEvent(e)

    def mouseDoubleClickEvent(self, e) -> None:
        if self.job.state == "done" and len(self.job.outputs) == 1:
            open_file(self.job.outputs[0])

    def _rename(self, new: str) -> None:
        j = self.job
        if j.state == "done" and len(j.outputs) == 1:
            old = j.outputs[0]
            try:
                newp = fileops.rename_file(old, new)
            except Exception as e:  # noqa
                QMessageBox.warning(self, "Couldn't rename", str(e))
                return
            j.outputs = [newp]
            j.name = Path(newp).stem
            self.renamed.emit(j, old, newp)
        else:
            j.name = fileops.clean_name(new) or j.name
        j.changed.emit()

    def _action(self) -> None:
        j = self.job
        if j.busy:
            self.cancel_req.emit(j)
        elif j.state == "done":
            if len(j.outputs) == 1:
                open_file(j.outputs[0])
            elif j.outputs:
                reveal_in_folder(j.outputs[0])
        else:
            self.start_req.emit(j)

    def _kick(self) -> None:
        if self.job.state != self._last:
            self._last = self.job.state
            self._t.stop()
            self.refresh()
        elif not self._t.isActive():
            self._t.start()

    def refresh(self) -> None:
        j = self.job
        if j.state == "done" and j.outputs:
            title = Path(j.outputs[0]).name if len(j.outputs) == 1 else f"{j.name}  ·  {len(j.outputs)} files"
        else:
            title = j.name if j.name != Path(j.path).stem else Path(j.path).name
        self.title.set_text(title)
        self.title.editable = not j.busy and not (j.state == "done" and len(j.outputs) != 1)
        if j.thumb is not None:
            from .item_card import rounded
            self.thumb.setPixmap(rounded(j.thumb, 88, 56, 9))
        else:
            self.thumb.setPixmap(icons.pixmap(KIND_ICON.get(j.kind, "file"), "#4a515e", 24))
        colour = MUTED
        if j.state == "done":
            sizes = sum(os.path.getsize(p) for p in j.outputs if os.path.exists(p))
            txt = f"Done  ·  {engine.human_size(sizes)}"
            if j.extra.get("note"):
                txt += f"  ·  {j.extra['note']}"
            txt += "  ·  drag me anywhere"
            colour = SUCCESS
        elif j.state == "error":
            from ..proc import short_error
            txt, colour = short_error(j.error or ""), DANGER
        elif j.state in ("working", "waiting"):
            txt = j.status or "Waiting…"
        elif j.state == "cancelled":
            txt, colour = "Cancelled", FAINT
        else:
            txt = j.info or ""
        self.sub.setStyleSheet(f"color: {colour};")
        self.sub.setText(self.sub.fontMetrics().elidedText(txt, Qt.ElideRight, max(80, self.sub.width())))
        self.sub.setToolTip(j.error if j.state == "error" else txt)
        active = j.busy
        self.bar.setVisible(active)
        if active:
            if j.progress < 0 or j.state == "waiting":
                self.bar.setRange(0, 0)
            else:
                self.bar.setRange(0, 1000)
                self.bar.setValue(int(j.progress * 1000))
        self.redo_btn.setVisible(self.can_redo and j.state == "done")
        if j.busy:
            self.action.setText("Cancel")
            self.action.setObjectName("")
            self.action.setIcon(icons.icon("close", MUTED, 14))
        elif j.state == "done":
            self.action.setText("Open" if len(j.outputs) == 1 else "Show")
            self.action.setObjectName("")
            self.action.setIcon(icons.icon("play" if len(j.outputs) == 1 else "folder", "#eceef2", 14))
        elif j.state in ("error", "cancelled"):
            self.action.setText("Retry")
            self.action.setObjectName("primary")
            self.action.setIcon(icons.icon("retry", "#ffffff", 14))
        else:
            self.action.setText(self.verb)
            self.action.setObjectName("primary")
            self.action.setIcon(icons.icon("chevron-right", "#ffffff", 14))
        self.action.style().unpolish(self.action)
        self.action.style().polish(self.action)
        self.setCursor(Qt.OpenHandCursor if j.state == "done" else Qt.ArrowCursor)


def replace_output(history, old: Job | None, outs: list[str]) -> list[str]:
    """After a Redo (Slideshow, Join): delete the old file and give the new one its name."""
    if not old or not old.outputs or len(outs) != 1:
        return outs
    oldp = Path(old.outputs[0])
    try:
        if oldp.exists():
            oldp.unlink()
    except OSError:
        return outs
    history.delete_paths([str(oldp)])
    new = Path(outs[0])
    want = oldp.with_suffix(new.suffix)
    if new != want and not want.exists():
        try:
            new.rename(want)
            return [str(want)]
        except OSError:
            pass
    return outs


def remove_card_for(layout, job: Job) -> None:
    for i in range(layout.count()):
        w = layout.itemAt(i).widget()
        if w is not None and getattr(w, "job", None) is job:
            w.setParent(None)
            w.deleteLater()
            return


def folder_link() -> QPushButton:
    b = QPushButton()
    b.setObjectName("link")
    b.setProperty("folder_link", True)
    b.setIcon(icons.icon("folder", MUTED, 16))
    b.setIconSize(QSize(16, 16))
    b.setCursor(Qt.PointingHandCursor)
    b.clicked.connect(lambda: open_folder(settings.get("output_dir")))
    set_help(b, "Save folder", "Where finished files go. Click to open it. Change it in Settings.")
    refresh_folder_link(b)
    return b


def refresh_folder_link(b: QPushButton) -> None:
    if settings.get("save_mode") == "ask":
        b.setText("Asks where to save")
    else:
        d = Path(settings.get("output_dir"))
        b.setText("  ›  ".join(d.parts[-2:]))
        b.setToolTip(str(d))


class JobTool(QWidget):
    """Base for tools that turn a list of input files into output files."""
    key = "tool"
    title = "Tool"
    accepts = ("video", "audio", "image")
    verb = "Start"
    empty_title = "Drop files here"
    empty_hint = ""
    concurrency = 2
    can_redo = True          # finished files get a Redo button (make again with the current settings)

    def __init__(self, hub) -> None:
        super().__init__()
        self.hub = hub
        self.jobs: list[Job] = []
        self.cards: dict[int, JobCard] = {}
        self.pool = make_pool(self.concurrency)
        self.thumb_pool = make_pool(2)
        self.selected: set = set()
        self.setFocusPolicy(Qt.ClickFocus)
        self._ask_dir: str | None = None
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(14)

        opts = self.build_options()
        if opts is not None:
            panel = QFrame()
            panel.setObjectName("card")
            pl = QVBoxLayout(panel)
            pl.setContentsMargins(18, 14, 18, 14)
            pl.addWidget(opts)
            root.addWidget(panel)

        self.stack = QStackedWidget()
        self.empty = self._build_empty()
        self.stack.addWidget(self.empty)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        host = QWidget()
        self.list_lay = QVBoxLayout(host)
        self.list_lay.setContentsMargins(0, 2, 8, 2)
        self.list_lay.setSpacing(10)
        self.list_lay.addStretch(1)
        self.scroll.setWidget(host)
        self.stack.addWidget(self.scroll)
        root.addWidget(self.stack, 1)

        foot = QHBoxLayout()
        foot.setSpacing(10)
        self.folder_btn = folder_link()
        foot.addWidget(self.folder_btn)
        foot.addStretch(1)
        self.add_btn = QPushButton("Add files")
        self.add_btn.setObjectName("ghost")
        self.add_btn.setIcon(icons.icon("plus", MUTED, 14))
        self.add_btn.clicked.connect(self.browse)
        set_help(self.add_btn, "Add files", "Pick files from this PC. You can also drag them onto the window, "
                                            "or copy them in Explorer and press Ctrl+V here.")
        foot.addWidget(self.add_btn)
        self.sel_btn = QPushButton("Remove selected")
        self.sel_btn.setObjectName("ghost")
        self.sel_btn.setIcon(icons.icon("trash", MUTED, 14))
        self.sel_btn.clicked.connect(self.remove_selected)
        set_help(self.sel_btn, "Remove selected", "Click cards to select them (Ctrl-click or Shift-click for "
                                                  "several, Ctrl+A for all), then remove them here or with Delete.")
        foot.addWidget(self.sel_btn)
        self.clearall_btn = QPushButton("Clear all")
        self.clearall_btn.setObjectName("ghost")
        self.clearall_btn.clicked.connect(self.clear_all)
        set_help(self.clearall_btn, "Clear all", "Empties the list (you can Undo). Files you've already made are kept.")
        foot.addWidget(self.clearall_btn)
        self.redo_all_btn = QPushButton("Redo all")
        self.redo_all_btn.setObjectName("ghost")
        self.redo_all_btn.setIcon(icons.icon("retry", MUTED, 14))
        self.redo_all_btn.clicked.connect(self.redo_all)
        set_help(self.redo_all_btn, "Redo all", "Makes every finished file again with the settings above (or just "
                                                "the selected ones). Each new file replaces the old one.")
        foot.addWidget(self.redo_all_btn)
        self.clear_btn = QPushButton("Clear finished")
        self.clear_btn.setObjectName("ghost")
        self.clear_btn.clicked.connect(self.clear_finished)
        foot.addWidget(self.clear_btn)
        self.all_btn = QPushButton(f"{self.verb} all")
        self.all_btn.setObjectName("primary")
        self.all_btn.setMinimumWidth(140)
        self.all_btn.clicked.connect(self.start_all)
        set_help(self.all_btn, f"{self.verb} all", "Processes every file in the list with the options above. "
                                                    "Shortcut: Ctrl+Enter.")
        foot.addWidget(self.all_btn)
        root.addLayout(foot)
        self._refresh_footer()

    # ---- to override -------------------------------------------------
    def build_options(self) -> QWidget | None:
        return None

    def process(self, job: Job, progress, token) -> list[str]:
        raise NotImplementedError

    def file_filter(self) -> str:
        exts = set()
        for k in self.accepts:
            exts |= {"image": mediaops.IMAGE_EXT, "video": mediaops.VIDEO_EXT, "audio": mediaops.AUDIO_EXT}[k]
        return "Supported files (" + " ".join(f"*{e}" for e in sorted(exts)) + ");;All files (*)"

    def describe(self, job: Job) -> None:
        """Fill job.info (and thumbnail) in the background."""
        path, kind = job.path, job.kind

        def work(tok):
            info, thumb = "", None
            size = engine.human_size(os.path.getsize(path))
            if kind == "image":
                try:
                    import io
                    im, full = mediaops.open_thumb(path, (240, 240))
                    info = f"{full[0]} × {full[1]}  ·  {size}"
                    buf = io.BytesIO()
                    im.save(buf, "JPEG", quality=85)
                    thumb = buf.getvalue()
                except Exception:
                    info = size
            else:
                p = engine.probe(path)
                bits = [engine.fmt_time(p["duration"], ms=False)]
                if p["height"]:
                    bits.append(f"{p['height']}p")
                bits.append(size)
                info = "  ·  ".join(bits)
                job.extra["duration"] = p["duration"]
                if p["has_video"]:
                    out = mediaops.work_dir("thumb") / "t.jpg"
                    if engine.frame_at(Path(path), (p["duration"] or 0) * 0.2, out, 120, tok):
                        thumb = out.read_bytes()
                    import shutil
                    shutil.rmtree(out.parent, ignore_errors=True)
            return info, thumb

        def done(res):
            job.info, tb = res
            if tb:
                pm = QPixmap()
                if pm.loadFromData(tb):
                    job.thumb = pm
            job.changed.emit()

        submit(self.thumb_pool, work, on_done=done, on_error=lambda m: None, parent=self)

    # ---- list management ---------------------------------------------
    def _build_empty(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.addStretch(2)
        ic = QLabel()
        ic.setPixmap(icons.pixmap(getattr(self, "icon_name", "file"), "#3a404c", 52))
        ic.setAlignment(Qt.AlignCenter)
        lay.addWidget(ic)
        lay.addSpacing(8)
        t = QLabel(self.empty_title)
        t.setObjectName("emptyTitle")
        t.setAlignment(Qt.AlignCenter)
        lay.addWidget(t)
        s = QLabel(self.empty_hint)
        s.setProperty("muted", True)
        s.setAlignment(Qt.AlignCenter)
        s.setWordWrap(True)
        lay.addWidget(s)
        lay.addSpacing(16)
        row = QHBoxLayout()
        row.addStretch(1)
        b = QPushButton("Choose files")
        b.setObjectName("primary")
        b.setIcon(icons.icon("file", "#ffffff", 16))
        b.setMinimumWidth(150)
        b.clicked.connect(self.browse)
        row.addWidget(b)
        row.addStretch(1)
        lay.addLayout(row)
        lay.addStretch(3)
        return w

    def browse(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(self, f"{self.title}: choose files", str(Path.home()),
                                                self.file_filter())
        self.add_paths(files)

    def add_paths(self, paths: list[str]) -> int:
        added, skipped = 0, []
        for p in fileops.expand_paths(paths):
            if mediaops.kind_of(p) not in self.accepts:
                if mediaops.kind_of(p) != "other":
                    skipped.append(p)
                continue
            job = Job(p)
            self._add_job(job)
            self.describe(job)
            added += 1
        if skipped:
            hint = getattr(self.hub, "suggest_tool", None)
            if hint:
                hint(self.key, skipped)
            else:
                self.hub.toast.show_message(f"Skipped {len(skipped)} file(s) this tool can't use.")
        elif not added and paths:
            self.hub.toast.show_message("No photos, videos or audio files found there.")
        return added

    def _add_job(self, job: Job, index: int | None = None) -> None:
        index = len(self.jobs) if index is None else index
        self.jobs.insert(index, job)
        card = JobCard(job, self.verb, can_redo=self.can_redo)
        card.redo_req.connect(self.redo)
        card.start_req.connect(self.start)
        card.cancel_req.connect(self.cancel)
        card.remove_req.connect(self.remove)
        card.renamed.connect(lambda j, old, new: self.hub.history.update_path(old, new, Path(new).stem))
        card.select_req.connect(self._select)
        job.changed.connect(self._refresh_footer)
        self.cards[job.id] = card
        self.list_lay.insertWidget(index, card)
        self.stack.setCurrentWidget(self.scroll)
        self._refresh_footer()

    # ---- selection ----------------------------------------------------
    selected: set

    def _select(self, job: Job, mods) -> None:
        if not hasattr(self, "selected"):
            self.selected = set()
        if mods & Qt.ControlModifier:
            self.selected ^= {job.id}
        elif mods & Qt.ShiftModifier and self.selected:
            ids = [j.id for j in self.jobs]
            anchor = getattr(self, "_anchor", job.id)
            a, b = sorted((ids.index(anchor), ids.index(job.id))) if anchor in ids else (ids.index(job.id),) * 2
            self.selected = set(ids[a:b + 1])
        else:
            self.selected = set() if self.selected == {job.id} else {job.id}
        self._anchor = job.id
        self._paint_selection()

    def _paint_selection(self) -> None:
        sel = getattr(self, "selected", set())
        sel &= {j.id for j in self.jobs}
        for jid, card in self.cards.items():
            card.set_selected(jid in sel)
        self._refresh_footer()
        self.selection_changed()

    def selection_changed(self) -> None:
        """Hook for tools: the selected cards changed."""

    def select_all(self) -> None:
        self.selected = {j.id for j in self.jobs}
        self._paint_selection()

    def keyPressEvent(self, e) -> None:
        if e.key() == Qt.Key_A and e.modifiers() & Qt.ControlModifier:
            self.select_all()
        elif e.key() in (Qt.Key_Delete, Qt.Key_Backspace):
            if getattr(self, "selected", None):
                self.remove_selected()
            else:
                fw = QApplication.focusWidget()
                while fw is not None and not isinstance(fw, JobCard):
                    fw = fw.parentWidget()
                if fw is not None and fw.job in self.jobs:
                    self.remove(fw.job)
        elif e.key() == Qt.Key_Escape and getattr(self, "selected", None):
            self.selected = set()
            self._paint_selection()
        else:
            super().keyPressEvent(e)

    def mousePressEvent(self, e) -> None:
        # clicking empty space clears the selection
        if getattr(self, "selected", None):
            self.selected = set()
            self._paint_selection()
        super().mousePressEvent(e)

    def _take(self, jobs: list[Job]) -> list[tuple[int, Job]]:
        taken = []
        for j in jobs:
            if j not in self.jobs:
                continue
            if j.handle:
                j.handle.cancel()
            taken.append((self.jobs.index(j), j))
            self.jobs.remove(j)
            card = self.cards.pop(j.id, None)
            if card:
                card.setParent(None)
                card.deleteLater()
        if hasattr(self, "selected"):
            self.selected -= {j.id for _, j in taken}
        if not self.jobs:
            self.stack.setCurrentWidget(self.empty)
        self._refresh_footer()
        return taken

    def _restore(self, taken: list[tuple[int, Job]]) -> None:
        for idx, j in sorted(taken, key=lambda t: t[0]):
            if j.state in ("working", "waiting"):
                j.state = "cancelled"
            self._add_job(j, min(idx, len(self.jobs)))

    def remove(self, job: Job) -> None:
        taken = self._take([job])
        if taken:
            self.hub.toast.show_message(f"Removed “{job.name}”", "Undo", lambda: self._restore(taken))

    def remove_selected(self) -> None:
        sel = getattr(self, "selected", set())
        taken = self._take([j for j in self.jobs if j.id in sel])
        if taken:
            self.hub.toast.show_message(f"Removed {len(taken)} item{'s' if len(taken) != 1 else ''}", "Undo",
                                        lambda: self._restore(taken))

    def clear_all(self) -> None:
        taken = self._take(list(self.jobs))
        if taken:
            self.hub.toast.show_message(f"Cleared {len(taken)} item{'s' if len(taken) != 1 else ''}", "Undo",
                                        lambda: self._restore(taken))

    def clear_finished(self) -> None:
        for j in [j for j in self.jobs if j.state == "done"]:
            if j in self.jobs:
                self.jobs.remove(j)
            card = self.cards.pop(j.id, None)
            if card:
                card.setParent(None)
                card.deleteLater()
        if not self.jobs:
            self.stack.setCurrentWidget(self.empty)
        self._refresh_footer()

    def _refresh_footer(self) -> None:
        ready = [j for j in self.jobs if j.state in ("ready", "error", "cancelled")]
        self.all_btn.setVisible(len(ready) >= 1)
        self.all_btn.setText(f"{self.verb} all  {len(ready)}" if len(ready) > 1 else f"{self.verb}")
        ndone = sum(1 for j in self.jobs if j.state == "done")
        self.clear_btn.setVisible(ndone > 0)
        nsel_done = sum(1 for j in self.jobs if j.state == "done" and j.id in getattr(self, "selected", set()))
        self.redo_all_btn.setVisible(self.can_redo and ndone > 1)
        self.redo_all_btn.setText(f"Redo selected ({nsel_done})" if nsel_done else "Redo all")
        self.add_btn.setVisible(bool(self.jobs))
        nsel = len(getattr(self, "selected", set()) & {j.id for j in self.jobs})
        self.sel_btn.setVisible(nsel > 0)
        self.sel_btn.setText(f"Remove selected ({nsel})")
        self.clearall_btn.setVisible(len(self.jobs) > 0)
        refresh_folder_link(self.folder_btn)

    # ---- processing --------------------------------------------------
    def output_dir(self, single: bool = True) -> str | None:
        if settings.get("save_mode") == "ask":
            if self._ask_dir and not single:
                return self._ask_dir
            d = QFileDialog.getExistingDirectory(self, "Save to…", self._ask_dir or settings.get("output_dir"))
            if not d:
                return None
            self._ask_dir = d
            return d
        return settings.get("output_dir")

    def validate(self) -> bool:
        return True

    # ---- redo: make a finished file again with the current settings ----------
    def redo(self, job: Job) -> None:
        if job.busy or job.state != "done" or not self.validate():
            return
        self._redo(job)

    def redo_all(self) -> None:
        done = [j for j in self.jobs if j.state == "done"]
        sel = [j for j in done if j.id in getattr(self, "selected", set())]
        if not done or not self.validate():
            return
        for j in sel or done:
            self._redo(j)

    def _redo(self, job: Job) -> None:
        """Move the old file(s) aside (so the new one can take the same name), then process again.
        If it fails or is cancelled, the old files go straight back."""
        import shutil
        import time as _t
        from ..paths import cache_dir
        hold = cache_dir() / "redo" / f"{job.id}_{int(_t.time() * 1000)}"
        hold.mkdir(parents=True, exist_ok=True)
        held = []
        for p in job.outputs:
            if os.path.exists(p):
                dst = hold / f"{len(held)}_{Path(p).name}"
                try:
                    shutil.move(p, dst)
                    held.append((p, str(dst)))
                except OSError:
                    pass
        job.extra["redo_held"] = held
        job.extra["redo_outputs"] = list(job.outputs)
        self._launch(job, job.extra.get("out_dir") or settings.get("output_dir"))

    def _redo_finished(self, job: Job, outs: list[str]) -> list[str]:
        held = job.extra.pop("redo_held", None)
        job.extra.pop("redo_outputs", None)
        if held is None:
            return outs
        for _orig, tmp in held:
            try:
                os.remove(tmp)
            except OSError:
                pass
        self.hub.history.delete_paths([o for o, _ in held])
        if len(held) == 1 and len(outs) == 1:         # keep the old name (including any rename you did)
            new = Path(outs[0])
            want = Path(held[0][0]).with_suffix(new.suffix)
            if new != want and not want.exists():
                try:
                    new.rename(want)
                    outs = [str(want)]
                except OSError:
                    pass
        return outs

    def _redo_failed(self, job: Job) -> bool:
        held = job.extra.pop("redo_held", None)
        old = job.extra.pop("redo_outputs", None)
        if held is None:
            return False
        import shutil
        for orig, tmp in held:
            if os.path.exists(tmp) and not os.path.exists(orig):
                try:
                    shutil.move(tmp, orig)
                except OSError:
                    pass
        job.outputs = [o for o in (old or []) if os.path.exists(o)]
        return bool(job.outputs)

    def start_all(self) -> None:
        todo = [j for j in self.jobs if j.state in ("ready", "error", "cancelled")]
        if not todo or not self.validate():
            return
        out = self.output_dir(single=True)
        if not out:
            return
        for j in todo:
            self._launch(j, out)

    def start(self, job: Job) -> None:
        if not self.validate():
            return
        out = self.output_dir(single=True)
        if out:
            self._launch(job, out)

    def _launch(self, job: Job, out_dir: str) -> None:
        job.error = None
        job.extra["out_dir"] = out_dir
        job.set("waiting", "Waiting…", -1)
        self.before_launch(job)

        def work(progress, tok):
            job_prog = lambda f, t="": progress(f, t)
            return self.process(job, job_prog, tok)

        def prog(f, t):
            job.progress = f
            job.set("working", t or job.status)

        def done(outs):
            job.handle = None
            outs = self._redo_finished(job, [str(o) for o in outs])
            replaced = job.extra.pop("replaced", None)
            if replaced:                       # re-applied settings: the old file was replaced
                self.hub.history.delete_paths(replaced)
            job.outputs = [str(o) for o in outs]
            job.set("done", "Done", 1.0)
            self.after_done(job)
            for o in job.outputs:
                try:
                    size = os.path.getsize(o)
                except OSError:
                    size = 0
                self.hub.history.add(title=Path(o).stem, url=job.path, fmt=Path(o).suffix.lstrip(".").lower(),
                                     quality="", normalized=0, path=o, size=size, site=self.title)
            self.hub.notify_done()

        def err(m):
            job.handle = None
            if self._redo_failed(job):             # the redo failed: put the old file back
                job.set("done", "Done", 1.0)
                self.hub.toast.show_message(f"Couldn't redo {Path(job.outputs[0]).name}: "
                                            f"{m.splitlines()[0][:120]}. The old file is kept.")
                return
            job.error = m
            job.set("error", progress=0)

        def cancelled():
            job.handle = None
            if self._redo_failed(job):
                job.set("done", "Done", 1.0)
                return
            job.set("cancelled", progress=0)

        job.handle = submit(self.pool, work, on_progress=prog, on_done=done, on_error=err,
                            on_cancel=cancelled, parent=self)

    def after_done(self, job: Job) -> None:
        """Hook for tools: runs in the UI thread when a job finishes."""

    def before_launch(self, job: Job) -> None:
        job.extra["opts"] = self.current_options()

    def current_options(self) -> dict:
        return {}

    def cancel(self, job: Job) -> None:
        if job.handle:
            job.handle.cancel()
        elif job.state == "waiting":
            job.set("cancelled")

    def busy_count(self) -> int:
        return sum(1 for j in self.jobs if j.busy)

    def overall_progress(self) -> list[float]:
        return [max(0.0, j.progress) for j in self.jobs if j.busy]
