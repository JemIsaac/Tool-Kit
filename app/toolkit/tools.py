"""Locate, install and update the helper tools: yt-dlp, ffmpeg/ffprobe, deno."""
from __future__ import annotations

import io
import time
import os
import shutil
import ssl
import stat
import tempfile
import urllib.request
import zipfile
from pathlib import Path
from typing import Callable

from .paths import EXE, IS_WIN, bin_dir, find_tool
from .proc import CancelToken, Cancelled, run_capture

YTDLP_URL = "https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp.exe"
YTDLP_DIR_URL = "https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp_win.zip"
YTDLP_LATEST = "https://github.com/yt-dlp/yt-dlp/releases/latest"
FFMPEG_URL = ("https://github.com/yt-dlp/FFmpeg-Builds/releases/download/latest/"
              "ffmpeg-master-latest-win64-gpl.zip")
DENO_URL = ("https://github.com/denoland/deno/releases/latest/download/"
            "deno-x86_64-pc-windows-msvc.zip")

REQUIRED = ("yt-dlp", "ffmpeg", "ffprobe")
OPTIONAL = ("deno",)


def tool(name: str) -> str:
    p = find_tool(name)
    if not p:
        raise FileNotFoundError(f"{name} is not installed. Open Tools > Install / repair tools.")
    return p


def missing_tools() -> list[str]:
    return [t for t in REQUIRED if not find_tool(t)]


def versions() -> dict[str, str]:
    out = {}
    checks = {
        "yt-dlp": ["--version"],
        "ffmpeg": ["-version"],
        "deno": ["--version"],
    }
    for name, args in checks.items():
        p = find_tool(name)
        if not p:
            out[name] = "not installed"
            continue
        try:
            code, so, se = run_capture([p, *args], timeout=20)
            first = (so or se).strip().splitlines()[0] if (so or se).strip() else "?"
            if name == "ffmpeg":
                first = first.split(" Copyright")[0].replace("ffmpeg version ", "")
            out[name] = first
        except Exception as e:  # noqa
            out[name] = f"error: {e}"
    return out


def _ssl_ctx() -> ssl.SSLContext:
    # default context loads the Windows certificate store (works with school web filters)
    return ssl.create_default_context()


def _download(url: str, progress: Callable[[str, float], None], label: str,
              token: CancelToken | None) -> bytes:
    try:
        return _download_python(url, progress, label, token)
    except Cancelled:
        raise
    except Exception as e:  # noqa
        # School web filters often break Python's certificate check (e.g. a missing intermediate
        # certificate). Windows' own downloader checks certificates the same way Edge does, so use it.
        if IS_WIN and ("CERTIFICATE" in str(e).upper() or "SSL" in str(e).upper()):
            return _download_windows(url, progress, label, token)
        raise


def _download_python(url: str, progress, label: str, token) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "Toolkit/2"})
    with urllib.request.urlopen(req, context=_ssl_ctx(), timeout=60) as r:
        total = int(r.headers.get("Content-Length") or 0)
        buf = io.BytesIO()
        got = 0
        while True:
            if token and token.cancelled:
                raise Cancelled()
            chunk = r.read(256 * 1024)
            if not chunk:
                break
            buf.write(chunk)
            got += len(chunk)
            progress(label, (got / total) if total else -1.0)
        return buf.getvalue()


def _download_windows(url: str, progress, label: str, token) -> bytes:
    """Download with Windows' built-in curl.exe (Schannel) or PowerShell - both use Windows'
    certificate checking, including fetching missing intermediate certificates."""
    import subprocess
    import time as _t
    from .proc import _popen_kwargs
    out = Path(tempfile.mkdtemp()) / "download.bin"
    curl = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "curl.exe"
    if curl.exists():
        args = [str(curl), "-L", "--fail", "--silent", "--show-error", "--ssl-revoke-best-effort",
                "-A", "Toolkit/2", "-o", str(out), url]
    else:
        args = ["powershell", "-NoProfile", "-Command",
                f"$ProgressPreference='SilentlyContinue'; Invoke-WebRequest -UseBasicParsing -Uri '{url}' "
                f"-OutFile '{out}'"]
    p = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         **_popen_kwargs())
    if token:
        token.attach(p)
    try:
        while p.poll() is None:
            if token and token.cancelled:
                p.kill()
                raise Cancelled()
            mb = out.stat().st_size / 1048576 if out.exists() else 0
            progress(f"{label}  ·  {mb:.0f} MB", -1.0)
            _t.sleep(0.4)
        err = (p.stderr.read() or b"").decode("utf-8", "replace").strip() if p.stderr else ""
        if p.returncode != 0 or not out.exists():
            raise RuntimeError(f"Windows download failed: {err or 'code ' + str(p.returncode)}")
        return out.read_bytes()
    finally:
        if token:
            token.detach(p)
        shutil.rmtree(out.parent, ignore_errors=True)


