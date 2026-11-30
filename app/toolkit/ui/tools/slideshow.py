"""Slideshow Maker: photos, video clips and music → MP4 with transitions and slow zoom/pan."""
from __future__ import annotations

import io
import os
import random
from pathlib import Path

from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QFileDialog, QFrame, QHBoxLayout, QLabel, QLineEdit,
                               QListView, QListWidget, QListWidgetItem, QMenu, QMessageBox, QPlainTextEdit,
                               QPushButton, QScrollArea, QStyle, QStyledItemDelegate, QVBoxLayout, QWidget)

from ... import editor, engine, fileops, mediaops
from ...settings import settings
from ...workers import make_pool, submit
from .. import icons
from ..helpmode import set_help
from ..jobtool import Job, JobCard, remove_card_for, replace_output, folder_link
from ..theme import ACCENT, MUTED, TRIM_YELLOW
from ..widgets import FlowLayout, NumberEdit
from .common import check, combo, label

TRANSITIONS = [("fade", "Crossfade"), ("dissolve", "Dissolve"), ("fadeblack", "Fade through black"),
               ("slideleft", "Slide"), ("smoothleft", "Smooth slide"), ("circleopen", "Circle"),
               ("none", "None (straight cut)")]
ROLE_PATH, ROLE_KIND, ROLE_DUR = Qt.UserRole, Qt.UserRole + 1, Qt.UserRole + 2
DEFAULTS = {"ss_fit": True, "ss_per": 4.0, "ss_xf": 1.0, "ss_trans": "fade", "ss_motion": True, "ss_fill": "fit",
            "ss_size": "1080p", "ss_vsound": True, "ss_duck": True, "ss_duck_level": 0.2}


def _date_taken(path: str) -> float:
    try:
        from PIL import Image
        ex = Image.open(path).getexif()
        val = ex.get_ifd(0x8769).get(0x9003) or ex.get(0x0132)
        if val:
            import datetime as dt
            return dt.datetime.strptime(str(val)[:19], "%Y:%m:%d %H:%M:%S").timestamp()
    except Exception:
        pass
    try:
        return os.path.getmtime(path)
    except OSError:
        return 0.0


class TileDelegate(QStyledItemDelegate):
    """Draws each item as a thumbnail with its position number (and length, for videos)."""
    SIZE = QSize(164, 112)

    def sizeHint(self, option, index) -> QSize:
        return self.SIZE

    def paint(self, p: QPainter, option, index) -> None:
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(option.rect).adjusted(5, 5, -5, -5)
        sel = bool(option.state & QStyle.State_Selected)
        path = QPainterPath()
        path.addRoundedRect(r, 10, 10)
        p.fillPath(path, QColor("#1d2128"))
        icon: QIcon = index.data(Qt.DecorationRole)
        if icon is not None:
            pm = icon.pixmap(QSize(int(r.width()), int(r.height())))
            if not pm.isNull():
                src = QRectF(pm.rect())
                scale = max(r.width() / src.width(), r.height() / src.height())
                w, h = r.width() / scale, r.height() / scale
                crop = QRectF((src.width() - w) / 2, (src.height() - h) / 2, w, h)
                p.setClipPath(path)
                p.drawPixmap(r, pm, crop)
                p.setClipping(False)
        if sel:
            p.setPen(QColor(ACCENT))
            pen = p.pen()
            pen.setWidthF(2.5)
            p.setPen(pen)
            p.drawRoundedRect(r, 10, 10)
        f = QFont(option.font)
        f.setPointSizeF(8.5)
        f.setBold(True)
        p.setFont(f)
        num = str(index.row() + 1)
        nb = QRectF(r.left() + 6, r.top() + 6, max(22, p.fontMetrics().horizontalAdvance(num) + 12), 20)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(0, 0, 0, 170))
        p.drawRoundedRect(nb, 10, 10)
        p.setPen(QColor("white"))
        p.drawText(nb, Qt.AlignCenter, num)
        if index.data(ROLE_KIND) == "video":
            d = index.data(ROLE_DUR) or 0
            txt = f"▶ {engine.fmt_time(d, ms=False)}"
            w = p.fontMetrics().horizontalAdvance(txt) + 14
            vb = QRectF(r.right() - w - 6, r.bottom() - 26, w, 20)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(TRIM_YELLOW))
            p.drawRoundedRect(vb, 10, 10)
            p.setPen(QColor("#2b2410"))
            p.drawText(vb, Qt.AlignCenter, txt)
        p.restore()


