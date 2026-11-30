"""The real work: fetch info, download sources, probe, trim/convert/normalise, previews."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import time
from array import array
from urllib.parse import parse_qs, urlparse
from pathlib import Path
from typing import Callable

from .paths import cache_dir
from .proc import CancelToken, ToolError, friendly_error, run_bytes, run_capture, run_stream
from .settings import settings
from .tools import tool

STANDARD_HEIGHTS = [2160, 1440, 1080, 720, 480, 360, 240]
FORMATS = {
    "mp4": {"label": "MP4 video", "kind": "video", "ext": "mp4"},
    "mp3": {"label": "MP3 audio", "kind": "audio", "ext": "mp3"},
    "wav": {"label": "WAV audio", "kind": "audio", "ext": "wav"},
}
ProgressCb = Callable[[float, str], None]   # (fraction 0..1 or -1, text)


# ----------------------------------------------------------------- helpers
def fmt_time(sec: float | None, ms: bool = True) -> str:
    if sec is None:
        return "--:--"
    sec = max(0.0, float(sec))
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = sec % 60
    if ms:
        core = f"{m:02d}:{s:05.2f}" if h == 0 else f"{h}:{m:02d}:{s:05.2f}"
    else:
        s = int(s)
        core = f"{m}:{s:02d}" if h == 0 else f"{h}:{m:02d}:{s:02d}"
    return core


def parse_time(text: str) -> float | None:
    """Accepts 83, 83.5, 1:23, 1:23.5, 01:02:03.25, 1m23s, 1h2m3s."""
    t = (text or "").strip().lower().replace(",", ".")
    if not t:
        return None
    m = re.fullmatch(r"(?:(\d+(?:\.\d+)?)h)?\s*(?:(\d+(?:\.\d+)?)m)?\s*(?:(\d+(?:\.\d+)?)s)?", t)
    if m and any(m.groups()) and re.search(r"[hms]", t):
        h, mi, s = (float(x) if x else 0.0 for x in m.groups())
        return h * 3600 + mi * 60 + s
    parts = t.split(":")
    try:
        nums = [float(p) for p in parts]
    except ValueError:
        return None
    if len(nums) > 3 or any(n < 0 for n in nums):
        return None
    total = 0.0
    for n in nums:
        total = total * 60 + n
    return total


def safe_filename(name: str, maxlen: int = 120) -> str:
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", name or "media")
    name = re.sub(r"\s+", " ", name).strip(" .")
    return (name[:maxlen].rstrip(" .")) or "media"


def unique_path(p: Path) -> Path:
    if not p.exists():
        return p
    i = 2
    while True:
        c = p.with_name(f"{p.stem} ({i}){p.suffix}")
        if not c.exists():
            return c
        i += 1


def human_size(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} GB"


def is_url(text: str) -> bool:
    return bool(re.match(r"^(https?://|www\.)\S+$", text.strip(), re.I))


def extract_urls(text: str) -> list[str]:
    urls = re.findall(r"(https?://[^\s<>\"']+|www\.[^\s<>\"']+)", text or "")
    seen, out = set(), []
    for u in urls:
        u = u.rstrip(").,;]")
        if u.lower().startswith("www."):
            u = "https://" + u
        if u not in seen:
            seen.add(u)
            out.append(u)
    return out


# ----------------------------------------------------------------- yt-dlp
_cookie_warning: dict = {"browser": None}


def take_cookie_warning() -> str | None:
    """Returns the browser name once if logins had to be skipped, so the UI can say so."""
    b, _cookie_warning["browser"] = _cookie_warning["browser"], None
    return b


def is_cookie_error(text: str) -> bool:
    low = (text or "").lower()
    return "cookie" in low and any(k in low for k in (
        "could not copy", "decrypt", "dpapi", "database", "keyring", "app-bound", "could not find",
        "permission denied", "locked"))


def _cookies_configured() -> bool:
    b = settings.get("cookies_browser")
    return bool(b) and b != "none"


def _common_args(cookies: bool = True) -> list[str]:
    args = ["--ignore-config", "--no-colors", "--encoding", "utf-8",
            "--ffmpeg-location", str(Path(tool("ffmpeg")).parent)]
    try:
        from .paths import find_tool
        deno = find_tool("deno")
        if deno:
            args += ["--js-runtimes", f"deno:{deno}"]
    except Exception:
        pass
    browser = settings.get("cookies_browser") if cookies else "none"
    if browser == "file":
        cf = settings.get("cookies_file")
        if cf and os.path.isfile(cf):
            args += ["--cookies", cf]
    elif browser and browser != "none":
        args += ["--cookies-from-browser", browser]
    if settings.get("windows_certs"):
        args += ["--compat-options", "no-certifi"]
    return args


def _url_key(url: str) -> str:
    return hashlib.sha1(url.encode("utf-8")).hexdigest()[:16]


def _info_cache_path(url: str) -> Path:
    return cache_dir() / _url_key(url) / "info.json"


def video_in_playlist(url: str) -> bool:
    """True for links like youtube.com/watch?v=XYZ&list=ABC - a single video opened from a playlist."""
    u = urlparse(url)
    q = parse_qs(u.query)
    has_video = bool(q.get("v")) or (u.netloc.lower().endswith("youtu.be") and len(u.path) > 1)
    return has_video and bool(q.get("list"))


def playlist_url(url: str) -> str | None:
    q = parse_qs(urlparse(url).query)
    lst = (q.get("list") or [None])[0]
    if not lst or lst.startswith(("RD", "UL")):   # 'RD…' = YouTube Mix (endless radio), skip
        return None
    return f"https://www.youtube.com/playlist?list={lst}"


def fetch_info(url: str, token: CancelToken | None = None, single: bool = False) -> dict:
    def attempt(cookies: bool) -> dict:
        args = [tool("yt-dlp"), *_common_args(cookies), "-J", "--flat-playlist", "--no-warnings"]
        if single:
            args.append("--no-playlist")
        return run_bytes_with_err([*args, url], token)
    try:
        info = attempt(True)
    except ToolError as e:
        # Chrome/Edge lock and encrypt their cookie files - fall back to no logins
        if _cookies_configured() and is_cookie_error(str(e)):
            info = attempt(False)
            _cookie_warning["browser"] = settings.get("cookies_browser")
        else:
            raise
    # keep the full details so the download can skip asking the site again (saves seconds per item)
    if info.get("_type", "video") == "video" and info.get("formats"):
        try:
            p = _info_cache_path(url)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(info), encoding="utf-8")
        except (OSError, TypeError, ValueError):
            pass
    return info


def run_bytes_with_err(args: list[str], token: CancelToken | None) -> dict:
    lines: list[str] = []
    data: list[str] = []

    def on_line(l: str) -> None:
        (data if l.startswith("{") else lines).append(l)

    code, tail = run_stream(args, on_line, token)
    if code != 0 or not data:
        raise ToolError(friendly_error(lines or tail))
    return json.loads(data[-1])


def expand_entries(info: dict) -> list[dict]:
    """Turn a playlist into a list of entries (each with url/title/duration)."""
    if info.get("_type") in ("playlist", "multi_video") and info.get("entries") is not None:
        out = []
        for e in info["entries"] or []:
            if not e:
                continue
            url = e.get("webpage_url") or e.get("url")
            if url and not str(url).startswith("http") and e.get("ie_key") == "Youtube":
                url = f"https://www.youtube.com/watch?v={e.get('id')}"
            if url:
                thumb = best_thumbnail(e)
                if not thumb and e.get("ie_key") == "Youtube" and e.get("id"):
                    thumb = f"https://i.ytimg.com/vi/{e['id']}/mqdefault.jpg"
                out.append({"url": url, "title": e.get("title") or url,
                            "duration": e.get("duration"), "flat": True, "thumbnail": thumb,
                            "extractor_key": e.get("ie_key"), "playlist": info.get("title")})
        return out
    info = dict(info)
    info["flat"] = False
    info["url"] = info.get("webpage_url") or info.get("original_url")
    return [info]


def best_thumbnail(info: dict) -> str | None:
    if info.get("thumbnail"):
        return info["thumbnail"]
    thumbs = [t for t in (info.get("thumbnails") or []) if t.get("url")]
    if not thumbs:
        return None
    thumbs.sort(key=lambda t: (t.get("preference") or 0, t.get("width") or 0))
    return thumbs[-1]["url"]


def source_height(info: dict) -> int | None:
    heights = [f.get("height") for f in (info.get("formats") or [])
               if f.get("height") and f.get("vcodec") not in (None, "none")]
    if heights:
        return max(heights)
    return info.get("height")


def quality_choices(info: dict) -> list[int]:
    top = source_height(info)
    if not top:
        return []
    return [h for h in STANDARD_HEIGHTS if h < top]


_PROG_RE = re.compile(r"^\[MDL\](\S*)\|(\S*)\|(\S*)\|(\S*)\|(\S*)")


def download_source(url: str, kind: str, height: int | None, progress: ProgressCb,
                    token: CancelToken) -> Path:
    """Download (or reuse cached) source media. kind = 'video' | 'audio'."""
    key = _url_key(url)
    sub = f"{kind}_{height or 'src'}"
    work = cache_dir() / key / sub
    work.mkdir(parents=True, exist_ok=True)
    done_marker = work / "done.txt"
    if done_marker.exists():
        p = Path(done_marker.read_text(encoding="utf-8").strip())
        if p.exists():
            progress(1.0, "Using cached download")
            return p

    args = ["--no-playlist", "--newline", "--progress", "--concurrent-fragments", "4",
            "--no-mtime", "-o", str(work / "source.%(ext)s"),
            "--progress-template",
            "download:[MDL]%(progress.downloaded_bytes)s|%(progress.total_bytes)s|"
            "%(progress.total_bytes_estimate)s|%(progress.speed)s|%(progress.eta)s",
            "--print", "after_move:[MDLFILE]%(filepath)s"]
    if kind == "video":
        res = f"res:{height}" if height else "res"
        args += ["-f", "bv*+ba/b", "-S", f"{res},vcodec:h264,acodec:aac",
                 "--merge-output-format", "mp4/mkv"]
    else:
        args += ["-f", "ba/b", "-S", "acodec:aac"]
    info_json = _info_cache_path(url)
    fresh_info = info_json.exists() and (time.time() - info_json.stat().st_mtime) < 2 * 3600
    source_args = ["--load-info-json", str(info_json)] if fresh_info else [url]

    state = {"part": 0, "last_total": None, "file": None}
    parts = 2 if kind == "video" else 1

    def on_line(line: str) -> None:
        if line.startswith("[MDLFILE]"):
            state["file"] = line[len("[MDLFILE]"):].strip()
            return
        m = _PROG_RE.match(line)
        if m:
            done, total, est, speed, eta = m.groups()

            def num(x):
                try:
                    return float(x)
                except (TypeError, ValueError):
                    return None
            d, t, e, sp, et = map(num, (done, total, est, speed, eta))
            t = t or e
            if t and state["last_total"] and abs(t - state["last_total"]) / t > 0.5 and d and d < t * 0.2:
                state["part"] = min(state["part"] + 1, parts - 1)
            if t:
                state["last_total"] = t
            frac = (d / t) if (d is not None and t) else -1
            overall = (state["part"] + max(frac, 0)) / parts if frac >= 0 else -1
            txt = "Downloading"
            if d is not None and t:
                txt += f" {human_size(d)} / {human_size(t)}"
            if sp:
                txt += f"  {human_size(sp)}/s"
            if et:
                txt += f"  ~{int(et)}s left"
            progress(overall, txt)
        elif "[Merger]" in line or "Merging formats" in line:
            progress(0.99, "Merging video + audio")
        elif line.startswith("[download] Destination"):
            pass

    def go(cookies: bool, src: list[str]):
        state.update(part=0, last_total=None, file=None)
        return run_stream([tool("yt-dlp"), *_common_args(cookies), *args, *src], on_line, token)

    code, tail = go(True, source_args)
    if code != 0 and fresh_info:
        # saved details may have expired - ask the site again
        info_json.unlink(missing_ok=True)
        code, tail = go(True, [url])
    if code != 0 and _cookies_configured() and is_cookie_error("\n".join(tail)):
        code, tail = go(False, [url])
        if code == 0:
            _cookie_warning["browser"] = settings.get("cookies_browser")
    if code != 0:
        raise ToolError(friendly_error(tail))
    f = state["file"]
    if not f or not os.path.exists(f):
        cands = [p for p in work.iterdir() if p.name.startswith("source.") and not p.name.endswith(".part")]
        if not cands:
            raise ToolError("Download finished but the file could not be found.")
        f = str(max(cands, key=lambda p: p.stat().st_size))
    done_marker.write_text(f, encoding="utf-8")
    return Path(f)


# ----------------------------------------------------------------- ffprobe
def probe(path: str | Path) -> dict:
    code, so, se = run_capture([tool("ffprobe"), "-v", "error", "-print_format", "json",
                                "-show_format", "-show_streams", str(path)], timeout=60)
    if code != 0:
        raise ToolError(f"Could not read media file: {se.strip()[:300]}")
    j = json.loads(so or "{}")
    v = next((s for s in j.get("streams", []) if s.get("codec_type") == "video"
              and not (s.get("disposition") or {}).get("attached_pic")), None)
    a = next((s for s in j.get("streams", []) if s.get("codec_type") == "audio"), None)
    dur = None
    for src in (j.get("format", {}), v or {}, a or {}):
        try:
            dur = float(src.get("duration"))
            break
        except (TypeError, ValueError):
            continue
    fps = None
    if v and v.get("avg_frame_rate") and v["avg_frame_rate"] != "0/0":
        try:
            n, d = v["avg_frame_rate"].split("/")
            fps = float(n) / float(d)
        except Exception:
            fps = None
    return {
        "duration": dur or 0.0,
        "has_video": v is not None,
        "has_audio": a is not None,
        "vcodec": v.get("codec_name") if v else None,
        "acodec": a.get("codec_name") if a else None,
        "width": v.get("width") if v else None,
        "height": v.get("height") if v else None,
        "fps": fps,
        "title": (j.get("format", {}).get("tags") or {}).get("title"),
    }


# ----------------------------------------------------------------- ffmpeg export
def _loudnorm_measure(src: Path, ss: float, dur: float, target: int, progress: ProgressCb,
                      token: CancelToken) -> dict | None:
    args = [tool("ffmpeg"), "-hide_banner", "-nostdin", "-ss", f"{ss:.3f}", "-i", str(src),
            "-t", f"{dur:.3f}", "-vn", "-sn",
            "-af", f"loudnorm=I={target}:TP=-1.5:LRA=11:print_format=json",
            "-f", "null", "-"]
    collected: list[str] = []
    capture = {"on": False}

    def on_line(line: str) -> None:
        if line.startswith("[Parsed_loudnorm"):
            capture["on"] = True
            return
        if capture["on"]:
            collected.append(line)
        m = re.search(r"time=(\d+):(\d+):([\d.]+)", line)
        if m and dur > 0:
            t = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
            progress(min(t / dur, 1.0) * 0.4, "Measuring loudness")

    code, _ = run_stream(args, on_line, token)
    if code != 0:
        return None
    txt = "\n".join(collected)
    m = re.search(r"\{.*\}", txt, re.S)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except json.JSONDecodeError:
        return None


# ----------------------------------------------------------------- hardware video encoders
# Graphics-card encoders are typically 3-10x faster than software x264 on school PCs.
HW_ENCODERS = ["h264_nvenc", "h264_qsv", "h264_amf", "h264_videotoolbox"]
_hw_state: dict = {"checked": False, "encoder": None, "broken": False}


def _hw_args(enc: str, crf: int) -> list[str]:
    if enc == "h264_nvenc":
        return ["-c:v", enc, "-preset", "p4", "-rc", "vbr", "-cq", str(crf + 1), "-b:v", "0"]
    if enc == "h264_qsv":
        return ["-c:v", enc, "-preset", "faster", "-global_quality", str(crf + 2)]
    if enc == "h264_amf":
        return ["-c:v", enc, "-quality", "speed", "-rc", "cqp", "-qp_i", str(crf), "-qp_p", str(crf + 2)]
    if enc == "h264_videotoolbox":
        return ["-c:v", enc, "-q:v", "65"]
    return []


def detect_hw_encoder(force: bool = False) -> str | None:
    """Find a working graphics-card H.264 encoder (tested once, then remembered)."""
    if _hw_state["checked"] and not force:
        return _hw_state["encoder"]
    try:
        ff = tool("ffmpeg")
    except FileNotFoundError:
        return None
    sig = f"{ff}|{os.path.getmtime(ff):.0f}"
    if not force and settings.get("hw_sig") == sig:
        _hw_state.update(checked=True, encoder=settings.get("hw_encoder") or None)
        return _hw_state["encoder"]
    found = None
    for enc in HW_ENCODERS:
        fmt = "nv12" if enc in ("h264_qsv", "h264_amf") else "yuv420p"
        code, _, _ = run_capture([ff, "-hide_banner", "-nostdin", "-loglevel", "error", "-f", "lavfi",
                                  "-i", "testsrc2=size=640x360:rate=30:duration=0.5",
                                  "-vf", f"format={fmt}", *_hw_args(enc, 22), "-f", "null", "-"], timeout=25)
        if code == 0:
            found = enc
            break
    settings.set("hw_sig", sig)
    settings.set("hw_encoder", found or "")
    _hw_state.update(checked=True, encoder=found)
    return found


HW_NAMES = {"h264_nvenc": "NVIDIA graphics", "h264_qsv": "Intel Quick Sync", "h264_amf": "AMD graphics",
            "h264_videotoolbox": "Apple VideoToolbox"}


def export(src: Path, dst: Path, fmt: str, start: float | None, end: float | None,
           normalize: bool, target_height: int | None, progress: ProgressCb,
           token: CancelToken, title: str | None = None, info: dict | None = None) -> Path:
    info = info or probe(src)
    total = info["duration"] or 0.0
    ss = max(0.0, start or 0.0)
    ee = end if (end is not None and end > ss) else total
    if total:
        ee = min(ee, total)
    dur = max(0.05, ee - ss) if ee else 0.0
    trimmed = ss > 0.01 or (total and ee < total - 0.01)

    if fmt in ("mp3", "wav") and not info["has_audio"]:
        raise ToolError("This media has no audio track.")
    if fmt == "mp4" and not info["has_video"]:
        raise ToolError("This media has no video. Choose MP3 or WAV instead.")

    afilters: list[str] = []
    base = 0.0
    target = int(settings.get("loudness_target"))
    if normalize and info["has_audio"]:
        meas = _loudnorm_measure(src, ss, dur or total, target, progress, token)
        base = 0.3
        if meas and meas.get("input_i") not in (None, "-inf"):
            afilters.append(
                f"loudnorm=I={target}:TP=-1.5:LRA=11:measured_I={meas['input_i']}:"
                f"measured_TP={meas['input_tp']}:measured_LRA={meas['input_lra']}:"
                f"measured_thresh={meas['input_thresh']}:offset={meas['target_offset']}:linear=true")
        else:
            afilters.append(f"loudnorm=I={target}:TP=-1.5:LRA=11")

    need_scale = bool(fmt == "mp4" and target_height and info["height"] and info["height"] > target_height + 8)
    copy_v = fmt == "mp4" and (not trimmed) and info["vcodec"] == "h264" and not need_scale
    hw = None
    if fmt == "mp4" and not copy_v and settings.get("hw_encode") and not _hw_state["broken"]:
        hw = detect_hw_encoder()

    def build(encoder: str | None) -> list[str]:
        args = [tool("ffmpeg"), "-hide_banner", "-nostdin", "-y"]
        if ss > 0:
            args += ["-ss", f"{ss:.3f}"]
        args += ["-i", str(src)]
        if trimmed and dur:
            args += ["-t", f"{dur:.3f}"]
        args += ["-map_metadata", "-1"]
        if title:
            args += ["-metadata", f"title={title}"]
        if fmt == "mp4":
            args += ["-map", "0:v:0", "-map", "0:a:0?", "-sn", "-dn"]
            copy_a = (not trimmed) and not afilters and info["acodec"] == "aac"
            if copy_v:
                args += ["-c:v", "copy"]
            else:
                vf = [f"scale=-2:{target_height}"] if need_scale else []
                crf = int(settings.get("video_crf"))
                if encoder:
                    vf.append("format=nv12" if encoder in ("h264_qsv", "h264_amf") else "format=yuv420p")
                    args += ["-vf", ",".join(vf), *_hw_args(encoder, crf)]
                else:
                    vf.append("format=yuv420p")
                    args += ["-vf", ",".join(vf), "-c:v", "libx264",
                             "-preset", str(settings.get("video_preset")), "-crf", str(crf)]
            if info["has_audio"]:
                if copy_a:
                    args += ["-c:a", "copy"]
                else:
                    if afilters:
                        args += ["-af", ",".join(afilters)]
                    args += ["-c:a", "aac", "-b:a", "192k", "-ar", "48000"]
            args += ["-movflags", "+faststart", "-f", "mp4"]
        elif fmt == "mp3":
            args += ["-vn", "-sn", "-map", "0:a:0"]
            if afilters:
                args += ["-af", ",".join(afilters)]
            args += ["-c:a", "libmp3lame", "-b:a", str(settings.get("mp3_bitrate")), "-ar", "44100",
                     "-id3v2_version", "3", "-f", "mp3"]
        elif fmt == "wav":
            args += ["-vn", "-sn", "-map", "0:a:0"]
            if afilters:
                args += ["-af", ",".join(afilters)]
            args += ["-c:a", "pcm_s16le", "-ar", str(settings.get("wav_rate")), "-f", "wav"]
        else:
            raise ToolError(f"Unknown format {fmt}")
        return args + ["-progress", "pipe:1", "-nostats", str(tmp)]

    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.stem + ".partial" + dst.suffix)
    span = (dur if trimmed else total) or 0.0
    st = {"speed": None}
    label = "Copying" if copy_v else ("Converting" + (" (graphics card)" if hw else ""))

    def on_line(line: str) -> None:
        if line.startswith("speed="):
            try:
                st["speed"] = float(line[6:].strip().rstrip("x"))
            except ValueError:
                pass
        elif line.startswith("out_time_us="):
            try:
                us = int(line.split("=", 1)[1])
            except ValueError:
                return
            if span > 0:
                f = max(0.0, min(us / 1e6 / span, 1.0))
                txt = f"{label}  {int(f * 100)}%"
                sp = st["speed"]
                if sp and sp > 0.05:
                    left = (span - us / 1e6) / sp
                    txt += f"  ·  {sp:.1f}× speed"
                    if left > 3:
                        txt += f"  ·  ~{int(left)}s left"
                progress(base + (1 - base) * f, txt)
        elif line == "progress=end":
            progress(1.0, "Finishing")

    def run(encoder):
        progress(base, label)
        try:
            return run_stream(build(encoder), on_line, token)
        except Exception:
            tmp.unlink(missing_ok=True)
            raise

    code, tail = run(hw)
    if (code != 0 or not tmp.exists()) and hw:
        # graphics-card encoder failed on this file - fall back to the CPU encoder
        _hw_state["broken"] = True
        label = "Converting"
        tmp.unlink(missing_ok=True)
        code, tail = run(None)
    if code != 0 or not tmp.exists():
        tmp.unlink(missing_ok=True)
        errs = [l for l in tail if "=" not in l.split(" ")[0]]
        raise ToolError("Conversion failed: " + (errs[-1] if errs else "unknown error"))
    final = unique_path(dst)
    shutil.move(str(tmp), str(final))
    return final


# ----------------------------------------------------------------- previews
def frame_at(src: Path, t: float, out: Path, height: int = 72, token: CancelToken | None = None) -> bool:
    args = [tool("ffmpeg"), "-hide_banner", "-nostdin", "-y", "-loglevel", "error",
            "-ss", f"{max(t, 0):.3f}", "-i", str(src), "-frames:v", "1",
            "-vf", f"scale=-2:{height}", "-q:v", "4", str(out)]
    run_bytes(args, token)
    return out.exists() and out.stat().st_size > 0


def waveform(src: Path, buckets: int, duration: float, token: CancelToken | None = None) -> list[float]:
    """Peak amplitude (0..1) per bucket across the whole file."""
    rate = 4000 if duration < 1200 else 1000
    raw = run_bytes([tool("ffmpeg"), "-hide_banner", "-nostdin", "-loglevel", "error",
                     "-i", str(src), "-vn", "-ac", "1", "-ar", str(rate), "-f", "s16le", "-"], token)
    samples = array("h")
    samples.frombytes(raw[: len(raw) // 2 * 2])
    n = len(samples)
    if n == 0:
        return [0.0] * buckets
    step = max(1, n // buckets)
    peaks = []
    for i in range(buckets):
        chunk = samples[i * step:(i + 1) * step]
        if not chunk:
            peaks.append(0.0)
            continue
        peaks.append(max(max(chunk), -min(chunk)) / 32768.0)
    top = max(peaks) or 1.0
    return [p / top for p in peaks]
