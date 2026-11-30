"""Run helper programs (yt-dlp / ffmpeg) without console windows, streaming output."""
from __future__ import annotations

import os
import subprocess
import threading
from typing import Callable, Iterable

from .paths import IS_WIN, bin_dir


class Cancelled(Exception):
    pass


class ToolError(Exception):
    pass


def _env() -> dict:
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    # make deno/ffmpeg in our bin folder discoverable by yt-dlp
    env["PATH"] = str(bin_dir()) + os.pathsep + env.get("PATH", "")
    return env


def _popen_kwargs() -> dict:
    kw: dict = {"env": _env()}
    if IS_WIN:
        kw["creationflags"] = 0x08000000  # CREATE_NO_WINDOW
    return kw


class CancelToken:
    def __init__(self) -> None:
        self._ev = threading.Event()
        self._procs: list[subprocess.Popen] = []
        self._lock = threading.Lock()

    def cancel(self) -> None:
        self._ev.set()
        with self._lock:
            for p in self._procs:
                try:
                    p.kill()
                except Exception:
                    pass

    @property
    def cancelled(self) -> bool:
        return self._ev.is_set()

    def attach(self, p: subprocess.Popen) -> None:
        with self._lock:
            self._procs.append(p)
            if self._ev.is_set():
                try:
                    p.kill()
                except Exception:
                    pass

    def detach(self, p: subprocess.Popen) -> None:
        with self._lock:
            if p in self._procs:
                self._procs.remove(p)


def run_capture(args: list[str], timeout: float | None = None) -> tuple[int, str, str]:
    p = subprocess.run(
        args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        timeout=timeout, **_popen_kwargs(),
    )
    return p.returncode, p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")


def run_bytes(args: list[str], token: CancelToken | None = None) -> bytes:
    p = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                         stderr=subprocess.DEVNULL, **_popen_kwargs())
    if token:
        token.attach(p)
    try:
        out, _ = p.communicate()
    finally:
        if token:
            token.detach(p)
    if token and token.cancelled:
        raise Cancelled()
    return out


def run_stream(args: list[str], on_line: Callable[[str], None],
               token: CancelToken | None = None) -> tuple[int, list[str]]:
    """Run, calling on_line for each stdout/stderr line. Returns (code, tail lines)."""
    p = subprocess.Popen(
        args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        **_popen_kwargs(),
    )
    if token:
        token.attach(p)
    tail: list[str] = []
    finished = {"end": False}
    killer: list[threading.Timer] = []
    try:
        assert p.stdout is not None
        buf = b""
        while True:
            chunk = p.stdout.read1(65536) if hasattr(p.stdout, "read1") else p.stdout.read(4096)
            if not chunk:
                break
            buf += chunk
            # ffmpeg/yt-dlp may use \r for progress
            while True:
                idx = min([i for i in (buf.find(b"\n"), buf.find(b"\r")) if i >= 0], default=-1)
                if idx < 0:
                    break
                line = buf[:idx].decode("utf-8", "replace").strip()
                buf = buf[idx + 1:]
                if line:
                    tail.append(line)
                    if len(tail) > 40:
                        tail.pop(0)
                    on_line(line)
                    if line == "progress=end" and not killer:
                        # ffmpeg has written the file; some builds can hang while shutting down
                        # their filters, so don't wait on it forever.
                        finished["end"] = True
                        t = threading.Timer(8.0, lambda: p.poll() is None and p.kill())
                        t.daemon = True
                        t.start()
                        killer.append(t)
        if buf.strip():
            line = buf.decode("utf-8", "replace").strip()
            tail.append(line)
            on_line(line)
        code = p.wait()
        if code != 0 and finished["end"] and not (token and token.cancelled):
            code = 0
    finally:
        for t in killer:
            t.cancel()
        if token:
            token.detach(p)
    if token and token.cancelled:
        raise Cancelled()
    return code, tail


def short_error(msg: str) -> str:
    """One tidy line for the card: no 'ERROR:', no [site] id prefixes, no 'See https://…'."""
    import re
    first = (msg or "Something went wrong").strip().split("\n")[0]
    first = re.sub(r"^ERROR:\s*", "", first)
    first = re.sub(r"^\[[^\]]+\]\s*[\w-]*:\s*", "", first)
    first = re.sub(r"\s*(See|see)\s+https?://\S+.*$", "", first)
    first = re.sub(r"https?://\S+", "", first).strip(" .;:-")
    return first or "Something went wrong"


def friendly_error(lines: Iterable[str]) -> str:
    lines = list(lines)
    errs = [l for l in lines if "ERROR" in l]
    msg = errs[-1] if errs else (lines[-1] if lines else "Unknown error")
    low = msg.lower()
    hints = [
        ("sign in to confirm", "YouTube wants a login check. In Settings › Use logins from, pick Firefox (log in to YouTube there first)."),
        ("login required", "This needs you to be logged in. In Settings › Use logins from, pick Firefox (log in there first)."),
        ("cookie database", "Couldn't read your browser's logins. Chrome and Edge lock them while they're open. Go to Settings › Use logins from and pick Firefox, or 'Don't use'."),
        ("failed to decrypt", "Couldn't read your browser's logins. Chrome and Edge lock them while they're open. Go to Settings › Use logins from and pick Firefox, or 'Don't use'."),
        ("private", "This video is private or restricted."),
        ("unsupported url", "That link isn't supported. Check it's a link to a single video/post."),
        ("http error 403", "The site refused the download. Try Settings › Update download engine."),
        ("unable to get local issuer", "A certificate problem, probably from a web filter on this network. Make sure "
                                       "Settings › Use Windows certificates is on, then restart the app. If it "
                                       "still fails, IT may need to allow this site."),
        ("certificate verify failed", "Certificate problem (a web filter on this network?). Toggle Settings › Use Windows certificates."),
        ("unable to extract", "The site changed. Try Settings › Update download engine."),
        ("requested format is not available", "That quality isn't available - try 'Source'."),
        ("timed out", "Network timed out. Check your connection and retry."),
    ]
    for key, hint in hints:
        if key in low:
            return f"{hint}\n\nDetails: {msg}"
    return msg
