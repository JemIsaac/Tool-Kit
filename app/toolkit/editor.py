"""Video Editor engine: the project (clips on a video track + music), and exporting it with ffmpeg.

A project is plain data (saved as JSON, so your edit is still there next time):
  clips: [{"path", "kind": video|image|title, "in", "out", "src_dur", "volume", "mute",
           "trans": seconds of crossfade INTO THE NEXT clip, "trans_kind": fade|fadeblack|slideleft...,
           "text", "bg" (titles)}]
  music: [{"path", "start" (on the timeline), "in", "out", "src_dur", "volume", "fade"}]

Export reuses the other tools: the Video Compressor's presets (email / teams / smaller) and the Audio
Cleanup filters (clearer voices, even loudness), so everything feels like one toolkit.
"""
from __future__ import annotations

import copy
import json
import uuid
from pathlib import Path

from . import mediaops
from .mediaops import (ProgressCb, _ff, _finish, _tmp_for, fc_args, out_path, probe, run_ffmpeg, vcodec_args,
                       work_dir)
from .paths import data_dir
from .proc import CancelToken, ToolError

IMAGE_DUR = 4.0
TITLE_DUR = 3.0
MIN_LEN = 0.2
TRANSITIONS = [("fade", "Crossfade"), ("fadeblack", "Dip to black"), ("slideleft", "Slide left"),
               ("slideright", "Slide right"), ("wipeleft", "Wipe"), ("circleopen", "Circle open"),
               ("smoothleft", "Smooth slide"), ("dissolve", "Dissolve")]
LOOKS = [("none", "Original"), ("warm", "Warm"), ("cool", "Cool"), ("vivid", "Vivid"), ("bw", "Black & white"),
         ("vintage", "Vintage"), ("bright", "Brighter"), ("soft", "Soft")]
LOOK_FILTERS = {"warm": "colorbalance=rs=.08:gs=.02:bs=-.08:rm=.05:bm=-.05",
                "cool": "colorbalance=rs=-.06:bs=.08:bm=.05",
                "vivid": "eq=saturation=1.35:contrast=1.06",
                "bw": "hue=s=0,eq=contrast=1.08",
                "vintage": "curves=preset=vintage",
                "bright": "eq=brightness=0.05:gamma=1.1",
                "soft": "eq=contrast=0.94:saturation=0.9,gblur=sigma=0.6"}
ASPECTS = [("16:9", "16:9 widescreen"), ("9:16", "9:16 vertical (Reels, TikTok)"), ("1:1", "1:1 square"),
           ("4:5", "4:5 Instagram post"), ("4:3", "4:3 classic"), ("21:9", "21:9 cinema")]
SHAPES = {"16:9": (16, 9), "9:16": (9, 16), "1:1": (1, 1), "4:5": (4, 5), "4:3": (4, 3), "21:9": (21, 9)}
RESOLUTIONS = [(480, "480p"), (720, "720p HD"), (1080, "1080p Full HD"), (1440, "1440p"), (2160, "2160p 4K")]
FRAME_RATES = [(23.976, "23.976"), (24, "24"), (25, "25 (PAL)"), (29.97, "29.97"), (30, "30"), (50, "50"),
               (60, "60")]
BACKGROUNDS = [("blur", "Blurred copy of the clip"), ("black", "Black bars"), ("color", "Colour")]
DEFAULT_SETTINGS = {"aspect": "16:9", "res": 1080, "fps": 30, "bg": "blur", "bg_color": "#000000"}
GRADE_KEYS = [("exposure", "Exposure", -2.0, 2.0), ("contrast", "Contrast", -1.0, 1.0),
              ("saturation", "Saturation", -1.0, 1.0), ("temperature", "Temperature", -1.0, 1.0),
              ("tint", "Tint", -1.0, 1.0), ("highlights", "Highlights", -1.0, 1.0),
              ("shadows", "Shadows", -1.0, 1.0), ("vignette", "Vignette", 0.0, 1.0),
              ("sharpen", "Sharpen", 0.0, 1.0)]
# export choices
EXPORT_FORMATS = [("mp4", "MP4 video (H.264)"), ("mov", "MOV video (H.264)"), ("wav", "WAV audio only")]
EXPORT_QUALITY = [("best", "Best (biggest file)"), ("high", "High"), ("medium", "Medium"),
                  ("small", "Small file"), ("size", "Fit a file size…")]
QUALITY_CRF = {"best": 15, "high": 18, "medium": 22, "small": 27}

# ----------------------------------------------------------------- project model
def new_project(name: str = "My video", settings: dict | None = None) -> dict:
    import time
    now = time.time()
    return {"id": uuid.uuid4().hex[:12], "name": name, "version": 2, "created": now, "modified": now,
            "settings": {**DEFAULT_SETTINGS, **(settings or {})}, "clips": [], "music": [], "texts": [],
            "media": [], "bins": []}


def normalise(p: dict) -> dict:
    """Fill in anything missing (older projects, projects made by other tools)."""
    base = new_project()
    for k, v in base.items():
        p.setdefault(k, v)
    p["settings"] = {**DEFAULT_SETTINGS, **(p.get("settings") or {})}
    known = {m["path"] for m in p["media"]}
    for c in p["clips"] + p["music"]:
        c.setdefault("id", uuid.uuid4().hex[:8])
        if c.get("caption"):                       # old per-clip captions become subtitle text
            st = starts(p["clips"])
            if c in p["clips"]:
                i = p["clips"].index(c)
                p["texts"].append(make_text(c.pop("caption"), st[i], clip_len(c), "subtitle"))
        if c.get("path") and c["path"] not in known:
            known.add(c["path"])
            p["media"].append(media_item(c["path"], c.get("src_dur", 0)))
    return p


def projects_dir() -> Path:
    d = data_dir() / "editor_projects"
    d.mkdir(parents=True, exist_ok=True)
    return d


def project_file(pid: str | None = None) -> Path:
    if pid is None:                                  # the single project of the first editor version
        return data_dir() / "editor_project.json"
    return projects_dir() / f"{pid}.json"


def save_project(p: dict, path: Path | None = None) -> None:
    import time
    p["modified"] = time.time()
    path = path or project_file(p.get("id") or "default")
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(p, indent=1), encoding="utf-8")
    tmp.replace(path)


def load_project(path_or_id: Path | str | None = None) -> dict:
    path = path_or_id if isinstance(path_or_id, Path) else project_file(path_or_id)
    try:
        p = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return new_project()
    p.setdefault("clips", [])
    p.setdefault("music", [])
    p["clips"] = [c for c in p["clips"] if c.get("kind") == "title" or Path(c.get("path", "")).exists()]
    p["music"] = [m for m in p["music"] if Path(m.get("path", "")).exists()]
    p = normalise(p)
    for m in p["media"]:
        m["missing"] = not Path(m["path"]).exists()
    return p


def list_projects() -> list[dict]:
    """Saved projects, newest first: id, name, modified, length, clips, thumb."""
    _migrate_single()
    out = []
    for f in projects_dir().glob("*.json"):
        try:
            p = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue
        clips = p.get("clips", [])
        thumb = f.with_suffix(".jpg")
        out.append({"id": f.stem, "name": p.get("name", f.stem), "modified": p.get("modified", f.stat().st_mtime),
                    "length": total_length(clips) if clips else 0.0, "clips": len(clips),
                    "settings": {**DEFAULT_SETTINGS, **(p.get("settings") or {})},
                    "thumb": str(thumb) if thumb.exists() else ""})
    out.sort(key=lambda d: d["modified"], reverse=True)
    return out


