"""Processing behind the toolkit's tools: compress, convert, slideshow, join/split, audio cleanup."""
from __future__ import annotations

import json
import math
import os
import random
import re
import shutil
import time
from pathlib import Path
from typing import Callable

from . import engine
from .engine import probe
from .paths import IS_WIN, cache_dir
from .proc import CancelToken, Cancelled, ToolError, run_stream
from .settings import settings
from .tools import tool

ProgressCb = Callable[[float, str], None]

IMAGE_EXT = {".jpg", ".jpeg", ".png", ".heic", ".heif", ".webp", ".bmp", ".tif", ".tiff", ".gif"}
VIDEO_EXT = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v", ".wmv", ".mpg", ".mpeg", ".ts", ".mts",
             ".m2ts", ".3gp", ".flv"}
AUDIO_EXT = {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".opus", ".wma", ".aiff", ".aif"}


def kind_of(path: str | Path) -> str:
    ext = Path(path).suffix.lower()
    if ext in IMAGE_EXT:
        return "image"
    if ext in AUDIO_EXT:
        return "audio"
    if ext in VIDEO_EXT:
        return "video"
    return "other"


def out_path(folder: str | Path, stem: str, ext: str) -> Path:
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    return engine.unique_path(folder / f"{engine.safe_filename(stem)}.{ext.lstrip('.')}")


def work_dir(prefix: str) -> Path:
    d = cache_dir() / f"{prefix}_{int(time.time() * 1000)}_{random.randint(0, 9999)}"
    d.mkdir(parents=True, exist_ok=True)
    return d


# ----------------------------------------------------------------- encoders
def hw_encoder() -> str | None:
    if not settings.get("hw_encode") or engine._hw_state.get("broken"):
        return None
    return engine.detect_hw_encoder()


def vcodec_args(encoder: str | None, crf: int | None = None, bitrate: int | None = None) -> tuple[str, list[str]]:
    """Returns (pixel-format filter, codec args) for quality (crf) or target-bitrate mode."""
    pix = "format=nv12" if encoder in ("h264_qsv", "h264_amf") else "format=yuv420p"
    if bitrate:
        b, mx, buf = str(int(bitrate)), str(int(bitrate * 1.5)), str(int(bitrate * 2))
        if encoder == "h264_nvenc":
            return pix, ["-c:v", encoder, "-preset", "p5", "-rc", "vbr", "-b:v", b, "-maxrate", mx, "-bufsize", buf]
        if encoder == "h264_qsv":
            return pix, ["-c:v", encoder, "-preset", "medium", "-b:v", b, "-maxrate", mx, "-bufsize", buf]
        if encoder == "h264_amf":
            return pix, ["-c:v", encoder, "-quality", "balanced", "-rc", "vbr_peak", "-b:v", b, "-maxrate", mx]
        if encoder == "h264_videotoolbox":
            return pix, ["-c:v", encoder, "-b:v", b]
        return pix, ["-c:v", "libx264", "-preset", "medium", "-b:v", b, "-maxrate", mx, "-bufsize", buf]
    crf = crf if crf is not None else int(settings.get("video_crf"))
    if encoder:
        return pix, engine._hw_args(encoder, crf)
    return pix, ["-c:v", "libx264", "-preset", str(settings.get("video_preset")), "-crf", str(crf)]


def run_ffmpeg(build: Callable[[str | None], list[str]], out: Path, span: float, progress: ProgressCb,
               token: CancelToken, label: str = "Converting", lo: float = 0.0, hi: float = 1.0,
               video: bool = True) -> None:
    """Run ffmpeg with progress; try the graphics card first and fall back to the CPU if it fails.
    build(encoder) must return the full argument list *without* the output path."""
    st = {"speed": None}

    def on_line(line: str, lbl: list) -> None:
        if line.startswith("speed="):
            try:
                st["speed"] = float(line[6:].strip().rstrip("x"))
            except ValueError:
                pass
        elif line.startswith("out_time_us=") and span > 0:
            try:
                t = int(line.split("=", 1)[1]) / 1e6
            except ValueError:
                return
            f = max(0.0, min(t / span, 1.0))
            txt = f"{lbl[0]}  {int(f * 100)}%"
            sp = st["speed"]
            if sp and sp > 0.05:
                left = (span - t) / sp
                txt += f"  ·  {sp:.1f}× speed"
                if left > 3:
                    txt += f"  ·  ~{int(left)}s left"
            progress(lo + (hi - lo) * f, txt)

    enc = hw_encoder() if video else None
    attempts = [enc, None] if enc else [None]
    tail: list[str] = []
    for i, e in enumerate(attempts):
        lbl = [label + (" (graphics card)" if e else "")]
        progress(lo, lbl[0])
        args = build(e) + ["-progress", "pipe:1", "-nostats", str(out)]
        code, tail = run_stream(args, lambda l: on_line(l, lbl), token)
        if code == 0 and out.exists() and out.stat().st_size > 0:
            return
        out.unlink(missing_ok=True)
        if e:
            engine._hw_state["broken"] = True
    errs = [l for l in tail if "=" not in l.split(" ")[0]]
    raise ToolError("Processing failed: " + (errs[-1] if errs else "unknown error"))


_ff_new: dict = {}


def _ffmpeg_is_new() -> bool:
    """ffmpeg 7+ removed -filter_complex_script in favour of '-/filter_complex file'."""
    if "v" not in _ff_new:
        from .proc import run_capture
        try:
            _, so, _ = run_capture([tool("ffmpeg"), "-hide_banner", "-version"], timeout=20)
            m = re.search(r"ffmpeg version (\S+)", so)
            ver = m.group(1) if m else ""
            major = re.match(r"n?(\d+)\.", ver)
            _ff_new["v"] = (not major) or int(major.group(1)) >= 7     # 'N-…' master builds count as new
        except Exception:
            _ff_new["v"] = True
    return _ff_new["v"]


