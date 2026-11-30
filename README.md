# Toolkit

Free, simple media tools for Windows, made for AV work in schools, churches and events.

Toolkit puts the everyday jobs in one place: save a video from a link, shrink it to email it, convert iPhone photos, make a slideshow, record your screen, cut someone out of a photo and more. Everything opens from a home screen of tiles.

It's free and always will be.

## Tools

- **Media Downloader:** paste a link from YouTube, Facebook, Instagram, TikTok, Vimeo or 1000+ other sites and save it as MP4, MP3 or WAV. Choose the resolution, trim it by dragging the ends, and even out the volume.
- **Playlist Downloader:** paste a Spotify, Apple Music, YouTube Music or Deezer playlist or album and get the songs (found on YouTube Music).
- **Video Editor:** a simple timeline editor with text styles, transitions, colour looks and export presets.
- **Video Compressor:** pick "Email (under 25 MB)", "Teams/web" or your own size and it hits it.
- **Batch Converter:** HEIC to JPG, MOV to MP4, WAV to MP3, audio out of video, resize photos, remove location data.
- **Slideshow Maker:** photos, clips and music into an MP4 with crossfades, slow zoom and a title slide.
- **Join & Split:** stitch clips together or cut a long recording into parts.
- **Audio Cleanup:** reduce noise and hum, boost quiet speech, trim silence, even out loudness.
- **Screen Recorder:** screen, window, webcam or screen + webcam, with smooth zooms that follow your clicks.
- **Background Remover:** cuts people out of portrait photos with an AI that's built in and runs **completely offline**, then puts them on a backdrop, your own photo or a plain colour.
- **QR Code Maker:** links, Wi-Fi, email and contact cards, with a logo and caption.
- **History** of every file Toolkit has made, ready to drag into PowerPoint, Teams or Outlook.

## Install

1. Go to **[Releases](../../releases/latest)** and download `Toolkit-<version>.zip`.
2. Open it and double-click **`Install Toolkit`**.

Or download **[Install Toolkit.exe](../../raw/main/Install%20Toolkit.exe)** (a small installer) and run it: it fetches the newest version and installs it.

It installs just for you, so it doesn't need admin rights. After that, Toolkit updates itself: new versions download in the background and install when you close it.

Windows may say "Windows protected your PC" the first time, because the installer isn't signed yet. Choose **More info → Run anyway**.

The first time it opens, Toolkit offers to fetch its free helper tools ([yt-dlp](https://github.com/yt-dlp/yt-dlp), [FFmpeg](https://ffmpeg.org/) and [Deno](https://deno.com/)).

See [How to use Toolkit](How%20to%20use%20Toolkit.md) for the full guide.

## Requirements

- Windows 10 or 11 (64-bit)

## For developers

Toolkit is a Python 3.10+ app built with [PySide6](https://doc.qt.io/qtforpython-6/) (Qt), packaged with [PyInstaller](https://pyinstaller.org/) and [Inno Setup](https://jrsoftware.org/isinfo.php).

Run it from source:

```
cd app
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python main.py
```

Or double-click **`Install Toolkit.bat`** to build it from the code and install it on your PC, the same way the release is built. See [Toolkit-Spec.md](Toolkit-Spec.md) for the code layout.

### Making a release

Raise `version` in `app/version.json` (and put what's new in `notes`), then push to `main`. The **Release** GitHub Action builds the installer, makes `Toolkit-<version>.zip` and `latest.json` (with `tools/make-release.py`) and publishes them as release `v<version>`.

Every installed copy reads `latest.json` from the newest release, downloads the zip, checks it against the SHA-256 in `latest.json`, and installs it when Toolkit closes. The repository it checks is `updateRepo` in `app/version.json`.

## Licence

Toolkit is free software under the [GNU General Public License v3.0](LICENSE). You can use, share and change it, but anything you share that's based on it must also be free and open under the same licence.

The Background Remover uses the ISNet model from the [rembg](https://github.com/danielgatis/rembg) project, which is downloaded and checked during the build. The helper tools keep their own licences.

Only download content you own or are licensed to use. Downloading from some sites is against their terms of service.
