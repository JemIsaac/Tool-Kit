"""Join & Split: stitch clips together, or cut one long recording into parts."""
from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (QAbstractSpinBox, QAbstractItemView, QCheckBox, QFileDialog, QFrame, QHBoxLayout, QLabel,
                               QLineEdit, QListWidget, QListWidgetItem, QPushButton, QSpinBox,
                               QStackedWidget, QVBoxLayout, QWidget)

from ... import editor, engine, mediaops
from ...settings import settings
from ...workers import make_pool, submit
from .. import icons
from ..helpmode import set_help
from ..jobtool import Job, JobCard, JobTool, remove_card_for, replace_output, folder_link
from ..theme import MUTED
from ..widgets import NumberEdit, Segmented
from .common import combo, label, pair, row


class SplitTool(JobTool):
    key = "split"
    title = "Split"
    icon_name = "scissors"
    accepts = ("video", "audio")
    verb = "Split"
    empty_title = "Drop a long recording to cut it into parts"
    empty_hint = "Split into equal parts, every few minutes, or at exact times you type in."

    def build_options(self):
        self.mode = combo([("parts", "Into equal parts"), ("every", "Every … minutes"), ("at", "At these times")],
                          "sp_mode", "parts", 180)
        self.parts = NumberEdit(float(settings.raw().value("sp_parts", 2)), 2, 50, 0, "parts", 64)
        self.parts.valueChanged.connect(lambda v: settings.set("sp_parts", int(v)))
        self.minutes = NumberEdit(float(settings.raw().value("sp_min", 10)), 1, 600, 0, "min", 64)
        self.minutes.valueChanged.connect(lambda v: settings.set("sp_min", int(v)))
        self.times = QLineEdit()
        self.times.setPlaceholderText("e.g. 12:30, 25:00, 41:15")
        self.times.setMinimumWidth(260)
        set_help(self.times, "Split times", "Type the times to cut at, separated by commas. 1:02:30, 62:30 and "
                                            "3750 all mean the same thing.")
        self.fast = QCheckBox("Fast (no re-encoding)")
        self.fast.setChecked(settings.raw().value("sp_fast", False, type=bool))
        self.fast.toggled.connect(lambda v: settings.set("sp_fast", v))
        set_help(self.fast, "Fast split", "Splits instantly with no quality loss, but cuts land on the nearest "
                                          "keyframe (can be a second or two out). Leave off for exact cuts.")
        self.mode.currentIndexChanged.connect(self._sync)
        self._sync()
        w = QWidget()
        w.setLayout(row(pair("Split", self.mode), self.parts, self.minutes, self.times, self.fast))
        return w

    def _sync(self) -> None:
        m = self.mode.currentData()
        self.parts.setVisible(m == "parts")
        self.minutes.setVisible(m == "every")
        self.times.setVisible(m == "at")

    def validate(self) -> bool:
        if self.mode.currentData() == "at" and not self.times.text().strip():
            self.hub.toast.show_message("Type the times to split at first, e.g. 12:30, 25:00")
            self.times.setFocus()
            return False
        return True

    def current_options(self) -> dict:
        m = self.mode.currentData()
        val = {"parts": str(int(self.parts.value())), "every": str(self.minutes.value()), "at": self.times.text()}[m]
        return {"mode": m, "value": val, "fast": self.fast.isChecked()}

    def process(self, job, progress, token):
        o = job.extra["opts"]
        dur = engine.probe(job.path)["duration"]
        segs = mediaops.split_points(o["mode"], o["value"], dur)
        return mediaops.split(job.path_obj, job.extra["out_dir"], segs, o["fast"], progress, token, name=job.name)


