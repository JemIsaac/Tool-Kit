"""Portrait background removal - completely offline and private.

Two ways to cut the person out, both on this PC with nothing uploaded:
  * "ai"    - an AI cut-out model (ISNet, from the open-source rembg project) built into the app. It runs on the
              computer's own processor through ONNX Runtime with telemetry switched off. There is no
              download and no internet use, ever.
  * "paint" - Windows Paint's built-in Remove background (you click it, then Ctrl+S).
Then Toolkit adds the new background (photo, colour, blur or transparent).
A photo that already has a see-through background (e.g. a PNG cut out in Canva) is used straight away.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path

from .paths import IS_WIN, data_dir, resource
from .proc import CancelToken, Cancelled, ToolError

IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif", ".bmp")
PAINT_STEPS = "In Paint: click Remove background (Image section), then press Ctrl+S"
MODEL_NAME = "isnet-general-use.onnx"          # much finer hair detail than the older U²-Net model
MODEL_SHA256 = "60920e99c45464f2ba57bee2ad08c919a52bbf852739e96947fbb4358c0d964a"
MODEL_SIZE = 1024
ENGINE_VERSION = "ai2"                          # bump when the AI changes, so old cut-outs are redone

_session = None
_available = None
_lock = threading.Lock()


# ----------------------------------------------------------------- backgrounds library
def user_bg_dir() -> Path:
    """Backgrounds people add are copied here, so they stay with the app (and survive updates)."""
    d = data_dir() / "backgrounds"
    d.mkdir(parents=True, exist_ok=True)
    return d


def builtin_bg_dir() -> Path:
    return resource("assets", "backgrounds")


def list_backgrounds() -> list[dict]:
    out = []
    for folder, mine in ((builtin_bg_dir(), False), (user_bg_dir(), True)):
        if folder.is_dir():
            for p in sorted(folder.iterdir(), key=lambda x: x.name.lower()):
                if p.suffix.lower() in IMAGE_EXTS:
                    name = p.stem
                    if not mine and name[:3].strip().isdigit():
                        name = name[3:].strip()
                    out.append({"path": str(p), "name": name, "mine": mine})
    return out


def add_background(src: str) -> str:
    """Copy a photo into the app's backgrounds folder (as a JPG/PNG copy) and return the new path."""
    p = Path(src)
    dest_dir = user_bg_dir()
    ext = p.suffix.lower()
    if ext in (".heic", ".heif", ".webp", ".bmp"):
        from .mediaops import _open_image
        im = _open_image(p).convert("RGB")
        dest = _unique(dest_dir / f"{p.stem}.jpg")
        im.save(str(dest), "JPEG", quality=92)
    else:
        dest = _unique(dest_dir / p.name)
        shutil.copy2(p, dest)
    return str(dest)


def _unique(p: Path) -> Path:
    i, out = 2, p
    while out.exists():
        out = p.with_name(f"{p.stem} ({i}){p.suffix}")
        i += 1
    return out


# ----------------------------------------------------------------- cut-out with the built-in AI
def model_path() -> Path | None:
    """The model ships inside the app (assets/models). Nothing is ever downloaded."""
    for p in (resource("assets", "models", MODEL_NAME), data_dir() / "models" / MODEL_NAME):
        if p.exists() and p.stat().st_size > 50_000_000:
            return p
    return None


def ai_available() -> bool:
    """Quick check (doesn't load the AI engine, so the tool opens instantly)."""
    global _available
    if _available is None:
        import importlib.util
        _available = (model_path() is not None and importlib.util.find_spec("numpy") is not None
                      and importlib.util.find_spec("onnxruntime") is not None)
    return _available


def _get_session(progress):
    global _session
    with _lock:
        if _session is None:
            path = model_path()
            if path is None:
                raise ToolError("The AI isn't included in this copy of Toolkit. Run 'Install Toolkit' again, or choose "
                                "'Windows Paint' under Cut out with.")
            try:
                import onnxruntime as ort
            except Exception as e:  # noqa
                raise ToolError(f"The AI engine isn't installed. Run 'Install Toolkit' again. ({e})")
            try:
                ort.disable_telemetry_events()      # no usage data sent to anyone
            except Exception:
                pass
            progress(-1, "Starting the AI (on this PC)…")
            opts = ort.SessionOptions()
            opts.log_severity_level = 3
            _session = ort.InferenceSession(str(path), opts, providers=["CPUExecutionProvider"])
    return _session


