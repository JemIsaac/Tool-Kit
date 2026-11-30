"""Video Editor: a project window, then a DaVinci Resolve-style workspace.

  ┌ Media / Text / Transitions / Looks ┬──── Viewer ────┬ Inspector ┐
  ├────────────────────────── Timeline (T1 text, V1 video, A1 music) ┤

Every divider can be dragged (the layout is remembered), panels can be hidden, and the project saves itself.
Export opens its own settings window. Clips can be dragged out of the timeline onto other tools.
"""
from __future__ import annotations

import copy
import json
import os
import uuid
from pathlib import Path

from PySide6.QtCore import QByteArray, QMimeData, QSize, Qt, QTimer, QUrl
from PySide6.QtGui import QDrag, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (QFileDialog, QFrame, QHBoxLayout, QLabel, QMenu, QPushButton, QScrollBar,
                               QSlider, QSplitter, QStackedWidget, QVBoxLayout, QWidget)

from ... import editor as ed
from ... import engine, mediaops, textstyle
from ...settings import settings
from ...workers import make_pool, submit
from .. import icons
from ..helpmode import set_help
from ..jobtool import Job, JobCard, replace_output
from ..theme import MUTED
from ..widgets import FlowLayout
from ..ed.dialogs import ProjectSettingsDialog
from ..ed.page_color import ColorPage
from ..ed.page_misc import AudioPage, DeliverPage, MediaPage
from ..ed.page_photo import PhotoPage
from ..ed.inspector import Inspector
from ..ed.library import Library
from ..ed.projects import ProjectBrowser
from ..ed.timeline import CLIP_MIME, HEAD, Timeline
from ..ed.viewer import Viewer
from ..ed.widgets import DENSE_QSS, Panel, fmt_time, tool_button

try:
    from PySide6.QtMultimedia import QAudioOutput, QMediaDevices, QMediaPlayer, QVideoSink
    HAVE_MM = True
except Exception:  # noqa
    HAVE_MM = False

# tools a clip can be dropped on (key, label, icon, colour, kinds it takes)
DOCK = [("compress", "Compress", "compress", "#2fb8a6", ("video",)),
        ("convert", "Convert", "convert", "#9b7bff", ("video", "image", "audio")),
        ("cleanup", "Clean up audio", "sparkle", "#ff7eb6", ("video", "audio")),
        ("joinsplit", "Join & Split", "join", "#3ccf8e", ("video",)),
        ("bgremove", "Remove background", "person", "#f28c5b", ("image",)),
        ("slideshow", "Slideshow", "photos", "#ffb547", ("video", "image"))]


class DockTile(QFrame):
    def __init__(self, key, text, icon, colour, owner) -> None:
        super().__init__()
        self.key, self.owner = key, owner
        self.setAcceptDrops(True)
        self.setObjectName("dock")
        self.setStyleSheet(f"QFrame#dock {{ background: #1a1d23; border: 1px solid #2a2f38; border-radius: 10px; }}"
                           f"QFrame#dock[hot=\"true\"] {{ border: 2px solid {colour}; background: #20252d; }}")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 6, 12, 6)
        lay.setSpacing(6)
        ic = QLabel()
        ic.setPixmap(icons.pixmap(icon, colour, 16))
        lay.addWidget(ic)
        lay.addWidget(QLabel(text))

    def _hot(self, on: bool) -> None:
        self.setProperty("hot", on)
        self.style().unpolish(self)
        self.style().polish(self)

    def dragEnterEvent(self, e) -> None:
        if e.mimeData().hasFormat(CLIP_MIME) or e.mimeData().hasUrls():
            e.acceptProposedAction()
            self._hot(True)

    def dragLeaveEvent(self, e) -> None:
        self._hot(False)

    def dropEvent(self, e) -> None:
        self._hot(False)
        e.acceptProposedAction()
        md = e.mimeData()
        if md.hasFormat(CLIP_MIME):
            ids = bytes(md.data(CLIP_MIME)).decode().split(",")
            QTimer.singleShot(0, lambda: self.owner.send_clips_to(self.key, ids))
        else:
            files = [u.toLocalFile() for u in md.urls() if u.isLocalFile()]
            QTimer.singleShot(0, lambda: self.owner.hub._send_files(self.key, files))


