"""Background Remover: cut the person out of portraits and put them on a new background."""
from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtGui import QColor, QIcon, QPixmap
from PySide6.QtWidgets import (QColorDialog, QFileDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QMenu,
                               QMessageBox, QPushButton, QScrollArea, QSizePolicy, QStackedWidget, QToolButton,
                               QVBoxLayout, QWidget)

from ... import bgremove
from ...settings import settings
from ...workers import make_pool, submit
from .. import icons
from ..helpmode import set_help
from ..jobtool import JobTool
from ..platform import open_folder
from ..theme import ACCENT, MUTED
from ..widgets import FlowLayout, Segmented, flow_row, paired
from .common import combo, label

SWATCHES = [("#ffffff", "White"), ("#e9ebee", "Light grey"), ("#2b62c4", "Blue"), ("#14213d", "Navy"),
            ("#000000", "Black"), ("#00b140", "Green screen")]


class BgTile(QToolButton):
    def __init__(self, path: str | None, name: str, mine: bool) -> None:
        super().__init__()
        self.path = path
        self.mine = mine
        self.setCheckable(True)
        self.setFixedSize(112, 76)
        self.setIconSize(QSize(104, 68))
        self.setToolTip(name + ("  (yours - right-click to remove)" if mine else ""))
        self.setCursor(Qt.PointingHandCursor)
        self.setStyleSheet("QToolButton { background: #0d0f12; border: 2px solid transparent; border-radius: 10px; "
                           "padding: 2px; } QToolButton:hover { border-color: #3a404b; } "
                           f"QToolButton:checked {{ border-color: {ACCENT}; }}")


class FitStack(QStackedWidget):
    """A stacked widget that's only as tall as the page showing (no big empty gap)."""

    def __init__(self) -> None:
        super().__init__()
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        self.currentChanged.connect(self._fit)

    def _fit(self, _=None) -> None:
        for i in range(self.count()):
            pg = self.widget(i)
            pg.setSizePolicy(QSizePolicy.Preferred,
                             QSizePolicy.Preferred if i == self.currentIndex() else QSizePolicy.Ignored)
        self.updateGeometry()

    def sizeHint(self):
        w = self.currentWidget()
        return w.sizeHint() if w else super().sizeHint()

    def minimumSizeHint(self):
        w = self.currentWidget()
        return w.minimumSizeHint() if w else super().minimumSizeHint()

    def hasHeightForWidth(self) -> bool:
        w = self.currentWidget()
        return bool(w and w.hasHeightForWidth())

    def heightForWidth(self, width: int) -> int:
        w = self.currentWidget()
        return w.heightForWidth(width) if w else -1