def _migrate_single() -> None:
    old = project_file(None)
    if old.exists():
        try:
            p = json.loads(old.read_text(encoding="utf-8"))
            if p.get("clips") or p.get("music"):
                p = normalise(p)
                save_project(p)
            old.rename(old.with_suffix(".migrated"))
        except Exception:
            pass


def delete_project(pid: str) -> None:
    for ext in (".json", ".jpg"):
        try:
            project_file(pid).with_suffix(ext).unlink()
        except OSError:
            pass


def duplicate_project(pid: str) -> dict:
    p = load_project(pid)
    p["id"] = uuid.uuid4().hex[:12]
    p["name"] = f"{p['name']} (copy)"
    save_project(p)
    import shutil
    src = project_file(pid).with_suffix(".jpg")
    if src.exists():
        shutil.copy2(src, project_file(p["id"]).with_suffix(".jpg"))
    return p


def canvas_size(p: dict, res: int | None = None) -> tuple[int, int]:
    s = p.get("settings") or DEFAULT_SETTINGS
    aw, ah = SHAPES.get(s.get("aspect", "16:9"), (16, 9))
    short = int(res or s.get("res") or 1080)
    if aw >= ah:
        h, w = short, short * aw / ah
    else:
        w, h = short, short * ah / aw
    return int(round(w / 2)) * 2, int(round(h / 2)) * 2


# ---- media pool
def media_item(path: str, dur: float = 0.0, bin_id: str = "") -> dict:
    return {"id": uuid.uuid4().hex[:8], "path": str(path), "kind": mediaops.kind_of(path), "dur": float(dur or 0),
            "bin": bin_id}


def add_media(p: dict, path: str, bin_id: str = "") -> dict:
    for m in p["media"]:
        if m["path"] == str(path):
            return m
    kind = mediaops.kind_of(path)
    dur = 0.0
    if kind in ("video", "audio"):
        try:
            dur = float(probe(path)["duration"] or 0)
        except Exception:
            dur = 0.0
    m = media_item(path, dur, bin_id)
    p["media"].append(m)
    return m


def new_bin(p: dict, name: str, parent: str = "") -> dict:
    b = {"id": uuid.uuid4().hex[:8], "name": name, "parent": parent}
    p["bins"].append(b)
    return b


def bin_descendants(p: dict, bid: str) -> set[str]:
    out, todo = set(), [bid]
    while todo:
        cur = todo.pop()
        out.add(cur)
        todo += [b["id"] for b in p["bins"] if b["parent"] == cur]
    return out


def delete_bin(p: dict, bid: str) -> None:
    """Remove a folder; what was in it moves up to its parent folder."""
    b = next((x for x in p["bins"] if x["id"] == bid), None)
    if not b:
        return
    for m in p["media"]:
        if m["bin"] == bid:
            m["bin"] = b["parent"]
    for x in p["bins"]:
        if x["parent"] == bid:
            x["parent"] = b["parent"]
    p["bins"] = [x for x in p["bins"] if x["id"] != bid]


def make_clip(path: str) -> dict | None:
    """A clip for a video, photo or audio file (audio files go on the music track instead - see make_music)."""
    kind = mediaops.kind_of(path)
    if kind == "image":
        return {"id": uuid.uuid4().hex[:8], "path": str(path), "kind": "image", "in": 0.0, "out": IMAGE_DUR,
                "src_dur": 3600.0, "volume": 1.0, "mute": False, "trans": 0.0, "trans_kind": "fade"}
    if kind == "video":
        info = probe(path)
        d = float(info["duration"] or 0)
        if d <= 0:
            return None
        return {"id": uuid.uuid4().hex[:8], "path": str(path), "kind": "video", "in": 0.0, "out": d, "src_dur": d,
                "volume": 1.0, "mute": not info["has_audio"], "has_audio": bool(info["has_audio"]),
                "trans": 0.0, "trans_kind": "fade"}
    return None


def make_title(text: str = "Your title", bg: str = "#14213d", preset: str = "title") -> dict:
    from . import textstyle
    return {"id": uuid.uuid4().hex[:8], "path": "", "kind": "title", "in": 0.0, "out": TITLE_DUR,
            "src_dur": 3600.0, "volume": 1.0, "mute": True, "trans": 0.5, "trans_kind": "fade",
            "text": text, "bg": bg, "style": textstyle.style_from(preset, anim_in="none", anim_out="none")}


def make_text(text: str, start: float, dur: float = 3.0, preset: str = "title") -> dict:
    """Text over the video (the text track): titles, lower thirds, subtitles..."""
    from . import textstyle
    return {"id": uuid.uuid4().hex[:8], "kind": "text", "start": max(0.0, float(start)),
            "dur": max(MIN_LEN, float(dur)), "text": text, "style": textstyle.style_from(preset)}


def parse_srt(text: str) -> list[tuple[float, float, str]]:
    """Subtitles from an .srt (or .vtt) file: (start, end, text)."""
    import re
    out = []
    pat = re.compile(r"(\d+):(\d+):(\d+)[,.](\d+)\s*-->\s*(\d+):(\d+):(\d+)[,.](\d+)")
    for block in re.split(r"\n\s*\n", text.replace("\r", "")):
        lines = [ln for ln in block.strip().split("\n") if ln.strip()]
        for k, ln in enumerate(lines):
            mm = pat.search(ln)
            if mm:
                g = [int(x) for x in mm.groups()]
                a = g[0] * 3600 + g[1] * 60 + g[2] + g[3] / 1000
                b = g[4] * 3600 + g[5] * 60 + g[6] + g[7] / 1000
                body = re.sub(r"<[^>]+>", "", "\n".join(lines[k + 1:])).strip()
                if body and b > a:
                    out.append((a, b, body))
                break
    return out


WHEELS = ("lift", "gamma", "gain", "offset")


def _wheel(g: dict, name: str) -> dict:
    w = g.get(name) or {}
    return {k: float(w.get(k, 0) or 0) for k in ("r", "g", "b", "y")}


def grade_is_neutral(g: dict | None, look: str = "none") -> bool:
    return not grade_filters(g, look)


def _lut_path(path: str) -> str:
    p_ = str(Path(path)).replace("\\", "/")
    return p_.replace(":", "\\:").replace("'", "")


