"""Toolkit home screen: a grid of tool tiles and quick search (recent files are in History)."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QScrollArea, QSizePolicy,
                               QVBoxLayout, QWidget)

from . import icons
from .helpmode import set_help
from .theme import ACCENT, BORDER_STRONG, ICON, MUTED, SURFACE, SURFACE_2, SURFACE_HOVER, TEXT

TOOLS = [
    # key, title, blurb, icon, keywords
    ("editor", "Video Editor", "Trim, stitch and polish videos with titles, music and transitions.",
     "film", "edit editor timeline trim cut stitch clipchamp capcut titles transitions captions"),
    ("download", "Media Downloader", "Save video or audio from YouTube, Facebook, Instagram and more.",
     "download", "youtube facebook instagram tiktok link mp3 mp4 wav trim"),
    ("playlist", "Playlist Downloader", "Spotify, Apple Music or YouTube Music playlists as WAV or MP3.",
     "music", "playlist spotify apple music youtube music deezer album songs wav mp3 dance music "
              "assembly concert"),
    ("compress", "Video Compressor", "Shrink videos to fit email, Teams or the website.",
     "compress", "smaller size email teams shrink reduce"),
    ("convert", "Batch Converter", "iPhone HEIC to JPG, MOV to MP4, WAV to MP3, resize photos.",
     "convert", "heic jpg png webp mov mp4 mp3 resize photos format"),
    ("slideshow", "Slideshow Maker", "Turn photos and music into a polished MP4.",
     "photos", "photos music farewell presentation ken burns"),
    ("joinsplit", "Join & Split", "Stitch clips together, or cut a long recording into parts.",
     "join", "merge combine concat cut parts chop"),
    ("cleanup", "Audio Cleanup", "Less noise and hum, clearer speech, no dead air.",
     "wave", "noise hum speech silence voice podcast"),
    ("record", "Screen Recorder", "Record your screen, a window or the webcam.",
     "record", "screen capture webcam camera tutorial"),
    ("qr", "QR Code Maker", "Links, Wi-Fi, email and contact cards, with your logo and a caption.",
     "qr", "qr code barcode wifi link poster scan"),
    ("bgremove", "Background Remover", "Cut people out of portraits and add a new background.",
     "person", "portrait background remove cut out staff photo id card transparent png"),
]

WIDE = "editor"                 # shown as one wide tile across the top of the home page


class Tile(QFrame):
    clicked = Signal(str)

    STYLE = ("QFrame#tile { background: %s; border: 1px solid transparent; border-radius: 16px; }"
             "QFrame#tile:hover { border-color: %s; background: %s; }" % (SURFACE, BORDER_STRONG, SURFACE_HOVER))

    def __init__(self, key: str, title: str, blurb: str, icon: str, wide: bool = False) -> None:
        super().__init__()
        self.key = key
        self.setObjectName("tile")
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumHeight(148)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setStyleSheet(self.STYLE)
        badge = QLabel()
        badge.setAlignment(Qt.AlignCenter)
        self.status = QLabel()
        self.status.setStyleSheet(f"color: {ACCENT}; font-size: 9pt; font-weight: 600; background: transparent;")
        t = QLabel(title)
        b = QLabel(blurb)
        self.blurb = b
        b.setWordWrap(True)
        b.setProperty("muted", True)
        if wide:
            # the Video Editor: one wide tile across the top, icon and text side by side
            badge.setFixedSize(56, 56)
            badge.setStyleSheet(f"background: {SURFACE_2}; border-radius: 12px;")
            badge.setPixmap(icons.pixmap(icon, ICON, 28))
            t.setStyleSheet("font-size: 14pt; font-weight: 600; background: transparent;")
            b.setStyleSheet("font-size: 10pt; background: transparent;")
            chips = QLabel("Trim · Titles · Music · Colour · Transitions · Export")
            chips.setProperty("faint", True)
            chips.setStyleSheet("font-size: 9pt; background: transparent;")
            lay = QHBoxLayout(self)
            lay.setContentsMargins(24, 20, 24, 20)
            lay.setSpacing(16)
            lay.addWidget(badge, 0, Qt.AlignVCenter)
            txt = QVBoxLayout()
            txt.setSpacing(4)
            txt.addStretch(1)
            for w in (t, b, chips):
                txt.addWidget(w)
            txt.addStretch(1)
            lay.addLayout(txt, 1)
            lay.addWidget(self.status, 0, Qt.AlignTop)
        else:
            badge.setFixedSize(44, 44)
            badge.setStyleSheet(f"background: {SURFACE_2}; border-radius: 12px;")
            badge.setPixmap(icons.pixmap(icon, ICON, 22))
            t.setStyleSheet("font-size: 11.5pt; font-weight: 600;")
            b.setStyleSheet("font-size: 9.5pt;")
            lay = QVBoxLayout(self)
            lay.setContentsMargins(20, 20, 20, 16)
            lay.setSpacing(8)
            top = QHBoxLayout()
            top.addWidget(badge)
            top.addStretch(1)
            top.addWidget(self.status, 0, Qt.AlignTop)
            lay.addLayout(top)
            lay.addSpacing(4)
            lay.addWidget(t)
            lay.addWidget(b)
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
        self.setStyleSheet(base + ("/*best*/ QFrame#tile { border-color: %s; }" % ACCENT if on else ""))

    def set_status(self, text: str) -> None:
        self.status.setText(text)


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
        lay.setSpacing(16)

        self.search = QLineEdit()
        self.search.setObjectName("urlBox")
        self.search.setPlaceholderText("Find a tool: shrink a video, heic, record…   Ctrl+K")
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
        self.grid.setSpacing(16)
        for key, title, blurb, icon, _kw in TOOLS:
            t = Tile(key, title, blurb, icon, wide=key == WIDE)
            t.clicked.connect(self.open_tool.emit)
            self.tiles[key] = t
        lay.addWidget(self.grid_host)
        self.no_match = QLabel("No tool matches that. Try a word like smaller, photo, music or record.")
        self.no_match.setProperty("muted", True)
        self.no_match.setWordWrap(True)
        self.no_match.hide()
        lay.addWidget(self.no_match)
        self._cols = 0

        self.recent_title = QLabel("Recent files")
        self.recent_title.setObjectName("h2")
        lay.addSpacing(8)
        lay.addWidget(self.recent_title)
        self.recent_host = QWidget()
        self.recent = QGridLayout(self.recent_host)
        self.recent.setContentsMargins(0, 0, 0, 0)
        self.recent.setSpacing(12)
        lay.addWidget(self.recent_host)
        lay.addStretch(1)
        self._layout_tiles()
        self.reload_recent()
        # shown while files are dragged over the home page
        self.drop_hint = QLabel("Drop to choose a tool", self)
        self.drop_hint.setAlignment(Qt.AlignCenter)
        self.drop_hint.setStyleSheet(f"background: rgba(16,18,22,0.88); border: 2px dashed {ACCENT}; "
                                     f"border-radius: 16px; color: {TEXT}; font-size: 15pt; font-weight: 600;")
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
