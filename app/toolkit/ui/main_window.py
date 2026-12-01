"""Toolkit main window: the hub (home grid + tools) and the Media Downloader tool."""
from __future__ import annotations

import json
import os
import shutil
import ssl
import time
import urllib.request
from pathlib import Path

from PySide6.QtCore import QByteArray, QEvent, QSize, Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QGuiApplication, QIcon, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (QApplication, QFileDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QMainWindow,
                               QMessageBox, QPushButton, QScrollArea, QStackedWidget, QToolButton, QVBoxLayout,
                               QWidget)

from .. import APP_NAME, engine, fileops, tools
from ..history import History
from ..models import QueueItem, site_name
from ..paths import IS_WIN, cache_dir, resource
from ..settings import settings
from ..workers import make_pool, submit
from . import icons
from .dialogs import SettingsDialog, SetupDialog
from .helpmode import HelpMode, TipsDialog, set_help
from .history_tab import HistoryTab
from .hub import TOOLS, HomePage
from .item_card import ItemCard
from .platform import open_file, open_folder, reveal_in_folder
from .theme import MUTED, TRIM_YELLOW
from .trim_dialog import TrimDialog
from .widgets import Segmented, Toast

MEDIA_EXT = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v", ".wmv", ".mpg", ".mpeg", ".ts",
             ".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".opus", ".wma", ".aiff", ".aif"}
AUDIO_EXT = {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".opus", ".wma", ".aiff", ".aif"}


def icon_button(name: str, help_title: str, help_body: str, size: int = 20) -> QToolButton:
    b = QToolButton()
    b.setObjectName("icon")
    b.setIcon(icons.icon(name, "#c9ced8", size))
    b.setIconSize(QSize(size, size))
    b.setCursor(Qt.PointingHandCursor)
    b.setToolTip(help_title)
    set_help(b, help_title, help_body)
    return b


