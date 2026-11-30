"""One card in the download queue – shows only what matters for its current state."""
from __future__ import annotations

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import (QComboBox, QFrame, QHBoxLayout, QLabel, QMenu, QProgressBar, QPushButton,
                               QSizePolicy, QToolButton, QVBoxLayout)

from pathlib import Path

from .. import engine, fileops
from ..models import QueueItem
from . import icons
from .helpmode import set_help
from .jobtool import DragMixin, FileTitle
from .theme import DANGER, FAINT, MUTED, SUCCESS, TRIM_YELLOW

THUMB_W, THUMB_H = 136, 76


def rounded(pm: QPixmap, w: int, h: int, r: int = 10) -> QPixmap:
    dpr = 2
    src = pm.scaled(w * dpr, h * dpr, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
    out = QPixmap(w * dpr, h * dpr)
    out.fill(Qt.transparent)
    p = QPainter(out)
    p.setRenderHint(QPainter.Antialiasing)
    path = QPainterPath()
    path.addRoundedRect(0, 0, w * dpr, h * dpr, r * dpr, r * dpr)
    p.setClipPath(path)
    p.drawPixmap((w * dpr - src.width()) // 2, (h * dpr - src.height()) // 2, src)
    p.end()
    out.setDevicePixelRatio(dpr)
    return out


class ItemCard(DragMixin, QFrame):
    startRequested = Signal(object)
    cancelRequested = Signal(object)
    removeRequested = Signal(object)
    trimRequested = Signal(object)
    openRequested = Signal(object)
    folderRequested = Signal(object)
    copyRequested = Signal(object)
    fileRenamed = Signal(str, str)
    browserRequested = Signal(object)

    def __init__(self, item: QueueItem, parent=None) -> None:
        super().__init__(parent)
        self.item = item
        self.setObjectName("card")
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._updating = False
        self._thumb_set = False
        self._qual_sig = None

        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 14, 16, 14)
        lay.setSpacing(18)

        self.thumb = QLabel()
        self.thumb.setFixedSize(THUMB_W, THUMB_H)
        self.thumb.setAlignment(Qt.AlignCenter)
        self.thumb.setStyleSheet("background: #0d0f12; border-radius: 10px;")
        self.badge = QLabel(self.thumb)
        self.badge.setStyleSheet("background: rgba(0,0,0,180); color: white; border-radius: 5px; "
                                 "padding: 1px 6px; font-size: 8pt; font-weight: 600;")
        self.badge.hide()
        lay.addWidget(self.thumb, 0, Qt.AlignTop)

        mid = QVBoxLayout()
        mid.setSpacing(4)
        mid.setContentsMargins(0, 2, 0, 0)
        self.title = FileTitle()
        self.title.setMinimumWidth(100)
        self.title.renamed.connect(self._rename)
        set_help(self.title, "Name", "Double-click (or press F2) to rename. Before downloading this sets the file "
                                     "name; afterwards it renames the saved file.")
        mid.addWidget(self.title)
        self.setFocusPolicy(Qt.ClickFocus)
        self.sub = QLabel()
        self.sub.setProperty("muted", True)
        self.sub.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        mid.addWidget(self.sub)
        mid.addSpacing(8)

        opts = QHBoxLayout()
        opts.setSpacing(8)
        self.fmt = QComboBox()
        self.fmt.setObjectName("cardCombo")
        for key, meta in engine.FORMATS.items():
            self.fmt.addItem(key.upper(), key)
        self.fmt.setFixedWidth(96)
        set_help(self.fmt, "Format",
                 "MP4 = video. MP3 = compressed audio, good for most uses. "
                 "WAV = uncompressed audio for sound desks and editing.")
        opts.addWidget(self.fmt)
        self.qual = QComboBox()
        self.qual.setObjectName("cardCombo")
        self.qual.setMinimumWidth(110)
        set_help(self.qual, "Video quality",
                 "'Source' keeps the original resolution. Pick 720p or 480p for much smaller "
                 "files that still look good on a projector.")
        opts.addWidget(self.qual)
        self.trim = QPushButton("Trim")
        self.trim.setObjectName("trimPill")
        self.trim.setIcon(icons.icon("scissors", MUTED, 16))
        self.trim.setIconSize(QSize(16, 16))
        self.trim.setCursor(Qt.PointingHandCursor)
        set_help(self.trim, "Trim",
                 "Open the trim editor to cut out just the part you need. Drag the yellow handles "
                 "or type exact start and end times.")
        opts.addWidget(self.trim)
        self.norm = QPushButton("Normalise")
        self.norm.setObjectName("pill")
        self.norm.setCheckable(True)
        self.norm.setIcon(icons.icon("wave", MUTED, 16))
        self.norm.setIconSize(QSize(16, 16))
        self.norm.setCursor(Qt.PointingHandCursor)
        set_help(self.norm, "Normalise volume",
                 "Evens out loudness so this clip plays at the same volume as your others. "
                 "Handy for assemblies and playlists. It adds a few seconds of processing.")
        opts.addWidget(self.norm)
        opts.addStretch(1)
        mid.addLayout(opts)

        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setRange(0, 1000)
        self.bar.hide()
        mid.addSpacing(6)
        mid.addWidget(self.bar)
        lay.addLayout(mid, 1)

        right = QHBoxLayout()
        right.setSpacing(6)
        self.action = QPushButton("Download")
        self.action.setObjectName("primary")
        self.action.setMinimumWidth(116)
        self.action.setCursor(Qt.PointingHandCursor)
        set_help(self.action, "Main action",
                 "Download starts this item. While it's working this becomes Cancel. "
                 "When it's finished, Open plays the file.")
        right.addWidget(self.action, 0, Qt.AlignTop)
        self.more = QToolButton()
        self.more.setObjectName("small")
        self.more.setIcon(icons.icon("more", MUTED, 18))
        self.more.setIconSize(QSize(18, 18))
        self.more.setPopupMode(QToolButton.InstantPopup)
        self.more.setCursor(Qt.PointingHandCursor)
        set_help(self.more, "More options",
                 "Show in folder, copy or open the link, clear the trim, or remove this item.")
        self.menu = QMenu(self)
        self.more.setMenu(self.menu)
        self.menu.aboutToShow.connect(self._build_menu)
        right.addWidget(self.more, 0, Qt.AlignTop)
        lay.addLayout(right)

        self.fmt.currentIndexChanged.connect(self._fmt_changed)
        self.qual.currentIndexChanged.connect(self._qual_changed)
        self.norm.toggled.connect(self._norm_changed)
        self.trim.clicked.connect(lambda: self.trimRequested.emit(self.item))
        self.action.clicked.connect(self._action)
        # progress arrives many times a second - redraw at most ~8 times a second
        self._refresh_timer = QTimer(self)
        self._refresh_timer.setSingleShot(True)
        self._refresh_timer.setInterval(120)
        self._refresh_timer.timeout.connect(self.refresh)
        self._last_state = item.state
        item.changed.connect(self._schedule_refresh)
        self.refresh()

    def _schedule_refresh(self) -> None:
        if self.item.state != self._last_state:      # state changes show instantly
            self._last_state = self.item.state
            self._refresh_timer.stop()
            self.refresh()
        elif not self._refresh_timer.isActive():
            self._refresh_timer.start()

    # ------------------------------------------------------------ menu
    def _build_menu(self) -> None:
        m = self.menu
        m.clear()
        it = self.item
        if it.state == "done" and it.output_path:
            m.addAction(icons.icon("play", MUTED, 16), "Open", lambda: self.openRequested.emit(it))
            m.addAction(icons.icon("folder", MUTED, 16), "Show in folder", lambda: self.folderRequested.emit(it))
            m.addSeparator()
            m.addAction(icons.icon("copy", MUTED, 16), "Copy file\tCtrl+C", self._copy_file)
            m.addAction(icons.icon("link", MUTED, 16), "Copy file path", lambda: fileops.copy_path(it.output_path))
            m.addAction(icons.icon("pencil", MUTED, 16), "Rename…\tF2", self.title.start_edit)
            m.addSeparator()
        elif not it.busy:
            m.addAction(icons.icon("pencil", MUTED, 16), "Set file name…\tF2", self.title.start_edit)
        if it.url:
            m.addAction(icons.icon("paste", MUTED, 16), "Copy link", lambda: self.copyRequested.emit(it))
            m.addAction(icons.icon("link", MUTED, 16), "Open link in browser",
                        lambda: self.browserRequested.emit(it))
        if it.trimmed and not it.busy:
            m.addAction(icons.icon("scissors", MUTED, 16), "Clear trim", self._clear_trim)
        if it.state == "error" and it.error:
            m.addAction(icons.icon("help", MUTED, 16), "Why did it fail?", self._show_error)
        m.addSeparator()
        m.addAction(icons.icon("trash", MUTED, 16), "Remove from list", lambda: self.removeRequested.emit(it))

    def _clear_trim(self) -> None:
        self.item.trim_start = self.item.trim_end = None
        if self.item.state == "done":
            self.item.set_state("ready")
        else:
            self.item.changed.emit()

    def _show_error(self) -> None:
        from PySide6.QtWidgets import QMessageBox
        QMessageBox.information(self, "What went wrong", self.item.error or "Unknown error")

    def mouseDoubleClickEvent(self, e) -> None:
        if self.item.state == "done":
            self.openRequested.emit(self.item)

    def contextMenuEvent(self, e) -> None:
        self._build_menu()
        self.menu.exec(e.globalPos())

    def keyPressEvent(self, e) -> None:
        if e.key() == Qt.Key_F2:
            self.title.start_edit()
        elif e.key() == Qt.Key_C and e.modifiers() & Qt.ControlModifier:
            self._copy_file()
        else:
            super().keyPressEvent(e)

    # drag the finished file out of the app (makes a copy where it's dropped)
    def drag_paths(self) -> list[str]:
        it = self.item
        return [it.output_path] if it.state == "done" and it.output_path else []

    def drag_pixmap(self):
        pm = self.thumb.pixmap()
        return pm if pm is not None and not pm.isNull() else None

    def _copy_file(self) -> None:
        if self.item.output_path and fileops.copy_files([self.item.output_path]):
            w = self.window()
            if hasattr(w, "toast"):
                w.toast.show_message("File copied. Paste it into a folder, email or Teams.")

    def _rename(self, new: str) -> None:
        it = self.item
        if it.state == "done" and it.output_path:
            old = it.output_path
            try:
                newp = fileops.rename_file(old, new)
            except Exception as ex:  # noqa
                from PySide6.QtWidgets import QMessageBox
                QMessageBox.warning(self, "Couldn't rename", str(ex))
                return
            it.output_path = newp
            it.title = Path(newp).stem
            self.fileRenamed.emit(old, newp)
        else:
            it.title = fileops.clean_name(new) or it.title
        it.changed.emit()

    # ------------------------------------------------------------ events
    def _reset_if_done(self) -> None:
        if self.item.state in ("done", "error", "cancelled"):
            self.item.set_state("ready")
        else:
            self.item.changed.emit()

    def _fmt_changed(self) -> None:
        if self._updating:
            return
        key = self.fmt.currentData()
        if key and key != self.item.fmt:
            self.item.fmt = key
            self._reset_if_done()

    def _qual_changed(self) -> None:
        if self._updating:
            return
        q = self.qual.currentData()
        if q != self.item.quality:
            self.item.quality = q
            self._reset_if_done()

    def _norm_changed(self, v: bool) -> None:
        if self._updating:
            return
        self.item.normalize = v
        self._reset_if_done()

    def _action(self) -> None:
        st = self.item.state
        if self.item.busy or st == "waiting":
            self.cancelRequested.emit(self.item)
        elif st == "done":
            self.openRequested.emit(self.item)
        else:
            self.startRequested.emit(self.item)

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        self._elide()

    def _elide(self) -> None:
        it = self.item
        if it.state == "done" and it.output_path:
            title = Path(it.output_path).name
        else:
            title = it.title or it.url
        self.title.set_text(title)
        self.title.editable = not it.busy
        self.sub.setText(self.sub.fontMetrics().elidedText(self._sub_text, Qt.ElideRight, max(80, self.sub.width())))

    # ------------------------------------------------------------ view
    def _subtitle(self) -> tuple[str, str]:
        it = self.item
        st = it.state
        if st == "error":
            from ..proc import short_error
            return short_error(it.error), DANGER
        if st == "done":
            return it.status, SUCCESS
        if st in ("downloading", "converting", "preparing", "waiting", "fetching", "cancelled"):
            return it.status, MUTED if st != "cancelled" else FAINT
        bits = [it.site]
        if it.duration:
            bits.append(engine.fmt_time(it.duration, ms=False))
        if it.source_height and it.kind == "video":
            bits.append(f"{it.source_height}p")
        if getattr(it, "playlist", None):
            bits.append(f"from {it.playlist}")
        return "  ·  ".join(b for b in bits if b), MUTED

    def refresh(self) -> None:
        it = self.item
        self._updating = True
        try:
            self.title.setToolTip(it.title or it.url)
            self._sub_text, colour = self._subtitle()
            self.sub.setStyleSheet(f"color: {colour};")
            self.sub.setToolTip(it.error if it.state == "error" else (it.output_path or it.url or ""))

            if it.thumb_bytes and not self._thumb_set:
                pm = QPixmap()
                if pm.loadFromData(it.thumb_bytes):
                    self.thumb.setPixmap(rounded(pm, THUMB_W, THUMB_H))
                    self._thumb_set = True
            if not self._thumb_set:
                self.thumb.setPixmap(icons.pixmap("wave" if it.kind == "audio" else "play", "#3a404c", 28))
            if it.duration:
                self.badge.setText(engine.fmt_time(it.duration, ms=False))
                self.badge.adjustSize()
                self.badge.move(THUMB_W - self.badge.width() - 6, THUMB_H - self.badge.height() - 6)
                self.badge.show()

            idx = self.fmt.findData(it.fmt)
            if idx >= 0:
                self.fmt.setCurrentIndex(idx)

            sig = (tuple(it.quality_choices), it.source_height)
            if sig != self._qual_sig:
                self._qual_sig = sig
                self.qual.clear()
                self.qual.addItem(f"Source · {it.source_height}p" if it.source_height else "Source", None)
                choices = it.quality_choices or ([] if it.source_height else
                                                 [h for h in engine.STANDARD_HEIGHTS if h <= 1080])
                for h in choices:
                    self.qual.addItem(f"{h}p", h)
            self.qual.setCurrentIndex(max(0, self.qual.findData(it.quality)))
            self.qual.setVisible(it.kind == "video")
            self.norm.setChecked(it.normalize)
            self.norm.setIcon(icons.icon("wave", "#ffffff" if it.normalize else MUTED, 16))

            if it.trimmed:
                s = engine.fmt_time(it.trim_start or 0, ms=False)
                e = engine.fmt_time(it.trim_end if it.trim_end is not None else it.duration, ms=False)
                self.trim.setText(f"{s} – {e}")
                self.trim.setIcon(icons.icon("scissors", TRIM_YELLOW, 16))
            else:
                self.trim.setText("Trim")
                self.trim.setIcon(icons.icon("scissors", MUTED, 16))
            self.trim.setProperty("active", it.trimmed)
            self.trim.style().unpolish(self.trim)
            self.trim.style().polish(self.trim)

            editable = not it.busy and it.state != "waiting"
            for w in (self.fmt, self.qual, self.norm):
                w.setEnabled(editable)
            self.trim.setEnabled(editable and it.state != "fetching")

            st = it.state
            active = st in ("downloading", "converting", "preparing", "fetching", "waiting")
            self.bar.setVisible(active)
            if active:
                if it.progress < 0 or st in ("fetching", "waiting"):
                    self.bar.setRange(0, 0)
                else:
                    self.bar.setRange(0, 1000)
                    self.bar.setValue(int(it.progress * 1000))

            if it.busy or st == "waiting":
                self.action.setText("Cancel")
                self.action.setObjectName("")
                self.action.setIcon(icons.icon("close", MUTED, 14))
            elif st == "done":
                self.action.setText("Open")
                self.action.setObjectName("")
                self.action.setIcon(icons.icon("play", "#eceef2", 14))
            elif st in ("error", "cancelled"):
                self.action.setText("Retry")
                self.action.setObjectName("primary")
                self.action.setIcon(icons.icon("retry", "#ffffff", 14))
            else:
                self.action.setText("Convert" if it.local_file else "Download")
                self.action.setObjectName("primary")
                self.action.setIcon(icons.icon("download", "#ffffff", 14))
            self.action.setEnabled(True)
            self.action.style().unpolish(self.action)
            self.action.style().polish(self.action)
            self._elide()
            self.setCursor(Qt.OpenHandCursor if st == "done" else Qt.ArrowCursor)
        finally:
            self._updating = False