def install_from_files(files: list[str]) -> list[str]:
    """Install helper tools from files the user downloaded in their browser
    (yt-dlp.exe or yt-dlp_win.zip, an ffmpeg .zip or ffmpeg.exe/ffprobe.exe, a deno .zip or deno.exe)."""
    bd = bin_dir()
    done: list[str] = []
    for f in files:
        p = Path(f)
        name = p.name.lower()
        if name.endswith(".zip"):
            with zipfile.ZipFile(p) as z:
                names = z.namelist()
                if any(os.path.basename(n).lower() == "yt-dlp.exe" for n in names) and \
                        len(names) > 5:
                    dest = bd / f"yt-dlp-dir-{int(time.time())}"
                    z.extractall(dest)
                    exe = next(dest.rglob("yt-dlp.exe"))
                    (bd / "yt-dlp-current.txt").write_text(str(exe), encoding="utf-8")
                    done.append("yt-dlp")
                    continue
                for n in names:
                    base = os.path.basename(n).lower()
                    if base in ("ffmpeg.exe", "ffprobe.exe", "deno.exe", "yt-dlp.exe"):
                        _write_exe(bd / base, z.read(n))
                        done.append(base[:-4])
        elif name in ("ffmpeg.exe", "ffprobe.exe", "deno.exe") or name.startswith("yt-dlp") and name.endswith(".exe"):
            target = "yt-dlp.exe" if name.startswith("yt-dlp") else name
            _write_exe(bd / target, p.read_bytes())
            done.append(target[:-4])
    return sorted(set(done))


def _write_exe(path: Path, data: bytes) -> None:
    tmp = path.with_suffix(path.suffix + ".part")
    tmp.write_bytes(data)
    if path.exists():
        try:
            path.unlink()
        except OSError:
            old = path.with_suffix(".old")
            if old.exists():
                old.unlink()
            path.rename(old)
    tmp.rename(path)
    if not IS_WIN:
        path.chmod(path.stat().st_mode | stat.S_IEXEC)


def install_tools(progress: Callable[[str, float], None], which: list[str] | None = None,
                  token: CancelToken | None = None) -> None:
    """Download Windows builds of the tools into the app's bin folder."""
    if not IS_WIN:
        raise RuntimeError("Automatic tool install is Windows-only. Install yt-dlp, ffmpeg and deno "
                           "with your package manager.")
    which = which or ["yt-dlp", "ffmpeg", "deno"]
    bd = bin_dir()
    if "yt-dlp" in which:
        try:
            install_ytdlp_dir(progress, token)
        except Cancelled:
            raise
        except Exception:
            # fall back to the single-file build
            data = _download(YTDLP_URL, progress, "Downloading yt-dlp", token)
            _write_exe(bd / f"yt-dlp{EXE}", data)
    if "ffmpeg" in which:
        data = _download(FFMPEG_URL, progress, "Downloading ffmpeg (large, ~150 MB)", token)
        progress("Unpacking ffmpeg", -1.0)
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            for member in z.namelist():
                base = os.path.basename(member)
                if base in ("ffmpeg.exe", "ffprobe.exe"):
                    _write_exe(bd / base, z.read(member))
    if "deno" in which:
        data = _download(DENO_URL, progress, "Downloading deno (YouTube helper)", token)
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            for member in z.namelist():
                if os.path.basename(member) == "deno.exe":
                    _write_exe(bd / "deno.exe", z.read(member))
    progress("Done", 1.0)


def latest_ytdlp_version() -> str | None:
    """Read the newest release tag by following GitHub's /releases/latest redirect."""
    try:
        req = urllib.request.Request(YTDLP_LATEST, method="HEAD", headers={"User-Agent": "Toolkit/2"})
        with urllib.request.urlopen(req, context=_ssl_ctx(), timeout=20) as r:
            final = r.geturl()
    except Exception:
        if not IS_WIN:
            raise
        curl = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "curl.exe"
        code, so, _ = run_capture([str(curl), "-sIL", "--ssl-revoke-best-effort", "-o", "NUL",
                                   "-w", "%{url_effective}", YTDLP_LATEST], timeout=30)
        final = so.strip()
    tag = final.rstrip("/").rsplit("/", 1)[-1]
    return tag if tag and tag[0].isdigit() else None


