"""Screen & Webcam Recorder."""
from __future__ import annotations

import os
import time
from pathlib import Path

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtGui import QGuiApplication, QPixmap
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QFrame, QHBoxLayout, QLabel, QPushButton,
                               QToolButton, QVBoxLayout, QWidget)

from ... import engine, polish, recorder
from ...mediaops import hw_encoder, work_dir
from ...paths import IS_WIN
from ...settings import settings
from ...workers import make_pool, submit
from .. import icons
from ..helpmode import set_help
from ..jobtool import Job, JobCard, folder_link, replace_output
from ..theme import DANGER, MUTED
from ..widgets import Segmented
from .common import check, combo, label, pair, row


class StopPill(QWidget):
    """Small always-on-top bar with the timer and a Stop button while recording."""

    def __init__(self, on_stop) -> None:
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        box = QFrame(self)
        box.setStyleSheet("QFrame { background: rgba(20,22,27,235); border-radius: 18px; }")
        lay = QHBoxLayout(box)
        lay.setContentsMargins(14, 6, 6, 6)
        lay.setSpacing(10)
        dot = QLabel()
        dot.setPixmap(icons.pixmap("record", DANGER, 16))
        lay.addWidget(dot)
        self.time = QLabel("0:00")
        self.time.setStyleSheet("color: white; font-weight: 600; font-family: Consolas, monospace;")
        lay.addWidget(self.time)
        stop = QPushButton("Stop")
        stop.setObjectName("primary")
        stop.setIcon(icons.icon("stop", "#ffffff", 12))
        stop.setStyleSheet("QPushButton { background: #ff6b6b; border-radius: 13px; min-height: 26px; padding: 0 12px; }")
        stop.clicked.connect(on_stop)
        lay.addWidget(stop)
        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(box)
        self.adjustSize()
        scr = QGuiApplication.primaryScreen().availableGeometry()
        self.move(scr.center().x() - self.width() // 2, scr.top() + 12)
        self._drag = None

    def mousePressEvent(self, e) -> None:
        self._drag = e.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, e) -> None:
        if self._drag is not None:
            self.move(e.globalPosition().toPoint() - self._drag)


class Preview(QFrame):
    """Live preview of what will be recorded: screen/window snapshots, plus the webcam if chosen."""

    W, H = 480, 270

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("preview")
        self.setStyleSheet("QFrame#preview { background: #0b0d10; border-radius: 12px; }")
        self.setFixedSize(self.W, self.H)
        self.img = QLabel(self)
        self.img.setGeometry(0, 0, self.W, self.H)
        self.img.setAlignment(Qt.AlignCenter)
        self.img.setStyleSheet("color: #5d6470;")
        self.cam = None
        self.camera = None
        self.session = None
        if IS_WIN:
            try:
                from PySide6.QtMultimediaWidgets import QVideoWidget
                self.cam = QVideoWidget(self)
                self.cam.hide()
            except Exception:
                self.cam = None
        self.badge = QLabel("Preview", self)
        self.badge.setStyleSheet("background: rgba(0,0,0,150); color: #c9ced8; border-radius: 6px; "
                                 "padding: 2px 8px; font-size: 8.5pt;")
        self.badge.adjustSize()
        self.badge.move(10, 10)

    def show_pixmap(self, pm) -> None:
        if pm is None or pm.isNull():
            return
        # screen grabs on scaled displays (125%/150%) carry a pixel ratio, which made the preview
        # come out small - scale in real pixels so it fills the box
        dpr = self.devicePixelRatioF() or 1.0
        pm = QPixmap(pm)
        pm.setDevicePixelRatio(1.0)
        fitted = pm.scaled(int(self.W * dpr), int(self.H * dpr), Qt.KeepAspectRatio, Qt.SmoothTransformation)
        fitted.setDevicePixelRatio(dpr)
        self.img.setPixmap(fitted)

    def show_text(self, text: str) -> None:
        self.img.setPixmap(QPixmap())
        self.img.setText(text)

    def set_camera(self, name: str | None, mode: str) -> None:
        """mode: 'off', 'full' (webcam only) or 'corner' (screen + webcam)."""
        if self.cam is None:
            return
        if mode == "off" or not name:
            self.stop_camera()
            return
        try:
            from PySide6.QtMultimedia import QCamera, QMediaCaptureSession, QMediaDevices
            if self.camera is None or getattr(self, "_cam_name", None) != name:
                self.stop_camera()
                devs = QMediaDevices.videoInputs()
                dev = next((d for d in devs if d.description() == name), devs[0] if devs else None)
                if dev is None:
                    return
                self.camera = QCamera(dev)
                self.session = QMediaCaptureSession()
                self.session.setCamera(self.camera)
                self.session.setVideoOutput(self.cam)
                self.camera.start()
                self._cam_name = name
            if mode == "full":
                self.cam.setGeometry(0, 0, self.W, self.H)
            else:
                w, h = int(self.W * 0.3), int(self.H * 0.3)
                self.cam.setGeometry(self.W - w - 8, self.H - h - 8, w, h)
            self.cam.show()
            self.badge.raise_()
        except Exception:
            self.stop_camera()

    def stop_camera(self) -> None:
        """Release the webcam (ffmpeg needs it to itself while recording)."""
        if self.camera is not None:
            try:
                self.camera.stop()
            except Exception:
                pass
        self.camera = None
        self.session = None
        self._cam_name = None
        if self.cam is not None:
            self.cam.hide()