class ClipList(QListWidget):
    """Re-orderable list of clips to join (drag to reorder, Delete to remove)."""

    def paintEvent(self, e) -> None:
        super().paintEvent(e)
        if self.count() == 0:
            from ..widgets import paint_empty
            paint_empty(self, "join", "Drop the clips to join here", "Or click “Add clips”. Drag them into order: they play top to bottom.")

    def __init__(self, on_files) -> None:
        super().__init__()
        self.on_files = on_files
        self.setDragDropMode(QAbstractItemView.InternalMove)
        self.setDefaultDropAction(Qt.MoveAction)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setIconSize(QSize(64, 36))
        self.setSpacing(3)
        self.setStyleSheet("QListWidget { background: transparent; border: none; outline: none; }"
                           "QListWidget::item { background: #1a1d23; border-radius: 10px; padding: 8px; }"
                           "QListWidget::item:selected { background: rgba(76,141,255,0.18); }")

    def dragEnterEvent(self, e) -> None:
        if e.mimeData().hasUrls() and e.source() is None:
            e.acceptProposedAction()
        else:
            super().dragEnterEvent(e)

    def dragMoveEvent(self, e) -> None:
        if e.mimeData().hasUrls() and e.source() is None:
            e.acceptProposedAction()
        else:
            super().dragMoveEvent(e)

    def dropEvent(self, e) -> None:
        if e.mimeData().hasUrls() and e.source() is None:
            self.on_files([u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()])
            e.acceptProposedAction()
        else:
            super().dropEvent(e)

    def keyPressEvent(self, e) -> None:
        if e.key() == Qt.Key_Delete:
            for it in self.selectedItems():
                self.takeItem(self.row(it))
        else:
            super().keyPressEvent(e)