def _box(a, r: int):
    """Mean filter with radius r (fast, via cumulative sums). Works on 2-D or H x W x C arrays."""
    import numpy as np
    pads = ((r + 1, r), (r + 1, r)) + ((0, 0),) * (a.ndim - 2)
    c = np.pad(a, pads, mode="edge").cumsum(0).cumsum(1)
    k = 2 * r + 1
    return (c[k:, k:] - c[:-k, k:] - c[k:, :-k] + c[:-k, :-k]) / (k * k)


def _keep_main(mask):
    """Drop stray patches the AI picked up that aren't joined to the person (a chair, a light...)."""
    import numpy as np
    from PIL import Image, ImageDraw, ImageFilter
    w, h = mask.size
    sc = 256 / max(w, h)
    small = mask.resize((max(1, int(w * sc)), max(1, int(h * sc))), Image.BILINEAR)
    lab = small.point(lambda v: 255 if v > 127 else 0)
    arr = np.asarray(lab)
    label = 1
    while label < 250:
        ys, xs = np.nonzero(np.asarray(lab) == 255)
        if not len(ys):
            break
        ImageDraw.floodfill(lab, (int(xs[0]), int(ys[0])), label, thresh=0)
        label += 1
    arr = np.asarray(lab)
    counts = np.bincount(arr.ravel(), minlength=256)[1:label]
    if len(counts) <= 1:
        return mask
    biggest = counts.max()
    keep = [i + 1 for i, c in enumerate(counts) if c >= 0.15 * biggest]
    gate = Image.fromarray(np.isin(arr, keep).astype("uint8") * 255)
    gate = gate.filter(ImageFilter.MaxFilter(9)).resize((w, h), Image.BILINEAR)
    gate = gate.filter(ImageFilter.GaussianBlur(max(2, w / 200)))
    return Image.fromarray((np.asarray(mask, np.float32) * np.asarray(gate, np.float32) / 255).astype("uint8"))


def ai_cutout(img, progress, token: CancelToken | None):
    """Returns an 'L' mask (255 = person) the same size as img (a PIL RGB image)."""
    import numpy as np
    from PIL import Image
    sess = _get_session(progress)
    if token and token.cancelled:
        raise Cancelled()
    progress(-1, "Finding the person (on this PC)…")
    x = np.asarray(img.resize((MODEL_SIZE, MODEL_SIZE), Image.BILINEAR), dtype=np.float32) / 255.0
    x = (x - 0.5).transpose(2, 0, 1)[None, ...].astype(np.float32)        # ISNet: mean 0.5, std 1
    out = sess.run(None, {sess.get_inputs()[0].name: x})[0]
    pred = out[0, 0] if out.ndim == 4 else out[0]
    pred = (pred - pred.min()) / max(1e-6, float(pred.max() - pred.min()))
    mask = Image.fromarray((pred * 255).astype("uint8")).resize(img.size, Image.BICUBIC)
    mask = _keep_main(mask)
    # tidy the levels: faint noise to 0, nearly-solid to fully solid; soft hair edges stay soft
    return mask.point(lambda v: 0 if v < 10 else (255 if v > 245 else int((v - 10) * 255 / 235)))


# ----------------------------------------------------------------- edge colour clean-up
def _fuse(I, F, B, a, r):
    """One pass of 'blur fusion' foreground estimation (Forte & Pitié, 2021)."""
    import numpy as np
    a3 = a[..., None]
    ba = _box(a, r)[..., None]
    bF = _box(F * a3, r) / (ba + 1e-5)
    bB = _box(B * (1 - a3), r) / ((1 - ba) + 1e-5)
    return np.clip(bF + a3 * (I - a3 * bF - (1 - a3) * bB), 0, 1), bB


