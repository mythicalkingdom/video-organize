"""Identify new movie files and file each into its own folder in a movie library."""

import datetime
import os
import re
import shutil
import subprocess
from dataclasses import dataclass

import fixes
import importer
import runtimes
import scan
import settings


@dataclass
class Film:
    title: str
    year: int = None
    tmdb: str = ""
    imdb: str = ""
    minutes: float = None

    @property
    def tag(self):
        return f"[tmdbid-{self.tmdb}]" if self.tmdb else f"[imdbid-{self.imdb}]" if self.imdb else ""

    @property
    def name(self):
        """The folder name Jellyfin recommends."""
        title = scan.drop_article(self.title)
        name = fixes.safe_name(f"{title} ({self.year})" if self.year else title)
        return f"{name} {self.tag}".strip()

    def __str__(self):
        length = f", {round(self.minutes)} min" if self.minutes else ""
        return f"{self.title} ({self.year or '?'}){length}"


def libraries(cfg, jf=None):
    """{display name: folder} of the places a movie can go."""
    roots = [r for r, kind in settings.folders(cfg) if kind == "movies"]
    found = {}
    if jf:
        try:
            for library in jf.get("/Library/VirtualFolders"):
                if library.get("CollectionType") != "movies":
                    continue
                for location in library["Locations"]:
                    path = os.path.normpath(jf.local_path(location))
                    if os.path.isdir(path) and any((path + os.sep).startswith(r + os.sep) for r in roots):
                        found[f"{library['Name']}  ({path})"] = path
        except OSError:
            pass
    if not found:
        found = {f"{os.path.basename(r)}  ({r})": r for r in roots if os.path.isdir(r)}
    return dict(sorted(found.items(), key=lambda entry: entry[0].lower()))


def guess(path):
    """(title, year or None, version label) from a file name."""
    stem = os.path.splitext(os.path.basename(path))[0]
    plain, label = fixes.split_format(stem)
    text = re.sub(r"[_]+|\.(?!\s)", " ", plain)
    year = None
    now = datetime.date.today().year
    for match in reversed(list(re.finditer(r"[(\[]((?:19|20)\d\d)[)\]]|(?<=\s)((?:19|20)\d\d)\s*$", text))):
        number = int(match[1] or match[2])
        if number <= now + 1:
            year, text = number, text[:match.start()] + text[match.end():]
            break
    return re.sub(r"\s+", " ", text).strip(" -"), year, label


def file_minutes(path):
    """Length of a video, if ffprobe is installed."""
    if not shutil.which("ffprobe"):
        return None
    try:
        out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                              "-of", "default=nw=1:nk=1", path], capture_output=True, text=True, timeout=120,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))     # Windows
        return float(out.stdout.strip()) / 60
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None


def search(jf, title):
    """Films offered for a title, with running times where known."""
    films = {}
    for result in jf.search_movie(None, title):
        ids = result.get("ProviderIds") or {}
        if ids.get("Tmdb"):
            films.setdefault(ids["Tmdb"], Film(result["Name"], result.get("ProductionYear"),
                                               ids["Tmdb"], ids.get("Imdb", "")))
    try:
        lengths = runtimes.wikidata_minutes(list(films))
    except OSError:
        lengths = {}
    for tmdb, film in films.items():
        film.minutes = lengths[tmdb][0] if lengths.get(tmdb) else None
    return list(films.values())


def pick(title, year, minutes, films):
    """(film or None, note). None when it is not clear which film this is."""
    same = [f for f in films if scan.words(f.title) == scan.words(title)]
    if year:
        same = [f for f in same if f.year and abs(f.year - year) <= 1]
        exact = [f for f in same if f.year == year]
        same = exact or same

    def differs(film):
        return abs(film.minutes - minutes) if film.minutes and minutes else None

    close = sorted((f for f in same if differs(f) is not None and differs(f) <= runtimes.tolerance(minutes)),
                   key=differs)
    if len(same) == 1:
        film = same[0]
        if differs(film) is not None and not close:
            return (film, "length differs") if year else (None, "")
        return film, "" if year or close else "only film found with this title"
    if close and (len(close) == 1 or differs(close[1]) - differs(close[0]) >= 3):
        return close[0], "chosen by length"
    return None, ""


def holdings(folders):
    """{id tag: folder} for movies already filed under the libraries."""
    found = {}
    for library in folders:
        for parent, dirs, _ in os.walk(library):
            dirs[:] = [d for d in dirs if d != scan.SET_ASIDE]
            for name in dirs:
                match = re.search(r"\[(?:tmdb|imdb)id-[^\]]+\]", name)
                if match:
                    found[match[0]] = os.path.join(parent, name)
    for path, item in fixes.jellyfin_items().items():       # not yet in folders of their own
        ids = item.get("ProviderIds") or {}
        if ids.get("Tmdb") and os.path.isfile(path):
            found.setdefault(f"[tmdbid-{ids['Tmdb']}]", path)
    return found


def plan(entries, library, have=None):
    """entries: [(source, Film or None, label)]. Returns [(importer.Item, note)]."""
    have = have or {}
    folders, planned, taken = fixes.Folders(), [], set()
    for source, film, label in entries:
        ext = os.path.splitext(source)[1].lower()
        stem = os.path.splitext(os.path.basename(source))[0]
        item, note = importer.Item(source), ""
        label = fixes.safe_name(label.strip(" []"))
        if film:
            folder = os.path.join(library, film.name)
            base = f"{film.name} - [{label}]" if label else film.name
            item.target = os.path.join(folder, base + ext)
        if not os.path.isfile(source):
            item.problem = "file is no longer there"
        elif not ext:
            item.problem = "no file extension"
        elif importer.being_written(source):
            item.problem = importer.being_written(source)
        elif fixes.PART.search(stem):
            item.problem = "one of several parts: add by hand"
        elif fixes.EXTRA.search(stem):
            item.problem = "looks like a trailer or extra"
        elif not film:
            item.problem = "choose the film"
        else:
            names = folders.names(folder)
            videos = [n for n in names.values() if scan.is_video(n)]
            if item.target.lower() in taken:
                item.problem = "same name twice: give a version label"
            elif any(os.path.splitext(n)[0].lower() == base.lower() for n in videos):
                item.problem = "you have this: give a version label"
            elif videos:
                note = "added as another version"
            elif film.tag in have:
                note = "you already have it: " + have[film.tag]
            taken.add(item.target.lower())
            item.extras = [(os.path.join(os.path.dirname(source), name), os.path.join(folder, base + rest))
                           for name, rest in fixes.companions(source, folders)]
        planned.append((item, note))
    return planned
