"""Forgiving tool search for the home page: everyday words, synonyms, part-words and typos all work.

    rank("shrnk video")   -> compress first
    rank("headshot")      -> bgremove first
    rank("song")          -> download / slideshow / cleanup
"""
from __future__ import annotations

import difflib
import re

# Extra words people might type for each tool (on top of its name and description).
SYNONYMS = {
    "download": "download save get grab rip youtube yt facebook fb instagram insta ig tiktok vimeo link url "
                "website online video audio music song songs mp3 mp4 wav trim clip cut snippet lower quality "
                "resolution 720p 1080p offline stream playlist",
    "playlist": "playlist playlists spotify apple music itunes youtube music yt music deezer album albums songs "
                "song tracks track music mix dance disco formal party assembly concert walk in walkout wav mp3 "
                "download all whole list soundtrack backing tracks",
    "editor": "video editor edit editing timeline clipchamp capcut imovie premiere movie maker trim cut stitch "
              "splice combine titles title captions subtitles text transitions music soundtrack effects filter "
              "speed slow motion jump cuts silence beat reel reels tiktok shorts vertical highlights montage "
              "vlog assembly",
    "compress": "compress compressor smaller small shrink reduce size squash email gmail outlook teams "
                "upload attach attachment big large file mb gb website web quicker share sharing",
    "convert": "convert converter change format type heic heif iphone jpg jpeg png webp mov mp4 m4a wav mp3 "
               "resize photo photos picture pictures image images pics extract audio from video batch "
               "location gps privacy shrink photos newsletter",
    "slideshow": "slideshow slide show slides montage photo photos picture pictures pics memories farewell "
                 "graduation assembly presentation music video ken burns tribute yearbook highlights "
                 "photos to video collage",
    "joinsplit": "join split merge combine stitch together concat concatenate append cut chop divide parts "
                 "pieces segments separate break long recording clips",
    "cleanup": "audio cleanup clean noise hiss hum buzz background echo voice speech clearer clarity "
               "podcast interview microphone mic recording loud quiet volume level normalise normalize "
               "silence pauses dead air enhance improve sound fix",
    "record": "record recorder recording screen capture screencast webcam camera cam zoom teams tutorial "
              "lesson demo how to video desktop window meeting",
    "qr": "qr code qrcode barcode scan scanner link url wifi wi-fi password email contact vcard poster "
          "flyer sign print logo",
    "bgremove": "background remover remove backdrop cut out cutout cut-out portrait headshot head shot staff "
                "photo id card lanyard profile picture person people transparent png green screen blur "
                "replace erase delete bg removebg canva",
}

_word = re.compile(r"[a-z0-9]+")


def _words(text: str) -> list[str]:
    return _word.findall(text.lower())


def _vocab(tool: tuple) -> list[str]:
    key, title, blurb, _icon, _colour, kw = tool
    return sorted(set(_words(f"{title} {blurb} {kw} {SYNONYMS.get(key, '')}")))


def _match(q: str, vocab: list[str], title_words: set[str]) -> float:
    """How well one typed word matches a tool (0 = not at all)."""
    best = 0.0
    for v in vocab:
        if q == v:
            s = 3.0
        elif len(q) >= 2 and v.startswith(q):
            s = 2.4                                   # typing in progress: "shr" -> shrink
        elif len(q) >= 4 and q in v:
            s = 1.8
        elif len(q) >= 4 and len(v) >= 4:
            r = difflib.SequenceMatcher(None, q, v).ratio()
            s = 2.0 * r if r >= 0.78 else 0.0         # typos: "compres", "backround", "slidshow"
        else:
            s = 0.0
        if s and v in title_words:
            s += 0.6                                  # words in the tool's name count a bit more
        best = max(best, s)
    return best


def rank(query: str, tools: list[tuple]) -> list[str]:
    """Tool keys, best match first. An empty query keeps the normal order."""
    qs = [w for w in _words(query) if w not in {"a", "an", "the", "to", "of", "my", "i", "want", "make", "how",
                                                 "do", "can", "for", "with", "and", "into", "from", "it"}]
    if not qs:
        return [t[0] for t in tools] if not query.strip() else []
    scored = []
    for i, t in enumerate(tools):
        vocab = _vocab(t)
        tw = set(_words(t[1]))
        parts = [_match(q, vocab, tw) for q in qs]
        hits = sum(1 for p in parts if p > 0)
        if not hits:
            continue
        score = sum(parts) + 1.5 * hits             # matching more of the words matters most
        scored.append((score, -i, t[0]))
    scored.sort(reverse=True)
    if not scored:
        return []
    top = scored[0][0]
    # keep the good matches; drop weak ones that only matched one vague word
    return [k for s, _i, k in scored if s >= top * 0.45]
