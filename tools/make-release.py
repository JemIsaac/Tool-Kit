"""Builds the GitHub release files for Toolkit: dist/Toolkit-<version>.zip and dist/latest.json.

The zip holds "Install Toolkit.exe" (the installer), "How to use Toolkit.md" and the LICENSE, with no folder
around them. People open it and double-click Install Toolkit.

    python tools/make-release.py <path to Toolkit-Setup-<version>.exe>

latest.json holds the version, the zip's name and its SHA-256, plus the
"notes" from app/version.json. Every installed copy reads latest.json from the newest release, downloads
the zip, checks the SHA-256 and runs the installer when Toolkit closes.

The Release GitHub Action (.github/workflows/release.yml) builds the installer and runs this for you
whenever "version" in app/version.json goes up on main.
"""
from __future__ import annotations

import hashlib
import json
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    info = json.loads((ROOT / "app" / "version.json").read_text(encoding="utf-8"))
    version = info["version"]
    installer = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "build" / "releases" / f"Toolkit-Setup-{version}.exe"
    if not installer.is_file():
        print(f"Can't find the installer: {installer}")
        return 1

    dist = ROOT / "dist"
    dist.mkdir(exist_ok=True)
    zip_name = f"Toolkit-{version}.zip"
    zip_path = dist / zip_name
    zip_path.unlink(missing_ok=True)
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as z:
        # the installer is already compressed, so it's just stored
        z.write(installer, "Install Toolkit.exe", compress_type=zipfile.ZIP_STORED)
        for name in ("How to use Toolkit.md", "LICENSE"):
            if (ROOT / name).is_file():
                z.write(ROOT / name, name)

    sha = hashlib.sha256()
    with open(zip_path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            sha.update(chunk)
    manifest = {"version": version, "zip": zip_name, "sha256": sha.hexdigest(), "notes": info.get("notes", "")}
    (dist / "latest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"Made dist/{zip_name} and dist/latest.json (version {version}).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
