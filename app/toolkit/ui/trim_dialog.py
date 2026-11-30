"""The trim editor: preview player + filmstrip/waveform trim bar + exact timestamp fields."""
from __future__ import annotations

import hashlib
from pathlib import Path

from PySide6.QtCore import QSize, Qt, QTimer, QUrl
from PySide6.QtGui import QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (QApplication, QDialog, QHBoxLayout, QLabel, QLineEdit, QPushButton,
                               QSizePolicy, QStackedWidget, QToolButton, QVBoxLayout, QWidget)

from .. import engine
from ..paths import cache_dir
from ..workers import make_pool, submit
from . import icons
from .helpmode import set_help
from .theme import MUTED, TRIM_YELLOW
from .trim_bar import TrimBar

try:
    from PySide6.QtMultimedia import QAudioOutput, QMediaDevices, QMediaPlayer
    from PySide6.QtMultimediaWidgets import QVideoWidget
    HAVE_MM = True
except Exception:  # pragma: no cover
    HAVE_MM = False

FRAME_COUNT = 18


def _small(name: str, tip: str) -> QToolButton:
    b = QToolButton()
    b.setObjectName("small")
    b.setIcon(icons.icon(name, "#c9ced8", 16))
    b.setIconSize(QSize(16, 16))
    b.setToolTip(tip)
    b.setCursor(Qt.PointingHandCursor)
    b.setAutoRepeat(True)
    return b


class TimeField(QWidget):
    """[label]  − [ mm:ss.xx ] +  ⟂  — exact time entry with nudge and set-to-playhead."""

    def __init__(self, label: str, key: str, on_commit, on_nudge, on_set_here, parent=None) -> None:
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        cap = QLabel(label)
        cap.setProperty("muted", True)
        lay.addWidget(cap)
        lay.addSpacing(6)
        self.minus = _small("minus", "Back 0.1 s  (hold Shift for 1 s)")
        self.edit = QLineEdit()
        self.edit.setObjectName("timeEdit")
        self.edit.setToolTip("Type a time such as 1:23.5, 83.5 or 1m23s, then press Enter")
        self.plus = _small("plus", "Forward 0.1 s  (hold Shift for 1 s)")
        self.here = _small("playhead", f"Set to the playhead  ({key})")
        self.here.setAutoRepeat(False)
        for w in (self.minus, self.edit, self.plus, self.here):
            lay.addWidget(w)
        set_help(self, f"{label} time",
                 f"Type an exact time and press Enter, nudge it with − / + (hold Shift for whole seconds), "
                 f"or click the playhead button to use where the preview is now. Shortcut: {key}.")
        self.edit.editingFinished.connect(lambda: on_commit(self.edit.text()))
        self.minus.clicked.connect(lambda: on_nudge(-self._step()))
        self.plus.clicked.connect(lambda: on_nudge(self._step()))
        self.here.clicked.connect(on_set_here)

    @staticmethod
    def _step() -> float:
        return 1.0 if QApplication.keyboardModifiers() & Qt.ShiftModifier else 0.1

    def show_time(self, t: float) -> None:
        if not self.edit.hasFocus():
            self.edit.setText(engine.fmt_time(t))

    def flash_error(self) -> None:
        self.edit.setStyleSheet("border: 1px solid #ff6b6b;")
        QTimer.singleShot(900, lambda: self.edit.setStyleSheet(""))


