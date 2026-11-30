"""Playlist Downloader: paste a Spotify / Apple Music / Deezer / YouTube Music playlist, album or song link,
tick the songs you want, and they're downloaded as WAV (or MP3) by the Media Downloader."""
from __future__ import annotations

from PySide6.QtCore import QSize, Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QGuiApplication
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QHBoxLayout, QHeaderView, QInputDialog, QLabel,
                               QLineEdit, QMenu, QPushButton, QStackedWidget, QTableWidget, QTableWidgetItem,
                               QVBoxLayout, QWidget)

from ... import engine, musiclinks
from ...settings import settings
from ...workers import make_pool, submit
from .. import icons
from ..helpmode import set_help
from ..theme import DANGER, FAINT, MUTED, SUCCESS, TRIM_YELLOW
from ..widgets import Segmented

STATUS = {   # status: (text, colour)
    "searching": ("Finding…", MUTED),
    "found": ("✓ Found", SUCCESS),
    "direct": ("✓ Ready", SUCCESS),
    "check": ("Check this one", TRIM_YELLOW),
    "weak": ("Probably wrong", TRIM_YELLOW),
    "missing": ("Not found", DANGER),
    "error": ("Couldn't search", DANGER),
}
COL_CHECK, COL_SONG, COL_ARTIST, COL_LEN, COL_MATCH = range(5)


