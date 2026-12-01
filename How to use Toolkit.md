# Toolkit

A free set of media tools for AV work in schools, churches and events. They open from a home screen of tiles:

| Tool | What it does |
|---|---|
| **Media Downloader** | Paste a link from YouTube, Facebook, Instagram, TikTok, Vimeo or 1000+ other sites, then save it as MP4, MP3 or WAV. You can choose the resolution, trim it, and normalise the volume. |
| **Playlist Downloader** | Paste a Spotify, Apple Music, YouTube Music or Deezer link (a playlist, an album or one song) and save the songs as WAV, MP3 or MP4. Spotify, Apple Music and Deezer don't allow downloads, so Toolkit reads the song list and finds each song on YouTube Music. Songs marked yellow might be a different version (live, a cover): double-click to listen, or right-click › **Use a different link**. |
| **Video Compressor** | Choose "Email (under 25 MB)", "Teams/web", "Smaller" or your own size in MB, and it works out the right quality to hit that size. |
| **Batch Converter** | Convert iPhone HEIC photos to JPG, MOV to MP4, WAV to MP3, pull the audio out of a video, and resize photos for the web. It can also remove location data from photos. |
| **Slideshow Maker** | Turn photos, video clips and music into an MP4. It has crossfades, slow zoom and pan, and an optional title slide, and photo timing can fit the music. The music can dip while clips play. The panel shows the expected length as you go. Drag tiles into any order, or use Move earlier/later. |
| **Join & Split** | Stitch clips together in any order, or cut a long recording into equal parts, every few minutes, or at exact times. |
| **Audio Cleanup** | Reduce noise and mains hum, remove rumble, boost quiet speech, trim silence, shorten long pauses and even out loudness. |
| **Screen Recorder** | Record the screen, a single window, the webcam, or the screen with the webcam in the corner, with a microphone. A floating Stop bar stays out of the recording. **Smooth zoom** (Screen only): afterwards the video eases in where you clicked, follows you as you work, and eases back out, with a soft ring on each click. **Style › Framed** puts the screen on a background with rounded corners and a shadow. Click **Redo** to change the zoom or style later without recording again (for a few days, while the original is kept). |
| **Background Remover** | Drop portrait photos in and the person is cut out automatically by an AI that is **built into Toolkit and runs completely offline**. Toolkit then puts the person on a built-in backdrop, your own photo (**+ Add your own** copies it into the Toolkit's backgrounds folder), a plain colour, a soft blur, or a see-through PNG. Change the background and finished photos update straight away. **Cut out with › Windows Paint** is the manual alternative. Photos that are already cut out (for example, PNGs from Canva) are used as they are. |
| **QR Code Maker** | Make QR codes for links, text, Wi-Fi logins, emails or contact cards. You can add a logo in the middle and a caption underneath. Drag the code into PowerPoint or Word, copy it, or save it as PNG or SVG. |

**History** is the clock icon at the top (or Ctrl+H). It lists every file the toolkit has made. You can filter by date, type and tool, then drag files out, copy them or rename them.

## Installing
1. Go to the **[latest release](https://github.com/JemIsaac/Tool-Kit/releases/latest)** and download `Toolkit-<version>.zip`.
2. Open it and double-click **Install Toolkit**. (Or run **Install Toolkit.exe** from the top of the GitHub page or this folder: it downloads the newest version and installs it.) If Windows shows "Windows protected your PC", click **More info > Run anyway**.

- It installs just for you, so it doesn't need admin rights.
- From then on, start it from the **desktop shortcut** or the **Start menu**.
- **Updates are automatic.** Toolkit checks GitHub when it opens (and every few hours). A new version downloads in the background and installs when you close Toolkit. Click **Restart and update** on the message, or in **Settings › Updates**, to install it straight away. You can turn this off in **Settings › Updates**.
- **To uninstall:** Windows Settings > Apps > Installed apps > Toolkit > Uninstall. Your settings and history are kept in case you reinstall.
- It also removes the older "AV Toolkit" and "Media Downloader" installs and shortcuts.

## Building it yourself
To try changes to the code on your own PC, double-click **`Install Toolkit.bat`** in this folder. It builds Toolkit from the `app` folder and installs it.
- The first time, it needs **Python 3.10 or newer**. If Python isn't there it offers to install it; then double-click `Install Toolkit.bat` again. The finished app doesn't need Python.
- The first time also takes a few minutes: it fetches the build tools and the Background Remover AI (about 170 MB).
- It offers to install **Inno Setup** (free) once, to make a proper installer like the one in the releases.
- If the install stops with an error, the message says why, and a log is saved to `app\setup\install-log.txt`.

**Publishing a new version** (for whoever looks after the GitHub repository): raise `version` in `app\version.json`, put what's new in `notes`, and push to `main`. GitHub builds the installer and publishes release `v<version>`, and every copy of Toolkit updates itself.

## Video Editor
The wide tile at the top of the home page. Laid out like DaVinci Resolve, kept simple.
- **Projects window:** opening the editor shows your projects (thumbnail, length, shape). Click one to carry on, or **New project** to pick its name, shape (16:9, 9:16, 1:1, 4:5, 4:3, 21:9), resolution, frame rate and what fills empty space (blur, black or a colour). Right-click a project to rename, duplicate or delete it. Projects save themselves.
- **Workspace:** Media panel (left), viewer (middle), Inspector (right), timeline (bottom). Drag any divider to resize, e.g. a bigger timeline and smaller viewer. Hide the side panels with the buttons at the top right. The layout is remembered; **Layout** has quick presets and Reset.
- **Media panel:** import footage, photos and music. Make folders (and folders inside folders) to sort footage; drag clips onto a folder to move them. Drag from here to the timeline, or double-click to add to the end. Tabs for **Text** styles, **Transitions** and **Looks**: click to apply, or drag onto the timeline.
- **Timeline:** T1 text, V1 video, A1 music (with waveform). Select tool (A) to move and trim; Blade (B) to cut where you click; S splits at the playhead; snapping (N); Up/Down jumps between cuts; ←/→ step a frame. Click a track name's icon to hide text or mute sound.
- **Inspector** changes with what you select (and applies to everything selected):
  - *Video clip:* Video (fit/fill, zoom, position, rotate, flip, transition), Colour (look + exposure, contrast, saturation, temperature, tint, highlights, shadows, vignette, sharpen; copy to all clips), Audio (volume, mute, fades), Speed.
  - *Text:* 12 styles (title, lower third, subtitle, boxed, outline, neon, typewriter, chapter, quote, speech bubble, kinetic, credits), any installed font, size, bold/italic/caps, colour, spacing, alignment and position, background box (box, rounded, pill, band, underline), outline, shadow and glow, in/out animations (fade, rise, slide, pop, typewriter, blur). Drag text around in the viewer.
  - *Music:* volume, fade in/out, dip under talking, mute, fit photos to the music, cut to the beat.
  - *Nothing selected:* the project's name and settings.
- **Subtitles:** add text over any clip, put a subtitle box on every clip (Auto), or import an .srt file.
- **Export** (or Ctrl+E) opens the Deliver page.
- **Drag clips out** of the timeline (upwards) onto the tool bar that appears: Compress, Convert, Clean up audio, Join & Split, Remove background or Slideshow. Trimmed clips arrive cut to the part you used.
- **Continue in Video Editor** from Slideshow, Join and Split opens a new project with every slide, clip and cut kept separate.
- Colour shows exactly when paused (and in the export); while playing, the viewer shows the clip without colour changes.

### Pages (tabs along the bottom, like DaVinci Resolve)
- **Media (Shift+2):** a source viewer for any clip in the Media Pool. Mark In (I) and Out (O), then *Insert at playhead* or *Append to end*. A metadata panel shows resolution, frame rate, codecs, size and dates, and lets you add a name, keywords, comments, a star rating and a colour tag.
- **Edit (Shift+4):** the timeline workspace described above, plus In/Out range (I, O, Alt+X to clear) and markers (M; right-click the ruler to delete).
- **Color (Shift+6):** Gallery of stills (grab a still, double-click it to copy that grade), viewer with *Compare* before/after split, live scopes (waveform, RGB parade, vectorscope with skin-tone line, histogram), clip thumbnails, and palettes:
  - *Primaries:* Lift, Gamma, Gain and Offset colour wheels with master sliders; Temp, Tint, Contrast, Pivot, Mid detail, Color boost, Shadows, Highlights, Saturation, Hue, Exposure.
  - *Curves:* custom Y/R/G/B curves over a histogram.
  - *LUTs & Looks:* load any .cube LUT, or pick a look.
  - *Effects:* noise reduction, blur, sharpen, film grain, vignette.
  - *Sizing:* zoom, pan, tilt, straighten, crop, fit/fill.
  - *Auto* balances blacks, whites and colour casts; *Copy/Paste* (Ctrl+C/V) and *All clips* share grades.
- **Fairlight (Shift+7):** mixer with Clip sound, Music and Master strips: 3-band EQ, compressor, voice clean-up, faders, mute and solo; master loudness target (−14/−16/−18/−23 LUFS) and limiter; *Measure loudness* reports integrated LUFS, range and peak.
- **Photo (Shift+9):** edit stills with a histogram, transform (rotate, straighten, flip), crop with ratios (1:1, 4:5, 3:2, 16:9…), looks, auto balance, Lift/Gamma/Gain and the usual adjustments, effects, and EXIF info (camera, ISO, shutter, aperture). Favourite/reject/stars, an album filter, Copy/Paste edits across photos, *Quick Export* (JPEG, PNG, TIFF, WebP, any size), *To timeline* (edits come along) and *Remove BG*.
- **Deliver (Shift+8):** render presets (YouTube, Vimeo, assembly, Teams, website, email, H.265, master MOV, WAV), full settings (codec, resolution, frame rate, quality or file size, In/Out range, sound options), and a Render Queue: add several jobs, then *Render All*.

## Interface size
Settings › General › **Interface size** makes the whole app smaller or larger (default 90%). It applies the next time the Toolkit opens.

## Working with finished files (in every tool)
- **Redo:** change the settings, then click **Redo** on a finished file to make it again. The new file replaces the old one and keeps its name. **Redo all** in the footer does every finished file, or only the selected ones. If a redo fails or you cancel it, the old file is kept.
- **Drag** a finished file out of the app into a folder, Outlook or Teams. This makes a copy wherever you drop it.
- **Right-click** a finished file, or select it and press **Ctrl+C**, to *Copy file*, then paste it anywhere. The same menu has Copy path, Open, Show in folder and Rename.
- **Double-click a name**, or press **F2**, to rename it. Before processing, this sets the output name. Afterwards, it renames the saved file, and History updates to match.

## Managing the list in a tool
- Click a card to select it. Ctrl-click or Shift-click selects several, and Ctrl+A selects all.
- Press **Delete** or use **Remove selected** to take them off the list. **Clear all** empties the list. Both have **Undo**.
- Drop a whole **folder** onto a tool and it picks up every photo, video and audio file inside.
- Dropped files always stay in the tool you're using. If some files suit another tool better, a message offers to send them there.

## Playlist Downloader
- Get the link from the app with **Share › Copy link**. Spotify and Apple Music playlists must be **public** (shared), not private. Albums and single songs work too.
- Pasting a Spotify or Apple Music link in the Media Downloader opens the Playlist Downloader for you.
- Toolkit searches YouTube Music for each song, three at a time. **✓ Found** means the title, artist and length all match. **Check this one** means something is a bit different (often a longer music-video version). **Not found** songs are skipped.
- Untick songs you don't want, choose **WAV** (for QLab, Resolve or the sound desk) or **MP3**, then click **Download**. The songs go into the Media Downloader list and are saved in a folder named after the playlist (untick **Own folder** to save them loose).
- **Normalise** is on by default so every song plays at a similar volume.
- WAV makes the files easy to edit and play back, but the sound comes from YouTube, so it isn't better quality than the original stream.
- Tidal and Amazon Music don't share their song lists, so copy the playlist to Spotify or YouTube Music first.

## Handy shortcuts
| Keys | Does |
|---|---|
| Ctrl+K | Find a tool. Type what you want in your own words, e.g. "make it smaller for email", "headshot", "echo" or "merge". Typos are fine. Press Enter to open the best match. |
| Ctrl+1…9 | Open a tool |
| Alt+Home | Back to the home grid |
| Ctrl+H | History |
| Ctrl+V | Paste a link (goes to the downloader) or files copied in Explorer (go to the current tool) |
| Ctrl+O | Add files to the current tool |
| Ctrl+Enter | Start everything in the current tool |
| F1 | Help mode: hover over anything to see what it does. Its banner has **Tips & tricks**. |

If you drop files onto the home screen, Toolkit asks what you'd like to do with them, then opens that tool with the files already added.

## Speed
- Video is converted on the graphics card (Intel Quick Sync, NVIDIA or AMD) when one is available, and on the CPU otherwise. The option is in **Settings › Quality**.
- The Compressor's "Email" preset guarantees the size limit. If the graphics card overshoots, it re-does the file with an exact two-pass encode.
- Fast split cuts without re-encoding. It's instant, but the cuts land on the nearest keyframe.

## Settings (⚙, Ctrl+,)
Pages are listed down the left, with a **search box** above them: type a word like "folder", "gpu" or "update" to see just the matching settings. Changes save as soon as you make them. Scrolling only moves the page, so you can't change a setting by accident.
- **General:** where files are saved (or ask each time), opening the folder when done, interface size.
- **Downloads:** default format, starting straight away, downloads at once, evening out the volume.
- **Video & audio quality:** video quality and speed, the graphics-card option, MP3 bitrate, WAV sample rate.
- **Logins & network:** Instagram and Facebook need you to be logged in (Firefox is the most reliable choice). Keep **Use Windows certificates** on behind a school or work web filter.
- **Tools & storage:** update yt-dlp and ffmpeg if a site stops working, repair the tools, clear cached downloads.
- **Updates:** checks GitHub when you open it. If there's a new version, click **Update now**: it downloads with a progress bar, then click **Restart and update** to install it straight away. You can also turn automatic updates off here.
- **About & help:** the version, the guide, release notes and the GitHub page.

## Troubleshooting
- **A website stopped working:** Settings › Tools & storage › Update.
- **Instagram says "unable to get local issuer certificate":** a web filter on your network is checking the connection. Make sure **Settings › Logins & network › Use Windows certificates** is on, then restart the toolkit, which adds the filter's certificate to yt-dlp. If it still fails, ask IT to exempt instagram.com from SSL inspection.
- **Screen Recorder shows no microphone:** check Windows Settings › Privacy › Microphone. To record the PC's own sound, enable "Stereo Mix" in Windows Sound settings.
- **Window recording is blank:** the window must be open and not minimised. Some apps (for example, protected video players) block capture.
- **Background Remover says "The AI isn't in this copy":** this copy was built without the model (only possible with `Install Toolkit.bat`). See *Background Remover privacy* above. Until then, use **Cut out with › Windows Paint**.
- **Background Remover: Paint has no Remove background button:** it needs Windows 11 and an up-to-date Paint. Update Paint from the Microsoft Store.
- **Toolkit keeps waiting after Paint:** save with **Ctrl+S** (not Save as) so it saves over the same file.
- **Background Remover edges look rough:** try **Edges › Soft**. Busy backgrounds and wispy hair are the hardest. A plain wall behind the person gives the best result.
- **HEIC photos won't open:** reinstall Toolkit from the latest release.

## Where things are kept
- App: `%LOCALAPPDATA%\Programs\Toolkit`
- Your own backgrounds: `%LOCALAPPDATA%\Toolkit\backgrounds` (the **Open backgrounds folder** link in the tool goes here). Built-in templates are in `assets\backgrounds`, and the number at the front of each file name sets its order.
- Tools, cache and history: `%LOCALAPPDATA%\Toolkit` 

## Background Remover privacy
- The AI (ISNet, an open-source model from the rembg project) is built into the app when it's built. Toolkit never downloads it or anything else for this tool.
- It runs on the computer's own processor with ONNX Runtime. Telemetry is switched off, and nothing connects to the internet. It works with the network unplugged.
- Photos never leave the PC. The only things kept are the finished files you save and a small cut-out outline for each photo. The outlines are kept in `%LOCALAPPDATA%\Toolkit\cache\masks` so changing the background is instant, and are deleted after a week or with **Settings › Tools & storage › Clear**.
- The build gets the model once and checks its SHA-256 fingerprint before using it. If that download is blocked, put `isnet-general-use.onnx` in a `models` folder inside `app` and run `Install Toolkit.bat` again.

## Copyright
Downloading is against YouTube's and Instagram's terms of service. Only use content you own, content under Creative Commons, or content your organisation is licensed to use (for example, a school's or church's music licence). Check with your copyright or compliance contact if you're unsure.
