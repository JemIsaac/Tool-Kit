"""Playlist Downloader: read the song list from a music-service link and find each song on YouTube Music.

Spotify, Apple Music and Deezer don't allow downloading their audio (it's DRM-protected), so only the
song names, artists and lengths are read from their public web pages. Each song is then looked up on
YouTube Music and downloaded from there by the normal downloader (yt-dlp).
YouTube, YouTube Music, SoundCloud and other yt-dlp sites are read directly - no searching needed.
"""
from __future__ import annotations

import html
import json
import os
import re
import ssl
import subprocess
import unicodedata
import urllib.request
from difflib import SequenceMatcher
from urllib.parse import parse_qs, quote, urlparse

from . import engine
from .paths import IS_WIN
from .proc import CancelToken, Cancelled, ToolError
from .tools import tool

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/131.0 Safari/537.36")

# --------------------------------------------------------------------------------------- link types
SEARCH_SERVICES = {          # services whose audio can't be downloaded: names are read, songs searched
    "open.spotify.com": "Spotify", "spotify.link": "Spotify", "spotify.app.link": "Spotify",
    "music.apple.com": "Apple Music", "itunes.apple.com": "Apple Music", "embed.music.apple.com": "Apple Music",
    "deezer.com": "Deezer", "deezer.page.link": "Deezer", "link.deezer.com": "Deezer",
}
UNSUPPORTED = {
    "tidal.com": "Tidal", "listen.tidal.com": "Tidal", "music.amazon.com": "Amazon Music",
    "music.amazon.com.au": "Amazon Music",
}


def _host(url: str) -> str:
    h = urlparse(url).netloc.lower()
    return h[4:] if h.startswith("www.") else h


def service_of(url: str) -> str | None:
    """'Spotify' / 'Apple Music' / 'Deezer' for links that need searching, else None."""
    h = _host(url)
    for k, v in SEARCH_SERVICES.items():
        if h == k or h.endswith("." + k):
            return v
    return None


def unsupported_service(url: str) -> str | None:
    h = _host(url)
    for k, v in UNSUPPORTED.items():
        if h == k or h.endswith("." + k):
            return v
    return None


def needs_matching(url: str) -> bool:
    return service_of(url) is not None


def is_music_list(url: str) -> bool:
    """Links the Playlist Downloader should open (music services and YouTube Music)."""
    if needs_matching(url) or unsupported_service(url):
        return True
    path = urlparse(url).path
    return _host(url) == "music.youtube.com" and path.startswith(("/playlist", "/browse"))


# --------------------------------------------------------------------------------------- web pages
def _get(url: str, token: CancelToken | None = None, accept_json: bool = False) -> tuple[str, str]:
    """Returns (text, final url). Falls back to Windows' own curl behind web filters."""
    if token and token.cancelled:
        raise Cancelled()
    headers = {"User-Agent": UA, "Accept-Language": "en-AU,en;q=0.9",
               "Accept": "application/json" if accept_json else "text/html,application/xhtml+xml,*/*"}
    try:
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, context=ssl.create_default_context(), timeout=30) as r:
            data = r.read()
            final = r.geturl()
            charset = r.headers.get_content_charset() or "utf-8"
        return data.decode(charset, "replace"), final
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise ToolError("That link wasn't found. Check the playlist is public and the link is complete.")
        raise ToolError(f"The music site said no (error {e.code}). Try again in a minute.")
    except Exception as e:  # noqa
        if not (IS_WIN and ("CERTIFICATE" in str(e).upper() or "SSL" in str(e).upper())):
            raise ToolError(f"Couldn't open the link: {e}")
    # Windows' curl.exe checks certificates the same way Edge does (works with the web filter)
    from .proc import _popen_kwargs
    curl = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "curl.exe")
    p = subprocess.run([curl, "-sL", "--fail", "--ssl-revoke-best-effort", "-A", UA,
                        "-H", "Accept-Language: en-AU,en;q=0.9", "-w", "\n%{url_effective}", url],
                       stdin=subprocess.DEVNULL, capture_output=True, timeout=60, **_popen_kwargs())
    if p.returncode != 0:
        raise ToolError("Couldn't open the link. Check the internet connection and that the playlist is public.")
    text = p.stdout.decode("utf-8", "replace")
    body, _, final = text.rpartition("\n")
    return body, final.strip() or url