def grade_filters(g: dict | None, look: str = "none") -> list[str]:
    """ffmpeg filters for a clip's colour (a Resolve-style primary grade), in this order:
    LUT, exposure, Lift/Gamma/Gain/Offset wheels + Temp/Tint + Contrast/Pivot (one per-channel curve),
    custom curves, shadows/highlights, saturation/hue, colour boost, midtone detail, look, then effects
    (noise reduction, blur, sharpen, grain, vignette). Everything at 0 = untouched."""
    out: list[str] = []
    g = g or {}
    v = lambda k, d=0.0: float(g.get(k, d) if g.get(k) is not None else d)      # noqa: E731
    if g.get("lut") and Path(g["lut"]).exists():
        out.append(f"lut3d=file='{_lut_path(g['lut'])}'")
    if abs(v("exposure")) > 0.01:
        out.append(f"exposure=exposure={v('exposure'):.3f}")
    # one lutrgb for the primaries
    L, GM, G, O = (_wheel(g, n) for n in WHEELS)
    t, ti = v("temperature"), v("tint")
    c, piv = v("contrast"), v("pivot", 0.435)
    neutral = all(abs(w[k]) < 1e-3 for w in (L, GM, G, O) for k in "rgby") and abs(t) < 0.01 and \
        abs(ti) < 0.01 and abs(c) < 0.01
    if not neutral:
        tg = {"r": 1 + 0.12 * t + 0.03 * ti, "g": 1 - 0.08 * ti, "b": 1 - 0.12 * t + 0.03 * ti}
        parts = []
        for ch in "rgb":
            lift = 0.5 * (L[ch] + L["y"])
            gain = max(0.0, (1 + G[ch]) * (1 + G["y"])) * tg[ch]
            gam = 2 ** (GM[ch] + GM["y"])
            off = 0.5 * (O[ch] + O["y"])
            x = "(val/maxval)"
            y = f"({gain:.4f}*({x}+{lift:.4f}*(1-{x}))+{off:.4f})"
            y = f"pow(clip({y},0,1),{1 / gam:.4f})"
            if abs(c) > 0.005:
                y = f"(({y})-{piv:.3f})*{1 + c:.4f}+{piv:.3f}"
            parts.append(f"{ch}='clip(maxval*({y}),minval,maxval)'")
        out.append("format=rgb24,lutrgb=" + ":".join(parts))
    cv = g.get("curves") or {}
    cparts = []
    for key, name in (("y", "master"), ("r", "red"), ("g", "green"), ("b", "blue")):
        pts = cv.get(key)
        if pts and any(abs(a - b) > 1e-3 for a, b in pts) or (pts and len(pts) > 2):
            cparts.append(f"{name}='" + " ".join(f"{min(1, max(0, a)):.3f}/{min(1, max(0, b)):.3f}"
                                                 for a, b in sorted(pts)) + "'")
    if cparts:
        out.append("curves=" + ":".join(cparts))
    hl, sh = v("highlights"), v("shadows")
    if abs(hl) > 0.01 or abs(sh) > 0.01:
        a = min(0.6, max(0.02, 0.25 + 0.12 * sh))
        b = min(0.98, max(0.4, 0.75 + 0.12 * hl))
        out.append(f"curves=all='0/0 0.25/{a:.3f} 0.75/{b:.3f} 1/1'")
    s, hue = v("saturation"), v("hue")
    if abs(s) > 0.01 or abs(hue) > 0.5:
        out.append(f"hue=h={hue:.1f}:s={max(0.0, 1 + s):.3f}")
    if abs(v("boost")) > 0.01:
        out.append(f"vibrance=intensity={max(-2.0, min(2.0, 1.2 * v('boost'))):.3f}")
    if abs(v("md")) > 0.01:
        out.append(f"unsharp=13:13:{max(-1.5, min(2.5, 1.2 * v('md'))):.3f}:5:5:0")
    if look in LOOK_FILTERS:
        out.append(LOOK_FILTERS[look])
    if v("denoise") > 0.01:
        out.append(f"hqdn3d={1 + 7 * v('denoise'):.2f}")
    if v("blur") > 0.01:
        out.append(f"gblur=sigma={0.5 + 18 * v('blur'):.2f}")
    if v("sharpen") > 0.01:
        out.append(f"unsharp=5:5:{1.6 * v('sharpen'):.2f}:5:5:0")
    if v("grain") > 0.01:
        out.append(f"noise=alls={int(4 + 26 * v('grain'))}:allf=t")
    if v("vignette") > 0.01:
        out.append(f"vignette=angle={0.25 + 0.9 * v('vignette'):.3f}")
    return out


def transform_filters(c: dict) -> list[str]:
    out = []
    cr = c.get("crop") or {}
    l_, r_, t_, b_ = (max(0.0, min(0.45, float(cr.get(k, 0) or 0))) for k in ("l", "r", "t", "b"))
    if l_ + r_ + t_ + b_ > 0.001:
        out.append(f"crop=trunc(iw*{1 - l_ - r_:.4f}/2)*2:trunc(ih*{1 - t_ - b_:.4f}/2)*2:iw*{l_:.4f}:ih*{t_:.4f}")
    rot = int(c.get("rotate", 0)) % 360
    out += {90: ["transpose=1"], 180: ["hflip,vflip"], 270: ["transpose=2"]}.get(rot, [])
    if c.get("flip_h"):
        out.append("hflip")
    if c.get("flip_v"):
        out.append("vflip")
    a = float(c.get("angle", 0) or 0)
    if abs(a) > 0.05:                                  # straighten: rotate and zoom in to hide the corners
        import math
        r = math.radians(abs(a))
        z = math.cos(r) + math.sin(r) * 1.78
        out.append(f"rotate={math.radians(a):.5f}:fillcolor=black,scale=trunc(iw*{z:.4f}/2)*2:-2,"
                   f"crop=trunc(iw/{z:.4f}/2)*2:trunc(ih/{z:.4f}/2)*2")
    return out


def make_music(path: str, start: float = 0.0) -> dict | None:
    info = probe(path)
    d = float(info["duration"] or 0)
    if d <= 0 or not info["has_audio"]:
        return None
    return {"id": uuid.uuid4().hex[:8], "path": str(path), "start": start, "in": 0.0, "out": d, "src_dur": d,
            "volume": 0.8, "fade": 1.5}


def clip_len(c: dict) -> float:
    """How long the clip lasts on the timeline (speed-ups make it shorter)."""
    sp = float(c.get("speed", 1.0)) if c.get("kind") == "video" else 1.0
    return max(MIN_LEN, (float(c["out"]) - float(c["in"])) / max(0.25, sp))


def max_trans(clips: list[dict], i: int) -> float:
    """The longest transition clip i can have into the next one (can't overlap more than either clip)."""
    if i >= len(clips) - 1:
        return 0.0
    return max(0.0, min(clip_len(clips[i]), clip_len(clips[i + 1])) / 2 - 0.05)


def starts(clips: list[dict]) -> list[float]:
    """Where each clip starts on the timeline (transitions overlap neighbouring clips)."""
    out, t = [], 0.0
    for i, c in enumerate(clips):
        out.append(t)
        tr = min(float(c.get("trans", 0)), max_trans(clips, i)) if i < len(clips) - 1 else 0.0
        t += clip_len(c) - tr
    return out


def total_length(clips: list[dict]) -> float:
    if not clips:
        return 0.0
    s = starts(clips)
    return s[-1] + clip_len(clips[-1])


def clip_at(clips: list[dict], t: float) -> tuple[int, float]:
    """(index of the clip showing at timeline time t, time inside that clip's source)."""
    if not clips:
        return -1, 0.0
    s = starts(clips)
    for i in range(len(clips) - 1, -1, -1):
        if t >= s[i] - 1e-6:
            local = min(t - s[i], clip_len(clips[i]))
            sp = float(clips[i].get("speed", 1.0)) if clips[i]["kind"] == "video" else 1.0
            return i, float(clips[i]["in"]) + local * sp
    return 0, float(clips[0]["in"])


def split_clip(p: dict, t: float) -> bool:
    """Split the clip under timeline time t into two."""
    i, src_t = clip_at(p["clips"], t)
    if i < 0:
        return False
    c = p["clips"][i]
    if src_t - c["in"] < MIN_LEN or c["out"] - src_t < MIN_LEN:
        return False
    a, b = copy.deepcopy(c), copy.deepcopy(c)
    a["out"] = src_t
    a["trans"] = 0.0
    b["in"] = src_t
    b["id"] = uuid.uuid4().hex[:8]
    p["clips"][i:i + 1] = [a, b]
    return True