class PlaylistTool(QWidget):
    key = "playlist"
    title = "Playlist Downloader"

    def __init__(self, main) -> None:
        super().__init__()
        self.main = main
        self.pool = make_pool(3)                 # three YouTube searches at a time
        self.tracks: list[dict] = []
        self.list_name = ""
        self.service = ""
        self._jobs: list = []
        self._read_job = None
        self._filling = False

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(14)

        row = QHBoxLayout()
        row.setSpacing(10)
        self.url_box = QLineEdit()
        self.url_box.setObjectName("urlBox")
        self.url_box.setPlaceholderText("Paste a Spotify, Apple Music, YouTube Music or Deezer link…")
        self.url_box.setClearButtonEnabled(True)
        self.url_box.returnPressed.connect(self._go_clicked)
        self.url_box.textChanged.connect(self._sync_go)
        set_help(self.url_box, "Playlist link",
                 "A playlist, album or single song from Spotify, Apple Music, YouTube Music, Deezer, YouTube or "
                 "SoundCloud. In the app use Share › Copy link. Spotify and Apple Music playlists must be public.")
        row.addWidget(self.url_box, 1)
        self.go_btn = QPushButton()
        self.go_btn.setObjectName("primary")
        self.go_btn.setMinimumWidth(130)
        self.go_btn.setIconSize(QSize(16, 16))
        self.go_btn.setCursor(Qt.PointingHandCursor)
        self.go_btn.setStyleSheet("QPushButton { min-height: 48px; border-radius: 12px; font-size: 10.5pt; }")
        self.go_btn.clicked.connect(self._go_clicked)
        set_help(self.go_btn, "Get songs", "Reads the song list. When the box is empty this pastes the link "
                                           "you've copied.")
        row.addWidget(self.go_btn)
        lay.addLayout(row)

        self.stack = QStackedWidget()
        self.stack.addWidget(self._build_empty())
        self.stack.addWidget(self._build_loading())
        self.stack.addWidget(self._build_list())
        lay.addWidget(self.stack, 1)

        foot = QHBoxLayout()
        foot.setSpacing(12)
        fl = QLabel("Save as")
        fl.setProperty("muted", True)
        foot.addWidget(fl)
        self.fmt = Segmented([("wav", "WAV"), ("mp3", "MP3"), ("mp4", "MP4 video")],
                             settings.raw().value("pl_format", "wav"))
        self.fmt.changed.connect(lambda k: settings.set("pl_format", k))
        set_help(self.fmt, "Format", "WAV is uncompressed audio for QLab, Resolve and the sound desk. MP3 files "
                                     "are about 10× smaller. MP4 saves the music video where there is one.")
        foot.addWidget(self.fmt)
        self.norm = QCheckBox("Normalise")
        self.norm.setChecked(settings.raw().value("pl_normalize", True, type=bool))
        self.norm.toggled.connect(lambda v: settings.set("pl_normalize", v))
        set_help(self.norm, "Normalise", "Evens out the loudness so every song plays at a similar volume. "
                                         "Recommended for events.")
        foot.addWidget(self.norm)
        self.subfolder = QCheckBox("Own folder")
        self.subfolder.setChecked(settings.raw().value("pl_subfolder", True, type=bool))
        self.subfolder.toggled.connect(lambda v: settings.set("pl_subfolder", v))
        set_help(self.subfolder, "Own folder", "Saves the songs in a new folder named after the playlist, inside "
                                               "your save folder.")
        foot.addWidget(self.subfolder)
        foot.addStretch(1)
        self.progress_lbl = QLabel()
        self.progress_lbl.setProperty("muted", True)
        foot.addWidget(self.progress_lbl)
        self.dl_btn = QPushButton("Download")
        self.dl_btn.setObjectName("primary")
        self.dl_btn.setMinimumWidth(170)
        self.dl_btn.setIcon(icons.icon("download", "#ffffff", 14))
        self.dl_btn.clicked.connect(self.start_all)
        set_help(self.dl_btn, "Download", "Sends the ticked songs to the Media Downloader, which saves them "
                                          "a couple at a time. Shortcut: Ctrl+Enter.")
        foot.addWidget(self.dl_btn)
        self.foot = QWidget()
        self.foot.setLayout(foot)
        lay.addWidget(self.foot)
        self.foot.hide()
        self._sync_go()

    # ------------------------------------------------------------------ building
    def _build_empty(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.addStretch(2)
        ic = QLabel()
        ic.setPixmap(icons.pixmap("music", "#3a404c", 56))
        ic.setAlignment(Qt.AlignCenter)
        v.addWidget(ic)
        v.addSpacing(10)
        t = QLabel("Paste a playlist link")
        t.setObjectName("emptyTitle")
        t.setAlignment(Qt.AlignCenter)
        v.addWidget(t)
        s = QLabel("Spotify, Apple Music, YouTube Music, Deezer, YouTube or SoundCloud: a playlist, an album or one "
                   "song.\nSpotify, Apple Music and Deezer don't allow downloads, so each song is found on "
                   "YouTube Music and saved from there.")
        s.setProperty("muted", True)
        s.setAlignment(Qt.AlignCenter)
        s.setWordWrap(True)
        v.addWidget(s)
        v.addSpacing(18)
        r = QHBoxLayout()
        r.addStretch(1)
        p = QPushButton("Paste link")
        p.setObjectName("primary")
        p.setIcon(icons.icon("paste", "#ffffff", 16))
        p.setMinimumWidth(140)
        p.clicked.connect(lambda: self.paste_text(QGuiApplication.clipboard().text()))
        r.addWidget(p)
        r.addStretch(1)
        v.addLayout(r)
        v.addStretch(3)
        return w

    def _build_loading(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.addStretch(1)
        self.loading_lbl = QLabel("Reading the playlist…")
        self.loading_lbl.setObjectName("emptyTitle")
        self.loading_lbl.setAlignment(Qt.AlignCenter)
        self.loading_lbl.setWordWrap(True)
        v.addWidget(self.loading_lbl)
        self.loading_sub = QLabel()
        self.loading_sub.setProperty("muted", True)
        self.loading_sub.setAlignment(Qt.AlignCenter)
        self.loading_sub.setWordWrap(True)
        v.addWidget(self.loading_sub)
        r = QHBoxLayout()
        r.addStretch(1)
        self.back_btn = QPushButton("Try another link")
        self.back_btn.clicked.connect(self.reset)
        r.addWidget(self.back_btn)
        r.addStretch(1)
        v.addSpacing(12)
        v.addLayout(r)
        v.addStretch(2)
        return w

    def _build_list(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(8)
        head = QHBoxLayout()
        self.name_lbl = QLabel()
        self.name_lbl.setStyleSheet("font-size: 14pt; font-weight: 600;")
        head.addWidget(self.name_lbl, 1)
        self.all_box = QCheckBox("All songs")
        self.all_box.setTristate(False)
        self.all_box.clicked.connect(self._toggle_all)
        head.addWidget(self.all_box)
        v.addLayout(head)
        self.sub_lbl = QLabel()
        self.sub_lbl.setProperty("muted", True)
        self.sub_lbl.setWordWrap(True)
        v.addWidget(self.sub_lbl)

        t = self.table = QTableWidget(0, 5)
        t.setHorizontalHeaderLabels(["", "Song", "Artist", "Length", "YouTube match"])
        t.verticalHeader().hide()
        t.setShowGrid(False)
        t.setSelectionBehavior(QAbstractItemView.SelectRows)
        t.setEditTriggers(QAbstractItemView.NoEditTriggers)
        t.setWordWrap(False)
        t.verticalHeader().setDefaultSectionSize(36)
        h = t.horizontalHeader()
        h.setSectionResizeMode(COL_CHECK, QHeaderView.ResizeToContents)
        h.setSectionResizeMode(COL_SONG, QHeaderView.Stretch)
        h.setSectionResizeMode(COL_ARTIST, QHeaderView.Stretch)
        h.setSectionResizeMode(COL_LEN, QHeaderView.ResizeToContents)
        h.setSectionResizeMode(COL_MATCH, QHeaderView.ResizeToContents)
        t.setContextMenuPolicy(Qt.CustomContextMenu)
        t.customContextMenuRequested.connect(self._menu)
        t.cellDoubleClicked.connect(lambda r, c: self._listen(r))
        t.itemChanged.connect(self._item_changed)
        set_help(t, "Songs", "Untick songs you don't want. Yellow ones might be a different version (live, a "
                             "cover…): double-click to hear the match, or right-click to use a different link.")
        v.addWidget(t, 1)
        return w

    # ------------------------------------------------------------------ input
    def _sync_go(self) -> None:
        empty = not self.url_box.text().strip()
        self.go_btn.setText("Paste" if empty else "Get songs")
        self.go_btn.setIcon(icons.icon("paste" if empty else "music", "#ffffff", 16))

    def _go_clicked(self) -> None:
        text = self.url_box.text().strip() or QGuiApplication.clipboard().text()
        self.paste_text(text)

    def paste_text(self, text: str) -> bool:
        urls = engine.extract_urls(text or "")
        if not urls:
            self.main.toast.show_message("That isn't a link. In Spotify or Apple Music use Share › Copy link.")
            return False
        self.load(urls[0])
        return True

    def load(self, url: str) -> None:
        self.reset(keep_text=True)
        self.url_box.setText(url)
        svc = musiclinks.service_of(url) or musiclinks.unsupported_service(url) or "the link"
        self.loading_lbl.setText(f"Reading the song list from {svc}…")
        self.loading_sub.setText("")
        self.back_btn.hide()
        self.stack.setCurrentIndex(1)

        def err(msg):
            self._read_job = None
            self.loading_lbl.setText("Couldn't read that playlist")
            self.loading_sub.setText(msg)
            self.back_btn.show()

        self._read_job = submit(self.main.info_pool, lambda tok: musiclinks.read_list(url, tok),
                                on_done=self._got_list, on_error=err, parent=self)

    def reset(self, keep_text: bool = False) -> None:
        for j in self._jobs:
            j.cancel()
        self._jobs.clear()
        if self._read_job:
            self._read_job.cancel()
            self._read_job = None
        self.tracks = []
        self.table.setRowCount(0)
        self.foot.hide()
        self.stack.setCurrentIndex(0)
        if not keep_text:
            self.url_box.clear()
            self.url_box.setFocus()

    # ------------------------------------------------------------------ list
    def _got_list(self, res: dict) -> None:
        self._read_job = None
        self.tracks = res["tracks"]
        self.list_name = res["name"]
        self.service = res.get("service") or ""
        for t in self.tracks:
            t["checked"] = True
        n = len(self.tracks)
        self.name_lbl.setText(self.list_name)
        searching = any(t["status"] == "searching" for t in self.tracks)
        self.sub_lbl.setText(
            f"{n} song{'s' if n != 1 else ''} from {self.service}." +
            ("  Finding each one on YouTube Music. Yellow ones are worth a listen before you download." if searching
             else ""))
        self._filling = True
        self.table.setRowCount(n)
        for r, t in enumerate(self.tracks):
            chk = QTableWidgetItem(str(r + 1))
            chk.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            chk.setCheckState(Qt.Checked)
            chk.setForeground(QColor(FAINT))
            self.table.setItem(r, COL_CHECK, chk)
            self.table.setItem(r, COL_SONG, QTableWidgetItem(t["title"]))
            self.table.setItem(r, COL_ARTIST, QTableWidgetItem(t["artist"]))
            ln = QTableWidgetItem(engine.fmt_time(t["duration"], ms=False) if t["duration"] else "")
            ln.setForeground(QColor(MUTED))
            self.table.setItem(r, COL_LEN, ln)
            self.table.setItem(r, COL_MATCH, QTableWidgetItem())
            self._show_status(r)
        self._filling = False
        self.all_box.setChecked(True)
        self.stack.setCurrentIndex(2)
        self.foot.show()
        for r, t in enumerate(self.tracks):
            if t["status"] == "searching":
                self._search(r)
        self._refresh()

    def _search(self, r: int) -> None:
        t = self.tracks[r]
        t["status"] = "searching"
        self._show_status(r)
        wanted = {"title": t["title"], "artist": t["artist"], "duration": t["duration"]}
        tracks = self.tracks

        def done(m):
            if self.tracks is not tracks:        # a different playlist has been loaded since
                return
            t.update(url=m.get("url"), match_title=m.get("title"), thumbnail=m.get("thumbnail"),
                     match_duration=m.get("duration"), status=m["status"])
            self._show_status(r)
            self._refresh()

        def err(msg):
            if self.tracks is not tracks:
                return
            t["status"] = "error"
            t["match_title"] = msg
            self._show_status(r)
            self._refresh()

        self._jobs.append(submit(self.pool, lambda tok: musiclinks.find_on_youtube(wanted, tok),
                                 on_done=done, on_error=err, parent=self))

    def _show_status(self, r: int) -> None:
        t = self.tracks[r]
        it = self.table.item(r, COL_MATCH)
        if it is None:
            return
        text, colour = STATUS.get(t["status"], (t["status"], MUTED))
        self._filling, was = True, self._filling
        it.setText(text)
        it.setForeground(QColor(colour))
        tip = t.get("match_title") or ""
        if t.get("match_duration") and t.get("duration"):
            tip += f"  ({engine.fmt_time(t['match_duration'], ms=False)})"
        it.setToolTip((tip + "\nDouble-click to listen. Right-click to use a different link.") if t.get("url")
                      else "Right-click to search again or paste a link.")
        self._filling = was

    def _item_changed(self, it: QTableWidgetItem) -> None:
        if self._filling or it.column() != COL_CHECK:
            return
        self.tracks[it.row()]["checked"] = it.checkState() == Qt.Checked
        self._refresh()

    def _toggle_all(self) -> None:
        on = self.all_box.isChecked()
        self._filling = True
        for r, t in enumerate(self.tracks):
            t["checked"] = on
            self.table.item(r, COL_CHECK).setCheckState(Qt.Checked if on else Qt.Unchecked)
        self._filling = False
        self._refresh()

    def _refresh(self) -> None:
        chosen = [t for t in self.tracks if t.get("checked")]
        waiting = sum(1 for t in chosen if t["status"] == "searching")
        ready = [t for t in chosen if t.get("url")]
        unsure = sum(1 for t in ready if t["status"] in ("check", "weak"))
        missing = len(chosen) - len(ready) - waiting
        bits = []
        if waiting:
            done = len(self.tracks) - sum(1 for t in self.tracks if t["status"] == "searching")
            bits.append(f"Finding songs {done}/{len(self.tracks)}…")
        if unsure:
            bits.append(f"{unsure} to check")
        if missing:
            bits.append(f"{missing} not found")
        self.progress_lbl.setText("  ·  ".join(bits))
        self.dl_btn.setEnabled(bool(ready) and not waiting)
        n = len(ready)
        self.dl_btn.setText(f"Download {n} song{'s' if n != 1 else ''}" if n else "Download")
        self.all_box.blockSignals(True)
        self.all_box.setChecked(len(chosen) == len(self.tracks))
        self.all_box.blockSignals(False)

    # ------------------------------------------------------------------ row actions
    def _listen(self, r: int) -> None:
        if 0 <= r < len(self.tracks) and self.tracks[r].get("url"):
            QDesktopServices.openUrl(QUrl(self.tracks[r]["url"]))

    def _menu(self, pos) -> None:
        r = self.table.rowAt(pos.y())
        if r < 0:
            return
        t = self.tracks[r]
        m = QMenu(self)
        a = m.addAction(icons.icon("play", MUTED, 14), "Listen to the match in your browser")
        a.setEnabled(bool(t.get("url")))
        a.triggered.connect(lambda: self._listen(r))
        m.addAction(icons.icon("link", MUTED, 14), "Use a different link…").triggered.connect(lambda: self._replace(r))
        if t["status"] != "direct":
            m.addAction(icons.icon("retry", MUTED, 14), "Search again").triggered.connect(lambda: self._search(r))
        m.addAction(icons.icon("search", MUTED, 14), "Search YouTube in your browser").triggered.connect(
            lambda: QDesktopServices.openUrl(QUrl("https://music.youtube.com/search?q=" +
                                                  QUrl.toPercentEncoding(f"{t['artist']} {t['title']}").data()
                                                  .decode())))
        m.exec(self.table.viewport().mapToGlobal(pos))

    def _replace(self, r: int) -> None:
        t = self.tracks[r]
        clip = engine.extract_urls(QGuiApplication.clipboard().text() or "")
        url, ok = QInputDialog.getText(self, "Use a different link",
                                       f"Paste a YouTube link for “{t['title']}”:", text=clip[0] if clip else "")
        url = (engine.extract_urls(url) or [""])[0]
        if not ok or not url:
            return
        t["status"] = "searching"
        self._show_status(r)
        self._refresh()
        tracks = self.tracks

        def done(m):
            if self.tracks is tracks:
                t.update(url=m["url"], match_title=m.get("title"), thumbnail=m.get("thumbnail"),
                         match_duration=m.get("duration"), status="found")
                self._show_status(r)
                self._refresh()

        def err(msg):
            if self.tracks is tracks:
                t["status"] = "error"
                t["match_title"] = msg
                self._show_status(r)
                self._refresh()

        self._jobs.append(submit(self.pool, lambda tok: musiclinks.lookup_link(url, tok),
                                 on_done=done, on_error=err, parent=self))

    # ------------------------------------------------------------------ download
    def start_all(self) -> None:
        if not self.dl_btn.isEnabled():
            return
        chosen = [t for t in self.tracks if t.get("checked") and t.get("url")]
        if not chosen:
            return
        songs = []
        for t in chosen:
            name = t["title"] if t["status"] == "direct" or not t["artist"] else f"{t['artist']} - {t['title']}"
            songs.append({"url": t["url"], "title": name, "duration": t.get("match_duration") or t["duration"],
                          "thumbnail": t.get("thumbnail")})
        skipped = sum(1 for t in self.tracks if t.get("checked") and not t.get("url"))
        self.main.add_songs(songs, self.fmt.value() or "wav", self.norm.isChecked(), self.list_name,
                            self.subfolder.isChecked(), skipped)