def _script_json(page: str, script_id: str):
    m = re.search(r'<script[^>]*id="%s"[^>]*>(.*?)</script>' % re.escape(script_id), page, re.S)
    if not m:
        return None
    try:
        return json.loads(html.unescape(m.group(1)) if m.group(1).lstrip().startswith("&") else m.group(1))
    except ValueError:
        return None


def _meta(page: str, prop: str) -> str:
    m = re.search(r'<meta[^>]+(?:property|name)="%s"[^>]+content="([^"]*)"' % re.escape(prop), page)
    return html.unescape(m.group(1)).strip() if m else ""


def _walk(obj):
    """Every dict inside a JSON structure."""
    stack = [obj]
    while stack:
        o = stack.pop()
        if isinstance(o, dict):
            yield o
            stack.extend(reversed(list(o.values())))
        elif isinstance(o, list):
            stack.extend(reversed(o))


def _clean(s) -> str:
    return re.sub(r"\s+", " ", str(s or "").replace("\u00a0", " ")).strip()


def _secs(v) -> float | None:
    """Duration from milliseconds, seconds or ISO 8601 (PT3M25S)."""
    if v is None or v == "":
        return None
    if isinstance(v, str):
        m = re.fullmatch(r"P(?:\d+D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+(?:\.\d+)?)S)?", v.strip())
        if m and any(m.groups()):
            h, mi, s = m.groups()
            return int(h or 0) * 3600 + int(mi or 0) * 60 + float(s or 0)
        try:
            v = float(v)
        except ValueError:
            return None
    v = float(v)
    return v / 1000 if v > 20000 else v        # Spotify/Apple use ms; nothing is 5.5 hours long


def _track(title, artists, duration=None) -> dict:
    if isinstance(artists, (list, tuple)):
        artists = ", ".join(_clean(a) for a in artists if _clean(a))
    return {"title": _clean(title), "artist": _clean(artists), "duration": _secs(duration),
            "url": None, "match_title": None, "thumbnail": None, "status": "searching"}


# --------------------------------------------------------------------------------------- Spotify
def _spotify(url: str, token) -> dict:
    if _host(url) != "open.spotify.com":                       # spotify.link short links
        page, final = _get(url, token)
        m = re.search(r"open\.spotify\.com/(?:intl-[a-z-]+/)?(playlist|album|track)/([A-Za-z0-9]+)",
                      final + " " + page)
        if not m:
            raise ToolError("Couldn't follow that Spotify link. Open it in Spotify and use Share › Copy link.")
        kind, sid = m.groups()
    else:
        m = re.search(r"/(playlist|album|track|artist|show|episode)/([A-Za-z0-9]+)", urlparse(url).path)
        if not m:
            raise ToolError("That Spotify link isn't a playlist, album or song.")
        kind, sid = m.groups()
    if kind in ("show", "episode"):
        raise ToolError("Spotify podcasts can't be downloaded here.")
    if kind == "artist":
        raise ToolError("That's an artist page. Copy the link of one of their albums or playlists instead.")
    page, _ = _get(f"https://open.spotify.com/embed/{kind}/{sid}", token)
    data = _script_json(page, "__NEXT_DATA__")
    if not data:
        raise ToolError("Spotify didn't send the song list. Check the playlist is public (not private).")
    entity = None
    for d in _walk(data):
        if isinstance(d.get("trackList"), list) or (d.get("type") == kind and (d.get("name") or d.get("title"))):
            entity = d
            break
    if not entity:
        raise ToolError("Spotify didn't send the song list. Check the playlist is public (not private).")
    name = _clean(entity.get("name") or entity.get("title")) or "Spotify playlist"
    tracks = []
    if isinstance(entity.get("trackList"), list):
        for t in entity["trackList"]:
            if not isinstance(t, dict) or not t.get("title"):
                continue
            if t.get("isPlayable") is False and "episode" in str(t.get("uri", "")):
                continue
            artists = t.get("subtitle") or [a.get("name") for a in t.get("artists") or [] if isinstance(a, dict)]
            tracks.append(_track(t["title"], artists, t.get("duration")))
    else:                                                     # a single song
        artists = [a.get("name") for a in entity.get("artists") or [] if isinstance(a, dict)] \
            or entity.get("subtitle") or ""
        tracks.append(_track(entity.get("name") or entity.get("title"), artists, entity.get("duration")))
    if kind == "album":
        name = f"{name} ({tracks[0]['artist'].split(',')[0]})" if tracks and tracks[0]["artist"] else name
    return {"name": name, "service": "Spotify", "tracks": tracks}