def clean_edges(img, mask):
    """The true colours of see-through edge pixels (hair), without the old backdrop showing through.
    Returns an RGB image: the photo, with only its edge pixels recoloured."""
    import numpy as np
    from PIL import Image
    w, h = img.size
    sc = min(1.0, 1600 / max(w, h))                     # work at <= 1600 px: fast and light on memory
    sw, sh = max(1, int(w * sc)), max(1, int(h * sc))
    I = np.asarray(img.resize((sw, sh), Image.BILINEAR), np.float32) / 255
    a = np.asarray(mask.resize((sw, sh), Image.BILINEAR), np.float32) / 255
    r = max(6, int(90 * max(sw, sh) / 1024))
    F, bB = _fuse(I, I, I, a, r)
    F, _ = _fuse(I, F, bB, a, 6)
    # backdrop colour spill (e.g. a blue school backdrop shining through curls)
    bgpix = I[a < 0.05]
    if len(bgpix) > 500:
        bg = np.median(bgpix, axis=0)
        d = int(np.argmax(bg))
        others = [c for c in range(3) if c != d]
        if bg[d] - bg[others].max() > 0.06:              # only for a coloured backdrop, not grey/white
            wgt = np.clip((0.995 - a) / 0.25, 0, 1)
            over = np.maximum(F[..., d] - F[..., others].max(axis=-1), 0) * wgt
            F[..., d] -= over
            F[..., others[0]] += over * 0.15
            F[..., others[1]] += over * 0.15
            F = np.clip(F, 0, 1)
    fixed = Image.fromarray((F * 255 + 0.5).astype("uint8")).resize((w, h), Image.BILINEAR)
    edge = mask.point(lambda v: 255 if 2 < v < 253 else 0)   # only touch the edge pixels
    return Image.composite(fixed, img, edge)


# ----------------------------------------------------------------- cut-out via Paint
def _key(src: str) -> str:
    st = Path(src).stat()
    return hashlib.sha1(f"{src}|{st.st_size}|{st.st_mtime}".encode()).hexdigest()[:16]


def alpha_mask(im):
    """The see-through parts of an image as an 'L' mask (255 = keep), or None if it has none."""
    if im.mode in ("P", "LA", "PA") or (im.mode == "RGB" and "transparency" in im.info):
        im = im.convert("RGBA")
    if im.mode != "RGBA":
        return None
    a = im.getchannel("A")
    lo, hi = a.getextrema()
    if lo >= 250:                         # nothing see-through
        return None
    if hi < 5:                            # everything see-through
        raise ToolError("Paint removed everything. Try again, or use a photo with a plainer background.")
    return a


def paint_exe() -> str:
    for cand in (shutil.which("mspaint.exe"), shutil.which("mspaint"),
                 os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "WindowsApps", "mspaint.exe"),
                 os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "mspaint.exe")):
        if cand and os.path.exists(cand):
            return cand
    raise ToolError("Couldn't find Windows Paint. Install 'Paint' from the Microsoft Store.")


def paint_cutout(src: str, img, progress, token: CancelToken | None):
    """Open a PNG copy in Paint, wait for it to be saved with the background removed, return the mask."""
    if not IS_WIN:
        raise ToolError("Paint's Remove background is only on Windows 11.")
    work = data_dir() / "cache" / "paint"
    work.mkdir(parents=True, exist_ok=True)
    stem = "".join(c for c in Path(src).stem if c.isalnum() or c in " -_")[:40] or "photo"
    png = work / f"{stem} - remove background then Ctrl+S.png"
    img.convert("RGB").save(str(png), "PNG")
    before = png.stat().st_mtime
    subprocess.Popen([paint_exe(), str(png)], close_fds=True)
    progress(-1, PAINT_STEPS)
    from PIL import Image
    last_size, saved_opaque = -1, False
    while True:
        if token and token.cancelled:
            raise Cancelled()
        time.sleep(0.5)
        try:
            st = png.stat()
        except OSError:
            continue
        if st.st_mtime <= before:
            continue
        if st.st_size != last_size:          # still being written
            last_size = st.st_size
            continue
        try:
            with Image.open(str(png)) as im:
                im.load()
                mask = alpha_mask(im)
        except ToolError:
            raise
        except Exception:
            continue                          # half-written; try again
        if mask is not None:
            if mask.size != img.size:
                mask = mask.resize(img.size, Image.BILINEAR)
            try:
                png.unlink()
            except OSError:
                pass
            return mask
        before = st.st_mtime                  # saved without removing the background: keep waiting
        if not saved_opaque:
            saved_opaque = True
            progress(-1, "Saved, but the background is still there. Click Remove background, then Ctrl+S")