def fc_args(script: Path) -> list[str]:
    """Pass a filter graph to ffmpeg in a way every ffmpeg version understands."""
    text = script.read_text(encoding="utf-8")
    if len(text) < 24000:          # fits comfortably on a Windows command line
        return ["-filter_complex", text]
    return ["-/filter_complex", str(script)] if _ffmpeg_is_new() else ["-filter_complex_script", str(script)]


def _ff() -> list[str]:
    return [tool("ffmpeg"), "-hide_banner", "-nostdin", "-y"]


def _finish(tmp: Path, dst: Path) -> Path:
    final = engine.unique_path(dst)
    shutil.move(str(tmp), str(final))
    return final


def _tmp_for(dst: Path) -> Path:
    dst.parent.mkdir(parents=True, exist_ok=True)
    return dst.with_name(dst.stem + ".partial" + dst.suffix)


# ================================================================= compress
COMPRESS_PRESETS = {
    "email": {"label": "Email (under 25 MB)", "size": 24.0},
    "teams": {"label": "Teams / web (good quality, 720p)", "crf": 25, "height": 720},
    "smaller": {"label": "Smaller (about half the size)", "crf": 28},
    "custom": {"label": "Custom size…", "size": None},
}


def _height_for_bitrate(bps: float, src_h: int) -> int:
    for h, need in ((1080, 2_600_000), (720, 1_200_000), (540, 700_000), (480, 450_000)):
        if bps >= need and src_h >= h:
            return h
    return min(src_h, 360)


def compress(src: Path, dst_folder: str, preset: str, size_mb: float | None, max_h: int | None,
             progress: ProgressCb, token: CancelToken, name: str | None = None) -> Path:
    info = probe(src)
    dur = info["duration"] or 0
    if dur <= 0:
        raise ToolError("Couldn't read the length of this file.")
    stem = (name or Path(src).stem) + " (compressed)"
    cfg = COMPRESS_PRESETS.get(preset, COMPRESS_PRESETS["smaller"])
    target_mb = size_mb if preset == "custom" else cfg.get("size")

    if not info["has_video"]:   # audio only -> MP3 at a bitrate that fits
        kbps = 128
        if target_mb:
            kbps = int(max(32, min(192, target_mb * 8 * 1024 * 0.95 / dur)))
        dst = out_path(dst_folder, stem, "mp3")
        tmp = _tmp_for(dst)
        run_ffmpeg(lambda e: [*_ff(), "-i", str(src), "-vn", "-c:a", "libmp3lame", "-b:a", f"{kbps}k",
                              "-f", "mp3"], tmp, dur, progress, token, "Compressing", video=False)
        return _finish(tmp, dst)

    src_h = info["height"] or 1080
    dst = out_path(dst_folder, stem, "mp4")
    tmp = _tmp_for(dst)

    src_bps = os.path.getsize(src) * 8 / dur
    if target_mb:
        total_bps = target_mb * 1024 * 1024 * 8 * 0.94 / dur
        # never aim higher than the original: a "compressed" file should always come out smaller
        total_bps = min(total_bps, src_bps * 0.7)
        a_bps = 128_000 if total_bps > 1_200_000 else (96_000 if total_bps > 500_000 else 64_000)
        v_bps = total_bps - a_bps
        if v_bps < 120_000 and src_bps * 0.7 <= target_mb * 1024 * 1024 * 8 * 0.94 / dur:
            raise ToolError(f"This video is already small ({os.path.getsize(src) / 1048576:.1f} MB), so it can't "
                            f"get any smaller without looking bad. It already fits under {target_mb:g} MB.")
        if v_bps < 120_000:
            raise ToolError(f"This video is too long to fit in {target_mb:g} MB with watchable quality. "
                            "Try a bigger size, or use Join & Split to cut it into parts.")
        h = min(_height_for_bitrate(v_bps, src_h), max_h or 10000, src_h)

        def build(enc, pass_no=0):
            pix, vargs = vcodec_args(enc, bitrate=v_bps * (0.95 if enc else 1.0))
            vf = (f"scale=-2:{h}," if h < src_h else "") + pix
            a = [*_ff(), "-i", str(src), "-map", "0:v:0", "-map", "0:a:0?", "-vf", vf, *vargs]
            if pass_no:
                a += ["-pass", str(pass_no), "-passlogfile", str(tmp.with_suffix(""))]
            if pass_no == 1:
                return a + ["-an", "-f", "mp4"]
            return a + ["-c:a", "aac", "-b:a", str(a_bps), "-ac", "2", "-movflags", "+faststart", "-f", "mp4"]

        limit = target_mb * 1024 * 1024
        enc = hw_encoder()
        if enc:
            try:
                run_ffmpeg(lambda e: build(e), tmp, dur, progress, token, "Compressing")
                if tmp.stat().st_size <= limit:
                    return _finish(tmp, dst)
                tmp.unlink(missing_ok=True)   # graphics card overshot - do an exact two-pass
            except ToolError:
                tmp.unlink(missing_ok=True)
        # accurate two-pass x264
        settings_backup = engine._hw_state.get("broken")
        engine._hw_state["broken"] = True     # force CPU for two-pass
        try:
            pass1 = tmp.with_name(tmp.stem + ".pass1.mp4")
            run_ffmpeg(lambda e: build(None, 1), pass1, dur, progress, token, "Analysing", 0.0, 0.45)
            pass1.unlink(missing_ok=True)
            run_ffmpeg(lambda e: build(None, 2), tmp, dur, progress, token, "Compressing", 0.45, 1.0)
        finally:
            engine._hw_state["broken"] = settings_backup
            for f in tmp.parent.glob(tmp.with_suffix("").name + "*.log*"):
                f.unlink(missing_ok=True)
        return _finish(tmp, dst)

    crf = cfg.get("crf", 26)
    h = min(cfg.get("height") or src_h, max_h or 10000, src_h, 1080)

    def build_q(enc):
        pix, vargs = vcodec_args(enc, crf=crf)
        vf = (f"scale=-2:{h}," if h < src_h else "") + pix
        return [*_ff(), "-i", str(src), "-map", "0:v:0", "-map", "0:a:0?", "-vf", vf, *vargs,
                "-c:a", "aac", "-b:a", "128k", "-ac", "2", "-movflags", "+faststart", "-f", "mp4"]

    run_ffmpeg(build_q, tmp, dur, progress, token, "Compressing")
    if tmp.stat().st_size >= os.path.getsize(src) * 0.95:
        # the original was already very efficient: try once more, harder
        crf += 6
        tmp.unlink(missing_ok=True)
        run_ffmpeg(build_q, tmp, dur, progress, token, "Compressing more")
    return _finish(tmp, dst)


