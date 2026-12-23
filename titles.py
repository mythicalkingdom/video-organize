"""Guess the show a new file belongs to, tidy its title, and look up standard titles.

The standard titles come from TVmaze (https://www.tvmaze.com, CC BY-SA), which
needs no account. Only the show's name is sent to it.
"""

import difflib
import json
import os
import re
import urllib.parse
import urllib.request
from collections import Counter

import fixes
import scan

API = "https://api.tvmaze.com"
# Words added by web sites and recorders, never part of a title.
BANNERS = [
    r"[\(\[]\s*no\s+ads\s*[\)\]]",
    r"\b(watch\s+)?(full\s+)?(episodes?\s+)?(online\s+(for\s+)?free|free\s+online)\b",
    r"\bwatch\s+(it\s+)?online\b",
    r"\b(watch\s+)?full\s+episodes?\b",
    r"\bstream(ing)?\s+online\b",
    r"\bwww\.[\w-]+(\.\w+)+\b",
    r"\b[\w-]+\.(com|net|org)\b",
    r"[\(\[](19|20)\d\d[\)\]]",                 # the year it was shown
    r"\s-\s*youtube\s*$",
]
# Everything from the first of these on describes the recording.
TECHNICAL = re.compile(r"(^|[ ._\-\(\[])(480p|576p|720p|1080p|2160p|web[ .-]?dl|webrip|hdtv|blu-?ray|bdrip|"
                       r"dvdrip|x26[45]|h\.?26[45]|hevc)(?![a-z0-9]).*$", re.I)


def clean_title(text):
    """A title without site banners or recording details."""
    if " " not in text and (text.count(".") > 1 or "_" in text):    # Dots.Or_underscores for spaces
        text = re.sub(r"[._]+", " ", text)
    text = TECHNICAL.sub("", text)
    for banner in BANNERS:
        text = re.sub(banner, " ", text, flags=re.I)
    return re.sub(r"\s+", " ", text).strip(" -_|,[(")


def show_in_name(path):
    """The show a file name starts with, or "" when it does not say."""
    stem = os.path.splitext(os.path.basename(path))[0]
    match = scan.EPISODE.search(stem) or fixes.NUMBERED.search(stem)
    return clean_title(stem[:match.start()]) if match else ""


def guess_show(paths):
    """The show name most of these files start with."""
    names = Counter(filter(None, map(show_in_name, paths)))
    return names.most_common(1)[0][0] if names else ""


def _key(name):
    return "".join(scan.words(re.sub(r"\[[^\]]*\]|[\(\)]", " ", name)))


def match_show(name, shows):
    """Which of the shows ("tv/Name" keys) is meant, or None when none is close."""
    wanted = _key(name)
    if not wanted:
        return None
    keys = {show: _key(show.split("/", 1)[-1]) for show in shows}
    exact = [show for show, key in keys.items() if key == wanted]
    if exact:
        return exact[0]
    close = difflib.get_close_matches(wanted, keys.values(), n=1, cutoff=0.88)
    return next((show for show, key in keys.items() if close and key == close[0]), None)


def get(path, **query):
    url = API + path + ("?" + urllib.parse.urlencode(query) if query else "")
    request = urllib.request.Request(url, headers={"User-Agent": "video-organize"})
    with urllib.request.urlopen(request, timeout=30) as reply:
        return json.load(reply)


def search(name, year=None):
    """[(id, "Name (year)")] of the shows with this name, the likeliest first."""
    plain = re.sub(r"\[[^\]]*\]|\((19|20)\d\d\)", "", name).strip()
    found = [r["show"] for r in get("/search/shows", q=plain)]
    exact = [s for s in found if _key(s["name"]) == _key(plain)]
    chosen = exact or found[:5]
    if year:                        # a stable sort: the matching year moves to the top
        chosen.sort(key=lambda s: not (s.get("premiered") or "").startswith(str(year)))
    return [(s["id"], f"{s['name']} ({(s.get('premiered') or '?')[:4]})") for s in chosen]


def episodes(show_id):
    """{(season, episode): title}"""
    return {(e["season"], e["number"]): e["name"] for e in get(f"/shows/{int(show_id)}/episodes")
            if e.get("number") and e.get("name")}


def differs(ours, standard):
    """Whether a file's own title looks like a different episode from the standard one."""
    a, b = scan.words(ours), scan.words(standard)
    if not a or not b or set(a) <= set(b) or set(b) <= set(a):
        return False
    return difflib.SequenceMatcher(None, "".join(a), "".join(b)).ratio() < 0.6