# ----------------------------------------------------------------- compositing
def _cover(bg, size):
    from PIL import Image
    w, h = size
    s = max(w / bg.width, h / bg.height)
    bg = bg.resize((max(w, int(bg.width * s + 0.5)), max(h, int(bg.height * s + 0.5))), Image.LANCZOS)
    left, top = (bg.width - w) // 2, (bg.height - h) // 2
    return bg.crop((left, top, left + w, top + h))


def composite(img, mask, mode: str, value: str | None = None, edge: str = "normal"):
    """mode: 'photo' (value = image path), 'colour' (value = #rrggbb), 'blur', 'transparent'."""
    from PIL import Image, ImageColor, ImageFilter
    if edge == "soft":
        mask = mask.filter(ImageFilter.GaussianBlur(max(1.5, img.width / 900)))
    elif edge == "sharp":
        mask = mask.point(lambda v: 0 if v < 70 else (255 if v > 185 else int((v - 70) * 255 / 115)))
    if mode == "blur":                                   # same backdrop, so no colour clean-up needed
        bg = img.filter(ImageFilter.GaussianBlur(max(12, img.width / 60)))
        return Image.composite(img, bg, mask)
    fg = clean_edges(img, mask)
    if mode == "transparent":
        out = fg.convert("RGBA")
        out.putalpha(mask)
        return out
    if mode == "colour":
        bg = Image.new("RGB", img.size, ImageColor.getrgb(value or "#ffffff"))
    else:
        if not value or not Path(value).exists():
            raise ToolError("Pick a background photo first.")
        from .mediaops import _open_image
        bg = _cover(_open_image(value).convert("RGB"), img.size)
    return Image.composite(fg, bg, mask)


def mask_cache(src: str, engine: str = "ai") -> Path:
    """Cut-outs are remembered (on this PC only) so changing the background is instant.
    They're deleted with the rest of the cache after a few days, or with Settings > Clear cache."""
    d = data_dir() / "cache" / "masks"
    d.mkdir(parents=True, exist_ok=True)
    return d / f"{_key(src)}-{engine}.png"


def remove_background(src: str, dst: Path, mode: str, value: str | None, edge: str, fmt: str,
                      progress, token: CancelToken | None, engine: str = "ai") -> Path:
    from PIL import Image
    from .mediaops import _open_image
    raw = _open_image(src)
    img = raw.convert("RGB")
    cache = mask_cache(src, ENGINE_VERSION if engine == "ai" else engine)
    if cache.exists():                        # done before: changing the background is instant
        mask = Image.open(cache).convert("L")
        if mask.size != img.size:
            mask = mask.resize(img.size, Image.BILINEAR)
    else:
        mask = alpha_mask(raw)                # already a cut-out (e.g. from Canva)?
        if mask is None:
            mask = ai_cutout(img, progress, token) if engine == "ai" else paint_cutout(src, img, progress, token)
        mask.save(cache)
    if token and token.cancelled:
        raise Cancelled()
    progress(0.9, "Adding the new background…")
    out = composite(img, mask, mode, value, edge)
    if fmt == "auto":
        fmt = "png" if mode == "transparent" else "jpg"
    dst = dst.with_suffix("." + fmt)
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.stem + ".partial" + dst.suffix)
    if fmt == "png":
        out.save(str(tmp), "PNG", compress_level=6)
    else:
        out.convert("RGB").save(str(tmp), "JPEG", quality=93, subsampling=0)
    tmp.replace(dst)
    return dst
