"""Settings and first-run tool setup dialogs."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QEvent, QSize, Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QAbstractSlider, QAbstractSpinBox, QApplication, QComboBox, QDialog, QFileDialog,
                               QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox,
                               QProgressBar, QPushButton, QScrollArea, QStackedWidget, QToolButton, QVBoxLayout,
                               QWidget)

from .. import APP_NAME, __version__, tools, updater
from ..engine import human_size
from ..paths import IS_WIN, cache_size_bytes, clear_cache
from ..settings import settings
from ..workers import make_pool, submit
from . import icons
from .theme import ACCENT, BG, BORDER, ICON, SURFACE, SURFACE_2, TEXT
from .widgets import Chips, Segmented, Switch


class SettingsDialog(QDialog):
    """Settings: a searchable list of pages on the left, cards of settings on the right.
    Every change is saved straight away. Scrolling only moves the page, it never changes a setting."""

    PAGES = [("general", "General", "settings"), ("downloads", "Downloads", "download"),
             ("quality", "Video & audio quality", "film"), ("network", "Logins & network", "link"),
             ("tools", "Tools & storage", "folder"), ("updates", "Updates", "retry"),
             ("about", "About & help", "help")]

    QSS = f"""
    QDialog#settings {{ background: {BG}; }}
    QFrame#setHead {{ border-bottom: 1px solid {BORDER}; }}
    QFrame#setSide {{ border-right: 1px solid {BORDER}; }}
    QListWidget#setNav {{ background: transparent; border: none; outline: none; }}
    QListWidget#setNav::item {{ padding: 0 8px; border-radius: 8px; color: {ICON}; }}
    QListWidget#setNav::item:hover {{ background: {SURFACE}; }}
    QListWidget#setNav::item:selected {{ background: rgba(76,141,255,0.16); color: {TEXT}; }}
    QFrame#setCard {{ background: {SURFACE}; border: 1px solid {BORDER}; border-radius: 12px; }}
    QLabel#cardTitle {{ font-size: 11pt; font-weight: 600; }}
    QLabel#pageTitle {{ font-size: 17pt; font-weight: 600; }}
    QPushButton#chip {{ background: {SURFACE_2}; border: 1px solid {BORDER}; border-radius: 6px; min-height: 30px;
                        padding: 0 12px; color: {TEXT}; }}
    QPushButton#chip:hover {{ border-color: #3a404b; }}
    QPushButton#chip:checked {{ background: rgba(76,141,255,0.14); border-color: {ACCENT}; }}
    QToolButton#closeX {{ background: transparent; border: 1px solid {BORDER}; border-radius: 18px;
                          min-width: 36px; min-height: 36px; padding: 0; }}
    QToolButton#closeX:hover {{ background: {SURFACE_2}; }}
    """

    def __init__(self, parent=None, page: str = "") -> None:
        super().__init__(parent)
        self.setObjectName("settings")
        self.setWindowTitle("Settings")
        self.setStyleSheet(self.QSS)
        self.resize(1000, 720)
        self.setMinimumSize(780, 520)
        self.pool = make_pool(2)
        self.hub = parent
        self._cards: list[tuple[str, QFrame, str]] = []        # (page key, card, search text)
        self._pages: dict[str, QVBoxLayout] = {}
        self._st = ("idle", None)
        self._checked_once = False

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # ---- title bar
        head = QFrame()
        head.setObjectName("setHead")
        hl = QHBoxLayout(head)
        hl.setContentsMargins(20, 12, 16, 12)
        ttl = QLabel("Settings")
        ttl.setStyleSheet("font-size: 12pt; font-weight: 600;")
        hl.addWidget(ttl)
        hl.addStretch(1)
        x = QToolButton()
        x.setObjectName("closeX")
        x.setIcon(icons.icon("close", ICON, 16))
        x.setToolTip("Close (Esc)")
        x.setCursor(Qt.PointingHandCursor)
        x.clicked.connect(self.accept)
        hl.addWidget(x)
        outer.addWidget(head)

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        outer.addLayout(body, 1)

        # ---- left: search + pages
        side = QFrame()
        side.setObjectName("setSide")
        side.setFixedWidth(272)
        sl = QVBoxLayout(side)
        sl.setContentsMargins(12, 12, 12, 12)
        sl.setSpacing(8)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search settings…")
        self.search.setClearButtonEnabled(True)
        self.search.setMinimumHeight(44)
        self.search.textChanged.connect(self._filter)
        sl.addWidget(self.search)
        self.nav = QListWidget()
        self.nav.setObjectName("setNav")
        self.nav.setIconSize(QSize(18, 18))
        self.nav.setSpacing(1)
        self.nav.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        for key, name, icon in self.PAGES:
            it = QListWidgetItem(icons.icon(icon, ICON, 18), "  " + name)
            it.setData(Qt.UserRole, key)
            it.setSizeHint(QSize(0, 46))
            self.nav.addItem(it)
        self.nav.currentRowChanged.connect(self._on_nav)
        sl.addWidget(self.nav, 1)
        body.addWidget(side)

        # ---- right: each page is its own scrolling column of cards
        self.stack = QStackedWidget()
        body.addWidget(self.stack, 1)
        self._page_widgets: dict[str, QScrollArea] = {}
        for key, name, _icon in self.PAGES:
            sc = QScrollArea()
            sc.setWidgetResizable(True)
            w = QWidget()
            sc.setWidget(w)
            lay = QVBoxLayout(w)
            lay.setContentsMargins(40, 32, 40, 40)
            lay.setSpacing(16)
            h = QLabel(name)
            h.setObjectName("pageTitle")
            lay.addWidget(h)
            lay.addSpacing(4)
            self._pages[key] = lay
            self._page_widgets[key] = sc
            self.stack.addWidget(sc)
        self.no_match = QLabel("No settings match that search")
        self.no_match.setProperty("muted", True)
        self.no_match.setAlignment(Qt.AlignCenter)
        self.stack.addWidget(self.no_match)

        self._build_general()
        self._build_downloads()
        self._build_quality()
        self._build_network()
        self._build_tools()
        self._build_updates()
        self._build_about()
        for lay in self._pages.values():
            lay.addStretch(1)

        # scrolling only ever moves the page: wheel events never change a setting
        for w in self.findChildren(QWidget):
            if isinstance(w, (QComboBox, QAbstractSlider, QAbstractSpinBox)):
                w.setFocusPolicy(Qt.StrongFocus)
                w.installEventFilter(self)

        keys = [k for k, _n, _i in self.PAGES]
        self.nav.setCurrentRow(keys.index(page) if page in keys else 0)
        self._refresh_cache()
        self._load_versions()
        self._poll = QTimer(self)
        self._poll.setInterval(300)
        self._poll.timeout.connect(self._update_state)
        self._update_state()
        self._poll.start()

    def eventFilter(self, obj, e) -> bool:
        if e.type() == QEvent.Wheel:
            page = self.stack.currentWidget()
            if isinstance(page, QScrollArea):
                QApplication.sendEvent(page.verticalScrollBar(), e)
            return True
        return super().eventFilter(obj, e)

    # ------------------------------------------------------------------ building blocks
    def _card(self, page: str, title: str, desc: str = "", keys: str = "", right: QWidget | None = None) -> QVBoxLayout:
        """A card with a title and description. `right` (e.g. a switch) sits beside the title; anything added
        to the returned layout goes below it."""
        card = QFrame()
        card.setObjectName("setCard")
        v = QVBoxLayout(card)
        v.setContentsMargins(28, 24, 28, 24)
        v.setSpacing(16)
        top = QHBoxLayout()
        top.setSpacing(16)
        txt = QVBoxLayout()
        txt.setSpacing(4)
        if title:
            t = QLabel(title)
            t.setObjectName("cardTitle")
            t.setWordWrap(True)
            txt.addWidget(t)
        if desc:
            d = QLabel(desc)
            d.setWordWrap(True)
            d.setProperty("muted", True)
            txt.addWidget(d)
        top.addLayout(txt, 1)
        if right is not None:
            top.addWidget(right, 0, Qt.AlignVCenter)
        v.addLayout(top)
        self._pages[page].addWidget(card)
        self._cards.append((page, card, f"{title} {desc} {keys}".lower()))
        return v

    @staticmethod
    def _line(text: str, widget: QWidget, muted: bool = False) -> QHBoxLayout:
        """A labelled control inside a card: the label on the left, the control on the right."""
        h = QHBoxLayout()
        h.setSpacing(16)
        lbl = QLabel(text)
        if muted:
            lbl.setProperty("muted", True)
        h.addWidget(lbl, 1)
        h.addWidget(widget, 0, Qt.AlignVCenter)
        return h

    @staticmethod
    def _note(text: str) -> QLabel:
        n = QLabel(text)
        n.setWordWrap(True)
        n.setProperty("faint", True)
        return n

    def _chips(self, key: str, options, cast=None) -> Chips:
        cur = settings.get(key)
        c = Chips(options, cur)
        c.changed.connect(lambda v: settings.set(key, cast(v) if cast else v))
        return c

    def _switch(self, key: str) -> Switch:
        s = Switch(settings.get(key))
        s.toggled.connect(lambda on: settings.set(key, bool(on)))
        return s

    # ------------------------------------------------------------------ pages
    def _build_general(self) -> None:
        v = self._card("general", "Where files are saved", "Finished files go here, or Toolkit asks each time.",
                       "save folder location output ask browse directory")
        self.save_mode = Segmented([("fixed", "Save to this folder"), ("ask", "Ask each time")],
                                   settings.get("save_mode") or "fixed")
        v.addWidget(self.save_mode)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.folder = QLineEdit(settings.get("output_dir"))
        self.folder.editingFinished.connect(lambda: settings.set("output_dir", self.folder.text().strip()))
        browse = QPushButton("Browse…")
        browse.clicked.connect(self._browse)
        row.addWidget(self.folder, 1)
        row.addWidget(browse)
        v.addLayout(row)
        self.save_mode.changed.connect(self._save_mode)
        self._save_mode(self.save_mode.value(), store=False)
        self._folder_row = (self.folder, browse)
        v.addLayout(self._line("Open the folder when a download finishes", self._switch("open_folder_when_done")))

        v = self._card("general", "Interface size", f"Makes the whole app smaller or larger. Applies the next "
                       f"time {APP_NAME} opens.", "zoom scale text size bigger smaller font")
        v.addWidget(self._chips("ui_scale", [("0.8", "80%"), ("0.9", "90% (default)"), ("1.0", "100%"),
                                             ("1.1", "110%"), ("1.25", "125%")], str))

    def _build_downloads(self) -> None:
        v = self._card("downloads", "Default format", "What a pasted link is saved as.",
                       "mp4 mp3 wav video audio type")
        v.addWidget(self._chips("default_format", [("mp4", "MP4 video"), ("mp3", "MP3 audio"), ("wav", "WAV audio")]))
        self._card("downloads", "Start downloading straight away", "As soon as a link is added.",
                   "auto start automatic", right=self._switch("auto_start"))
        v = self._card("downloads", "Downloads at once", "More at once can be slower on school networks.",
                       "concurrency parallel simultaneous")
        v.addWidget(self._chips("concurrency", [(1, "1"), (2, "2 (recommended)"), (3, "3"), (4, "4")], int))
        v = self._card("downloads", "Even out the volume", "So every file plays at a similar loudness.",
                       "normalise normalize loudness lufs level", right=self._switch("normalize"))
        v.addWidget(QLabel("Target loudness"))
        v.addWidget(self._chips("loudness_target", [(-14, "−14 LUFS (loud)"), (-16, "−16 LUFS (recommended)"),
                                                    (-20, "−20 LUFS (quieter)"), (-23, "−23 LUFS (broadcast)")], int))

    def _build_quality(self) -> None:
        v = self._card("quality", "Video quality", "H.264 quality when converting or trimming. Higher quality "
                       "makes bigger files.", "crf h264 size bitrate quality")
        crf = settings.get("video_crf")
        opts = [(26, "Smaller files"), (23, "Balanced"), (20, "High (default)"), (18, "Best")]
        c = Chips(opts, min((o[0] for o in opts), key=lambda k: abs(k - crf)))
        c.changed.connect(lambda val: settings.set("video_crf", int(val)))
        v.addWidget(c)
        v = self._card("quality", "Encoding speed", "Faster uses more space for the same quality.",
                       "preset fast slow")
        v.addWidget(self._chips("video_preset", [("ultrafast", "Fastest"), ("veryfast", "Fast (recommended)"),
                                                 ("medium", "Balanced"), ("slow", "Slow, smallest files")]))
        from ..engine import HW_NAMES
        hw = settings.get("hw_encoder")
        sw = self._switch("hw_encode")
        sw.setEnabled(bool(hw))
        self._card("quality", "Use the graphics card", f"Much faster video conversion. Found: "
                   f"{HW_NAMES.get(hw, hw)}." if hw else "Not available on this PC.",
                   "gpu hardware intel nvidia amd quick sync nvenc encoder", right=sw)
        v = self._card("quality", "MP3 bitrate", "", "audio quality kbps mp3")
        v.addWidget(self._chips("mp3_bitrate", [("128k", "128 kbps"), ("192k", "192 kbps"), ("256k", "256 kbps"),
                                                ("320k", "320 kbps")]))
        v = self._card("quality", "WAV sample rate", "", "audio khz rate wav")
        v.addWidget(self._chips("wav_rate", [(44100, "44.1 kHz (CD)"), (48000, "48 kHz (video, AV desks)")], int))

    def _build_network(self) -> None:
        v = self._card("network", "Use logins from", "Instagram, Facebook and age-restricted videos need a login. "
                       "Log in to the site in Firefox once, then pick it here. If reading logins fails, Toolkit "
                       "tries again without them.", "cookies browser instagram facebook age restricted account sign in")
        self.cookies = self._chips("cookies_browser", [("none", "Don't use (best for YouTube)"),
                                                       ("firefox", "Firefox (recommended)"), ("edge", "Microsoft Edge"),
                                                       ("chrome", "Google Chrome"), ("brave", "Brave"),
                                                       ("file", "cookies.txt file")])
        v.addWidget(self.cookies)
        v.addWidget(self._note("Close Edge before downloading. Chrome often blocks reading its logins."))
        row = QHBoxLayout()
        row.setSpacing(8)
        self.cookie_file = QLineEdit(settings.get("cookies_file"))
        self.cookie_file.setPlaceholderText("Path to cookies.txt (only used with “cookies.txt file”)")
        self.cookie_file.editingFinished.connect(lambda: settings.set("cookies_file", self.cookie_file.text().strip()))
        cfb = QPushButton("Browse…")
        cfb.clicked.connect(self._browse_cookies)
        row.addWidget(self.cookie_file, 1)
        row.addWidget(cfb)
        v.addLayout(row)
        self._card("network", "Use Windows certificates", "Fixes connection errors behind school or work web "
                   "filters.", "ssl certificate proxy filter firewall https error", right=self._switch("windows_certs"))

    def _build_tools(self) -> None:
        self.upd = QPushButton("Update")
        self.upd.clicked.connect(self._update)
        v = self._card("tools", "Download engine", "yt-dlp, ffmpeg and deno. Sites change often, so if downloads "
                       "start failing, update first.", "yt-dlp ffmpeg deno engine version update fix broken",
                       right=self.upd)
        self.ver = QLabel("Checking versions…")
        self.ver.setProperty("faint", True)
        self.ver.setTextInteractionFlags(Qt.TextSelectableByMouse)
        v.addWidget(self.ver)
        rep = QPushButton("Repair…")
        rep.clicked.connect(self._repair)
        rep.setEnabled(IS_WIN)
        self._card("tools", "Install or repair the tools", "Downloads them again from scratch.",
                   "reinstall fix missing", right=rep)
        cc = QPushButton("Clear")
        cc.clicked.connect(self._clear_cache)
        v = self._card("tools", "Cached downloads", "Kept so you can trim a download again without "
                       "downloading it again.", "cache space disk storage clear delete temp", right=cc)
        self.cache_lbl = QLabel()
        self.cache_lbl.setProperty("faint", True)
        v.addWidget(self.cache_lbl)

    def _build_updates(self) -> None:
        self.upd_btn = QPushButton("Check for updates")
        self.upd_btn.setObjectName("primary")
        self.upd_btn.setMinimumWidth(180)
        self.upd_btn.clicked.connect(self._update_clicked)
        v = self._card("updates", f"{APP_NAME} {__version__}", "", "update upgrade new version check install restart "
                       "now download latest release", right=self.upd_btn)
        self.upd_lbl = QLabel("")
        self.upd_lbl.setWordWrap(True)
        self.upd_lbl.setProperty("muted", True)
        self.upd_bar = QProgressBar()
        self.upd_bar.setRange(0, 1000)
        self.upd_bar.setTextVisible(False)
        self.upd_bar.hide()
        self.upd_notes = self._note("")
        self.upd_notes.hide()
        for w in (self.upd_lbl, self.upd_bar, self.upd_notes):
            v.addWidget(w)
        self._card("updates", "Update automatically", f"Downloads new versions in the background and installs "
                   f"them when you close {APP_NAME}.", "automatic auto update background check",
                   right=self._switch("auto_update"))

    def _build_about(self) -> None:
        src = updater.repo_url()
        v = self._card("about", APP_NAME, f"Version {__version__}. Free media tools for Windows, under the GNU GPL "
                       "v3 licence.", "about version licence license github")
        row = QHBoxLayout()
        row.setSpacing(8)
        for text, url in (("How to use Toolkit", f"{src}#readme"), ("Release notes", f"{src}/releases"),
                          ("GitHub page", src)):
            b = QPushButton(text)
            b.clicked.connect(lambda _=False, u=url: QDesktopServices.openUrl(QUrl(u)))
            b.setEnabled(bool(src))
            row.addWidget(b)
        row.addStretch(1)
        v.addLayout(row)
        self._card("about", "Help mode", "Press F1 (or the ? button) and hover over anything to see what it does.",
                   "help hover tips f1")

    # ------------------------------------------------------------------ navigation and search
    def _on_nav(self, row: int) -> None:
        if row < 0:
            return
        key = self.nav.item(row).data(Qt.UserRole)
        self.stack.setCurrentWidget(self._page_widgets[key])
        self._page_widgets[key].verticalScrollBar().setValue(0)
        if key == "updates" and not self._checked_once and self._state()[0] == "idle":
            self._checked_once = True
            self._check_updates()

    def _filter(self, text: str) -> None:
        words = text.strip().lower().split()
        hits: dict[str, int] = {}
        for page, card, hay in self._cards:
            ok = all(w in hay for w in words)
            card.setVisible(ok)
            hits[page] = hits.get(page, 0) + ok
        first = None
        for i in range(self.nav.count()):
            key = self.nav.item(i).data(Qt.UserRole)
            show = not words or hits.get(key, 0) > 0
            self.nav.item(i).setHidden(not show)
            if show and first is None:
                first = i
        if first is None:
            self.stack.setCurrentWidget(self.no_match)
            return
        cur = self.nav.currentRow()
        if cur < 0 or self.nav.item(cur).isHidden():
            self.nav.setCurrentRow(first)
        else:
            self._on_nav(cur)

    # ------------------------------------------------------------------ updates
    def _state(self):
        """('ready', pending) | ('downloading', fraction) | ('available', manifest) | ('checking', None) |
        ('current', None) | ('error', message) | ('idle', None)"""
        p = updater.pending()
        if p:
            return "ready", p
        if getattr(self.hub, "_upd_downloading", False):
            return "downloading", getattr(self.hub, "_upd_frac", -1.0)
        if self._st[0] == "available" and getattr(self.hub, "_upd_error", ""):
            return "error", f"The update didn't download: {self.hub._upd_error}"
        return self._st

    def _update_state(self) -> None:
        st, val = self._state()
        bar, btn, lbl = self.upd_bar, self.upd_btn, self.upd_lbl
        bar.setVisible(st == "downloading")
        self.upd_notes.setVisible(st in ("available", "ready") and bool((val or {}).get("notes")))
        if st == "ready":
            lbl.setText(f"Version {val['version']} is downloaded and ready. Restart {APP_NAME} to finish updating.")
            self.upd_notes.setText(val.get("notes", ""))
            btn.setText("Restart and update")
            btn.setEnabled(updater.can_self_update())
        elif st == "downloading":
            if val is not None and val >= 0:
                bar.setRange(0, 1000)
                bar.setValue(int(val * 1000))
                lbl.setText(f"Downloading the update… {int(val * 100)}%")
            else:
                bar.setRange(0, 0)
                lbl.setText("Downloading the update…")
            btn.setText("Downloading…")
            btn.setEnabled(False)
        elif st == "available":
            lbl.setText(f"Version {val['version']} is available.")
            self.upd_notes.setText(val.get("notes", ""))
            btn.setText("Update now" if updater.can_self_update() else "Open download page")
            btn.setEnabled(True)
        elif st == "checking":
            lbl.setText("Checking GitHub for a newer version…")
            btn.setText("Checking…")
            btn.setEnabled(False)
        elif st == "current":
            lbl.setText(f"You're up to date. {__version__} is the newest version.")
            btn.setText("Check for updates")
            btn.setEnabled(True)
        elif st == "error":
            lbl.setText(val or "Couldn't check for updates.")
            btn.setText("Try again")
            btn.setEnabled(True)
        else:
            lbl.setText(f"Updates come from {updater.repo_url().replace('https://', '') or 'GitHub'}.")
            btn.setText("Check for updates")
            btn.setEnabled(True)

    def _update_clicked(self) -> None:
        st, val = self._state()
        if st == "ready":
            self.accept()
            QTimer.singleShot(0, self.hub.restart_to_update)
        elif st == "available":
            if updater.can_self_update() and hasattr(self.hub, "start_update_download"):
                self.hub.start_update_download(val)
            else:
                QDesktopServices.openUrl(QUrl(updater.repo_url() + "/releases/latest"))
        else:
            self._check_updates()

    def _check_updates(self) -> None:
        self._st = ("checking", None)
        self._update_state()

        def done(m):
            self._st = ("available", m) if m else ("current", None)
            self._update_state()

        def err(msg):
            self._st = ("error", msg)
            self._update_state()

        submit(self.pool, lambda tok: updater.check(), on_done=done, on_error=err, parent=self)

    # ------------------------------------------------------------------ other actions
    def _save_mode(self, mode, store: bool = True) -> None:
        if store:
            settings.set("save_mode", mode)
        self.folder.setEnabled(mode == "fixed")

    def _load_versions(self) -> None:
        submit(self.pool, lambda tok: tools.versions(), on_done=self._show_versions,
               on_error=lambda m: self.ver.setText(m), parent=self)

    def _show_versions(self, v: dict) -> None:
        self.ver.setText(f"yt-dlp {v.get('yt-dlp')}   ·   ffmpeg {v.get('ffmpeg')}   ·   "
                         f"deno {v.get('deno', '').split(' (')[0]}")

    def _refresh_cache(self) -> None:
        self.cache_lbl.setText(f"Using {human_size(cache_size_bytes())}")

    def _clear_cache(self) -> None:
        clear_cache()
        self._refresh_cache()

    def _browse(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Choose save folder", self.folder.text())
        if d:
            self.folder.setText(d)
            settings.set("output_dir", d)
            self.save_mode.set_value("fixed")
            self._save_mode("fixed")

    def _browse_cookies(self) -> None:
        f, _ = QFileDialog.getOpenFileName(self, "Choose cookies.txt", "", "Cookies (*.txt);;All files (*)")
        if f:
            self.cookie_file.setText(f)
            settings.set("cookies_file", f)
            self.cookies.set_value("file")
            settings.set("cookies_browser", "file")

    def _update(self) -> None:
        self.upd.setEnabled(False)
        self.upd.setText("Updating…")

        def done(text):
            self.upd.setEnabled(True)
            self.upd.setText("Update")
            QMessageBox.information(self, "Download engine", text or "Done")
            self._load_versions()

        def err(m):
            self.upd.setEnabled(True)
            self.upd.setText("Update")
            QMessageBox.warning(self, "Update failed", m)

        submit(self.pool, lambda tok: tools.update_ytdlp(), on_done=done, on_error=err, parent=self)

    def _repair(self) -> None:
        SetupDialog(self, force=True).exec()
        self._load_versions()

    def done(self, r: int) -> None:
        settings.set("output_dir", self.folder.text().strip())        # in case it was typed and not left
        settings.set("cookies_file", self.cookie_file.text().strip())
        self._poll.stop()
        super().done(r)


class SetupDialog(QDialog):
    """Downloads yt-dlp, ffmpeg and deno into the app folder (Windows)."""

    def __init__(self, parent=None, force: bool = False) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"{APP_NAME} – setup")
        self.setMinimumWidth(520)
        self.pool = make_pool(1)
        self.job = None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 20, 22, 18)
        lay.setSpacing(12)
        h = QLabel("One-time setup")
        h.setObjectName("h1")
        lay.addWidget(h)
        missing = tools.missing_tools()
        txt = (f"{APP_NAME} uses three free helper tools:\n"
               "  • yt-dlp – fetches media from YouTube, Facebook, Instagram and 1000+ sites\n"
               "  • ffmpeg – converts, trims and normalises audio/video\n"
               "  • deno – helps yt-dlp with YouTube\n\n"
               "They'll be downloaded (about 200 MB) into your user profile. This only happens once.")
        if not force and missing:
            txt = f"Missing: {', '.join(missing)}\n\n" + txt
        msg = QLabel(txt)
        msg.setWordWrap(True)
        lay.addWidget(msg)
        self.step = QLabel("")
        self.step.setProperty("muted", True)
        lay.addWidget(self.step)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setTextVisible(False)
        lay.addWidget(self.bar)
        row = QHBoxLayout()
        self.manual = QPushButton("Use files I downloaded…")
        self.manual.setObjectName("ghost")
        self.manual.clicked.connect(self._manual)
        self.manual.setToolTip("If the automatic download is blocked, download the tools in your browser "
                               "and pick them here")
        row.addWidget(self.manual)
        row.addStretch(1)
        self.cancel = QPushButton("Later")
        self.cancel.clicked.connect(self._cancel)
        self.go = QPushButton("Install tools")
        self.go.setObjectName("primary")
        self.go.clicked.connect(self._start)
        row.addWidget(self.cancel)
        row.addWidget(self.go)
        lay.addLayout(row)

    def _start(self) -> None:
        self.go.setEnabled(False)
        self.cancel.setText("Cancel")

        def prog(f, text):
            self.step.setText(text)
            if f < 0:
                self.bar.setRange(0, 0)
            else:
                self.bar.setRange(0, 1000)
                self.bar.setValue(int(f * 1000))

        def done(_):
            self.step.setText("All set")
            self.accept()

        def err(m):
            self.go.setEnabled(True)
            self.go.setText("Try again")
            self.bar.setRange(0, 1000)
            self.bar.setValue(0)
            self.step.setText("")
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Warning)
            box.setWindowTitle("Setup failed")
            box.setTextFormat(Qt.RichText)
            box.setText("Couldn't download the tools automatically.<br><br>"
                        "<b>Easy fix:</b> download these three files in your web browser, then click "
                        "<b>Use files I downloaded…</b> and pick them:<br>"
                        f"• <a href='{tools.YTDLP_DIR_URL}'>yt-dlp_win.zip</a><br>"
                        f"• <a href='{tools.FFMPEG_URL}'>ffmpeg (zip, about 150 MB)</a><br>"
                        f"• <a href='{tools.DENO_URL}'>deno (zip)</a><br><br>"
                        f"<span style='color:#8b93a1'>Details: {m}</span>")
            box.setTextInteractionFlags(Qt.TextBrowserInteraction)
            box.exec()

        self.job = submit(self.pool, lambda p, tok: tools.install_tools(lambda t, f: p(f, t), token=tok),
                          on_progress=prog, on_done=done, on_error=err,
                          on_cancel=lambda: self.reject(), parent=self)

    def _manual(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(self, "Pick the tool files you downloaded",
                                                str(Path.home() / "Downloads"),
                                                "Tool files (*.zip *.exe);;All files (*)")
        if not files:
            return
        try:
            got = tools.install_from_files(files)
        except Exception as e:  # noqa
            QMessageBox.warning(self, "Couldn't install", str(e))
            return
        missing = tools.missing_tools()
        if not missing:
            QMessageBox.information(self, "All set", "The tools are installed.")
            self.accept()
        else:
            self.step.setText(f"Installed: {', '.join(got) or 'nothing recognised'}. Still missing: "
                              f"{', '.join(missing)}")

    def _cancel(self) -> None:
        if self.job:
            self.job.cancel()
        self.reject()
