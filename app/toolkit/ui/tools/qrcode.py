"""QR Code Maker: links, Wi-Fi, email, contact cards - with an optional logo and caption."""
from __future__ import annotations

import io
import os
from pathlib import Path

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPixmap
from PySide6.QtWidgets import (QCheckBox, QColorDialog, QFileDialog, QFrame, QHBoxLayout, QLabel, QLineEdit,
                               QPlainTextEdit, QPushButton, QScrollArea, QStackedWidget, QVBoxLayout, QWidget)

from ... import engine, fileops, qrcodes
from ...mediaops import out_path, work_dir
from ...proc import ToolError
from ...settings import settings
from .. import icons
from ..widgets import FlowLayout
from ..helpmode import set_help
from ..jobtool import DragMixin, file_menu, folder_link
from ..theme import MUTED
from ..widgets import Segmented
from .common import combo, label

KINDS = [("link", "Link"), ("text", "Text"), ("wifi", "Wi-Fi"), ("email", "Email"), ("contact", "Contact")]


def _field(placeholder: str, help_title: str = "", help_body: str = "") -> QLineEdit:
    e = QLineEdit()
    e.setPlaceholderText(placeholder)
    if help_title:
        set_help(e, help_title, help_body)
    return e


def _form(*rows) -> QWidget:
    w = QWidget()
    v = QVBoxLayout(w)
    v.setContentsMargins(0, 0, 0, 0)
    v.setSpacing(10)
    for cap, widget in rows:
        if cap:
            v.addWidget(label(cap))
        v.addWidget(widget)
    v.addStretch(1)
    return w


class PreviewLabel(DragMixin, QLabel):
    """The QR preview. Drag it into a document, email or folder to drop in a PNG copy."""

    def __init__(self, tool) -> None:
        super().__init__()
        self.tool = tool
        self.setFixedSize(300, 300)
        self.setAlignment(Qt.AlignCenter)
        self.setStyleSheet("background: #0b0d10; border-radius: 14px; color: #5d6470;")
        self.setCursor(Qt.OpenHandCursor)

    def drag_paths(self) -> list[str]:
        p = self.tool.temp_png()
        return [p] if p else []

    def drag_pixmap(self):
        return self.pixmap()

    def contextMenuEvent(self, e) -> None:
        p = self.tool.temp_png()
        if p:
            file_menu(self, [p]).exec(e.globalPos())