# --------------------------------------------------------------------------------------- Apple Music
def _apple(url: str, token) -> dict:
    page, final = _get(url, token)
    want = (parse_qs(urlparse(final).query).get("i") or parse_qs(urlparse(url).query).get("i") or [None])[0]
    name = _meta(page, "apple:title") or _meta(page, "og:title") or "Apple Music playlist"
    name = re.sub(r"\s+(on|by) Apple Music$", "", name)
    page_artist = ""
    tracks: list[dict] = []

    data = _script_json(page, "serialized-server-data")
    if data is not None:
        for d in _walk(data):
            items = d.get("items")
            if not (isinstance(items, list) and "track" in str(d.get("itemKind") or "").lower()):
                continue
            for it in items:
                if not isinstance(it, dict) or not it.get("title"):
                    continue
                if want and want not in json.dumps(it):
                    continue
                artist = it.get("artistName") or ", ".join(
                    _clean(x.get("title")) for x in it.get("subtitleLinks") or [] if isinstance(x, dict))
                tracks.append(_track(it["title"], artist, it.get("duration")))
            if tracks:
                break
        if not tracks:                       # different page layout: any song-like item will do
            seen = set()
            for d in _walk(data):
                if d.get("title") and d.get("artistName") and d.get("duration"):
                    key = (d["title"], d["artistName"])
                    if key not in seen:
                        seen.add(key)
                        tracks.append(_track(d["title"], d["artistName"], d["duration"]))

    if not tracks:                           # schema.org description of the album/playlist/song
        for m in re.finditer(r'<script[^>]+type="application/ld\+json"[^>]*>(.*?)</script>', page, re.S):
            try:
                ld = json.loads(m.group(1))
            except ValueError:
                continue
            for d in _walk(ld):
                by = d.get("byArtist")
                if isinstance(by, list):
                    by = ", ".join(_clean(b.get("name")) for b in by if isinstance(b, dict))
                elif isinstance(by, dict):
                    by = _clean(by.get("name"))
                if d.get("@type") in ("MusicAlbum", "MusicPlaylist"):
                    page_artist = page_artist or (by or "")
                    for t in d.get("tracks") or d.get("track") or []:
                        if isinstance(t, dict) and t.get("name"):
                            tb = t.get("byArtist")
                            tb = (tb.get("name") if isinstance(tb, dict) else
                                  ", ".join(_clean(x.get("name")) for x in tb if isinstance(x, dict))
                                  if isinstance(tb, list) else "")
                            tracks.append(_track(t["name"], tb or page_artist, t.get("duration")))
                elif d.get("@type") == "MusicRecording" and d.get("name") and not tracks:
                    tracks.append(_track(d["name"], by or "", d.get("duration")))
            if tracks:
                break
    if not tracks:
        raise ToolError("Apple Music didn't send the song list. Make sure it's a shared (public) playlist "
                        "or an album link.")
    return {"name": name, "service": "Apple Music", "tracks": tracks}


# --------------------------------------------------------------------------------------- Deezer
def _deezer(url: str, token) -> dict:
    final = url
    if "deezer.com" not in _host(url) or _host(url) == "link.deezer.com":
        _, final = _get(url, token)
    m = re.search(r"/(playlist|album|track)/(\d+)", urlparse(final).path)
    if not m:
        raise ToolError("That Deezer link isn't a playlist, album or song.")
    kind, did = m.groups()
    text, _ = _get(f"https://api.deezer.com/{kind}/{did}", token, accept_json=True)
    data = json.loads(text)
    if data.get("error"):
        raise ToolError("Deezer couldn't find that. Check the playlist is public.")
    if kind == "track":
        return {"name": data.get("title") or "Deezer song", "service": "Deezer",
                "tracks": [_track(data.get("title"), (data.get("artist") or {}).get("name"), data.get("duration"))]}
    tracks = []
    page = data.get("tracks") or {}
    while True:
        for t in page.get("data") or []:
            tracks.append(_track(t.get("title"), (t.get("artist") or {}).get("name"), t.get("duration")))
        nxt = page.get("next")
        if not nxt or len(tracks) >= 2000:
            break
        page = json.loads(_get(nxt, token, accept_json=True)[0])
    name = data.get("title") or "Deezer playlist"
    if kind == "album" and (data.get("artist") or {}).get("name"):
        name = f"{name} ({data['artist']['name']})"
    return {"name": name, "service": "Deezer", "tracks": tracks}


