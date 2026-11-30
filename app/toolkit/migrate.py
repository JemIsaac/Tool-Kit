"""One-time moves from the app's earlier names to "Toolkit".

Moves the data folder's contents (helper tools, history, backgrounds, cache…) and copies the saved
settings, so nothing is lost. Safe to run on every start: it only does work the first time.
"""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

from . import APP_ID, OLD_APP_ID, ORG_NAME


def _root() -> Path:
    if sys.platform.startswith("win"):
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support"
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")


def _move_data() -> tuple[str, str]:
    old, new = _root() / OLD_APP_ID, _root() / APP_ID
    if not old.is_dir():
        return "", ""
    new.mkdir(parents=True, exist_ok=True)
    for child in list(old.iterdir()):
        if child.name == "build":              # the installer tidies its own files
            continue
        target = new / child.name
        if target.exists():
            continue
        try:
            child.rename(target)                # same drive, so this is instant
        except OSError:
            try:
                if child.is_dir():
                    shutil.copytree(child, target)
                else:
                    shutil.copy2(child, target)
            except OSError:
                pass
    # the unpacked yt-dlp is found through a file holding its full path
    ptr = new / "bin" / "yt-dlp-current.txt"
    try:
        text = ptr.read_text(encoding="utf-8")
        if str(old) in text:
            ptr.write_text(text.replace(str(old), str(new)), encoding="utf-8")
    except OSError:
        pass
    try:
        old.rmdir()                             # only if it's now empty
    except OSError:
        pass
    return str(old), str(new)


def _old_org() -> str:
    """Earlier versions kept their settings under a different organisation name in the registry
    (HKEY_CURRENT_USER\\Software\\<organisation>\\Toolkit or ...\\MediaDownloader). Find it, if there is one."""
    if not sys.platform.startswith("win"):
        return ""
    import winreg
    try:
        sw = winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Software")
    except OSError:
        return ""
    i = 0
    while True:
        try:
            org = winreg.EnumKey(sw, i)
        except OSError:
            return ""
        i += 1
        if org == ORG_NAME:
            continue
        for app in (APP_ID, OLD_APP_ID):
            try:
                with winreg.OpenKey(sw, f"{org}\\{app}") as k:
                    names = set()
                    j = 0
                    while True:
                        try:
                            names.add(winreg.EnumValue(k, j)[0])
                        except OSError:
                            break
                        j += 1
                if {"output_dir", "default_format", "window_geometry", "migrated_from_old_name"} & names:
                    return org
            except OSError:
                continue


def _move_settings(old_dir: str, new_dir: str) -> None:
    from PySide6.QtCore import QSettings
    new = QSettings(ORG_NAME, APP_ID)
    if new.value("migrated_from_earlier_versions", False, type=bool):
        return
    if not new.allKeys():
        org = _old_org()
        sources = [QSettings(org, APP_ID), QSettings(org, OLD_APP_ID)] if org else []
        sources.append(QSettings(ORG_NAME, OLD_APP_ID))
        for old in sources:
            keys = [k for k in old.allKeys() if k not in ("update_source", "found_update_folder", "skip_version")]
            if not keys:
                continue
            for k in keys:
                v = old.value(k)
                if isinstance(v, str) and old_dir and old_dir in v:
                    v = v.replace(old_dir, new_dir)  # e.g. your chosen background photo
                new.setValue(k, v)
            # keep saving where you always have, if you never changed the save folder
            if "output_dir" not in keys:
                for base in (Path.home() / "Downloads", Path.home() / "Desktop", Path.home()):
                    if (base / "Media Downloader").is_dir():
                        new.setValue("output_dir", str(base / "Media Downloader"))
                        break
            break
    new.setValue("migrated_from_earlier_versions", True)
    new.sync()


def run() -> None:
    try:
        old_dir, new_dir = _move_data()
        _move_settings(old_dir, new_dir)
    except Exception:
        pass                                    # never stop the app from starting
