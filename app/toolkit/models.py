"""A queue item: one link (or local file) to be downloaded, trimmed and converted."""
from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from urllib.parse import urlparse

from PySide6.QtCore import QObject, Signal

_ids = itertools.count(1)

STATE_LABELS = {
    "fetching": "Getting details…",
    "ready": "Ready",
    "waiting": "Waiting in queue",
    "downloading": "Downloading",
    "converting": "Converting",
    "done": "Done",
    "error": "Failed",
    "cancelled": "Cancelled",
    "preparing": "Preparing trim…",
}


def site_name(url: str, extractor: str | None = None) -> str:
    host = urlparse(url).netloc.lower()
    host = host[4:] if host.startswith("www.") else host
    known = {"youtube.com": "YouTube", "youtu.be": "YouTube", "m.youtube.com": "YouTube",
             "facebook.com": "Facebook", "fb.watch": "Facebook", "instagram.com": "Instagram",
             "vimeo.com": "Vimeo", "tiktok.com": "TikTok", "x.com": "X", "twitter.com": "X",
             "soundcloud.com": "SoundCloud"}
    for k, v in known.items():
        if host == k or host.endswith("." + k):
            return v
    if extractor and extractor.lower() not in ("generic",):
        return extractor.replace(":", " ")
    return host or "Local file"


class QueueItem(QObject):
    changed = Signal()

    def __init__(self, url: str = "", local_file: str | None = None, fmt: str = "mp4",
                 normalize: bool = False, title: str | None = None) -> None:
        super().__init__()
        self.id = next(_ids)
        self.url = url
        self.local_file = local_file
        self.title = title or (url if url else (local_file or "Untitled"))
        self.duration: float | None = None
        self.thumb_url: str | None = None
        self.thumb_bytes: bytes | None = None
        self.site = "Local file" if local_file else site_name(url)
        self.fmt = fmt
        self.quality: int | None = None          # None = source quality
        self.source_height: int | None = None
        self.quality_choices: list[int] = []
        self.trim_start: float | None = None
        self.trim_end: float | None = None
        self.normalize = normalize
        self.state = "fetching" if not local_file else "ready"
        self.progress = -1.0
        self.status = STATE_LABELS[self.state]
        self.source_path: str | None = local_file
        self.source_kind: str | None = "video" if local_file else None
        self.source_quality: int | None = None
        self.output_path: str | None = None
        self.save_dir: str | None = None
        self.save_path: str | None = None
        self.error: str | None = None
        self.job = None
        self.info_ok = bool(local_file)
        self.auto = True
        self.playlist: str | None = None

    # -- helpers
    @property
    def kind(self) -> str:
        return "video" if self.fmt == "mp4" else "audio"

    @property
    def busy(self) -> bool:
        return self.state in ("fetching", "downloading", "converting", "preparing")

    @property
    def trimmed(self) -> bool:
        return self.trim_start is not None or self.trim_end is not None

    def set_state(self, state: str, status: str | None = None, progress: float | None = None) -> None:
        self.state = state
        self.status = status or STATE_LABELS.get(state, state)
        if progress is not None:
            self.progress = progress
        self.changed.emit()

    def source_reusable(self) -> bool:
        """Can the cached source be used for the current format/quality?"""
        if self.local_file:
            return True
        if not self.source_path:
            return False
        if self.source_kind == "video":
            # a video source can serve any audio output and equal/lower quality video
            if self.kind == "audio":
                return True
            if self.quality is None:
                return self.source_quality is None
            return self.source_quality is None or self.source_quality >= self.quality
        return self.kind == "audio"
