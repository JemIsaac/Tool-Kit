"""Help mode: hover over anything to learn what it does, plus a tips & tricks sheet."""
from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QCursor, QFont, QFontMetrics, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QApplication, QDialog, QHBoxLayout, QLabel, QPushButton, QTextBrowser,
                               QVBoxLayout, QWidget)

from .theme import ACCENT, BORDER, MUTED, SURFACE_2, TEXT, TRIM_YELLOW


def set_help(widget: QWidget, title: str, body: str = "") -> QWidget:
    """Attach help text that appears in help mode (and a short tooltip otherwise)."""
    widget.setProperty("help_title", title)
    widget.setProperty("help_body", body)
    return widget


def _find_help(w: QWidget | None) -> QWidget | None:
    while w is not None:
        if w.property("help_title"):
            return w
        w = w.parentWidget()
    return None


class _Overlay(QWidget):
    """Transparent layer over a window that outlines the hovered control and shows a bubble."""

    def __init__(self, host: QWidget) -> None:
        super().__init__(host)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_NoSystemBackground)
        self.target: QWidget | None = None
        self.hide()

    def sync(self) -> None:
        self.setGeometry(self.parentWidget().rect())
        self.raise_()

    def show_for(self, w: QWidget | None) -> None:
        if w is not self.target:
            self.target = w
            self.update()

    def paintEvent(self, e) -> None:
        w = self.target
        if not w or not w.isVisible():
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        tl = w.mapTo(self.parentWidget(), QPoint(0, 0))
        r = QRectF(tl.x() - 3, tl.y() - 3, w.width() + 6, w.height() + 6)
        p.setPen(QPen(QColor(TRIM_YELLOW), 2))
        p.setBrush(QColor(255, 197, 49, 22))
        p.drawRoundedRect(r, 9, 9)

        title = str(w.property("help_title") or "")
        body = str(w.property("help_body") or "")
        tf = QFont(self.font())
        tf.setBold(True)
        tf.setPointSizeF(10.5)
        bf = QFont(self.font())
        bf.setPointSizeF(9.5)
        maxw = min(360, self.width() - 32)
        tm, bm = QFontMetrics(tf), QFontMetrics(bf)
        trect = tm.boundingRect(QRect(0, 0, maxw, 1000), Qt.TextWordWrap, title)
        brect = bm.boundingRect(QRect(0, 0, maxw, 2000), Qt.TextWordWrap, body) if body else QRect()
        bw = max(trect.width(), brect.width()) + 28
        bh = trect.height() + (brect.height() + 6 if body else 0) + 22
        # place below the control, or above if there's no room
        x = max(12, min(self.width() - bw - 12, r.center().x() - bw / 2))
        y = r.bottom() + 10
        if y + bh > self.height() - 8:
            y = r.top() - bh - 10
        y = max(8, y)
        bubble = QRectF(x, y, bw, bh)
        path = QPainterPath()
        path.addRoundedRect(bubble, 10, 10)
        p.setPen(QPen(QColor(BORDER), 1))
        p.setBrush(QColor(SURFACE_2))
        p.drawPath(path)
        p.fillRect(QRectF(bubble.left(), bubble.top() + 10, 3, bubble.height() - 20), QColor(TRIM_YELLOW))
        p.setPen(QColor(TEXT))
        p.setFont(tf)
        p.drawText(QRectF(x + 14, y + 11, bw - 28, trect.height()), Qt.TextWordWrap, title)
        if body:
            p.setPen(QColor(MUTED))
            p.setFont(bf)
            p.drawText(QRectF(x + 14, y + 11 + trect.height() + 6, bw - 28, brect.height()),
                       Qt.TextWordWrap, body)
        p.end()


