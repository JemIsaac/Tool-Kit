"""Polished screen recordings: smooth zooms that follow your clicks, click highlights, and an optional
framed look (rounded corners, soft shadow, background) - all made on this PC with ffmpeg.

How it works
  1. While recording, ClickTracker notes where the mouse is and when you click (Windows only, local only).
  2. Afterwards, plan_zooms() groups clicks into moments worth zooming into.
  3. render() turns the plain recording into the polished one: smooth ease-in/out zooms (scale + crop,
     evaluated per frame), a soft ring at each click, and the framed look if chosen.
The plain recording and click log are kept for a few days, so the polish can be redone with other settings.
"""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path

from .paths import IS_WIN, cache_dir

ZOOMS = {"off": 1.0, "gentle": 1.5, "strong": 2.0}
FRAMES = {                       # background colours (top, bottom) for the framed look
    "none": None,
    "blue": ((54, 104, 196), (24, 50, 112)),
    "dark": ((38, 42, 52), (14, 16, 20)),
    "light": ((236, 239, 244), (206, 212, 222)),
    "sunset": ((246, 136, 92), (120, 70, 160)),
}


# ----------------------------------------------------------------- 1. click tracking (Windows)
class ClickTracker:
    """Polls the mouse ~60 times a second on a background thread. Coordinates are stored relative to the
    recorded monitor, 0..1, so they line up with the video whatever its size."""

    def __init__(self, monitor: tuple[int, int, int, int]) -> None:
        self.mx, self.my, self.mw, self.mh = monitor
        self.clicks: list[list[float]] = []
        self.moves: list[list[float]] = []
        self._stop = threading.Event()
        self.t0 = time.time()
        self.t1 = None
        self._th = threading.Thread(target=self._run, daemon=True)

    def start(self) -> "ClickTracker":
        self.t0 = time.time()
        if IS_WIN:
            self._th.start()
        return self

    def _norm(self, x: int, y: int) -> tuple[float, float] | None:
        nx, ny = (x - self.mx) / max(1, self.mw), (y - self.my) / max(1, self.mh)
        if -0.02 <= nx <= 1.02 and -0.02 <= ny <= 1.02:        # only clicks on the recorded screen
            return min(max(nx, 0.0), 1.0), min(max(ny, 0.0), 1.0)
        return None

    def _run(self) -> None:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        pt = wintypes.POINT()
        down = {0x01: False, 0x02: False}
        last_move = 0.0
        while not self._stop.is_set():
            t = time.time() - self.t0
            if user32.GetCursorPos(ctypes.byref(pt)):
                p = self._norm(pt.x, pt.y)
                if p and t - last_move >= 1 / 30:
                    self.moves.append([round(t, 3), round(p[0], 4), round(p[1], 4)])
                    last_move = t
                for vk in down:
                    now = bool(user32.GetAsyncKeyState(vk) & 0x8000)
                    if now and not down[vk] and p:
                        self.clicks.append([round(t, 3), round(p[0], 4), round(p[1], 4)])
                    down[vk] = now
            time.sleep(1 / 60)

    def stop(self) -> None:
        self.t1 = time.time()
        self._stop.set()
        if self._th.is_alive():
            self._th.join(timeout=1)

    def save(self, path: Path) -> None:
        path.write_text(json.dumps({"clicks": self.clicks, "moves": self.moves,
                                    "span": (self.t1 or time.time()) - self.t0}), encoding="utf-8")


def monitor_rect_for(point: tuple[int, int]) -> tuple[int, int, int, int] | None:
    """Physical-pixel rectangle of the monitor containing a point (Windows)."""
    if not IS_WIN:
        return None
    try:
        import ctypes
        from ctypes import wintypes

        class MONITORINFO(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                        ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]
        user32 = ctypes.windll.user32
        user32.MonitorFromPoint.restype = wintypes.HMONITOR
        hmon = user32.MonitorFromPoint(wintypes.POINT(int(point[0]), int(point[1])), 2)
        mi = MONITORINFO()
        mi.cbSize = ctypes.sizeof(MONITORINFO)
        if not user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
            return None
        r = mi.rcMonitor
        return r.left, r.top, r.right - r.left, r.bottom - r.top
    except Exception:
        return None


