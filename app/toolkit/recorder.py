"""Screen / window / webcam recording with ffmpeg (Windows: gdigrab + DirectShow)."""
from __future__ import annotations

import re
import subprocess
import threading
import time
from pathlib import Path

from . import engine
from .paths import IS_WIN
from .proc import _popen_kwargs, run_capture
from .tools import tool


# friendly device name -> Windows' internal device ID ("Alternative name"). The ID is plain ASCII, so it
# works even when the friendly name has symbols ffmpeg trips over, e.g. "Microphone Array (Intel® Smart Sound)".
DEVICE_IDS: dict[str, str] = {}


def dev(name: str) -> str:
    return DEVICE_IDS.get(name, name)


def list_dshow_devices() -> tuple[list[str], list[str]]:
    """Returns (video devices, audio devices)."""
    if not IS_WIN:
        return [], []
    try:
        _, so, se = run_capture([tool("ffmpeg"), "-hide_banner", "-list_devices", "true", "-f", "dshow",
                                 "-i", "dummy"], timeout=20)
    except Exception:
        return [], []
    video, audio = [], []
    section = None
    last = None
    for line in (se or so).splitlines():
        if "Alternative name" in line:
            m = re.search(r'"([^"]+)"', line)
            if m and last:
                DEVICE_IDS[last] = m.group(1)
            continue
        if "DirectShow video devices" in line:
            section = "video"
            continue
        if "DirectShow audio devices" in line:
            section = "audio"
            continue
        m = re.search(r'"([^"]+)"\s*(\((video|audio|none)\))?', line)
        if not m:
            continue
        kind = m.group(3) or section
        name = m.group(1)
        last = name
        if kind == "video" and name not in video:
            video.append(name)
        elif kind == "audio" and name not in audio:
            audio.append(name)
    return video, audio


def list_windows(exclude_title: str = "") -> list[str]:
    """Titles of visible top-level windows (Windows only)."""
    if not IS_WIN:
        return []
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    titles: list[str] = []
    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def cb(hwnd, _):
        if not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
            return True
        n = user32.GetWindowTextLengthW(hwnd)
        if n <= 0:
            return True
        buf = ctypes.create_unicode_buffer(n + 1)
        user32.GetWindowTextW(hwnd, buf, n + 1)
        t = buf.value.strip()
        if t and t not in titles and t != exclude_title and t not in ("Program Manager", "Settings"):
            titles.append(t)
        return True
    user32.EnumWindows(WNDENUMPROC(cb), 0)
    return titles


def hide_from_capture(widget) -> None:
    """Keep our floating Stop button out of the recording (Windows 10 2004+)."""
    if not IS_WIN:
        return
    try:
        import ctypes
        ctypes.windll.user32.SetWindowDisplayAffinity(int(widget.winId()), 0x11)
    except Exception:
        pass


_dda: dict = {}


def has_ddagrab() -> bool:
    """Desktop Duplication capture: full resolution, correct on scaled (125%/150%) displays."""
    if "v" not in _dda:
        try:
            _, so, se = run_capture([tool("ffmpeg"), "-hide_banner", "-filters"], timeout=20)
            _dda["v"] = IS_WIN and " ddagrab " in (so + se)
        except Exception:
            _dda["v"] = False
    return _dda["v"]


def build_args(opts: dict, out: Path, encoder: str | None, backend: str = "dda") -> list[str]:
    """opts: source(screen|window|webcam|both), screen_idx, rect_logical=(x,y,w,h), window, camera, mic,
    fps, cursor.  backend: 'dda' (ddagrab, preferred) or 'gdi' (gdigrab fallback)."""
    src = opts["source"]
    fps = int(opts.get("fps", 30))
    crop_full = ""
    mouse = "1" if opts.get("cursor", True) else "0"
    a = [tool("ffmpeg"), "-hide_banner", "-y"]
    inputs = 0
    screen_pre = ""
    if src in ("screen", "both"):
        if backend == "dda":
            a += ["-f", "lavfi", "-i",
                  f"ddagrab=output_idx={int(opts.get('dda_idx', opts.get('screen_idx', 0)))}:framerate={fps}:draw_mouse={mouse}"]
            screen_pre = "hwdownload,format=bgra,"
        elif backend == "gdi_full":
            # capture the whole desktop and cut our screen out of it (no offsets that can be 'out of range'
            # on scaled displays)
            x, y, w, h = opts["rect_logical"]
            vx, vy, vw, vh = opts.get("virtual_logical") or (x, y, w, h)
            a += ["-thread_queue_size", "1024", "-f", "gdigrab", "-framerate", str(fps), "-draw_mouse", mouse,
                  "-i", "desktop"]
            if (vw, vh) != (w, h):
                crop_full = (f"crop=w='trunc(iw*{w / vw:.6f}/2)*2':h='trunc(ih*{h / vh:.6f}/2)*2':"
                             f"x='iw*{(x - vx) / vw:.6f}':y='ih*{(y - vy) / vh:.6f}',")
        else:
            x, y, w, h = opts["rect_logical"]
            a += ["-thread_queue_size", "1024", "-f", "gdigrab", "-framerate", str(fps), "-draw_mouse", mouse,
                  "-offset_x", str(x), "-offset_y", str(y), "-video_size", f"{w - w % 2}x{h - h % 2}",
                  "-i", "desktop"]
        inputs += 1
    elif src == "window":
        a += ["-thread_queue_size", "1024", "-f", "gdigrab", "-framerate", str(fps), "-draw_mouse", mouse,
              "-i", f"title={opts['window']}"]
        inputs += 1
    cam_idx = None
    mic_idx = None
    if src in ("webcam", "both"):
        cam = f"video={dev(opts['camera'])}"
        if src == "webcam" and opts.get("mic"):
            cam += f":audio={dev(opts['mic'])}"
            mic_idx = inputs
        a += ["-thread_queue_size", "1024", "-rtbufsize", "256M", "-f", "dshow", "-i", cam]
        cam_idx = inputs
        inputs += 1
    if opts.get("mic") and mic_idx is None:
        a += ["-thread_queue_size", "1024", "-f", "dshow", "-audio_buffer_size", "50", "-i", f"audio={dev(opts['mic'])}"]
        mic_idx = inputs
        inputs += 1

    even = "scale=trunc(iw/2)*2:trunc(ih/2)*2"
    pix = "format=nv12" if encoder in ("h264_qsv", "h264_amf") else "format=yuv420p"
    if src == "both":
        filt = (f"[0:v]{screen_pre}{crop_full}null[scr];[{cam_idx}:v]scale=-2:{int(opts.get('cam_h', 300))}[cam];"
                f"[scr][cam]overlay=W-w-28:H-h-28,{even},{pix}[v]")
        a += ["-filter_complex", filt, "-map", "[v]"]
    else:
        idx = cam_idx if src == "webcam" else 0
        a += ["-map", f"{idx}:v", "-vf", f"{(screen_pre + crop_full) if src == 'screen' else ''}{even},{pix}"]
    if mic_idx is not None:
        a += ["-map", f"{mic_idx}:a", "-c:a", "aac", "-b:a", "160k", "-ar", "48000"]
    if encoder:
        a += engine._hw_args(encoder, 18)               # high quality: there's detail to zoom into later
    else:
        a += ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "17", "-tune", "zerolatency"]
    a += ["-r", str(fps), "-f", "matroska", str(out)]
    return a


