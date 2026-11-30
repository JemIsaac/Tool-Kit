"""Shared file actions: copy to clipboard, drag out of the app, rename on disk."""
from __future__ import annotations

import os
import re
from pathlib import Path

from PySide6.QtCore import QByteArray, QMimeData, QPoint, Qt, QUrl
from PySide6.QtGui import QDrag, QGuiApplication, QPixmap

# Windows needs this hint so Explorer treats a paste/drop as a COPY (never a move)
_WIN_DROP_EFFECT = 'application/x-qt-windows-mime;value="Preferred DropEffect"'
_COPY = QByteArray(b"\x01\x00\x00\x00")


def existing(paths) -> list[str]:
    return [str(p) for p in paths if p and os.path.isfile(str(p))]


def file_mime(paths) -> QMimeData:
    md = QMimeData()
    files = existing(paths)
    md.setUrls([QUrl.fromLocalFile(p) for p in files])
    md.setData(_WIN_DROP_EFFECT, _COPY)
    md.setText("\n".join(files))
    return md


def copy_files(paths) -> int:
    """Put files on the clipboard so they can be pasted into Explorer, Teams, Outlook…"""
    files = existing(paths)
    if files:
        QGuiApplication.clipboard().setMimeData(file_mime(files))
    return len(files)


def copy_path(path: str) -> None:
    QGuiApplication.clipboard().setText(str(path))


def start_drag(source_widget, paths, pixmap: QPixmap | None = None) -> None:
    """Drag files out of the app. Dropping makes a copy; the original stays where it is."""
    files = existing(paths)
    if not files:
        return
    drag = QDrag(source_widget)
    drag.setMimeData(file_mime(files))
    if pixmap is not None and not pixmap.isNull():
        pm = pixmap.scaled(120, 68, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        drag.setPixmap(pm)
        drag.setHotSpot(QPoint(pm.width() // 2, pm.height() // 2))
    drag.exec(Qt.CopyAction, Qt.CopyAction)


_BAD = r'[<>:"/\\|?*\x00-\x1f]'


def clean_name(name: str) -> str:
    name = re.sub(_BAD, " ", name or "")
    return re.sub(r"\s+", " ", name).strip(" .")[:150]


def rename_file(path: str, new_name: str) -> str:
    """Rename a file in place, keeping its extension. Returns the new path. Raises on clashes."""
    p = Path(path)
    stem = clean_name(new_name)
    if stem.lower().endswith(p.suffix.lower()):
        stem = stem[: -len(p.suffix)].rstrip(" .")
    if not stem:
        raise ValueError("Please enter a name.")
    target = p.with_name(stem + p.suffix)
    if target == p:
        return str(p)
    if target.exists() and target.resolve() != p.resolve():
        raise FileExistsError(f"There's already a file called “{target.name}” in that folder.")
    os.replace(p, target)
    return str(target)


def expand_paths(paths, limit: int = 3000) -> list[str]:
    """Files as-is; folders are searched (including sub-folders) for files, in name order."""
    out: list[str] = []
    for p in paths:
        p = str(p)
        if os.path.isfile(p):
            out.append(p)
        elif os.path.isdir(p):
            for root, dirs, files in os.walk(p):
                dirs[:] = sorted(d for d in dirs if not d.startswith("."))
                for f in sorted(files, key=str.lower):
                    if not f.startswith((".", "~$")):
                        out.append(os.path.join(root, f))
                        if len(out) >= limit:
                            return out
    return out
