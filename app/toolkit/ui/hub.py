"""Toolkit home screen: a grid of tool tiles and quick search (recent files are in History)."""
from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QScrollArea, QSizePolicy,
                               QVBoxLayout, QWidget)

from .. import engine, fileops
from . import icons
from .helpmode import set_help
from .jobtool import DragMixin, file_menu
from .platform import open_file
from .theme import MUTED

TOOLS = [
    # key, title, blurb, icon, colour, keywords
    ("editor", "Video Editor", "Trim, stitch and polish videos with titles, music and transitions.",
     "film", "#e879f9", "edit editor timeline trim cut stitch clipchamp capcut titles transitions captions"),
    ("download", "Media Downloader", "Save video or audio from YouTube, Facebook, Instagram and more.",
     "download", "#4c8dff", "youtube facebook instagram tiktok link mp3 mp4 wav trim"),
    ("playlist", "Playlist Downloader", "Spotify, Apple Music or YouTube Music playlists as WAV or MP3.",
     "music", "#a3e635", "playlist spotify apple music youtube music deezer album songs wav mp3 dance music "
                         "assembly concert"),
    ("compress", "Video Compressor", "Shrink videos to fit email, Teams or the website.",
     "compress", "#2fb8a6", "smaller size email teams shrink reduce"),
    ("convert", "Batch Converter", "iPhone HEIC → JPG, MOV → MP4, WAV → MP3, resize photos.",
     "convert", "#9b7bff", "heic jpg png webp mov mp4 mp3 resize photos format"),
    ("slideshow", "Slideshow Maker", "Turn photos and music into a polished MP4.",
     "photos", "#ffb547", "photos music farewell presentation ken burns"),
    ("joinsplit", "Join & Split", "Stitch clips together, or cut a long recording into parts.",
     "join", "#3ccf8e", "merge combine concat cut parts chop"),
    ("cleanup", "Audio Cleanup", "Less noise and hum, clearer speech, no dead air.",
     "sparkle", "#ff7eb6", "noise hum speech silence voice podcast"),
    ("record", "Screen Recorder", "Record your screen, a window or the webcam.",
     "record", "#ff6b6b", "screen capture webcam camera tutorial"),
    ("qr", "QR Code Maker", "Links, Wi-Fi, email and contact cards, with your logo and a caption.",
     "qr", "#5ecbf5", "qr code barcode wifi link poster scan"),
    ("bgremove", "Background Remover", "Cut people out of portraits and add a new background.",
     "person", "#f28c5b", "portrait background remove cut out staff photo id card transparent png"),
]

WIDE = "editor"                 # shown as one wide tile across the top of the home page


