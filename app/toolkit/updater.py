"""Updates from GitHub.

Every release on GitHub has two files: Toolkit-<version>.zip (holding "Install Toolkit.exe")
and latest.json. The app reads latest.json from the newest release:

    https://github.com/<UPDATE_REPO>/releases/latest/download/latest.json
    {"version": "2.5.0", "zip": "Toolkit-2.5.0.zip", "sha256": "…", "notes": "…"}

When it's newer, the zip downloads in the background, is checked against the SHA-256, and the installer
inside it runs quietly when Toolkit closes. UPDATE_REPO is "updateRepo" in app/version.json.
"""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import zipfile
from pathlib import Path

from . import UPDATE_REPO, __version__
from .paths import IS_WIN, data_dir
from .proc import ToolError


def _ver(v: str) -> tuple:
    out = []
    for part in str(v).strip().lstrip("v").split("."):
        digits = "".join(ch for ch in part if ch.isdigit())
        out.append(int(digits or 0))
    return tuple(out + [0] * (4 - len(out)))


def is_newer(remote: str, local: str = __version__) -> bool:
    return _ver(remote) > _ver(local)


def repo_url() -> str:
    return f"https://github.com/{UPDATE_REPO}" if UPDATE_REPO else ""


def _latest_url(name: str) -> str:
    return f"{repo_url()}/releases/latest/download/{name}"


def _update_dir() -> Path:
    d = data_dir() / "cache" / "update"
    d.mkdir(parents=True, exist_ok=True)
    return d


def read_manifest() -> dict:
    if not UPDATE_REPO:
        raise ToolError("This copy of Toolkit has no update address (updateRepo in version.json).")
    from .tools import _download
    try:
        data = _download(_latest_url("latest.json"), lambda *_: None, "Checking for updates", None)
        m = json.loads(data.decode("utf-8-sig"))
    except ToolError:
        raise
    except Exception as e:  # noqa
        if "404" in str(e):
            raise ToolError("There's no release on GitHub yet.")
        raise ToolError(f"Couldn't check GitHub for updates ({e}).")
    if not m.get("version") or not m.get("zip") or not m.get("sha256"):
        raise ToolError("latest.json in the newest release is incomplete.")
    return m


def check() -> dict | None:
    """Returns the manifest when a newer version is available, otherwise None."""
    m = read_manifest()
    return m if is_newer(m["version"]) else None


def download(m: dict, progress=lambda *_: None, token=None) -> Path:
    """Download the release zip, check it against the SHA-256 in latest.json and unpack the installer.
    Afterwards pending() returns it, and it runs when Toolkit closes."""
    from .tools import _download
    zip_name = Path(m["zip"]).name
    data = _download(_latest_url(zip_name), progress, f"Downloading Toolkit {m['version']}", token)
    if hashlib.sha256(data).hexdigest().lower() != str(m["sha256"]).lower():
        raise ToolError("The update didn't download correctly (its checksum doesn't match), so it wasn't used. "
                        "Toolkit will try again later.")
    d = _update_dir()
    for old in d.iterdir():                       # only one update waits at a time
        try:
            old.unlink()
        except OSError:
            pass
    zpath = d / zip_name
    zpath.write_bytes(data)
    with zipfile.ZipFile(zpath) as z:
        exes = [n for n in z.namelist() if n.lower().endswith(".exe")
                and any(w in Path(n).name.lower() for w in ("install", "setup"))]
        if not exes:
            raise ToolError("The update zip doesn't contain an installer.")
        installer = d / f"Toolkit-Setup-{m['version']}.exe"
        installer.write_bytes(z.read(exes[0]))
    zpath.unlink(missing_ok=True)
    (d / "pending.json").write_text(json.dumps({"version": m["version"], "installer": installer.name,
                                                "notes": m.get("notes", "")}), encoding="utf-8")
    return installer


def pending() -> dict | None:
    """The downloaded update waiting to install ({"version", "installer" (a full path), "notes"}), if any."""
    try:
        p = json.loads((data_dir() / "cache" / "update" / "pending.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    inst = data_dir() / "cache" / "update" / str(p.get("installer", ""))
    if not p.get("version") or not inst.is_file() or not is_newer(p["version"]):
        return None
    p["installer"] = str(inst)
    return p


def launch_installer(path: str | Path, relaunch: bool = False) -> None:
    """Run the installer quietly (a small progress window, no questions). With relaunch, Toolkit opens
    again when it's done."""
    args = [str(path), "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS"]
    if relaunch:
        args.append("/RELAUNCH=1")
    if IS_WIN:
        flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        subprocess.Popen(args, creationflags=flags, close_fds=True)
    else:
        subprocess.Popen(args, close_fds=True)


def can_self_update() -> bool:
    return bool(getattr(sys, "frozen", False)) and IS_WIN and bool(UPDATE_REPO)