# ----------------------------------------------------------------- 2. planning the zooms
def load_moves(path: Path, video_dur: float) -> list[tuple[float, float, float]]:
    """Mouse positions as (video time, x, y), lined up with the video's clock."""
    try:
        d = json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return []
    off = max(0.0, float(d.get("span", video_dur)) - video_dur)
    return [(t - off, x, y) for t, x, y in d.get("moves", []) if 0 <= t - off <= video_dur + 0.5]


def load_session(path: Path, video_dur: float) -> list[tuple[float, float, float]]:
    """Clicks as (video time, x 0..1, y 0..1). Lines the click clock up with the video's clock."""
    try:
        d = json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return []
    off = max(0.0, float(d.get("span", video_dur)) - video_dur)   # recording started a moment after tracking
    out = []
    for t, x, y in d.get("clicks", []):
        tv = t - off
        if 0 <= tv <= video_dur:
            out.append((tv, x, y))
    # merge double-clicks / rapid clicks in the same spot
    merged: list[tuple[float, float, float]] = []
    for c in sorted(out):
        if merged and c[0] - merged[-1][0] < 0.35 and abs(c[1] - merged[-1][1]) < 0.02 \
                and abs(c[2] - merged[-1][2]) < 0.02:
            continue
        merged.append(c)
    return merged[:400]


def plan_zooms(clicks, dur: float, gap: float = 3.0, lead: float = 0.6, hold: float = 1.8):
    """Group clicks into zoom 'moments': [(start, end, [clicks...])]."""
    segs = []
    for c in clicks:
        if segs and c[0] - segs[-1][2][-1][0] <= gap:
            segs[-1][2].append(c)
            segs[-1][1] = min(dur, c[0] + hold)
        else:
            segs.append([max(0.0, c[0] - lead), min(dur, c[0] + hold), [c]])
    out = []
    for s in segs:                                     # join moments that almost touch
        if out and s[0] - out[-1][1] < 1.2:
            out[-1][1] = s[1]
            out[-1][2] += s[2]
        else:
            out.append(s)
    return [(a, b, cs) for a, b, cs in out if b - a >= 1.2]


# ----------------------------------------------------------------- 2b. the camera
def _spring(x, v, target, omega, dt):
    """Critically damped spring: glides to the target with no overshoot or wobble."""
    a = omega * omega * (target - x) - 2 * omega * v
    v = v + a * dt
    return x + v * dt, v


def _smooth(x, sigma_frames: float):
    """Zero-lag Gaussian smoothing (looks ahead as well as behind: we know the whole recording)."""
    import numpy as np
    if sigma_frames < 0.5:
        return np.asarray(x, float)
    r = int(sigma_frames * 3)
    k = np.exp(-0.5 * (np.arange(-r, r + 1) / sigma_frames) ** 2)
    k /= k.sum()
    return np.convolve(np.pad(np.asarray(x, float), r, mode="edge"), k, mode="valid")


def _min_filter(x, r: int):
    import numpy as np
    x = np.asarray(x, float)
    p = np.pad(x, r, mode="edge")
    return np.min(np.lib.stride_tricks.sliding_window_view(p, 2 * r + 1), axis=1)