class Tile(QFrame):
    clicked = Signal(str)

    def __init__(self, key: str, title: str, blurb: str, icon: str, colour: str, wide: bool = False) -> None:
        super().__init__()
        self.key = key
        if wide:
            self._build_wide(title, blurb, icon, colour)
            return
        self.setObjectName("tile")
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumHeight(150)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        c = QColor(colour)
        self._colour = colour
        self.setStyleSheet(
            "QFrame#tile { background: #1a1d23; border: 1px solid transparent; border-radius: 16px; }"
            "QFrame#tile:hover { border-color: %s; background: #1d2128; }" % colour)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 18, 18, 16)
        lay.setSpacing(8)
        top = QHBoxLayout()
        badge = QLabel()
        badge.setFixedSize(44, 44)
        badge.setAlignment(Qt.AlignCenter)
        badge.setStyleSheet(f"background: rgba({c.red()},{c.green()},{c.blue()},0.16); border-radius: 12px;")
        badge.setPixmap(icons.pixmap(icon, colour, 22))
        top.addWidget(badge)
        top.addStretch(1)
        self.status = QLabel()
        self.status.setStyleSheet(f"color: {colour}; font-size: 9pt; font-weight: 600;")
        top.addWidget(self.status, 0, Qt.AlignTop)
        lay.addLayout(top)
        lay.addSpacing(4)
        t = QLabel(title)
        t.setStyleSheet("font-size: 11.5pt; font-weight: 600;")
        lay.addWidget(t)
        b = QLabel(blurb)
        self.blurb = b
        b.setWordWrap(True)
        b.setProperty("muted", True)
        b.setStyleSheet("font-size: 9.5pt;")
        lay.addWidget(b)
        lay.addStretch(1)
        set_help(self, title, blurb)

    def _build_wide(self, title: str, blurb: str, icon: str, colour: str) -> None:
        """The Video Editor's banner tile: centred, with a soft gradient so it stands out."""
        self.setObjectName("tile")
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumHeight(150)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        c = QColor(colour)
        self._colour = colour
        self.setStyleSheet(
            "QFrame#tile { border-radius: 16px; border: 1px solid #3b2645;"
            " background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #2b1733, stop:0.5 #1c1b2c,"
            " stop:1 #13213a); }"
            "QFrame#tile:hover { border-color: %s; background: qlineargradient(x1:0, y1:0, x2:1, y2:1,"
            " stop:0 #351c3f, stop:0.5 #211f34, stop:1 #172843); }" % colour)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 14, 18, 14)
        lay.setSpacing(6)
        top = QHBoxLayout()
        top.addStretch(1)
        self.status = QLabel()
        self.status.setStyleSheet(f"color: {colour}; font-size: 9pt; font-weight: 600; background: transparent;")
        top.addWidget(self.status)
        lay.addLayout(top)
        lay.addStretch(1)
        mid = QHBoxLayout()
        mid.setSpacing(16)
        mid.addStretch(1)
        badge = QLabel()
        badge.setFixedSize(56, 56)
        badge.setAlignment(Qt.AlignCenter)
        badge.setStyleSheet(f"background: rgba({c.red()},{c.green()},{c.blue()},0.20); border-radius: 15px;")
        badge.setPixmap(icons.pixmap(icon, colour, 28))
        mid.addWidget(badge)
        txt = QVBoxLayout()
        txt.setSpacing(3)
        t = QLabel(title)
        t.setStyleSheet("font-size: 14pt; font-weight: 700; background: transparent;")
        txt.addWidget(t)
        b = QLabel(blurb)
        self.blurb = b
        b.setProperty("muted", True)
        b.setStyleSheet("font-size: 10pt; background: transparent;")
        txt.addWidget(b)
        chips = QLabel("Trim · Titles & text · Music · Colour · Transitions · Export")
        chips.setStyleSheet(f"color: {colour}; font-size: 9pt; font-weight: 600; background: transparent;")
        txt.addWidget(chips)
        mid.addLayout(txt)
        mid.addStretch(1)
        lay.addLayout(mid)
        lay.addStretch(1)
        set_help(self, title, blurb)

    def mouseReleaseEvent(self, e) -> None:
        if e.button() == Qt.LeftButton and self.rect().contains(e.position().toPoint()):
            self.clicked.emit(self.key)

    def set_best(self, on: bool) -> None:
        if getattr(self, "_best", False) == on:
            return
        self._best = on
        base = self.styleSheet().split("/*best*/")[0]
        self.setStyleSheet(base + ("/*best*/ QFrame#tile { border-color: %s; }" % self._colour if on else ""))

    def set_status(self, text: str) -> None:
        self.status.setText(text)


class RecentChip(DragMixin, QFrame):
    def __init__(self, row, history) -> None:
        super().__init__()
        self.row = row
        self.history = history
        self.setObjectName("card")
        self.setCursor(Qt.OpenHandCursor)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(10)
        kind = (row.fmt or "").lower()
        ic = "image" if kind in ("jpg", "png", "webp") else ("music" if kind in ("mp3", "wav", "m4a", "flac")
                                                               else "video")
        i = QLabel()
        i.setPixmap(icons.pixmap(ic, MUTED, 18))
        lay.addWidget(i)
        v = QVBoxLayout()
        v.setSpacing(0)
        name = Path(row.path).name if row.path else row.title
        n = QLabel()
        n.setText(n.fontMetrics().elidedText(name, Qt.ElideMiddle, 210))
        n.setToolTip(row.path)
        v.addWidget(n)
        s = QLabel(f"{row.site or ''}  ·  {engine.human_size(row.size) if row.size else ''}")
        s.setProperty("muted", True)
        s.setStyleSheet("font-size: 8.5pt;")
        v.addWidget(s)
        lay.addLayout(v, 1)
        set_help(self, "Recent file", "Drag it anywhere to copy it, double-click to open, or right-click to copy, "
                                      "rename or show it in its folder.")

    def drag_paths(self):
        return [self.row.path]

    def mouseDoubleClickEvent(self, e) -> None:
        if os.path.exists(self.row.path):
            open_file(self.row.path)

    def contextMenuEvent(self, e) -> None:
        file_menu(self, [self.row.path]).exec(e.globalPos())