class HelpMode(QObject):
    """Turns hover-help on/off for one or more windows."""
    toggled = Signal(bool)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.active = False
        self.overlays: dict[QWidget, _Overlay] = {}

    def attach(self, window: QWidget) -> None:
        if window not in self.overlays:
            self.overlays[window] = _Overlay(window)
            window.destroyed.connect(lambda *_: self.overlays.pop(window, None))
            if self.active:
                self.overlays[window].sync()
                self.overlays[window].show()

    def set_active(self, on: bool) -> None:
        if on == self.active:
            return
        self.active = on
        app = QApplication.instance()
        if on:
            app.installEventFilter(self)
            for ov in self.overlays.values():
                ov.sync()
                ov.show()
        else:
            app.removeEventFilter(self)
            for ov in self.overlays.values():
                ov.show_for(None)
                ov.hide()
        self.toggled.emit(on)

    def toggle(self) -> None:
        self.set_active(not self.active)

    def eventFilter(self, obj, ev) -> bool:
        t = ev.type()
        if t == QEvent.KeyPress and ev.key() == Qt.Key_Escape:
            self.set_active(False)
            return True
        if t in (QEvent.MouseMove, QEvent.HoverMove, QEvent.Enter):
            w = QApplication.widgetAt(QCursor.pos())
            target = _find_help(w)
            win = w.window() if w else None
            for host, ov in self.overlays.items():
                if host is win:
                    if not ov.isVisible():
                        ov.sync()
                        ov.show()
                    ov.raise_()
                    ov.show_for(target)
                else:
                    ov.show_for(None)
        elif t == QEvent.Resize and obj in self.overlays:
            self.overlays[obj].sync()
        elif t == QEvent.ToolTip:
            return True   # the bubble replaces tooltips while help mode is on
        return False


