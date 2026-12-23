"""Size, running time and picture size of video files, for comparing copies."""

import json
import os
import shutil
import subprocess

import settings

CACHE = os.path.join(settings.DATA_DIR, "media_info.json")
_cache = None


def available():
    return shutil.which("ffprobe") is not None


def probe(path):
    """(seconds, width, height) as ffprobe reports them; zeros for what it cannot tell."""
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                          "format=duration:stream=width,height", "-of", "json", path],
                         capture_output=True, text=True, timeout=120,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))     # Windows
    data = json.loads(out.stdout or "{}")
    stream = (data.get("streams") or [{}])[0]
    try:
        seconds = float(data.get("format", {}).get("duration", 0))
    except ValueError:
        seconds = 0.0
    return seconds, stream.get("width", 0), stream.get("height", 0)


def info(path):
    """(size text, length text, resolution text), remembered until the file changes."""
    global _cache
    if _cache is None:
        try:
            with open(CACHE, encoding="utf-8") as f:
                _cache = json.load(f)
        except (OSError, ValueError):
            _cache = {}
    try:
        status = os.stat(path)
    except OSError:
        return "gone", "", ""
    key = [status.st_size, int(status.st_mtime)]
    found = _cache.get(path)
    if not found or found[0] != key:
        if not available() or os.path.isdir(path):
            return size_text(status.st_size), "", ""
        try:
            found = _cache[path] = [key, probe(path)]
        except (OSError, ValueError, subprocess.TimeoutExpired):
            return size_text(status.st_size), "?", "?"
    seconds, width, height = found[1]
    return (size_text(status.st_size), length_text(seconds),
            f"{width}x{height}" if width and height else "?")


def size_text(size):
    return f"{size / 1e9:.2f} GB" if size >= 1e9 else f"{size / 1e6:.0f} MB"


def length_text(seconds):
    if not seconds:
        return "?"
    minutes, seconds = divmod(int(round(seconds)), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02}:{seconds:02}" if hours else f"{minutes}:{seconds:02}"


def save():
    if _cache is None:
        return
    os.makedirs(os.path.dirname(CACHE), mode=0o700, exist_ok=True)
    with open(CACHE + ".new", "w", encoding="utf-8") as f:
        json.dump(dict(_cache), f)
    os.replace(CACHE + ".new", CACHE)