class HomePage(QWidget):
    open_tool = Signal(str)

    def __init__(self, history) -> None:
        super().__init__()
        self.history = history
        self.tiles: dict[str, Tile] = {}
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        outer.addWidget(scroll)
        body = QWidget()
        scroll.setWidget(body)
        lay = QVBoxLayout(body)
        lay.setContentsMargins(0, 0, 8, 0)
        lay.setSpacing(18)

        self.search = QLineEdit()
        self.search.setObjectName("urlBox")
        self.search.setPlaceholderText("What do you want to do?  e.g. “shrink a video”, “heic”, “record”   (Ctrl+K)")
        self.search.setClearButtonEnabled(True)
        self.search.addAction(icons.icon("search", MUTED, 18), QLineEdit.LeadingPosition)
        self.search.textChanged.connect(self._filter)
        self.search.returnPressed.connect(self._open_first)
        set_help(self.search, "Find a tool", "Type what you want to do and press Enter to open the best match.")
        lay.addWidget(self.search)
        self.enter_hint = QLabel("")
        self.enter_hint.setProperty("muted", True)
        self.enter_hint.hide()
        lay.addWidget(self.enter_hint)

        self.grid_host = QWidget()
        self.grid = QGridLayout(self.grid_host)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(14)
        for key, title, blurb, icon, colour, _kw in TOOLS:
            t = Tile(key, title, blurb, icon, colour, wide=key == WIDE)
            t.clicked.connect(self.open_tool.emit)
            self.tiles[key] = t
        lay.addWidget(self.grid_host)
        self.no_match = QLabel("No tool matches that. Try a word like “smaller”, “photo”, “music” or “record”.")
        self.no_match.setProperty("muted", True)
        self.no_match.setWordWrap(True)
        self.no_match.hide()
        lay.addWidget(self.no_match)
        self._cols = 0

        self.recent_title = QLabel("Recent files")
        self.recent_title.setObjectName("h2")
        lay.addSpacing(6)
        lay.addWidget(self.recent_title)
        self.recent_host = QWidget()
        self.recent = QGridLayout(self.recent_host)
        self.recent.setContentsMargins(0, 0, 0, 0)
        self.recent.setSpacing(10)
        lay.addWidget(self.recent_host)
        lay.addStretch(1)
        self._layout_tiles()
        self.reload_recent()
        # shown while files are dragged over the home page
        self.drop_hint = QLabel("Drop to choose a tool", self)
        self.drop_hint.setAlignment(Qt.AlignCenter)
        self.drop_hint.setStyleSheet("background: rgba(16,18,22,0.88); border: 2px dashed #4c8dff; "
                                     "border-radius: 18px; color: #eceef2; font-size: 15pt; font-weight: 600;")
        self.drop_hint.hide()

    def show_drop_hint(self, on: bool) -> None:
        if on:
            self.drop_hint.setGeometry(self.rect().adjusted(4, 4, -4, -4))
            self.drop_hint.raise_()
        self.drop_hint.setVisible(on)

    def _visible_tiles(self) -> list[Tile]:
        """Tools matching the search, best first (forgiving: synonyms, part-words and typos work)."""
        from .toolsearch import rank
        return [self.tiles[k] for k in rank(self.search.text(), TOOLS)]

    @staticmethod
    def _cols_for(w: int) -> int:
        return 3 if w >= 700 else (2 if w >= 440 else 1)

    def _fit_tiles(self) -> None:
        """Make every tile tall enough for its wrapped description (no text spilling out)."""
        cols = max(1, self._cols)
        avail = self.width() - 24              # page width minus the scroll bar and margin
        tw = max(160, (avail - self.grid.spacing() * (cols - 1)) // cols)
        tiles = self._visible_tiles()
        wide_on_top = not self.search.text().strip()
        normal = [t for t in tiles if not (wide_on_top and t.key == WIDE)]
        need = max([150] + [t.layout().totalHeightForWidth(tw) for t in normal])
        for t in tiles:
            t.setFixedHeight(need)

    def _layout_tiles(self) -> None:
        w = max(1, self.width())
        cols = self._cols_for(w)
        tiles = self._visible_tiles()
        for t in self.tiles.values():
            self.grid.removeWidget(t)
            t.setVisible(False)
        searching = bool(self.search.text().strip())
        i = 0
        for t in tiles:
            if t.key == WIDE and not searching:        # the Video Editor gets a full-width tile on top
                self.grid.addWidget(t, 0, 0, 1, cols)
                i = cols
            else:
                self.grid.addWidget(t, i // cols, i % cols)
                i += 1
            t.setVisible(True)
        for t in self.tiles.values():                 # outline the best match: Enter opens it
            t.set_best(searching and bool(tiles) and t is tiles[0])
        self.no_match.setVisible(searching and not tiles)
        if searching and tiles:
            name = {t[0]: t[1] for t in TOOLS}[tiles[0].key]
            self.enter_hint.setText(f"Press Enter to open {name}")
        self.enter_hint.setVisible(searching and bool(tiles))
        for c in range(4):
            self.grid.setColumnStretch(c, 1 if c < cols else 0)
        self._cols = cols
        self._fit_tiles()

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        if self._cols_for(self.width()) != self._cols:
            self._layout_tiles()
        else:
            self._fit_tiles()

    def _filter(self) -> None:
        self._layout_tiles()

    def _open_first(self) -> None:
        tiles = self._visible_tiles()
        if tiles:
            self.open_tool.emit(tiles[0].key)
            self.search.clear()

    def reload_recent(self) -> None:
        """Recent files now live only in History (the clock button), keeping the home page tidy."""
        self.recent_title.hide()
        self.recent_host.hide()

    def set_status(self, key: str, text: str) -> None:
        if key in self.tiles:
            self.tiles[key].set_status(text)