class JoinPane(QWidget):
    def __init__(self, hub) -> None:
        super().__init__()
        self.hub = hub
        self.pool = make_pool(2)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(14)
        panel = QFrame()
        panel.setObjectName("card")
        pl = QHBoxLayout(panel)
        pl.setContentsMargins(18, 14, 18, 14)
        self.name = QLineEdit()
        self.name.setPlaceholderText("Joined clip")
        self.name.setMinimumWidth(220)
        set_help(self.name, "File name", "Name for the joined file.")
        self.res = combo([(1080, "1080p"), (720, "720p")], "jn_res", 1080, 100)
        set_help(self.res, "Resolution", "Every clip is fitted to this size (with black bars if a clip is a "
                                         "different shape, e.g. a portrait phone video).")
        pl.addLayout(row(pair("Name", self.name), pair("Size", self.res)))
        lay.addWidget(panel)
        hint = label("Drag clips into the order you want. They play top to bottom.")
        lay.addWidget(hint)
        self.list = ClipList(self.add_files)
        set_help(self.list, "Clips", "Drag to reorder. Select and press Delete to remove. Drop more files here.")
        lay.addWidget(self.list, 1)
        self.results = QVBoxLayout()
        self.results.setSpacing(10)
        lay.addLayout(self.results)
        foot = QHBoxLayout()
        add = QPushButton("Add clips")
        add.setIcon(icons.icon("plus", "#c9ced8", 14))
        add.clicked.connect(self.browse)
        foot.addWidget(add)
        up = QPushButton()
        up.setIcon(icons.icon("arrow-up", "#c9ced8", 16))
        up.setToolTip("Move up")
        up.clicked.connect(lambda: self._move(-1))
        dn = QPushButton()
        dn.setIcon(icons.icon("arrow-down", "#c9ced8", 16))
        dn.setToolTip("Move down")
        dn.clicked.connect(lambda: self._move(1))
        rm = QPushButton("Remove")
        rm.setObjectName("ghost")
        rm.clicked.connect(lambda: [self.list.takeItem(self.list.row(i)) for i in self.list.selectedItems()])
        clr = QPushButton("Clear all")
        clr.setObjectName("ghost")
        clr.clicked.connect(self.clear_all)
        set_help(clr, "Clear all", "Empties the clip list (you can Undo).")
        for b in (up, dn, rm, clr):
            foot.addWidget(b)
        foot.addSpacing(8)
        foot.addWidget(folder_link())                 # where it's saved (same as every tool)
        foot.addStretch(1)
        self.total = label("")
        foot.addWidget(self.total)
        ed_btn = QPushButton("Continue in Video Editor")
        ed_btn.setObjectName("ghost")
        ed_btn.setIcon(icons.icon("film", MUTED, 14))
        ed_btn.clicked.connect(self.to_editor)
        set_help(ed_btn, "Continue in Video Editor", "Opens these clips in the Video Editor, each one still its own "
                                                     "clip, so you can trim, add titles, music and transitions.")
        foot.addWidget(ed_btn)
        self.go = QPushButton("Join clips")
        self.go.setObjectName("primary")
        self.go.setMinimumWidth(140)
        self.go.setIcon(icons.icon("join", "#ffffff", 16))
        self.go.clicked.connect(self.run)
        set_help(self.go, "Join", "Stitches the clips together into one file. Audio-only files join into one "
                                  "MP3/WAV; anything with video becomes an MP4.")
        foot.addWidget(self.go)
        lay.addLayout(foot)
        self.durations: dict[str, float] = {}
        self.list.model().rowsInserted.connect(lambda *_: self._sum())
        self.list.model().rowsRemoved.connect(lambda *_: self._sum())

    def browse(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(self, "Choose clips", str(Path.home()),
                                                "Video & audio (" + " ".join(f"*{e}" for e in sorted(
                                                    mediaops.VIDEO_EXT | mediaops.AUDIO_EXT)) + ")")
        self.add_files(files)

    def add_files(self, files: list[str]) -> int:
        n = 0
        for f in files:
            if mediaops.kind_of(f) not in ("video", "audio"):
                continue
            it = QListWidgetItem(icons.icon("video" if mediaops.kind_of(f) == "video" else "music", MUTED, 20),
                                 Path(f).name)
            it.setData(Qt.UserRole, f)
            self.list.addItem(it)
            n += 1

            def done(d, it=it, f=f):
                self.durations[f] = d
                it.setText(f"{Path(f).name}    ·    {engine.fmt_time(d, ms=False)}")
                self._sum()
            submit(self.pool, lambda tok, f=f: engine.probe(f)["duration"], on_done=done,
                   on_error=lambda m: None, parent=self)
        return n

    def clear_all(self) -> None:
        taken = [self.list.takeItem(0) for _ in range(self.list.count())]
        for i in reversed(range(self.results.count())):
            w = self.results.itemAt(i).widget()
            if w is not None and not w.job.busy:
                w.setParent(None)
        if taken:
            self.hub.toast.show_message(f"Cleared {len(taken)} clips", "Undo",
                                        lambda: [self.list.addItem(it) for it in taken])

    def _move(self, d: int) -> None:
        r = self.list.currentRow()
        if r < 0:
            return
        nr = max(0, min(self.list.count() - 1, r + d))
        it = self.list.takeItem(r)
        self.list.insertItem(nr, it)
        self.list.setCurrentRow(nr)

    def files(self) -> list[str]:
        return [self.list.item(i).data(Qt.UserRole) for i in range(self.list.count())]

    def _sum(self) -> None:
        fs = self.files()
        tot = sum(self.durations.get(f, 0) for f in fs)
        self.total.setText(f"{len(fs)} clips  ·  {engine.fmt_time(tot, ms=False)}" if fs else "")

    def to_editor(self) -> None:
        files = self.files()
        if not files:
            self.hub.toast.show_message("Add some clips first.")
            return
        name = self.name.text().strip() or "Joined clip"
        submit(self.pool, lambda tok: editor.from_clips(files, name=name),
               on_done=lambda proj: self.hub.send_to_editor(project=proj),
               on_error=lambda m: self.hub.toast.show_message(m.splitlines()[0][:140]), parent=self)

    def run(self, replace: Job | None = None) -> None:
        files = self.files()
        if len(files) < 2:
            self.hub.toast.show_message("Add at least two clips to join.")
            return
        out_dir = settings.get("output_dir")
        if settings.get("save_mode") == "ask":
            out_dir = QFileDialog.getExistingDirectory(self, "Save to…", out_dir)
            if not out_dir:
                return
        name = self.name.text().strip() or "Joined clip"
        job = Job(files[0])
        job.name = name
        job.kind = "video"
        card = JobCard(job, "Join")
        card.redo_req.connect(lambda j: self.run(replace=j))           # make it again with the current settings
        card.start_req.connect(lambda j: (card.setParent(None), card.deleteLater(), self.run()))   # Retry
        card.remove_req.connect(lambda j: (card.setParent(None), card.deleteLater()))
        card.cancel_req.connect(lambda j: j.handle and j.handle.cancel())
        card.renamed.connect(lambda j, o, n: self.hub.history.update_path(o, n, Path(n).stem))
        self.results.insertWidget(0, card)
        job.set("working", "Starting…", -1)
        h = self.res.currentData()

        def done(out):
            job.outputs = replace_output(self.hub.history, replace if isinstance(replace, Job) else None, [str(out)])
            out = job.outputs[0]
            if isinstance(replace, Job):
                remove_card_for(self.results, replace)
            job.set("done", "Done", 1.0)
            self.hub.history.add(title=Path(out).stem, url="", fmt=Path(out).suffix.lstrip("."), quality="",
                                 normalized=0, path=str(out), size=os.path.getsize(out), site="Join")
            self.hub.notify_done()

        job.handle = submit(self.pool, lambda p, tok: mediaops.join(files, out_dir, name, h, p, tok),
                            on_progress=lambda f, t: (setattr(job, "progress", f), job.set("working", t)),
                            on_done=done, on_error=lambda m: (setattr(job, "error", m), job.set("error")),
                            on_cancel=lambda: job.set("cancelled"), parent=self)


class JoinSplitTool(QWidget):
    key = "joinsplit"
    title = "Join & Split"

    def __init__(self, hub) -> None:
        super().__init__()
        self.hub = hub
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(14)
        self.mode = Segmented([("join", "Join clips"), ("split", "Split a file")], "join")
        self.mode.setSizePolicy(self.mode.sizePolicy().horizontalPolicy(), self.mode.sizePolicy().verticalPolicy())
        top = QHBoxLayout()
        top.addWidget(self.mode)
        top.addStretch(1)
        self.split_ed = QPushButton("Continue in Video Editor")
        self.split_ed.setObjectName("ghost")
        self.split_ed.setIcon(icons.icon("film", MUTED, 14))
        self.split_ed.clicked.connect(self.split_to_editor)
        self.split_ed.hide()
        set_help(self.split_ed, "Continue in Video Editor", "Opens the files in the Video Editor already cut at "
                                                            "the split points above, each part its own clip.")
        top.addWidget(self.split_ed)
        lay.addLayout(top)
        self.stack = QStackedWidget()
        self.join = JoinPane(hub)
        self.split = SplitTool(hub)
        self.stack.addWidget(self.join)
        self.stack.addWidget(self.split)
        lay.addWidget(self.stack, 1)
        self.mode.changed.connect(lambda k: (self.stack.setCurrentWidget(self.join if k == "join" else self.split),
                                             self.split_ed.setVisible(k == "split")))

    def split_to_editor(self) -> None:
        files = [j.path for j in self.split.jobs if mediaops.kind_of(j.path) == "video"]
        if not files:
            self.hub.toast.show_message("Add a video to split first.")
            return
        if not self.split.validate():
            return
        o = self.split.current_options()

        def work(tok):
            cuts = [mediaops.split_points(o["mode"], o["value"], engine.probe(f)["duration"] or 0) for f in files]
            return editor.from_clips(files, cuts, Path(files[0]).stem)
        submit(self.join.pool, work, on_done=lambda proj: self.hub.send_to_editor(project=proj),
               on_error=lambda m: self.hub.toast.show_message(m.splitlines()[0][:140]), parent=self)

    def add_paths(self, paths: list[str]) -> int:
        if self.stack.currentWidget() is self.join:
            return self.join.add_files(paths)
        return self.split.add_paths(paths)

    def browse(self) -> None:
        self.stack.currentWidget().browse()

    def start_all(self) -> None:
        if self.stack.currentWidget() is self.join:
            self.join.run()
        else:
            self.split.start_all()

    def busy_count(self) -> int:
        return self.split.busy_count()

    def overall_progress(self) -> list[float]:
        return self.split.overall_progress()