# --------------------------------------------------------------------------------------- YouTube etc.
def _direct(url: str, token) -> dict:
    """YouTube, YouTube Music, SoundCloud… - yt-dlp reads these itself."""
    info = engine.fetch_info(url, token)
    entries = engine.expand_entries(info)
    tracks = []
    for e in entries:
        t = _track(e.get("title") or e.get("url"), e.get("artist") or e.get("uploader") or e.get("channel") or "",
                   e.get("duration"))
        if e.get("track"):
            t["title"] = _clean(e["track"])
        t.update(url=e.get("url"), match_title=e.get("title"), thumbnail=e.get("thumbnail") or engine.best_thumbnail(e),
                 status="direct")
        tracks.append(t)
    name = info.get("title") or (tracks[0]["title"] if tracks else "Playlist")
    name = re.sub(r"^Album - ", "", name)
    from .models import site_name
    svc = "YouTube Music" if _host(url) == "music.youtube.com" else site_name(url)
    return {"name": name, "service": svc, "tracks": tracks}


def read_list(url: str, token: CancelToken | None = None) -> dict:
    """{'name', 'service', 'tracks': [{title, artist, duration, url, status…}]}"""
    other = unsupported_service(url)
    if other:
        raise ToolError(f"{other} doesn't share its song lists publicly, so Toolkit can't read them. "
                        "Copy the playlist to Spotify or YouTube Music (free tools like TuneMyMusic do this), "
                        "then paste that link.")
    svc = service_of(url)
    if svc == "Spotify":
        res = _spotify(url, token)
    elif svc == "Apple Music":
        res = _apple(url, token)
    elif svc == "Deezer":
        res = _deezer(url, token)
    else:
        res = _direct(url, token)
    res["tracks"] = [t for t in res["tracks"] if t["title"]]
    if not res["tracks"]:
        raise ToolError("That playlist is empty, or private.")
    return res


# --------------------------------------------------------------------------------------- matching
_BRACKETS = re.compile(r"[\(\[][^\)\]]*[\)\]]")
_EXTRA = re.compile(r"\s+-\s+(?:\d{4}\s+)?(?:remaster(?:ed)?|single version|radio edit|mono|stereo)\b.*$", re.I)
BAD_WORDS = ("live", "cover", "karaoke", "instrumental", "remix", "sped up", "speed up", "slowed", "reverb",
             "nightcore", "8d", "acoustic", "reaction", "tutorial", "lesson", "piano version", "bass boosted",
             "1 hour", "10 hours", "loop", "mashup", "parody", "edit audio", "clean version", "lyrics video")


