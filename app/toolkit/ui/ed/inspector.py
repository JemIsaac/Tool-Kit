"""The Inspector: the right-hand panel changes with what's selected (clip, photo, title, text, music) and
shows the project when nothing is selected. Every change applies to all selected items of that kind."""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFontComboBox, QFrame, QHBoxLayout, QLabel, QLineEdit,
                               QPlainTextEdit, QPushButton, QScrollArea, QStackedWidget, QTabWidget, QVBoxLayout,
                               QWidget)

from ... import editor as ed
from ... import textstyle
from .. import icons
from ..widgets import Segmented
from .widgets import ColourButton, SliderRow, row, section


def _scroll(w: QWidget) -> QScrollArea:
    s = QScrollArea()
    s.setWidgetResizable(True)
    s.setFrameShape(QFrame.NoFrame)
    s.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    s.setWidget(w)
    return s


def _page() -> tuple[QWidget, QVBoxLayout]:
    w = QWidget()
    v = QVBoxLayout(w)
    v.setContentsMargins(4, 8, 8, 8)
    v.setSpacing(7)
    return w, v


def _combo(options) -> QComboBox:
    c = QComboBox()
    for k, t in options:
        c.addItem(t, k)
    return c


def _set_combo(c: QComboBox, v) -> None:
    c.blockSignals(True)
    i = c.findData(v)
    c.setCurrentIndex(max(0, i))
    c.blockSignals(False)