TIPS_HTML = f"""
<style>
h3 {{ color: {TEXT}; margin: 18px 0 6px 0; font-size: 11pt; }}
p, li {{ color: {MUTED}; line-height: 150%; }}
b {{ color: {TEXT}; }}
td {{ color: {MUTED}; padding: 3px 18px 3px 0; }}
kbd {{ color: {TEXT}; }}
</style>
<h3>The toolkit</h3>
<ul>
<li>Type what you want on the home screen, e.g. <b>shrink</b>, <b>heic</b> or <b>record</b>, and press <b>Enter</b>. <b>Ctrl+K</b> jumps there from anywhere.</li>
<li><b>Drop files on the home screen</b> and it asks which tool should handle them.</li>
<li>Copy files in File Explorer, open a tool and press <b>Ctrl+V</b> to add them.</li>
<li><b>Ctrl+1</b> to <b>Ctrl+8</b> open the tools in order. <b>Alt+Home</b> goes back to the grid.</li>
</ul>
<h3>Finished files</h3>
<ul>
<li><b>Drag a finished file</b> out of any tool into a folder, an email or Teams. That makes a copy, and the original stays put.</li>
<li><b>Right-click</b> a finished file (or select it and press <b>Ctrl+C</b>) to copy it, then paste it anywhere.</li>
<li><b>Double-click a name</b> (or press <b>F2</b>) to rename. Before processing, this sets the output name. Afterwards, it renames the saved file.</li>
<li>In a tool's list, click cards to <b>select</b> them (Ctrl/Shift-click for several, <b>Ctrl+A</b> for all), then press <b>Delete</b>. <b>Clear all</b> empties the list, and there's always <b>Undo</b>.</li>
<li>Drop a whole <b>folder</b> on a tool to add everything inside it.</li>
<li><b>QR Code Maker</b>: drag the finished code straight into PowerPoint or Word, or right-click it to copy.</li>
<li>The <b>History</b> page (the clock icon, or <b>Ctrl+H</b>) keeps everything you've made. You can drag files out of there too.</li>
</ul>
<h3>Getting media in</h3>
<ul>
<li><b>Copy a link and switch to the app.</b> It notices the link and offers to add it.</li>
<li>Paste <b>several links at once</b>. Each one gets its own item.</li>
<li>Paste a <b>playlist link</b> to add every video in it. A link to <b>one video inside a playlist</b> adds just that video, and you can click <b>Add whole playlist</b> if you want the rest.</li>
<li><b>Drag</b> a link from your browser, or a video/audio file from File Explorer, onto the window.</li>
<li>In Instagram, Facebook or YouTube apps use <b>Share › Copy link</b>.</li>
</ul>
<h3>Trimming like a pro</h3>
<ul>
<li>Drag the <b>yellow handles</b>. The preview jumps to the frame you're on, so you can find the exact moment.</li>
<li>Press <b>I</b> to set the start and <b>O</b> to set the end at the playhead while it plays.</li>
<li>Type times any way you like: <b>83.5</b>, <b>1:23.5</b> or <b>1m23s</b>.</li>
<li>Hold <b>Shift</b> with the arrow keys or − / + to move in whole seconds.</li>
<li><b>Slideshow:</b> "Each photo shows for" is the time a photo is fully on screen; transitions are added on top. The expected length updates as you go. Video clips play in full, and the music can dip under them.</li>
<li>Turn on <b>Loop</b> to hear the cut over and over while you fine-tune it.</li>
</ul>
<h3>Good to know</h3>
<ul>
<li><b>MP4</b> files are always saved as H.264. They play in PowerPoint, Teams, ProPresenter and on TVs.</li>
<li>Choose <b>720p</b> or <b>480p</b> for much smaller files. They're plenty for a classroom screen.</li>
<li>Conversions use your <b>graphics card</b> when the PC has one that supports it, which is several times faster. You can turn this off in Settings.</li>
<li><b>Normalise</b> makes clips play at the same loudness, which is great for assemblies and playlists.</li>
<li>Sources are kept for 7 days, so you can re-trim or change the format <b>without downloading again</b>.</li>
<li>Removed something by mistake? Click <b>Undo</b> in the message at the bottom.</li>
<li>If a site stops working, open <b>Settings › Update download engine</b>.</li>
<li>Instagram and Facebook need you to be logged in. Use <b>Settings › Use logins from</b> and pick Firefox.</li>
</ul>
<h3>Keyboard shortcuts</h3>
<table>
<tr><td><kbd>Ctrl+V</kbd></td><td>Add the link on the clipboard (from anywhere in the window)</td></tr>
<tr><td><kbd>Ctrl+O</kbd></td><td>Add files to the current tool</td></tr>
<tr><td><kbd>Ctrl+Enter</kbd></td><td>Start everything in the current tool</td></tr>
<tr><td><kbd>Ctrl+K</kbd></td><td>Find a tool</td></tr>
<tr><td><kbd>Ctrl+1…8</kbd></td><td>Open a tool</td></tr>
<tr><td><kbd>Alt+Home</kbd></td><td>Back to the home grid</td></tr>
<tr><td><kbd>Ctrl+H</kbd></td><td>History</td></tr>
<tr><td><kbd>Ctrl+C</kbd> / <kbd>F2</kbd></td><td>Copy / rename the selected finished file</td></tr>
<tr><td><kbd>Ctrl+,</kbd></td><td>Settings</td></tr>
<tr><td><kbd>F1</kbd></td><td>Help mode on/off</td></tr>
<tr><td><kbd>Space</kbd></td><td>Trim editor: play / pause</td></tr>
<tr><td><kbd>I</kbd> / <kbd>O</kbd></td><td>Trim editor: set start / end at playhead</td></tr>
<tr><td><kbd>← →</kbd></td><td>Trim editor: nudge 0.1 s (Shift = 1 s)</td></tr>
</table>
"""


class TipsDialog(QDialog):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Tips & tricks")
        self.resize(620, 680)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(28, 24, 28, 22)
        lay.setSpacing(12)
        t = QLabel("Tips & tricks")
        t.setObjectName("title")
        lay.addWidget(t)
        tb = QTextBrowser()
        tb.setOpenExternalLinks(True)
        tb.setHtml(TIPS_HTML)
        lay.addWidget(tb, 1)
        row = QHBoxLayout()
        row.addStretch(1)
        ok = QPushButton("Got it")
        ok.setObjectName("primary")
        ok.setMinimumWidth(100)
        ok.clicked.connect(self.accept)
        row.addWidget(ok)
        lay.addLayout(row)