def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c)).lower()
    s = s.replace("&", " and ")
    s = re.sub(r"[^\w\s]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _core_title(s: str) -> str:
    s = re.sub(r"\s*[\(\[]\s*(feat|ft|with|prod)\.?\b[^\)\]]*[\)\]]", "", s or "", flags=re.I)
    s = re.sub(r"\s+(feat|ft)\.?\s.*$", "", s, flags=re.I)
    s = _EXTRA.sub("", s)
    return _norm(s)


def score(track: dict, cand: dict) -> float:
    """0..1: how sure we are that cand (a YouTube result) is this song."""
    ct = cand.get("title") or ""
    hay = _norm(" ".join(str(cand.get(k) or "") for k in ("title", "artist", "channel", "uploader", "track")))
    want = _core_title(track["title"])
    got = _norm(_BRACKETS.sub(" ", cand.get("track") or ct))
    tokens = [w for w in want.split() if w]
    in_hay = sum(1 for w in tokens if f" {w} " in f" {hay} ") / max(1, len(tokens))
    title_sim = max(in_hay * 0.9 + 0.1 * SequenceMatcher(None, want, got).ratio(),
                    SequenceMatcher(None, want, _core_title(cand.get("track") or "")).ratio()
                    if cand.get("track") else 0)
    artists = [_norm(a) for a in re.split(r",|&| and | x | feat\.? ", track.get("artist") or "") if _norm(a)]
    artist_ok = 1.0 if not artists else (1.0 if any(a in hay for a in artists) else 0.0)
    d1, d2 = track.get("duration"), cand.get("duration")
    if d1 and d2:
        diff = abs(float(d1) - float(d2))
        dur = 1.0 if diff <= 3 else max(0.0, 1 - (diff - 3) / 25)
    else:
        dur = 0.6
    orig = _norm(track["title"])
    bad = sum(1 for w in BAD_WORDS if f" {w} " in f" {_norm(ct)} " and f" {w} " not in f" {orig} ")
    official = 0.05 if re.search(r"official (audio|music video|video)|- topic$", _norm(ct) + " " +
                                 _norm(cand.get("channel") or "")) else 0
    return max(0.0, min(1.0, 0.45 * title_sim + 0.25 * artist_ok + 0.30 * dur - 0.3 * bad + official))


GOOD = 0.78       # at or above: "Found"
OKAY = 0.5        # between OKAY and GOOD: "Check this one"


def _search(query_url: str, token) -> list[dict]:
    args = [tool("yt-dlp"), *engine._common_args(False), "-J", "--flat-playlist", "--no-warnings",
            "--playlist-end", "6", query_url]
    try:
        info = engine.run_bytes_with_err(args, token)
    except ToolError:
        return []
    out = []
    for e in info.get("entries") or []:
        if not e or not e.get("id"):
            continue
        out.append({"id": e["id"], "url": f"https://www.youtube.com/watch?v={e['id']}",
                    "title": e.get("title"), "duration": e.get("duration"),
                    "channel": e.get("channel") or e.get("uploader"),
                    "thumbnail": f"https://i.ytimg.com/vi/{e['id']}/mqdefault.jpg"})
    return out


def _details(cand: dict, token) -> dict:
    """Full details for one result (YouTube Music search results arrive without titles)."""
    try:
        info = engine.fetch_info(cand["url"], token, single=True)
    except ToolError:
        return cand
    cand = dict(cand)
    cand.update(title=info.get("title") or cand.get("title"), duration=info.get("duration") or cand.get("duration"),
                channel=info.get("channel") or info.get("uploader"), artist=info.get("artist") or
                ", ".join(info.get("artists") or []), track=info.get("track"))
    return cand


def find_on_youtube(track: dict, token: CancelToken | None = None) -> dict:
    """Best YouTube match for a song: {'url', 'title', 'duration', 'thumbnail', 'score', 'status'}."""
    q = f"{track.get('artist', '').split(',')[0]} {track['title']}".strip()
    best, best_s = None, -1.0
    # 1) YouTube Music 'Songs' - official audio, so no music-video intros or talking
    for cand in _search(f"https://music.youtube.com/search?q={quote(q)}#songs", token)[:2]:
        if token and token.cancelled:
            raise Cancelled()
        if not cand.get("title") or not cand.get("duration"):
            cand = _details(cand, token)
        s = score(track, cand)
        if s > best_s:
            best, best_s = cand, s
        if s >= GOOD:
            break
    # 2) ordinary YouTube search, if that wasn't convincing
    if best_s < GOOD:
        for cand in _search(f"ytsearch6:{q} audio", token):
            s = score(track, cand)
            if s > best_s + 0.02:
                best, best_s = cand, s
    if token and token.cancelled:
        raise Cancelled()
    if not best or best_s < 0.3:
        return {"url": None, "status": "missing", "score": max(0.0, best_s)}
    return {"url": best["url"], "title": best.get("title"), "duration": best.get("duration"),
            "thumbnail": best.get("thumbnail"), "score": best_s,
            "status": "found" if best_s >= GOOD else ("check" if best_s >= OKAY else "weak")}


def lookup_link(url: str, token: CancelToken | None = None) -> dict:
    """Details for a link the user pasted as a replacement match."""
    info = engine.fetch_info(url, token, single=True)
    e = engine.expand_entries(info)[0]
    return {"url": e.get("url") or url, "title": e.get("title"), "duration": e.get("duration"),
            "thumbnail": engine.best_thumbnail(e), "score": 1.0, "status": "found"}
