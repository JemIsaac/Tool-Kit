"""Where the app keeps its data, cache and helper tools."""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

from . import APP_ID

IS_WIN = sys.platform.startswith("win")
EXE = ".exe" if IS_WIN else ""


def app_dir() -> Path:
    """Folder containing the running program (exe folder when frozen)."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def resource(*parts: str) -> Path:
    base = Path(getattr(sys, "_MEIPASS", app_dir()))
    return base.joinpath(*parts)


def data_dir() -> Path:
    if IS_WIN:
        root = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    elif sys.platform == "darwin":
        root = Path.home() / "Library" / "Application Support"
    else:
        root = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    d = root / APP_ID
    d.mkdir(parents=True, exist_ok=True)
    return d


def bin_dir() -> Path:
    d = data_dir() / "bin"
    d.mkdir(parents=True, exist_ok=True)
    return d


def cache_dir() -> Path:
    d = data_dir() / "cache"
    d.mkdir(parents=True, exist_ok=True)
    return d


def default_output_dir() -> Path:
    home = Path.home()
    for cand in (home / "Downloads", home / "Desktop", home):
        if cand.exists():
            return cand / "Toolkit"
    return home / "Toolkit"


def ytdlp_dir_exe() -> Path | None:
    """The unpacked ('onedir') yt-dlp build - starts much faster than the single-file exe,
    because Windows doesn't have to unpack and virus-scan it on every run."""
    ptr = bin_dir() / "yt-dlp-current.txt"
    try:
        p = Path(ptr.read_text(encoding="utf-8").strip())
        return p if p.is_file() else None
    except OSError:
        return None


def find_tool(name: str) -> str | None:
    """Look for a helper exe: app data bin, then next to the app, then PATH."""
    if name == "yt-dlp":
        fast = ytdlp_dir_exe()
        if fast:
            return str(fast)
    fname = name + EXE
    for d in (bin_dir(), app_dir() / "bin", app_dir()):
        p = d / fname
        if p.is_file():
            return str(p)
    return shutil.which(name)


def cache_size_bytes() -> int:
    total = 0
    for root, _dirs, files in os.walk(cache_dir()):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(root, f))
            except OSError:
                pass
    return total


def clear_cache() -> None:
    d = cache_dir()
    for child in d.iterdir():
        try:
            if child.is_dir():
                shutil.rmtree(child, ignore_errors=True)
            else:
                child.unlink()
        except OSError:
            pass
