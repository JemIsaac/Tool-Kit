"""Settings and first-run tool setup dialogs."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSize, Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFileDialog, QFrame, QHBoxLayout, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QMessageBox, QProgressBar, QPushButton, QScrollArea,
                               QSlider, QStackedWidget, QVBoxLayout, QWidget)

from .. import APP_NAME, __version__, tools, updater
from ..engine import human_size
from ..paths import IS_WIN, cache_size_bytes, clear_cache
from ..settings import settings
from ..workers import make_pool, submit
from . import icons
from .theme import ACCENT, BORDER, ICON, MUTED, SURFACE, SURFACE_2, SURFACE_HOVER, TEXT


class SettingsDialog(QDialog):
    """Settings in pages (General, Downloads, Quality, Logins & network, Tools & storage, Updates), with a search
    box that filters every setting by its name, description and keywords."""

    PAGES = [("general", "General", "settings"), ("downloads", "Downloads", "download"),
             ("quality", "Quality", "film"), ("network", "Logins & network", "link"),
             ("tools", "Tools & storage", "folder"), ("updates", "Updates", "retry")]

    def __init__(self, parent=None, page: str = "") -> None:
        super().__init__(parent)
        self.setWindowTitle("Settings")
        self.resize(880, 640)
        self.setMinimumSize(720, 520)
        self.pool = make_pool(2)
        self.hub = parent
        self._rows: list[tuple[str, QWidget, str]] = []        # (page key, row, search text)
        self._sections: list[tuple[str, QWidget, list]] = []  # (page key, section, its rows)
        self._pages: dict[str, QWidget] = {}       # page key -> its body (rows go in here)
        self._scrolls: dict[str, QScrollArea] = {}
        self._checked_once = False
        self._st = ("idle", None)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        main = QHBoxLayout()
        main.setContentsMargins(0, 0, 0, 0)
        main.setSpacing(0)
        outer.addLayout(main, 1)

        # ---- sidebar: search + pages
        side = QFrame()
        side.setObjectName("settingsSide")
        side.setFixedWidth(232)
        side.setStyleSheet(f"QFrame#settingsSide {{ background: {SURFACE}; border-right: 1px solid {BORDER}; }}")
        sl = QVBoxLayout(side)
        sl.setContentsMargins(16, 20, 12, 16)
        sl.setSpacing(12)
        ttl = QLabel("Settings")
        ttl.setObjectName("title")
        sl.addWidget(ttl)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search settings")
        self.search.setClearButtonEnabled(True)
        self.search.addAction(icons.icon("search", MUTED, 16), QLineEdit.LeadingPosition)
        self.search.textChanged.connect(self._filter)
        sl.addWidget(self.search)
        self.nav = QListWidget()
        self.nav.setObjectName("settingsNav")
        self.nav.setStyleSheet(
            "QListWidget#settingsNav { background: transparent; border: none; outline: none; }"
            f"QListWidget#settingsNav::item {{ min-height: 36px; padding: 0 8px; border-radius: 8px; color: {MUTED}; }}"
            f"QListWidget#settingsNav::item:hover {{ background: {SURFACE_HOVER}; color: {TEXT}; }}"
            f"QListWidget#settingsNav::item:selected {{ background: {SURFACE_2}; color: {TEXT}; }}")
        self.nav.setIconSize(QSize(16, 16))
        self.nav.setSpacing(2)
        sl.addWidget(self.nav, 1)
        ver = QLabel(f"{APP_NAME} {__version__}")
        ver.setProperty("faint", True)
        sl.addWidget(ver)
        main.addWidget(side)

        # ---- pages
        right = QVBoxLayout()
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(0)
        self.stack = QStackedWidget()
        right.addWidget(self.stack, 1)
        self.no_match = QLabel("No settings match that search")
        self.no_match.setProperty("muted", True)
        self.no_match.setAlignment(Qt.AlignCenter)
        self.no_match.hide()
        right.addWidget(self.no_match, 1)
        main.addLayout(right, 1)
        for key, name, icon in self.PAGES:
            it = QListWidgetItem(icons.icon(icon, ICON, 16), name)
            it.setData(Qt.UserRole, key)
            it.setSizeHint(QSize(0, 36))
            self.nav.addItem(it)
            self._scrolls[key], self._pages[key] = self._page(name)
            self.stack.addWidget(self._scrolls[key])
        self.nav.currentRowChanged.connect(self._show_page)

        self._build_general()
        self._build_downloads()
        self._build_quality()
        self._build_network()
        self._build_tools()
        self._build_updates()
        for w in self._pages.values():
            w.layout().addStretch(1)

        # ---- footer
        foot = QFrame()
        foot.setObjectName("settingsFoot")
        foot.setStyleSheet(f"QFrame#settingsFoot {{ border-top: 1px solid {BORDER}; }}")
        btns = QHBoxLayout(foot)
        btns.setContentsMargins(24, 12, 24, 12)
        btns.setSpacing(8)
        btns.addStretch(1)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        save = QPushButton("Save")
        save.setObjectName("primary")
        save.setDefault(True)
        save.clicked.connect(self._save)
        btns.addWidget(cancel)
        btns.addWidget(save)
        outer.addWidget(foot)

        keys = [k for k, _n, _i in self.PAGES]
        self.nav.setCurrentRow(keys.index(page) if page in keys else 0)
        self.search.setFocus()
        self._refresh_cache()
        self._load_versions()
        self._poll = QTimer(self)
        self._poll.setInterval(300)
        self._poll.timeout.connect(self._update_state)
        self._update_state()
        self._poll.start()

    # ------------------------------------------------------------------ building blocks
    def _page(self, name: str) -> tuple[QScrollArea, QWidget]:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(32, 24, 32, 24)
        lay.setSpacing(8)
        h = QLabel(name)
        h.setStyleSheet("font-size: 14pt; font-weight: 600;")
        lay.addWidget(h)
        lay.addSpacing(8)
        scroll.setWidget(body)
        return scroll, body

    def _section(self, page: str, title: str) -> QVBoxLayout:
        box = QWidget()
        v = QVBoxLayout(box)
        v.setContentsMargins(0, 12, 0, 8)
        v.setSpacing(8)
        h = QLabel(title)
        h.setObjectName("h2")
        v.addWidget(h)
        card = QFrame()
        card.setObjectName("setCard")
        card.setStyleSheet(f"QFrame#setCard {{ background: {SURFACE}; border: 1px solid {BORDER}; border-radius: 12px; }}"
                           f"QFrame#setRow {{ border: none; border-top: 1px solid {BORDER}; background: transparent; }}"
                           "QFrame#setRow[first=\"true\"] { border-top: none; }")
        cl = QVBoxLayout(card)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(0)
        v.addWidget(card)
        self._pages[page].layout().addWidget(box)
        rows: list = []
        self._sections.append((page, box, rows))
        card._rows = rows
        return cl

    def _row(self, page: str, sec: QVBoxLayout, title: str, control: QWidget | QHBoxLayout | None = None,
             desc: str = "", keys: str = "", below: QWidget | None = None, lead: QWidget | None = None) -> QFrame:
        """One setting: name and description on the left, its control on the right."""
        row = QFrame()
        row.setObjectName("setRow")
        rows = sec.parentWidget()._rows
        row.setProperty("first", not rows)
        rows.append(row)
        v = QVBoxLayout(row)
        v.setContentsMargins(16, 12, 16, 12)
        v.setSpacing(8)
        h = QHBoxLayout()
        h.setSpacing(16)
        txt = QVBoxLayout()
        txt.setSpacing(2)
        if lead is not None:
            txt.addWidget(lead)
        else:
            t = QLabel(title)
            t.setWordWrap(True)
            txt.addWidget(t)
        if desc:
            d = QLabel(desc)
            d.setWordWrap(True)
            d.setProperty("muted", True)
            d.setStyleSheet("font-size: 9pt;")
            txt.addWidget(d)
        h.addLayout(txt, 1)
        if isinstance(control, QHBoxLayout):
            h.addLayout(control)
        elif control is not None:
            h.addWidget(control, 0, Qt.AlignVCenter)
        v.addLayout(h)
        if below is not None:
            v.addWidget(below)
        sec.addWidget(row)
        self._rows.append((page, row, f"{title} {desc} {keys}".lower()))
        return row

    @staticmethod
    def _combo(items, current, width: int = 240) -> QComboBox:
        c = QComboBox()
        for data, label in items:
            c.addItem(label, data)
        c.setCurrentIndex(max(0, c.findData(current)))
        c.setFixedWidth(width)
        return c

    @staticmethod
    def _switch(on: bool) -> QCheckBox:
        c = QCheckBox()
        c.setChecked(bool(on))
        return c

    # ------------------------------------------------------------------ pages
    def _build_general(self) -> None:
        sec = self._section("general", "Saving files")
        self.save_mode = self._combo((("fixed", "Save to a folder"), ("ask", "Ask each time")),
                                     settings.get("save_mode") or "fixed", 200)
        self._row("general", sec, "Where to save", self.save_mode,
                  "Where finished files go", "folder location output ask")
        fr = QHBoxLayout()
        fr.setSpacing(8)
        self.folder = QLineEdit(settings.get("output_dir"))
        browse = QPushButton("Browse…")
        browse.clicked.connect(self._browse)
        fr.addWidget(self.folder, 1)
        fr.addWidget(browse)
        holder = QWidget()
        holder.setLayout(fr)
        self._row("general", sec, "Save folder", None, "", "folder location output directory browse", below=holder)
        self.save_mode.currentIndexChanged.connect(lambda _i: holder.setEnabled(self.save_mode.currentData() == "fixed"))
        holder.setEnabled(self.save_mode.currentData() == "fixed")
        self.open_done = self._switch(settings.get("open_folder_when_done"))
        self._row("general", sec, "Open the folder when a download finishes", self.open_done, "",
                  "explorer show")

        sec = self._section("general", "Appearance")
        self.scale = self._combo((("0.8", "Compact (80%)"), ("0.9", "Smaller (90%)"), ("1.0", "Normal (100%)"),
                                  ("1.1", "Larger (110%)"), ("1.25", "Largest (125%)")), str(settings.get("ui_scale")), 200)
        self._row("general", sec, "Interface size", self.scale, f"Applies the next time {APP_NAME} opens",
                  "zoom scale text size bigger smaller font")

    def _build_downloads(self) -> None:
        sec = self._section("downloads", "New links")
        self.def_fmt = self._combo((("mp4", "MP4 video"), ("mp3", "MP3 audio"), ("wav", "WAV audio")),
                                   settings.get("default_format"), 200)
        self._row("downloads", sec, "Default format", self.def_fmt, "What a pasted link is saved as",
                  "mp4 mp3 wav video audio type")
        self.auto = self._switch(settings.get("auto_start"))
        self._row("downloads", sec, "Start downloading straight away", self.auto,
                  "As soon as a link is added", "auto start automatic")
        self.conc = self._combo([(n, f"{n}" + ("  (recommended)" if n == 2 else "")) for n in range(1, 5)],
                                settings.get("concurrency"), 200)
        self._row("downloads", sec, "Downloads at once", self.conc, "More can be slower on school networks",
                  "concurrency parallel simultaneous")

        sec = self._section("downloads", "Volume")
        self.def_norm = self._switch(settings.get("normalize"))
        self._row("downloads", sec, "Even out the volume", self.def_norm,
                  "So every file plays at a similar loudness", "normalise normalize loudness lufs level")
        self.target = self._combo(((-14, "−14 LUFS  (loud, streaming)"), (-16, "−16 LUFS  (recommended)"),
                                   (-20, "−20 LUFS  (quieter)"), (-23, "−23 LUFS  (broadcast)")),
                                  settings.get("loudness_target"), 240)
        self._row("downloads", sec, "Target loudness", self.target, "", "normalise normalize lufs level")

    def _build_quality(self) -> None:
        sec = self._section("quality", "Video")
        cr = QHBoxLayout()
        cr.setSpacing(8)
        a = QLabel("Smaller")
        a.setProperty("muted", True)
        self.crf = QSlider(Qt.Horizontal)
        self.crf.setRange(16, 28)
        self.crf.setInvertedAppearance(True)
        self.crf.setValue(settings.get("video_crf"))
        self.crf.setFixedWidth(160)
        b = QLabel("Better")
        b.setProperty("muted", True)
        for w in (a, self.crf, b):
            cr.addWidget(w)
        self._row("quality", sec, "Video quality", cr, "H.264 quality when converting or trimming",
                  "crf h264 size bitrate")
        self.preset = self._combo((("ultrafast", "Fastest"), ("veryfast", "Fast (recommended)"),
                                   ("medium", "Balanced"), ("slow", "Slow, smallest files")),
                                  settings.get("video_preset"), 220)
        self._row("quality", sec, "Encoding speed", self.preset, "", "preset fast slow")
        from ..engine import HW_NAMES
        hw = settings.get("hw_encoder")
        self.hw = self._switch(settings.get("hw_encode"))
        self.hw.setEnabled(bool(hw))
        self._row("quality", sec, "Use the graphics card", self.hw,
                  f"Much faster. Found: {HW_NAMES.get(hw, hw)}" if hw else "Not available on this PC",
                  "gpu hardware intel nvidia amd quick sync nvenc encoder")

        sec = self._section("quality", "Audio")
        self.mp3 = self._combo([(b_, b_.replace("k", " kbps")) for b_ in ("128k", "192k", "256k", "320k")],
                               settings.get("mp3_bitrate"), 200)
        self._row("quality", sec, "MP3 bitrate", self.mp3, "", "audio quality kbps")
        self.wav = self._combo(((44100, "44.1 kHz (CD)"), (48000, "48 kHz (video, AV desks)")),
                               settings.get("wav_rate"), 220)
        self._row("quality", sec, "WAV sample rate", self.wav, "", "audio khz rate")

    def _build_network(self) -> None:
        sec = self._section("network", "Logins")
        self.cookies = self._combo((("none", "Don't use (best for YouTube)"), ("firefox", "Firefox (recommended)"),
                                    ("edge", "Microsoft Edge (close it first)"), ("chrome", "Google Chrome (often blocked)"),
                                    ("brave", "Brave"), ("file", "cookies.txt file")),
                                   settings.get("cookies_browser"), 260)
        self._row("network", sec, "Use logins from", self.cookies,
                  "Instagram, Facebook and age-restricted videos need a login. Log in to the site in Firefox "
                  "once, then pick it here. If reading logins fails, Toolkit tries again without them",
                  "cookies browser instagram facebook age restricted account sign in")
        cf = QHBoxLayout()
        cf.setSpacing(8)
        self.cookie_file = QLineEdit(settings.get("cookies_file"))
        self.cookie_file.setPlaceholderText("Path to cookies.txt")
        cfb = QPushButton("Browse…")
        cfb.clicked.connect(self._browse_cookies)
        cf.addWidget(self.cookie_file, 1)
        cf.addWidget(cfb)
        holder = QWidget()
        holder.setLayout(cf)
        self._row("network", sec, "cookies.txt file", None, "Only used when “cookies.txt file” is picked above",
                  "cookies file browse", below=holder)

        sec = self._section("network", "Network")
        self.certs = self._switch(settings.get("windows_certs"))
        self._row("network", sec, "Use Windows certificates", self.certs,
                  "Fixes connection errors behind school or work web filters",
                  "ssl certificate proxy filter firewall https error")

    def _build_tools(self) -> None:
        sec = self._section("tools", "Download engine")
        self.ver = QLabel("Checking versions…")
        self.ver.setProperty("muted", True)
        self.ver.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.upd = QPushButton("Update")
        self.upd.clicked.connect(self._update)
        r = self._row("tools", sec, "yt-dlp, ffmpeg and deno", self.upd,
                      "Sites change often. If downloads start failing, update first",
                      "yt-dlp ffmpeg deno engine version update fix broken", below=self.ver)
        rep = QPushButton("Repair…")
        rep.clicked.connect(self._repair)
        rep.setEnabled(IS_WIN)
        self._row("tools", sec, "Install or repair the tools", rep, "Downloads them again from scratch",
                  "reinstall fix missing")

        sec = self._section("tools", "Storage")
        self.cache_lbl = QLabel()
        cc = QPushButton("Clear")
        cc.clicked.connect(self._clear_cache)
        self._row("tools", sec, "Cached downloads", cc, "Kept so you can trim a download again without "
                  "re-downloading it", "cache space disk storage clear delete temp", below=self.cache_lbl)
        self.cache_lbl.setProperty("muted", True)

    def _build_updates(self) -> None:
        sec = self._section("updates", "Version")
        card = QWidget()
        v = QVBoxLayout(card)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(8)
        self.upd_title = QLabel(f"{APP_NAME} {__version__}")
        self.upd_title.setStyleSheet("font-size: 12pt; font-weight: 600;")
        self.upd_lbl = QLabel("")
        self.upd_lbl.setWordWrap(True)
        self.upd_lbl.setProperty("muted", True)
        self.upd_bar = QProgressBar()
        self.upd_bar.setRange(0, 1000)
        self.upd_bar.setTextVisible(False)
        self.upd_bar.hide()
        self.upd_notes = QLabel("")
        self.upd_notes.setWordWrap(True)
        self.upd_notes.setProperty("faint", True)
        self.upd_notes.hide()
        for w in (self.upd_title, self.upd_lbl, self.upd_bar, self.upd_notes):
            v.addWidget(w)
        self.upd_btn = QPushButton("Check for updates")
        self.upd_btn.setObjectName("primary")
        self.upd_btn.setMinimumWidth(170)
        self.upd_btn.clicked.connect(self._update_clicked)
        self._row("updates", sec, "", self.upd_btn, "", "update upgrade new version check install restart now "
                  "download latest release", lead=card)

        sec = self._section("updates", "Options")
        self.auto_upd = self._switch(settings.get("auto_update"))
        self._row("updates", sec, "Update automatically", self.auto_upd,
                  f"Downloads new versions in the background and installs them when you close {APP_NAME}",
                  "automatic auto update background check")
        src = updater.repo_url()
        link = QLabel(f'<a href="{src}/releases" style="color: {ACCENT};">See all releases</a>' if src else "")
        link.setOpenExternalLinks(True)
        self._row("updates", sec, "Release notes", link, "What changed in each version", "changelog github whats new")

    # ------------------------------------------------------------------ search and pages
    def _show_page(self, row: int) -> None:
        if row < 0:
            return
        key = self.nav.item(row).data(Qt.UserRole)
        self.stack.setCurrentWidget(self._scrolls[key])
        if key == "updates" and not self._checked_once and self._state()[0] == "idle":
            self._checked_once = True
            self._check_updates()

    def _filter(self, text: str) -> None:
        q = text.strip().lower()
        words = q.split()
        hits: dict[str, int] = {}
        for page, row, hay in self._rows:
            ok = all(w in hay for w in words)
            row.setVisible(ok)
            hits[page] = hits.get(page, 0) + ok
        for _page, box, rows in self._sections:
            vis = [r for r in rows if not r.isHidden()]
            box.setVisible(bool(vis))
            for i, r in enumerate(vis):          # no line above the first visible row
                if r.property("first") != (i == 0):
                    r.setProperty("first", i == 0)
                    r.style().unpolish(r)
                    r.style().polish(r)
        first = None
        for i in range(self.nav.count()):
            key = self.nav.item(i).data(Qt.UserRole)
            show = not words or hits.get(key, 0) > 0
            self.nav.item(i).setHidden(not show)
            if show and first is None:
                first = i
        any_hit = first is not None
        self.stack.setVisible(any_hit)
        self.no_match.setVisible(not any_hit)
        cur = self.nav.currentRow()
        if any_hit and (cur < 0 or self.nav.item(cur).isHidden()):
            self.nav.setCurrentRow(first)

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
            lbl.setText(f"You're up to date. {APP_NAME} {__version__} is the newest version.")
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
            self._save(close=False)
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
            self.save_mode.setCurrentIndex(self.save_mode.findData("fixed"))

    def _browse_cookies(self) -> None:
        f, _ = QFileDialog.getOpenFileName(self, "Choose cookies.txt", "", "Cookies (*.txt);;All files (*)")
        if f:
            self.cookie_file.setText(f)
            self.cookies.setCurrentIndex(self.cookies.findData("file"))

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

    def _save(self, close: bool = True) -> None:
        settings.set("save_mode", self.save_mode.currentData())
        settings.set("output_dir", self.folder.text().strip())
        settings.set("open_folder_when_done", self.open_done.isChecked())
        settings.set("default_format", self.def_fmt.currentData())
        settings.set("normalize", self.def_norm.isChecked())
        settings.set("loudness_target", self.target.currentData())
        settings.set("auto_start", self.auto.isChecked())
        settings.set("video_crf", self.crf.value())
        settings.set("video_preset", self.preset.currentData())
        if self.hw.isEnabled():
            settings.set("hw_encode", self.hw.isChecked())
        settings.set("ui_scale", self.scale.currentData())
        settings.set("mp3_bitrate", self.mp3.currentData())
        settings.set("wav_rate", self.wav.currentData())
        settings.set("concurrency", self.conc.currentData())
        settings.set("cookies_browser", self.cookies.currentData())
        settings.set("cookies_file", self.cookie_file.text().strip())
        settings.set("windows_certs", self.certs.isChecked())
        settings.set("auto_update", self.auto_upd.isChecked())
        if close:
            self.accept()

    def done(self, r: int) -> None:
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