class QrTool(QWidget):
    key = "qr"
    title = "QR Code Maker"

    def __init__(self, hub) -> None:
        super().__init__()
        self.hub = hub
        self.img = None
        self.data = ""
        self.dark = settings.raw().value("qr_dark", "#000000")
        self.light = settings.raw().value("qr_light", "#ffffff")
        self.logo: str | None = settings.raw().value("qr_logo") or None
        if self.logo and not os.path.exists(self.logo):
            self.logo = None
        self._tmp: str | None = None
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(20)

        # ---------------- left: what goes in the code + style
        panel = QFrame()
        panel.setObjectName("card")
        pv = QVBoxLayout(panel)
        pv.setContentsMargins(20, 18, 20, 18)
        pv.setSpacing(12)
        self.kind = Segmented(KINDS, settings.raw().value("qr_kind", "link"))
        self.kind.changed.connect(self._kind_changed)
        set_help(self.kind, "What's in the code", "Link: opens a web page. Wi-Fi: phones join the network when "
                                                  "they scan it. Email: starts an email. Contact: saves a "
                                                  "contact card.")
        pv.addWidget(self.kind)

        self.url = _field("Paste a link, e.g. a Stream, OneDrive or YouTube link")
        self.text = QPlainTextEdit()
        self.text.setPlaceholderText("Any text")
        self.text.setFixedHeight(90)
        self.ssid = _field("Network name (SSID)")
        self.wpass = _field("Password")
        self.wsec = combo([("WPA", "WPA / WPA2 / WPA3"), ("WEP", "WEP"), ("nopass", "No password")], "qr_wsec", "WPA")
        self.whidden = QCheckBox("Hidden network")
        self.to = _field("name@example.com")
        self.subject = _field("Subject (optional)")
        self.body = QPlainTextEdit()
        self.body.setPlaceholderText("Message (optional)")
        self.body.setFixedHeight(70)
        self.cname = _field("Full name")
        self.cphone = _field("Phone (optional)")
        self.cemail = _field("Email (optional)")
        self.corg = _field("Organisation (optional)")
        self.cweb = _field("Website (optional)")
        self.forms = QStackedWidget()
        self.forms.addWidget(_form(("Link", self.url)))
        self.forms.addWidget(_form(("Text", self.text)))
        self.forms.addWidget(_form(("Network name", self.ssid), ("Password", self.wpass), ("Security", self.wsec),
                                   ("", self.whidden)))
        self.forms.addWidget(_form(("To", self.to), ("Subject", self.subject), ("Message", self.body)))
        self.forms.addWidget(_form(("Name", self.cname), ("Phone", self.cphone), ("Email", self.cemail),
                                   ("Organisation", self.corg), ("Website", self.cweb)))
        pv.addWidget(self.forms)

        sep = QFrame()
        sep.setObjectName("sep")
        pv.addWidget(sep)
        pv.addWidget(label("Caption under the code (optional)"))
        self.caption = _field("e.g. Scan to watch the Year 6 Farewell", "Caption",
                              "Printed under the code - handy on posters and slides.")
        pv.addWidget(self.caption)
        style = FlowLayout(None, 8, 8)
        self.fg_btn = QPushButton("Colour")
        self.fg_btn.clicked.connect(lambda: self._pick("dark"))
        set_help(self.fg_btn, "Code colour", "Keep it dark on a light background so every phone can read it.")
        self.bg_btn = QPushButton("Background")
        self.bg_btn.clicked.connect(lambda: self._pick("light"))
        self.logo_btn = QPushButton("Add logo")
        self.logo_btn.setIcon(icons.icon("image", "#c9ced8", 14))
        self.logo_btn.clicked.connect(self._pick_logo)
        set_help(self.logo_btn, "Logo", "Puts an image (e.g. your logo) in the middle. The code switches "
                                        "to its strongest error correction so it still scans. Click again to "
                                        "remove it.")
        self.size = combo([(600, "Small · 600 px"), (1200, "Medium · 1200 px"), (2400, "Print · 2400 px")],
                          "qr_size", 1200, 150)
        set_help(self.size, "Size", "Pixel size of the saved PNG. Print is sharp on A3 posters.")
        for w in (self.fg_btn, self.bg_btn, self.logo_btn, self.size):
            style.addWidget(w)
        pv.addLayout(style)
        pv.addStretch(1)
        side = QScrollArea()
        side.setWidgetResizable(True)
        side.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        side.setWidget(panel)
        lay.addWidget(side, 1)

        # ---------------- right: preview + actions
        right = QVBoxLayout()
        right.setSpacing(12)
        self.preview = PreviewLabel(self)
        set_help(self.preview, "Preview", "Updates as you type. Drag it straight into PowerPoint, Word, an email "
                                          "or a folder. Right-click to copy it.")
        right.addWidget(self.preview, 0, Qt.AlignHCenter)
        self.info = QLabel("")
        self.info.setProperty("muted", True)
        self.info.setAlignment(Qt.AlignCenter)
        self.info.setWordWrap(True)
        right.addWidget(self.info)
        self.name = _field("File name (optional)")
        right.addWidget(self.name)
        btns = FlowLayout(None, 8, 8)
        self.copy_btn = QPushButton("Copy image")
        self.copy_btn.setIcon(icons.icon("copy", "#c9ced8", 14))
        self.copy_btn.clicked.connect(self.copy_image)
        set_help(self.copy_btn, "Copy image", "Copies the picture so you can paste it into PowerPoint, Word, Teams "
                                              "or an email.")
        self.svg_btn = QPushButton("Save SVG")
        self.svg_btn.clicked.connect(lambda: self.save("svg"))
        set_help(self.svg_btn, "SVG", "A sharp-at-any-size vector file for designers and printers. (Logo and "
                                      "caption aren't included in SVG.)")
        btns.addWidget(self.copy_btn)
        btns.addWidget(self.svg_btn)
        clr = QPushButton("Clear")
        clr.setObjectName("ghost")
        clr.clicked.connect(self.clear)
        set_help(clr, "Clear", "Empties every box so you can start a new code. Colours and logo stay.")
        btns.addWidget(clr)
        right.addLayout(btns)
        self.save_btn = QPushButton("Save PNG")
        self.save_btn.setObjectName("primary")
        self.save_btn.setMinimumHeight(42)
        self.save_btn.setIcon(icons.icon("download", "#ffffff", 16))
        self.save_btn.clicked.connect(lambda: self.save("png"))
        right.addWidget(self.save_btn)
        right.addWidget(folder_link(), 0, Qt.AlignHCenter)   # where it's saved (same as every tool)
        self.saved = QLabel("")
        self.saved.setProperty("muted", True)
        self.saved.setWordWrap(True)
        right.addWidget(self.saved)
        right.addStretch(1)
        rw = QWidget()
        rw.setLayout(right)
        rw.setFixedWidth(310)
        lay.addWidget(rw)

        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(250)
        self.timer.timeout.connect(self.render)
        for w in (self.url, self.ssid, self.wpass, self.to, self.subject, self.cname, self.cphone, self.cemail,
                  self.corg, self.cweb, self.caption):
            w.textChanged.connect(self.timer.start)
        for w in (self.text, self.body):
            w.textChanged.connect(self.timer.start)
        self.wsec.currentIndexChanged.connect(self.timer.start)
        self.whidden.toggled.connect(self.timer.start)
        self.size.currentIndexChanged.connect(self.timer.start)
        self._kind_changed(self.kind.value())
        self._style_buttons()

    # ---------------- inputs
    def _kind_changed(self, k) -> None:
        settings.set("qr_kind", k)
        self.forms.setCurrentIndex([x[0] for x in KINDS].index(k))
        self.render()

    def _fields(self) -> dict:
        return {"url": self.url.text(), "text": self.text.toPlainText(), "ssid": self.ssid.text(),
                "password": self.wpass.text(), "security": self.wsec.currentData(), "hidden": self.whidden.isChecked(),
                "to": self.to.text(), "subject": self.subject.text(), "body": self.body.toPlainText(),
                "name": self.cname.text(), "phone": self.cphone.text(), "email": self.cemail.text(),
                "org": self.corg.text(), "web": self.cweb.text()}

    def _pick(self, which: str) -> None:
        cur = QColor(self.dark if which == "dark" else self.light)
        c = QColorDialog.getColor(cur, self, "Choose colour")
        if not c.isValid():
            return
        if which == "dark":
            self.dark = c.name()
            settings.set("qr_dark", self.dark)
        else:
            self.light = c.name()
            settings.set("qr_light", self.light)
        self._style_buttons()
        self.render()

    def _pick_logo(self) -> None:
        if self.logo:
            self.logo = None
            settings.set("qr_logo", "")
        else:
            f, _ = QFileDialog.getOpenFileName(self, "Choose a logo", str(Path.home()), "Images (*.png *.jpg *.jpeg *.webp)")
            if not f:
                return
            self.logo = f
            settings.set("qr_logo", f)
        self._style_buttons()
        self.render()

    def _style_buttons(self) -> None:
        for btn, col in ((self.fg_btn, self.dark), (self.bg_btn, self.light)):
            pm = QPixmap(14, 14)
            pm.fill(QColor(col))
            btn.setIcon(pm)
        self.logo_btn.setText("Remove logo" if self.logo else "Add logo")

    # ---------------- render / output
    def render(self) -> None:
        self._tmp = None
        try:
            self.data = qrcodes.payload(self.kind.value(), self._fields())
        except ToolError as e:
            self.img = None
            self.preview.setPixmap(QPixmap())
            self.preview.setText(str(e))
            self.info.setText("")
            self._enable(False)
            return
        try:
            self.img = qrcodes.render(self.data, int(self.size.currentData()), self.dark, self.light, self.logo,
                                      self.caption.text())
        except Exception as e:  # noqa
            self.img = None
            self.preview.setText(f"Couldn't make the code: {e}")
            self._enable(False)
            return
        buf = io.BytesIO()
        self.img.save(buf, "PNG")
        pm = QPixmap()
        pm.loadFromData(buf.getvalue())
        self.preview.setPixmap(pm.scaled(320, 320, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        lum = QColor(self.dark).lightness() - QColor(self.light).lightness()
        warn = "  ·  Low contrast: some phones may not scan it" if lum > -110 else ""
        self.info.setText(f"{len(self.data)} characters{warn}")
        self._enable(True)

    def _enable(self, on: bool) -> None:
        for b in (self.save_btn, self.svg_btn, self.copy_btn):
            b.setEnabled(on)
        self.svg_btn.setEnabled(on and not self.logo and not self.caption.text().strip())

    def _default_name(self) -> str:
        if self.name.text().strip():
            return self.name.text().strip()
        k = self.kind.value()
        base = {"link": self.url.text(), "wifi": f"Wi-Fi {self.ssid.text()}", "email": f"Email {self.to.text()}",
                "contact": self.cname.text(), "text": self.text.toPlainText()[:30]}.get(k, "")
        base = base.replace("https://", "").replace("http://", "").strip("/ ")
        return f"QR - {fileops.clean_name(base)[:50] or 'code'}"

    def temp_png(self) -> str | None:
        if self.img is None:
            return None
        if not self._tmp or not os.path.exists(self._tmp):
            d = work_dir("qr")
            p = d / f"{self._default_name()}.png"
            qrcodes.save_png(self.img, p)
            self._tmp = str(p)
        return self._tmp

    def copy_image(self) -> None:
        if self.img is None:
            return
        buf = io.BytesIO()
        self.img.save(buf, "PNG")
        QGuiApplication.clipboard().setImage(QImage.fromData(buf.getvalue()))
        self.hub.toast.show_message("QR code copied. Paste it into PowerPoint, Word, Teams or an email.")

    def save(self, kind: str) -> None:
        if self.img is None:
            return
        out_dir = settings.get("output_dir")
        if settings.get("save_mode") == "ask":
            out_dir = QFileDialog.getExistingDirectory(self, "Save to…", out_dir)
            if not out_dir:
                return
        dst = out_path(out_dir, self._default_name(), kind)
        if kind == "png":
            qrcodes.save_png(self.img, dst)
        else:
            qrcodes.save_svg(self.data, dst, self.dark, self.light)
        self.hub.history.add(title=dst.stem, url=self.data[:500], fmt=kind, quality="", normalized=0,
                             path=str(dst), size=os.path.getsize(dst), site="QR Code")
        self.saved.setText(f"Saved {dst.name} · drag the preview to use it anywhere")
        self.hub.toast.show_message(f"Saved {dst.name}", "Show", lambda: __import__(
            "toolkit.ui.platform", fromlist=["reveal_in_folder"]).reveal_in_folder(str(dst)))
        self.hub.notify_done()

    def clear(self) -> None:
        for w in (self.url, self.ssid, self.wpass, self.to, self.subject, self.cname, self.cphone, self.cemail,
                  self.corg, self.cweb, self.caption, self.name):
            w.clear()
        self.text.clear()
        self.body.clear()
        self.whidden.setChecked(False)
        self.saved.setText("")
        self.render()

    def add_paths(self, paths: list[str]) -> int:
        imgs = [p for p in paths if Path(p).suffix.lower() in (".png", ".jpg", ".jpeg", ".webp")]
        if imgs:
            self.logo = imgs[0]
            settings.set("qr_logo", self.logo)
            self._style_buttons()
            self.render()
            self.hub.toast.show_message("Using that image as the logo.")
            return 1
        return 0

    def busy_count(self) -> int:
        return 0

    def overall_progress(self) -> list[float]:
        return []