class BgRemoverTool(JobTool):
    key = "bgremove"
    title = "Background Remover"
    icon_name = "person"
    accepts = ("image",)
    verb = "Remove background"
    concurrency = 1
    empty_title = "Drop portrait photos"
    empty_hint = ("The person is cut out on this PC (nothing is uploaded) and put on a new background: a "
                  "template, your own photo, a colour, a soft blur, or see-through (PNG). "
                  "Cut-out PNGs (e.g. from Canva) are used as they are.")

    def build_options(self):
        self._sel_bg = settings.raw().value("bg_photo") or None
        self._colour = settings.raw().value("bg_colour", "#ffffff")
        self.thumb_pool = getattr(self, "thumb_pool", None) or make_pool(2)
        self._loading = False
        w = QWidget()
        outer = QHBoxLayout(w)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(20)
        left = QVBoxLayout()
        left.setSpacing(12)

        # 1) which kind of background - switch any time, finished photos update without redoing the cut-out
        self.mode = Segmented([("photo", "Photo"), ("colour", "Colour"), ("blur", "Blur"),
                               ("transparent", "Transparent")], settings.raw().value("bg_mode", "photo"))
        self.mode.changed.connect(self._mode_changed)
        set_help(self.mode, "New background", "Switch any time: finished photos change straight away, without "
                                              "cutting them out again. Photo: a template or your own picture. "
                                              "Colour: a plain colour. Blur: the original background, softly "
                                              "blurred. Transparent: a see-through PNG for Canva or Word.")
        self.scope = label("")
        set_help(self.scope, "Which photos change", "Click a finished photo in the list to change just that "
                                                    "one. With none selected, changes apply to all of them.")
        left.addWidget(flow_row(paired("Background"), self.mode, self.scope))

        # 2) the choices for that kind
        self.pages = FitStack()
        gal = QWidget()
        gl = QVBoxLayout(gal)
        gl.setContentsMargins(0, 0, 0, 0)
        gl.setSpacing(6)
        self.gallery_host = QWidget()
        self.gallery = QHBoxLayout(self.gallery_host)
        self.gallery.setContentsMargins(0, 0, 0, 0)
        self.gallery.setSpacing(8)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setFixedHeight(96)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setWidget(self.gallery_host)
        set_help(scroll, "Backgrounds", "Click a background to use it. '+ Add your own' copies a photo into the "
                                        "Toolkit's backgrounds folder so it's always here. Right-click your own to "
                                        "remove it.")
        gl.addWidget(scroll)
        self.bg_name = label("")
        of = QPushButton("Open backgrounds folder")
        of.setObjectName("link")
        of.clicked.connect(lambda: open_folder(str(bgremove.user_bg_dir())))
        gl.addWidget(flow_row(self.bg_name, of))
        self.pages.addWidget(gal)
        cw = QWidget()
        cl = FlowLayout(cw, 8, 8)
        self.swatches = []
        for hexv, name in SWATCHES:
            b = QToolButton()
            b.setCheckable(True)
            b.setFixedSize(44, 44)
            b.setToolTip(name)
            b.setProperty("hex", hexv)
            b.setStyleSheet(f"QToolButton {{ background: {hexv}; border: 2px solid #2a2f38; border-radius: 10px; }}"
                            f"QToolButton:checked {{ border: 3px solid {ACCENT}; }}")
            b.clicked.connect(lambda _=False, h=hexv: self._set_colour(h))
            cl.addWidget(b)
            self.swatches.append(b)
        more = QPushButton("Other colour…")
        more.clicked.connect(self._pick_colour)
        cl.addWidget(more)
        self.pages.addWidget(cw)
        for text in ("Keeps the original background but blurs it, like a phone's portrait mode.",
                     "Saves a PNG with a see-through background, ready for Canva, PowerPoint or Word."):
            l = label(text)
            l.setWordWrap(True)
            self.pages.addWidget(l)
        left.addWidget(self.pages)

        # 3) file name + how it's cut out
        self.name_edit = QLineEdit()
        self.name_edit.setMinimumWidth(230)
        self.name_edit.setClearButtonEnabled(True)
        self.name_edit.editingFinished.connect(self._name_edited)
        set_help(self.name_edit, "File name", "The name of the saved photo. Select a photo in the list, type a "
                                              "new name and press Enter. Finished files are renamed straight "
                                              "away.")
        from ... import bgremove as br
        self.engine = combo([("ai", "AI on this PC"), ("paint", "Windows Paint")], "bg_engine",
                            "ai" if br.ai_available() else "paint", 150)
        self.engine.currentIndexChanged.connect(self._engine_changed)
        set_help(self.engine, "Cut out with", "AI on this PC finds the person automatically. It's built into "
                                              "Toolkit and works completely offline: photos never leave this "
                                              "computer. Windows Paint opens each photo for you to click Remove "
                                              "background and press Ctrl+S.")
        self.edge = combo([("normal", "Natural"), ("soft", "Soft"), ("sharp", "Crisp")], "bg_edge", "normal", 100)
        self.edge.currentIndexChanged.connect(self._opts_changed)
        set_help(self.edge, "Edges", "Natural suits most photos. Soft hides rough hair edges. Crisp suits "
                                     "simple outlines like ID photos.")
        self.fmt = combo([("auto", "Automatic"), ("jpg", "JPG"), ("png", "PNG")], "bg_fmt", "auto", 110)
        self.fmt.currentIndexChanged.connect(self._opts_changed)
        set_help(self.fmt, "Save as", "Automatic saves JPG, or PNG when the background is transparent.")
        left.addWidget(flow_row(paired("File name"), self.name_edit, paired("Cut out with"), self.engine,
                                paired("Edges"), self.edge, paired("Save as"), self.fmt))
        self.privacy = label("")
        self.privacy.setWordWrap(True)
        self.privacy.setStyleSheet("font-size: 8.5pt;")
        left.addWidget(self.privacy)
        outer.addLayout(left, 1)

        # live preview of the selected (or latest) result
        pv = QVBoxLayout()
        pv.setSpacing(4)
        self.preview = QLabel("Results appear here")
        self.preview.setFixedSize(220, 150)
        self.preview.setAlignment(Qt.AlignCenter)
        self.preview.setStyleSheet("background: #0b0d10; border-radius: 12px; color: #5d6470;")
        set_help(self.preview, "Preview", "Shows the selected photo, or the latest one. Changing the background "
                                          "updates it straight away.")
        pv.addWidget(self.preview)
        self.preview_cap = QLabel("")
        self.preview_cap.setProperty("muted", True)
        self.preview_cap.setFixedWidth(220)
        self.preview_cap.setAlignment(Qt.AlignCenter)
        pv.addWidget(self.preview_cap)
        pv.addStretch(1)
        outer.addLayout(pv)

        self._reapply = QTimer(self)
        self._reapply.setSingleShot(True)
        self._reapply.setInterval(250)
        self._reapply.timeout.connect(self._reapply_done)
        self._load_gallery()
        self._engine_changed(init=True)
        self._mode_changed(self.mode.value(), init=True)
        self._mark_swatch()
        QTimer.singleShot(0, self._refresh_panel)
        if br.ai_available():                     # load the AI now, so the first photo doesn't wait for it
            submit(self.thumb_pool, lambda tok: bgremove._get_session(lambda *a: None),
                   on_error=lambda m: None, parent=self)
        return w

    # ---------------- gallery
    def _load_gallery(self) -> None:
        while self.gallery.count():
            it = self.gallery.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        self.tiles: list[BgTile] = []
        bgs = bgremove.list_backgrounds()
        if self._sel_bg and not any(b["path"] == self._sel_bg for b in bgs):
            self._sel_bg = None
        if not self._sel_bg and bgs:
            self._sel_bg = bgs[0]["path"]
        for b in bgs:
            t = BgTile(b["path"], b["name"], b["mine"])
            t.setIcon(icons.icon("image", "#3a404c", 24))
            t.setChecked(b["path"] == self._sel_bg)
            t.clicked.connect(lambda _=False, p=b["path"]: self._choose_bg(p))
            if b["mine"]:
                t.setContextMenuPolicy(Qt.CustomContextMenu)
                t.customContextMenuRequested.connect(lambda pos, tile=t: self._tile_menu(tile, pos))
            self.gallery.addWidget(t)
            self.tiles.append(t)
            submit(self.thumb_pool, lambda tok, p=b["path"]: self._thumb(p),
                   on_done=lambda data, tile=t: self._set_tile(tile, data), on_error=lambda m: None, parent=self)
        add = QToolButton()
        add.setFixedSize(112, 76)
        add.setText("+  Add your own")
        add.setCursor(Qt.PointingHandCursor)
        add.setStyleSheet("QToolButton { background: transparent; border: 2px dashed #3a404b; border-radius: 10px; "
                          "color: #8b93a1; } QToolButton:hover { color: #eceef2; border-color: #5a6170; }")
        add.clicked.connect(self._add_own)
        set_help(add, "Add your own", "Pick a photo to use as a background. A copy is saved in the Toolkit's "
                                      "backgrounds folder, so it'll be here next time.")
        self.gallery.addWidget(add)
        self.gallery.addStretch(1)
        self._update_bg_name()

    @staticmethod
    def _thumb(path: str) -> bytes:
        import io
        from ... import mediaops
        im, _full = mediaops.open_thumb(path, (480, 480))
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=85)
        return buf.getvalue()

    @staticmethod
    def _set_tile(tile: BgTile, data: bytes) -> None:
        pm = QPixmap()
        if pm.loadFromData(data):
            pm = pm.scaled(208, 136, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
            pm = pm.copy((pm.width() - 208) // 2, (pm.height() - 136) // 2, 208, 136)
            tile.setIcon(QIcon(pm))

    def _choose_bg(self, path: str) -> None:
        self._sel_bg = path
        settings.set("bg_photo", path)
        for t in self.tiles:
            t.setChecked(t.path == path)
        self._update_bg_name()
        if self.mode.value() != "photo":
            self.mode.set_value("photo")
            self._mode_changed("photo")
        else:
            self._opts_changed()

    def _update_bg_name(self) -> None:
        name = next((b["name"] for b in bgremove.list_backgrounds() if b["path"] == self._sel_bg), "")
        self.bg_name.setText(f"Background: {name}" if name else "Pick a background")

    def _add_own(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(self, "Choose background photos", str(Path.home() / "Pictures"),
                                                "Photos (*.jpg *.jpeg *.png *.webp *.heic *.heif *.bmp)")
        last = None
        for f in files:
            try:
                last = bgremove.add_background(f)
            except Exception as e:  # noqa
                QMessageBox.warning(self, "Couldn't add", f"{Path(f).name}: {e}")
        if last:
            self._sel_bg = last
            settings.set("bg_photo", last)
            self._load_gallery()
            self.hub.toast.show_message(f"Added {len(files)} background{'s' if len(files) != 1 else ''} "
                                        "to your library")
            self._opts_changed()

    def _tile_menu(self, tile: BgTile, pos) -> None:
        m = QMenu(self)
        m.addAction(icons.icon("trash", MUTED, 16), "Remove from my backgrounds",
                    lambda: self._remove_own(tile.path))
        m.exec(tile.mapToGlobal(pos))

    def _remove_own(self, path: str) -> None:
        try:
            os.remove(path)
        except OSError:
            pass
        if self._sel_bg == path:
            self._sel_bg = None
        self._load_gallery()

    # ---------------- colour
    def _set_colour(self, hexv: str) -> None:
        self._colour = hexv
        settings.set("bg_colour", hexv)
        self._mark_swatch()
        self._opts_changed()

    def _mark_swatch(self) -> None:
        for b in self.swatches:
            b.setChecked(b.property("hex").lower() == (self._colour or "").lower())

    def _pick_colour(self) -> None:
        c = QColorDialog.getColor(QColor(self._colour), self, "Background colour")
        if c.isValid():
            self._set_colour(c.name())

    # ---------------- options
    def _mode_changed(self, mode, init: bool = False) -> None:
        settings.set("bg_mode", mode)
        self.pages.setCurrentIndex(["photo", "colour", "blur", "transparent"].index(mode))
        if not init:
            self._opts_changed()

    def _engine_changed(self, *_, init: bool = False) -> None:
        from ... import bgremove as br
        if self.engine.currentData() == "ai" and not br.ai_available():
            self.privacy.setText("The AI isn't in this copy of Toolkit. Run 'Install Toolkit' again, or use Windows Paint.")
        else:
            self.privacy.setText("Offline and private: photos never leave this PC.")

    def _opts_changed(self, *_) -> None:
        if not self._loading and self._targets():
            self._reapply.start()

    def _targets(self) -> list:
        """Finished photos a change applies to: the selected ones, or all of them if none are selected."""
        done = [j for j in self.jobs if j.state == "done" or (j.busy and j.extra.get("replace_target"))]
        sel = [j for j in done if j.id in getattr(self, "selected", set())]
        return sel or done

    def _reapply_done(self) -> None:
        """Re-apply the new background to finished photos (fast: the cut-out is remembered)."""
        for j in self._targets():
            if j.busy:
                j.extra["dirty"] = True            # still working: do it again when it finishes
                continue
            self._relaunch(j)

    def redo(self, job) -> None:
        """Redo = apply the current background again (the cut-out is remembered, so it's instant)."""
        if job.state == "done" and not job.busy and self.validate():
            self._relaunch(job)

    def redo_all(self) -> None:
        if self.validate():
            self._reapply_done()

    def _relaunch(self, j) -> None:
        if not j.outputs:
            return
        j.extra["replaced"] = list(j.outputs)
        j.extra["replace_target"] = j.outputs[0]
        self._launch(j, j.extra.get("out_dir") or settings.get("output_dir"))

    def _load_opts(self, o: dict) -> None:
        """Show a finished photo's own settings in the panel (without re-applying anything)."""
        self._loading = True
        try:
            mode = o.get("mode", "photo")
            self.mode.set_value(mode)
            self.pages.setCurrentIndex(["photo", "colour", "blur", "transparent"].index(mode))
            if mode == "photo" and o.get("value"):
                self._sel_bg = o["value"]
                for t in self.tiles:
                    t.setChecked(t.path == self._sel_bg)
                self._update_bg_name()
            elif mode == "colour" and o.get("value"):
                self._colour = o["value"]
                self._mark_swatch()
            for c, key in ((self.edge, "edge"), (self.fmt, "fmt"), (self.engine, "engine")):
                i = c.findData(o.get(key))
                if i >= 0:
                    c.blockSignals(True)
                    c.setCurrentIndex(i)
                    c.blockSignals(False)
        finally:
            self._loading = False

    # ---------------- selection, file name, preview
    def selection_changed(self) -> None:
        sel = [j for j in self.jobs if j.id in getattr(self, "selected", set())]
        if len(sel) == 1 and sel[0].extra.get("opts") and sel[0].state == "done":
            self._load_opts(sel[0].extra["opts"])
            self._show_preview(sel[0])
        self._refresh_panel()

    def _refresh_footer(self) -> None:
        super()._refresh_footer()
        if hasattr(self, "name_edit"):
            self._refresh_panel()

    def _refresh_panel(self) -> None:
        done = [j for j in self.jobs if j.state == "done"]
        sel = [j for j in done if j.id in getattr(self, "selected", set())]
        if sel:
            self.scope.setText("Changes apply to the selected photo" if len(sel) == 1
                               else f"Changes apply to {len(sel)} selected photos")
        elif len(done) > 1:
            self.scope.setText(f"Changes apply to all {len(done)} photos · click one to change just it")
        elif done:
            self.scope.setText("Changes apply straight away")
        else:
            self.scope.setText("")
        self._update_name_box()

    def _name_target(self):
        sel = [j for j in self.jobs if j.id in getattr(self, "selected", set())]
        if len(sel) == 1:
            return sel[0]
        if not sel and len(self.jobs) == 1:
            return self.jobs[0]
        return None

    def _update_name_box(self) -> None:
        if self.name_edit.hasFocus():
            return
        j = self._name_target()
        self.name_edit.setEnabled(j is not None)
        if j is None:
            self.name_edit.clear()
            self.name_edit.setPlaceholderText("Select a photo to name it" if self.jobs else "Add a photo first")
            return
        self.name_edit.setPlaceholderText("File name")
        if j.state == "done" and len(j.outputs) == 1:
            self.name_edit.setText(Path(j.outputs[0]).stem)
        else:
            self.name_edit.setText(j.extra.get("out_name") or f"{j.name} (new background)")

    def _name_edited(self) -> None:
        from ... import fileops
        j = self._name_target()
        new = self.name_edit.text().strip()
        if j is None or not new:
            self._update_name_box()
            return
        if j.state == "done" and len(j.outputs) == 1:
            if new != Path(j.outputs[0]).stem and j.id in self.cards:
                self.cards[j.id]._rename(new)
                self._show_preview(j)
        elif not j.busy:
            j.extra["out_name"] = fileops.clean_name(new) or None
        self.name_edit.clearFocus()
        self._update_name_box()

    def _add_job(self, job, index=None) -> None:
        super()._add_job(job, index)
        job.changed.connect(self._update_name_box)

    def current_options(self) -> dict:
        mode = self.mode.value()
        return {"mode": mode, "value": self._sel_bg if mode == "photo" else self._colour,
                "edge": self.edge.currentData(), "fmt": self.fmt.currentData(),
                "engine": self.engine.currentData()}

    def before_launch(self, job) -> None:
        super().before_launch(job)
        from ... import bgremove as br
        if (self.engine.currentData() == "paint" and not br.mask_cache(job.path, "paint").exists()
                and not getattr(self, "_told_paint", False)):
            self._told_paint = True
            self.hub.toast.show_message("Paint will open each photo. Click Remove background, then press Ctrl+S "
                                        "and close Paint. Toolkit does the rest.", ms=12000)

    def validate(self) -> bool:
        if self.mode.value() == "photo" and not self._sel_bg:
            self.hub.toast.show_message("Pick a background photo first (or add your own).")
            return False
        return True

    def process(self, job, progress, token):
        o = job.extra["opts"]
        target = job.extra.pop("replace_target", None)
        if target:
            dst = Path(target)
        else:
            from ...mediaops import out_path
            ext = o["fmt"] if o["fmt"] != "auto" else ("png" if o["mode"] == "transparent" else "jpg")
            dst = out_path(job.extra["out_dir"], job.extra.get("out_name") or f"{job.name} (new background)", ext)
        out = bgremove.remove_background(job.path, dst, o["mode"], o["value"], o["edge"], o["fmt"],
                                         progress, token, o.get("engine", "ai"))
        if target and Path(target) != out and Path(target).exists():
            Path(target).unlink()         # format changed (e.g. JPG -> PNG): tidy up the old file
        return [out]

    def after_done(self, job) -> None:
        if not job.outputs:
            return
        pm = QPixmap(job.outputs[0])
        if not pm.isNull():
            job.thumb = pm.scaled(176, 112, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
            job.changed.emit()
        sel = getattr(self, "selected", set())
        if not sel or job.id in sel:
            self._show_preview(job)
        if job.extra.pop("dirty", False):
            QTimer.singleShot(0, lambda: self._relaunch(job))
        self._refresh_panel()

    def _show_preview(self, job) -> None:
        if not job.outputs:
            return
        pm = QPixmap(job.outputs[0])
        if pm.isNull():
            return
        if pm.hasAlphaChannel():                      # show see-through areas on a grey checker
            from PySide6.QtGui import QPainter
            back = QPixmap(pm.size())
            back.fill(QColor("#3a404c"))
            p = QPainter(back)
            p.drawPixmap(0, 0, pm)
            p.end()
            pm = back
        dpr = self.devicePixelRatioF() or 1.0
        fitted = pm.scaled(int(220 * dpr), int(150 * dpr), Qt.KeepAspectRatio, Qt.SmoothTransformation)
        fitted.setDevicePixelRatio(dpr)
        self.preview.setPixmap(fitted)
        name = Path(job.outputs[0]).name
        self.preview_cap.setText(self.preview_cap.fontMetrics().elidedText(name, Qt.ElideMiddle, 216))
        self.preview_cap.setToolTip(name)