def _page_host(w: QWidget) -> QWidget:
    """Put a page in a frameless scroll area: if the window is smaller than the page needs, scroll bars
    appear instead of text being squashed or cut off."""
    host = QScrollArea()
    host.setFrameShape(QFrame.NoFrame)
    host.setWidgetResizable(True)
    host.setWidget(w)
    host.setStyleSheet("QScrollArea { background: transparent; border: none; }")
    host.viewport().setAutoFillBackground(False)
    w.setAutoFillBackground(False)
    w.page_host = host
    return host


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(APP_NAME)
        icon_path = resource("assets", "icon.png")
        if icon_path.exists():
            self.setWindowIcon(QIcon(str(icon_path)))
        self.resize(1080, 760)
        self.setMinimumSize(820, 620)
        self.setAcceptDrops(True)

        self.history = History()
        self.info_pool = make_pool(3)
        self.job_pool = make_pool(4)
        self.misc_pool = make_pool(4)
        self.items: list[QueueItem] = []
        self.cards: dict[int, ItemCard] = {}
        self._offered_clip: set[str] = set()
        self._last_ask_dir = settings.get("output_dir")
        self._summary_timer = QTimer(self)
        self._summary_timer.setSingleShot(True)
        self._summary_timer.setInterval(200)
        self._summary_timer.timeout.connect(self._refresh_summary)
        self.help = HelpMode(self)
        self.help.attach(self)

        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(28, 20, 28, 18)
        root.setSpacing(18)

        # ============================================================ header
        head = QHBoxLayout()
        head.setSpacing(12)
        logo = QLabel()
        if icon_path.exists():
            pm = QPixmap(str(icon_path)).scaled(56, 56, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            pm.setDevicePixelRatio(2)
            logo.setPixmap(pm)
        head.addWidget(logo)
        title = QLabel(APP_NAME)
        title.setObjectName("title")
        head.addWidget(title)
        head.addSpacing(18)
        self.home_btn = QPushButton("Home")
        self.home_btn.setObjectName("ghost")
        self.home_btn.setIcon(icons.icon("grid", MUTED, 16))
        self.home_btn.setCursor(Qt.PointingHandCursor)
        self.home_btn.clicked.connect(self.go_home)
        set_help(self.home_btn, "Home", "Back to all the tools. Shortcut: Alt+Home.")
        head.addWidget(self.home_btn)
        self.crumb = QLabel()
        self.crumb.setStyleSheet("font-size: 12pt; font-weight: 600; color: #c9ced8;")
        head.addWidget(self.crumb)
        head.addStretch(1)
        self.hist_btn = icon_button("clock", "History", "Every file you've made with any tool. Drag files out, "
                                    "copy them, rename them or open their folder. Shortcut: Ctrl+H.")
        self.hist_btn.clicked.connect(lambda: self.show_tool("history"))
        head.addWidget(self.hist_btn)
        self.help_btn = icon_button("help", "Help", "Turns help mode on or off. While it's on, hover over "
                                    "anything to see what it does. Shortcut: F1.")
        self.help_btn.setCheckable(True)
        self.help_btn.toggled.connect(self.help.set_active)
        self.help.toggled.connect(self._help_toggled)
        head.addWidget(self.help_btn)
        self.settings_btn = icon_button("settings", "Settings", "Where files are saved, quality, logins for "
                                        "Instagram/Facebook, graphics-card speed-up, and updating the download "
                                        "engine.")
        self.settings_btn.clicked.connect(lambda: self.open_settings())
        head.addWidget(self.settings_btn)
        root.addLayout(head)

        # help-mode banner
        self.help_banner = QFrame()
        self.help_banner.setObjectName("helpBanner")
        hb = QHBoxLayout(self.help_banner)
        hb.setContentsMargins(16, 10, 10, 10)
        hb.setSpacing(12)
        hi = QLabel()
        hi.setPixmap(icons.pixmap("bulb", TRIM_YELLOW, 18))
        hb.addWidget(hi)
        hl = QLabel("<b>Help mode is on.</b> Hover over anything to see what it does. "
                    "Everything still works as normal.")
        hb.addWidget(hl, 1)
        tips = QPushButton("Tips && tricks")
        tips.clicked.connect(lambda: TipsDialog(self).exec())
        hb.addWidget(tips)
        done = QPushButton("Done")
        done.setObjectName("primary")
        done.clicked.connect(lambda: self.help_btn.setChecked(False))
        hb.addWidget(done)
        self.help_banner.hide()
        root.addWidget(self.help_banner)

        self.pages = QStackedWidget()
        root.addWidget(self.pages, 1)
        self.home = HomePage(self.history)
        self.home.open_tool.connect(self.show_tool)
        self.pages.addWidget(self.home)
        self.tool_pages: dict[str, QWidget] = {}
        self.current_key = "home"

        # ============================================================ downloads page
        dl = QWidget()
        dlay = QVBoxLayout(dl)
        dlay.setContentsMargins(0, 0, 0, 0)
        dlay.setSpacing(14)

        row = QHBoxLayout()
        row.setSpacing(10)
        self.url_box = QLineEdit()
        self.url_box.setObjectName("urlBox")
        self.url_box.setPlaceholderText("Paste a link from YouTube, Facebook, Instagram…")
        self.url_box.setClearButtonEnabled(True)
        self.url_box.returnPressed.connect(self._add_clicked)
        self.url_box.textChanged.connect(self._update_add_btn)
        set_help(self.url_box, "Link box",
                 "Paste one or more links here and press Enter. Playlist links add every video. "
                 "You can also drag links or files onto the window.")
        row.addWidget(self.url_box, 1)
        self.add_btn = QPushButton()
        self.add_btn.setObjectName("primary")
        self.add_btn.setMinimumHeight(48)
        self.add_btn.setMinimumWidth(116)
        self.add_btn.setIconSize(QSize(16, 16))
        self.add_btn.setCursor(Qt.PointingHandCursor)
        self.add_btn.setStyleSheet("QPushButton { min-height: 48px; border-radius: 12px; font-size: 10.5pt; }")
        self.add_btn.clicked.connect(self._add_clicked)
        set_help(self.add_btn, "Paste / Add",
                 "When the box is empty this pastes the link you've copied. When there's text, it adds it. "
                 "Shortcut: Ctrl+V anywhere in the window.")
        row.addWidget(self.add_btn)
        self.file_btn = QToolButton()
        self.file_btn.setIcon(icons.icon("file", "#c9ced8", 18))
        self.file_btn.setIconSize(QSize(18, 18))
        self.file_btn.setFixedSize(48, 48)
        self.file_btn.setCursor(Qt.PointingHandCursor)
        self.file_btn.setStyleSheet("QToolButton { border-radius: 12px; }")
        self.file_btn.setToolTip("Open a file from this PC  (Ctrl+O)")
        self.file_btn.clicked.connect(self._open_local)
        set_help(self.file_btn, "Open a file from this PC",
                 "Trim or convert a video or audio file you already have, such as a phone recording. "
                 "You can also drag files onto the window.")
        row.addWidget(self.file_btn)
        dlay.addLayout(row)

        opts = QHBoxLayout()
        opts.setSpacing(12)
        nl = QLabel("New links")
        nl.setProperty("muted", True)
        opts.addWidget(nl)
        self.fmt_seg = Segmented([("mp4", "MP4"), ("mp3", "MP3"), ("wav", "WAV")], settings.get("default_format"))
        self.fmt_seg.changed.connect(lambda k: settings.set("default_format", k))
        set_help(self.fmt_seg, "Format for new links",
                 "The format new links start with. MP4 = video, MP3 = audio, WAV = uncompressed audio. "
                 "You can still change each item on its own.")
        opts.addWidget(self.fmt_seg)
        self.norm_btn = QPushButton("Normalise")
        self.norm_btn.setObjectName("pill")
        self.norm_btn.setCheckable(True)
        self.norm_btn.setChecked(settings.get("normalize"))
        self.norm_btn.setIconSize(QSize(16, 16))
        self.norm_btn.setCursor(Qt.PointingHandCursor)
        self.norm_btn.toggled.connect(self._norm_default_changed)
        self._norm_default_changed(self.norm_btn.isChecked())
        set_help(self.norm_btn, "Normalise new links",
                 "When this is on, new links are set to even out their loudness, so everything plays at a "
                 "similar volume.")
        opts.addWidget(self.norm_btn)
        opts.addStretch(1)
        dlay.addLayout(opts)

        # clipboard suggestion
        self.clip_bar = QFrame()
        self.clip_bar.setObjectName("banner")
        cb = QHBoxLayout(self.clip_bar)
        cb.setContentsMargins(16, 8, 8, 8)
        cb.setSpacing(12)
        ci = QLabel()
        ci.setPixmap(icons.pixmap("link", "#c9ced8", 16))
        cb.addWidget(ci)
        self.clip_lbl = QLabel()
        self.clip_lbl.setSizePolicy(self.clip_lbl.sizePolicy().horizontalPolicy(),
                                    self.clip_lbl.sizePolicy().verticalPolicy())
        cb.addWidget(self.clip_lbl, 1)
        cadd = QPushButton("Add it")
        cadd.setObjectName("primary")
        cadd.clicked.connect(self._add_clip_offer)
        cb.addWidget(cadd)
        cx = QToolButton()
        cx.setObjectName("small")
        cx.setIcon(icons.icon("close", MUTED, 14))
        cx.clicked.connect(self.clip_bar.hide)
        cb.addWidget(cx)
        set_help(self.clip_bar, "Copied link spotted",
                 "You copied a link in another app. Click Add it to put it in the list.")
        self.clip_bar.hide()
        self._clip_url = ""
        dlay.addWidget(self.clip_bar)

        # queue / empty state
        self.queue_stack = QStackedWidget()
        self.empty = self._build_empty()
        self.queue_stack.addWidget(self.empty)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.list_host = QWidget()
        self.list_lay = QVBoxLayout(self.list_host)
        self.list_lay.setContentsMargins(0, 4, 8, 4)
        self.list_lay.setSpacing(12)
        self.list_lay.addStretch(1)
        self.scroll.setWidget(self.list_host)
        self.queue_stack.addWidget(self.scroll)
        dlay.addWidget(self.queue_stack, 1)

        foot = QHBoxLayout()
        foot.setSpacing(10)
        self.folder_btn = QPushButton()
        self.folder_btn.setObjectName("link")
        self.folder_btn.setIcon(icons.icon("folder", MUTED, 16))
        self.folder_btn.setIconSize(QSize(16, 16))
        self.folder_btn.setCursor(Qt.PointingHandCursor)
        self.folder_btn.clicked.connect(self._open_save_folder)
        set_help(self.folder_btn, "Save folder",
                 "Where finished files go. Click to open it. Change it in Settings, or have the app ask "
                 "every time.")
        foot.addWidget(self.folder_btn)
        foot.addStretch(1)
        self.summary = QLabel()
        self.summary.setProperty("muted", True)
        foot.addWidget(self.summary)
        self.clearall_btn = QPushButton("Clear all")
        self.clearall_btn.setObjectName("ghost")
        self.clearall_btn.clicked.connect(self.clear_all)
        set_help(self.clearall_btn, "Clear all", "Empties the list, stopping anything still downloading. "
                                                 "You can Undo. Saved files are kept.")
        foot.addWidget(self.clearall_btn)
        self.clear_btn = QPushButton("Clear finished")
        self.clear_btn.setObjectName("ghost")
        self.clear_btn.clicked.connect(self.clear_finished)
        set_help(self.clear_btn, "Clear finished",
                 "Removes completed items from this list. Your files and history are kept.")
        foot.addWidget(self.clear_btn)
        self.all_btn = QPushButton("Download all")
        self.all_btn.setObjectName("primary")
        self.all_btn.setMinimumWidth(150)
        self.all_btn.setIcon(icons.icon("download", "#ffffff", 14))
        self.all_btn.clicked.connect(self.start_all)
        set_help(self.all_btn, "Download all", "Starts every item that's ready. They run a couple at a "
                                               "time (you can change this in Settings). Shortcut: Ctrl+Enter.")
        foot.addWidget(self.all_btn)
        dlay.addLayout(foot)
        self.pages.addWidget(_page_host(dl))
        self.tool_pages["download"] = dl

        # ============================================================ history page
        self.history_tab = HistoryTab(self.history)
        self.history_tab.redownload.connect(self._redownload)
        self.pages.addWidget(_page_host(self.history_tab))
        self.tool_pages["history"] = self.history_tab

        self.toast = Toast(central)
        self.statusBar().hide()

        # ============================================================ shortcuts
        sc = [
            ("Ctrl+V", self._on_paste), ("Ctrl+O", self._on_open),
            ("Ctrl+Return", self._on_start_all), ("Ctrl+Enter", self._on_start_all),
            ("Ctrl+,", self.open_settings), ("F1", self.help_btn.toggle),
            ("Alt+Home", self.go_home), ("Alt+Left", self.go_home), ("Ctrl+H", lambda: self.show_tool("history")),
            ("Ctrl+K", self._focus_search),
            ("Ctrl+L", lambda: (self.show_tool("download"), self.url_box.setFocus(), self.url_box.selectAll())),
        ]
        for n, t in enumerate(TOOLS[:9]):
            sc.append((f"Ctrl+{n + 1}", lambda k=t[0]: self.show_tool(k)))
        for seq, fn in sc:
            QShortcut(QKeySequence(seq), self, activated=fn)
        self._set_crumb("home")

        self._activity = QTimer(self)
        self._activity.timeout.connect(self._refresh_activity)
        self._activity.start(1000)
        self._update_add_btn()
        self._refresh_save_label()
        self._refresh_summary()
        self._restore_window()
        QTimer.singleShot(300, self._startup_checks)

    # ================================================================ building blocks
    def _build_empty(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.addStretch(2)
        ic = QLabel()
        ic.setPixmap(icons.pixmap("download", "#3a404c", 56))
        ic.setAlignment(Qt.AlignCenter)
        lay.addWidget(ic)
        lay.addSpacing(10)
        t = QLabel("Paste a link to get started")
        t.setObjectName("emptyTitle")
        t.setAlignment(Qt.AlignCenter)
        lay.addWidget(t)
        s = QLabel("YouTube, Facebook, Instagram, TikTok, Vimeo and 1000+ other sites.\n"
                   "Spotify and Apple Music playlists open in the Playlist Downloader.\n"
                   "Or drop a video or audio file here to trim it.")
        s.setProperty("muted", True)
        s.setAlignment(Qt.AlignCenter)
        lay.addWidget(s)
        lay.addSpacing(18)
        row = QHBoxLayout()
        row.addStretch(1)
        row.setSpacing(10)
        p = QPushButton("Paste link")
        p.setObjectName("primary")
        p.setIcon(icons.icon("paste", "#ffffff", 16))
        p.setMinimumWidth(140)
        p.clicked.connect(self._paste_clicked)
        row.addWidget(p)
        o = QPushButton("Open a file")
        o.setIcon(icons.icon("file", "#c9ced8", 16))
        o.setMinimumWidth(140)
        o.clicked.connect(self._open_local)
        row.addWidget(o)
        row.addStretch(1)
        lay.addLayout(row)
        lay.addStretch(3)
        return w

    def _go_page(self, idx: int) -> None:
        """Old-style navigation used by the downloader: 0 = Downloads, 1 = History."""
        self.show_tool("download" if idx == 0 else "history")

    def _make_tool(self, key: str) -> QWidget | None:
        from .tools.cleanup import CleanupTool
        from .tools.compressor import CompressorTool
        from .tools.converter import ConverterTool
        from .tools.joinsplit import JoinSplitTool
        from .tools.recorder import RecorderTool
        from .tools.qrcode import QrTool
        from .tools.slideshow import SlideshowTool
        from .tools.bgremove import BgRemoverTool
        from .tools.editor import EditorTool
        from .tools.playlist import PlaylistTool
        cls = {"playlist": PlaylistTool, "compress": CompressorTool, "convert": ConverterTool, "cleanup": CleanupTool,
               "joinsplit": JoinSplitTool, "slideshow": SlideshowTool, "record": RecorderTool,
               "qr": QrTool, "bgremove": BgRemoverTool, "editor": EditorTool}.get(key)
        if not cls:
            return None
        w = cls(self)
        self.pages.addWidget(_page_host(w))     # scrolls instead of squashing on a small window
        self.tool_pages[key] = w
        return w

    def show_tool(self, key: str) -> None:
        if key == "home":
            self.go_home()
            return
        w = self.tool_pages.get(key) or self._make_tool(key)
        if w is None:
            return
        self.pages.setCurrentWidget(getattr(w, "page_host", None) or w)
        from .jobtool import refresh_folder_link
        for b in w.findChildren(QPushButton):            # save folder may have changed in Settings
            if b.property("folder_link"):
                refresh_folder_link(b)
        self.current_key = key
        self._set_crumb(key)
        settings.set("last_tool", key)
        if key == "history":
            self.history_tab.reload()

    def go_home(self) -> None:
        self.pages.setCurrentWidget(self.home)
        self.current_key = "home"
        self._set_crumb("home")
        self.home.reload_recent()

    def _set_crumb(self, key: str) -> None:
        names = {t[0]: t[1] for t in TOOLS}
        names["history"] = "History"
        home = key == "home"
        self.home_btn.setVisible(not home)
        self.crumb.setVisible(not home)
        self.crumb.setText(names.get(key, ""))
        self.setWindowTitle(APP_NAME if home else f"{names.get(key, '')} · {APP_NAME}")

    def _focus_search(self) -> None:
        self.go_home()
        self.home.search.setFocus()
        self.home.search.selectAll()

    def _current_tool(self):
        return self.tool_pages.get(self.current_key) if self.current_key not in ("home", "download", "history") else None

    def _on_paste(self) -> None:
        """Ctrl+V: links go to the downloader; copied files go to the tool you're in."""
        md = QGuiApplication.clipboard().mimeData()
        files = [u.toLocalFile() for u in (md.urls() if md and md.hasUrls() else []) if u.isLocalFile()]
        files = [f for f in files if os.path.exists(f)]
        tool = self._current_tool()
        if files and tool is not None and hasattr(tool, "add_paths"):
            n = tool.add_paths(files)
            if n:
                self.toast.show_message(f"Added {n} file{'s' if n != 1 else ''}")
            return
        if files and self.current_key in ("home", "download", "history"):
            self._route_files(fileops.expand_paths(files))
            return
        tool = self._current_tool()
        if tool is not None and hasattr(tool, "paste_text") and engine.extract_urls(
                QGuiApplication.clipboard().text() or ""):
            tool.paste_text(QGuiApplication.clipboard().text())
            return
        if self.current_key not in ("download",) and engine.extract_urls(QGuiApplication.clipboard().text() or ""):
            self.show_tool("download")
        if self.current_key == "download":
            self._paste_clicked()

    def _on_open(self) -> None:
        tool = self._current_tool()
        if tool is not None and hasattr(tool, "browse"):
            tool.browse()
        else:
            self.show_tool("download")
            self._open_local()

    def _on_start_all(self) -> None:
        tool = self._current_tool()
        if tool is not None and hasattr(tool, "start_all"):
            tool.start_all()
        elif self.current_key == "download":
            self.start_all()

    def _route_files(self, files: list[str]) -> None:
        """Files dropped/pasted on the home screen: ask which tool should take them, then open it with them."""
        from .. import mediaops
        from .toolpicker import ToolPicker
        files = [f for f in files if mediaops.kind_of(f) in ("image", "video", "audio")]
        if not files:
            self.toast.show_message("None of those are photos, videos or audio.")
            return
        kinds = {mediaops.kind_of(f) for f in files}
        dlg = ToolPicker(self, files, kinds)
        if dlg.exec() and dlg.choice:
            self._send_files(dlg.choice, files)

    def _send_files(self, key: str, files: list[str]) -> None:
        self.show_tool(key)
        if key == "download":
            for f in files:
                self.add_local(f)
            return
        tool = self.tool_pages.get(key)
        if tool is not None and hasattr(tool, "add_paths"):
            tool.add_paths(files)

    def send_to_editor(self, paths: list[str] | None = None, project: dict | None = None) -> None:
        """Continue in the Video Editor: with files, or a whole project (cuts kept as separate clips)."""
        self.show_tool("editor")
        ed = self.tool_pages.get("editor")
        if ed is None:
            return
        if project is not None:
            ed.load(project)
            n = len(project['clips'])
            self.toast.show_message(f"New project “{project.get('name', '')}” with {n} clip{'s' if n != 1 else ''}, "
                                    "each still its own clip.")
        elif paths:
            ed.add_files(list(paths))

    def suggest_tool(self, current: str, files: list[str]) -> None:
        """Some files didn't suit the tool you're in: say which tool would, and offer to send them."""
        from .. import mediaops
        if not files:
            return
        kinds = {mediaops.kind_of(f) for f in files}
        best = "convert" if "image" in kinds else ("compress" if current == "convert" else "convert")
        if kinds == {"image"} and current == "convert":
            best = "slideshow"
        names = {t[0]: t[1] for t in TOOLS}
        what = "photo" if kinds == {"image"} else "file"
        n = len(files)
        self.toast.show_message(f"Skipped {n} {what}{'s' if n != 1 else ''} this tool can't use. "
                                f"{names[best]} may be better suited.", f"Send to {names[best]}",
                                lambda: self._send_files(best, files), ms=9000)

    def notify_done(self) -> None:
        QApplication.alert(self)
        self._refresh_summary()
        if self.current_key == "home":
            self.home.reload_recent()

    def _help_toggled(self, on: bool) -> None:
        self.help_banner.setVisible(on)
        if on:
            self.toast.dismiss()
        if self.help_btn.isChecked() != on:
            self.help_btn.setChecked(on)
        self.help_btn.setIcon(icons.icon("help", "#ffffff" if on else "#c9ced8", 20))

    def _norm_default_changed(self, v: bool) -> None:
        settings.set("normalize", v)
        self.norm_btn.setIcon(icons.icon("wave", "#ffffff" if v else MUTED, 16))

    def _update_add_btn(self) -> None:
        if self.url_box.text().strip():
            self.add_btn.setText("Add")
            self.add_btn.setIcon(icons.icon("plus", "#ffffff", 16))
        else:
            self.add_btn.setText("Paste")
            self.add_btn.setIcon(icons.icon("paste", "#ffffff", 16))

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        if self.toast.isVisible():
            self.toast._place()

    # ================================================================ startup / shutdown
    def _startup_checks(self) -> None:
        missing = tools.missing_tools()
        if missing:
            if IS_WIN:
                SetupDialog(self).exec()
            else:
                QMessageBox.warning(self, "Missing tools", f"Please install: {', '.join(missing)}")
        elif IS_WIN:
            from ..paths import ytdlp_dir_exe
            try:
                tools.cleanup_old_ytdlp()
            except Exception:
                pass
            submit(self.misc_pool, lambda tok: tools.patch_ytdlp_certs(), on_error=lambda m: None, parent=self)
            last = float(settings.raw().value("last_ytdlp_update", 0) or 0)
            # switch to the faster unpacked yt-dlp straight away, then check for updates every few days
            if not ytdlp_dir_exe() or time.time() - last > 3 * 86400:
                settings.set("last_ytdlp_update", time.time())
                submit(self.misc_pool, lambda tok: tools.update_ytdlp(), on_error=lambda m: None, parent=self)
        self._cleanup_cache()
        self._check_for_update()
        # find the graphics-card encoder now, so the first conversion doesn't wait for it
        submit(self.misc_pool, lambda tok: engine.detect_hw_encoder(), on_error=lambda m: None, parent=self)
        self._restore_queue()
        if not settings.raw().value("seen_help_hint", False, type=bool):
            settings.set("seen_help_hint", True)
            self.toast.show_message("New here? Click the  ?  at the top right, then hover over anything "
                                    "to learn what it does.", "Show me", lambda: self.help_btn.setChecked(True),
                                    ms=12000)

    def _cleanup_cache(self) -> None:
        cutoff = time.time() - settings.get("keep_cache_days") * 86400
        try:
            for d in cache_dir().iterdir():
                if d.is_dir() and d.stat().st_mtime < cutoff:
                    shutil.rmtree(d, ignore_errors=True)
            masks = cache_dir() / "masks"            # remembered cut-outs (Background Remover)
            if masks.is_dir():
                for f in masks.iterdir():
                    if f.stat().st_mtime < cutoff:
                        f.unlink(missing_ok=True)
        except OSError:
            pass

    def _restore_window(self) -> None:
        geo = settings.raw().value("window_geometry")
        if isinstance(geo, (QByteArray, bytes)):
            self.restoreGeometry(geo)

    def _save_queue(self) -> None:
        keep = []
        for it in self.items:
            if it.state == "done" or not (it.url or it.local_file):
                continue
            keep.append({"url": it.url, "local": it.local_file, "fmt": it.fmt, "q": it.quality,
                         "ts": it.trim_start, "te": it.trim_end, "n": it.normalize, "title": it.title})
        settings.set("saved_queue", json.dumps(keep))

    def _restore_queue(self) -> None:
        try:
            saved = json.loads(settings.raw().value("saved_queue", "[]") or "[]")
        except (TypeError, ValueError):
            saved = []
        settings.set("saved_queue", "[]")
        for e in saved:
            if e.get("local"):
                if os.path.exists(e["local"]):
                    it = self.add_local(e["local"])
                else:
                    continue
            else:
                it = self.add_url(e["url"], fmt=e.get("fmt"), quality=e.get("q"),
                                  trim=(e.get("ts"), e.get("te")), title=e.get("title"),
                                  normalize=e.get("n"), auto=False)
                if it is None:
                    continue
            it.fmt = e.get("fmt") or it.fmt
            it.trim_start, it.trim_end = e.get("ts"), e.get("te")
            it.normalize = bool(e.get("n"))
            it.changed.emit()
        if saved:
            self.toast.show_message(f"Restored {len(saved)} item{'s' if len(saved) != 1 else ''} from last time")

    # ================================================================ updates (from GitHub)
    def _check_for_update(self) -> None:
        """Check GitHub now and every 4 hours while the app stays open. A newer version downloads in the
        background and installs when Toolkit closes."""
        from .. import updater
        if not updater.can_self_update():
            return
        if not hasattr(self, "_upd_timer"):
            self._upd_timer = QTimer(self)
            self._upd_timer.setInterval(4 * 3600 * 1000)
            self._upd_timer.timeout.connect(self._check_for_update)
            self._upd_timer.start()
        waiting = updater.pending()
        if waiting:
            self._update_ready(waiting)
            return
        if not settings.get("auto_update"):
            return
        submit(self.misc_pool, lambda tok: updater.check(), on_done=self.start_update_download,
               on_error=lambda m: None, parent=self)

    def start_update_download(self, m) -> None:
        """Download a newer version in the background (m is latest.json from GitHub, or None)."""
        from .. import updater
        if not m or getattr(self, "_upd_downloading", False):
            return
        waiting = updater.pending()
        if waiting and not updater.is_newer(m["version"], waiting["version"]):
            self._update_ready(waiting)
            return
        if not hasattr(self, "upd_pool"):
            self.upd_pool = make_pool(1)          # a big download - keep it out of the other pools
        self._upd_downloading = True
        self._upd_frac = -1.0                     # read by Settings › Updates to show progress
        self._upd_error = ""

        def done(_path):
            self._upd_downloading = False
            self._upd_job = None
            self._update_ready(updater.pending())

        def failed(msg):
            self._upd_downloading = False
            self._upd_job = None
            self._upd_error = msg or ""

        self._upd_job = submit(self.upd_pool,
                               lambda prog, tok: updater.download(m, lambda label, f: prog(f, label), tok),
                               on_progress=lambda f, _t: setattr(self, "_upd_frac", f),
                               on_done=done, on_error=failed, on_cancel=lambda: failed(""), parent=self)

    def _update_ready(self, p) -> None:
        if not p or getattr(self, "_upd_told", "") == p["version"]:
            return
        self._upd_told = p["version"]
        self.toast.show_message(f"{APP_NAME} {p['version']} is ready. It installs when you close {APP_NAME}.",
                                "Restart and update", self.restart_to_update, ms=12000)

    def restart_to_update(self) -> None:
        """Close now, install the downloaded update and open Toolkit again."""
        self._restart_after_update = True
        self.close()

    def _install_pending_update(self) -> None:
        from .. import updater
        try:
            p = updater.pending()
            if p and updater.can_self_update():
                updater.launch_installer(p["installer"], relaunch=getattr(self, "_restart_after_update", False))
        except Exception:
            pass                                  # never stop the app from closing

    def closeEvent(self, e) -> None:
        busy = len([i for i in self.items if i.busy or i.state == "waiting"])
        busy += sum(t.busy_count() for k, t in self.tool_pages.items() if hasattr(t, "busy_count"))
        if busy and QMessageBox.question(
                self, "Quit?", f"{busy} job(s) are still working. Quit anyway?\n\n"
                               "Unfinished downloads will be back in the list next time.") != QMessageBox.Yes:
            self._restart_after_update = False
            e.ignore()
            return
        for t in self.tool_pages.values():
            if hasattr(t, "shutdown"):
                t.shutdown()
        self._save_queue()
        settings.set("window_geometry", self.saveGeometry())
        for i in self.items:
            if i.job:
                i.job.cancel()
        if getattr(self, "_upd_job", None):
            self._upd_job.cancel()                # an unfinished update download starts again next time
        self._install_pending_update()
        e.accept()

    # ================================================================ adding
    def _paste_clicked(self) -> None:
        text = QGuiApplication.clipboard().text()
        if not text.strip():
            self.toast.show_message("Nothing copied yet. Copy a link in your browser first.")
            return
        self._go_page(0)
        self.add_from_text(text)
        self.clip_bar.hide()

    def _add_clicked(self) -> None:
        text = self.url_box.text()
        if not text.strip():
            self._paste_clicked()
            return
        if self.add_from_text(text):
            self.url_box.clear()

    def add_from_text(self, text: str) -> bool:
        urls = engine.extract_urls(text)
        if not urls:
            p = text.strip().strip('"')
            if p and os.path.isfile(p):
                self.add_local(p)
                return True
            self.toast.show_message("That doesn't look like a link. In apps, use Share › Copy link.")
            return False
        for u in urls:
            self._offered_clip.add(u)
            self.add_url(u)
        return True

    def _new_item(self, item: QueueItem, index: int | None = None) -> None:
        if index is None or index > len(self.items):
            index = len(self.items)
        self.items.insert(index, item)
        card = ItemCard(item)
        card.startRequested.connect(lambda it: self.start(it))
        card.cancelRequested.connect(self.cancel)
        card.removeRequested.connect(self.remove)
        card.trimRequested.connect(self.trim)
        card.openRequested.connect(lambda it: it.output_path and open_file(it.output_path))
        card.folderRequested.connect(lambda it: reveal_in_folder(it.output_path or ""))
        card.copyRequested.connect(lambda it: (QGuiApplication.clipboard().setText(it.url),
                                               self._offered_clip.add(it.url),
                                               self.toast.show_message("Link copied")))
        card.browserRequested.connect(lambda it: QDesktopServices.openUrl(QUrl(it.url)))
        card.fileRenamed.connect(lambda old, new: self.history.update_path(old, new, Path(new).stem))
        item.changed.connect(lambda: self._summary_timer.isActive() or self._summary_timer.start())
        self.cards[item.id] = card
        self.list_lay.insertWidget(index, card)
        self.queue_stack.setCurrentWidget(self.scroll)
        self._refresh_summary()
        QTimer.singleShot(60, lambda: self.scroll.ensureWidgetVisible(card))

    def add_url(self, url: str, fmt: str | None = None, quality: int | None = None,
                trim: tuple | None = None, title: str | None = None, normalize: bool | None = None,
                auto: bool = True) -> QueueItem | None:
        from .. import musiclinks
        if musiclinks.is_music_list(url):
            # Spotify / Apple Music / Deezer can't be downloaded directly: the Playlist Downloader reads the
            # song list and finds each song on YouTube Music
            self.show_tool("playlist")
            self.tool_pages["playlist"].load(url)
            return None
        item = QueueItem(url=url, fmt=fmt or self.fmt_seg.value() or "mp4",
                         normalize=self.norm_btn.isChecked() if normalize is None else bool(normalize),
                         title=title)
        item.quality = quality
        item.info_ok = False
        item.auto = auto
        if trim:
            item.trim_start, item.trim_end = trim
        self._new_item(item)
        self._fetch(item)
        return item

    def _fetch(self, item: QueueItem, flat_entry: bool = False) -> None:
        item.set_state("fetching", "Getting details…")
        url = item.url

        def err(msg):
            item.job = None
            item.error = msg
            item.set_state("error", "Couldn't read link")

        single = engine.video_in_playlist(url)
        item.job = submit(self.info_pool, lambda tok: engine.fetch_info(url, tok, single=single),
                          on_done=lambda info: self._got_info(item, info, flat_entry),
                          on_error=err, on_cancel=lambda: item.set_state("cancelled", "Cancelled"), parent=self)

    def _got_info(self, item: QueueItem, info: dict, flat_entry: bool) -> None:
        item.job = None
        if item not in self.items:
            return
        entries = engine.expand_entries(info)
        is_list = info.get("_type") in ("playlist", "multi_video")
        if is_list and not flat_entry:
            if not entries:
                item.error = "This playlist is empty or private."
                item.set_state("error", "Empty playlist")
                return
            name = info.get("title") or "this playlist"
            if len(entries) > 25:
                box = QMessageBox(self)
                box.setWindowTitle("Playlist")
                box.setText(f"“{name}” has {len(entries)} videos.")
                box.setInformativeText("Add them all, or just the first 25?")
                all_b = box.addButton(f"Add all {len(entries)}", QMessageBox.AcceptRole)
                some_b = box.addButton("Add first 25", QMessageBox.ActionRole)
                box.addButton("Cancel", QMessageBox.RejectRole)
                box.setDefaultButton(some_b)
                box.exec()
                if box.clickedButton() is some_b:
                    entries = entries[:25]
                elif box.clickedButton() is not all_b:
                    self._remove_now(item)
                    return
            self._add_entries(item, entries, name)
            return
        e = entries[0] if entries else info
        item.info_ok = True
        self._cookie_notice()
        item.title = e.get("title") or item.title
        item.duration = e.get("duration") or item.duration
        item.site = site_name(item.url, e.get("extractor_key"))
        item.source_height = engine.source_height(e)
        item.quality_choices = engine.quality_choices(e)
        if item.quality and item.source_height and item.quality >= item.source_height:
            item.quality = None
        item.thumb_url = engine.best_thumbnail(e)
        item.set_state("ready")
        if engine.video_in_playlist(item.url) and not flat_entry:
            pl = engine.playlist_url(item.url)
            if pl:
                self.toast.show_message("Added just this video. It's also part of a playlist.",
                                        "Add whole playlist", lambda: self.add_url(pl), ms=9000)
        if item.thumb_url:
            self._load_thumb(item)
        if settings.get("auto_start") and getattr(item, "auto", True):
            self.start(item)

    def _add_entries(self, item: QueueItem, entries: list[dict], name: str) -> None:
        """Replace a playlist placeholder with one ready-to-go item per video.
        Titles, lengths and thumbnails come from the playlist itself, so there's no
        slow per-video lookup - the details are fetched during the download."""
        idx = self.items.index(item)
        fmt, norm, q = item.fmt, item.normalize, item.quality
        self._remove_now(item)
        for n, e in enumerate(entries):
            it = QueueItem(url=e["url"], fmt=fmt, normalize=norm, title=e.get("title"))
            it.quality = q
            it.duration = e.get("duration")
            it.playlist = name
            it.site = site_name(it.url, e.get("extractor_key"))
            it.info_ok = True
            it.thumb_url = e.get("thumbnail")
            it.state, it.status = "ready", "Ready"
            self._new_item(it, idx + n)
            if it.thumb_url:
                self._load_thumb(it)
            if settings.get("auto_start"):
                self.start(it)
        self.toast.show_message(f"Added {len(entries)} videos from “{name}”")

    def add_songs(self, songs: list[dict], fmt: str, normalize: bool, name: str, own_folder: bool,
                  skipped: int = 0) -> None:
        """Songs from the Playlist Downloader: add them to the download list and start them."""
        folder = Path(settings.get("output_dir"))
        if settings.get("save_mode") == "ask":
            picked = QFileDialog.getExistingDirectory(self, f"Save {len(songs)} songs to…", self._last_ask_dir)
            if not picked:
                return
            self._last_ask_dir = picked
            folder = Path(picked)
        if own_folder and name:
            folder = folder / engine.safe_filename(name, 80)
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            QMessageBox.warning(self, "Playlist", f"Couldn't make the folder:\n{folder}\n\n{e}")
            return
        self.show_tool("download")
        for s in songs:
            it = QueueItem(url=s["url"], fmt=fmt, normalize=normalize, title=s["title"])
            it.duration = s.get("duration")
            it.playlist = name or None
            it.site = site_name(it.url)
            it.info_ok = True
            it.auto = False
            it.thumb_url = s.get("thumbnail")
            it.save_dir = str(folder)
            it.state, it.status = "ready", "Ready"
            self._new_item(it)
            if it.thumb_url:
                self._load_thumb(it)
            self.start(it, ask=False)
        msg = f"Downloading {len(songs)} song{'s' if len(songs) != 1 else ''}"
        if skipped:
            msg += f" ({skipped} not found, skipped)"
        self.toast.show_message(msg, "Open folder", lambda: open_folder(str(folder)), ms=8000)

    def _cookie_notice(self) -> None:
        browser = engine.take_cookie_warning()
        if not browser or getattr(self, "_cookie_notice_shown", False):
            return
        self._cookie_notice_shown = True
        name = {"chrome": "Chrome", "edge": "Edge", "brave": "Brave", "firefox": "Firefox"}.get(browser, browser)

        def stop_using():
            settings.set("cookies_browser", "none")
            self.toast.show_message("Logins turned off. You can change this in Settings.")

        self.toast.show_message(f"Couldn't read your {name} logins, so this was downloaded without them.",
                                "Stop trying", stop_using, ms=10000)

    def _load_thumb(self, item: QueueItem) -> None:
        url = item.thumb_url

        def work(tok):
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, context=ssl.create_default_context(), timeout=15) as r:
                return r.read()

        def done(data):
            item.thumb_bytes = data
            item.changed.emit()

        submit(self.misc_pool, work, on_done=done, on_error=lambda m: None, parent=self)

    def add_local(self, path: str) -> QueueItem:
        ext = Path(path).suffix.lower()
        default = self.fmt_seg.value() or "mp4"
        fmt = "mp3" if ext in AUDIO_EXT and default == "mp4" else default
        item = QueueItem(local_file=path, fmt=fmt, normalize=self.norm_btn.isChecked(), title=Path(path).stem)
        item.site = "On this PC"
        item.info_ok = True
        self._new_item(item)
        item.set_state("fetching", "Reading file…")

        def work(tok):
            info = engine.probe(path)
            thumb = None
            if info["has_video"]:
                out = cache_dir() / f"local_{item.id}_{int(time.time())}.jpg"
                if engine.frame_at(Path(path), (info["duration"] or 0) * 0.25, out, 180, tok):
                    thumb = out.read_bytes()
                    out.unlink(missing_ok=True)
            return info, thumb

        def done(res):
            info, thumb = res
            item.duration = info["duration"]
            item.source_height = info["height"]
            item.quality_choices = [h for h in engine.STANDARD_HEIGHTS if info["height"] and h < info["height"]]
            item.source_kind = "video" if info["has_video"] else "audio"
            if not info["has_video"] and item.fmt == "mp4":
                item.fmt = "mp3"
            item.thumb_bytes = thumb
            item.set_state("ready")

        def err(m):
            item.error = m
            item.set_state("error", "Can't read this file")

        submit(self.misc_pool, work, on_done=done, on_error=err, parent=self)
        return item

    def _open_local(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(
            self, "Choose video or audio files", str(Path.home()),
            "Media files (" + " ".join(f"*{e}" for e in sorted(MEDIA_EXT)) + ");;All files (*)")
        if files:
            self._go_page(0)
        for f in files:
            self.add_local(f)

    def _redownload(self, row) -> None:
        q = None
        if row.quality and row.quality.endswith("p"):
            try:
                q = int(row.quality[:-1])
            except ValueError:
                q = None
        trim = (row.trim_start, row.trim_end) if (row.trim_start is not None or row.trim_end is not None) else None
        if row.url and row.url.startswith("http"):
            self.add_url(row.url, fmt=row.fmt, quality=q, trim=trim, title=row.title, normalize=row.normalized)
        elif row.url and os.path.exists(row.url):
            it = self.add_local(row.url)
            it.fmt = row.fmt
            it.trim_start, it.trim_end = trim or (None, None)
        self._go_page(0)

    # ================================================================ drag & drop / clipboard
    def dragEnterEvent(self, e) -> None:
        if e.mimeData().hasUrls() or e.mimeData().hasText():
            e.acceptProposedAction()
            if self.current_key == "home" and any(u.isLocalFile() for u in e.mimeData().urls()):
                self.home.show_drop_hint(True)

    def dragLeaveEvent(self, e) -> None:
        self.home.show_drop_hint(False)
        super().dragLeaveEvent(e)

    def dropEvent(self, e) -> None:
        self.home.show_drop_hint(False)
        md = e.mimeData()
        files = [u.toLocalFile() for u in (md.urls() if md.hasUrls() else []) if u.isLocalFile()]
        files = [f for f in files if os.path.exists(f)]            # files and folders
        links = [u.toString() for u in (md.urls() if md.hasUrls() else []) if u.scheme() in ("http", "https")]
        if not links and not files and md.hasText():
            links = engine.extract_urls(md.text())
        e.acceptProposedAction()
        tool = self._current_tool()
        if tool is not None:
            # you picked this tool, so it gets the files - never redirect
            if files and hasattr(tool, "add_paths"):
                QTimer.singleShot(0, lambda: tool.add_paths(files))
            elif files:
                self.toast.show_message("This tool doesn't take files.")
            elif links:
                self.toast.show_message("Links are downloaded with the Media Downloader.", "Open it",
                                        lambda: (self.show_tool("download"), [self.add_url(u) for u in links]))
            return
        if files and self.current_key in ("home", "history"):
            QTimer.singleShot(0, lambda: self._route_files(fileops.expand_paths(files)))
            return
        if self.current_key not in ("download",):
            self.show_tool("download")
        handled = False
        if files:
            from .. import mediaops
            media = [f for f in fileops.expand_paths(files) if mediaops.kind_of(f) in ("video", "audio")]
            for f in media:
                self.add_local(f)
            others = len(fileops.expand_paths(files)) - len(media)
            if others:
                self.suggest_tool("download", [f for f in fileops.expand_paths(files)
                                               if mediaops.kind_of(f) == "image"])
            handled = True
        if md.hasUrls():
            for u in md.urls():
                if u.isLocalFile():
                    pass
                elif u.scheme() in ("http", "https"):
                    self._offered_clip.add(u.toString())
                    self.add_url(u.toString())
                    handled = True
        if not handled and md.hasText():
            self.add_from_text(md.text())
        self._go_page(0)
        e.acceptProposedAction()

    def changeEvent(self, e) -> None:
        super().changeEvent(e)
        if e.type() == QEvent.ActivationChange and self.isActiveWindow():
            QTimer.singleShot(120, self._check_clipboard)

    def _check_clipboard(self) -> None:
        urls = engine.extract_urls(QGuiApplication.clipboard().text() or "")
        if len(urls) != 1:
            return
        u = urls[0]
        if u in self._offered_clip or any(it.url == u for it in self.items) or u in self.url_box.text():
            return
        self._offered_clip.add(u)
        self._clip_url = u
        fm = self.clip_lbl.fontMetrics()
        self.clip_lbl.setText("You copied  " + fm.elidedText(u, Qt.ElideMiddle, 420))
        self.clip_bar.show()

    def _add_clip_offer(self) -> None:
        if self._clip_url:
            self.add_url(self._clip_url)
        self.clip_bar.hide()

    # ================================================================ processing
    def _output_target(self, item: QueueItem) -> Path:
        ext = engine.FORMATS[item.fmt]["ext"]
        if item.save_path:
            p = Path(item.save_path)
            return p if p.suffix.lower() == f".{ext}" else p.with_suffix(f".{ext}")
        folder = Path(item.save_dir or settings.get("output_dir"))
        name = engine.safe_filename(item.title)
        if item.trimmed:
            name += " (trimmed)"
        return folder / f"{name}.{ext}"

    def start(self, item: QueueItem, ask: bool = True) -> None:
        if item.busy or item.state == "waiting":
            return
        if not item.local_file and not getattr(item, "info_ok", True):
            self._fetch(item)          # retry reading the link first
            return
        item.save_path = None
        if settings.get("save_mode") == "ask" and ask and not item.save_dir:
            ext = engine.FORMATS[item.fmt]["ext"]
            name = engine.safe_filename(item.title) + (" (trimmed)" if item.trimmed else "") + f".{ext}"
            path, _ = QFileDialog.getSaveFileName(self, "Save as", str(Path(self._last_ask_dir) / name),
                                                  f"{ext.upper()} file (*.{ext})")
            if not path:
                return
            self._last_ask_dir = str(Path(path).parent)
            item.save_path = path
        item.error = None
        item.set_state("waiting", "Waiting for a free slot…", 0)
        self._schedule()

    def start_all(self) -> None:
        todo = [it for it in self.items if it.state in ("ready", "error", "cancelled")]
        if not todo:
            return
        folder = None
        if settings.get("save_mode") == "ask":
            folder = QFileDialog.getExistingDirectory(self, f"Save {len(todo)} files to…", self._last_ask_dir)
            if not folder:
                return
            self._last_ask_dir = folder
        for it in todo:
            it.save_dir = folder
            self.start(it, ask=False)

    def _running(self) -> int:
        return sum(1 for it in self.items if it.state in ("downloading", "converting"))

    def _schedule(self) -> None:
        limit = settings.get("concurrency")
        for it in self.items:
            if self._running() >= limit:
                break
            if it.state == "waiting":
                self._run(it)
        self._refresh_summary()

    def _run(self, item: QueueItem) -> None:
        item.set_state("downloading", "Starting…", -1)
        dst = self._output_target(item)
        reuse = item.source_reusable()
        src_existing = item.source_path
        url, kind, quality, fmt = item.url, item.kind, item.quality, item.fmt
        trim_s, trim_e, norm, title = item.trim_start, item.trim_end, item.normalize, item.title

        def work(progress, tok):
            if reuse and src_existing:
                src = Path(src_existing)
                src_kind, src_q = item.source_kind, item.source_quality
            else:
                src = engine.download_source(url, kind, quality, lambda f, t: progress(f, "dl|" + t), tok)
                src_kind, src_q = kind, quality
            progress(-1, "cv|Preparing…")
            info = engine.probe(src)
            out = engine.export(src, dst, fmt, trim_s, trim_e, norm, quality,
                                lambda f, t: progress(f, "cv|" + t), tok, title=title, info=info)
            return {"src": str(src), "src_kind": src_kind, "src_q": src_q, "out": str(out),
                    "dur": info["duration"]}

        def prog(f, text):
            phase, _, msg = text.partition("|")
            item.progress = f
            item.set_state("downloading" if phase == "dl" else "converting", msg or None)

        def done(res):
            item.job = None
            item.source_path = res["src"]
            if not item.local_file:
                item.source_kind = res["src_kind"]
                item.source_quality = res["src_q"]
            if not item.duration and res.get("dur"):
                item.duration = res["dur"]
            item.output_path = res["out"]
            self._cookie_notice()
            size = os.path.getsize(item.output_path) if os.path.exists(item.output_path) else 0
            folder = Path(item.output_path).parent.name
            item.set_state("done", f"Saved  ·  {engine.human_size(size)}  ·  {folder}", 1.0)
            qlabel = "" if fmt != "mp4" else (f"{quality}p" if quality else
                                               (f"{item.source_height}p" if item.source_height else "Source"))
            self.history.add(title=item.title, url=item.url or (item.local_file or ""), fmt=fmt, quality=qlabel,
                             trim_start=trim_s, trim_end=trim_e, normalized=int(norm), path=item.output_path,
                             size=size, duration=item.duration, site=item.site)
            QApplication.alert(self)
            if settings.get("open_folder_when_done"):
                reveal_in_folder(item.output_path)
            self._schedule()

        def err(msg):
            item.job = None
            item.error = msg
            item.set_state("error", progress=0)
            self._schedule()

        def cancelled():
            item.job = None
            item.set_state("cancelled", "Cancelled", 0)
            self._schedule()

        item.job = submit(self.job_pool, work, on_progress=prog, on_done=done, on_error=err,
                          on_cancel=cancelled, parent=self)

    def cancel(self, item: QueueItem) -> None:
        if item.state == "waiting":
            item.set_state("cancelled", "Cancelled", 0)
        elif item.job:
            item.job.cancel()
        self._refresh_summary()

    def _remove_now(self, item: QueueItem) -> int:
        if item.job:
            item.job.cancel()
            item.job = None
        idx = self.items.index(item) if item in self.items else len(self.items)
        if item in self.items:
            self.items.remove(item)
        card = self.cards.pop(item.id, None)
        if card:
            card.setParent(None)
            card.deleteLater()
        if not self.items:
            self.queue_stack.setCurrentWidget(self.empty)
        self._refresh_summary()
        return idx

    def remove(self, item: QueueItem) -> None:
        was_busy = item.busy or item.state == "waiting"
        idx = self._remove_now(item)
        if was_busy:
            item.state, item.status = "cancelled", "Cancelled"
        self._schedule()
        name = item.title if len(item.title) < 40 else item.title[:38] + "…"
        self.toast.show_message(f"Removed “{name}”", "Undo", lambda: self._restore([(idx, item)]))

    def _restore(self, entries: list[tuple[int, QueueItem]]) -> None:
        for idx, it in sorted(entries, key=lambda e: e[0]):
            self._new_item(it, idx)
            it.changed.emit()

    def clear_all(self) -> None:
        taken = [(self.items.index(i), i) for i in list(self.items)]
        for _, it in taken:
            was_busy = it.busy or it.state == "waiting"
            self._remove_now(it)
            if was_busy:
                it.state, it.status = "cancelled", "Cancelled"
        self._schedule()
        if taken:
            self.toast.show_message(f"Cleared {len(taken)} item{'s' if len(taken) != 1 else ''}", "Undo",
                                    lambda: self._restore(taken))

    def clear_finished(self) -> None:
        done = [(self.items.index(i), i) for i in self.items if i.state == "done"]
        for _, it in done:
            self._remove_now(it)
        if done:
            self.toast.show_message(f"Cleared {len(done)} finished item{'s' if len(done) != 1 else ''}",
                                    "Undo", lambda: self._restore(done))

    # ================================================================ trim
    def trim(self, item: QueueItem) -> None:
        if item.busy:
            return
        have = item.source_path and os.path.exists(item.source_path) and (
            item.local_file or item.kind == "audio" or item.source_kind == "video")
        if have:
            self._open_trim(item)
            return
        prev_state = item.state if item.state not in ("error", "cancelled", "done") else "ready"
        item.set_state("preparing", "Getting a preview ready…", -1)
        url, kind, quality = item.url, item.kind, item.quality

        def prog(f, text):
            item.progress = f
            item.set_state("preparing", f"Preview  ·  {text}")

        def done(path):
            item.job = None
            item.source_path, item.source_kind, item.source_quality = path, kind, quality
            item.set_state(prev_state, progress=0)
            self._open_trim(item)

        def err(msg):
            item.job = None
            item.error = msg
            item.set_state("error", progress=0)

        item.job = submit(self.job_pool, lambda p, tok: str(engine.download_source(url, kind, quality, p, tok)),
                          on_progress=prog, on_done=done, on_error=err,
                          on_cancel=lambda: item.set_state(prev_state, progress=0), parent=self)

    def _open_trim(self, item: QueueItem) -> None:
        try:
            dlg = TrimDialog(item.source_path, item.title, item.trim_start, item.trim_end,
                             audio_only=(item.kind == "audio"), thumb=item.thumb_bytes, parent=self,
                             help_mode=self.help)
        except Exception as e:  # noqa
            QMessageBox.warning(self, "Can't open the trim editor", str(e))
            return
        if not item.duration:
            item.duration = dlg.duration
        if dlg.exec():
            item.trim_start, item.trim_end = dlg.result_range()
            if item.state == "done":
                item.set_state("ready", progress=0)
            else:
                item.changed.emit()

    # ================================================================ misc
    def _open_save_folder(self) -> None:
        open_folder(settings.get("output_dir"))

    def _refresh_save_label(self) -> None:
        if settings.get("save_mode") == "ask":
            self.folder_btn.setText("Asks where to save")
            self.folder_btn.setToolTip("Change in Settings")
        else:
            d = Path(settings.get("output_dir"))
            parts = d.parts[-2:] if len(d.parts) >= 2 else d.parts
            self.folder_btn.setText("  ›  ".join(parts))
            self.folder_btn.setToolTip(str(d))

    def open_settings(self, page: str = "") -> None:
        dlg = SettingsDialog(self, page)
        self.help.attach(dlg)
        dlg.exec()                                 # settings save as they change
        self._refresh_save_label()
        self.norm_btn.setChecked(settings.get("normalize"))
        self.fmt_seg.set_value(settings.get("default_format"))
        self._schedule()

    def _refresh_summary(self) -> None:
        running = [i for i in self.items if i.state in ("downloading", "converting")]
        waiting = sum(1 for i in self.items if i.state == "waiting")
        ready = sum(1 for i in self.items if i.state in ("ready", "error", "cancelled"))
        done = sum(1 for i in self.items if i.state == "done")
        bits = []
        if running:
            bits.append(f"{len(running)} working")
        if waiting:
            bits.append(f"{waiting} waiting")
        self.summary.setText("  ·  ".join(bits))
        self.all_btn.setVisible(ready >= 2)
        self.all_btn.setText(f"Download all  {ready}")
        self.clear_btn.setVisible(done > 0)
        self.clearall_btn.setVisible(len(self.items) > 0)
        self._refresh_activity()

    def _refresh_activity(self) -> None:
        """Overall progress in the window title (shows on the taskbar) and 'working' badges on tiles."""
        if not hasattr(self, "home"):
            return
        fr = [max(0.0, i.progress) for i in self.items if i.state in ("downloading", "converting")]
        fr += [0.0] * sum(1 for i in self.items if i.state == "waiting")
        self.home.set_status("download", f"{len(fr)} working" if fr else "")
        for k, t in self.tool_pages.items():
            if hasattr(t, "busy_count") and k not in ("download", "history"):
                n = t.busy_count()
                self.home.set_status(k, ("Recording" if k == "record" else f"{n} working") if n else "")
                fr += t.overall_progress() or ([0.0] * n)
        names = {t[0]: t[1] for t in TOOLS}
        names["history"] = "History"
        base = APP_NAME if self.current_key == "home" else f"{names.get(self.current_key, '')} · {APP_NAME}"
        if fr:
            self.setWindowTitle(f"{int(sum(fr) / len(fr) * 100)}% · {base}")
        else:
            self.setWindowTitle(base)
