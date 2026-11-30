"""Persistent settings (stored in the Windows registry via QSettings)."""
from __future__ import annotations

from PySide6.QtCore import QSettings

from . import APP_ID, ORG_NAME
from .paths import default_output_dir

DEFAULTS = {
    "save_mode": "fixed",            # "fixed" or "ask"
    "output_dir": str(default_output_dir()),
    "default_format": "mp4",         # mp4 / mp3 / wav
    "normalize": False,
    "loudness_target": -16,          # LUFS
    "video_crf": 20,                 # H.264 quality (lower = better)
    "video_preset": "veryfast",
    "mp3_bitrate": "320k",
    "wav_rate": 48000,
    "concurrency": 2,
    "cookies_browser": "none",       # none / firefox / edge / chrome / brave / file
    "cookies_file": "",
    "windows_certs": True,           # use Windows certificate store (fixes web filters on school/work networks)
    "auto_start": False,             # start items as soon as they are added
    "open_folder_when_done": False,
    "filename_template": "{title}",
    "keep_cache_days": 7,
    "hw_encode": True,               # use the graphics card for H.264 when available
    "hw_encoder": "",
    "hw_sig": "",
    "auto_update": True,             # download new versions from GitHub and install them on close
    "ui_scale": "0.9",               # whole-app size: 0.8 / 0.9 / 1.0 / 1.1 / 1.25 (applies after a restart)
}


class Settings:
    def __init__(self) -> None:
        self._s = QSettings(ORG_NAME, APP_ID)

    def get(self, key: str):
        default = DEFAULTS.get(key)
        val = self._s.value(key, default)
        if isinstance(default, bool):
            if isinstance(val, str):
                return val.lower() in ("1", "true", "yes")
            return bool(val)
        if isinstance(default, int) and not isinstance(default, bool):
            try:
                return int(val)
            except (TypeError, ValueError):
                return default
        return val if val is not None else default

    def set(self, key: str, value) -> None:
        self._s.setValue(key, value)

    def raw(self) -> QSettings:
        return self._s


settings = Settings()
