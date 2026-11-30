"""Crisp line icons drawn in code, so they look the same on every PC."""
from __future__ import annotations

import math
from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap

GRID = 24.0  # icons are designed on a 24x24 grid


def _pen(p: QPainter, color: QColor, w: float = 1.8) -> None:
    pen = QPen(color, w, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)


def _draw(name: str, p: QPainter, c: QColor) -> None:
    _pen(p, c)
    if name == "help":
        p.drawEllipse(QPointF(12, 12), 9, 9)
        path = QPainterPath(QPointF(9.4, 9.5))
        path.cubicTo(9.4, 6.4, 14.8, 6.4, 14.8, 9.4)
        path.cubicTo(14.8, 11.4, 12, 11.6, 12, 13.8)
        p.drawPath(path)
        p.setBrush(c)
        p.setPen(Qt.NoPen)
        p.drawEllipse(QPointF(12, 16.9), 1.15, 1.15)
    elif name == "settings":
        teeth, r_out, r_in = 8, 9.4, 7.2
        path = QPainterPath()
        pts = []
        for i in range(teeth * 4):
            a = (i / (teeth * 4)) * 2 * math.pi
            r = r_out if (i % 4) in (0, 1) else r_in
            pts.append(QPointF(12 + r * math.cos(a), 12 + r * math.sin(a)))
        path.moveTo(pts[0])
        for pt in pts[1:]:
            path.lineTo(pt)
        path.closeSubpath()
        p.drawPath(path)
        p.drawEllipse(QPointF(12, 12), 3, 3)
    elif name == "folder":
        path = QPainterPath(QPointF(3, 7))
        path.lineTo(3, 18)
        path.quadTo(3, 19.5, 4.5, 19.5)
        path.lineTo(19.5, 19.5)
        path.quadTo(21, 19.5, 21, 18)
        path.lineTo(21, 9.5)
        path.quadTo(21, 8, 19.5, 8)
        path.lineTo(12, 8)
        path.lineTo(10, 5.5)
        path.lineTo(4.5, 5.5)
        path.quadTo(3, 5.5, 3, 7)
        p.drawPath(path)
    elif name == "scissors":
        p.drawEllipse(QPointF(6.5, 17.5), 2.6, 2.6)
        p.drawEllipse(QPointF(17.5, 17.5), 2.6, 2.6)
        p.drawLine(QPointF(8.4, 15.6), QPointF(18, 4))
        p.drawLine(QPointF(15.6, 15.6), QPointF(6, 4))
    elif name == "wave":
        for x, h in ((4, 3), (8, 8), (12, 13), (16, 7), (20, 4)):
            p.drawLine(QPointF(x, 12 - h / 2), QPointF(x, 12 + h / 2))
    elif name == "more":
        p.setBrush(c)
        p.setPen(Qt.NoPen)
        for x in (5.5, 12, 18.5):
            p.drawEllipse(QPointF(x, 12), 1.7, 1.7)
    elif name == "close":
        p.drawLine(QPointF(6.5, 6.5), QPointF(17.5, 17.5))
        p.drawLine(QPointF(17.5, 6.5), QPointF(6.5, 17.5))
    elif name == "play":
        path = QPainterPath(QPointF(8, 5.5))
        path.lineTo(18.5, 12)
        path.lineTo(8, 18.5)
        path.closeSubpath()
        p.setBrush(c)
        p.drawPath(path)
    elif name == "pause":
        p.setBrush(c)
        p.setPen(Qt.NoPen)
        p.drawRoundedRect(QRectF(7, 5.5, 3.6, 13), 1.2, 1.2)
        p.drawRoundedRect(QRectF(13.4, 5.5, 3.6, 13), 1.2, 1.2)
    elif name == "plus":
        p.drawLine(QPointF(12, 5), QPointF(12, 19))
        p.drawLine(QPointF(5, 12), QPointF(19, 12))
    elif name == "minus":
        p.drawLine(QPointF(6, 12), QPointF(18, 12))
    elif name == "download":
        p.drawLine(QPointF(12, 4), QPointF(12, 15))
        p.drawPolyline([QPointF(7.5, 10.5), QPointF(12, 15), QPointF(16.5, 10.5)])
        p.drawPolyline([QPointF(4.5, 15.5), QPointF(4.5, 19.5), QPointF(19.5, 19.5), QPointF(19.5, 15.5)])
    elif name == "paste":
        p.drawRoundedRect(QRectF(5, 5, 14, 16), 2, 2)
        p.drawRoundedRect(QRectF(9, 3, 6, 4), 1.2, 1.2)
    elif name == "file":
        path = QPainterPath(QPointF(6, 3.5))
        path.lineTo(14, 3.5)
        path.lineTo(19, 8.5)
        path.lineTo(19, 20.5)
        path.lineTo(6, 20.5)
        path.closeSubpath()
        p.drawPath(path)
        p.drawPolyline([QPointF(14, 3.5), QPointF(14, 8.5), QPointF(19, 8.5)])
    elif name == "link":
        p.save()
        p.translate(12, 12)
        p.rotate(-45)
        p.drawRoundedRect(QRectF(-9, -3.2, 9, 6.4), 3.2, 3.2)
        p.drawRoundedRect(QRectF(0, -3.2, 9, 6.4), 3.2, 3.2)
        p.restore()
    elif name == "check":
        p.drawPolyline([QPointF(5, 12.5), QPointF(10, 17.5), QPointF(19, 7)])
    elif name == "retry":
        rect = QRectF(5, 5, 14, 14)
        p.drawArc(rect, 60 * 16, 280 * 16)
        p.drawPolyline([QPointF(15.5, 3.8), QPointF(16, 7.3), QPointF(19.3, 6.2)])
    elif name == "chevron-down":
        p.drawPolyline([QPointF(7, 10), QPointF(12, 15), QPointF(17, 10)])
    elif name == "trash":
        p.drawLine(QPointF(4.5, 6.5), QPointF(19.5, 6.5))
        p.drawPolyline([QPointF(9.5, 6.5), QPointF(9.5, 4), QPointF(14.5, 4), QPointF(14.5, 6.5)])
        path = QPainterPath(QPointF(6.5, 6.5))
        path.lineTo(7.5, 20)
        path.lineTo(16.5, 20)
        path.lineTo(17.5, 6.5)
        p.drawPath(path)
    elif name == "search":
        p.drawEllipse(QPointF(10.5, 10.5), 6, 6)
        p.drawLine(QPointF(15, 15), QPointF(20, 20))
    elif name == "bulb":
        path = QPainterPath()
        path.addEllipse(QPointF(12, 9.5), 6, 6)
        p.drawArc(QRectF(6, 3.5, 12, 12), -40 * 16, 260 * 16)
        p.drawLine(QPointF(9.5, 14.5), QPointF(9.5, 17))
        p.drawLine(QPointF(14.5, 14.5), QPointF(14.5, 17))
        p.drawLine(QPointF(9.5, 17.5), QPointF(14.5, 17.5))
        p.drawLine(QPointF(10.5, 20.5), QPointF(13.5, 20.5))
    elif name == "loop":
        p.drawArc(QRectF(3.5, 6, 17, 12), 30 * 16, 300 * 16)
        p.drawPolyline([QPointF(17, 4.5), QPointF(19.6, 7.6), QPointF(16.2, 9.2)])
    elif name == "playhead":
        p.drawLine(QPointF(12, 5), QPointF(12, 19))
        p.setBrush(c)
        path = QPainterPath(QPointF(8.5, 4))
        path.lineTo(15.5, 4)
        path.lineTo(12, 8)
        path.closeSubpath()
        p.drawPath(path)
    elif name == "home":
        p.drawPolyline([QPointF(3.5, 11), QPointF(12, 4), QPointF(20.5, 11)])
        path = QPainterPath(QPointF(6, 9.5))
        path.lineTo(6, 19.5)
        path.lineTo(18, 19.5)
        path.lineTo(18, 9.5)
        p.drawPath(path)
        p.drawRect(QRectF(10, 13.5, 4, 6))
    elif name == "grid":
        for x in (4, 13):
            for y in (4, 13):
                p.drawRoundedRect(QRectF(x, y, 7, 7), 1.6, 1.6)
    elif name == "clock":
        p.drawEllipse(QPointF(12, 12), 8.5, 8.5)
        p.drawPolyline([QPointF(12, 7), QPointF(12, 12), QPointF(15.5, 14)])
    elif name == "compress":
        p.drawPolyline([QPointF(4, 9), QPointF(9, 9), QPointF(9, 4)])
        p.drawLine(QPointF(9, 9), QPointF(3.5, 3.5))
        p.drawPolyline([QPointF(20, 15), QPointF(15, 15), QPointF(15, 20)])
        p.drawLine(QPointF(15, 15), QPointF(20.5, 20.5))
        p.drawRoundedRect(QRectF(3.5, 13, 8, 7.5), 1.5, 1.5)
        p.drawRoundedRect(QRectF(12.5, 3.5, 8, 7.5), 1.5, 1.5)
    elif name == "convert":
        p.drawArc(QRectF(4, 4, 16, 16), 20 * 16, 140 * 16)
        p.drawPolyline([QPointF(4.2, 7.2), QPointF(4.6, 11), QPointF(8.2, 9.8)])
        p.drawArc(QRectF(4, 4, 16, 16), 200 * 16, 140 * 16)
        p.drawPolyline([QPointF(19.8, 16.8), QPointF(19.4, 13), QPointF(15.8, 14.2)])
    elif name == "photos":
        p.drawRoundedRect(QRectF(6.5, 3.5, 14, 11), 2, 2)
        path = QPainterPath(QPointF(3.5, 8))
        path.lineTo(3.5, 20.5)
        path.lineTo(16.5, 20.5)
        p.drawPath(path)
        p.drawPolyline([QPointF(8.5, 13), QPointF(12, 9.5), QPointF(14.5, 12), QPointF(16, 10.5), QPointF(19, 13.5)])
        p.drawEllipse(QPointF(16.5, 7), 1.2, 1.2)
    elif name == "join":
        p.drawRoundedRect(QRectF(2.5, 7, 7.5, 10), 1.5, 1.5)
        p.drawRoundedRect(QRectF(14, 7, 7.5, 10), 1.5, 1.5)
        p.drawLine(QPointF(10.5, 12), QPointF(13.5, 12))
    elif name == "record":
        p.drawEllipse(QPointF(12, 12), 8.5, 8.5)
        p.setBrush(c)
        p.drawEllipse(QPointF(12, 12), 4, 4)
    elif name == "stop":
        p.setBrush(c)
        p.drawRoundedRect(QRectF(6.5, 6.5, 11, 11), 2, 2)
    elif name == "sparkle":
        path = QPainterPath(QPointF(10, 3))
        path.quadTo(11, 10, 17, 11)
        path.quadTo(11, 12, 10, 19)
        path.quadTo(9, 12, 3, 11)
        path.quadTo(9, 10, 10, 3)
        p.drawPath(path)
        p.drawLine(QPointF(18, 3.5), QPointF(18, 8.5))
        p.drawLine(QPointF(15.5, 6), QPointF(20.5, 6))
    elif name == "pencil":
        path = QPainterPath(QPointF(4, 20))
        path.lineTo(5, 15.5)
        path.lineTo(15.5, 5)
        path.lineTo(19, 8.5)
        path.lineTo(8.5, 19)
        path.closeSubpath()
        p.drawPath(path)
        p.drawLine(QPointF(13, 7.5), QPointF(16.5, 11))
    elif name == "copy":
        p.drawRoundedRect(QRectF(8, 8, 12, 12.5), 2, 2)
        path = QPainterPath(QPointF(16, 8))
        path.lineTo(16, 5.5)
        path.quadTo(16, 3.5, 14, 3.5)
        path.lineTo(6, 3.5)
        path.quadTo(4, 3.5, 4, 5.5)
        path.lineTo(4, 14)
        path.quadTo(4, 16, 6, 16)
        path.lineTo(8, 16)
        p.drawPath(path)
    elif name == "music":
        p.drawLine(QPointF(9, 17), QPointF(9, 5))
        p.drawLine(QPointF(9, 5), QPointF(19, 3.5))
        p.drawLine(QPointF(19, 3.5), QPointF(19, 15))
        p.setBrush(c)
        p.drawEllipse(QPointF(6.5, 17.5), 2.6, 2.1)
        p.drawEllipse(QPointF(16.5, 15.5), 2.6, 2.1)
    elif name == "image":
        p.drawRoundedRect(QRectF(3.5, 4.5, 17, 15), 2, 2)
        p.drawPolyline([QPointF(4, 16), QPointF(9, 11), QPointF(13, 15), QPointF(15.5, 12.5), QPointF(20, 17)])
        p.drawEllipse(QPointF(15.5, 8.5), 1.4, 1.4)
    elif name == "video":
        p.drawRoundedRect(QRectF(3, 6, 13, 12), 2, 2)
        path = QPainterPath(QPointF(16, 10.5))
        path.lineTo(21, 7.5)
        path.lineTo(21, 16.5)
        path.lineTo(16, 13.5)
        p.drawPath(path)
    elif name == "film":
        p.drawRoundedRect(QRectF(3.5, 4, 17, 16), 2.5, 2.5)
        p.drawLine(QPointF(7.5, 4), QPointF(7.5, 20))
        p.drawLine(QPointF(16.5, 4), QPointF(16.5, 20))
        for y in (8, 12, 16):
            p.drawLine(QPointF(3.5, y), QPointF(7.5, y))
            p.drawLine(QPointF(16.5, y), QPointF(20.5, y))
    elif name == "text":
        p.drawLine(QPointF(5, 6), QPointF(19, 6))
        p.drawLine(QPointF(12, 6), QPointF(12, 19))
        p.drawLine(QPointF(9, 19), QPointF(15, 19))
    elif name in ("undo", "redo"):
        if name == "redo":
            p.translate(24, 0)
            p.scale(-1, 1)
        path = QPainterPath(QPointF(9, 6))
        path.lineTo(5, 10)
        path.lineTo(9, 14)
        p.drawPath(path)
        path = QPainterPath(QPointF(5, 10))
        path.lineTo(14, 10)
        path.cubicTo(18.5, 10, 20, 13, 20, 15)
        path.cubicTo(20, 17.5, 18, 19, 15, 19)
        path.lineTo(11, 19)
        p.drawPath(path)
    elif name == "monitor":
        p.drawRoundedRect(QRectF(3, 4, 18, 12.5), 2, 2)
        p.drawLine(QPointF(12, 16.5), QPointF(12, 20))
        p.drawLine(QPointF(8, 20), QPointF(16, 20))
    elif name == "camera":
        p.drawRoundedRect(QRectF(3, 7, 18, 12), 2.5, 2.5)
        p.drawEllipse(QPointF(12, 13), 3.4, 3.4)
        p.drawPolyline([QPointF(8, 7), QPointF(9.5, 4.5), QPointF(14.5, 4.5), QPointF(16, 7)])
    elif name == "mic":
        p.drawRoundedRect(QRectF(9, 3, 6, 11), 3, 3)
        p.drawArc(QRectF(5.5, 6, 13, 11), 200 * 16, 140 * 16)
        p.drawLine(QPointF(12, 17), QPointF(12, 20.5))
    elif name == "shuffle":
        p.drawPolyline([QPointF(3.5, 7), QPointF(8, 7), QPointF(15, 17), QPointF(20, 17)])
        p.drawPolyline([QPointF(3.5, 17), QPointF(8, 17), QPointF(15, 7), QPointF(20, 7)])
        p.drawPolyline([QPointF(17.5, 4.5), QPointF(20, 7), QPointF(17.5, 9.5)])
        p.drawPolyline([QPointF(17.5, 14.5), QPointF(20, 17), QPointF(17.5, 19.5)])
    elif name == "arrow-up":
        p.drawLine(QPointF(12, 19), QPointF(12, 5))
        p.drawPolyline([QPointF(6.5, 10.5), QPointF(12, 5), QPointF(17.5, 10.5)])
    elif name == "arrow-down":
        p.drawLine(QPointF(12, 5), QPointF(12, 19))
        p.drawPolyline([QPointF(6.5, 13.5), QPointF(12, 19), QPointF(17.5, 13.5)])
    elif name == "person":
        p.drawEllipse(QPointF(12, 8.2), 3.6, 3.6)
        path = QPainterPath(QPointF(4.5, 20))
        path.cubicTo(4.5, 14.2, 8, 13.2, 12, 13.2)
        path.cubicTo(16, 13.2, 19.5, 14.2, 19.5, 20)
        p.drawPath(path)
    elif name == "qr":
        for x, y in ((3.5, 3.5), (13.5, 3.5), (3.5, 13.5)):
            p.drawRoundedRect(QRectF(x, y, 7, 7), 1.2, 1.2)
        p.setBrush(c)
        p.setPen(Qt.NoPen)
        for x, y in ((5.5, 5.5), (15.5, 5.5), (5.5, 15.5)):
            p.drawRect(QRectF(x, y, 3, 3))
        for x, y in ((13.5, 13.5), (17.5, 13.5), (15.5, 15.5), (13.5, 17.5), (17.5, 17.5)):
            p.drawRect(QRectF(x, y, 2.6, 2.6))
    elif name == "magnet":
        path = QPainterPath(QPointF(6, 4))
        path.lineTo(6, 12)
        path.arcTo(QRectF(6, 6, 12, 12), 180, 180)
        path.lineTo(18, 4)
        p.drawPath(path)
        p.drawLine(QPointF(3.8, 8), QPointF(8.2, 8))
        p.drawLine(QPointF(15.8, 8), QPointF(20.2, 8))
    elif name == "cursor":
        p.drawPolygon([QPointF(6, 3.5), QPointF(18, 13.5), QPointF(12.5, 14.2), QPointF(9.8, 20)])
    elif name in ("panel-left", "panel-right", "panel-bottom"):
        p.drawRoundedRect(QRectF(3.5, 4.5, 17, 15), 2.5, 2.5)
        if name == "panel-left":
            p.drawLine(QPointF(9.5, 4.5), QPointF(9.5, 19.5))
        elif name == "panel-right":
            p.drawLine(QPointF(14.5, 4.5), QPointF(14.5, 19.5))
        else:
            p.drawLine(QPointF(3.5, 13.5), QPointF(20.5, 13.5))
    elif name == "eye":
        path = QPainterPath(QPointF(2.5, 12))
        path.quadTo(12, 2.5, 21.5, 12)
        path.quadTo(12, 21.5, 2.5, 12)
        p.drawPath(path)
        p.drawEllipse(QPointF(12, 12), 3, 3)
    elif name in ("volume", "mute"):
        p.drawPolygon([QPointF(4, 9.5), QPointF(8, 9.5), QPointF(13, 5), QPointF(13, 19), QPointF(8, 14.5),
                       QPointF(4, 14.5)])
        if name == "volume":
            p.drawArc(QRectF(12, 8, 6, 8), -60 * 16, 120 * 16)
            p.drawArc(QRectF(12, 5, 9, 14), -60 * 16, 120 * 16)
        else:
            p.drawLine(QPointF(16, 9.5), QPointF(21, 14.5))
            p.drawLine(QPointF(21, 9.5), QPointF(16, 14.5))
    elif name == "export":
        p.drawPolyline([QPointF(12, 15), QPointF(12, 3.5)])
        p.drawPolyline([QPointF(7.5, 8), QPointF(12, 3.5), QPointF(16.5, 8)])
        p.drawPolyline([QPointF(5, 12), QPointF(5, 20), QPointF(19, 20), QPointF(19, 12)])
    elif name == "palette":
        path = QPainterPath(QPointF(12, 3.5))
        path.cubicTo(5, 3.5, 2.5, 9.5, 4.5, 14.5)
        path.cubicTo(6, 18.5, 10, 20.5, 12, 20.5)
        path.cubicTo(13.8, 20.5, 14, 18.5, 13, 17)
        path.cubicTo(12, 15.4, 13.4, 14, 15, 14)
        path.cubicTo(19, 14, 21.5, 12, 20.8, 9)
        path.cubicTo(20, 5.5, 16.5, 3.5, 12, 3.5)
        p.drawPath(path)
        p.setBrush(c)
        p.setPen(Qt.NoPen)
        for x, y in ((8, 9), (12, 7), (16, 9), (7.5, 13.5)):
            p.drawEllipse(QPointF(x, y), 1.3, 1.3)
    elif name == "transition":
        p.drawRoundedRect(QRectF(3, 6, 9, 12), 1.5, 1.5)
        p.drawRoundedRect(QRectF(12, 6, 9, 12), 1.5, 1.5)
        p.setBrush(c)
        p.drawPolygon([QPointF(9.5, 9), QPointF(14.5, 12), QPointF(9.5, 15)])
    elif name == "folder-plus":
        p.drawPolyline([QPointF(3.5, 18.5), QPointF(3.5, 5.5), QPointF(9.5, 5.5), QPointF(11.5, 8),
                        QPointF(20.5, 8), QPointF(20.5, 18.5), QPointF(3.5, 18.5)])
        p.drawLine(QPointF(12, 10.5), QPointF(12, 16.5))
        p.drawLine(QPointF(9, 13.5), QPointF(15, 13.5))
    elif name == "flip":
        p.drawLine(QPointF(12, 3), QPointF(12, 21))
        p.drawPolygon([QPointF(9, 6), QPointF(9, 18), QPointF(3, 18)])
        p.drawPolygon([QPointF(15, 6), QPointF(15, 18), QPointF(21, 18)])
    elif name == "chevron-left":
        p.drawPolyline([QPointF(15, 6), QPointF(9, 12), QPointF(15, 18)])
    elif name == "chevron-right":
        p.drawPolyline([QPointF(9, 6), QPointF(15, 12), QPointF(9, 18)])
    else:
        p.drawEllipse(QPointF(12, 12), 8, 8)


def pixmap(name: str, color: str = "#e8eaee", size: int = 18, dpr: float = 2.0) -> QPixmap:
    px = int(size * dpr)
    pm = QPixmap(px, px)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.scale(px / GRID, px / GRID)
    _draw(name, p, QColor(color))
    p.end()
    pm.setDevicePixelRatio(dpr)
    return pm


@lru_cache(maxsize=256)
def icon(name: str, color: str = "#e8eaee", size: int = 18) -> QIcon:
    ic = QIcon()
    ic.addPixmap(pixmap(name, color, size), QIcon.Normal)
    ic.addPixmap(pixmap(name, "#5d6470", size), QIcon.Disabled)
    return ic


def write_png(name: str, color: str, size: int, path: Path) -> str:
    """Save an icon as PNG (used by the stylesheet for combo arrows / checkmarks)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    pixmap(name, color, size, 2.0).save(str(path))
    return path.as_posix()