class EditorTool(QWidget):
    key = "editor"
    title = "Video Editor"

    def __init__(self, hub) -> None:
        super().__init__()
        self.hub = hub
        self.p = ed.new_project()
        self.sel: set[str] = set()
        self.pos = 0.0
        self.playing = False
        self.tool = "select"
        self.snap_on = settings.raw().value("ed_snap", True, type=bool)
        self.undo_stack: list[str] = []
        self.redo_stack: list[str] = []
        self.pool = make_pool(3)
        self.render_pool = make_pool(1)
        self.frame_pool = make_pool(1)
        self._thumbs: dict[str, QPixmap | None] = {}
        self._waves: dict[str, list[float] | None] = {}
        self._cur = None
        self._clock = None
        self._music_cur = None
        self._exact_n = 0
        self._thumb_saved = ""
        self.setObjectName("edDense")
        self.setStyleSheet(DENSE_QSS)
        self.setAcceptDrops(True)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        self.stack = QStackedWidget()
        root.addWidget(self.stack)
        self.browser = ProjectBrowser()
        self.browser.open_project.connect(self.open_project)
        self.browser.new_project.connect(lambda: self.new_project_dialog())
        self.stack.addWidget(self.browser)
        self.work = QWidget()
        self.work.setMinimumHeight(600)
        self.stack.addWidget(self.work)

        self.tick = QTimer(self)
        self.tick.setInterval(30)
        self.tick.timeout.connect(self._tick)
        self.save_timer = QTimer(self)
        self.save_timer.setSingleShot(True)
        self.save_timer.setInterval(700)
        self.save_timer.timeout.connect(self._save)
        self.exact_timer = QTimer(self)
        self.exact_timer.setSingleShot(True)
        self.exact_timer.setInterval(140)
        self.exact_timer.timeout.connect(self._request_exact)
        self._build_workspace()
        self.browser.reload()

    # ================================================================== layout
    def _build_workspace(self) -> None:
        v = QVBoxLayout(self.work)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(8)
        # ---- top bar
        top = QHBoxLayout()
        top.setSpacing(6)
        back = QPushButton("Projects")
        back.setIcon(icons.icon("chevron-left", "#c9ced8", 14))
        back.clicked.connect(self.show_projects)
        set_help(back, "Projects", "Back to the list of projects. Your edit is saved.")
        top.addWidget(back)
        self.pname = QPushButton("")
        self.pname.setObjectName("link")
        self.pname.setStyleSheet("font-weight: 600; font-size: 11pt;")
        self.pname.clicked.connect(self.project_settings)
        top.addWidget(self.pname)
        self.pinfo = QLabel("")
        self.pinfo.setProperty("muted", True)
        top.addWidget(self.pinfo)
        top.addStretch(1)
        top.addWidget(tool_button("undo", "Undo (Ctrl+Z)", self.undo))
        top.addWidget(tool_button("redo", "Redo (Ctrl+Y)", self.redo))
        top.addSpacing(10)
        self.b_lib = tool_button("panel-left", "Show or hide the Media panel", self._toggle_lib, checkable=True)
        self.b_insp = tool_button("panel-right", "Show or hide the Inspector", self._toggle_insp, checkable=True)
        top.addWidget(self.b_lib)
        top.addWidget(self.b_insp)
        self.lay_b = tool_button("panel-bottom", "Layout presets")
        self.lay_b.clicked.connect(self._layout_menu)
        top.addWidget(self.lay_b)
        top.addWidget(tool_button("settings", "Project settings: shape, resolution, frame rate",
                                  self.project_settings))
        self.export_btn = QPushButton("Export")
        self.export_btn.setObjectName("primary")
        self.export_btn.setIcon(icons.icon("export", "#ffffff", 15))
        self.export_btn.clicked.connect(lambda: self.switch_page("deliver"))
        set_help(self.export_btn, "Export", "Choose the format, size, quality and sound options, then make the file.")
        top.addWidget(self.export_btn)
        v.addLayout(top)

        # ---- panels
        self.vsplit = QSplitter(Qt.Vertical)
        self.vsplit.setChildrenCollapsible(False)
        self.vsplit.setHandleWidth(6)
        self.hsplit = QSplitter(Qt.Horizontal)
        self.hsplit.setChildrenCollapsible(False)
        self.hsplit.setHandleWidth(6)
        self.lib_panel = Panel()
        self.lib_panel.setMinimumWidth(190)
        self.library = Library(self)
        self.lib_panel.v.addWidget(self.library)
        self.hsplit.addWidget(self.lib_panel)

        vp = Panel()
        self.vp = vp
        vp.setMinimumWidth(280)
        self.viewer = Viewer(self)
        self.viewer.text_moved.connect(lambda: self.after_edit())
        vp.v.addWidget(self.viewer, 1)
        tr = QHBoxLayout()
        tr.setSpacing(2)
        tr.addWidget(tool_button("chevron-left", "Previous frame (←)", lambda: self.step(-1)))
        self.play_btn = tool_button("play", "Play / pause (Space)", self.toggle_play)
        self.play_btn.setIconSize(QSize(20, 20))
        tr.addWidget(self.play_btn)
        tr.addWidget(tool_button("chevron-right", "Next frame (→)", lambda: self.step(1)))
        self.tc = QLabel("00:00:00 / 00:00:00")
        self.tc.setStyleSheet("font-family: Consolas, 'Cascadia Mono', monospace; color: #c9ced8; padding-left: 8px;")
        tr.addWidget(self.tc)
        tr.addStretch(1)
        self.mark_lbl = QLabel("")
        self.mark_lbl.setProperty("muted", True)
        tr.addWidget(self.mark_lbl)
        vp.v.addLayout(tr)
        self.hsplit.addWidget(vp)

        self.insp_panel = Panel()
        self.insp_panel.setMinimumWidth(250)
        self.inspector = Inspector(self)
        self.insp_panel.v.addWidget(self.inspector)
        self.hsplit.addWidget(self.insp_panel)
        self.hsplit.setStretchFactor(1, 1)
        self.vsplit.addWidget(self.hsplit)

        # ---- timeline panel
        tp = Panel()
        self.tl_panel = tp
        tp.setMinimumHeight(180)
        bar = QHBoxLayout()
        bar.setSpacing(3)
        self.b_select = tool_button("cursor", "Select tool (A): move and trim", checkable=True)
        self.b_blade = tool_button("scissors", "Blade tool (B): click a clip to cut it there", checkable=True)
        self.b_select.setChecked(True)
        self.b_select.clicked.connect(lambda: self.set_tool("select"))
        self.b_blade.clicked.connect(lambda: self.set_tool("blade"))
        bar.addWidget(self.b_select)
        bar.addWidget(self.b_blade)
        bar.addSpacing(8)
        bar.addWidget(tool_button("scissors", "Split at the playhead (S)", self.split, text="Split"))
        bar.addWidget(tool_button("trash", "Delete (Del)", self.delete_selected))
        bar.addWidget(tool_button("text", "Add text at the playhead (T)", lambda: self.add_text("title")))
        self.b_snap = tool_button("magnet", "Snapping (N)", self._snap_toggled, checkable=True)
        self.b_snap.blockSignals(True)
        self.b_snap.setChecked(self.snap_on)
        self.b_snap.blockSignals(False)
        bar.addWidget(self.b_snap)
        self.auto_btn = tool_button("sparkle", "Auto: remove silences, split scenes, cut to the beat…",
                                    self.auto_menu, text="Auto")
        bar.addWidget(self.auto_btn)
        bar.addStretch(1)
        self.len_lbl = QLabel("")
        self.len_lbl.setProperty("muted", True)
        bar.addWidget(self.len_lbl)
        bar.addSpacing(8)
        bar.addWidget(tool_button("minus", "Zoom out (Ctrl + wheel)", lambda: self._zoom(1 / 1.4)))
        self.zoom = QSlider(Qt.Horizontal)
        self.zoom.setFixedWidth(110)
        self.zoom.setRange(0, 1000)
        self.zoom.valueChanged.connect(self._zoom_slider)
        bar.addWidget(self.zoom)
        bar.addWidget(tool_button("plus", "Zoom in", lambda: self._zoom(1.4)))
        bar.addWidget(tool_button("grid", "Fit the whole edit (Shift+Z)", lambda: self.tl.fit()))
        tp.v.addLayout(bar)
        self.dock = QFrame()
        dl = FlowLayout(self.dock, 6, 6)
        cap = QLabel("Drop on a tool:")
        cap.setProperty("muted", True)
        dl.addWidget(cap)
        for key, text, icon, colour, _k in DOCK:
            dl.addWidget(DockTile(key, text, icon, colour, self))
        self.dock.hide()
        tp.v.addWidget(self.dock)
        self.tl = Timeline(self)
        self.tl.seek.connect(self.seek)
        self.tl.drag_out.connect(self._drag_out)
        tp.v.addWidget(self.tl, 1)
        self.hscroll = QScrollBar(Qt.Horizontal)
        self.hscroll.valueChanged.connect(self._scrolled)
        tp.v.addWidget(self.hscroll)
        self.vsplit.addWidget(tp)
        self.vsplit.setStretchFactor(0, 3)
        self.vsplit.setStretchFactor(1, 2)
        # ---- pages (like Resolve's page tabs along the bottom)
        self.page_stack = QStackedWidget()
        self.edit_page = QWidget()
        epl = QVBoxLayout(self.edit_page)
        epl.setContentsMargins(0, 0, 0, 0)
        epl.addWidget(self.vsplit)
        self.media_page = MediaPage(self)
        self.color_page = ColorPage(self)
        self.audio_page = AudioPage(self)
        self.photo_page = PhotoPage(self)
        self.deliver_page = DeliverPage(self)
        self.page_widgets = {"media": self.media_page, "edit": self.edit_page, "color": self.color_page,
                             "audio": self.audio_page, "photo": self.photo_page, "deliver": self.deliver_page}
        for w in self.page_widgets.values():
            self.page_stack.addWidget(w)
        v.addWidget(self.page_stack, 1)

        # ---- exports (only while there are some)
        self.exports = QFrame()
        el = QVBoxLayout(self.exports)
        el.setContentsMargins(0, 0, 0, 0)
        el.setSpacing(6)
        self.results = QVBoxLayout()
        self.results.setSpacing(6)
        el.addLayout(self.results)
        self.exports.hide()
        v.addWidget(self.exports)
        pb = QHBoxLayout()
        pb.setSpacing(4)
        pb.addStretch(1)
        self.page_btns = {}
        for key, text, icon, keys in (("media", "Media", "folder", "Shift+2"), ("edit", "Edit", "film", "Shift+4"),
                                      ("color", "Color", "palette", "Shift+6"), ("audio", "Fairlight", "wave",
                                                                                 "Shift+7"),
                                      ("photo", "Photo", "image", "Shift+9"), ("deliver", "Deliver", "export",
                                                                               "Shift+8")):
            b = QPushButton(text)
            b.setObjectName("pageTab")
            b.setCheckable(True)
            b.setIcon(icons.icon(icon, "#c9ced8", 16))
            b.setToolTip(f"{text} page ({keys})")
            b.clicked.connect(lambda _=False, k=key: self.switch_page(k))
            pb.addWidget(b)
            self.page_btns[key] = b
            sc = QShortcut(QKeySequence(keys), self.work)
            sc.setContext(Qt.WidgetWithChildrenShortcut)
            sc.activated.connect(lambda k=key: self.switch_page(k))
        pb.addStretch(1)
        v.addLayout(pb)
        self.page = "edit"
        self._split_keys: set = set()

        # ---- media players
        self.player = self.music_player = None
        self.audio_out = self.music_out = None
        if HAVE_MM:
            self.player = QMediaPlayer(self)
            self.sink = QVideoSink(self)
            self.player.setVideoSink(self.sink)
            self.sink.videoFrameChanged.connect(self._frame)
            if QMediaDevices.audioOutputs():
                self.audio_out = QAudioOutput(self)
                self.player.setAudioOutput(self.audio_out)
                self.music_player = QMediaPlayer(self)
                self.music_out = QAudioOutput(self)
                self.music_player.setAudioOutput(self.music_out)

        # ---- layout memory
        r = settings.raw()
        self.restore_split(self.hsplit, "ed_hsplit", [285, 760, 300])
        self.restore_split(self.vsplit, "ed_vsplit", [430, 300])
        self.lib_panel.setVisible(r.value("ed_show_lib", True, type=bool))
        self.insp_panel.setVisible(r.value("ed_show_insp", True, type=bool))
        for b, w in ((self.b_lib, self.lib_panel), (self.b_insp, self.insp_panel)):
            b.blockSignals(True)
            b.setChecked(w.isVisible() or not w.isHidden())
            b.blockSignals(False)

        for keys, fn in (("Space", self._space), ("I", self.mark_in), ("O", self.mark_out), ("Alt+X", self.clear_inout),
                         ("M", self.add_marker), ("K", self._pause), ("L", self._play),
                         ("S", self.split), ("Delete", self.delete_selected), ("Backspace", self.delete_selected),
                         ("Ctrl+Z", self.undo), ("Ctrl+Y", self.redo), ("Ctrl+Shift+Z", self.redo),
                         ("Ctrl+A", self.select_all), ("Ctrl+D", self.duplicate), ("Ctrl+E", lambda: self.switch_page("deliver")),
                         ("Ctrl+I", self.library.browse), ("A", lambda: self.set_tool("select")),
                         ("B", lambda: self.set_tool("blade")), ("N", lambda: self.b_snap.toggle()),
                         ("T", lambda: self.add_text("title")), ("Left", lambda: self._arrow(-1)),
                         ("Right", lambda: self._arrow(1)), ("Shift+Left", lambda: self.seek(self.pos - 1)),
                         ("Shift+Right", lambda: self.seek(self.pos + 1)), ("Home", lambda: self.seek(0)),
                         ("End", lambda: self.seek(ed.total_length(self.p["clips"]))),
                         ("Up", lambda: self._jump(-1)), ("Down", lambda: self._jump(1)),
                         ("Ctrl+=", lambda: self._zoom(1.4)), ("Ctrl+-", lambda: self._zoom(1 / 1.4)),
                         ("Shift+Z", lambda: self.tl.fit()), ("Escape", lambda: self.select([]))):
            sc = QShortcut(QKeySequence(keys), self.work)
            sc.setContext(Qt.WidgetWithChildrenShortcut)
            sc.activated.connect(fn)

    # ================================================================== pages
    def restore_split(self, sp: QSplitter, key: str, default: list[int]) -> None:
        st = settings.raw().value(key)
        ok = st is not None and sp.restoreState(QByteArray(st)) and len(sp.sizes()) == len(default) and \
            all(x > 20 for x in sp.sizes())
        if not ok:
            sp.setSizes(default)
        if key not in self._split_keys:
            self._split_keys.add(key)
            sp.splitterMoved.connect(lambda *_a: settings.set(key, sp.saveState()))

    def switch_page(self, key: str) -> None:
        if not self.in_workspace():
            return
        old = self.page_widgets.get(self.page)
        if hasattr(old, "leave"):
            old.leave()
        if self.playing:
            self.toggle_play()
        self.page = key
        if key == "edit":
            self.hsplit.insertWidget(0, self.lib_panel)
            self.hsplit.insertWidget(1, self.vp)
            self.hsplit.insertWidget(2, self.insp_panel)
            self.vsplit.insertWidget(1, self.tl_panel)
            self.lib_panel.setVisible(self.b_lib.isChecked())
            self.insp_panel.setVisible(self.b_insp.isChecked())
            self.restore_split(self.hsplit, "ed_hsplit", [285, 760, 300])
            self.restore_split(self.vsplit, "ed_vsplit", [430, 300])
        else:
            self.page_widgets[key].mount()
        self.page_stack.setCurrentWidget(self.page_widgets[key])
        for k, b in self.page_btns.items():
            b.setChecked(k == key)
        for b in (self.b_lib, self.b_insp, self.lay_b):
            b.setVisible(key == "edit")
        settings.set("ed_page", key)
        self.viewer.compare = self.color_page.split_b.isChecked() if key == "color" else False
        self.viewer.update()
        self.exact_timer.start()
        self.tl.update()

    def _space(self) -> None:
        if self.page == "media":
            self.media_page.toggle()
        elif self.page != "photo":
            self.toggle_play()

    def _arrow(self, d: int) -> None:
        if self.page == "photo":
            self.photo_page._step(d)
        elif self.page == "media":
            self.media_page.seek(max(0.0, self.media_page.t + d / 25))
        else:
            self.step(d)

    def media_selected(self, mid: str | None) -> None:
        if self.page == "media":
            self.media_page.load(next((m for m in self.p["media"] if m["id"] == mid), None))
        elif self.page == "photo" and mid:
            self.photo_page.load(mid)

    # ---- In/Out range and markers (I, O, Alt+X, M)
    def mark_in(self) -> None:
        if self.page == "media":
            return self.media_page.set_in()
        io = list(self.p.get("inout") or [0.0, ed.total_length(self.p["clips"])])
        io[0] = self.pos
        if io[1] <= io[0]:
            io[1] = ed.total_length(self.p["clips"])
        self.p["inout"] = io
        self._marks_changed()

    def mark_out(self) -> None:
        if self.page == "media":
            return self.media_page.set_out()
        io = list(self.p.get("inout") or [0.0, ed.total_length(self.p["clips"])])
        io[1] = self.pos
        if io[0] >= io[1]:
            io[0] = 0.0
        self.p["inout"] = io
        self._marks_changed()

    def clear_inout(self) -> None:
        self.p["inout"] = None
        self._marks_changed()

    def add_marker(self) -> None:
        cols = ["#4c8dff", "#3ccf8e", "#ffc531", "#ff5a5f", "#e879f9"]
        mk = self.p.setdefault("markers", [])
        mk.append({"t": round(self.pos, 3), "color": cols[len(mk) % len(cols)], "name": f"Marker {len(mk) + 1}"})
        self._marks_changed()

    def _marks_changed(self) -> None:
        io = self.p.get("inout")
        self.mark_lbl.setText(f"In {fmt_time(io[0])} · Out {fmt_time(io[1])} · {fmt_time(io[1] - io[0])}"
                              if io else "")
        self.save_timer.start()
        self.tl.update()
        if self.page == "deliver":
            self.deliver_page._sync()

    def _toggle_lib(self, on: bool) -> None:
        self.lib_panel.setVisible(on)
        settings.set("ed_show_lib", on)

    def _toggle_insp(self, on: bool) -> None:
        self.insp_panel.setVisible(on)
        settings.set("ed_show_insp", on)

    def _layout_menu(self) -> None:
        m = QMenu(self)
        m.addAction("Bigger timeline", lambda: self._preset_layout("timeline"))
        m.addAction("Bigger viewer", lambda: self._preset_layout("viewer"))
        m.addAction("Balanced", lambda: self._preset_layout("balanced"))
        m.addSeparator()
        m.addAction("Reset layout", lambda: self._preset_layout("reset"))
        m.exec(self.lay_b.mapToGlobal(self.lay_b.rect().bottomLeft()))

    def _preset_layout(self, kind: str) -> None:
        total = sum(self.vsplit.sizes())
        frac = {"timeline": 0.42, "viewer": 0.72, "balanced": 0.58, "reset": 0.58}[kind]
        self.vsplit.setSizes([int(total * frac), total - int(total * frac)])
        if kind == "reset":
            w = sum(self.hsplit.sizes())
            self.hsplit.setSizes([int(w * 0.22), int(w * 0.53), w - int(w * 0.22) - int(w * 0.53)])
            for b in (self.b_lib, self.b_insp):
                b.setChecked(True)
        settings.set("ed_vsplit", self.vsplit.saveState())
        settings.set("ed_hsplit", self.hsplit.saveState())

    # ================================================================== projects
    def in_workspace(self) -> bool:
        return self.stack.currentWidget() is self.work

    def show_projects(self) -> None:
        if self.playing:
            self.toggle_play()
        if self.in_workspace():
            self._save()
        self.browser.reload()
        self.stack.setCurrentWidget(self.browser)

    def new_project_dialog(self, files: list[str] | None = None) -> bool:
        s = dict(ed.DEFAULT_SETTINGS)
        last = settings.raw().value("ed_last_settings")
        if last:
            try:
                s.update(json.loads(last))
            except Exception:
                pass
        d = ProjectSettingsDialog(self, f"Project {len(ed.list_projects()) + 1}", s, new=True)
        if not d.exec():
            return False
        settings.set("ed_last_settings", json.dumps(d.values()))
        self.open_project_data(ed.new_project(d.project_name(), d.values()))
        if files:
            self.import_files(files, "", add_at=(None, None))
        return True

    def open_project(self, pid: str) -> None:
        self.open_project_data(ed.load_project(pid))

    def open_project_data(self, p: dict) -> None:
        if self.playing:
            self.toggle_play()
        self.p = ed.normalise(p)
        self.sel.clear()
        self.undo_stack.clear()
        self.redo_stack.clear()
        self.pos = 0.0
        self._cur = None
        self._thumb_saved = ""
        self.viewer.frame = None
        self.viewer.set_graded(None)
        ed.save_project(self.p)
        self.stack.setCurrentWidget(self.work)
        self.library.refresh()
        self._refresh_all()
        self.tl._fit_pending = True
        QTimer.singleShot(0, self.tl.fit)
        QTimer.singleShot(0, lambda: self.seek(0))
        for m in self.p["music"]:
            self.wave(m["path"])
        self.color_page.clipboard = None
        self.photo_page.m = None
        self.media_page.load(None)
        self._marks_changed()
        QTimer.singleShot(0, lambda: self.switch_page(settings.raw().value("ed_page", "edit") or "edit"))

    def project_settings(self) -> None:
        d = ProjectSettingsDialog(self, self.p.get("name", ""), self.p["settings"])
        if d.exec():
            self.snapshot()
            self.p["name"] = d.project_name()
            self.p["settings"] = d.values()
            settings.set("ed_last_settings", json.dumps(d.values()))
            self.after_edit()

    def _save(self) -> None:
        if not self.in_workspace():
            return
        ed.save_project(self.p)
        first = next((c for c in self.p["clips"] if c["kind"] != "title"), None)
        if first and first["path"] != self._thumb_saved:
            pm = self.thumb(first["path"])
            if pm is not None and not pm.isNull():
                pm.save(str(ed.project_file(self.p["id"]).with_suffix(".jpg")), "JPG", 85)
                self._thumb_saved = first["path"]

    # ================================================================== edits, undo
    def snapshot(self) -> None:
        self.undo_stack.append(json.dumps(self.p))
        self.undo_stack = self.undo_stack[-80:]
        self.redo_stack.clear()

    def undo(self) -> None:
        if self.undo_stack:
            self.redo_stack.append(json.dumps(self.p))
            self.p = json.loads(self.undo_stack.pop())
            self.library.refresh()
            self.after_edit()

    def redo(self) -> None:
        if self.redo_stack:
            self.undo_stack.append(json.dumps(self.p))
            self.p = json.loads(self.redo_stack.pop())
            self.library.refresh()
            self.after_edit()

    def after_edit(self, keep_inspector: bool = False) -> None:
        self._refresh_all()
        if self.page == "color":
            self.color_page.refresh()
        elif self.page == "audio":
            self.audio_page.refresh()
        self.save_timer.start()
        if not self.playing:
            self.seek(min(self.pos, max(ed.total_length(self.p["clips"]), self.tl.end_time())))

    def viewer_refresh(self) -> None:
        self.viewer.update()
        self.tl.update()
        if not self.playing:
            self.exact_timer.start()

    def _refresh_all(self) -> None:
        ids = {c["id"] for c in self.p["clips"] + self.p["music"] + self.p["texts"]}
        self.sel &= ids
        s = self.p["settings"]
        W, H = ed.canvas_size(self.p)
        self.pname.setText(self.p.get("name", "My video"))
        self.pinfo.setText(f"{s['aspect']} · {W}×{H} · {float(s['fps']):g} fps")
        total = ed.total_length(self.p["clips"])
        n = len(self.p["clips"])
        self.len_lbl.setText(f"{n} clip{'s' if n != 1 else ''} · {fmt_time(total)}" if n else "")
        self.export_btn.setEnabled(bool(self.p["clips"]))
        self.inspector.refresh()
        self._update_tc()
        self.sync_scroll()
        self.tl.update()
        self.viewer.update()
        self.library.refresh_media()

    def select(self, ids: list[str]) -> None:
        self.sel = set(ids)
        self.inspector.refresh()
        if self.page == "color":
            self.color_page.refresh(strip=False)
            self.exact_timer.start()
        self.tl.update()
        self.viewer.update()

    def select_all(self) -> None:
        self.select([c["id"] for c in self.p["clips"]])

    def set_tool(self, t: str) -> None:
        self.tool = t
        self.b_select.setChecked(t == "select")
        self.b_blade.setChecked(t == "blade")

    def _snap_toggled(self, on: bool) -> None:
        self.snap_on = on
        settings.set("ed_snap", on)

    def track_state(self) -> dict:
        return self.p.setdefault("tracks", {})

    def toggle_track(self, k: str) -> None:
        self.snapshot()
        st = self.track_state()
        st[k] = not st.get(k, False)
        names = {"text": ("Text track hidden", "Text track shown"), "video": ("Clip sound muted", "Clip sound on"),
                 "music": ("Music muted", "Music on")}[k]
        self.toast(names[0] if st[k] else names[1])
        self.after_edit()

    def toast(self, msg: str, action=None, cb=None, ms: int = 5000) -> None:
        self.hub.toast.show_message(msg, action, cb, ms=ms)

    # ================================================================== media pool
    def import_files(self, files: list[str], bin_id: str = "", add_at=None) -> None:
        from ... import fileops
        files = [f for f in fileops.expand_paths(files) if mediaops.kind_of(f) in ("video", "image", "audio")]
        if not files or not self.in_workspace():
            return
        known = {m["path"]: m for m in self.p["media"]}
        new = [f for f in files if f not in known]
        if new:
            self.toast(f"Importing {len(new)} file{'s' if len(new) != 1 else ''}…", ms=3000)

        def work(tok):
            out = []
            for f in new:
                k = mediaops.kind_of(f)
                dur = 0.0
                if k in ("video", "audio"):
                    try:
                        dur = float(engine.probe(f)["duration"] or 0)
                    except Exception:
                        dur = 0.0
                out.append(ed.media_item(f, dur, bin_id))
            return out

        def done(items):
            self.snapshot()
            self.p["media"] += items
            if add_at is None:
                for f in files:
                    if f in known and bin_id:
                        known[f]["bin"] = bin_id
            self.library.refresh()
            self.after_edit()
            for m in items:
                if m["kind"] != "audio":
                    self.thumb(m["path"])
            if add_at is not None:
                order = {f: i for i, f in enumerate(files)}
                ms = sorted([m for m in self.p["media"] if m["path"] in order], key=lambda m: order[m["path"]])
                self.add_media_to_timeline([m["id"] for m in ms], at=add_at[0], track=add_at[1], snapshot=False)
        submit(self.pool, work, on_done=done, on_error=lambda m: self.toast(m.splitlines()[0][:140]), parent=self)

    def move_media(self, ids: list[str], bin_id: str) -> None:
        self.snapshot()
        for m in self.p["media"]:
            if m["id"] in ids:
                m["bin"] = bin_id
        self.after_edit()

    def remove_media(self, ids: list[str]) -> None:
        self.snapshot()
        paths = {m["path"] for m in self.p["media"] if m["id"] in ids}
        used = [c for c in self.p["clips"] + self.p["music"] if c.get("path") in paths]
        self.p["media"] = [m for m in self.p["media"] if m["id"] not in ids]
        self.p["clips"] = [c for c in self.p["clips"] if c.get("path") not in paths]
        self.p["music"] = [m for m in self.p["music"] if m.get("path") not in paths]
        self.after_edit()
        if used:
            self.toast(f"Removed, along with {len(used)} clip{'s' if len(used) != 1 else ''} on the timeline.",
                       "Undo", self.undo)

    def dragging_media(self, on: bool) -> None:
        pass

    def add_media_to_timeline(self, ids: list[str], at: float | None = None, track: str | None = None,
                              snapshot: bool = True, src_range: tuple | None = None) -> None:
        media = [m for i in ids for m in self.p["media"] if m["id"] == i]
        if not media:
            return

        def work(tok):
            return [("music", ed.make_music(m["path"])) if m["kind"] == "audio" else ("clip", ed.make_clip(m["path"]))
                    for m in media]

        def done(items):
            if snapshot:
                self.snapshot()
            clips = self.p["clips"]
            idx = len(clips)
            if at is not None and clips:
                s = ed.starts(clips)
                idx = sum(1 for k, st in enumerate(s) if st + ed.clip_len(clips[k]) / 2 < at)
            mstart = at if at is not None else max([m["start"] + m["out"] - m["in"] for m in self.p["music"]]
                                                   or [0.0])
            added = []
            for kind, it in items:
                if not it:
                    continue
                if kind == "music":
                    it["start"] = mstart
                    mstart += it["out"] - it["in"]
                    self.p["music"].append(it)
                    self.wave(it["path"])
                else:
                    m = next((x for x in media if x["path"] == it["path"]), None)
                    if src_range and it["kind"] == "video":
                        it["in"] = max(0.0, float(src_range[0]))
                        it["out"] = min(it["src_dur"], max(it["in"] + ed.MIN_LEN, float(src_range[1])))
                    if m and m.get("edit") and it["kind"] == "image":      # Photo page edits come along
                        for k in ("crop", "angle", "flip_h", "flip_v", "rotate", "grade", "look"):
                            if k in m["edit"]:
                                it[k] = copy.deepcopy(m["edit"][k])
                    clips.insert(idx, it)
                    idx += 1
                added.append(it["id"])
            self.sel = set(added)
            self.after_edit()
            if self.tl.end_time() > self.tl.x2t(self.tl.width()):
                self.tl.fit()
        submit(self.pool, work, on_done=done, on_error=lambda m: self.toast(m.splitlines()[0][:140]), parent=self)

    def add_send_menu(self, menu: QMenu, paths: list[str]) -> None:
        kinds = {mediaops.kind_of(x) for x in paths}
        sm = menu.addMenu(icons.icon("more", MUTED, 16), "Open in…")
        for key, text, icon, colour, ks in DOCK:
            if kinds <= set(ks):
                sm.addAction(icons.icon(icon, colour, 16), text, lambda k=key: self.hub._send_files(k, paths))

    # ---- what other tools call
    def add_paths(self, files: list[str]) -> int:
        self.add_files(files)
        return len(files)

    def add_files(self, files: list[str], at: float | None = None) -> None:
        if not self.in_workspace():
            portrait = False
            first = next((f for f in files if mediaops.kind_of(f) == "video"), None)
            if first:
                try:
                    i = engine.probe(first)
                    portrait = (i.get("height") or 0) > (i.get("width") or 1)
                except Exception:
                    pass
            name = Path(files[0]).stem if files else "Untitled"
            last = {}
            try:
                last = json.loads(settings.raw().value("ed_last_settings") or "{}")
            except Exception:
                pass
            last["aspect"] = "9:16" if portrait else "16:9"
            self.open_project_data(ed.new_project(name, last))
        self.import_files(files, "", add_at=(at, None))

    def load(self, project: dict, replace: bool | None = None) -> None:
        """Work from another tool (Slideshow, Join, Split) arrives as a new project with its cuts kept."""
        project = ed.normalise(project)
        first = next((c for c in project["clips"] if c["kind"] == "video"), None)
        if first:
            try:
                i = engine.probe(first["path"])
                if (i.get("height") or 0) > (i.get("width") or 1):
                    project["settings"]["aspect"] = "9:16"
            except Exception:
                pass
        self.open_project_data(project)

    # ================================================================== timeline edits
    def add_title(self) -> None:
        self.snapshot()
        i, _ = ed.clip_at(self.p["clips"], self.pos)
        t = ed.make_title()
        self.p["clips"].insert(0 if self.pos < 0.05 or i < 0 else i + 1, t)
        self.sel = {t["id"]}
        self.after_edit()
        self.focus_text_edit()

    def add_text(self, preset: str, at: float | None = None) -> None:
        if not self.in_workspace():
            return
        self.snapshot()
        start = self.pos if at is None else at
        clips = self.p["clips"]
        dur = 3.0
        if preset == "subtitle":
            i, _ = ed.clip_at(clips, start + 0.01)
            if i >= 0 and clips:
                dur = max(1.0, min(6.0, ed.starts(clips)[i] + ed.clip_len(clips[i]) - start))
        name = next((n for k, n, _c in textstyle.PRESETS if k == preset), "Text")
        t = ed.make_text({"lower": "Name Surname\nRole", "subtitle": "Subtitle text"}.get(preset, name),
                         start, dur, preset)
        self.p["texts"].append(t)
        self.sel = {t["id"]}
        self.after_edit()
        self.focus_text_edit()

    def text_for_clip(self, c: dict | None) -> None:
        if not c or c not in self.p["clips"]:
            return
        i = self.p["clips"].index(c)
        st = ed.starts(self.p["clips"])[i]
        self.snapshot()
        t = ed.make_text("Subtitle text", st, ed.clip_len(c), "subtitle")
        self.p["texts"].append(t)
        self.sel = {t["id"]}
        self.after_edit()
        self.focus_text_edit()

    def focus_text_edit(self) -> None:
        if not self.insp_panel.isVisible():
            self.b_insp.setChecked(True)
        self.inspector.ttabs.setCurrentIndex(0)
        QTimer.singleShot(0, lambda: (self.inspector.t_edit.setFocus(), self.inspector.t_edit.selectAll()))

    def import_subtitles(self) -> None:
        f, _ = QFileDialog.getOpenFileName(self, "Import subtitles", str(Path.home()), "Subtitles (*.srt *.vtt)")
        if f:
            self.add_subtitles_file(f)

    def add_subtitles_file(self, f: str) -> int:
        try:
            subs = ed.parse_srt(Path(f).read_text(encoding="utf-8-sig", errors="replace"))
        except OSError as e:
            self.toast(str(e))
            return 0
        if not subs:
            self.toast("No subtitles found in that file.")
            return 0
        self.snapshot()
        for a, b, text in subs:
            self.p["texts"].append(ed.make_text(text, a, b - a, "subtitle"))
        self.after_edit()
        self.toast(f"Added {len(subs)} subtitles to the text track.")
        return len(subs)

    def apply_transition(self, kind: str, dur: float | None, clip: dict | None = None,
                         everywhere: bool = False) -> None:
        clips = self.p["clips"]
        if everywhere:
            targets = clips[:-1]
        elif clip is not None:
            targets = [clip]
        else:
            targets = [c for c in clips if c["id"] in self.sel]
        if not targets:
            self.toast("Select a clip first (the transition goes into the clip after it).")
            return
        self.snapshot()
        d = float(dur) if dur else float(self.library.tdur.currentData())
        for c in targets:
            if kind == "none":
                c["trans"] = 0.0
            else:
                c["trans"], c["trans_kind"] = d, kind
        if everywhere and clips:
            clips[-1]["trans"] = 0.0
        self.after_edit()

    def apply_look(self, k: str, clip: dict | None = None) -> None:
        targets = [clip] if clip else [c for c in self.p["clips"] if c["id"] in self.sel and c["kind"] != "title"]
        if not targets:
            self.toast("Select clips first, or drag the look onto a clip.")
            return
        self.snapshot()
        for c in targets:
            c["look"] = k
        self.after_edit()

    def split(self) -> None:
        sel_text = [t for t in self.p["texts"] if t["id"] in self.sel]
        if sel_text:
            self.blade(sel_text[0], self.pos)
            return
        self.snapshot()
        if ed.split_clip(self.p, self.pos):
            self.after_edit()
        else:
            self.undo_stack.pop()

    def blade(self, obj: dict, t: float) -> None:
        if obj is None:
            return
        self.snapshot()
        done = False
        if obj in self.p["clips"]:
            done = ed.split_clip(self.p, t)
        elif obj in self.p["texts"]:
            if obj["start"] + ed.MIN_LEN < t < obj["start"] + obj["dur"] - ed.MIN_LEN:
                b = copy.deepcopy(obj)
                b["id"] = uuid.uuid4().hex[:8]
                b["start"], b["dur"] = t, obj["start"] + obj["dur"] - t
                obj["dur"] = t - obj["start"]
                self.p["texts"].append(b)
                done = True
        elif obj in self.p["music"]:
            local = t - obj["start"]
            if 0.5 < local < obj["out"] - obj["in"] - 0.5:
                b = copy.deepcopy(obj)
                b["id"] = uuid.uuid4().hex[:8]
                b["in"] = obj["in"] + local
                b["start"] = t
                obj["out"] = obj["in"] + local
                self.p["music"].append(b)
                done = True
        if done:
            self.after_edit()
        else:
            self.undo_stack.pop()

    def delete_selected(self) -> None:
        if not self.sel:
            return
        self.snapshot()
        for k in ("clips", "music", "texts"):
            self.p[k] = [c for c in self.p[k] if c["id"] not in self.sel]
        self.sel.clear()
        self.after_edit()

    def duplicate(self) -> None:
        if not self.sel:
            return
        self.snapshot()
        out = []
        for c in self.p["clips"]:
            out.append(c)
            if c["id"] in self.sel:
                d = copy.deepcopy(c)
                d["id"] = uuid.uuid4().hex[:8]
                out.append(d)
        self.p["clips"] = out
        for key in ("texts", "music"):
            for c in list(self.p[key]):
                if c["id"] in self.sel:
                    d = copy.deepcopy(c)
                    d["id"] = uuid.uuid4().hex[:8]
                    d["start"] = c["start"] + (c["dur"] if key == "texts" else c["out"] - c["in"])
                    self.p[key].append(d)
        self.after_edit()

    def precise_trim(self, c: dict | None) -> None:
        if not c or c.get("kind") != "video":
            return
        from ..trim_dialog import TrimDialog
        d = TrimDialog(c["path"], Path(c["path"]).name, c["in"], c["out"], False, None, self,
                       getattr(self.hub, "help", None))
        if d.exec():
            a, b = d.result_range()
            self.snapshot()
            c["in"] = a or 0.0
            c["out"] = b or c["src_dur"]
            self.after_edit()

    def context_menu(self, gpos, obj, t: float = 0.0) -> None:
        m = QMenu(self)
        if obj is not None and obj in self.p["clips"]:
            m.addAction(icons.icon("scissors", MUTED, 16), "Split at the playhead\tS", self.split)
            if obj["kind"] == "video":
                m.addAction(icons.icon("scissors", MUTED, 16), "Trim precisely…", lambda: self.precise_trim(obj))
                m.addAction(icons.icon("sparkle", MUTED, 16), "Remove silences", self.auto_silence)
                m.addAction(icons.icon("film", MUTED, 16), "Split at scene changes", self.auto_scenes)
            m.addAction(icons.icon("text", MUTED, 16), "Add text over this clip", lambda: self.text_for_clip(obj))
            m.addAction(icons.icon("copy", MUTED, 16), "Duplicate\tCtrl+D", self.duplicate)
            if obj["kind"] != "title":
                send = m.addMenu(icons.icon("more", MUTED, 16), "Open in…")
                for key, text, icon, colour, kinds in DOCK:
                    if obj["kind"] in kinds:
                        send.addAction(icons.icon(icon, colour, 16), text,
                                       lambda k=key: self.send_clips_to(k, list(self.sel) or [obj["id"]]))
            m.addSeparator()
            m.addAction(icons.icon("trash", MUTED, 16), "Delete\tDel", self.delete_selected)
        elif obj is not None and obj in self.p["texts"]:
            m.addAction(icons.icon("pencil", MUTED, 16), "Edit text", self.focus_text_edit)
            m.addAction(icons.icon("scissors", MUTED, 16), "Split at the playhead\tS", self.split)
            m.addAction(icons.icon("copy", MUTED, 16), "Duplicate\tCtrl+D", self.duplicate)
            m.addSeparator()
            m.addAction(icons.icon("trash", MUTED, 16), "Delete\tDel", self.delete_selected)
        elif obj is not None:
            m.addAction(icons.icon("scissors", MUTED, 16), "Split here", lambda: self.blade(obj, t))
            m.addAction(icons.icon("copy", MUTED, 16), "Duplicate\tCtrl+D", self.duplicate)
            m.addSeparator()
            m.addAction(icons.icon("trash", MUTED, 16), "Remove music\tDel", self.delete_selected)
        else:
            near = [mk for mk in self.p.get("markers") or [] if abs(mk["t"] - t) < 8 / self.tl.pps]
            for mk in near:
                m.addAction(icons.icon("trash", MUTED, 16), f"Delete {mk.get('name', 'marker')}",
                            lambda mk=mk: (self.p["markers"].remove(mk), self._marks_changed()))
            if self.p.get("inout"):
                m.addAction("Clear In and Out\tAlt+X", self.clear_inout)
            m.addAction(icons.icon("text", MUTED, 16), "Add text here", lambda: self.add_text("title", at=t))
            m.addAction(icons.icon("text", MUTED, 16), "Add a title card", self.add_title)
            m.addAction(icons.icon("plus", MUTED, 16), "Import media…", self.library.browse)
            if self.p["clips"]:
                m.addAction("Select all clips\tCtrl+A", self.select_all)
                m.addAction("Fit the timeline to the window\tShift+Z", self.tl.fit)
        m.exec(gpos)

    # ================================================================== ✦ Auto
    def auto_menu(self) -> None:
        m = QMenu(self)
        m.addAction(icons.icon("sparkle", MUTED, 16), "Remove silences (jump cuts)", self.auto_silence)
        m.addAction(icons.icon("film", MUTED, 16), "Split at scene changes", self.auto_scenes)
        m.addSeparator()
        m.addAction(icons.icon("music", MUTED, 16), "Cut to the beat of the music", self.auto_beats)
        m.addAction(icons.icon("music", MUTED, 16), "Fit photos to the music", self.auto_fit)
        m.addSeparator()
        m.addAction(icons.icon("transition", MUTED, 16), "Crossfade between every clip",
                    lambda: self.apply_transition("fade", 0.5, everywhere=True))
        m.addAction(icons.icon("text", MUTED, 16), "Subtitle box on every clip", self._subs_all)
        m.exec(self.auto_btn.mapToGlobal(self.auto_btn.rect().bottomLeft()))

    def _subs_all(self) -> None:
        self.snapshot()
        s = ed.starts(self.p["clips"])
        for c, a in zip(self.p["clips"], s):
            if c["kind"] != "title":
                self.p["texts"].append(ed.make_text("Subtitle text", a, ed.clip_len(c), "subtitle"))
        self.after_edit()
        self.toast("Added a subtitle to every clip. Click one to type its words.")

    def _targets(self) -> list[int]:
        idx = [i for i, c in enumerate(self.p["clips"]) if c["id"] in self.sel]
        return idx or list(range(len(self.p["clips"])))

    def _run_auto(self, label_: str, fn) -> None:
        self.toast(label_ + "…", ms=60000)
        snap = copy.deepcopy(self.p)

        def done(res):
            new, msg = res
            self.snapshot()
            self.p = new
            self.after_edit()
            self.toast(msg, "Undo", self.undo, ms=8000)
        submit(self.pool, lambda tok: fn(snap), on_done=done,
               on_error=lambda m: self.toast(f"{label_} didn't work: {m.splitlines()[0][:100]}"), parent=self)

    def auto_silence(self) -> None:
        idx = self._targets()

        def fn(p):
            removed = 0
            for i in sorted(idx, reverse=True):
                removed += max(0, ed.remove_silences(p, i) - 1)
            return p, (f"Removed {removed} quiet gap{'s' if removed != 1 else ''}." if removed else
                       "No long silences found.")
        self._run_auto("Finding the quiet bits", fn)

    def auto_scenes(self) -> None:
        idx = self._targets()

        def fn(p):
            made = 0
            for i in sorted(idx, reverse=True):
                made += max(0, ed.split_scenes(p, i) - 1)
            return p, f"Split at {made} scene change{'s' if made != 1 else ''}." if made else "No scene changes found."
        self._run_auto("Looking for scene changes", fn)

    def auto_beats(self) -> None:
        if not self.p["music"]:
            self.toast("Add a song to the music track first.")
            return
        self._run_auto("Listening for the beat", lambda p: (p, f"Lined up {ed.sync_to_beats(p)} cuts with the beat."))

    def auto_fit(self) -> None:
        if not self.p["music"]:
            self.toast("Add a song to the music track first.")
            return
        self.snapshot()
        if ed.fit_to_music(self.p):
            self.after_edit()
            self.toast("Photo timings now fit the music.")

    # ================================================================== thumbnails & waveforms
    def thumb(self, path: str) -> QPixmap | None:
        if not path:
            return None
        if path in self._thumbs:
            return self._thumbs[path]
        self._thumbs[path] = None

        def work(tok):
            import io
            import shutil
            if mediaops.kind_of(path) == "image":
                im, _ = mediaops.open_thumb(path, (320, 200))
                buf = io.BytesIO()
                im.convert("RGB").save(buf, "JPEG", quality=82)
                return buf.getvalue()
            out = mediaops.work_dir("edthumb") / "t.jpg"
            d = engine.probe(path)["duration"] or 0
            engine.frame_at(Path(path), d * 0.3, out, 180)
            data = out.read_bytes() if out.exists() else b""
            shutil.rmtree(out.parent, ignore_errors=True)
            return data

        def done(data):
            pm = QPixmap()
            if data and pm.loadFromData(data):
                self._thumbs[path] = pm
                self.tl.update()
                self.viewer.update()
                self.library.update_thumb(path)
        submit(self.pool, work, on_done=done, on_error=lambda m: None, parent=self)
        return None

    def wave(self, path: str) -> list[float] | None:
        if path in self._waves:
            return self._waves[path]
        self._waves[path] = None

        def work(tok):
            d = engine.probe(path)["duration"] or 0
            return ed.waveform(path, 0, d, 1600) if d else []

        def done(w):
            self._waves[path] = w
            self.tl.update()
        submit(self.pool, work, on_done=done, on_error=lambda m: None, parent=self)
        return None

    # ================================================================== viewer & playback
    def grade_key(self, c: dict) -> str:
        _i, src_t = ed.clip_at(self.p["clips"], self.pos)
        keep = {k: c.get(k) for k in ("id", "path", "grade", "look", "fit", "scale", "pos_x", "pos_y", "rotate",
                                      "flip_h", "flip_v", "crop", "angle")}
        return json.dumps([keep, round(src_t, 2), self.p["settings"]], sort_keys=True)

    def _needs_exact(self, c: dict) -> bool:
        graded = not ed.grade_is_neutral(c.get("grade"), c.get("look", "none")) or c.get("crop") or c.get("angle")
        return c["kind"] == "video" or (c["kind"] == "image" and bool(graded)) or self.page == "color"

    def _request_exact(self) -> None:
        if self.playing or not self.in_workspace():
            return
        i, _ = ed.clip_at(self.p["clips"], self.pos)
        if i < 0:
            return
        c = self.p["clips"][i]
        if not self._needs_exact(c):
            return
        key = self.grade_key(c)
        if self.viewer.graded_key == key:
            return
        self._exact_n += 1
        n = self._exact_n
        p = copy.deepcopy(self.p)
        t = self.pos
        h = int(max(360, min(1080, self.viewer.canvas().height() * self.devicePixelRatioF())))

        want_orig = self.page == "color"
        cid = c["id"]

        def work(tok):
            if n != self._exact_n:
                return None
            import shutil
            out = mediaops.work_dir("edpv") / "f.jpg"
            ok = ed.preview_frame(p, t, out, h)
            data = out.read_bytes() if ok else b""
            orig = b""
            if want_orig:
                for x in p["clips"]:
                    if x["id"] == cid:
                        x["grade"], x["look"] = {}, "none"
                o2 = out.with_name("o.jpg")
                if ed.preview_frame(p, t, o2, h):
                    orig = o2.read_bytes()
            shutil.rmtree(out.parent, ignore_errors=True)
            return data, orig

        def done(res):
            if n != self._exact_n or not res or not res[0]:
                return
            data, orig = res
            pm = QPixmap()
            if pm.loadFromData(data):
                op = QPixmap()
                self.viewer.set_graded(pm, key, op if orig and op.loadFromData(orig) else None)
                if self.page == "color":
                    self.color_page.frame_ready(pm.toImage())
        submit(self.frame_pool, work, on_done=done, on_error=lambda m: None, parent=self)

    def _frame(self, frame) -> None:
        if self._cur is None:
            return
        try:
            img = frame.toImage()
        except Exception:
            return
        if not img.isNull():
            self.viewer.set_frame(img, self._cur[1])

    def _update_tc(self) -> None:
        fps = float(self.p["settings"].get("fps", 30))
        total = ed.total_length(self.p["clips"])
        self.tc.setText(f"{fmt_time(self.pos, fps)} / {fmt_time(total, fps)}")

    def seek(self, t: float) -> None:
        end = max(ed.total_length(self.p["clips"]), self.tl.end_time())
        self.pos = max(0.0, min(t, end))
        self._show(self.pos)
        self._update_tc()
        self.tl.update()
        self.viewer.update()
        if not self.playing:
            self.exact_timer.start()

    def step(self, frames: int) -> None:
        fps = float(self.p["settings"].get("fps", 30))
        self.seek(round(self.pos * fps + frames) / fps)

    def _jump(self, d: int) -> None:
        """Up/Down: jump to the previous/next cut."""
        pts = sorted({0.0, *ed.starts(self.p["clips"]), ed.total_length(self.p["clips"])})
        if d < 0:
            cand = [x for x in pts if x < self.pos - 0.01]
            self.seek(cand[-1] if cand else 0.0)
        else:
            cand = [x for x in pts if x > self.pos + 0.01]
            if cand:
                self.seek(cand[0])

    def _show(self, t: float) -> None:
        i, src_t = ed.clip_at(self.p["clips"], t)
        if i < 0:
            self._cur = None
            return
        c = self.p["clips"][i]
        if c["kind"] != "video" or self.player is None:
            self._cur = (c["id"], c.get("path"))
            return
        if self._cur is None or self._cur[1] != c["path"]:
            self.player.setSource(QUrl.fromLocalFile(c["path"]))
        self._cur = (c["id"], c["path"])
        self.player.setPlaybackRate(float(c.get("speed", 1.0)))
        if self.audio_out is not None:
            muted = c.get("mute") or self.track_state().get("video")
            self.audio_out.setVolume(0 if muted else min(1.0, float(c.get("volume", 1.0))))
        self.player.setPosition(int(src_t * 1000))
        if self.playing:
            self.player.play()
        else:
            self.player.pause()

    def preview_clip(self, c: dict, left: bool) -> None:
        if c["kind"] != "video" or self.player is None:
            return
        if self._cur is None or self._cur[1] != c["path"]:
            self.player.setSource(QUrl.fromLocalFile(c["path"]))
        self._cur = (c["id"], c["path"])
        self.player.setPosition(int((c["in"] if left else max(0.0, c["out"] - 0.05)) * 1000))
        self.player.pause()

    def _play(self) -> None:
        if not self.playing:
            self.toggle_play()

    def _pause(self) -> None:
        if self.playing:
            self.toggle_play()

    def toggle_play(self) -> None:
        if not self.p["clips"] and not self.playing:
            return
        self.playing = not self.playing
        self.play_btn.setIcon(icons.icon("pause" if self.playing else "play", "#eceef2", 20))
        if self.playing:
            if self.pos >= ed.total_length(self.p["clips"]) - 0.05:
                self.pos = 0.0
            self._cur = None
            self._show(self.pos)
            self._clock = None
            self._sync_music(True)
            self.tick.start()
        else:
            self.tick.stop()
            if self.player is not None:
                self.player.pause()
            self._sync_music(False)
            self.exact_timer.start()
        self.viewer.update()

    def _sync_music(self, play: bool) -> None:
        if self.music_player is None:
            return
        if not play or self.track_state().get("music"):
            self.music_player.pause()
            return
        for m in self.p["music"]:
            if m["start"] <= self.pos < m["start"] + (m["out"] - m["in"]) and not m.get("mute"):
                self.music_player.setSource(QUrl.fromLocalFile(m["path"]))
                self.music_out.setVolume(min(1.0, float(m.get("volume", 0.8))))
                self.music_player.setPosition(int((m["in"] + self.pos - m["start"]) * 1000))
                self.music_player.play()
                self._music_cur = m["id"]
                return
        self._music_cur = None
        self.music_player.stop()

    def _tick(self) -> None:
        import time
        clips = self.p["clips"]
        i, _ = ed.clip_at(clips, self.pos)
        if i < 0:
            self.toggle_play()
            return
        c = clips[i]
        st = ed.starts(clips)[i]
        now = time.monotonic()
        if c["kind"] == "video" and self.player is not None and self._cur and self._cur[0] == c["id"]:
            sp = float(c.get("speed", 1.0))
            t = max(st + (self.player.position() / 1000 - c["in"]) / sp, self.pos)
        else:
            t = self.pos + (now - (self._clock or now))
        self._clock = now
        end = st + ed.clip_len(c)
        total = ed.total_length(clips)
        if t >= total - 0.02:
            self.pos = total
            self.toggle_play()
            self.tl.update()
            return
        if t >= end - 0.02 or (i + 1 < len(clips) and t >= ed.starts(clips)[i + 1]):
            self.pos = ed.starts(clips)[i + 1] if i + 1 < len(clips) else end
            self._cur = None
            self._show(self.pos)
        else:
            self.pos = t
        if self.music_player is not None:
            want = next((m["id"] for m in self.p["music"]
                         if m["start"] <= self.pos < m["start"] + m["out"] - m["in"] and not m.get("mute")), None)
            if want != self._music_cur:
                self._sync_music(True)
        self._update_tc()
        if self.tl.t2x(self.pos) > self.tl.width() - 30:
            self.tl.offset = max(0.0, self.pos - 2)
            self.sync_scroll()
        self.tl.update()
        self.viewer.update()

    # ================================================================== scrolling / zoom
    def _zoom(self, f: float) -> None:
        self.tl.pps = max(1.0, min(800.0, self.tl.pps * f))
        self.tl.offset = max(0.0, self.pos - ((self.tl.width() - HEAD) / 2) / self.tl.pps)
        self.tl.update()
        self.sync_scroll()

    def _zoom_slider(self, v: int) -> None:
        import math
        pps = math.exp(math.log(800.0) * v / 1000)
        if abs(pps - self.tl.pps) / self.tl.pps > 0.01:
            self.tl.pps = pps
            self.tl.update()
            self.sync_scroll(slider=False)

    def sync_scroll(self, slider: bool = True) -> None:
        import math
        if not hasattr(self, "tl"):
            return
        total = self.tl.end_time() * 1.05 + 1
        visible = (self.tl.width() - HEAD) / max(1.0, self.tl.pps)
        self.hscroll.blockSignals(True)
        self.hscroll.setRange(0, max(0, int((total - visible) * 10)))
        self.hscroll.setPageStep(max(1, int(visible * 10)))
        self.hscroll.setValue(int(self.tl.offset * 10))
        self.hscroll.blockSignals(False)
        self.hscroll.setVisible(total > visible + 0.5)
        if slider:
            self.zoom.blockSignals(True)
            self.zoom.setValue(int(1000 * math.log(max(1.0, self.tl.pps)) / math.log(800.0)))
            self.zoom.blockSignals(False)

    def _scrolled(self, v: int) -> None:
        self.tl.offset = v / 10
        self.tl.update()

    # ================================================================== drag clips out to other tools
    def _drag_out(self, ids: list[str]) -> None:
        clips = [c for c in self.p["clips"] if c["id"] in ids and c["kind"] != "title"]
        if not clips:
            return
        md = QMimeData()
        md.setUrls([QUrl.fromLocalFile(c["path"]) for c in clips])
        md.setData(CLIP_MIME, ",".join(c["id"] for c in clips).encode())
        drag = QDrag(self)
        drag.setMimeData(md)
        pm = self.thumb(clips[0]["path"])
        if pm is not None and not pm.isNull():
            drag.setPixmap(pm.scaledToHeight(56, Qt.SmoothTransformation))
        self.dock.show()
        drag.exec(Qt.CopyAction)
        self.dock.hide()

    def send_clips_to(self, tool_key: str, ids: list[str]) -> None:
        clips = [c for c in self.p["clips"] if c["id"] in ids and c["kind"] != "title"]
        kinds = next((k for key, _t, _i, _c, k in DOCK if key == tool_key), ("video", "image"))
        clips = [c for c in clips if c["kind"] in kinds]
        if not clips:
            self.toast("That tool can't use those clips.")
            return
        self.toast(f"Getting {len(clips)} clip{'s' if len(clips) != 1 else ''} ready…", ms=30000)

        def work(tok):
            out = []
            for c in clips:
                trimmed = c["kind"] == "video" and (c["in"] > 0.05 or c["out"] < c["src_dur"] - 0.05)
                out.append(ed.extract_part(c) if trimmed else c["path"])
            return out

        def done(files):
            self.hub.toast.dismiss()
            self.hub._send_files(tool_key, files)
        submit(self.render_pool, work, on_done=done,
               on_error=lambda m: self.toast(m.splitlines()[0][:140]), parent=self)

    # ================================================================== export
    def export(self) -> None:
        self.switch_page("deliver")

    def _snapshot_for_render(self) -> dict:
        project = copy.deepcopy(self.p)
        tracks = project.get("tracks", {})
        if tracks.get("video"):
            for c in project["clips"]:
                c["mute"] = True
        if tracks.get("music"):
            project["music"] = []
        if tracks.get("text"):
            project["texts"] = []
        return project

    def queue_job(self, opts: dict, name: str, folder: str, preset: str = "") -> JobCard:
        """A Render Queue job (Deliver page). It renders the edit as it is when the job starts."""
        job = Job(next((c["path"] for c in self.p["clips"] if c.get("path")), name))
        job.name = name
        job.kind = "audio" if opts["format"] == "wav" else "video"
        job.info = preset
        first = next((c for c in self.p["clips"] if c["kind"] != "title"), None)
        if first is not None and self.thumb(first["path"]) is not None:
            job.thumb = self.thumb(first["path"])
        card = JobCard(job, "Render")
        card.start_req.connect(lambda j: self._render_job(j, opts, folder))
        card.redo_req.connect(lambda j: self._render_job(j, opts, folder, replace=True))
        card.remove_req.connect(lambda j: (card.setParent(None), card.deleteLater()))
        card.cancel_req.connect(lambda j: j.handle and j.handle.cancel())
        card.renamed.connect(lambda j, o, n: self.hub.history.update_path(o, n, Path(n).stem))
        job.set("ready", f"{preset} · waiting")
        return card

    def _render_job(self, job: Job, opts: dict, folder: str, replace: bool = False) -> None:
        project = self._snapshot_for_render()
        old = copy.copy(job) if replace and job.outputs else None
        name = job.name
        job.set("working", "Waiting to render…", -1)

        def done(out):
            job.outputs = replace_output(self.hub.history, old, [str(out)])
            job.set("done", "Done", 1.0)
            o = job.outputs[0]
            self.hub.history.add(title=Path(o).stem, url="", fmt=Path(o).suffix.lstrip("."), quality="",
                                 normalized=0, path=o, size=os.path.getsize(o), site="Video Editor")
            self.hub.notify_done()

        job.handle = submit(self.render_pool, lambda prog, tok: ed.render(project, folder, name, opts, prog, tok),
                            on_progress=lambda f, t: (setattr(job, "progress", f), job.set("working", t)),
                            on_done=done, on_error=lambda m: (setattr(job, "error", m), job.set("error")),
                            on_cancel=lambda: job.set("cancelled"), parent=self)

    def _exports_vis(self) -> None:
        QTimer.singleShot(0, lambda: self.exports.setVisible(self.results.count() > 0))

    def _jobs(self) -> list[Job]:
        q = self.deliver_page.queue
        return [q.itemAt(i).widget().job for i in range(q.count()) if q.itemAt(i).widget()]

    def busy_count(self) -> int:
        return sum(1 for j in self._jobs() if j.busy)

    def overall_progress(self) -> list[float]:
        return [max(0.0, j.progress) for j in self._jobs() if j.busy]

    def browse(self) -> None:                       # Ctrl+O from the main window
        if self.in_workspace():
            self.library.browse()
        else:
            self.new_project_dialog()

    # page-level drops
    def dragEnterEvent(self, e) -> None:
        if e.mimeData().hasUrls() and not e.mimeData().hasFormat(CLIP_MIME):
            e.acceptProposedAction()

    def dropEvent(self, e) -> None:
        files = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        if not files:
            return
        e.acceptProposedAction()
        if self.in_workspace():
            self.import_files(files, self.library.current_bin())
        else:
            self.add_files(files)

    def showEvent(self, e) -> None:
        super().showEvent(e)
        if not self.in_workspace():
            self.browser.reload()

    def hideEvent(self, e) -> None:
        super().hideEvent(e)
        if self.playing:
            self.toggle_play()
        self._save()

    def shutdown(self) -> None:
        try:
            self._save()
        except OSError:
            pass