class TrimDialog(QDialog):
    def __init__(self, source: str, title: str, start: float | None, end: float | None,
                 audio_only: bool, thumb: bytes | None = None, parent=None, help_mode=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Trim – {title}")
        self.resize(1000, 720)
        self.setMinimumSize(720, 540)
        self.source = Path(source)
        self.audio_only = audio_only
        self.pool = make_pool(2)
        self.jobs = []
        self.loop_play = False
        self._resume_after_drag = False
        self.help_mode = help_mode

        info = engine.probe(self.source)
        self.duration = float(info["duration"] or 0.0)
        if not info["has_video"]:
            self.audio_only = True

        root = QVBoxLayout(self)
        root.setContentsMargins(26, 20, 26, 20)
        root.setSpacing(16)

        head = QHBoxLayout()
        t = QLabel()
        t.setObjectName("h2")
        t.setText(t.fontMetrics().elidedText(title, Qt.ElideRight, 760))
        t.setToolTip(title)
        head.addWidget(t, 1)
        if help_mode is not None:
            help_mode.attach(self)
            hb = QToolButton()
            hb.setObjectName("icon")
            hb.setCheckable(True)
            hb.setChecked(help_mode.active)
            hb.setIcon(icons.icon("help", "#c9ced8", 20))
            hb.setIconSize(QSize(20, 20))
            hb.setToolTip("Help mode (F1)")
            set_help(hb, "Help", "Turns hover help on or off. Press Esc to turn it off.")
            hb.toggled.connect(help_mode.set_active)
            help_mode.toggled.connect(hb.setChecked)
            QShortcut(QKeySequence("F1"), self, activated=hb.toggle)
            head.addWidget(hb)
        root.addLayout(head)

        # ---------- preview area
        self.stack = QStackedWidget()
        self.stack.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.video = None
        if HAVE_MM and not self.audio_only:
            self.video = QVideoWidget()
            self.video.setStyleSheet("background: black;")
            self.stack.addWidget(self.video)
        art = QLabel()
        art.setAlignment(Qt.AlignCenter)
        art.setStyleSheet("background: #0b0d10; border-radius: 14px;")
        pm = QPixmap()
        if thumb and pm.loadFromData(thumb):
            art.setPixmap(pm.scaled(560, 315, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        else:
            art.setPixmap(icons.pixmap("wave", "#2f3540", 72))
        self.stack.addWidget(art)
        if self.video is None:
            self.stack.setCurrentWidget(art)
        set_help(self.stack, "Preview", "Shows the frame at the playhead. Press Space to play the selection.")
        root.addWidget(self.stack, 1)

        # ---------- transport:  time ........ [play] ........ loop
        tr = QHBoxLayout()
        self.pos_lbl = QLabel()
        self.pos_lbl.setStyleSheet(f"font-family: Consolas, 'Cascadia Mono', monospace; font-size: 10.5pt; color: {MUTED};")
        self.pos_lbl.setMinimumWidth(200)
        tr.addWidget(self.pos_lbl)
        tr.addStretch(1)
        self.play_btn = QPushButton()
        self.play_btn.setObjectName("primary")
        self.play_btn.setFixedSize(52, 40)
        self.play_btn.setIconSize(QSize(18, 18))
        self.play_btn.setIcon(icons.icon("play", "#ffffff", 18))
        self.play_btn.setCursor(Qt.PointingHandCursor)
        self.play_btn.setToolTip("Play / pause  (Space)")
        set_help(self.play_btn, "Play / pause",
                 "Plays the selected part. Playback stops at the end handle unless Loop is on. Shortcut: Space.")
        self.play_btn.clicked.connect(self.toggle_play)
        tr.addWidget(self.play_btn)
        tr.addStretch(1)
        self.loop_btn = QPushButton("Loop")
        self.loop_btn.setObjectName("pill")
        self.loop_btn.setCheckable(True)
        self.loop_btn.setIcon(icons.icon("loop", MUTED, 16))
        self.loop_btn.setIconSize(QSize(16, 16))
        self.loop_btn.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.loop_btn.setFixedWidth(90)
        set_help(self.loop_btn, "Loop", "Keeps replaying the selection, which is handy while you fine-tune the cut.")
        self.loop_btn.toggled.connect(self._loop_toggled)
        loop_wrap = QHBoxLayout()
        loop_wrap.addStretch(1)
        loop_wrap.addWidget(self.loop_btn)
        lw = QWidget()
        lw.setLayout(loop_wrap)
        lw.setMinimumWidth(200)
        loop_wrap.setContentsMargins(0, 0, 0, 0)
        tr.addWidget(lw)
        root.addLayout(tr)

        # ---------- trim bar
        self.bar = TrimBar()
        self.bar.set_duration(self.duration)
        set_help(self.bar, "Trim bar",
                 "Drag the yellow handles to choose where the clip starts and ends. Click or drag anywhere "
                 "else to move the playhead. Scroll to nudge it.")
        root.addWidget(self.bar)

        # ---------- fields
        fields = QHBoxLayout()
        self.start_f = TimeField("Start", "I", self._commit_start, self._nudge_start,
                                 lambda: self._set_start(self.bar.position))
        self.end_f = TimeField("End", "O", self._commit_end, self._nudge_end,
                               lambda: self._set_end(self.bar.position))
        fields.addWidget(self.start_f)
        fields.addStretch(1)
        self.len_lbl = QLabel()
        self.len_lbl.setStyleSheet(f"color: {TRIM_YELLOW}; font-weight: 600;")
        set_help(self.len_lbl, "Clip length", "How long the trimmed clip will be.")
        fields.addWidget(self.len_lbl)
        fields.addStretch(1)
        fields.addWidget(self.end_f)
        root.addLayout(fields)
        root.addSpacing(4)

        btns = QHBoxLayout()
        btns.setSpacing(10)
        reset = QPushButton("Reset")
        reset.setObjectName("ghost")
        reset.setToolTip("Go back to the full length")
        set_help(reset, "Reset", "Selects the whole thing again, so nothing is trimmed.")
        reset.clicked.connect(lambda: self._apply_range(0.0, self.duration))
        btns.addWidget(reset)
        btns.addStretch(1)
        cancel = QPushButton("Cancel")
        cancel.setMinimumWidth(96)
        cancel.clicked.connect(self.reject)
        ok = QPushButton("Apply trim")
        ok.setObjectName("primary")
        ok.setMinimumWidth(120)
        ok.clicked.connect(self.accept)
        ok.setDefault(True)
        set_help(ok, "Apply trim", "Saves these start and end points. The cut happens when you press Download.")
        btns.addWidget(cancel)
        btns.addWidget(ok)
        root.addLayout(btns)

        # ---------- wiring
        self.bar.startChanged.connect(self._on_bar_start)
        self.bar.endChanged.connect(self._on_bar_end)
        self.bar.seekRequested.connect(self._seek)
        self.bar.dragStarted.connect(self._drag_started)
        self.bar.dragFinished.connect(self._drag_finished)

        for key, fn in [("Space", self.toggle_play), ("I", lambda: self._set_start(self.bar.position)),
                        ("O", lambda: self._set_end(self.bar.position)),
                        ("Left", lambda: self._step(-0.1)), ("Right", lambda: self._step(0.1)),
                        ("Shift+Left", lambda: self._step(-1.0)), ("Shift+Right", lambda: self._step(1.0)),
                        ("Home", lambda: self._seek(self.bar.start)), ("End", lambda: self._seek(self.bar.end))]:
            sc = QShortcut(QKeySequence(key), self)
            sc.activated.connect(fn)

        # ---------- player
        self.player = None
        if HAVE_MM:
            self.player = QMediaPlayer(self)
            self.audio_out = None
            if QMediaDevices.audioOutputs():   # no speakers/headphones -> silent preview
                self.audio_out = QAudioOutput(self)
                self.player.setAudioOutput(self.audio_out)
            if self.video is not None:
                self.player.setVideoOutput(self.video)
            self.player.setSource(QUrl.fromLocalFile(str(self.source)))
            self.player.positionChanged.connect(self._on_player_pos)
            self.player.playbackStateChanged.connect(self._on_state)
            # show first frame
            QTimer.singleShot(150, lambda: self.player and self.player.pause())

        s = start if start is not None else 0.0
        e = end if end is not None else self.duration
        self._apply_range(s, e)
        self._seek(s)
        self._load_previews()

    # ------------------------------------------------------------ previews
    def _load_previews(self) -> None:
        if self.duration <= 0:
            return
        key = hashlib.sha1(str(self.source).encode()).hexdigest()[:12]
        if self.audio_only:
            src, dur = self.source, self.duration
            submit(self.pool, lambda tok: engine.waveform(src, 1200, dur, tok),
                   on_done=self.bar.set_peaks, on_error=lambda m: None, parent=self)
            return
        out_dir = cache_dir() / "frames" / key
        out_dir.mkdir(parents=True, exist_ok=True)
        self.bar.set_frame_count(FRAME_COUNT)
        src, dur = self.source, self.duration

        # order: ends + middle first so the strip fills in quickly, then the gaps
        order = sorted(range(FRAME_COUNT), key=lambda i: (bin(i).count("1"), i))

        def work(progress, tok):
            for i in order:
                if tok.cancelled:
                    return
                t = min(dur - 0.05, (i + 0.5) / FRAME_COUNT * dur)
                out = out_dir / f"{i:03d}.jpg"
                if out.exists() or engine.frame_at(src, t, out, 96, tok):
                    progress(i, str(out))

        def got(i, path):
            pm = QPixmap(path)
            if not pm.isNull():
                self.bar.set_frame(int(i), pm)

        self.jobs.append(submit(self.pool, work, on_progress=got, on_error=lambda m: None, parent=self))

    # ------------------------------------------------------------ range
    def _apply_range(self, s: float, e: float) -> None:
        s = max(0.0, min(s, self.duration))
        e = max(s + 0.1, min(e, self.duration)) if self.duration > 0.1 else self.duration
        self.bar.set_range(s, e)
        self._refresh_labels()

    def _refresh_labels(self) -> None:
        self.start_f.show_time(self.bar.start)
        self.end_f.show_time(self.bar.end)
        sel = self.bar.end - self.bar.start
        trimmed = self.bar.start > 0.01 or self.bar.end < self.duration - 0.01
        self.len_lbl.setText(f"{engine.fmt_time(sel)} of {engine.fmt_time(self.duration)}"
                             + ("" if trimmed else "  (full length)"))

    def _set_start(self, t: float) -> None:
        if t >= self.bar.end - 0.1:
            self.start_f.flash_error()
            return
        self._apply_range(t, self.bar.end)
        self._seek(self.bar.start)

    def _set_end(self, t: float) -> None:
        if t <= self.bar.start + 0.1:
            self.end_f.flash_error()
            return
        self._apply_range(self.bar.start, t)
        self._seek(self.bar.end)

    def _commit_start(self, text: str) -> None:
        t = engine.parse_time(text)
        if t is None or t >= self.bar.end - 0.1 or t > self.duration:
            self.start_f.flash_error()
            self._refresh_labels()
            return
        self._set_start(t)

    def _commit_end(self, text: str) -> None:
        t = engine.parse_time(text)
        if t is None or t <= self.bar.start + 0.1:
            self.end_f.flash_error()
            self._refresh_labels()
            return
        self._set_end(min(t, self.duration))

    def _nudge_start(self, d: float) -> None:
        self._set_start(max(0.0, self.bar.start + d))

    def _nudge_end(self, d: float) -> None:
        self._set_end(min(self.duration, self.bar.end + d))

    def _on_bar_start(self, t: float) -> None:
        self._refresh_labels()

    def _on_bar_end(self, t: float) -> None:
        self._refresh_labels()

    # ------------------------------------------------------------ playback
    def _seek(self, t: float) -> None:
        self.bar.set_position(t)
        self._update_pos_label(t)
        if self.player:
            self.player.setPosition(int(t * 1000))

    def _step(self, d: float) -> None:
        self._seek(max(0.0, min(self.duration, self.bar.position + d)))

    def _drag_started(self, which: str) -> None:
        if self.player and self.player.playbackState() == QMediaPlayer.PlayingState and which != "playhead":
            self._resume_after_drag = True
            self.player.pause()

    def _drag_finished(self, which: str) -> None:
        if which == "start":
            self._seek(self.bar.start)
        if self._resume_after_drag and self.player:
            self._resume_after_drag = False
            self.player.play()

    def toggle_play(self) -> None:
        if not self.player:
            return
        if self.player.playbackState() == QMediaPlayer.PlayingState:
            self.player.pause()
            return
        pos = self.bar.position
        if pos < self.bar.start - 0.05 or pos >= self.bar.end - 0.05:
            self._seek(self.bar.start)
        self.player.play()

    def _on_player_pos(self, ms: int) -> None:
        t = ms / 1000.0
        if self.bar._drag:
            return
        playing = self.player.playbackState() == QMediaPlayer.PlayingState
        if playing and t >= self.bar.end:
            if self.loop_play:
                self._seek(self.bar.start)
                return
            self.player.pause()
            self._seek(self.bar.end)
            return
        self.bar.set_position(t)
        self._update_pos_label(t)

    def _on_state(self, state) -> None:
        playing = state == QMediaPlayer.PlayingState
        self.play_btn.setIcon(icons.icon("pause" if playing else "play", "#ffffff", 18))

    def _loop_toggled(self, v: bool) -> None:
        self.loop_play = v
        self.loop_btn.setIcon(icons.icon("loop", "#ffffff" if v else MUTED, 16))

    def _update_pos_label(self, t: float) -> None:
        self.pos_lbl.setText(f"{engine.fmt_time(t)} / {engine.fmt_time(self.duration)}")

    # ------------------------------------------------------------ result
    def result_range(self) -> tuple[float | None, float | None]:
        s = self.bar.start if self.bar.start > 0.01 else None
        e = self.bar.end if self.bar.end < self.duration - 0.01 else None
        return s, e

    def done(self, r: int) -> None:
        for j in self.jobs:
            j.cancel()
        if self.player:
            self.player.stop()
            self.player.setSource(QUrl())
        super().done(r)