class Recording:
    """A running ffmpeg capture. stop() finishes it cleanly (like pressing q)."""

    def __init__(self, args: list[str]) -> None:
        kw = _popen_kwargs()
        self.p = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                  stderr=subprocess.PIPE, **kw)
        self.log: list[str] = []
        self.started = time.time()
        self._t = threading.Thread(target=self._drain, daemon=True)
        self._t.start()

    def _drain(self) -> None:
        assert self.p.stderr is not None
        for raw in iter(lambda: self.p.stderr.readline(), b""):
            line = raw.decode("utf-8", "replace").strip()
            if line:
                self.log.append(line)
                if len(self.log) > 60:
                    self.log.pop(0)

    def wait_started(self, limit: float = 1.6) -> bool:
        """True once ffmpeg is up and recording; False as soon as it gives up (no fixed long wait)."""
        end = time.time() + limit
        while time.time() < end:
            if not self.alive():
                return False
            if any(l.startswith(("frame=", "size=")) or "Press [q]" in l for l in self.log) \
                    and time.time() - self.started > 0.6:
                return True
            time.sleep(0.1)
        return self.alive()

    def video_size(self) -> tuple[int, int] | None:
        for l in self.log:
            if "Stream #0:0" in l and "Video" in l:
                m = re.search(r"\b(\d{3,5})x(\d{3,5})\b", l)
                if m:
                    return int(m.group(1)), int(m.group(2))
        return None

    def alive(self) -> bool:
        return self.p.poll() is None

    def error_text(self) -> str:
        """The most useful line from ffmpeg's output, in plain words where we can."""
        log = [l for l in self.log if not l.startswith(("frame=", "size="))]
        specific = [l for l in log if l.startswith("[") and any(
            k in l.lower() for k in ("error", "could not", "failed", "invalid", "cannot", "unable", "outside",
                                     "not found", "no such", "busy", "denied"))]
        line = specific[-1] if specific else next((l for l in reversed(log) if "error" in l.lower()),
                                                  log[-1] if log else "Recording stopped unexpectedly.")
        low = line.lower()
        if "could not find video device" in low or "could not find audio" in low:
            return "The camera or microphone wasn't found. Is it plugged in, or in use by another app (Teams, Zoom)?"
        if "i/o error" in low and "dshow" in low or "busy" in low:
            return "The camera or microphone is busy. Close Teams, Zoom or the Camera app and try again."
        if "can't find window" in low or "cannot find window" in low:
            return "That window couldn't be found. It may have closed or been minimised. Refresh the list."
        if "outside" in low:
            return "The screen area didn't match the display. Try another screen in the list."
        return line

    def stop(self, timeout: float = 15.0) -> int:
        if self.alive():
            try:
                assert self.p.stdin is not None
                self.p.stdin.write(b"q")
                self.p.stdin.flush()
            except Exception:
                pass
            try:
                self.p.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                self.p.kill()
                self.p.wait()
        return self.p.returncode or 0


def finish(mkv: Path, mp4: Path) -> Path:
    """Remux the crash-safe MKV into an MP4 everyone can play."""
    code, _, se = run_capture([tool("ffmpeg"), "-hide_banner", "-nostdin", "-y", "-i", str(mkv), "-c", "copy",
                               "-movflags", "+faststart", str(mp4)], timeout=600)
    if code != 0 or not mp4.exists():
        raise RuntimeError("Couldn't finish the recording: " + (se.strip().splitlines() or ["?"])[-1])
    mkv.unlink(missing_ok=True)
    return mp4