class Inspector(QWidget):
    def __init__(self, owner) -> None:
        super().__init__()
        self.o = owner
        self._live = False
        self._loading = False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        head = QHBoxLayout()
        self.title = QLabel("Project")
        self.title.setStyleSheet("font-weight: 600; font-size: 10.5pt;")
        head.addWidget(self.title, 1)
        lay.addLayout(head)
        self.stack = QStackedWidget()
        lay.addWidget(self.stack, 1)
        self._build_project()
        self._build_clip()
        self._build_text()
        self._build_music()
        for c in self.findChildren(QComboBox):            # let combos shrink with a narrow panel
            c.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            c.setMinimumContentsLength(6)

    # ================================================================== helpers
    def _targets(self, kinds: tuple[str, ...]) -> list[dict]:
        p = self.o.p
        items = [c for c in p["clips"] + p["texts"] + p["music"] if c["id"] in self.o.sel]
        out = []
        for c in items:
            k = "music" if c in p["music"] else c.get("kind")
            if k in kinds:
                out.append(c)
        return out

    def _apply(self, path: tuple, value, commit: bool, kinds=("video", "image", "title", "text", "music")) -> None:
        if self._loading:
            return
        items = self._targets(kinds)
        if not items:
            return
        if not self._live:
            self.o.snapshot()
            self._live = True
        for c in items:
            d = c
            for k in path[:-1]:
                d = d.setdefault(k, {} if k != "style" else textstyle.full(None))
            d[path[-1]] = value
        if commit:
            self._live = False
            self.o.after_edit()
        else:
            self.o.viewer_refresh()

    def _slider(self, v: QVBoxLayout, text, lo, hi, path, default=0.0, kinds=("video", "image"), decimals=2,
                suffix="", view=1.0) -> SliderRow:
        s = SliderRow(text, lo, hi, default, default, decimals, suffix, view)
        s.changed.connect(lambda x: self._apply(path, x, False, kinds))
        s.committed.connect(lambda x: self._apply(path, x, True, kinds))
        v.addWidget(s)
        return s

    # ================================================================== project (nothing selected)
    def _build_project(self) -> None:
        w, v = _page()
        v.addWidget(section("Project"))
        self.pr_name = QLineEdit()
        self.pr_name.editingFinished.connect(self._rename_project)
        v.addWidget(row("Name", self.pr_name, stretch_last=True))
        self.pr_info = QLabel()
        self.pr_info.setProperty("muted", True)
        self.pr_info.setWordWrap(True)
        v.addWidget(self.pr_info)
        b = QPushButton("Project settings…")
        b.setIcon(icons.icon("settings", "#c9ced8", 14))
        b.clicked.connect(self.o.project_settings)
        v.addWidget(b)
        v.addSpacing(8)
        v.addWidget(section("Tips"))
        tips = QLabel("• Click a clip, text or song to change it here.\n"
                      "• Drag clip edges to trim. S splits at the playhead, B switches to the blade.\n"
                      "• Drag panel edges to resize: the layout is remembered.\n"
                      "• Drag text in the viewer to move it.\n"
                      "• Select clips and drag them above the timeline onto a tool to compress, convert or "
                      "clean them up.")
        tips.setWordWrap(True)
        tips.setProperty("muted", True)
        v.addWidget(tips)
        v.addStretch(1)
        self.stack.addWidget(_scroll(w))

    def _rename_project(self) -> None:
        n = self.pr_name.text().strip()
        if n and n != self.o.p.get("name"):
            self.o.snapshot()
            self.o.p["name"] = n
            self.o.after_edit()

    # ================================================================== clip (video / photo / title card)
    def _build_clip(self) -> None:
        self.ctabs = QTabWidget()
        self.ctabs.setDocumentMode(True)
        # ---- Video
        w, v = _page()
        self.c_info = QLabel()
        self.c_info.setProperty("muted", True)
        self.c_info.setWordWrap(True)
        v.addWidget(self.c_info)
        v.addWidget(section("Frame"))
        self.c_fit = Segmented([("fit", "Fit"), ("fill", "Fill")], "fit")
        self.c_fit.changed.connect(lambda k: self._apply(("fit",), k, True, ("video", "image")))
        v.addWidget(row("Framing", self.c_fit))
        self.c_scale = self._slider(v, "Zoom", 0.5, 4.0, ("scale",), 1.0, decimals=0, suffix="%", view=100)
        self.c_px = self._slider(v, "Position X", -1.0, 1.0, ("pos_x",), 0.0, decimals=0, suffix="%", view=100)
        self.c_py = self._slider(v, "Position Y", -1.0, 1.0, ("pos_y",), 0.0, decimals=0, suffix="%", view=100)
        rb = QWidget()
        rl = QHBoxLayout(rb)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(6)
        for txt, fn in (("⟲", lambda: self._rotate(-90)), ("⟳", lambda: self._rotate(90))):
            b = QPushButton(txt)
            b.setFixedWidth(40)
            b.clicked.connect(fn)
            rl.addWidget(b)
        self.c_fh = QPushButton("Flip ↔")
        self.c_fh.setCheckable(True)
        self.c_fh.toggled.connect(lambda x: self._apply(("flip_h",), x, True, ("video", "image")))
        self.c_fv = QPushButton("Flip ↕")
        self.c_fv.setCheckable(True)
        self.c_fv.toggled.connect(lambda x: self._apply(("flip_v",), x, True, ("video", "image")))
        rl.addWidget(self.c_fh)
        rl.addWidget(self.c_fv)
        rl.addStretch(1)
        self.r_rot = row("Rotate", rb, stretch_last=True)
        v.addWidget(self.r_rot)
        self.c_len = SliderRow("Duration", 0.5, 30.0, 4.0, 4.0, 1, " s")
        self.c_len.committed.connect(self._set_len)
        v.addWidget(self.c_len)
        v.addWidget(section("Transition into the next clip"))
        self.c_trans = _combo([("none", "Straight cut")] + ed.TRANSITIONS)
        self.c_trans.currentIndexChanged.connect(self._set_trans)
        self.c_tdur = _combo([(x, f"{x:g} s") for x in (0.25, 0.5, 0.75, 1.0, 1.5, 2.0)])
        self.c_tdur.currentIndexChanged.connect(self._set_trans)
        v.addWidget(row("Type", self.c_trans, stretch_last=True))
        self.r_tdur = row("Length", self.c_tdur, stretch_last=True)
        v.addWidget(self.r_tdur)
        bb = QHBoxLayout()
        self.c_trim = QPushButton("Trim…")
        self.c_trim.setIcon(icons.icon("scissors", "#c9ced8", 14))
        self.c_trim.clicked.connect(lambda: self.o.precise_trim(self._first()))
        self.c_sub = QPushButton("Add text over it")
        self.c_sub.setIcon(icons.icon("text", "#c9ced8", 14))
        self.c_sub.clicked.connect(lambda: self.o.text_for_clip(self._first()))
        bb.addWidget(self.c_trim)
        bb.addWidget(self.c_sub)
        bb.addStretch(1)
        v.addLayout(bb)
        v.addStretch(1)
        self.tab_video = _scroll(w)
        self.ctabs.addTab(self.tab_video, "Video")

        # ---- Colour
        w, v = _page()
        self.c_look = _combo(ed.LOOKS)
        self.c_look.currentIndexChanged.connect(
            lambda _: self._apply(("look",), self.c_look.currentData(), True, ("video", "image")))
        v.addWidget(row("Look", self.c_look, stretch_last=True))
        v.addWidget(section("Adjust"))
        self.c_grade: dict[str, SliderRow] = {}
        for key, name, lo, hi in ed.GRADE_KEYS:
            self.c_grade[key] = self._slider(v, name, lo, hi, ("grade", key), 0.0, decimals=0 if hi <= 1 else 1,
                                             view=100 if hi <= 1 else 1.0)
        note = QLabel("Colour shows exactly when paused (and in the export). Double-click a name to reset it.")
        note.setWordWrap(True)
        note.setProperty("muted", True)
        v.addWidget(note)
        bb = QHBoxLayout()
        rs = QPushButton("Reset")
        rs.clicked.connect(self._reset_grade)
        cp = QPushButton("Copy to all clips")
        cp.clicked.connect(self._grade_to_all)
        bb.addWidget(rs)
        bb.addWidget(cp)
        bb.addStretch(1)
        v.addLayout(bb)
        v.addStretch(1)
        self.tab_colour = _scroll(w)
        self.ctabs.addTab(self.tab_colour, "Colour")

        # ---- Audio
        w, v = _page()
        self.c_vol = self._slider(v, "Volume", 0.0, 2.0, ("volume",), 1.0, ("video",), 0, "%", 100)
        self.c_mute = QCheckBox("Mute this clip")
        self.c_mute.toggled.connect(lambda x: self._apply(("mute",), x, True, ("video",)))
        v.addWidget(self.c_mute)
        self.c_fin = self._slider(v, "Fade in", 0.0, 5.0, ("fade_in",), 0.0, ("video",), 1, " s")
        self.c_fout = self._slider(v, "Fade out", 0.0, 5.0, ("fade_out",), 0.0, ("video",), 1, " s")
        n = QLabel("For clearer voices on the whole video, tick “Clearer voices” when exporting.")
        n.setWordWrap(True)
        n.setProperty("muted", True)
        v.addWidget(n)
        v.addStretch(1)
        self.tab_audio = _scroll(w)
        self.ctabs.addTab(self.tab_audio, "Audio")

        # ---- Speed
        w, v = _page()
        self.c_speed = self._slider(v, "Speed", 0.25, 4.0, ("speed",), 1.0, ("video",), 2, "×")
        pr = QHBoxLayout()
        for x in (0.5, 1.0, 1.5, 2.0, 3.0):
            b = QPushButton(f"{x:g}×")
            b.clicked.connect(lambda _=False, x=x: (self.c_speed.set_value(x),
                                                    self._apply(("speed",), x, True, ("video",))))
            pr.addWidget(b)
        v.addLayout(pr)
        self.c_speed_info = QLabel()
        self.c_speed_info.setProperty("muted", True)
        v.addWidget(self.c_speed_info)
        v.addStretch(1)
        self.tab_speed = _scroll(w)
        self.ctabs.addTab(self.tab_speed, "Speed")

        # ---- Card (title cards: background + text)
        w, v = _page()
        self.card_bg = ColourButton("#14213d")
        self.card_bg.picked.connect(lambda c: self._apply(("bg",), c, True, ("title",)))
        v.addWidget(row("Background", self.card_bg))
        self.card_len = SliderRow("Duration", 0.5, 30.0, 3.0, 3.0, 1, " s")
        self.card_len.committed.connect(self._set_len)
        v.addWidget(self.card_len)
        v.addStretch(1)
        self.tab_card = _scroll(w)
        self.stack.addWidget(self.ctabs)

    def _first(self) -> dict | None:
        for c in self.o.p["clips"] + self.o.p["texts"] + self.o.p["music"]:
            if c["id"] in self.o.sel:
                return c
        return None

    def _rotate(self, d: int) -> None:
        items = self._targets(("video", "image"))
        if not items:
            return
        self.o.snapshot()
        for c in items:
            c["rotate"] = (int(c.get("rotate", 0)) + d) % 360
        self.o.after_edit()

    def _set_len(self, v: float) -> None:
        items = self._targets(("image", "title"))
        if not items:
            return
        self.o.snapshot()
        for c in items:
            c["in"], c["out"] = 0.0, max(0.5, float(v))
        self.o.after_edit()

    def _set_trans(self, *_):
        if self._loading:
            return
        kind, d = self.c_trans.currentData(), self.c_tdur.currentData()
        self.o.apply_transition(kind, d)

    def _reset_grade(self) -> None:
        items = self._targets(("video", "image"))
        self.o.snapshot()
        for c in items:
            c["grade"] = {}
            c["look"] = "none"
        self.o.after_edit()

    def _grade_to_all(self) -> None:
        c = self._first()
        if not c:
            return
        self.o.snapshot()
        for x in self.o.p["clips"]:
            if x["kind"] in ("video", "image"):
                x["grade"] = dict(c.get("grade") or {})
                x["look"] = c.get("look", "none")
        self.o.after_edit()
        self.o.toast("Copied the colour to every clip.")

    # ================================================================== text (text track + title cards)
    def _build_text(self) -> None:
        self.ttabs = QTabWidget()
        self.ttabs.setDocumentMode(True)
        K = ("text", "title")
        # ---- Text
        w, v = _page()
        self.t_edit = QPlainTextEdit()
        self.t_edit.setPlaceholderText("Type your text")
        self.t_edit.setFixedHeight(70)
        self._text_timer = QTimer(self)
        self._text_timer.setSingleShot(True)
        self._text_timer.setInterval(350)
        self._text_timer.timeout.connect(lambda: self._apply(("text",), self.t_edit.toPlainText(), True, K))
        self.t_edit.textChanged.connect(self._text_typed)
        v.addWidget(self.t_edit)
        self.t_preset = _combo([("", "Choose a style…")] + [(k, n) for k, n, _c in textstyle.PRESETS])
        self.t_preset.currentIndexChanged.connect(self._apply_preset)
        v.addWidget(row("Style", self.t_preset, stretch_last=True))
        v.addWidget(section("Font"))
        self.t_font = QFontComboBox()
        self.t_font.setMaximumWidth(220)
        self.t_font.currentFontChanged.connect(lambda f: self._apply(("style", "font"), f.family(), True, K))
        v.addWidget(row("Font", self.t_font, stretch_last=True))
        self.t_quick = _combo([(f, f) for f in textstyle.FONTS])
        self.t_quick.currentIndexChanged.connect(lambda _: self.t_font.setCurrentFont(QFont(self.t_quick.currentData())))
        v.addWidget(row("Popular", self.t_quick, stretch_last=True))
        self.t_size = self._slider(v, "Size", 0.02, 0.25, ("style", "size"), 0.075, K, 1, "", 100)
        sb = QWidget()
        sl = QHBoxLayout(sb)
        sl.setContentsMargins(0, 0, 0, 0)
        sl.setSpacing(4)
        self.t_b, self.t_i, self.t_u = QPushButton("B"), QPushButton("I"), QPushButton("AA")
        for b, key in ((self.t_b, "bold"), (self.t_i, "italic"), (self.t_u, "upper")):
            b.setCheckable(True)
            b.setFixedWidth(38)
            b.toggled.connect(lambda x, key=key: self._apply(("style", key), x, True, K))
            sl.addWidget(b)
        self.t_b.setStyleSheet("font-weight: 800;")
        self.t_i.setStyleSheet("font-style: italic;")
        self.t_col = ColourButton("#ffffff")
        self.t_col.picked.connect(lambda c: self._apply(("style", "color"), c, True, K))
        sl.addWidget(self.t_col)
        sl.addStretch(1)
        v.addWidget(row("Style", sb, stretch_last=True))
        self.t_spacing = self._slider(v, "Spacing", -10, 80, ("style", "spacing"), 0, K, 0)
        v.addWidget(section("Position"))
        self.t_align = Segmented([("left", "Left"), ("center", "Centre"), ("right", "Right")], "center")
        self.t_align.changed.connect(self._set_align)
        v.addWidget(row("Align", self.t_align))
        self.t_pos = _combo([("", "Choose…")] + [(k, n) for k, n, _x, _y in textstyle.POSITIONS])
        self.t_pos.currentIndexChanged.connect(self._set_pos)
        v.addWidget(row("Place", self.t_pos, stretch_last=True))
        self.t_x = self._slider(v, "X", -0.1, 1.1, ("style", "x"), 0.5, K, 0, "%", 100)
        self.t_y = self._slider(v, "Y", -0.1, 1.1, ("style", "y"), 0.5, K, 0, "%", 100)
        v.addStretch(1)
        self.ttabs.addTab(_scroll(w), "Text")
        # ---- Look (box, outline, shadow)
        w, v = _page()
        v.addWidget(section("Background box"))
        self.t_box = _combo(textstyle.BOXES)
        self.t_box.currentIndexChanged.connect(lambda _: self._apply(("style", "box"), self.t_box.currentData(), True, K))
        self.t_boxcol = ColourButton("#000000")
        self.t_boxcol.picked.connect(lambda c: self._apply(("style", "box_color"), c, True, K))
        v.addWidget(row("Box", self.t_box, self.t_boxcol, stretch_last=True))
        self.t_boxop = self._slider(v, "Opacity", 0.0, 1.0, ("style", "box_opacity"), 0.6, K, 0, "%", 100)
        self.t_pad = self._slider(v, "Padding", 0.1, 1.5, ("style", "pad"), 0.45, K, 0, "%", 100)
        v.addWidget(section("Outline"))
        self.t_outline = self._slider(v, "Width", 0.0, 0.2, ("style", "outline"), 0.0, K, 0, "%", 100)
        self.t_outcol = ColourButton("#000000")
        self.t_outcol.picked.connect(lambda c: self._apply(("style", "outline_color"), c, True, K))
        v.addWidget(row("Colour", self.t_outcol))
        v.addWidget(section("Shadow & glow"))
        self.t_shadow = self._slider(v, "Shadow", 0.0, 1.0, ("style", "shadow"), 0.6, K, 0, "%", 100)
        self.t_shcol = ColourButton("#000000")
        self.t_shcol.picked.connect(lambda c: self._apply(("style", "shadow_color"), c, True, K))
        self.t_glow = QCheckBox("Glow")
        self.t_glow.toggled.connect(lambda x: self._apply(("style", "glow"), x, True, K))
        v.addWidget(row("Colour", self.t_shcol, self.t_glow))
        v.addStretch(1)
        self.ttabs.addTab(_scroll(w), "Look")
        # ---- Animation & timing
        w, v = _page()
        v.addWidget(section("Animation"))
        self.t_in = _combo(textstyle.ANIM_IN)
        self.t_in.currentIndexChanged.connect(lambda _: self._apply(("style", "anim_in"), self.t_in.currentData(),
                                                                    True, K))
        v.addWidget(row("In", self.t_in, stretch_last=True))
        self.t_out = _combo(textstyle.ANIM_OUT)
        self.t_out.currentIndexChanged.connect(lambda _: self._apply(("style", "anim_out"), self.t_out.currentData(),
                                                                     True, K))
        v.addWidget(row("Out", self.t_out, stretch_last=True))
        self.t_ad = self._slider(v, "Speed", 0.1, 1.5, ("style", "anim_dur"), 0.4, K, 2, " s")
        self.t_timing = section("Timing")
        v.addWidget(self.t_timing)
        self.t_start = SliderRow("Starts at", 0.0, 600.0, 0.0, 0.0, 1, " s")
        self.t_start.committed.connect(lambda x: self._apply(("start",), x, True, ("text",)))
        v.addWidget(self.t_start)
        self.t_dur = SliderRow("Duration", 0.2, 60.0, 3.0, 3.0, 1, " s")
        self.t_dur.committed.connect(lambda x: self._apply(("dur",), x, True, ("text",)))
        v.addWidget(self.t_dur)
        self.t_match = QPushButton("Match the clip underneath")
        self.t_match.clicked.connect(self._match_clip)
        v.addWidget(self.t_match)
        v.addStretch(1)
        self.ttabs.addTab(_scroll(w), "Animation")
        self.stack.addWidget(self.ttabs)

    def _text_typed(self) -> None:
        if not self._loading:
            self._text_timer.start()

    def _apply_preset(self, *_):
        key = self.t_preset.currentData()
        if self._loading or not key:
            return
        items = self._targets(("text", "title"))
        self.o.snapshot()
        for c in items:
            keep = {k: (c.get("style") or {}).get(k) for k in ("x", "y")} if c["kind"] == "text" and \
                key not in ("lower", "subtitle", "chapter") else {}
            st = textstyle.style_from(key)
            st.update({k: v for k, v in keep.items() if v is not None})
            if c["kind"] == "title":
                st.update(anim_in="none", anim_out="none", x=0.5, y=0.5)
            c["style"] = st
        self.o.after_edit()

    def _set_align(self, a: str) -> None:
        items = self._targets(("text", "title"))
        self.o.snapshot()
        for c in items:
            st = c.setdefault("style", textstyle.full(None))
            old = st.get("align", "center")
            if old != a:                                  # keep the text where it is on screen
                W, H = ed.canvas_size(self.o.p)
                _f, _l, _r, block, _b, _fm = textstyle.layout(c["text"], st, W, H)
                st["x"] = {"left": block.left(), "center": block.center().x(), "right": block.right()}[a] / W
            st["align"] = a
        self.o.after_edit()

    def _set_pos(self, *_):
        key = self.t_pos.currentData()
        if self._loading or not key:
            return
        x, y = next((x, y) for k, _n, x, y in textstyle.POSITIONS if k == key)
        items = self._targets(("text", "title"))
        self.o.snapshot()
        for c in items:
            st = c.setdefault("style", textstyle.full(None))
            st["x"], st["y"] = x, y
            st["align"] = "left" if key in ("lowerleft", "upperleft") else "center"
        self.o.after_edit()

    def _match_clip(self) -> None:
        items = self._targets(("text",))
        if not items:
            return
        self.o.snapshot()
        clips = self.o.p["clips"]
        s = ed.starts(clips)
        for t in items:
            i, _ = ed.clip_at(clips, t["start"] + 0.01)
            if i >= 0:
                t["start"], t["dur"] = s[i], ed.clip_len(clips[i])
        self.o.after_edit()

    # ================================================================== music
    def _build_music(self) -> None:
        w, v = _page()
        K = ("music",)
        self.m_vol = self._slider(v, "Volume", 0.0, 1.5, ("volume",), 0.8, K, 0, "%", 100)
        self.m_fin = self._slider(v, "Fade in", 0.0, 10.0, ("fade_in",), 1.5, K, 1, " s")
        self.m_fout = self._slider(v, "Fade out", 0.0, 10.0, ("fade_out",), 1.5, K, 1, " s")
        self.m_duck = QCheckBox("Dip under people talking")
        self.m_duck.toggled.connect(lambda x: self._apply(("duck",), x, True, K))
        v.addWidget(self.m_duck)
        self.m_mute = QCheckBox("Mute")
        self.m_mute.toggled.connect(lambda x: self._apply(("mute",), x, True, K))
        v.addWidget(self.m_mute)
        v.addWidget(section("Auto"))
        for text, fn in (("Fit photos to the music", self.o.auto_fit), ("Cut to the beat", self.o.auto_beats)):
            b = QPushButton(text)
            b.clicked.connect(fn)
            v.addWidget(b)
        v.addStretch(1)
        self.stack.addWidget(_scroll(w))

    # ================================================================== refresh
    def refresh(self) -> None:
        self._loading = True
        try:
            self._refresh()
        finally:
            self._loading = False
            self._live = False

    def _refresh(self) -> None:
        p = self.o.p
        c = self._first()
        if c is None:
            self.title.setText("Project")
            self.stack.setCurrentIndex(0)
            s = p["settings"]
            W, H = ed.canvas_size(p)
            L = ed.total_length(p["clips"])
            if not self.pr_name.hasFocus():
                self.pr_name.setText(p.get("name", ""))
            self.pr_info.setText(f"{s['aspect']} · {W} × {H} · {float(s['fps']):g} fps\n"
                                 f"{len(p['clips'])} clips · {len(p['texts'])} text · {len(p['music'])} songs · "
                                 f"{int(L // 60)}:{int(L % 60):02d} long")
            return
        n = len([x for x in p["clips"] + p["texts"] + p["music"] if x["id"] in self.o.sel])
        many = f"  ·  {n} selected" if n > 1 else ""
        if c in p["music"]:
            self.title.setText("Music" + many)
            self.stack.setCurrentIndex(3)
            self.m_vol.set_value(c.get("volume", 0.8))
            self.m_fin.set_value(c.get("fade_in", c.get("fade", 1.5)))
            self.m_fout.set_value(c.get("fade_out", c.get("fade", 1.5)))
            for cb, v in ((self.m_duck, c.get("duck", True)), (self.m_mute, c.get("mute", False))):
                cb.blockSignals(True)
                cb.setChecked(bool(v))
                cb.blockSignals(False)
            return
        kind = c["kind"]
        if kind in ("text", "title"):
            self.stack.setCurrentIndex(2)
            self.title.setText(("Text" if kind == "text" else "Title card") + many)
            st = textstyle.full(c.get("style"))
            if not self.t_edit.hasFocus():
                self.t_edit.blockSignals(True)
                self.t_edit.setPlainText(c.get("text", ""))
                self.t_edit.blockSignals(False)
            _set_combo(self.t_preset, "")
            self.t_font.blockSignals(True)
            self.t_font.setCurrentFont(QFont(st["font"]))
            self.t_font.blockSignals(False)
            _set_combo(self.t_quick, st["font"])
            self.t_size.set_value(st["size"])
            for b, k in ((self.t_b, "bold"), (self.t_i, "italic"), (self.t_u, "upper")):
                b.blockSignals(True)
                b.setChecked(bool(st[k]))
                b.blockSignals(False)
            self.t_col.set_colour(st["color"])
            self.t_spacing.set_value(st.get("spacing", 0))
            self.t_align.set_value(st["align"])
            _set_combo(self.t_pos, "")
            self.t_x.set_value(st["x"])
            self.t_y.set_value(st["y"])
            _set_combo(self.t_box, st["box"])
            self.t_boxcol.set_colour(st["box_color"])
            self.t_boxop.set_value(st["box_opacity"])
            self.t_pad.set_value(st["pad"])
            self.t_outline.set_value(st["outline"])
            self.t_outcol.set_colour(st["outline_color"])
            self.t_shadow.set_value(st["shadow"])
            self.t_shcol.set_colour(st["shadow_color"])
            self.t_glow.blockSignals(True)
            self.t_glow.setChecked(bool(st["glow"]))
            self.t_glow.blockSignals(False)
            _set_combo(self.t_in, st["anim_in"])
            _set_combo(self.t_out, st["anim_out"])
            self.t_ad.set_value(st["anim_dur"])
            is_text = kind == "text"
            for w in (self.t_timing, self.t_start, self.t_dur, self.t_match):
                w.setVisible(is_text)
            if is_text:
                self.t_start.set_value(c["start"])
                self.t_dur.set_value(c["dur"])
            # title cards: background + length live on the Text tab's sibling "Card" tab
            if kind == "title" and self.ttabs.indexOf(self.tab_card) < 0:
                self.ttabs.addTab(self.tab_card, "Card")
            elif kind == "text" and self.ttabs.indexOf(self.tab_card) >= 0:
                self.ttabs.removeTab(self.ttabs.indexOf(self.tab_card))
            if kind == "title":
                self.card_bg.set_colour(c.get("bg", "#14213d"))
                self.card_len.set_value(ed.clip_len(c))
                self._set_trans_widgets(c)
            return
        # video / photo
        self.stack.setCurrentIndex(1)
        self.title.setText(("Video clip" if kind == "video" else "Photo") + many)
        video = kind == "video"
        want = [(self.tab_video, "Video"), (self.tab_colour, "Colour")] + \
               ([(self.tab_audio, "Audio"), (self.tab_speed, "Speed")] if video else [])
        cur = [self.ctabs.widget(i) for i in range(self.ctabs.count())]
        if cur != [w for w, _ in want]:
            sel = self.ctabs.currentWidget()
            while self.ctabs.count():
                self.ctabs.removeTab(0)
            for w, t in want:
                self.ctabs.addTab(w, t)
            if sel in [w for w, _ in want]:
                self.ctabs.setCurrentWidget(sel)
        name = c["path"].replace("\\", "/").split("/")[-1]
        self.c_info.setText(name + (f"\nUsing {c['in']:.1f}s to {c['out']:.1f}s of {c['src_dur']:.1f}s"
                                    if video else ""))
        self.c_fit.set_value(c.get("fit", "fit"))
        self.c_scale.set_value(c.get("scale", 1.0))
        self.c_px.set_value(c.get("pos_x", 0.0))
        self.c_py.set_value(c.get("pos_y", 0.0))
        for b, k in ((self.c_fh, "flip_h"), (self.c_fv, "flip_v")):
            b.blockSignals(True)
            b.setChecked(bool(c.get(k)))
            b.blockSignals(False)
        self.c_len.setVisible(not video)
        self.c_len.set_value(ed.clip_len(c))
        self.c_trim.setVisible(video)
        self._set_trans_widgets(c)
        _set_combo(self.c_look, c.get("look", "none"))
        g = c.get("grade") or {}
        for k, s in self.c_grade.items():
            s.set_value(float(g.get(k, 0) or 0))
        if video:
            self.c_vol.set_value(c.get("volume", 1.0))
            self.c_mute.blockSignals(True)
            self.c_mute.setChecked(bool(c.get("mute")))
            self.c_mute.setEnabled(bool(c.get("has_audio", True)))
            self.c_mute.blockSignals(False)
            self.c_fin.set_value(c.get("fade_in", 0.0))
            self.c_fout.set_value(c.get("fade_out", 0.0))
            self.c_speed.set_value(c.get("speed", 1.0))
            self.c_speed_info.setText(f"{ed.clip_len(c):.1f} s on the timeline")

    def _set_trans_widgets(self, c: dict) -> None:
        on = c.get("trans", 0) > 0.04
        _set_combo(self.c_trans, c.get("trans_kind", "fade") if on else "none")
        _set_combo(self.c_tdur, min((0.25, 0.5, 0.75, 1.0, 1.5, 2.0), key=lambda v: abs(v - (c.get("trans") or 0.5))))
        self.r_tdur.setVisible(on)