class MediaGrid(QListWidget):
    """Re-orderable grid of photos and clips: drag to move, Delete to remove, drop files to add."""

    def paintEvent(self, e) -> None:
        super().paintEvent(e)
        if self.count() == 0:
            from ..widgets import paint_empty
            paint_empty(self, "photos", "Drop photos and video clips here", "Or click “Add photos or clips”. Drag them into any order, then add music on the right.")

    def __init__(self, on_files) -> None:
        super().__init__()
        self.on_files = on_files
        # ListMode + left-to-right wrapping: dragging really changes the order (IconMode only moves icons)
        self.setViewMode(QListView.ListMode)
        self.setFlow(QListView.LeftToRight)
        self.setWrapping(True)
        self.setResizeMode(QListView.Adjust)
        self.setUniformItemSizes(True)
        self.setItemDelegate(TileDelegate(self))
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDropIndicatorShown(True)
        self.setDragDropMode(QAbstractItemView.InternalMove)
        self.setDefaultDropAction(Qt.MoveAction)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setSpacing(2)
        self.setStyleSheet("QListWidget { background: #15181d; border-radius: 14px; border: none; padding: 8px; "
                           "outline: none; } QListWidget::item { background: transparent; }")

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
        if e.key() in (Qt.Key_Delete, Qt.Key_Backspace):
            self.parent_tool.remove_selected()
        elif e.modifiers() & Qt.ControlModifier and e.key() in (Qt.Key_Left, Qt.Key_Up):
            self.parent_tool.move_selected(-1)
        elif e.modifiers() & Qt.ControlModifier and e.key() in (Qt.Key_Right, Qt.Key_Down):
            self.parent_tool.move_selected(1)
        else:
            super().keyPressEvent(e)