def simulate(clicks, moves, dur: float, fps: float, zoom: float):
    """Where the virtual camera is on every frame: zoom, and the centre of the view (0..1).

    Planned with hindsight (the whole recording is known), like a camera operator who's seen the take:
      - zoom in around bursts of clicks, out again when you're done (smooth S-curves, no snapping);
      - follow the mouse with a 'dead zone', so small movements don't move the camera at all;
      - start big moves a little early and spread them out, so nothing ever jolts;
      - if the mouse leaps further than a smooth pan can follow, ease the zoom out so it stays in view."""
    import numpy as np
    n = max(1, int(round(dur * fps)))
    t = np.arange(n) / fps
    pts = sorted(moves) if len(moves) >= 2 else sorted(clicks)
    if pts:
        pt, px, py = (np.array(c, float) for c in zip(*pts))
        cur_x, cur_y = np.interp(t, pt, px), np.interp(t, pt, py)
    else:
        cur_x, cur_y = np.full(n, 0.5), np.full(n, 0.5)
    want = np.ones(n)
    if zoom > 1.0:
        for a, b, _cs in plan_zooms(clicks, dur, gap=3.0, lead=0.6, hold=1.6):
            want[(t >= a) & (t <= b)] = zoom
    # 1) where the camera would like to look: follow the pointer through a dead zone
    tx, ty = np.empty(n), np.empty(n)
    ax, ay = cur_x[0], cur_y[0]
    for i in range(n):
        hw = 0.5 / want[i]
        if want[i] > 1.0 and (i == 0 or want[i - 1] <= 1.0):
            ax, ay = cur_x[i], cur_y[i]            # a new zoom: aim at the pointer
        if abs(cur_x[i] - ax) > hw * 0.45:
            ax = cur_x[i] - np.sign(cur_x[i] - ax) * hw * 0.3
        if abs(cur_y[i] - ay) > hw * 0.45:
            ay = cur_y[i] - np.sign(cur_y[i] - ay) * hw * 0.3
        tx[i], ty[i] = ax, ay
    # 2) glide: smooth everything with look-ahead (S-curves for zoom, gentle pans)
    Z = np.exp(_smooth(np.log(want), 0.28 * fps))
    CX, CY = _smooth(tx, 0.32 * fps), _smooth(ty, 0.32 * fps)
    # 3) never lose the pointer: where it would leave the view, ease the zoom out a little (smoothly)
    for _ in range(3):
        d = np.maximum(np.abs(cur_x - CX), np.abs(cur_y - CY))
        cap = np.clip(0.44 / np.maximum(d, 1e-3), 1.0, max(zoom, 1.0))
        cap = _smooth(_min_filter(cap, int(0.35 * fps)), 0.15 * fps)
        Z = np.minimum(Z, np.maximum(cap, 1.0))
    # 4) keep the view on the screen (and the pointer inside it, as a last resort)
    hw = 0.5 / Z
    CX = np.clip(CX, hw, 1 - hw)
    CY = np.clip(CY, hw, 1 - hw)
    CX = _smooth(CX, 0.08 * fps)                    # round off any corner the edge clamp made
    CY = _smooth(CY, 0.08 * fps)
    CX = np.clip(np.clip(CX, cur_x - hw * 0.95, cur_x + hw * 0.95), hw, 1 - hw)
    CY = np.clip(np.clip(CY, cur_y - hw * 0.95, cur_y + hw * 0.95), hw, 1 - hw)
    return Z, CX, CY


def curve_expr(vals, knot: int, var: str = "in", tol: float = 0.01) -> str:
    """A per-frame value as a smooth ffmpeg expression in the frame number.

    Cubic (Catmull-Rom) pieces between knots every `knot` frames give continuous speed, so motion is
    perfectly smooth. The pieces are arranged as a balanced if/else tree, so on each frame ffmpeg only makes
    ~log2(pieces) comparisons and evaluates ONE small polynomial (not thousands) - fast even for an hour-long
    recording. Flat stretches collapse into a single constant."""
    import numpy as np
    vals = np.asarray(vals, dtype=float)
    n = len(vals)
    ks = list(range(0, n, knot))
    if ks[-1] != n - 1:
        ks.append(n - 1)
    kv = vals[ks]
    pieces = []                                   # (first frame, expression valid from there on)
    for j in range(len(ks) - 1):
        a, b = ks[j], ks[j + 1]
        seg = vals[a:b + 1]
        if np.ptp(seg) < tol:
            e = f"{float(seg.mean()):.3f}"
        else:
            L = b - a
            p0, p1 = kv[j], kv[j + 1]
            m0 = (kv[j + 1] - kv[j - 1]) / (ks[j + 1] - ks[j - 1]) * L if j > 0 else (p1 - p0)
            m1 = (kv[j + 2] - kv[j]) / (ks[j + 2] - ks[j]) * L if j + 2 < len(ks) else (p1 - p0)
            c2 = -3 * p0 + 3 * p1 - 2 * m0 - m1
            c3 = 2 * p0 - 2 * p1 + m0 + m1
            e = (f"(st(0,({var}-{a})/{L});{p0:.3f}+ld(0)*({m0:.4f}+ld(0)*({c2:.4f}+ld(0)*{c3:.4f})))")
        if pieces and pieces[-1][1] == e and not e.startswith("("):
            continue                              # same constant as before: extend it
        pieces.append((a, e))

    def tree(lo: int, hi: int) -> str:            # pieces[lo:hi]
        if hi - lo == 1:
            return pieces[lo][1]
        mid = (lo + hi) // 2
        return f"if(lt({var},{pieces[mid][0]}),{tree(lo, mid)},{tree(mid, hi)})"

    return tree(0, len(pieces))