def install_ytdlp_dir(progress: Callable[[str, float], None], token: CancelToken | None = None) -> Path:
    """Download the unpacked Windows build into its own versioned folder, then switch to it.
    The old folder stays usable until the switch, so running downloads are never disturbed."""
    data = _download(YTDLP_DIR_URL, progress, "Downloading yt-dlp", token)
    progress("Unpacking yt-dlp", -1.0)
    bd = bin_dir()
    dest = bd / f"yt-dlp-dir-{int(time.time())}"
    tmp = bd / (dest.name + ".part")
    shutil.rmtree(tmp, ignore_errors=True)
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        z.extractall(tmp)
    exe = next((p for p in tmp.rglob("yt-dlp.exe")), None)
    if exe is None:
        shutil.rmtree(tmp, ignore_errors=True)
        raise RuntimeError("yt-dlp download didn't contain yt-dlp.exe")
    code, so, _ = run_capture([str(exe), "--version"], timeout=60)
    if code != 0:
        shutil.rmtree(tmp, ignore_errors=True)
        raise RuntimeError("The new yt-dlp didn't start")
    tmp.rename(dest)
    new_exe = dest / exe.relative_to(tmp)
    (bd / "yt-dlp-current.txt").write_text(str(new_exe), encoding="utf-8")
    try:
        patch_ytdlp_certs()
    except Exception:
        pass
    return new_exe


def windows_ca_pems() -> list[str]:
    """Certificates trusted by Windows for websites (includes ones IT installs for the web filter)."""
    if not IS_WIN:
        return []
    pems: list[str] = []
    for store in ("ROOT", "CA"):
        try:
            for cert, enc, trust in ssl.enum_certificates(store):
                if enc == "x509_asn" and (trust is True or "1.3.6.1.5.5.7.3.1" in (trust or ())):
                    pems.append(ssl.DER_cert_to_PEM_cert(cert))
        except Exception:
            continue
    return pems


MARK = "# --- added by Toolkit from the Windows certificate store ---"
MARK_TAIL = "from the Windows certificate store ---"


def patch_ytdlp_certs() -> int:
    """When 'Use Windows certificates' is on, let yt-dlp's built-in browser engine (used for
    Instagram) trust the same certificates Windows trusts. Certificate checking stays ON."""
    from .paths import ytdlp_dir_exe
    from .settings import settings
    exe = ytdlp_dir_exe()
    if not exe or not IS_WIN or not settings.get("windows_certs"):
        return 0
    added = 0
    pems = windows_ca_pems()
    for bundle in exe.parent.rglob("cacert.pem"):
        try:
            text = bundle.read_text(encoding="utf-8", errors="ignore")
            if MARK_TAIL in text:            # already added (by this or an earlier version)
                continue
            new = [p for p in pems if p.strip() not in text]
            with open(bundle, "a", encoding="utf-8") as f:
                f.write("\n" + MARK + "\n" + "".join(new))
            added += len(new)
        except OSError:
            continue
    return added


def cleanup_old_ytdlp() -> None:
    """Delete yt-dlp folders that are no longer in use (called at startup)."""
    bd = bin_dir()
    from .paths import ytdlp_dir_exe
    cur = ytdlp_dir_exe()
    keep = None
    if cur:
        for parent in cur.parents:
            if parent.parent == bd:
                keep = parent
                break
    for d in bd.glob("yt-dlp-dir-*"):
        if d.is_dir() and d != keep:
            shutil.rmtree(d, ignore_errors=True)


def update_ytdlp() -> str:
    """Bring yt-dlp up to date. Returns a short message."""
    from .paths import ytdlp_dir_exe
    if IS_WIN:
        try:
            p = find_tool("yt-dlp")
            current = ""
            if p:
                code, so, _ = run_capture([p, "--version"], timeout=60)
                current = so.strip() if code == 0 else ""
            latest = latest_ytdlp_version()
            if latest and current == latest and ytdlp_dir_exe():
                return f"yt-dlp is up to date ({current})."
            install_ytdlp_dir(lambda *_: None)
            cleanup_old_ytdlp()
            return f"Updated yt-dlp {current or '?'} → {latest or 'latest'}."
        except Exception:
            if ytdlp_dir_exe():
                raise
            # couldn't get the unpacked build - fall back to self-updating the single-file exe
    p = tool("yt-dlp")
    if not IS_WIN and not os.access(p, os.W_OK):
        return "yt-dlp is managed by your system; update it with your package manager."
    code, so, se = run_capture([p, "-U"], timeout=300)
    text = (so + "\n" + se).strip()
    if code != 0 and IS_WIN:
        # fall back to a fresh download
        try:
            install_tools(lambda *_: None, ["yt-dlp"])
            text += "\nRe-downloaded yt-dlp."
        except Exception as e:  # noqa
            text += f"\nRe-download failed: {e}"
    return text
