"""Settings and first-run tool setup dialogs."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QComboBox, QDialog, QFileDialog, QFormLayout,
                               QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QProgressBar,
                               QPushButton, QRadioButton, QScrollArea, QSlider, QSpinBox, QVBoxLayout,
                               QWidget)

from .. import APP_NAME, __version__, tools, updater
from ..engine import human_size
from ..paths import IS_WIN, cache_size_bytes, clear_cache
from ..settings import settings
from ..workers import make_pool, submit


class SettingsDialog(QDialog):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Settings")
        self.resize(660, 760)
        self.pool = make_pool(2)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 12)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(30, 18, 30, 18)
        lay.setSpacing(6)
        ttl = QLabel("Settings")
        ttl.setObjectName("title")
        lay.addWidget(ttl)
        scroll.setWidget(body)
        outer.addWidget(scroll, 1)

        # --- saving
        g = QGroupBox("Saving files")
        f = QVBoxLayout(g)
        f.setSpacing(10)
        self.r_fixed = QRadioButton("Save to a folder automatically")
        self.r_ask = QRadioButton("Ask where to save each time")
        grp = QButtonGroup(self)
        grp.addButton(self.r_fixed)
        grp.addButton(self.r_ask)
        (self.r_ask if settings.get("save_mode") == "ask" else self.r_fixed).setChecked(True)
        f.addWidget(self.r_fixed)
        row = QHBoxLayout()
        row.setContentsMargins(24, 0, 0, 0)
        self.folder = QLineEdit(settings.get("output_dir"))
        browse = QPushButton("Browse…")
        browse.clicked.connect(self._browse)
        row.addWidget(self.folder, 1)
        row.addWidget(browse)
        f.addLayout(row)
        f.addWidget(self.r_ask)
        self.open_done = QCheckBox("Open the folder when a download finishes")
        self.open_done.setChecked(settings.get("open_folder_when_done"))
        f.addWidget(self.open_done)
        lay.addWidget(g)

        # --- defaults
        g = QGroupBox("Defaults for new links")
        form = QFormLayout(g)
        form.setHorizontalSpacing(20)
        form.setVerticalSpacing(12)
        form.setLabelAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.def_fmt = QComboBox()
        for k, label in (("mp4", "MP4 video"), ("mp3", "MP3 audio"), ("wav", "WAV audio")):
            self.def_fmt.addItem(label, k)
        self.def_fmt.setCurrentIndex(max(0, self.def_fmt.findData(settings.get("default_format"))))
        form.addRow("Format", self.def_fmt)
        self.def_norm = QCheckBox("Normalise volume")
        self.def_norm.setChecked(settings.get("normalize"))
        form.addRow("", self.def_norm)
        self.target = QComboBox()
        for v, label in ((-14, "−14 LUFS  (loud – streaming level)"), (-16, "−16 LUFS  (recommended)"),
                         (-20, "−20 LUFS  (quieter)"), (-23, "−23 LUFS  (broadcast standard)")):
            self.target.addItem(label, v)
        self.target.setCurrentIndex(max(0, self.target.findData(settings.get("loudness_target"))))
        form.addRow("Normalise to", self.target)
        self.auto = QCheckBox("Start downloading as soon as a link is added")
        self.auto.setChecked(settings.get("auto_start"))
        form.addRow("", self.auto)
        lay.addWidget(g)

        # --- quality
        g = QGroupBox("Quality")
        form = QFormLayout(g)
        form.setHorizontalSpacing(20)
        form.setVerticalSpacing(12)
        form.setLabelAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        crf_row = QHBoxLayout()
        crf_row.addWidget(QLabel("Smaller file"))
        self.crf = QSlider(Qt.Horizontal)
        self.crf.setRange(16, 28)
        self.crf.setInvertedAppearance(True)
        self.crf.setValue(settings.get("video_crf"))
        crf_row.addWidget(self.crf, 1)
        crf_row.addWidget(QLabel("Better quality"))
        form.addRow("Video (H.264)", crf_row)
        self.preset = QComboBox()
        for p, label in (("ultrafast", "Fastest"), ("veryfast", "Fast (recommended)"),
                         ("medium", "Balanced"), ("slow", "Slow – smallest files")):
            self.preset.addItem(label, p)
        self.preset.setCurrentIndex(max(0, self.preset.findData(settings.get("video_preset"))))
        form.addRow("Encoding speed", self.preset)
        from ..engine import HW_NAMES
        hw = settings.get("hw_encoder")
        self.hw = QCheckBox("Use the graphics card to convert video (much faster)")
        self.hw.setChecked(settings.get("hw_encode"))
        self.hw.setEnabled(bool(hw))
        if not hw:
            self.hw.setText("Graphics-card conversion isn't available on this PC")
        form.addRow("", self.hw)
        if hw:
            found = QLabel(f"Found: {HW_NAMES.get(hw, hw)}")
            found.setProperty("muted", True)
            form.addRow("", found)
        self.mp3 = QComboBox()
        for b in ("128k", "192k", "256k", "320k"):
            self.mp3.addItem(b.replace("k", " kbps"), b)
        self.mp3.setCurrentIndex(max(0, self.mp3.findData(settings.get("mp3_bitrate"))))
        form.addRow("MP3 bitrate", self.mp3)
        self.wav = QComboBox()
        self.wav.addItem("44.1 kHz (CD)", 44100)
        self.wav.addItem("48 kHz (video / AV desks)", 48000)
        self.wav.setCurrentIndex(max(0, self.wav.findData(settings.get("wav_rate"))))
        form.addRow("WAV sample rate", self.wav)
        self.conc = QComboBox()
        for n in range(1, 5):
            self.conc.addItem(f"{n}" + ("  (recommended)" if n == 2 else ""), n)
        self.conc.setCurrentIndex(max(0, self.conc.findData(settings.get("concurrency"))))
        form.addRow("Downloads at once", self.conc)
        self.scale = QComboBox()
        for v, label in (("0.8", "Compact (80%)"), ("0.9", "Smaller (90%, default)"), ("1.0", "Normal (100%)"),
                         ("1.1", "Larger (110%)"), ("1.25", "Largest (125%)")):
            self.scale.addItem(label, v)
        self.scale.setCurrentIndex(max(0, self.scale.findData(str(settings.get("ui_scale")))))
        form.addRow("Interface size", self.scale)
        sc_note = QLabel("Applies the next time the Toolkit opens.")
        sc_note.setProperty("muted", True)
        form.addRow("", sc_note)
        lay.addWidget(g)

        # --- network
        g = QGroupBox("Logins && network")
        form = QFormLayout(g)
        form.setHorizontalSpacing(20)
        form.setVerticalSpacing(12)
        form.setLabelAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.cookies = QComboBox()
        for k, label in (("none", "Don't use (best for YouTube)"), ("firefox", "Firefox (recommended for logins)"),
                         ("edge", "Microsoft Edge (close it first)"), ("chrome", "Google Chrome (often blocked)"),
                         ("brave", "Brave"), ("file", "cookies.txt file…")):
            self.cookies.addItem(label, k)
        self.cookies.setCurrentIndex(max(0, self.cookies.findData(settings.get("cookies_browser"))))
        form.addRow("Use logins from", self.cookies)
        cf_row = QHBoxLayout()
        self.cookie_file = QLineEdit(settings.get("cookies_file"))
        self.cookie_file.setPlaceholderText("Path to cookies.txt")
        cfb = QPushButton("Browse…")
        cfb.clicked.connect(self._browse_cookies)
        cf_row.addWidget(self.cookie_file, 1)
        cf_row.addWidget(cfb)
        form.addRow("", cf_row)
        note = QLabel("Instagram, Facebook and some YouTube videos need you to be logged in. "
                      "Only needed for Instagram, Facebook or age-restricted videos. Chrome and Edge lock "
                      "their logins, so Firefox works best. Log in to the site in Firefox once, then pick it here. "
                      "If reading logins fails, the app tries again without them.")
        note.setWordWrap(True)
        note.setProperty("muted", True)
        form.addRow("", note)
        self.certs = QCheckBox("Use Windows certificates (fixes errors behind school or work web filters)")
        self.certs.setChecked(settings.get("windows_certs"))
        form.addRow("", self.certs)
        lay.addWidget(g)

        # --- tools
        g = QGroupBox("Download engine & tools")
        v = QVBoxLayout(g)
        v.setSpacing(12)
        self.ver = QLabel("Checking versions…")
        self.ver.setProperty("muted", True)
        self.ver.setTextInteractionFlags(Qt.TextSelectableByMouse)
        v.addWidget(self.ver)
        row = QHBoxLayout()
        self.upd = QPushButton("Update download engine")
        self.upd.setToolTip("Sites change often. If downloads start failing, update first.")
        self.upd.clicked.connect(self._update)
        row.addWidget(self.upd)
        rep = QPushButton("Install / repair tools…")
        rep.clicked.connect(self._repair)
        rep.setEnabled(IS_WIN)
        row.addWidget(rep)
        row.addStretch(1)
        v.addLayout(row)
        row = QHBoxLayout()
        self.cache_lbl = QLabel()
        self.cache_lbl.setProperty("muted", True)
        row.addWidget(self.cache_lbl)
        row.addStretch(1)
        cc = QPushButton("Clear cache")
        cc.clicked.connect(self._clear_cache)
        row.addWidget(cc)
        v.addLayout(row)
        lay.addWidget(g)

        # --- updates
        g = QGroupBox("Updates")
        v = QVBoxLayout(g)
        v.setSpacing(10)
        src = updater.repo_url()
        info = QLabel(f"{APP_NAME} {__version__}. New versions come from "
                      + (f'<a href="{src}">{src.replace("https://", "")}</a>' if src else "GitHub")
                      + f". They download in the background and install when you close {APP_NAME}.")
        info.setWordWrap(True)
        info.setOpenExternalLinks(True)
        info.setProperty("muted", True)
        v.addWidget(info)
        self.auto_upd = QCheckBox("Check for updates automatically")
        self.auto_upd.setChecked(settings.get("auto_update"))
        v.addWidget(self.auto_upd)
        row = QHBoxLayout()
        self.upd_lbl = QLabel("")
        self.upd_lbl.setProperty("muted", True)
        self.upd_lbl.setWordWrap(True)
        row.addWidget(self.upd_lbl, 1)
        self.chk = QPushButton("Check now")
        self.chk.clicked.connect(self._check_updates)
        row.addWidget(self.chk)
        v.addLayout(row)
        lay.addWidget(g)
        lay.addStretch(1)

        btns = QHBoxLayout()
        btns.setContentsMargins(30, 6, 30, 4)
        btns.setSpacing(10)
        btns.addStretch(1)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        save = QPushButton("Save")
        save.setObjectName("primary")
        save.clicked.connect(self._save)
        btns.addWidget(cancel)
        btns.addWidget(save)
        outer.addLayout(btns)

        self._refresh_cache()
        self._load_versions()

    def _load_versions(self) -> None:
        submit(self.pool, lambda tok: tools.versions(), on_done=self._show_versions,
               on_error=lambda m: self.ver.setText(m), parent=self)

    def _show_versions(self, v: dict) -> None:
        self.ver.setText(f"yt-dlp {v.get('yt-dlp')}   ·   ffmpeg {v.get('ffmpeg')}   ·   "
                         f"deno {v.get('deno', '').split(' (')[0]}")

    def _refresh_cache(self) -> None:
        self.cache_lbl.setText(f"Cached downloads (used for re-trimming): {human_size(cache_size_bytes())}")

    def _clear_cache(self) -> None:
        clear_cache()
        self._refresh_cache()

    def _browse(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Choose save folder", self.folder.text())
        if d:
            self.folder.setText(d)
            self.r_fixed.setChecked(True)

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
            self.upd.setText("Update download engine")
            QMessageBox.information(self, "Update", text or "Done")
            self._load_versions()

        def err(m):
            self.upd.setEnabled(True)
            self.upd.setText("Update download engine")
            QMessageBox.warning(self, "Update failed", m)

        submit(self.pool, lambda tok: tools.update_ytdlp(), on_done=done, on_error=err, parent=self)

    def _check_updates(self) -> None:
        self.chk.setEnabled(False)
        self.upd_lbl.setText("Checking…")

        def done(m):
            self.chk.setEnabled(True)
            if m is None:
                self.upd_lbl.setText(f"You're up to date ({__version__}).")
                return
            hub = self.parent()
            waiting = updater.pending()
            if waiting and not updater.is_newer(m["version"], waiting["version"]):
                self.upd_lbl.setText(f"Version {waiting['version']} is downloaded. It installs when you close "
                                     f"{APP_NAME}.")
                return
            if not updater.can_self_update():
                self.upd_lbl.setText(f"Version {m['version']} is available on GitHub.")
                return
            self.upd_lbl.setText(f"Version {m['version']} is downloading. It installs when you close {APP_NAME}.")
            if hasattr(hub, "start_update_download"):
                hub.start_update_download(m)

        def err(msg):
            self.chk.setEnabled(True)
            self.upd_lbl.setText(msg)

        submit(self.pool, lambda tok: updater.check(), on_done=done, on_error=err, parent=self)

    def _repair(self) -> None:
        SetupDialog(self, force=True).exec()
        self._load_versions()

    def _save(self) -> None:
        settings.set("save_mode", "ask" if self.r_ask.isChecked() else "fixed")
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
        self.accept()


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
            self.step.setText("All set!")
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
            QMessageBox.information(self, "All set", "The tools are installed. You're ready to go!")
            self.accept()
        else:
            self.step.setText(f"Installed: {', '.join(got) or 'nothing recognised'}. Still missing: "
                              f"{', '.join(missing)}")

    def _cancel(self) -> None:
        if self.job:
            self.job.cancel()
        self.reject()