def ducking_intervals(clips: list[dict]) -> list[tuple[float, float]]:
    """When clips with their own sound are playing (music dips under them)."""
    s = starts(clips)
    out = []
    for c, a in zip(clips, s):
        if c["kind"] == "video" and c.get("has_audio", True) and not c.get("mute") and c.get("volume", 1) > 0.05:
            out.append((a, a + clip_len(c)))
    merged: list[tuple[float, float]] = []
    for a, b in out:
        if merged and a - merged[-1][1] < 1.0:
            merged[-1] = (merged[-1][0], max(b, merged[-1][1]))
        else:
            merged.append((a, b))
    return merged


# ----------------------------------------------------------------- titles
def title_png(c: dict, w: int, h: int, folder: Path) -> Path:
    """A title card: the text on its background colour."""
    from . import textstyle
    style = c.get("style") or textstyle.style_from("title", color=c.get("fg", "#ffffff"))
    im = textstyle.render(c.get("text") or " ", style, w, h, bg=c.get("bg") or "#14213d")
    out = folder / f"title_{c['id']}.png"
    im.save(str(out))
    return out


def text_pngs(t: dict, W: int, H: int, folder: Path, fps: float) -> tuple[str, float, float, list[str]]:
    """Pictures for one text overlay, cropped to the text. Returns (input pattern, x, y, extra input args).
    Typewriter text becomes a short picture sequence."""
    from PySide6.QtCore import QRect
    from . import textstyle
    style = textstyle.full(t.get("style"))
    full_im = textstyle.render(t["text"], style, W, H)
    from PySide6.QtGui import QImage, QPainter
    probe_im = QImage(W, H, QImage.Format_ARGB32_Premultiplied)
    pp = QPainter(probe_im)
    area = textstyle.draw(pp, t["text"], style, W, H, opacity=0.0)
    pp.end()
    r = area.toAlignedRect().intersected(QRect(0, 0, W, H))
    if r.width() < 2 or r.height() < 2:
        r = QRect(0, 0, W, H)
    if r.width() % 2:
        r.setWidth(r.width() - 1) if r.right() >= W - 1 else r.setWidth(r.width() + 1)
    if r.height() % 2:
        r.setHeight(r.height() - 1) if r.bottom() >= H - 1 else r.setHeight(r.height() + 1)
    if style["anim_in"] == "typewriter":
        n = len(t["text"])
        cps = textstyle.typewriter_cps(style)
        for k in range(n + 1):
            textstyle.render(t["text"], style, W, H, chars=k).copy(r).save(str(folder / f"tw_{t['id']}_{k:04d}.png"))
        return (str(folder / f"tw_{t['id']}_%04d.png"), r.x(), r.y(),
                ["-framerate", f"{cps:.3f}", "-i"])
    out = folder / f"text_{t['id']}.png"
    full_im.copy(r).save(str(out))
    return str(out), r.x(), r.y(), ["-loop", "1", "-framerate", f"{fps:g}", "-t", f"{t['dur']:.3f}", "-i"]


def _atempo(sp: float) -> str:
    """Audio speed change that keeps the pitch (atempo only goes 0.5-2x per step)."""
    if abs(sp - 1.0) < 0.01:
        return ""
    parts, r = [], sp
    while r > 2.0:
        parts.append("atempo=2.0")
        r /= 2.0
    while r < 0.5:
        parts.append("atempo=0.5")
        r /= 0.5
    parts.append(f"atempo={r:.4f}")
    return ",".join(parts) + ","


# ----------------------------------------------------------------- auto features
def _ffmpeg_log(args: list[str], timeout: float = 900) -> str:
    from .proc import run_capture
    from .tools import tool
    _c, so, se = run_capture([tool("ffmpeg"), "-hide_banner", "-nostdin", *args], timeout=timeout)
    return (se or "") + (so or "")


def detect_silences(path: str, a: float, b: float, db: float = -35, min_len: float = 0.6):
    """Quiet stretches inside [a, b] of a file's sound, as (start, end) in file time."""
    import re
    log = _ffmpeg_log(["-ss", f"{a:.3f}", "-t", f"{b - a:.3f}", "-i", path, "-vn",
                       "-af", f"silencedetect=noise={db}dB:d={min_len}", "-f", "null", "-"])
    starts_ = [float(x) for x in re.findall(r"silence_start: (-?[\d.]+)", log)]
    ends = [float(x) for x in re.findall(r"silence_end: (-?[\d.]+)", log)]
    out = []
    for i, st in enumerate(starts_):
        en = ends[i] if i < len(ends) else b - a
        out.append((a + max(0.0, st), a + en))
    return out


def remove_silences(p: dict, i: int, db: float = -35, min_len: float = 0.6, keep: float = 0.15) -> int:
    """Cut the quiet bits out of clip i (jump cuts). Each kept part becomes its own clip. Returns parts."""
    c = p["clips"][i]
    if c["kind"] != "video" or not c.get("has_audio", True):
        return 0
    quiet = detect_silences(c["path"], c["in"], c["out"], db, min_len)
    parts, cur = [], float(c["in"])
    for qs, qe in quiet:
        if qs + keep - cur >= MIN_LEN:
            parts.append((cur, qs + keep))
        cur = max(cur, qe - keep)
    if c["out"] - cur >= MIN_LEN:
        parts.append((cur, float(c["out"])))
    if len(parts) <= 1 and (not parts or parts[0] == (c["in"], c["out"])):
        return 0
    new = []
    for a, b in parts:
        n = copy.deepcopy(c)
        n["id"], n["in"], n["out"], n["trans"] = uuid.uuid4().hex[:8], a, b, 0.0
        new.append(n)
    if new:
        new[-1]["trans"] = c.get("trans", 0.0)
    p["clips"][i:i + 1] = new
    return len(new)


def detect_scenes(path: str, a: float, b: float, thresh: float = 0.32) -> list[float]:
    """Times (file time) where the picture changes completely - camera cuts."""
    import re
    log = _ffmpeg_log(["-ss", f"{a:.3f}", "-t", f"{b - a:.3f}", "-i", path, "-an",
                       "-vf", f"scale=320:-2,select='gt(scene,{thresh})',showinfo", "-f", "null", "-"])
    ts = [a + float(x) for x in re.findall(r"pts_time:([\d.]+)", log)]
    out = []
    for t in ts:
        if t - a > 0.5 and b - t > 0.5 and (not out or t - out[-1] > 0.8):
            out.append(t)
    return out


def split_scenes(p: dict, i: int, thresh: float = 0.32) -> int:
    c = p["clips"][i]
    if c["kind"] != "video":
        return 0
    cuts = detect_scenes(c["path"], c["in"], c["out"], thresh)
    if not cuts:
        return 0
    bounds = [float(c["in"]), *cuts, float(c["out"])]
    new = []
    for a, b in zip(bounds, bounds[1:]):
        n = copy.deepcopy(c)
        n["id"], n["in"], n["out"], n["trans"] = uuid.uuid4().hex[:8], a, b, 0.0
        new.append(n)
    new[-1]["trans"] = c.get("trans", 0.0)
    p["clips"][i:i + 1] = new
    return len(new)