def active_ranges(mask, fps: float, pad: int = 2) -> str:
    """An ffmpeg 'enable' expression that is true only on the frames where `mask` is set (plus a little
    padding), so expensive filters are skipped when they'd change nothing."""
    import numpy as np
    m = np.asarray(mask, bool)
    if not m.any():
        return "0"
    idx = np.flatnonzero(m)
    ranges, start, prev = [], idx[0], idx[0]
    for i in idx[1:]:
        if i > prev + 1 + 2 * pad:
            ranges.append((start, prev))
            start = i
        prev = i
    ranges.append((start, prev))
    return "+".join(f"between(t,{max(0, a - pad) / fps:.4f},{(b + pad) / fps:.4f})" for a, b in ranges)


def window_corners(Z, CX, CY, fps: float, w: int, h: int, iw: int, ih: int, intro: bool = True):
    """The framed window's corners each frame: a gentle 3-D lean in the direction the camera is moving,
    plus a perspective swing-in at the start. Returns 8 arrays (x0,y0,x1,y1,x2,y2,x3,y3) for the corners of
    the whole canvas, as the perspective filter needs (it maps the canvas, so we map our window through)."""
    import numpy as np
    n = len(Z)
    vx = np.gradient(CX) * fps * Z                 # how fast the view is panning (screens per second)
    vy = np.gradient(CY) * fps * Z
    k = max(1, int(fps * 0.25))                    # smooth the lean so it never twitches
    ker = np.ones(k) / k
    vx, vy = np.convolve(vx, ker, "same"), np.convolve(vy, ker, "same")
    yaw = np.clip(vx * 0.10, -0.09, 0.09)
    pitch = np.clip(-vy * 0.10, -0.07, 0.07)
    scale = np.ones(n)
    if intro:
        tt = np.arange(n) / fps
        u = np.clip(tt / 1.1, 0, 1)
        e = 1 - (1 - u) ** 3                       # ease-out
        yaw = yaw + (1 - e) * 0.28
        pitch = pitch + (1 - e) * 0.10
        scale = 0.90 + 0.10 * e
    f = 2.2 * w                                     # camera distance (bigger = flatter)
    out = [np.empty(n) for _ in range(8)]
    sx0, sy0 = (w - iw) / 2, (h - ih) / 2          # window position on the canvas
    canvas = [(0, 0), (w, 0), (0, h), (w, h)]
    for i in range(n):
        # project the window's corners
        dst = []
        for qx, qy in ((-iw / 2, -ih / 2), (iw / 2, -ih / 2), (-iw / 2, ih / 2), (iw / 2, ih / 2)):
            qx, qy = qx * scale[i], qy * scale[i]
            cyw, syw, cp, sp = np.cos(yaw[i]), np.sin(yaw[i]), np.cos(pitch[i]), np.sin(pitch[i])
            x1, z1 = qx * cyw, -qx * syw            # turn left/right
            y2, z2 = qy * cp - z1 * sp, qy * sp + z1 * cp   # tilt up/down
            d = f / (f + z2)
            dst.append((w / 2 + x1 * d, h / 2 + y2 * d))
        src = [(sx0, sy0), (sx0 + iw, sy0), (sx0, sy0 + ih), (sx0 + iw, sy0 + ih)]
        H = _homography(src, dst)
        for c, (px, py) in enumerate(canvas):
            X = H[0][0] * px + H[0][1] * py + H[0][2]
            Y = H[1][0] * px + H[1][1] * py + H[1][2]
            W_ = H[2][0] * px + H[2][1] * py + H[2][2]
            out[2 * c][i], out[2 * c + 1][i] = X / W_, Y / W_
    return out


