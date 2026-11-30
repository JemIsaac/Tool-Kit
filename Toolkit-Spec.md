# Toolkit - spec and notes for future edits

The user guide is **How to use Toolkit.md**. This file is for changing the code.

## Folder layout
```
Toolkit\
  Install Toolkit.exe          installer: downloads the newest release from GitHub, checks it and installs it
  Install Toolkit.bat          double-click to build from the code + install on this PC (for testing changes)
  How to use Toolkit.md        user guide
  Toolkit-Spec.md              this file
  README.md, LICENSE           GitHub front page and the GPL-3.0 licence
  tools\make-release.py        makes dist\Toolkit-<version>.zip + dist\latest.json from a built installer
  .github\workflows\release.yml  builds and publishes release v<version> when the version goes up on main
  app\                         the program code
    version.json               version, updateRepo (owner/repo on GitHub) and release notes
    setup\install.ps1          everything "Install Toolkit.bat" does (see below)
    setup\InstallToolkit.cs    source of Install Toolkit.exe (the "Install Toolkit installer" Action builds and commits the .exe)
    setup\installer.iss        Inno Setup recipe for Toolkit-Setup-<version>.exe
    setup\uninstall.ps1        used only when Inno Setup isn't available
    Toolkit.spec               PyInstaller recipe (makes Toolkit.exe)
    requirements.txt           Python packages
    main.py, toolkit\, assets\  the app itself
```

## What Install Toolkit.bat does
`Install Toolkit.bat` runs `app\setup\install.ps1`, which:
1. Closes Toolkit if it's open.
2. Finds Python 3.10+ (offers to install it with winget).
3. Makes a build environment in `%LOCALAPPDATA%\Toolkit\build\venv` (outside any synced folder, so thousands of files don't sync) and installs `requirements.txt` + PyInstaller.
4. Gets the Background Remover model once (checked by SHA-256) and builds it into the app.
5. Builds `Toolkit.exe` with PyInstaller.
6. Makes `Toolkit-Setup-<version>.exe` with Inno Setup and installs it silently. Without Inno Setup it copies the files to `%LOCALAPPDATA%\Programs\Toolkit` and adds shortcuts and a Settings > Apps entry itself.

## Versions, releases and updates
- The version is `version` in `app/version.json` (e.g. `2.5.0`). Raise it to release.
- Pushing a higher version to `main` runs the **Release** GitHub Action. It builds on Windows (PyInstaller + Inno Setup, with the AI model), runs `tools/make-release.py`, and publishes release `v<version>` with `Toolkit-<version>.zip` (`Install Toolkit.exe`, the user guide and the licence, with no folder around them) and `latest.json`.
- `latest.json`: `{"version", "zip", "sha256", "notes"}`. `notes` comes from `app/version.json`.
- The app (`toolkit/updater.py`) reads `https://github.com/<updateRepo>/releases/latest/download/latest.json` at start-up and every 4 hours. A newer zip downloads in the background to `%LOCALAPPDATA%\Toolkit\cache\update`, is checked against the SHA-256, and its installer runs silently when Toolkit closes (or straight away with **Restart now**).

## Code map (inside `app`)
```
main.py                      entry point
toolkit/engine.py            downloader: yt-dlp, ffprobe, trim/convert/normalise, GPU encoder detection
toolkit/musiclinks.py        Playlist Downloader: reads Spotify (embed page), Apple Music (page JSON), Deezer (public API)
                             song lists; finds each song on YouTube Music (yt-dlp search + score())
toolkit/mediaops.py          compress, convert, slideshow, join/split, audio cleanup
toolkit/recorder.py          screen/webcam capture (gdigrab + DirectShow)
toolkit/bgremove.py          background remover: offline AI or Paint cut-out, compositing
toolkit/updater.py           updates from GitHub releases (latest.json, SHA-256 check, install on close)
toolkit/fileops.py           copy-to-clipboard, drag out, rename
toolkit/ui/hub.py            home grid, search, recent files
toolkit/ui/jobtool.py        shared "list of files -> process -> finished files" building block
toolkit/ui/tools/*.py        one file per tool
toolkit/ui/main_window.py    window shell + Media Downloader
toolkit/migrate.py           one-time move of settings and data from the app's earlier names
```

## Adding a new tool
1. Create a `JobTool` subclass in `toolkit/ui/tools/`.
2. Add a row to `TOOLS` in `hub.py`.
3. Add it to `_make_tool()` in `main_window.py`.

## Playlist Downloader notes
- `ui/tools/playlist.py` is a plain QWidget (not a JobTool): it reads the list, matches songs, then hands them to
  `MainWindow.add_songs()`, so the downloads use the normal Media Downloader queue, history and settings.
- `MainWindow.add_url()` sends Spotify / Apple Music / Deezer / Tidal / Amazon Music links and YouTube Music
  playlist/album links to the Playlist Downloader instead of the download list.
- Matching: YouTube Music "Songs" search first (official audio), then an ordinary YouTube search. `score()` weighs
  title words, artist and length, and marks down live/cover/karaoke/remix versions. GOOD (0.78) = Found,
  OKAY (0.5) = Check this one.
- If Spotify or Apple Music change their pages, `_spotify()` / `_apple()` in `musiclinks.py` are the parts to fix.