class SlideshowTool(QWidget):
    key = "slideshow"
    title = "Slideshow Maker"

    def __init__(self, hub) -> None:
        super().__init__()
        self.hub = hub
        self.pool = make_pool(3)
        self.render_pool = make_pool(1)
        self.music: list[tuple[str, float]] = []
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(18)

        # ---------------- items (left)
        left = QVBoxLayout()
        left.setSpacing(10)
        top = QHBoxLayout()
        top.setSpacing(8)
        self.count = QLabel("Photos & clips")
        self.count.setObjectName("h2")
        top.addWidget(self.count)
        top.addStretch(1)
        add = QPushButton("Add photos or clips")
        add.setObjectName("primary")
        add.setIcon(icons.icon("plus", "#ffffff", 14))
        add.clicked.connect(self.browse)
        set_help(add, "Add", "Add photos and video clips (iPhone HEIC works). You can also drag files or whole "
                             "folders onto the grid.")
        top.addWidget(add)
        sort = QPushButton("Order")
        sort.setIcon(icons.icon("shuffle", "#c9ced8", 14))
        m = QMenu(self)
        m.addAction("By date taken", lambda: self._sort("date"))
        m.addAction("By file name", lambda: self._sort("name"))
        m.addAction("Shuffle", lambda: self._sort("shuffle"))
        m.addAction("Reverse", lambda: self._sort("reverse"))
        sort.setMenu(m)
        set_help(sort, "Order", "Sort everything at once. For a custom order, drag tiles around, or select one "
                                "and use the arrow buttons (or Ctrl+←/→).")
        top.addWidget(sort)
        left.addLayout(top)

        self.grid = MediaGrid(self.add_paths)
        self.grid.parent_tool = self
        set_help(self.grid, "Your slideshow", "Plays left to right, top to bottom. Drag tiles to change the order. "
                                              "Select tiles and press Delete to remove them. Videos (yellow badge) "
                                              "play in full with their own sound.")
        self.grid.model().rowsInserted.connect(lambda *_: self._update())
        self.grid.model().rowsRemoved.connect(lambda *_: self._update())
        self.grid.model().rowsMoved.connect(lambda *_: self._update())
        self.grid.itemSelectionChanged.connect(self._sel_changed)
        left.addWidget(self.grid, 1)

        edit = FlowLayout(None, 8, 8)               # wraps on a narrow window
        self.b_left = QPushButton("Move earlier")
        self.b_left.setIcon(icons.icon("chevron-left", "#c9ced8", 14))
        self.b_left.clicked.connect(lambda: self.move_selected(-1))
        self.b_right = QPushButton("Move later")
        self.b_right.setIcon(icons.icon("chevron-right", "#c9ced8", 14))
        self.b_right.clicked.connect(lambda: self.move_selected(1))
        self.b_remove = QPushButton("Remove")
        self.b_remove.setObjectName("ghost")
        self.b_remove.setIcon(icons.icon("trash", MUTED, 14))
        self.b_remove.clicked.connect(self.remove_selected)
        for b in (self.b_left, self.b_right, self.b_remove):
            edit.addWidget(b)
        self.b_clear = QPushButton("Clear all")
        self.b_clear.setObjectName("ghost")
        self.b_clear.clicked.connect(self.clear_items)
        set_help(self.b_clear, "Clear all", "Removes every photo and clip (you can Undo). Music and settings stay.")
        edit.addWidget(self.b_clear)
        self.b_reset = QPushButton("Start over")
        self.b_reset.setObjectName("ghost")
        self.b_reset.clicked.connect(self.reset)
        set_help(self.b_reset, "Start over", "Clears photos, clips, music and text, and puts every setting back "
                                             "to its default.")
        edit.addWidget(self.b_reset)
        edit.addWidget(folder_link())                 # where it's saved (same as every tool)
        left.addLayout(edit)
        self.results = QVBoxLayout()
        self.results.setSpacing(10)
        left.addLayout(self.results)
        lay.addLayout(left, 1)

        # ---------------- settings (right)
        panel = QFrame()
        panel.setObjectName("card")
        panel.setFixedWidth(330)
        self.panel = panel
        pv = QVBoxLayout(panel)
        self.pv = pv
        pv.setContentsMargins(18, 16, 18, 16)
        pv.setSpacing(10)

        # expected length - always visible at the top
        self.len_big = QLabel("0:00")
        self.len_big.setStyleSheet(f"font-size: 22pt; font-weight: 700; color: {TRIM_YELLOW};")
        self.len_cap = QLabel("Expected length")
        self.len_cap.setProperty("muted", True)
        self.len_detail = QLabel("")
        self.len_detail.setProperty("muted", True)
        self.len_detail.setWordWrap(False)   # lines are broken by hand so the panel never squashes them
        self.len_detail.setStyleSheet("font-size: 9pt;")
        set_help(self.len_big, "Expected length", "Worked out from the number of photos, how long each one shows, "
                                                  "the transition length and any video clips.")
        pv.addWidget(self.len_cap)
        pv.addWidget(self.len_big)
        pv.addWidget(self.len_detail)
        pv.addSpacing(4)

        pv.addWidget(self._h("Music"))
        self.music_list = QLabel("No music yet")
        self.music_list.setProperty("muted", True)
        self.music_list.setWordWrap(True)
        pv.addWidget(self.music_list)
        mrow = QHBoxLayout()
        madd = QPushButton("Add music")
        madd.setIcon(icons.icon("music", "#c9ced8", 14))
        madd.clicked.connect(self.browse_music)
        set_help(madd, "Music", "Add one or more songs. They play one after another and fade out at the end.")
        mrow.addWidget(madd)
        mclr = QPushButton("Remove music")
        mclr.setObjectName("ghost")
        mclr.clicked.connect(lambda: (self.music.clear(), self._update()))
        mrow.addWidget(mclr)
        mrow.addStretch(1)
        pv.addLayout(mrow)

        pv.addSpacing(4)
        pv.addWidget(self._h("Timing"))
        self.fit = check("Fit photos to the music", "ss_fit", True, "Fit to music",
                         "Works out how long each photo shows so the slideshow ends with the music.")
        self.fit.toggled.connect(lambda _: self._update())
        pv.addWidget(self.fit)
        self.per_row = QWidget()
        prow = QHBoxLayout(self.per_row)
        prow.setContentsMargins(0, 0, 0, 0)
        prow.addWidget(label("Each photo shows for"))
        self.per = NumberEdit(float(settings.raw().value("ss_per", 4.0)), 0.5, 30, 1, "s", 56)
        self.per.valueChanged.connect(lambda v: (settings.set("ss_per", v), self._update()))
        set_help(self.per, "Photo time", "How long each photo is fully on screen. Transitions are added on top, "
                                         "so 3 s with a 1 s crossfade feels like 3 s per photo.")
        prow.addWidget(self.per)
        prow.addStretch(1)
        pv.addWidget(self.per_row)
        self.auto_lbl = QLabel("")
        self.auto_lbl.setProperty("muted", True)
        pv.addWidget(self.auto_lbl)
        xrow = QHBoxLayout()
        xrow.addWidget(label("Transition"))
        self.transition = combo(TRANSITIONS, "ss_trans", "fade")
        self.transition.currentIndexChanged.connect(lambda _: self._update())
        set_help(self.transition, "Transition", "How one photo changes to the next.")
        xrow.addWidget(self.transition, 1)
        pv.addLayout(xrow)
        self.xf_row = QWidget()
        xr = QHBoxLayout(self.xf_row)
        xr.setContentsMargins(0, 0, 0, 0)
        xr.addWidget(label("Transition length"))
        self.xf = combo([(0.5, "0.5 s (quick)"), (1.0, "1 s"), (1.5, "1.5 s"), (2.0, "2 s (slow)")], "ss_xf", 1.0)
        self.xf.currentIndexChanged.connect(lambda _: self._update())
        xr.addWidget(self.xf, 1)
        pv.addWidget(self.xf_row)

        pv.addSpacing(4)
        pv.addWidget(self._h("Look"))
        self.motion = check("Slow zoom && pan (Ken Burns)", "ss_motion", True, "Ken Burns effect",
                            "Gently zooms and pans across each photo so the slideshow feels alive.")
        pv.addWidget(self.motion)
        self.fill = combo([("fit", "Show whole picture (blurred edges)"), ("crop", "Fill the screen (crop)")],
                          "ss_fill", "fit")
        set_help(self.fill, "Fit", "Portrait photos and phone videos either show in full with a soft blurred "
                                   "backdrop, or are cropped to fill the screen.")
        pv.addWidget(self.fill)
        self.size = combo([("1080p", "1080p (Full HD)"), ("720p", "720p (smaller file)"), ("4k", "4K (slow)")],
                          "ss_size", "1080p")
        pv.addWidget(self.size)

        pv.addSpacing(4)
        self.video_h = self._h("Video clips")
        pv.addWidget(self.video_h)
        self.vsound = check("Play the clips' own sound", "ss_vsound", True, "Clip sound",
                            "Keeps the sound recorded in your video clips.")
        self.duck = check("Lower the music while clips play", "ss_duck", True, "Dip music",
                          "Smoothly turns the music down during video clips so you can hear them, then back up.")
        self.duck_level = combo([(0.2, "Music quiet (20%)"), (0.4, "Music half (40%)"), (0.0, "Music off")],
                                "ss_duck_level", 0.2)
        self.vsound.toggled.connect(lambda _: self._update())
        self.duck.toggled.connect(lambda _: self._update())
        self.video_box = QWidget()
        vb = QVBoxLayout(self.video_box)
        vb.setContentsMargins(0, 0, 0, 0)
        vb.setSpacing(8)
        for w in (self.vsound, self.duck, self.duck_level):
            vb.addWidget(w)
        pv.addWidget(self.video_box)

        pv.addSpacing(4)
        pv.addWidget(self._h("Title slide (optional)"))
        self.title_edit = QPlainTextEdit()
        self.title_edit.setPlaceholderText("e.g. Year 6 Farewell\n2026")
        self.title_edit.setFixedHeight(66)
        self.title_edit.setStyleSheet("QPlainTextEdit { background: #232730; border-radius: 8px; padding: 6px; "
                                      "border: none; }")
        self.title_edit.textChanged.connect(self._update)
        set_help(self.title_edit, "Title slide", "Text shown on a dark opening slide. Leave empty for none.")
        pv.addWidget(self.title_edit)
        self.name = QLineEdit()
        self.name.setPlaceholderText("File name: Slideshow")
        pv.addWidget(self.name)
        pv.addStretch(1)
        self.make = QPushButton("Make slideshow")
        self.make.setObjectName("primary")
        self.make.setMinimumHeight(42)
        self.make.setIcon(icons.icon("photos", "#ffffff", 16))
        self.make.clicked.connect(self.run)
        set_help(self.make, "Make slideshow", "Renders the MP4 in the background, so you can keep working.")
        pv.addWidget(self.make)
        self.to_ed = QPushButton("Continue in Video Editor")
        self.to_ed.setObjectName("ghost")
        self.to_ed.setIcon(icons.icon("film", MUTED, 14))
        self.to_ed.clicked.connect(self.to_editor)
        set_help(self.to_ed, "Continue in Video Editor", "Opens the slideshow in the Video Editor as separate "
                                                          "slides, with the same timings, transitions and music, so "
                                                          "you can fine-tune it: captions, trims, titles and more.")
        pv.addWidget(self.to_ed)
        side = QScrollArea()
        side.setWidgetResizable(True)
        side.setFixedWidth(348)
        side.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        side.setWidget(panel)
        lay.addWidget(side)
        self._sel_changed()
        self._update()

    def _h(self, text: str) -> QLabel:
        l = QLabel(text)
        l.setStyleSheet("font-weight: 600;")
        return l

    # ---------------- items
    def browse(self) -> None:
        exts = sorted(mediaops.IMAGE_EXT | mediaops.VIDEO_EXT)
        files, _ = QFileDialog.getOpenFileNames(self, "Choose photos or video clips", str(Path.home()),
                                                "Photos & videos (" + " ".join(f"*{e}" for e in exts) + ")")
        self.add_paths(files)

    def add_paths(self, paths: list[str]) -> int:
        n = 0
        files = fileops.expand_paths(paths)
        for p in files:
            k = mediaops.kind_of(p)
            if k not in ("image", "video"):
                continue
            kind = "video" if k == "video" else "photo"
            it = QListWidgetItem(icons.icon("video" if kind == "video" else "image", "#4a515e", 32), "")
            it.setData(ROLE_PATH, p)
            it.setData(ROLE_KIND, kind)
            it.setData(ROLE_DUR, 0.0)
            it.setToolTip(Path(p).name)
            it.setFlags(it.flags() & ~Qt.ItemIsDropEnabled)
            self.grid.addItem(it)
            n += 1
            submit(self.pool, lambda tok, p=p, kind=kind: self._thumb(p, kind),
                   on_done=lambda res, it=it: self._set_thumb(it, res), on_error=lambda m: None, parent=self)
        for m in [p for p in files if mediaops.kind_of(p) == "audio"]:
            self._add_music(m)
            n += 1
        return n

    @staticmethod
    def _thumb(path: str, kind: str):
        dur = 0.0
        if kind == "video":
            info = engine.probe(path)
            dur = float(info["duration"] or 0)
            out = mediaops.work_dir("ssthumb") / "t.jpg"
            engine.frame_at(Path(path), dur * 0.3, out, 200)
            data = out.read_bytes() if out.exists() else b""
            import shutil
            shutil.rmtree(out.parent, ignore_errors=True)
            return data, dur
        im, _full = mediaops.open_thumb(path, (320, 220))
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=80)
        return buf.getvalue(), dur

    def _set_thumb(self, item: QListWidgetItem, res) -> None:
        data, dur = res
        pm = QPixmap()
        if data and pm.loadFromData(data):
            item.setIcon(QIcon(pm))
        if dur:
            item.setData(ROLE_DUR, dur)
        self._update()

    def _all_items(self) -> list[QListWidgetItem]:
        return [self.grid.item(i) for i in range(self.grid.count())]

    def items(self) -> list[dict]:
        return [{"path": it.data(ROLE_PATH), "kind": "video" if it.data(ROLE_KIND) == "video" else "image",
                 "dur": it.data(ROLE_DUR) or 0} for it in self._all_items()]

    def _sort(self, how: str) -> None:
        items = [self.grid.takeItem(0) for _ in range(self.grid.count())]
        if how == "date":
            items.sort(key=lambda it: _date_taken(it.data(ROLE_PATH)))
        elif how == "name":
            items.sort(key=lambda it: Path(it.data(ROLE_PATH)).name.lower())
        elif how == "shuffle":
            random.shuffle(items)
        else:
            items.reverse()
        for it in items:
            self.grid.addItem(it)

    def move_selected(self, d: int) -> None:
        rows = sorted(self.grid.row(i) for i in self.grid.selectedItems())
        if not rows:
            return
        if (d < 0 and rows[0] == 0) or (d > 0 and rows[-1] == self.grid.count() - 1):
            return
        order = rows if d < 0 else list(reversed(rows))
        moved = []
        for r in order:
            it = self.grid.takeItem(r)
            self.grid.insertItem(r + d, it)
            moved.append(it)
        self.grid.clearSelection()
        for it in moved:
            it.setSelected(True)
        self.grid.scrollToItem(moved[0])
        self._update()

    def remove_selected(self) -> None:
        sel = self.grid.selectedItems()
        if not sel:
            return
        taken = sorted(((self.grid.row(i), i) for i in sel), key=lambda t: t[0])
        for r, it in reversed(taken):
            self.grid.takeItem(r)
        self.hub.toast.show_message(f"Removed {len(taken)} item{'s' if len(taken) != 1 else ''}", "Undo",
                                    lambda: [self.grid.insertItem(r, it) for r, it in taken])

    def clear_items(self) -> None:
        taken = [(i, it) for i, it in enumerate(self.grid.takeItem(0) for _ in range(self.grid.count()))]
        if taken:
            self.hub.toast.show_message(f"Cleared {len(taken)} item{'s' if len(taken) != 1 else ''}", "Undo",
                                        lambda: [self.grid.insertItem(r, it) for r, it in taken])

    def reset(self) -> None:
        if self.grid.count() or self.music or self.title_edit.toPlainText().strip():
            if QMessageBox.question(self, "Start over", "Clear everything and reset all slideshow settings?"
                                    ) != QMessageBox.Yes:
                return
        self.grid.clear()
        self.music.clear()
        self.title_edit.clear()
        self.name.clear()
        for k, v in DEFAULTS.items():
            settings.set(k, v)
        self.fit.setChecked(True)
        self.per.setValue(4.0)
        self.xf.setCurrentIndex(self.xf.findData(1.0))
        self.transition.setCurrentIndex(self.transition.findData("fade"))
        self.motion.setChecked(True)
        self.fill.setCurrentIndex(self.fill.findData("fit"))
        self.size.setCurrentIndex(self.size.findData("1080p"))
        self.vsound.setChecked(True)
        self.duck.setChecked(True)
        self.duck_level.setCurrentIndex(self.duck_level.findData(0.2))
        for i in reversed(range(self.results.count())):
            w = self.results.itemAt(i).widget()
            if w:
                w.setParent(None)
        self._update()

    def _sel_changed(self) -> None:
        n = len(self.grid.selectedItems())
        for b in (self.b_left, self.b_right, self.b_remove):
            b.setEnabled(n > 0)

    # ---------------- music
    def browse_music(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(self, "Choose music", str(Path.home()),
                                                "Audio (" + " ".join(f"*{e}" for e in sorted(mediaops.AUDIO_EXT)) + ")")
        for f in files:
            self._add_music(f)

    def _add_music(self, path: str) -> None:
        def done(d):
            self.music.append((path, d or 0))
            self._update()
        submit(self.pool, lambda tok: engine.probe(path)["duration"], on_done=done,
               on_error=lambda m: self.hub.toast.show_message(f"Couldn't read {Path(path).name}"), parent=self)

    # ---------------- expected length
    def _xf(self) -> float:
        return 0.04 if self.transition.currentData() == "none" else float(self.xf.currentData())

    def _update(self) -> None:
        items = self.items()
        n_ph = sum(1 for i in items if i["kind"] == "image")
        n_vid = len(items) - n_ph
        has_title = bool(self.title_edit.toPlainText().strip())
        parts = []
        if n_ph:
            parts.append(f"{n_ph} photo{'s' if n_ph != 1 else ''}")
        if n_vid:
            parts.append(f"{n_vid} clip{'s' if n_vid != 1 else ''}")
        self.count.setText("Photos & clips" + (f"  ·  {', '.join(parts)}" if parts else ""))
        self.music_list.setText("\n".join(f"♪  {Path(p).stem}  ({engine.fmt_time(d, ms=False)})"
                                          for p, d in self.music) or "No music yet")
        mlen = sum(d for _, d in self.music)
        fit = self.fit.isChecked() and bool(self.music)
        self.per_row.setVisible(not fit)
        self.xf_row.setVisible(self.transition.currentData() != "none")
        self.video_h.setVisible(n_vid > 0)
        self.video_box.setVisible(n_vid > 0)
        self.duck.setEnabled(self.vsound.isChecked() and bool(self.music))
        self.duck_level.setEnabled(self.duck.isEnabled() and self.duck.isChecked())
        self.b_clear.setEnabled(self.grid.count() > 0)
        seq = ([{"kind": "title"}] if has_title else []) + \
              [{"kind": "video" if i["kind"] == "video" else "photo", "dur": i["dur"]} for i in items]
        if not items:
            self.len_big.setText("0:00")
            self.len_detail.setText("Add photos or clips to see\nhow long the slideshow will be.")
            self.auto_lbl.setText("")
            self.make.setEnabled(False)
            self.to_ed.setEnabled(False)
            self._fit_panel()
            return
        xf = self._xf()
        hold, total = mediaops.plan_timing(seq, mlen, self.per.value(), xf, fit)
        self.len_big.setText(engine.fmt_time(round(total), ms=False))
        bits = []
        if n_ph or has_title:
            bits.append(f"{n_ph + (1 if has_title else 0)} slide{'s' if n_ph + has_title != 1 else ''} × {hold:.1f} s")
        vtot = sum(max(i["dur"], xf + 0.5) for i in items if i["kind"] == "video")
        if n_vid:
            bits.append(f"{n_vid} clip{'s' if n_vid != 1 else ''} ({engine.fmt_time(vtot, ms=False)})")
        if self.transition.currentData() != "none" and len(seq) > 1:
            bits.append(f"{len(seq) - 1} transitions × {xf:g} s")
        detail = "\n".join(("+ " if i else "") + b for i, b in enumerate(bits))
        if self.music:
            detail += f"\nMusic: {engine.fmt_time(mlen, ms=False)}"
            if not fit and mlen and total > mlen + 1:
                detail += " (it'll loop to fill)"
            elif not fit and mlen > total + 1:
                detail += " (it'll fade out early)"
        if fit and hold >= 29.9:
            detail += "\nThe music is much longer than the photos,\nso it'll fade out early."
        if fit and hold <= 0.6:
            detail += "\nLots of photos for this music: each one\nflashes by. Add more music?"
        self.len_detail.setText(detail)
        self._fit_panel()
        self.auto_lbl.setText(f"Each photo shows for {hold:.1f} s (worked out from the music)" if fit else "")
        self.auto_lbl.setVisible(fit)
        self.make.setEnabled(True)
        self.to_ed.setEnabled(True)

    def _fit_panel(self) -> None:
        """Never squash the settings: let the side panel scroll instead."""
        if not hasattr(self, "pv"):
            return
        lines = self.len_detail.text().count("\n") + 1
        self.len_detail.setMinimumHeight(self.len_detail.fontMetrics().lineSpacing() * lines + 4)
        self.pv.activate()
        self.panel.setMinimumHeight(self.pv.sizeHint().height())

    def to_editor(self) -> None:
        items = self.items()
        if not items:
            self.hub.toast.show_message("Add some photos or clips first.")
            return
        has_title = bool(self.title_edit.toPlainText().strip())
        seq = ([{"kind": "title"}] if has_title else []) + \
              [{"kind": "video" if i["kind"] == "video" else "photo", "dur": i["dur"]} for i in items]
        music = [p for p, _ in self.music]
        mlen = sum(d for _, d in self.music)
        xf = self._xf()
        hold, _total = mediaops.plan_timing(seq, mlen, self.per.value(), xf, self.fit.isChecked() and bool(music))
        title, kind = self.title_edit.toPlainText().strip(), self.transition.currentData()
        name = self.name.text().strip()
        vsound = self.vsound.isChecked()

        def work(tok):
            proj = editor.from_slideshow(items, music, hold, 0.0 if kind == "none" else xf, title)
            for c in proj["clips"]:
                if kind != "none":
                    c["trans_kind"] = kind
                if c["kind"] == "video" and not vsound:
                    c["mute"] = True
            if name:
                proj["name"] = name
            return proj
        submit(self.pool, work, on_done=lambda proj: self.hub.send_to_editor(project=proj),
               on_error=lambda m: self.hub.toast.show_message(m.splitlines()[0][:140]), parent=self)

    # ---------------- render
    def run(self, replace: Job | None = None) -> None:
        items = self.items()
        if not items:
            self.hub.toast.show_message("Add some photos or clips first.")
            return
        out_dir = settings.get("output_dir")
        if settings.get("save_mode") == "ask":
            out_dir = QFileDialog.getExistingDirectory(self, "Save to…", out_dir)
            if not out_dir:
                return
        name = self.name.text().strip() or (self.title_edit.toPlainText().strip().split("\n")[0] or "Slideshow")
        opts = {"size": self.size.currentData(), "motion": self.motion.isChecked(),
                "fit_music": self.fit.isChecked(), "per": self.per.value(), "xfade": self._xf(),
                "transition": self.transition.currentData(), "fill": self.fill.currentData(),
                "title": self.title_edit.toPlainText().strip(), "video_audio": self.vsound.isChecked(),
                "duck": self.duck.isChecked(), "duck_level": float(self.duck_level.currentData())}
        music = [p for p, _ in self.music]
        job = Job(items[0]["path"])
        job.name = name
        job.kind = "video"
        first = self.grid.item(0).icon().pixmap(150, 96) if self.grid.count() else None
        if first is not None and not first.isNull():
            job.thumb = first
        card = JobCard(job, "Make")
        card.redo_req.connect(lambda j: self.run(replace=j))           # make it again with the current settings
        card.start_req.connect(lambda j: (card.setParent(None), card.deleteLater(), self.run()))   # Retry
        card.remove_req.connect(lambda j: (card.setParent(None), card.deleteLater()))
        card.cancel_req.connect(lambda j: j.handle and j.handle.cancel())
        card.renamed.connect(lambda j, o, nw: self.hub.history.update_path(o, nw, Path(nw).stem))
        self.results.insertWidget(0, card)
        job.set("working", "Starting…", -1)

        def done(out):
            job.outputs = replace_output(self.hub.history, replace if isinstance(replace, Job) else None, [str(out)])
            out = job.outputs[0]
            if isinstance(replace, Job):
                remove_card_for(self.results, replace)
            job.set("done", "Done", 1.0)
            self.hub.history.add(title=Path(out).stem, url="", fmt="mp4", quality=opts["size"], normalized=0,
                                 path=str(out), size=os.path.getsize(out), site="Slideshow")
            self.hub.notify_done()

        job.handle = submit(self.render_pool,
                            lambda p, tok: mediaops.slideshow(items, music, out_dir, name, opts, p, tok),
                            on_progress=lambda f, t: (setattr(job, "progress", f), job.set("working", t)),
                            on_done=done, on_error=lambda m: (setattr(job, "error", m), job.set("error")),
                            on_cancel=lambda: job.set("cancelled"), parent=self)

    def busy_count(self) -> int:
        return sum(1 for i in range(self.results.count())
                   if self.results.itemAt(i).widget() and self.results.itemAt(i).widget().job.busy)

    def overall_progress(self) -> list[float]:
        return [max(0.0, self.results.itemAt(i).widget().job.progress) for i in range(self.results.count())
                if self.results.itemAt(i).widget() and self.results.itemAt(i).widget().job.busy]