def _homography(src, dst):
    import numpy as np
    A, b = [], []
    for (x, y), (u, v) in zip(src, dst):
        A.append([x, y, 1, 0, 0, 0, -u * x, -u * y]); b.append(u)
        A.append([0, 0, 0, x, y, 1, -v * x, -v * y]); b.append(v)
    hvec = np.linalg.solve(np.array(A, float), np.array(b, float))
    return [[hvec[0], hvec[1], hvec[2]], [hvec[3], hvec[4], hvec[5]], [hvec[6], hvec[7], 1.0]]


def ripple_expr(clicks, w: int, h: int, size: int, show: float = 0.45) -> tuple[str, str, str]:
    """overlay x/y/enable expressions that put the click ring on each click for a moment."""
    if not clicks:
        return "-9999", "-9999", "0"
    x = y = "-9999"
    for t, cx, cy in reversed(clicks):
        cond = f"between(t,{t:.3f},{t + show:.3f})"
        x = f"if({cond},{int(cx * w - size / 2)},{x})"
        y = f"if({cond},{int(cy * h - size / 2)},{y})"
    enable = "+".join(f"between(t,{t:.3f},{t + show:.3f})" for t, _x, _y in clicks)
    return x, y, enable


# ----------------------------------------------------------------- 3. pictures used by the render
def _ring_png(path: Path, size: int) -> None:
    from PIL import Image, ImageDraw, ImageFilter
    s = size * 4
    im = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.ellipse((s * 0.08, s * 0.08, s * 0.92, s * 0.92), fill=(76, 141, 255, 70))
    d.ellipse((s * 0.08, s * 0.08, s * 0.92, s * 0.92), outline=(255, 255, 255, 235), width=int(s * 0.06))
    im = im.filter(ImageFilter.GaussianBlur(s * 0.006)).resize((size, size), Image.LANCZOS)
    im.save(path)


def _frame_pngs(folder: Path, w: int, h: int, iw: int, ih: int, colours) -> tuple[Path, Path]:
    """Background (gradient + soft shadow) and the rounded-corner mask for the framed look."""
    from PIL import Image, ImageDraw, ImageFilter
    top, bot = colours
    grad = Image.new("RGB", (1, 256))
    for i in range(256):
        f = i / 255
        grad.putpixel((0, i), tuple(int(top[c] + (bot[c] - top[c]) * f) for c in range(3)))
    bg = grad.resize((w, h), Image.BILINEAR)
    r = max(8, int(h * 0.022))
    x0, y0 = (w - iw) // 2, (h - ih) // 2
    shadow = Image.new("L", (w, h), 0)
    ImageDraw.Draw(shadow).rounded_rectangle((x0, y0 + int(h * 0.012), x0 + iw, y0 + ih + int(h * 0.012)), r,
                                             fill=150)
    shadow = shadow.filter(ImageFilter.GaussianBlur(h * 0.022))
    bg = Image.composite(Image.new("RGB", (w, h), (0, 0, 0)), bg, shadow)
    bgp = folder / "bg.png"
    bg.save(bgp)
    mask = Image.new("L", (iw, ih), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, iw - 1, ih - 1), r, fill=255)
    mp = folder / "mask.png"
    mask.save(mp)
    return bgp, mp


# ----------------------------------------------------------------- 4. render
OUTPUTS = {"same": 0, "1440": 1440, "2160": 2160}     # export height ("same" = the screen's own size)