# ================================================================= convert
IMAGE_TARGETS = {"jpg": "JPG", "png": "PNG", "webp": "WEBP"}
MEDIA_TARGETS = {"mp4": "MP4 video", "mp3": "MP3 audio", "wav": "WAV audio", "m4a": "M4A audio"}

_heif_ready = None


def open_thumb(path: str | Path, size: tuple[int, int]):
    """A small RGB copy of a photo, fast: JPEGs are decoded straight at a reduced size.
    Returns (thumbnail, (original width, original height))."""
    from PIL import Image, ImageOps
    if Path(path).suffix.lower() in (".heic", ".heif"):
        im = _open_image(path)
        full = im.size
    else:
        im = Image.open(str(path))
        full = im.size
        try:
            im.draft("RGB", (size[0] * 2, size[1] * 2))
        except Exception:
            pass
        im = ImageOps.exif_transpose(im)
        if im.size != full and (im.width > im.height) != (full[0] > full[1]):
            full = (full[1], full[0])                   # rotated by its EXIF tag
    im = im.convert("RGB")
    im.thumbnail(size)
    return im, full


def _open_image(path: str | Path):
    global _heif_ready
    from PIL import Image, ImageOps
    if _heif_ready is None:
        try:
            import pillow_heif
            pillow_heif.register_heif_opener()
            _heif_ready = True
        except Exception:
            _heif_ready = False
    if Path(path).suffix.lower() in (".heic", ".heif") and not _heif_ready:
        raise ToolError("HEIC support isn't installed. Run 'Install Toolkit' again to add it.")
    im = Image.open(str(path))
    im = ImageOps.exif_transpose(im)
    return im


def convert_image(src: Path, dst_folder: str, fmt: str, max_edge: int | None, quality: int,
                  strip: bool, name: str | None = None) -> Path:
    from PIL import Image
    im = _open_image(src)
    if max_edge and max(im.size) > max_edge:
        im.thumbnail((max_edge, max_edge), Image.LANCZOS)
    dst = out_path(dst_folder, name or Path(src).stem, fmt)
    exif = None
    if not strip:
        try:
            exif = im.getexif()
            exif.pop(0x0112, None)   # orientation already applied
        except Exception:
            exif = None
    kw: dict = {}
    if fmt == "jpg":
        if im.mode in ("RGBA", "LA", "P"):
            bg = Image.new("RGB", im.size, (255, 255, 255))
            im = im.convert("RGBA")
            bg.paste(im, mask=im.split()[-1])
            im = bg
        elif im.mode != "RGB":
            im = im.convert("RGB")
        kw = {"quality": quality, "optimize": True, "progressive": True}
        fmt_name = "JPEG"
    elif fmt == "png":
        kw = {"optimize": True}
        fmt_name = "PNG"
    else:
        kw = {"quality": quality, "method": 5}
        fmt_name = "WEBP"
    if exif is not None and fmt in ("jpg", "webp"):
        kw["exif"] = exif.tobytes()
    tmp = _tmp_for(dst)
    im.save(str(tmp), fmt_name, **kw)
    return _finish(tmp, dst)


def convert_media(src: Path, dst_folder: str, fmt: str, max_h: int | None, progress: ProgressCb,
                  token: CancelToken, name: str | None = None) -> Path:
    info = probe(src)
    dur = info["duration"] or 0
    if fmt == "mp4" and not info["has_video"]:
        raise ToolError("This is an audio file, so it can't become an MP4 video. Pick MP3, WAV or M4A.")
    if fmt != "mp4" and not info["has_audio"]:
        raise ToolError("This video has no sound to convert.")
    dst = out_path(dst_folder, name or Path(src).stem, fmt)
    tmp = _tmp_for(dst)
    if fmt == "mp4":
        src_h = info["height"] or 0
        scale = bool(max_h and src_h > max_h + 8)
        copy_v = info["vcodec"] == "h264" and not scale

        def build(enc):
            a = [*_ff(), "-i", str(src), "-map", "0:v:0", "-map", "0:a:0?", "-sn", "-map_metadata", "0"]
            if copy_v:
                a += ["-c:v", "copy"]
            else:
                pix, v = vcodec_args(enc)
                a += ["-vf", (f"scale=-2:{max_h}," if scale else "") + pix, *v]
            a += (["-c:a", "copy"] if info["acodec"] == "aac" else ["-c:a", "aac", "-b:a", "192k"])
            return a + ["-movflags", "+faststart", "-f", "mp4"]
        run_ffmpeg(build, tmp, dur, progress, token, "Copying" if copy_v else "Converting", video=not copy_v)
    else:
        codec = {"mp3": ["-c:a", "libmp3lame", "-b:a", str(settings.get("mp3_bitrate")), "-f", "mp3"],
                 "wav": ["-c:a", "pcm_s16le", "-ar", str(settings.get("wav_rate")), "-f", "wav"],
                 "m4a": ["-c:a", "aac", "-b:a", "192k", "-f", "ipod"]}[fmt]
        run_ffmpeg(lambda e: [*_ff(), "-i", str(src), "-vn", "-sn", "-map", "0:a:0", *codec],
                   tmp, dur, progress, token, "Converting", video=False)
    return _finish(tmp, dst)