def detect_beats(path: str, a: float = 0.0, b: float | None = None) -> list[float]:
    """Beat times in a song (seconds from `a`), from the rhythm of its loudness."""
    import subprocess
    import numpy as np
    from .proc import _popen_kwargs
    from .tools import tool
    sr = 11025
    args = [tool("ffmpeg"), "-hide_banner", "-nostdin", "-ss", f"{a:.3f}"]
    if b:
        args += ["-t", f"{b - a:.3f}"]
    args += ["-i", path, "-vn", "-ac", "1", "-ar", str(sr), "-f", "f32le", "-"]
    raw = subprocess.run(args, capture_output=True, timeout=600, **_popen_kwargs()).stdout
    x = np.frombuffer(raw, np.float32)
    if len(x) < sr * 2:
        return []
    hop = 256
    n = len(x) // hop
    frames = x[:n * hop].reshape(n, hop)
    env = np.log1p(30 * np.sqrt((frames ** 2).mean(axis=1)))
    flux = np.maximum(np.diff(env, prepend=env[0]), 0)
    flux = np.convolve(flux, np.hanning(5) / np.hanning(5).sum(), "same")
    # tempo from autocorrelation (60-180 bpm), then pick the strongest beat in each beat-long window
    fps_ = sr / hop
    ac = np.correlate(flux - flux.mean(), flux - flux.mean(), "full")[len(flux) - 1:]
    lo, hi = int(fps_ * 60 / 180), int(fps_ * 60 / 60)
    if hi >= len(ac):
        return []
    period = lo + int(np.argmax(ac[lo:hi]))
    phase = int(np.argmax([flux[o::period].sum() for o in range(period)]))
    beats = []
    for k in range(phase, len(flux), period):
        w0, w1 = max(0, k - period // 6), min(len(flux), k + period // 6 + 1)
        beats.append((w0 + int(np.argmax(flux[w0:w1]))) / fps_)
    return beats


def sync_to_beats(p: dict, every: int = 0) -> int:
    """Make each cut land on a beat of the music (photos lengthen/shorten, videos trim). `every` = beats
    per photo (0 = choose automatically, about 2-4 s each)."""
    if not p.get("music") or not p["clips"]:
        return 0
    m = p["music"][0]
    beats = [m["start"] + t for t in detect_beats(m["path"], m["in"], m["out"])]
    if len(beats) < 4:
        return 0
    period = (beats[-1] - beats[0]) / (len(beats) - 1)
    if not every:
        every = max(1, int(round(3.0 / period)))
    changed = 0
    for c in p["clips"]:
        c["trans"] = min(float(c.get("trans", 0)), 0.3)      # cuts on the beat feel punchier
    for i, c in enumerate(p["clips"]):
        st = starts(p["clips"])[i]
        if c["kind"] in ("image", "title"):
            want = st + every * period
            end = min(beats, key=lambda b: abs(b - want))
            if end - st > 0.6:
                c["out"] = c["in"] + (end - st) + (c.get("trans", 0) if i < len(p["clips"]) - 1 else 0)
                changed += 1
        elif c["kind"] == "video":
            end_now = st + clip_len(c)
            cands = [b for b in beats if st + 0.8 < b <= end_now + 0.05]
            if cands:
                end = cands[-1]
                sp = float(c.get("speed", 1.0))
                c["out"] = c["in"] + (end - st) * sp
                changed += 1
    return changed


def fit_to_music(p: dict) -> bool:
    """Stretch or squeeze the photo timings so the video ends with the music."""
    if not p.get("music"):
        return False
    mlen = max(m["start"] + (m["out"] - m["in"]) for m in p["music"])
    photos = [c for c in p["clips"] if c["kind"] in ("image", "title")]
    if not photos:
        return False
    fixed = total_length(p["clips"]) - sum(clip_len(c) for c in photos)
    each = (mlen - fixed) / len(photos)
    each = max(1.0, min(each, 20.0))
    for c in photos:
        c["out"] = c["in"] + each
    return True


def apply_transition(p: dict, kind: str, dur: float) -> None:
    """The same transition between every clip (dur 0 = straight cuts)."""
    for i, c in enumerate(p["clips"]):
        c["trans_kind"] = kind
        c["trans"] = dur if i < len(p["clips"]) - 1 else 0.0


def from_clips(paths: list[str], cuts: list[list[tuple[float, float]]] | None = None, name: str = "") -> dict:
    """A project from files in order. `cuts` (optional, per file): the parts to keep, each its own clip -
    so work from Join & Split arrives with its cuts intact."""
    p = new_project()
    for k, f in enumerate(paths):
        c = make_clip(f)
        if not c:
            if mediaops.kind_of(f) == "audio":
                m = make_music(f, total_length(p["clips"]))
                if m:
                    p["music"].append(m)
            continue
        segs = cuts[k] if cuts and k < len(cuts) and cuts[k] else None
        if segs and c["kind"] == "video":
            for a, b in segs:
                n = copy.deepcopy(c)
                n["id"], n["in"], n["out"] = uuid.uuid4().hex[:8], max(0.0, a), min(c["src_dur"], b)
                if n["out"] - n["in"] >= MIN_LEN:
                    p["clips"].append(n)
        else:
            p["clips"].append(c)
    if name:
        p["name"] = name
    return normalise(p)


# ----------------------------------------------------------------- export
def _video_chain(c: dict, src: str, k: int, W: int, H: int, fps: float, settings: dict, L: float) -> list[str]:
    """Filters that turn one clip's picture into a W x H frame: speed, rotate/flip, colour, fit or fill,
    zoom and position, on a blurred / black / coloured background. src = its ffmpeg input label."""
    pre = transform_filters(c)
    sp = float(c.get("speed", 1.0)) if c["kind"] == "video" else 1.0
    if abs(sp - 1.0) > 0.01:
        pre.append(f"setpts=PTS/{sp:.4f}")
    pre += grade_filters(c.get("grade"), c.get("look", "none"))
    pre_s = ",".join(pre) + "," if pre else ""
    mode = "increase" if c.get("fit") == "fill" else "decrease"
    z = float(c.get("scale", 1.0) or 1.0)
    zoom = f",scale=trunc(iw*{z:.4f}/2)*2:trunc(ih*{z:.4f}/2)*2" if abs(z - 1) > 0.001 else ""
    px, py = float(c.get("pos_x", 0) or 0), float(c.get("pos_y", 0) or 0)
    ox, oy = f"(W-w)/2+{px * W:.1f}", f"(H-h)/2+{py * H:.1f}"
    tail = f"fps={fps:g},format=yuv420p,settb=AVTB,setpts=PTS-STARTPTS"
    bg = settings.get("bg", "blur")
    if c["kind"] == "title":
        return [f"[{src}]scale={W}:{H},setsar=1,{tail}[v{k}]"]
    if bg == "blur":
        return [f"[{src}]{pre_s}split[s{k}a][s{k}b]",
                f"[s{k}a]scale={max(16, W // 4)}:{max(16, H // 4)}:force_original_aspect_ratio=increase,"
                f"crop={max(16, W // 4)}:{max(16, H // 4)},boxblur=10:2,scale={W}:{H},setsar=1[bg{k}]",
                f"[s{k}b]scale={W}:{H}:force_original_aspect_ratio={mode}:flags=lanczos{zoom},setsar=1[fg{k}]",
                f"[bg{k}][fg{k}]overlay=x='{ox}':y='{oy}',{tail}[v{k}]"]
    col = settings.get("bg_color", "#000000") if bg == "color" else "black"
    return [f"[{src}]{pre_s}scale={W}:{H}:force_original_aspect_ratio={mode}:flags=lanczos{zoom},setsar=1[fg{k}]",
            f"color=c={col}:s={W}x{H}:r={fps:g}:d={L:.3f}[bg{k}]",
            f"[bg{k}][fg{k}]overlay=x='{ox}':y='{oy}':shortest=1,{tail}[v{k}]"]


def _target(p: dict, opts: dict) -> tuple[int, int, float]:
    W, H = canvas_size(p, int(opts.get("res") or 0) or None)
    fps = float(opts.get("fps") or p["settings"].get("fps") or 30)
    return W, H, fps


def render(p: dict, dst_folder: str, name: str, opts: dict, progress: ProgressCb, token: CancelToken) -> Path:
    """Export the project. opts: format (mp4|mov|wav), res (short side, 0 = project), fps (0 = project),
    quality (best|high|medium|small|size), size_mb, cleanup, normalize, duck, duck_level, fade_ends."""
    p = normalise(copy.deepcopy(p))
    clips = p["clips"]
    if not clips:
        raise ToolError("Add some clips to the timeline first.")
    W, H, fps = _target(p, opts)
    total = total_length(clips)
    fmt = opts.get("format", "mp4")
    audio_only = fmt == "wav"
    work = work_dir("edit")
    try:
        ins: list[str] = []
        g: list[str] = []
        idx = 0
        vlab, alab, lens = [], [], []
        for k, c in enumerate(clips):
            L = clip_len(c)
            lens.append(L)
            sp = float(c.get("speed", 1.0)) if c["kind"] == "video" else 1.0
            if c["kind"] == "video":
                ins += ["-ss", f"{float(c['in']):.3f}", "-t", f"{float(c['out']) - float(c['in']):.3f}",
                        "-i", c["path"]]
                has_a = c.get("has_audio", True) and not c.get("mute")
            else:
                if c["kind"] == "image":                 # upright (EXIF) and HEIC-safe
                    sub = work / f"img{k}"
                    sub.mkdir(exist_ok=True)
                    src = str(_photo_source(c["path"], sub, 4096)[0])
                else:
                    src = str(title_png(c, W, H, work))
                ins += ["-loop", "1", "-framerate", f"{fps:g}", "-t", f"{L:.3f}", "-i", src]
                has_a = False
            vi = idx
            idx += 1
            if not audio_only:
                g += _video_chain(c, f"{vi}:v", k, W, H, fps, p["settings"], L)
                vlab.append(f"v{k}")
            if has_a:
                vol = float(c.get("volume", 1.0))
                chain = (f"[{vi}:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,{_atempo(sp)}"
                         f"volume={vol:.3f},apad=whole_dur={L:.3f},atrim=0:{L:.3f},asetpts=PTS-STARTPTS")
                fi, fo = float(c.get("fade_in", 0) or 0), float(c.get("fade_out", 0) or 0)
                if fi > 0.01:
                    chain += f",afade=t=in:d={min(fi, L / 2):.3f}"
                if fo > 0.01:
                    chain += f",afade=t=out:st={max(0.0, L - fo):.3f}:d={min(fo, L / 2):.3f}"
                g.append(chain + f"[a{k}]")
            else:
                ins += ["-f", "lavfi", "-t", f"{L:.3f}", "-i", "anullsrc=r=48000:cl=stereo"]
                g.append(f"[{idx}:a]aformat=sample_fmts=fltp:channel_layouts=stereo,asetpts=PTS-STARTPTS[a{k}]")
                idx += 1
            alab.append(f"a{k}")
        # join: transitions where set, straight cuts elsewhere
        cv = vlab[0] if vlab else None
        ca, acc = alab[0], lens[0]
        for k in range(1, len(clips)):
            tr = min(float(clips[k - 1].get("trans", 0)), max_trans(clips, k - 1))
            nv, na = f"jv{k}", f"ja{k}"
            if tr >= 0.05:
                kind = clips[k - 1].get("trans_kind", "fade")
                if cv:
                    g.append(f"[{cv}][{vlab[k]}]xfade=transition={kind}:duration={tr:.3f}:offset={acc - tr:.3f}[{nv}]")
                g.append(f"[{ca}][{alab[k]}]acrossfade=d={tr:.3f}:c1=tri:c2=tri[{na}]")
                acc += lens[k] - tr
            else:
                if cv:
                    g.append(f"[{cv}][{vlab[k]}]concat=n=2:v=1:a=0[{nv}]")
                g.append(f"[{ca}][{alab[k]}]concat=n=2:v=0:a=1[{na}]")
                acc += lens[k]
            cv = nv if cv else None
            ca = na
        # text track: overlays with their animations
        if cv:
            for n, t in enumerate(sorted(p.get("texts", []), key=lambda x: x["start"])):
                if t["start"] >= total or not (t.get("text") or "").strip():
                    continue
                t = dict(t)
                t["dur"] = min(float(t["dur"]), total - t["start"])
                from . import textstyle
                pat, x, y, pre_in = text_pngs(t, W, H, work, fps)
                ins += [*pre_in, pat]
                mo = textstyle.ffmpeg_motion(t.get("style"), t["start"], t["dur"])
                chain = f"[{idx}:v]format=rgba"
                if pre_in[0] == "-framerate":                   # typewriter: hold the last picture
                    chain += f",tpad=stop_mode=clone:stop_duration={t['dur'] + 1:.3f},fps={fps:g}," \
                             f"trim=duration={t['dur']:.3f}"
                chain += f",setpts=PTS-STARTPTS+{t['start']:.3f}/TB"
                for f_ in mo["filters"]:
                    chain += "," + f_
                if mo["scale"]:
                    chain += f",scale=w='trunc(iw*{mo['scale']}/2)*2':h='trunc(ih*{mo['scale']}/2)*2':eval=frame"
                g.append(chain + f"[tx{n}]")
                cx = f"{x:.1f}"
                cy = f"{y:.1f}"
                if mo["scale"]:                                  # keep popping text centred on itself
                    probe_w = f"{x:.1f}+({_png_w(pat):d}-w)/2"
                    probe_h = f"{y:.1f}+({_png_h(pat):d}-h)/2"
                    cx, cy = probe_w, probe_h
                g.append(f"[{cv}][tx{n}]overlay=x='{cx}+{mo['dx']}':y='{cy}+{mo['dy']}':eof_action=pass:"
                         f"enable='between(t,{t['start']:.3f},{t['start'] + t['dur']:.3f})'[tv{n}]")
                cv = f"tv{n}"
                idx += 1
        if opts.get("fade_ends", True) and total > 2:
            if cv:
                g.append(f"[{cv}]fade=t=in:st=0:d=0.6,fade=t=out:st={total - 0.8:.3f}:d=0.8[vf]")
                cv = "vf"
            g.append(f"[{ca}]afade=t=in:st=0:d=0.4,afade=t=out:st={total - 0.8:.3f}:d=0.8[af]")
            ca = "af"
        if opts.get("cleanup"):                  # Audio Cleanup's filters, on the clips' own sound
            cf = mediaops.cleanup_filters({"noise": "light", "rumble": True, "speech": True, "normalize": False},
                                          audio_only=False)
            if cf:
                g.append(f"[{ca}]{','.join(cf)}[clean]")
                ca = "clean"
        mix = p.get("mix") or {}
        solo = any((mix.get(k) or {}).get("solo") for k in ("clips", "music"))
        bus = _bus_chain(mix.get("clips"), solo)
        if bus:
            g.append(f"[{ca}]{bus}[cbus]")
            ca = "cbus"
        mus = []
        duck = ducking_intervals(clips) if opts.get("duck", True) else []
        for m_i, m in enumerate(p.get("music", [])):
            start = float(m.get("start", 0))
            if start >= total or m.get("mute"):
                continue
            ln = min(float(m["out"]) - float(m["in"]), total - start)
            if ln <= 0.1:
                continue
            ins += ["-ss", f"{float(m['in']):.3f}", "-t", f"{ln:.3f}", "-i", m["path"]]
            fi = min(float(m.get("fade_in", m.get("fade", 1.5))), ln / 3)
            fo = min(float(m.get("fade_out", m.get("fade", 1.5))), ln / 3)
            chain = (f"[{idx}:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,"
                     f"volume={float(m.get('volume', 0.8)):.3f},asetpts=PTS-STARTPTS")
            if fi > 0.05:
                chain += f",afade=t=in:d={fi:.2f}"
            if fo > 0.05:
                chain += f",afade=t=out:st={ln - fo:.2f}:d={fo:.2f}"
            chain += f",adelay={int(start * 1000)}|{int(start * 1000)}"
            if duck and m.get("duck", True):
                expr = mediaops._duck_expr(duck, float(opts.get("duck_level", 0.25)))
                chain += f",volume='{expr}':eval=frame"
            g.append(chain + f"[m{m_i}]")
            mus.append(f"m{m_i}")
            idx += 1
        if mus:
            mb = _bus_chain(mix.get("music"), solo)
            if len(mus) > 1:
                g.append("".join(f"[{m}]" for m in mus) + f"amix=inputs={len(mus)}:normalize=0:duration=longest"
                         f"{',' + mb if mb else ''}[mbus]")
            else:
                g.append(f"[{mus[0]}]{mb or 'anull'}[mbus]")
            g.append(f"[{ca}][mbus]amix=inputs=2:duration=first:normalize=0[mix]")
            ca = "mix"
        master = mix.get("master") or {}
        mvol = float(master.get("db", 0) or 0)
        tail = []
        if abs(mvol) > 0.05:
            tail.append(f"volume={mvol:.2f}dB")
        if opts.get("normalize", True):
            lufs = float(master.get("lufs", -16) or -16)
            tail.append(f"loudnorm=I={lufs:g}:TP=-1.5:LRA=11,aresample=48000")
        if master.get("limiter", True):
            tail.append("alimiter=limit=0.95:level=disabled")
        if tail:
            g.append(f"[{ca}]{','.join(tail)}[afin]")
            ca = "afin"
        rng = opts.get("range")
        if rng and rng[1] - rng[0] > 0.2:                    # export only the In-Out range
            a, b = max(0.0, float(rng[0])), min(total, float(rng[1]))
            if cv:
                g.append(f"[{cv}]trim=start={a:.3f}:end={b:.3f},setpts=PTS-STARTPTS[vr]")
                cv = "vr"
            g.append(f"[{ca}]atrim=start={a:.3f}:end={b:.3f},asetpts=PTS-STARTPTS[ar]")
            ca = "ar"
            total = b - a
        script = work / "edit.txt"
        if audio_only:
            script.write_text(";".join(g), encoding="utf-8")
            dst = out_path(dst_folder, name or "My video", "wav")
            tmp = _tmp_for(dst)
            run_ffmpeg(lambda e: [*_ff(), *ins, *fc_args(script), "-map", f"[{ca}]", "-c:a", "pcm_s24le",
                                  "-ar", "48000", "-t", f"{total:.3f}", "-f", "wav"],
                       tmp, total, progress, token, "Exporting", video=False)
            return _finish(tmp, dst)
        dst = out_path(dst_folder, name or "My video", fmt)
        tmp = _tmp_for(dst)
        q = opts.get("quality", "high")
        bitrate = None
        if q == "size":
            mb = max(1.0, float(opts.get("size_mb") or 25))
            bitrate = max(150_000, int(mb * 8_000_000 * 0.96 / max(1.0, total)) - 192_000)

        def build(enc):
            pix, vargs = vcodec_args(enc, crf=QUALITY_CRF.get(q, 18), bitrate=bitrate)
            if opts.get("codec") == "h265":
                pix = "format=yuv420p"
                vargs = ["-c:v", "libx265", "-preset", "medium", "-tag:v", "hvc1"] + \
                    (["-b:v", str(bitrate)] if bitrate else ["-crf", str(QUALITY_CRF.get(q, 18) + 4)])
            script.write_text(";".join(g) + f";[{cv}]{pix}[vout]", encoding="utf-8")
            return [*_ff(), *ins, *fc_args(script), "-map", "[vout]", "-map", f"[{ca}]", *vargs,
                    "-c:a", "aac", "-b:a", "256k" if q in ("best", "high") else "160k",
                    "-t", f"{total:.3f}", "-r", f"{fps:g}", "-movflags", "+faststart",
                    "-f", "mov" if fmt == "mov" else "mp4"]

        run_ffmpeg(build, tmp, total, progress, token, "Exporting")
        return _finish(tmp, dst)
    finally:
        import shutil
        shutil.rmtree(work, ignore_errors=True)


def _bus_chain(b: dict | None, solo: bool) -> str:
    """A mixer track (Audio page): volume in dB, mute/solo, 3-band EQ, compressor, voice clean-up."""
    b = b or {}
    if b.get("mute") or (solo and not b.get("solo")):
        return "volume=0"
    f = []
    if b.get("clean"):
        f += mediaops.cleanup_filters({"noise": "light", "rumble": True, "speech": True, "normalize": False},
                                      audio_only=False)
    lo, mid, hi = (float(b.get(k, 0) or 0) for k in ("eq_low", "eq_mid", "eq_high"))
    if abs(lo) > 0.1:
        f.append(f"bass=g={lo:.1f}:f=120")
    if abs(mid) > 0.1:
        f.append(f"equalizer=f=1200:t=q:w=1:g={mid:.1f}")
    if abs(hi) > 0.1:
        f.append(f"treble=g={hi:.1f}:f=7000")
    if b.get("comp"):
        f.append("acompressor=threshold=-18dB:ratio=3:attack=10:release=200:makeup=2")
    db = float(b.get("db", 0) or 0)
    if abs(db) > 0.05:
        f.append(f"volume={db:.2f}dB")
    return ",".join(f)


def measure_loudness(p: dict, progress, token) -> dict:
    """Integrated loudness (LUFS), loudness range and true peak of the finished mix."""
    import re
    import shutil
    folder = work_dir("loud")
    try:
        opts = {"format": "wav", "normalize": True, "duck": True, "fade_ends": True}
        wav = render(p, str(folder), "mix", opts, progress, token)
        log = _ffmpeg_log(["-i", str(wav), "-af", "ebur128=peak=true", "-f", "null", "-"])
        tail = log[log.rfind("Summary:"):]
        num = lambda pat: float(re.search(pat, tail).group(1)) if re.search(pat, tail) else None   # noqa: E731
        return {"lufs": num(r"I:\s+(-?[\d.]+) LUFS"), "lra": num(r"LRA:\s+(-?[\d.]+) LU"),
                "peak": num(r"Peak:\s+(-?[\d.]+) dBFS")}
    finally:
        shutil.rmtree(folder, ignore_errors=True)


# ----------------------------------------------------------------- photo page
PHOTO_RATIOS = [("", "As shot"), ("1:1", "1:1 square"), ("4:5", "4:5 portrait"), ("2:3", "2:3"), ("3:2", "3:2"),
                ("4:3", "4:3"), ("16:9", "16:9"), ("9:16", "9:16")]
PHOTO_FORMATS = [("jpg", "JPEG"), ("png", "PNG"), ("tif", "TIFF"), ("webp", "WebP")]


def _photo_source(path: str, folder: Path, max_side: int | None) -> tuple[Path, int, int]:
    """The photo upright (EXIF orientation applied, HEIC opened) as a PNG ffmpeg can read."""
    im = mediaops._open_image(path)
    if isinstance(im, tuple):
        im = im[0]
    from PIL import ImageOps
    im = ImageOps.exif_transpose(im).convert("RGB")
    if max_side and max(im.size) > max_side:
        im.thumbnail((max_side, max_side))
    out = folder / "src.png"
    im.save(out, compress_level=1)
    return out, im.size[0], im.size[1]


def photo_render(path: str, edit: dict | None, out: Path, max_side: int | None = None, fmt: str = "jpg",
                 quality: int = 92) -> Path:
    """A photo with its Photo page edits (crop, straighten, flip, colour, effects) saved as fmt."""
    edit = edit or {}
    folder = work_dir("photo")
    try:
        src, w, h = _photo_source(path, folder, max_side)
        f = transform_filters(edit) + grade_filters(edit.get("grade"), edit.get("look", "none"))
        f.append("format=rgb24")
        args = ["-y", "-i", str(src), "-vf", ",".join(f), "-frames:v", "1"]
        if fmt == "jpg":
            args += ["-q:v", str(max(1, min(31, int(round(31 - quality * 0.3)))))]
        elif fmt == "webp":
            args += ["-quality", str(quality)]
        out = out.with_suffix("." + fmt)
        _ffmpeg_log(args + [str(out)], timeout=120)
        if not out.exists() or out.stat().st_size == 0:
            raise ToolError("Couldn't save that photo.")
        return out
    finally:
        import shutil
        shutil.rmtree(folder, ignore_errors=True)


def ratio_crop(w: int, h: int, ratio: str) -> dict:
    """Centred crop (fractions of each side) that gives the image the chosen shape."""
    if not ratio:
        return {"l": 0.0, "r": 0.0, "t": 0.0, "b": 0.0}
    a, b = (float(x) for x in ratio.split(":"))
    want = a / b
    have = w / max(1, h)
    if have > want:
        cut = (1 - want / have) / 2
        return {"l": cut, "r": cut, "t": 0.0, "b": 0.0}
    cut = (1 - have / want) / 2
    return {"l": 0.0, "r": 0.0, "t": cut, "b": cut}


def _png_w(pattern: str) -> int:
    return _png_size(pattern)[0]


def _png_h(pattern: str) -> int:
    return _png_size(pattern)[1]


def _png_size(pattern: str) -> tuple[int, int]:
    from PySide6.QtGui import QImageReader
    f = pattern.replace("%04d", "0000")
    sz = QImageReader(f).size()
    return sz.width(), sz.height()


def preview_frame(p: dict, t: float, out: Path, height: int = 540) -> bool:
    """One finished frame at timeline time t (colour, zoom, background - not text, the viewer draws that)."""
    clips = p["clips"]
    i, src_t = clip_at(clips, t)
    if i < 0:
        return False
    c = clips[i]
    aw, ah = SHAPES.get(p["settings"].get("aspect", "16:9"), (16, 9))
    W, H = canvas_size(p, height if aw >= ah else int(height * aw / ah) // 2 * 2)
    work = work_dir("pv")
    try:
        if c["kind"] == "video":
            ins = ["-ss", f"{max(0.0, src_t):.3f}", "-i", c["path"]]
        else:
            src = str(_photo_source(c["path"], work, 2400)[0]) if c["kind"] == "image" else \
                str(title_png(c, W, H, work))
            ins = ["-loop", "1", "-t", "1", "-i", src]
        cc = dict(c)
        cc["speed"] = 1.0
        g = _video_chain(cc, "0:v", 0, W, H, 25, p["settings"], 1.0)
        script = work / "pv.txt"
        script.write_text(";".join(g), encoding="utf-8")
        _ffmpeg_log(["-y", *ins, *fc_args(script), "-map", "[v0]", "-frames:v", "1", "-q:v", "3", str(out)],
                    timeout=60)
        return out.exists() and out.stat().st_size > 0
    finally:
        import shutil
        shutil.rmtree(work, ignore_errors=True)


def waveform(path: str, a: float, b: float, points: int = 400) -> list[float]:
    """Loudness peaks (0..1) across [a, b] of a file, for drawing the music track."""
    import subprocess
    import numpy as np
    from .proc import _popen_kwargs
    from .tools import tool
    sr = 2000
    raw = subprocess.run([tool("ffmpeg"), "-hide_banner", "-nostdin", "-ss", f"{a:.3f}", "-t", f"{b - a:.3f}",
                          "-i", path, "-vn", "-ac", "1", "-ar", str(sr), "-f", "f32le", "-"],
                         capture_output=True, timeout=300, **_popen_kwargs()).stdout
    x = np.abs(np.frombuffer(raw, np.float32))
    if len(x) < points:
        return []
    n = len(x) // points
    pk = x[:n * points].reshape(points, n).max(axis=1)
    m = float(pk.max()) or 1.0
    return [round(float(v) / m, 3) for v in pk]


# ----------------------------------------------------------------- bringing work in from other tools
def from_slideshow(items: list[dict], music: list[str], hold: float, xf: float, title: str = "") -> dict:
    """A Slideshow Maker project as an editable timeline."""
    p = new_project()
    if title.strip():
        t = make_title(title.strip())
        t["out"] = hold + xf
        t["trans"] = xf
        p["clips"].append(t)
    for it in items:
        c = make_clip(it["path"])
        if not c:
            continue
        if c["kind"] == "image":
            c["out"] = hold + xf
        c["trans"] = xf
        p["clips"].append(c)
    if p["clips"]:
        p["clips"][-1]["trans"] = 0.0
    t = 0.0
    for m in music:
        mm = make_music(m, t)
        if mm:
            p["music"].append(mm)
            t += mm["out"] - mm["in"]
    p["name"] = title.strip().split("\n")[0] if title.strip() else "Slideshow"
    return normalise(p)


def extract_part(c: dict, _dst_folder: str | None = None, token: CancelToken | None = None) -> str:
    """Cut just the used part of a trimmed clip into its own file (so another tool gets what you see)."""
    folder = data_dir() / "editor_parts"
    folder.mkdir(parents=True, exist_ok=True)
    src = Path(c["path"])
    out = folder / f"{src.stem} ({c['in']:.1f}-{c['out']:.1f}s){src.suffix if src.suffix.lower() in ('.mp4', '.mov', '.mkv') else '.mp4'}"
    if out.exists() and out.stat().st_size > 0:
        return str(out)
    pix, vc = vcodec_args(None, 16)
    tmp = _tmp_for(out)
    args = ["-y", "-ss", f"{c['in']:.3f}", "-i", str(src), "-t", f"{c['out'] - c['in']:.3f}", "-map", "0:v:0",
            "-map", "0:a?", "-vf", pix, *vc, "-c:a", "aac", "-b:a", "256k", "-movflags", "+faststart", str(tmp)]
    _ffmpeg_log(args)
    if not tmp.exists() or tmp.stat().st_size == 0:
        raise ToolError("Couldn't cut that clip out.")
    tmp.replace(out)
    return str(out)
