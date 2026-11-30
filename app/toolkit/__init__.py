"""Toolkit - free media tools for AV work (downloader, compressor, converter, slideshow…).

Settings, tools and history from the app's earlier names are moved across once (see migrate.py)."""
APP_NAME = "Toolkit"
APP_ID = "Toolkit"
OLD_APP_ID = "MediaDownloader"
ORG_NAME = "Toolkit"


def _info() -> dict:
    """app/version.json: {"version": "2.5.0", "updateRepo": "owner/repo", "notes": "..."}.
    Raising "version" on GitHub's main branch publishes a release that every copy updates to."""
    import json
    import sys
    from pathlib import Path
    for base in (getattr(sys, "_MEIPASS", None), Path(__file__).resolve().parent.parent):
        if not base:
            continue
        try:
            return json.loads((Path(base) / "version.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
    return {}


_INFO = _info()
__version__ = str(_INFO.get("version") or "0.0.0")
UPDATE_REPO = str(_INFO.get("updateRepo") or "")