# ================================================================= slideshow
SIZES = {"1080p": (1920, 1080), "720p": (1280, 720), "4k": (3840, 2160)}


def _prepare_photo(src: str, out: Path, W: int, H: int, fill: str, headroom: float) -> None:
    """Fit a photo onto a W×H canvas (blurred backdrop or crop) at extra size for pan/zoom."""
    from PIL import Image, ImageFilter
    im = _open_image(src).convert("RGB")
    cw, ch = int(W * headroom), int(H * headroom)
    if fill == "crop":
        scale = max(cw / im.width, ch / im.height)
        im2 = im.resize((max(cw, int(im.width * scale)), max(ch, int(im.height * scale))), Image.LANCZOS)
        left = (im2.width - cw) // 2
        top = (im2.height - ch) // 2
        canvas = im2.crop((left, top, left + cw, top + ch))
    else:
        bgscale = max(cw / im.width, ch / im.height)
        bg = im.resize((max(1, int(im.width * bgscale / 8)), max(1, int(im.height * bgscale / 8))))
        bg = bg.filter(ImageFilter.GaussianBlur(6)).resize((int(im.width * bgscale) + 2, int(im.height * bgscale) + 2))
        left = (bg.width - cw) // 2
        top = (bg.height - ch) // 2
        canvas = bg.crop((left, top, left + cw, top + ch))
        canvas = Image.blend(canvas, Image.new("RGB", canvas.size, (0, 0, 0)), 0.35)
        scale = min(cw / im.width, ch / im.height)
        fg = im.resize((max(1, int(im.width * scale)), max(1, int(im.height * scale))), Image.LANCZOS)
        canvas.paste(fg, ((cw - fg.width) // 2, (ch - fg.height) // 2))
    canvas.save(str(out), "JPEG", quality=92)


def _title_card(text: str, out: Path, W: int, H: int, headroom: float) -> None:
    from PIL import Image, ImageDraw, ImageFont
    cw, ch = int(W * headroom), int(H * headroom)
    im = Image.new("RGB", (cw, ch), (12, 14, 18))
    d = ImageDraw.Draw(im)
    size = int(ch * 0.075)
    font = None
    for f in ("segoeuisb.ttf", "segoeuib.ttf", "arialbd.ttf", "DejaVuSans-Bold.ttf"):
        try:
            font = ImageFont.truetype(f, size)
            break
        except OSError:
            continue
    font = font or ImageFont.load_default()
    lines = text.split("\n")
    boxes = [d.textbbox((0, 0), ln, font=font) for ln in lines]
    total = sum(b[3] - b[1] for b in boxes) + (len(lines) - 1) * size * 0.35
    y = (ch - total) / 2
    for ln, b in zip(lines, boxes):
        w = b[2] - b[0]
        d.text(((cw - w) / 2 - b[0], y - b[1]), ln, font=font, fill=(240, 242, 246))
        y += (b[3] - b[1]) + size * 0.35
    im.save(str(out), "JPEG", quality=95)


def _segment_filter(i: int, frames: int, W: int, H: int, fps: int, motion: bool, headroom: float) -> str:
    if not motion:
        return f"[{i}:v]scale={W}:{H},fps={fps},format=yuv420p,setsar=1[v{i}]"
    z = headroom - 1.0
    rate = z / max(frames, 1)
    styles = [
        f"z='1+{rate:.6f}*on':x='(iw-iw/zoom)/2':y='(ih-ih/zoom)/2'",                          # zoom in
        f"z='{headroom:.4f}-{rate:.6f}*on':x='(iw-iw/zoom)/2':y='(ih-ih/zoom)/2'",             # zoom out
        f"z='{1 + z * 0.6:.4f}':x='(iw-iw/zoom)*on/{frames}':y='(ih-ih/zoom)/2'",              # pan right
        f"z='{1 + z * 0.6:.4f}':x='(iw-iw/zoom)*(1-on/{frames})':y='(ih-ih/zoom)/2'",          # pan left
    ]
    sty = styles[i % len(styles)]
    # upscale first so the slow zoom doesn't wobble
    return (f"[{i}:v]scale={W * 2}:{H * 2},zoompan={sty}:d={frames}:s={W}x{H}:fps={fps},"
            f"format=yuv420p,setsar=1[v{i}]")


def _xfade_chain(n: int, seg: list[float], xf: float, transition: str, labels: list[str]) -> tuple[str, str]:
    """Join labelled clips with crossfades; returns (filter text, final label)."""
    if n == 1:
        return "", labels[0]
    parts, cur, t = [], labels[0], seg[0]
    for k in range(1, n):
        off = max(0.0, t - xf)
        lab = f"x{k}"
        parts.append(f"[{cur}][{labels[k]}]xfade=transition={transition}:duration={xf:.3f}:offset={off:.3f}[{lab}]")
        cur = lab
        t = off + seg[k]
    return ";".join(parts), cur


def slideshow_length(n: int, per: float, xf: float) -> float:
    """Old simple formula (n equal clips of `per` seconds overlapping by xf). Kept for callers."""
    return n * per - max(0, n - 1) * xf if n else 0.0


def plan_timing(items: list[dict], music_len: float, hold: float, xf: float, fit: bool) -> tuple[float, float]:
    """items: [{'kind': 'photo'|'title'|'video', 'dur': seconds for videos}].
    `hold` = seconds each photo is fully on screen; transitions are extra.
    Returns (hold, total length)."""
    n = len(items)
    if not n:
        return hold, 0.0
    vids = sum(max(float(i.get("dur") or 0), xf + 0.5) for i in items if i["kind"] == "video")
    n_ph = sum(1 for i in items if i["kind"] != "video")
    if fit and music_len > 0 and n_ph:
        hold = (music_len - vids + (n - 1) * xf) / n_ph - xf
    hold = max(0.5, min(hold, 30.0))
    return hold, segment_total(items, hold, xf)


def _seg_durations(items: list[dict], hold: float, xf: float) -> list[float]:
    return [max(float(i.get("dur") or 0), xf + 0.5) if i["kind"] == "video" else hold + xf for i in items]


def segment_total(items: list[dict], hold: float, xf: float) -> float:
    segs = _seg_durations(items, hold, xf)
    return sum(segs) - max(0, len(segs) - 1) * xf if segs else 0.0


def plan_slideshow(n_photos: int, music_len: float, per: float, fit_music: bool, xf: float) -> float:
    """Compatibility helper: seconds each photo is fully shown."""
    hold, _ = plan_timing([{"kind": "photo"}] * n_photos, music_len, per, xf, fit_music)
    return hold


def _video_fit(j: int, W: int, H: int, fill: str) -> str:
    """Fit a video into W×H: blurred copy behind (like photos), or crop to fill."""
    if fill == "crop":
        return f"[{j}:v]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H}"
    return (f"[{j}:v]split=2[va{j}][vb{j}];"
            f"[va{j}]scale={W // 8}:{H // 8}:force_original_aspect_ratio=increase,crop={W // 8}:{H // 8},"
            f"boxblur=4:2,scale={W}:{H},eq=brightness=-0.12[bg{j}];"
            f"[vb{j}]scale={W}:{H}:force_original_aspect_ratio=decrease[fg{j}];"
            f"[bg{j}][fg{j}]overlay=(W-w)/2:(H-h)/2")


def _duck_expr(intervals: list[tuple[float, float]], level: float, ramp: float = 0.6) -> str:
    """Volume expression that smoothly lowers the music to `level` during each interval."""
    def inside(a, b):
        return f"clip(min((t-{a - ramp:.3f})/{ramp},({b + ramp:.3f}-t)/{ramp}),0,1)"
    d = inside(*intervals[0])
    for a, b in intervals[1:]:
        d = f"max({d},{inside(a, b)})"
    return f"1-{1 - level:.3f}*{d}"


def slideshow(items: list, music: list[str], dst_folder: str, name: str, opts: dict,
              progress: ProgressCb, token: CancelToken) -> Path:
    """items: list of paths (photos or videos) or dicts {'path', 'kind'}.
    opts: size, motion, fit_music, per (photo hold seconds), xfade (transition seconds), transition,
    fill, title, video_audio (keep sound from videos), duck (lower music during videos), duck_level."""
    W, H = SIZES.get(opts.get("size", "1080p"), SIZES["1080p"])
    fps = 30
    motion = bool(opts.get("motion", True))
    headroom = 1.18 if motion else 1.0
    transition = opts.get("transition", "fade")
    xf = float(opts.get("xfade", 1.0))
    if transition == "none":
        transition, xf = "fade", 0.04
    fill = opts.get("fill", "fit")
    title = (opts.get("title") or "").strip()
    raw = [i if isinstance(i, dict) else {"path": i, "kind": kind_of(i)} for i in items]
    raw = [i for i in raw if i["kind"] in ("image", "video")]
    if not raw:
        raise ToolError("Add some photos or videos first.")

    work = work_dir("slideshow")
    try:
        # 1) prepare stills (and an optional title card); measure videos
        seq: list[dict] = []
        if title:
            seq.append({"kind": "title", "text": title})
        for it in raw:
            seq.append({"kind": "photo" if it["kind"] == "image" else "video", "path": it["path"]})
        for i, it in enumerate(seq):
            if token.cancelled:
                raise Cancelled()
            if it["kind"] == "title":
                out = work / f"{i:04d}.jpg"
                _title_card(it["text"], out, W, H, headroom)
                it["src"] = str(out)
            elif it["kind"] == "photo":
                out = work / f"{i:04d}.jpg"
                try:
                    _prepare_photo(it["path"], out, W, H, fill, headroom)
                except ToolError:
                    raise
                except Exception as e:  # noqa
                    raise ToolError(f"Couldn't read {Path(it['path']).name}: {e}")
                it["src"] = str(out)
            else:
                info = probe(it["path"])
                it["src"] = it["path"]
                it["dur"] = float(info["duration"] or 0)
                it["has_audio"] = info["has_audio"]
                if not info["has_video"]:
                    raise ToolError(f"{Path(it['path']).name} has no picture.")
            progress(0.12 * (i + 1) / len(seq), f"Preparing  {i + 1}/{len(seq)}")

        # 2) timing
        music_len = 0.0
        for m in music:
            try:
                music_len += probe(m)["duration"] or 0
            except Exception:
                pass
        hold, total = plan_timing(seq, music_len, float(opts.get("per", 4.0)),
                                  xf, bool(opts.get("fit_music", True)) and bool(music))
        segs = _seg_durations(seq, hold, xf)
        frames = [max(2, int(round(d * fps))) for d in segs]
        segs = [f / fps for f in frames]
        total = sum(segs) - (len(segs) - 1) * xf
        starts, t = [], 0.0
        for d in segs:
            starts.append(t)
            t += d - xf

        # 3) pictures, in chunks of up to 20 items (keeps memory low)
        CH = 20
        idxs = list(range(len(seq)))
        chunks = [idxs[i:i + CH] for i in range(0, len(idxs), CH)]
        single = len(chunks) == 1

        def chunk_filter(ix: list[int]) -> tuple[list[str], str, str]:
            inputs, filt = [], []
            for j, k in enumerate(ix):
                it = seq[k]
                if it["kind"] == "video":
                    inputs += ["-i", it["src"]]
                    filt.append(_video_fit(j, W, H, fill) +
                                f",fps={fps},format=yuv420p,setsar=1,trim=0:{segs[k]:.3f},setpts=PTS-STARTPTS,"
                                f"tpad=stop_mode=clone:stop_duration={xf + 0.5:.2f},trim=0:{segs[k]:.3f}[s{j}]")
                elif motion:
                    inputs += ["-i", it["src"]]
                    filt.append(_segment_filter(k, frames[k], W, H, fps, True, headroom)
                                .replace(f"[{k}:v]", f"[{j}:v]").replace(f"[v{k}]", f"[s{j}]"))
                else:
                    inputs += ["-loop", "1", "-framerate", str(fps), "-t", f"{segs[k]:.3f}", "-i", it["src"]]
                    filt.append(f"[{j}:v]scale={W}:{H},fps={fps},format=yuv420p,setsar=1[s{j}]")
            labels = [f"s{j}" for j in range(len(ix))]
            chain, last = _xfade_chain(len(ix), [segs[k] for k in ix], xf, transition, labels)
            if chain:
                filt.append(chain)
            return inputs, ";".join(filt), last

        span_chunks = 0.75 if not single else 0.85
        chunk_files, chunk_lens = [], []
        if not single:
            for ci, ix in enumerate(chunks):
                if token.cancelled:
                    raise Cancelled()
                inputs, filt, last = chunk_filter(ix)
                clen = sum(segs[k] for k in ix) - (len(ix) - 1) * xf
                script = work / f"chunk{ci}.txt"
                script.write_text(filt, encoding="utf-8")
                cf = work / f"chunk{ci}.mp4"
                lo = 0.12 + span_chunks * ci / len(chunks)
                hi = 0.12 + span_chunks * (ci + 1) / len(chunks)

                def build_chunk(e, inputs=inputs, script=script, last=last):
                    return [*_ff(), *inputs, *fc_args(script), "-map", f"[{last}]",
                            "-c:v", "libx264", "-preset", "veryfast", "-crf", "15", "-an", "-f", "mp4"]
                run_ffmpeg(build_chunk, cf, clen, progress, token, f"Rendering part {ci + 1} of {len(chunks)}",
                           lo, hi, video=False)
                chunk_files.append(str(cf))
                chunk_lens.append(clen)

        # 4) final pass: pictures (+ crossfades between chunks) and the sound
        dst = out_path(dst_folder, name or "Slideshow", "mp4")
        tmp = _tmp_for(dst)
        if single:
            inputs, filt, last = chunk_filter(chunks[0])
        else:
            inputs = []
            for cf in chunk_files:
                inputs += ["-i", cf]
            parts = [f"[{j}:v]fps={fps},format=yuv420p,setsar=1[c{j}]" for j in range(len(chunk_files))]
            chain, last = _xfade_chain(len(chunk_files), chunk_lens, xf, transition,
                                       [f"c{j}" for j in range(len(chunk_files))])
            filt = ";".join(parts + ([chain] if chain else []))
        n_in = sum(1 for a in inputs if a == "-i")

        ain: list[str] = []
        afilt: list[str] = []
        mix: list[str] = []
        k_in = n_in
        vids = [(starts[k], segs[k], seq[k]) for k in range(len(seq))
                if seq[k]["kind"] == "video" and seq[k].get("has_audio")]
        keep_vsound = bool(opts.get("video_audio", True)) and vids
        if music:
            for m in music:
                ain += ["-i", m]
            ms = "".join(f"[{k_in + q}:a]" for q in range(len(music)))
            k_in += len(music)
            fade = min(3.0, total / 4)
            chainm = (f"{ms}concat=n={len(music)}:v=0:a=1,aresample=48000,aformat=channel_layouts=stereo,"
                      f"aloop=loop=-1:size=2147483647,atrim=0:{total:.3f},asetpts=PTS-STARTPTS,"
                      f"afade=t=in:st=0:d=0.5,afade=t=out:st={max(0, total - fade):.3f}:d={fade:.3f}")
            if keep_vsound and opts.get("duck", True):
                level = float(opts.get("duck_level", 0.2))
                expr = _duck_expr([(s, s + d) for s, d, _ in vids], level)
                chainm += f",volume='{expr}':eval=frame"
            afilt.append(chainm + "[mus]")
            mix.append("[mus]")
        elif keep_vsound:
            afilt.append(f"anullsrc=r=48000:cl=stereo,atrim=0:{total:.3f}[mus]")
            mix.append("[mus]")
        if keep_vsound:
            for q, (s, d, it) in enumerate(vids):
                ain += ["-i", it["src"]]
                ms_delay = int(round(s * 1000))
                afilt.append(f"[{k_in}:a]atrim=0:{d:.3f},asetpts=PTS-STARTPTS,aresample=48000,"
                             f"aformat=channel_layouts=stereo,afade=t=in:st=0:d={min(0.4, xf):.2f},"
                             f"afade=t=out:st={max(0, d - 0.6):.3f}:d=0.6,adelay={ms_delay}|{ms_delay}[vs{q}]")
                mix.append(f"[vs{q}]")
                k_in += 1
        amap: list[str] = []
        if mix:
            if len(mix) == 1:
                afilt.append(f"{mix[0]}anull[aout]")
            else:
                afilt.append(f"{''.join(mix)}amix=inputs={len(mix)}:duration=first:normalize=0,"
                             f"alimiter=limit=0.95[aout]")
            amap = ["-map", "[aout]", "-c:a", "aac", "-b:a", "192k"]
        script = work / "final.txt"

        def build_final(e):
            pix, v = vcodec_args(e, crf=19)
            full = filt + f";[{last}]{pix}[vout]" + ("".join(";" + a for a in afilt))
            script.write_text(full, encoding="utf-8")
            return [*_ff(), *inputs, *ain, *fc_args(script), "-map", "[vout]", *amap,
                    *v, "-r", str(fps), "-t", f"{total:.3f}", "-movflags", "+faststart", "-f", "mp4"]
        run_ffmpeg(build_final, tmp, total, progress, token,
                   "Rendering slideshow" if single else "Finishing", 0.12 + (0 if single else span_chunks), 1.0)
        return _finish(tmp, dst)
    finally:
        shutil.rmtree(work, ignore_errors=True)



# ================================================================= join / split
def join(files: list[str], dst_folder: str, name: str, height: int, progress: ProgressCb,
         token: CancelToken) -> Path:
    if len(files) < 2:
        raise ToolError("Add at least two clips to join.")
    infos = [probe(f) for f in files]
    total = sum(i["duration"] or 0 for i in infos)
    all_audio = all(not i["has_video"] for i in infos)
    work = work_dir("join")
    try:
        script = work / "join.txt"
        if all_audio:
            ext = "wav" if all(Path(f).suffix.lower() == ".wav" for f in files) else "mp3"
            dst = out_path(dst_folder, name or "Joined", ext)
            tmp = _tmp_for(dst)
            ins = []
            for f in files:
                ins += ["-i", f]
            filt = "".join(f"[{k}:a]aresample=48000,aformat=channel_layouts=stereo[a{k}];" for k in range(len(files)))
            filt += "".join(f"[a{k}]" for k in range(len(files))) + f"concat=n={len(files)}:v=0:a=1[aout]"
            script.write_text(filt, encoding="utf-8")
            codec = (["-c:a", "pcm_s16le", "-f", "wav"] if ext == "wav"
                     else ["-c:a", "libmp3lame", "-b:a", str(settings.get("mp3_bitrate")), "-f", "mp3"])
            run_ffmpeg(lambda e: [*_ff(), *ins, *fc_args(script), "-map", "[aout]", *codec],
                       tmp, total, progress, token, "Joining", video=False)
            return _finish(tmp, dst)

        H = height
        W = int(round(H * 16 / 9 / 2) * 2)
        ins, filt, extra = [], [], 0
        n = len(files)
        for k, (f, i) in enumerate(zip(files, infos)):
            if i["has_video"]:
                ins += ["-i", f]
            else:  # audio clip in a video join -> black picture
                ins += ["-f", "lavfi", "-t", f"{i['duration'] or 1:.3f}", "-i", f"color=black:s={W}x{H}:r=30", "-i", f]
        # map indexes
        idx = 0
        vlabels = []
        for k, (f, i) in enumerate(zip(files, infos)):
            if i["has_video"]:
                v_in, a_in = idx, idx
                idx += 1
            else:
                v_in, a_in = idx, idx + 1
                idx += 2
            filt.append(f"[{v_in}:v]scale={W}:{H}:force_original_aspect_ratio=decrease,"
                        f"pad={W}:{H}:(ow-iw)/2:(oh-ih)/2,fps=30,setsar=1,format=yuv420p[v{k}]")
            if i["has_audio"]:
                filt.append(f"[{a_in}:a]aresample=48000,aformat=channel_layouts=stereo[a{k}]")
            else:
                filt.append(f"anullsrc=r=48000:cl=stereo,atrim=0:{i['duration'] or 1:.3f}[a{k}]")
            vlabels.append(f"[v{k}][a{k}]")
        filt.append("".join(vlabels) + f"concat=n={n}:v=1:a=1[vc][aout]")
        dst = out_path(dst_folder, name or "Joined", "mp4")
        tmp = _tmp_for(dst)

        def build(e):
            pix, v = vcodec_args(e)
            script.write_text(";".join(filt) + f";[vc]{pix}[vout]", encoding="utf-8")
            return [*_ff(), *ins, *fc_args(script), "-map", "[vout]", "-map", "[aout]",
                    *v, "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", "-f", "mp4"]
        run_ffmpeg(build, tmp, total, progress, token, "Joining")
        return _finish(tmp, dst)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def split_points(mode: str, value: str, duration: float) -> list[tuple[float, float]]:
    """mode: 'parts' (value = number of parts), 'every' (minutes), 'at' (comma-separated times)."""
    pts: list[float] = []
    if mode == "parts":
        n = max(2, min(100, int(float(value or 2))))
        pts = [duration * k / n for k in range(1, n)]
    elif mode == "every":
        step = max(1.0, float(value or 1) * 60)
        t = step
        while t < duration - 0.5:
            pts.append(t)
            t += step
    else:
        for bit in re.split(r"[,;\s]+", value or ""):
            t = engine.parse_time(bit)
            if t is not None and 0.2 < t < duration - 0.2:
                pts.append(t)
        pts = sorted(set(pts))
    if not pts:
        raise ToolError("Those split points don't fall inside this file.")
    edges = [0.0, *pts, duration]
    return [(edges[i], edges[i + 1]) for i in range(len(edges) - 1)]


def split(src: Path, dst_folder: str, segments: list[tuple[float, float]], fast: bool, progress: ProgressCb,
          token: CancelToken, name: str | None = None) -> list[Path]:
    info = probe(src)
    ext = Path(src).suffix.lower().lstrip(".")
    is_video = info["has_video"]
    if is_video:
        ext = ext if fast and ext in ("mp4", "mov", "mkv", "webm") else "mp4"
    elif ext not in ("mp3", "wav", "m4a", "flac"):
        ext = "mp3"
    outs = []
    n = len(segments)
    for k, (s, e) in enumerate(segments):
        if token.cancelled:
            raise Cancelled()
        dst = out_path(dst_folder, f"{name or Path(src).stem} - part {k + 1}", ext)
        tmp = _tmp_for(dst)
        lo, hi = k / n, (k + 1) / n

        def build(enc, s=s, e=e):
            a = [*_ff(), "-ss", f"{s:.3f}", "-i", str(src), "-t", f"{e - s:.3f}", "-map", "0:v:0?", "-map", "0:a:0?"]
            if fast:
                return a + ["-c", "copy", "-avoid_negative_ts", "make_zero"] + (["-f", "mp4"] if ext == "mp4" else [])
            if is_video:
                pix, v = vcodec_args(enc)
                return a + ["-vf", pix, *v, "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", "-f", "mp4"]
            codec = {"mp3": ["-c:a", "libmp3lame", "-b:a", str(settings.get("mp3_bitrate"))],
                     "wav": ["-c:a", "pcm_s16le"], "m4a": ["-c:a", "aac", "-b:a", "192k", "-f", "ipod"],
                     "flac": ["-c:a", "flac"]}[ext]
            return a + ["-vn", *codec]
        run_ffmpeg(build, tmp, e - s, progress, token, f"Part {k + 1} of {n}", lo, hi,
                   video=is_video and not fast)
        outs.append(_finish(tmp, dst))
    return outs


# ================================================================= audio cleanup
def cleanup_filters(opts: dict, audio_only: bool) -> list[str]:
    f: list[str] = []
    if opts.get("rumble", True):
        f.append("highpass=f=70")
    if opts.get("hum"):
        f += [f"bandreject=f={hz}:width_type=q:w=6" for hz in (50, 100, 150, 200)]
    level = opts.get("noise", "light")
    if level == "light":
        f.append("afftdn=nr=10:nf=-40:tn=1")
    elif level == "strong":
        f.append("afftdn=nr=20:nf=-35:tn=1")
    if opts.get("speech"):
        f.append("dynaudnorm=f=200:g=15:p=0.9")
    if opts.get("normalize", True):
        f.append(f"loudnorm=I={int(settings.get('loudness_target'))}:TP=-1.5:LRA=11")
    return f


def silence_filters(opts: dict) -> list[str]:
    """Run as a separate pass - mixing these with loudnorm makes some ffmpeg builds crawl."""
    f: list[str] = []
    if opts.get("trim_silence"):
        f.append("silenceremove=start_periods=1:start_threshold=-45dB:start_silence=0.2,areverse,"
                 "silenceremove=start_periods=1:start_threshold=-45dB:start_silence=0.2,areverse")
    if opts.get("shorten_pauses"):
        f.append("silenceremove=stop_periods=-1:stop_duration=1.2:stop_threshold=-42dB:stop_silence=0.6")
    return f


def audio_cleanup(src: Path, dst_folder: str, opts: dict, out_fmt: str, progress: ProgressCb,
                  token: CancelToken, name: str | None = None) -> Path:
    info = probe(src)
    if not info["has_audio"]:
        raise ToolError("This file has no sound to clean up.")
    dur = info["duration"] or 0
    is_video = info["has_video"]
    filters = cleanup_filters(opts, audio_only=not is_video)
    af = ",".join(filters) if filters else "anull"
    stem = (name or Path(src).stem) + " (cleaned)"
    if is_video:
        dst = out_path(dst_folder, stem, "mp4")
        tmp = _tmp_for(dst)
        copyable = info["vcodec"] in ("h264", "hevc", "av1", "mpeg4")

        def build(enc):
            a = [*_ff(), "-i", str(src), "-map", "0:v:0", "-map", "0:a:0", "-af", af]
            if copyable:
                a += ["-c:v", "copy"]
            else:
                pix, v = vcodec_args(enc)
                a += ["-vf", pix, *v]
            return a + ["-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-movflags", "+faststart", "-f", "mp4"]
        run_ffmpeg(build, tmp, dur, progress, token, "Cleaning up", video=not copyable)
        return _finish(tmp, dst)
    ext = out_fmt
    if ext == "same":
        ext = Path(src).suffix.lower().lstrip(".")
        if ext not in ("mp3", "wav", "m4a", "flac"):
            ext = "mp3"
    dst = out_path(dst_folder, stem, ext)
    tmp = _tmp_for(dst)
    codec = {"mp3": ["-c:a", "libmp3lame", "-b:a", str(settings.get("mp3_bitrate")), "-f", "mp3"],
             "wav": ["-c:a", "pcm_s16le", "-ar", "48000", "-f", "wav"],
             "m4a": ["-c:a", "aac", "-b:a", "192k", "-f", "ipod"],
             "flac": ["-c:a", "flac", "-f", "flac"]}[ext]
    sil = silence_filters(opts)
    if not sil:
        run_ffmpeg(lambda e: [*_ff(), "-i", str(src), "-vn", "-map", "0:a:0", "-af", af, *codec],
                   tmp, dur, progress, token, "Cleaning up", video=False)
        return _finish(tmp, dst)
    work = work_dir("clean")
    try:
        mid = work / "mid.wav"
        run_ffmpeg(lambda e: [*_ff(), "-i", str(src), "-vn", "-map", "0:a:0", "-af", af, "-c:a", "pcm_s16le",
                              "-ar", "48000", "-f", "wav"], mid, dur, progress, token, "Cleaning up", 0.0, 0.75,
                   video=False)
        run_ffmpeg(lambda e: [*_ff(), "-i", str(mid), "-af", ",".join(sil), *codec],
                   tmp, dur, progress, token, "Trimming silence", 0.75, 1.0, video=False)
        return _finish(tmp, dst)
    finally:
        shutil.rmtree(work, ignore_errors=True)