def render(raw: Path, session: Path, dst: Path, zoom: str, frame: str, progress, token,
           out_size: str = "same") -> Path:
    """Make the polished video. The camera is planned for the whole recording at once (so motion is
    continuous), then the video is rendered in short chunks - several at a time on multi-core PCs - and the
    chunks are joined without re-encoding. Short chunks keep ffmpeg's per-frame work tiny."""
    import os
    import shutil
    from concurrent.futures import ThreadPoolExecutor
    import numpy as np
    from . import engine, mediaops
    from .proc import Cancelled, ToolError
    info = engine.probe(raw)
    dur, w, h = info["duration"] or 0, info["width"] or 1920, info["height"] or 1080
    if dur <= 0:
        raise ToolError("Couldn't read the recording's length.")
    src_h = h
    target = OUTPUTS.get(out_size, 0)
    if target and target > h:                           # upscale: more pixels for crisp zoomed-in detail
        w, h = int(round(w * target / h)), target
    w, h = w - w % 2, h - h % 2
    upscaled = h > src_h
    fps = 60 if (info.get("fps") or 30) > 45 else 30
    clicks = load_session(session, dur)
    moves = load_moves(session, dur)
    z = ZOOMS.get(zoom, 1.5)
    colours = FRAMES.get(frame)
    work = mediaops.work_dir("polish")
    progress(-1, "Planning the camera moves…")
    Z, CX, CY = simulate(clicks, moves, dur, fps, z)
    n = len(Z)
    zooming = z > 1.0 and bool((Z > 1.0005).any())
    ring = max(24, int(h * 0.05)) // 2 * 2
    _ring_png(work / "ring.png", ring)
    knot = max(3, int(fps / 10))                        # 10 control points a second, smooth in between
    iw, ih = int(w * 0.94) // 2 * 2, int(h * 0.94) // 2 * 2       # slim border for the framed look
    corners = None
    if colours:
        bgp, mp = _frame_pngs(work, w, h, iw, ih, colours)
        corners = [np.asarray(c) for c in window_corners(Z, CX, CY, fps, w, h, iw, ih)]
        rest = [0, 0, w, 0, 0, h, w, h]
        tilt = np.zeros(n, bool)
        for c, r0 in zip(corners, rest):
            tilt |= np.abs(c - r0) > 0.15

    def graph_for(f0: int, f1: int) -> tuple[list[str], list[str]]:
        """Inputs and filter graph for frames f0..f1-1 (expressions use the chunk's own frame numbers)."""
        t0, sl = f0 / fps, slice(f0, f1)
        inputs = ["-ss", f"{t0:.4f}", "-i", str(raw), "-framerate", str(fps), "-loop", "1",
                  "-i", str(work / "ring.png")]
        local = [(t - t0, x, y) for t, x, y in clicks if t0 - 0.5 <= t < f1 / fps]
        rx, ry, ren = ripple_expr(local, w, h, ring)
        g = [f"[0:v]fps={fps},scale={w}:{h}:flags=lanczos,setsar=1,format=yuv444p[base]",
             "[1:v]format=rgba[ring]",
             f"[base][ring]overlay=x='{rx}':y='{ry}':enable='{ren}':shortest=1:eval=frame,format=yuv444p[rip]"]
        zs = Z[sl]
        if zooming and (zs > 1.0005).any():
            # sub-pixel camera: perspective samples the view rectangle with cubic interpolation, so zooms
            # and pans glide instead of stepping a pixel at a time
            L = curve_expr((CX[sl] - 0.5 / zs) * w, knot)
            R = curve_expr((CX[sl] + 0.5 / zs) * w, knot)
            T = curve_expr((CY[sl] - 0.5 / zs) * h, knot)
            B = curve_expr((CY[sl] + 0.5 / zs) * h, knot)
            zon = active_ranges(zs > 1.0005, fps)
            sharpen = ",unsharp=5:5:0.55:5:5:0" if upscaled else f",unsharp=3:3:0.3:3:3:0:enable='{zon}'"
            g.append(f"[rip]perspective=x0='{L}':y0='{T}':x1='{R}':y1='{T}':x2='{L}':y2='{B}':x3='{R}':"
                     f"y3='{B}':sense=source:eval=frame:interpolation=cubic:enable='{zon}'{sharpen}[zm]")
        else:
            g.append("[rip]" + ("unsharp=5:5:0.45:5:5:0" if upscaled else "null") + "[zm]")
        if colours:
            inputs += ["-framerate", str(fps), "-loop", "1", "-i", str(mp), "-framerate", str(fps), "-loop", "1",
                       "-i", str(bgp)]
            g += [f"[zm]scale={iw}:{ih}:flags=lanczos,format=yuva444p[sm]",
                  "[2:v]format=gray[mk]",
                  "[sm][mk]alphamerge=shortest=1[rnd]"]
            if tilt[sl].any():
                ce = [curve_expr(c[sl], knot, tol=0.05) for c in corners]
                ton = active_ranges(tilt[sl], fps)
                g.append(f"[rnd]pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:color=black@0,"
                         f"perspective=x0='{ce[0]}':y0='{ce[1]}':x1='{ce[2]}':y1='{ce[3]}':x2='{ce[4]}':"
                         f"y2='{ce[5]}':x3='{ce[6]}':y3='{ce[7]}':sense=destination:eval=frame:interpolation=cubic:"
                         f"enable='{ton}'[win]")
            else:
                g.append(f"[rnd]pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:color=black@0[win]")
            g += ["[3:v]format=yuva444p[bg]",
                  "[bg][win]overlay=0:0:shortest=1,format=yuv444p[out]"]
        else:
            g.append("[zm]null[out]")
        return inputs, g

    # chunks of ~5 s (whole frames), rendered a few at a time
    step = int(5 * fps)
    chunks = [(a, min(n, a + step)) for a in range(0, n, step)]
    done = [0.0] * len(chunks)
    lock = __import__("threading").Lock()
    workers = max(1, min(4, (os.cpu_count() or 2) // 4))

    def one(k: int) -> Path:
        f0, f1 = chunks[k]
        out = work / f"part{k:04d}.mp4"
        inputs, g = graph_for(f0, f1)
        script = work / f"graph{k:04d}.txt"
        span = (f1 - f0) / fps

        def prog(f, _t=""):
            with lock:
                done[k] = max(0.0, f)
                progress(sum(done) / len(chunks), f"Making it smooth ({sum(1 for d in done if d >= 1)}"
                                                  f"/{len(chunks)})")

        def build(enc):
            pix, vargs = mediaops.vcodec_args(enc, crf=16)        # very high quality
            script.write_text(";".join(g) + f";[out]{pix}[v]", encoding="utf-8")
            return [*mediaops._ff(), *inputs, *mediaops.fc_args(script), "-map", "[v]", "-an", *vargs,
                    "-frames:v", str(f1 - f0), "-r", str(fps), "-g", str(fps * 2), "-f", "mp4"]

        mediaops.run_ffmpeg(build, out, span, prog, token, "Making it smooth")
        prog(1.0)
        return out

    try:
        with ThreadPoolExecutor(max_workers=workers) as ex:
            parts = list(ex.map(one, range(len(chunks))))
        if token and token.cancelled:
            raise Cancelled()
        progress(0.99, "Joining…")
        lst = work / "parts.txt"
        lst.write_text("".join(f"file '{p.as_posix()}'\n" for p in parts), encoding="utf-8")
        tmp = mediaops._tmp_for(dst)
        from .tools import tool
        from .proc import run_capture
        code, _o, err = run_capture([tool("ffmpeg"), "-hide_banner", "-nostdin", "-y", "-f", "concat", "-safe", "0",
                                     "-i", str(lst), "-i", str(raw), "-map", "0:v", "-map", "1:a?", "-c:v", "copy",
                                     "-c:a", "aac", "-b:a", "192k", "-t", f"{dur:.3f}", "-movflags", "+faststart",
                                     "-f", "mp4", str(tmp)], timeout=3600)
        if code != 0 or not tmp.exists():
            raise ToolError("Couldn't join the polished video: " + (err.strip().splitlines() or ["?"])[-1])
        return mediaops._finish(tmp, dst)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def keep_dir() -> Path:
    """Plain recordings + click logs are kept here a few days, so the polish can be redone."""
    d = cache_dir() / f"recordings_{int(time.time() * 1000)}"
    d.mkdir(parents=True, exist_ok=True)
    return d