def _find_window(title: str) -> int:
    if not IS_WIN or not title:
        return 0
    try:
        import ctypes
        return int(ctypes.windll.user32.FindWindowW(None, title) or 0)
    except Exception:
        return 0


class RecorderTool(QWidget):
    key = "record"
    title = "Screen Recorder"

    def __init__(self, hub) -> None:
        super().__init__()
        self.hub = hub
        self.pool = make_pool(2)
        self.rec: recorder.Recording | None = None
        self.mkv: Path | None = None
        self.pill: StopPill | None = None
        self.count = 0
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(16)

        panel = QFrame()
        panel.setObjectName("card")
        ph = QHBoxLayout(panel)
        self._ph = ph                               # turns vertical on a narrow window (preview below)
        ph.setContentsMargins(20, 18, 20, 18)
        ph.setSpacing(24)
        left = QWidget()
        pv = QVBoxLayout(left)
        pv.setContentsMargins(0, 0, 0, 0)
        pv.setSpacing(14)
        ph.addWidget(left, 1)
        pcol = QVBoxLayout()
        pcol.setSpacing(6)
        self.preview = Preview()
        set_help(self.preview, "Preview", "Shows what will be recorded with the settings you've picked. "
                                          "It updates every second.")
        pcol.addWidget(self.preview)
        self.preview_note = QLabel("")
        self.preview_note.setProperty("muted", True)
        self.preview_note.setStyleSheet("font-size: 9pt;")
        pcol.addWidget(self.preview_note)
        pcol.addStretch(1)
        ph.addLayout(pcol)
        self.source = Segmented([("screen", "Screen"), ("window", "Window"), ("webcam", "Webcam"),
                                 ("both", "Screen + webcam")], settings.raw().value("rec_source", "screen"))
        self.source.changed.connect(lambda k: (settings.set("rec_source", k), self._sync(),
                                               self._refresh_preview(force=True)))
        set_help(self.source, "What to record", "Screen: a whole monitor. Window: just one app. Webcam: the camera. "
                                                "Screen + webcam: your screen with the camera in the corner.")
        pv.addLayout(row(self.source))

        self.screen = QComboBox()
        self.screen.setMinimumWidth(240)
        self.win_combo = QComboBox()
        self.win_combo.setMinimumWidth(320)
        self.win_refresh = QToolButton()
        self.win_refresh.setObjectName("small")
        self.win_refresh.setIcon(icons.icon("retry", MUTED, 16))
        self.win_refresh.setToolTip("Refresh the window list")
        self.win_refresh.clicked.connect(self._load_windows)
        self.camera = QComboBox()
        self.camera.setMinimumWidth(240)
        self.mic = QComboBox()
        self.mic.setMinimumWidth(260)
        set_help(self.mic, "Sound", "Pick a microphone to record your voice. To record the PC's own sound, pick "
                                    "'Stereo Mix' if your PC has it (it may need enabling in Windows Sound "
                                    "settings).")
        self.fps = combo([(30, "30 fps"), (60, "60 fps (smoother, bigger)")], "rec_fps", 30, 140)
        self.cursor = check("Show mouse pointer", "rec_cursor", True)
        self.hide = check("Hide this window while recording", "rec_hide", True, "Hide window",
                          "Minimises the toolkit when you start, so it isn't in the way. A small Stop bar stays "
                          "on top (it won't appear in the recording).")
        self.screen_w = QWidget()
        self.screen_w.setLayout(row(pair("Screen", self.screen)))
        self.win_combo_w = QWidget()
        self.win_combo_w.setLayout(row(pair("Window", self.win_combo), self.win_refresh))
        self.camera_w = QWidget()
        self.camera_w.setLayout(row(pair("Camera", self.camera)))
        pv.addWidget(self.screen_w)
        pv.addWidget(self.win_combo_w)
        pv.addWidget(self.camera_w)
        pv.addLayout(row(pair("Sound", self.mic), pair("Frame rate", self.fps)))
        pv.addLayout(row(self.cursor, self.hide))
        # polish: smooth zooms that follow your clicks + an optional framed look
        self.zoom = combo([("off", "Off"), ("gentle", "Gentle (1.5×)"), ("strong", "Strong (2×)")],
                          "rec_zoom", "gentle", 150)
        set_help(self.zoom, "Smooth zoom", "After recording, a smooth virtual camera zooms in where you work, "
                                           "glides after your mouse (always keeping it in view, even with fast "
                                           "clicks) and eases back out. Clicks get a soft ring. Your clicks are "
                                           "always noted, so you can add or change this later with Redo.")
        self.frame = combo([("none", "Plain"), ("blue", "Framed · Blue"), ("dark", "Framed · Dark"),
                            ("light", "Framed · Light"), ("sunset", "Framed · Sunset")], "rec_frame", "none", 180)
        set_help(self.frame, "Style", "Framed puts your screen on a background with rounded corners and a soft "
                                      "shadow. The window swings in with a 3-D perspective at the start and "
                                      "leans gently as the camera moves.")
        self.out_size = combo([("same", "Same as screen"), ("1440", "1440p (sharper zooms)"),
                               ("2160", "4K (sharpest, slower)")], "rec_out", "same", 170)
        set_help(self.out_size, "Export size", "Makes the finished video bigger with high-quality resampling and "
                                               "gentle sharpening, so zoomed-in text stays crisp. 4K takes about "
                                               "four times longer to make.")
        self.polish_w = QWidget()
        self.polish_w.setLayout(row(pair("Smooth zoom", self.zoom), pair("Style", self.frame),
                                    pair("Export", self.out_size)))
        pv.addWidget(self.polish_w)

        go = QHBoxLayout()
        self.rec_btn = QPushButton("  Start recording")
        self.rec_btn.setIcon(icons.icon("record", "#ffffff", 18))
        self.rec_btn.setIconSize(QSize(18, 18))
        self.rec_btn.setMinimumHeight(46)
        self.rec_btn.setMinimumWidth(200)
        self.rec_btn.setCursor(Qt.PointingHandCursor)
        self.rec_btn.setStyleSheet("QPushButton { background: #e5484d; color: white; font-weight: 600; "
                                   "border-radius: 12px; font-size: 10.5pt; } QPushButton:hover { background: #f05b60; }")
        self.rec_btn.clicked.connect(self.toggle)
        set_help(self.rec_btn, "Record", "Starts after a 3-second countdown. Press again (or the floating Stop "
                                         "button) to finish. The video is saved as an MP4.")
        go.addWidget(self.rec_btn)
        go.addSpacing(16)
        go.addWidget(folder_link())                   # where it's saved (same as every tool)
        go.addSpacing(8)
        self.status = QLabel("")
        self.status.setStyleSheet("font-size: 12pt; font-weight: 600; font-family: Consolas, monospace;")
        go.addWidget(self.status)
        go.addStretch(1)
        pv.addLayout(go)
        self.note = QLabel()
        self.note.setProperty("muted", True)
        self.note.setWordWrap(True)
        pv.addWidget(self.note)
        lay.addWidget(panel)

        self.results = QVBoxLayout()
        self.results.setSpacing(10)
        rhead = QHBoxLayout()
        self.rec_title = QLabel("Recordings")
        self.rec_title.setObjectName("h2")
        rhead.addWidget(self.rec_title)
        rhead.addStretch(1)
        self.clear_btn = QPushButton("Clear list")
        self.clear_btn.setObjectName("ghost")
        self.clear_btn.clicked.connect(self.clear_results)
        set_help(self.clear_btn, "Clear list", "Removes finished recordings from this list. The video files are "
                                               "kept (they're in History too).")
        rhead.addWidget(self.clear_btn)
        self.rhead = QWidget()
        self.rhead.setLayout(rhead)
        self.rhead.hide()
        lay.addWidget(self.rhead)
        lay.addLayout(self.results)
        lay.addStretch(1)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.ptimer = QTimer(self)
        self.ptimer.timeout.connect(self._refresh_preview)
        for w in (self.screen, self.win_combo, self.camera):
            w.currentIndexChanged.connect(lambda _: self._refresh_preview(force=True))
        self._load_screens()
        self._load_devices()
        self._load_windows()
        self._sync()
        if not IS_WIN:
            self.note.setText("Screen recording uses Windows features, so it's only available on Windows.")
            self.rec_btn.setEnabled(False)

    # ---------------- device lists
    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        from PySide6.QtWidgets import QBoxLayout
        want = QBoxLayout.TopToBottom if self.width() < 940 else QBoxLayout.LeftToRight
        if self._ph.direction() != want:
            self._ph.setDirection(want)

    def _load_screens(self) -> None:
        self.screen.clear()
        for i, s in enumerate(QGuiApplication.screens()):
            g = s.geometry()
            dpr = s.devicePixelRatio()
            w, h = int(g.width() * dpr), int(g.height() * dpr)
            prim = "  (main)" if s == QGuiApplication.primaryScreen() else ""
            self.screen.addItem(f"Screen {i + 1}  ·  {w}×{h}{prim}",
                                {"idx": i, "logical": (g.x(), g.y(), g.width(), g.height())})

    def _load_devices(self) -> None:
        def done(res):
            vids, auds = res
            self.camera.clear()
            for v in vids:
                self.camera.addItem(v, v)
            if not vids:
                self.camera.addItem("No camera found", None)
            self.mic.clear()
            self.mic.addItem("No sound", None)
            for a in auds:
                self.mic.addItem(a, a)
            saved = settings.raw().value("rec_mic")
            i = self.mic.findData(saved)
            self.mic.setCurrentIndex(i if i >= 0 else (1 if auds else 0))
            self.mic.currentIndexChanged.connect(lambda _: settings.set("rec_mic", self.mic.currentData()))
        submit(self.pool, lambda tok: recorder.list_dshow_devices(), on_done=done, on_error=lambda m: None,
               parent=self)

    def _load_windows(self) -> None:
        self.win_combo.clear()
        for t in recorder.list_windows(self.window().windowTitle() if self.window() else ""):
            self.win_combo.addItem(t if len(t) < 70 else t[:67] + "…", t)
        if not self.win_combo.count():
            self.win_combo.addItem("No windows found", None)

    def _sync(self) -> None:
        s = self.source.value()
        self.screen_w.setVisible(s in ("screen", "both"))
        self.polish_w.setVisible(s == "screen")
        self.win_combo_w.setVisible(s == "window")
        self.camera_w.setVisible(s in ("webcam", "both"))
        self.fps.setEnabled(s != "webcam")
        self.cursor.setEnabled(s != "webcam")
        if IS_WIN:
            notes = {"window": "Keep the window open and not minimised while recording.",
                     "both": "Your webcam appears in the bottom-right corner.",
                     "webcam": "", "screen": ""}
            self.note.setText(notes.get(s, ""))

    # ---------------- recording
    def toggle(self) -> None:
        if self.rec:
            self.stop()
        elif self.count:
            self.count = 0
            self.timer.stop()
            self.status.setText("")
            self.rec_btn.setText("  Start recording")
        else:
            self._countdown(3)

    def _tracking(self) -> bool:
        """Screen recordings always note clicks and mouse moves, so effects can be added later (Redo)."""
        return self.source.value() == "screen" and IS_WIN

    def _effects(self) -> bool:
        return (self.zoom.currentData() != "off" or self.frame.currentData() != "none"
                or self.out_size.currentData() != "same")

    def _monitor_rect(self) -> tuple[int, int, int, int]:
        """The recorded monitor in physical pixels (what the mouse position is measured in)."""
        scr = self.screen.currentData() or {"idx": 0, "logical": (0, 0, 1920, 1080)}
        screens = QGuiApplication.screens()
        dpr = screens[scr["idx"]].devicePixelRatio() if scr["idx"] < len(screens) else 1.0
        x, y, w, h = scr["logical"]
        rect = polish.monitor_rect_for((int((x + w / 2) * dpr), int((y + h / 2) * dpr)))
        return rect or (int(x * dpr), int(y * dpr), int(w * dpr), int(h * dpr))

    def _opts(self) -> dict:
        scr = self.screen.currentData() or {"idx": 0, "logical": (0, 0, 1920, 1080)}
        geo = [sc.geometry() for sc in QGuiApplication.screens()] or []
        if geo:
            vx, vy = min(g.x() for g in geo), min(g.y() for g in geo)
            vw = max(g.x() + g.width() for g in geo) - vx
            vh = max(g.y() + g.height() for g in geo) - vy
        else:
            vx, vy, vw, vh = scr["logical"]
        return {"virtual_logical": (vx, vy, vw, vh),
                "source": self.source.value(), "screen_idx": scr["idx"], "rect_logical": scr["logical"],
                "window": self.win_combo.currentData(), "camera": self.camera.currentData(),
                "mic": self.mic.currentData(), "fps": self.fps.currentData(), "cursor": self.cursor.isChecked()}

    def _countdown(self, n: int) -> None:
        o = self._opts()
        if o["source"] == "window" and not o["window"]:
            self.hub.toast.show_message("Pick a window to record first.")
            return
        if o["source"] in ("webcam", "both") and not o["camera"]:
            self.hub.toast.show_message("No webcam was found.")
            return
        self.count = n
        self.rec_btn.setText("  Cancel")
        self.status.setText(f"Starting in {n}…")
        self.timer.start(1000)

    def _tick(self) -> None:
        if self.count:
            self.count -= 1
            if self.count:
                self.status.setText(f"Starting in {self.count}…")
                return
            self._begin()
            return
        if self.rec:
            el = int(time.time() - self.rec.started)
            txt = f"{el // 60}:{el % 60:02d}"
            self.status.setText(f"● {txt}")
            if self.pill:
                self.pill.time.setText(txt)
            if not self.rec.alive():
                err = self.rec.error_text()
                self._cleanup_ui()
                self.rec = None
                self.hub.toast.show_message("Recording stopped: " + err[:120])

    def _begin(self) -> None:
        o = self._opts()
        self.preview.stop_camera()            # ffmpeg needs the webcam to itself
        self.ptimer.stop()
        self.mkv = work_dir("rec") / "recording.mkv"
        self.rec, err, note = self._start_capture(o)
        if not self.rec:
            self._cleanup_ui()
            self.hub.toast.show_message("Couldn't start recording: " + err[:120], "Details", self._show_log,
                                        ms=15000)
            return
        if note:
            self.hub.toast.show_message(note, ms=10000)
        self.rec.started = time.time()
        self.tracker = None
        if self._tracking():
            self.tracker = polish.ClickTracker(self._monitor_rect()).start()
        self.rec_btn.setText("  Stop recording")
        self.rec_btn.setIcon(icons.icon("stop", "#ffffff", 16))
        self.status.setText("● 0:00")
        self.timer.start(500)
        self.pill = StopPill(self.stop)
        self.pill.show()
        recorder.hide_from_capture(self.pill)
        if self.hide.isChecked():
            self.window().showMinimized()

    def _attempts(self, o: dict) -> list[dict]:
        """Ways to start the capture, best first. Each is tried until one works."""
        enc = hw_encoder()
        encs = [enc, None] if enc else [None]
        mics = [o.get("mic")] + ([None] if o.get("mic") else [])
        n_screens = len(QGuiApplication.screens())
        out = []
        for mic in mics:
            if o["source"] in ("screen", "both"):
                if recorder.has_ddagrab():
                    for e in encs:
                        out.append({"backend": "dda", "dda_idx": o["screen_idx"], "enc": e, "mic": mic})
                    # Windows and ffmpeg can number screens differently (e.g. on a dock): try the others
                    for i in range(max(n_screens, 2)):
                        if i != o["screen_idx"]:
                            out.append({"backend": "dda", "dda_idx": i, "enc": None, "mic": mic, "check": True})
                out.append({"backend": "gdi_full", "enc": None, "mic": mic})
                out.append({"backend": "gdi", "enc": None, "mic": mic})
            else:
                for e in encs:
                    out.append({"backend": "gdi", "enc": e, "mic": mic})
        return out

    def _start_capture(self, o: dict):
        """Returns (recording or None, error text, note for the user)."""
        log = [f"Toolkit recorder log  {time.strftime('%Y-%m-%d %H:%M:%S')}",
               f"source={o['source']} screen_idx={o.get('screen_idx')} rect={o.get('rect_logical')} "
               f"virtual={o.get('virtual_logical')} mic={o.get('mic')!r} camera={o.get('camera')!r}",
               f"device ids: {recorder.DEVICE_IDS}", ""]
        first_err = None
        want = self._expected_size()
        for at in self._attempts(o):
            opts = dict(o, mic=at["mic"], dda_idx=at.get("dda_idx", o.get("screen_idx", 0)))
            args = recorder.build_args(opts, self.mkv, at["enc"], at["backend"])
            rec = recorder.Recording(args)
            ok = rec.wait_started()
            log.append(f"--- {at}  ->  {'OK' if ok else 'failed'}")
            log.append(" ".join(f'"{x}"' if " " in x else x for x in args))
            log.extend(rec.log[-25:])
            log.append("")
            if ok and at.get("check") and want and rec.video_size() and rec.video_size() != want:
                rec.stop(3)                      # a different monitor than the one picked
                ok = False
                log.append(f"    (wrong screen size {rec.video_size()}, wanted {want})")
            if ok:
                self._write_log(log)
                note = ""
                if o.get("mic") and not at["mic"]:
                    note = ("Your microphone couldn't be opened, so this recording has no sound. Check it isn't "
                            "in use by Teams or Zoom, or pick another in Sound.")
                return rec, "", note
            first_err = first_err or rec.error_text()
            rec.stop(2)
            self.mkv.unlink(missing_ok=True)
        self._write_log(log)
        return None, first_err or "ffmpeg didn't start", ""

    def _expected_size(self):
        scr = self.screen.currentData()
        if not scr:
            return None
        screens = QGuiApplication.screens()
        if scr["idx"] >= len(screens):
            return None
        s = screens[scr["idx"]]
        w, h = int(s.geometry().width() * s.devicePixelRatio()), int(s.geometry().height() * s.devicePixelRatio())
        return w - w % 2, h - h % 2

    @staticmethod
    def _log_path() -> Path:
        from ...paths import data_dir
        d = data_dir() / "logs"
        d.mkdir(parents=True, exist_ok=True)
        return d / "recorder.txt"

    def _write_log(self, lines: list[str]) -> None:
        try:
            self._log_path().write_text("\n".join(lines), encoding="utf-8")
        except OSError:
            pass

    def _show_log(self) -> None:
        from ..platform import open_file
        open_file(str(self._log_path()))

    def stop(self) -> None:
        rec, mkv = self.rec, self.mkv
        if not rec:
            return
        tracker = getattr(self, "tracker", None)
        self.tracker = None
        if tracker:
            tracker.stop()
        zoom, frame, size = self.zoom.currentData(), self.frame.currentData(), self.out_size.currentData()
        effects = self._effects()
        self.rec = None
        self._cleanup_ui()
        self.window().showNormal()
        self.window().activateWindow()
        out_dir = settings.get("output_dir")
        if settings.get("save_mode") == "ask":
            out_dir = QFileDialog.getExistingDirectory(self, "Save recording to…", out_dir) or settings.get("output_dir")
        stamp = time.strftime("%Y-%m-%d %H.%M")
        name = f"Recording {stamp}"
        job = Job(str(mkv))
        job.name = name
        job.kind = "video"
        card = JobCard(job, "Record", can_redo=tracker is not None)
        card.redo_req.connect(self._repolish)
        card.remove_req.connect(lambda j: (card.setParent(None), card.deleteLater()))
        card.renamed.connect(lambda j, o, n: self.hub.history.update_path(o, n, Path(n).stem))
        self.results.insertWidget(0, card)
        self.rhead.show()
        job.set("working", "Saving recording…", -1)

        def work(progress, tok):
            rec.stop()
            if not mkv.exists() or mkv.stat().st_size == 0:
                raise RuntimeError(rec.error_text())
            dst = engine.unique_path(Path(out_dir) / f"{name}.mp4")
            dst.parent.mkdir(parents=True, exist_ok=True)
            if tracker is None:
                return recorder.finish(mkv, dst), ""
            # keep the plain recording + clicks + mouse moves for a few days, so effects can be added or
            # changed later with Redo - even if none were picked this time
            keep = polish.keep_dir()
            raw = recorder.finish(mkv, keep / "raw.mp4")
            tracker.save(keep / "session.json")
            job.extra["polish_src"] = (str(raw), str(keep / "session.json"))
            if not effects:
                try:
                    os.link(raw, dst)                 # same drive: no extra disk space
                except OSError:
                    import shutil
                    shutil.copyfile(raw, dst)
                return dst, ""
            try:
                return polish.render(raw, keep / "session.json", dst, zoom, frame, progress, tok, size), ""
            except Exception as e:  # noqa - never lose a recording: save it plain instead
                import shutil
                shutil.copyfile(raw, dst)
                return dst, f"saved without effects ({str(e).splitlines()[0][:80]})"

        def done(res):
            out, note = res
            if note:
                job.extra["note"] = note
            job.outputs = [str(out)]
            job.set("done", "Done", 1.0)
            self.hub.history.add(title=Path(out).stem, url="", fmt="mp4", quality="", normalized=0,
                                 path=str(out), size=os.path.getsize(out), site="Recorder")
            self.hub.notify_done()

        job.handle = submit(self.pool, work, on_done=done,
                            on_progress=lambda f, t: (setattr(job, "progress", f), job.set("working", t or job.status)),
                            on_error=lambda m: (setattr(job, "error", m), job.set("error")), parent=self)

    def _repolish(self, job) -> None:
        """Redo: render the polish again from the kept plain recording, with the current settings."""
        src = job.extra.get("polish_src")
        if not src or job.busy or not os.path.exists(src[0]):
            self.hub.toast.show_message("The original recording for this one has been cleared, so it can't be redone.")
            return
        old = Job(job.outputs[0])
        old.outputs = list(job.outputs)
        zoom, frame, size = self.zoom.currentData(), self.frame.currentData(), self.out_size.currentData()
        target = Path(job.outputs[0])
        tmp_dst = target.with_name(target.stem + " (redo)" + target.suffix)
        job.set("working", "Making it smooth…", -1)

        def work(progress, tok):
            return str(polish.render(Path(src[0]), Path(src[1]), tmp_dst, zoom, frame, progress, tok, size))

        def done(out):
            job.outputs = replace_output(self.hub.history, old, [out])
            job.extra.pop("note", None)
            job.set("done", "Done", 1.0)
            o = job.outputs[0]
            self.hub.history.add(title=Path(o).stem, url="", fmt="mp4", quality="", normalized=0,
                                 path=o, size=os.path.getsize(o), site="Recorder")

        def failed(m):
            job.set("done", "Done", 1.0)
            self.hub.toast.show_message(f"Couldn't redo it: {m.splitlines()[0][:120]}. The old video is kept.")

        job.handle = submit(self.pool, work, on_done=done, on_error=failed,
                            on_progress=lambda f, t: (setattr(job, "progress", f), job.set("working", t or job.status)),
                            on_cancel=lambda: job.set("done", "Done", 1.0), parent=self)

    def clear_results(self) -> None:
        for i in reversed(range(self.results.count())):
            w = self.results.itemAt(i).widget()
            if w is not None and not w.job.busy:
                w.setParent(None)
                w.deleteLater()
        self.rhead.setVisible(self.results.count() > 0)

    def _cleanup_ui(self) -> None:
        self.timer.stop()
        if self.isVisible():
            self.ptimer.start(1000)
            self._refresh_preview(force=True)
        self.count = 0
        self.status.setText("")
        self.rec_btn.setText("  Start recording")
        self.rec_btn.setIcon(icons.icon("record", "#ffffff", 18))
        if self.pill:
            self.pill.close()
            self.pill = None

    # ---------------- preview
    def showEvent(self, e) -> None:
        super().showEvent(e)
        if not self.rec:
            self.ptimer.start(1000)
            self._refresh_preview(force=True)

    def hideEvent(self, e) -> None:
        super().hideEvent(e)
        self.ptimer.stop()
        if not self.rec:
            self.preview.stop_camera()

    def _refresh_preview(self, force: bool = False) -> None:
        if self.rec or self.count or not self.isVisible():
            return
        o = self._opts()
        src = o["source"]
        if src in ("screen", "both"):
            screens = QGuiApplication.screens()
            i = o["screen_idx"]
            if 0 <= i < len(screens):
                self.preview.show_pixmap(screens[i].grabWindow(0))
            self.preview_note.setText(self.screen.currentText().split("  ·  ")[0] +
                                      ("  +  webcam in the corner" if src == "both" else ""))
        elif src == "window":
            hwnd = _find_window(o.get("window") or "")
            if hwnd:
                self.preview.show_pixmap(QGuiApplication.primaryScreen().grabWindow(hwnd))
                self.preview_note.setText(o["window"][:60])
            else:
                self.preview.show_text("Pick a window to see it here")
                self.preview_note.setText("")
        else:
            self.preview.show_text("" if self.preview.cam is not None else "Webcam preview")
            self.preview_note.setText(o.get("camera") or "No camera found")
        cam_mode = {"webcam": "full", "both": "corner"}.get(src, "off")
        self.preview.set_camera(o.get("camera"), cam_mode)

    def busy_count(self) -> int:
        return 1 if self.rec else 0

    def overall_progress(self) -> list[float]:
        return []

    def shutdown(self) -> None:
        self.preview.stop_camera()
        if getattr(self, "tracker", None):
            self.tracker.stop()
        if self.rec:
            self.rec.stop(5)
