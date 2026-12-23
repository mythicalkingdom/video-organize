"""Preview, apply and undo renames and moves.

To add a fix: write a function that takes a list of file paths and returns the
proposed Changes, and list it in FIXES under the check's code.
"""

import datetime
import json
import os
import re
import shutil
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field

import scan
import settings
from jellyfin import Jellyfin

JOURNAL_DIR = os.path.join(settings.DATA_DIR, "journal")

# Bracketed text that describes the copy, not the film: kept as a version label.
QUALITY = re.compile(r"\s*-?\s*\[([^\]]*(?:dvd|blu[ -]?ray|720|1080|2160|4k|uhd|3d|sbs|tab|mvc)[^\]]*)\]", re.I)
PART = re.compile(r"(?<![a-z])(part|pt|disc|disk|cd)[ _.-]?(\d+[a-d]?|[ivx]+)(?![a-z0-9])", re.I)
EXTRA = re.compile(r"[ _.-](trailer|sample|featurette|extra)$", re.I)
# The same, written without brackets: "Shrek 3 3D". Losing it would hide which copy is 3D.
BARE_FORMAT = re.compile(r"(?<![a-z0-9])(3d|sbs|tab|mvc|720p|1080p|2160p)(?![a-z0-9])", re.I)
FORMAT_WORDS = {"3d", "sbs", "tab", "mvc", "720p", "1080p"}
# What may follow a video's name in the name of a file that belongs to it.
COMPANION = re.compile(r"(-(poster|fanart|thumb|banner|logo|backdrop))?(\.[a-z]{2,3})?(\.(forced|sdh|default))?"
                       r"(\.(nfo|srt|sub|idx|ass|ssa|smi|vtt|sup|mks|mka|ac3|eac3|dts|jpg|jpeg|png|webp|tbn)|\.trickplay)", re.I)


@dataclass
class Change:
    old: str
    new: str
    problem: str = ""           # why it cannot be applied; empty if it can
    note: str = ""              # why it should be looked at before applying
    year: str = ""              # release year of the film it was identified as
    tidy: bool = False          # remove the folder it leaves if that is then empty
    marker: str = ""            # an empty file that must exist in the destination
    extras: list = field(default_factory=list)      # companion files: (old, new)


class Folders:
    """Directory listings, remembered so a preview of thousands of files is quick."""

    def __init__(self):
        self.cache = {}

    def names(self, folder):
        """lower-case name -> actual name. Windows and Samba ignore case."""
        if folder not in self.cache:
            try:
                self.cache[folder] = {n.lower(): n for n in os.listdir(folder)}
            except OSError:
                self.cache[folder] = {}
        return self.cache[folder]

    def has(self, path):
        folder, name = os.path.split(path)
        return self.names(folder).get(name.lower()) == name


def check(old, new, folders=None):
    """Why moving old to new would be unsafe, or an empty string."""
    folders = folders or Folders()
    if not folders.has(old):
        return "file is no longer there"
    parent, name = os.path.split(new)
    above, folder = os.path.split(parent)
    if os.path.dirname(old) == parent and os.path.basename(old).lower() == name.lower():
        # Only the capitals change, so the "taken" name is normally the file itself.
        # Read the listing; looking the new spelling up would upset a Samba mount (see rename).
        return "new name is taken" if name in os.listdir(parent) else ""
    existing = folders.names(above).get(folder.lower())
    if existing and existing != folder:
        return f"folder '{existing}' differs only in capitals"
    if name.lower() in folders.names(parent):
        return "new name is taken"
    return ""


# ---- missing dot
def add_dot(path):
    folder, name = os.path.split(path)
    match = scan.NO_DOT.search(name)
    if not match:
        return None
    stem = name[:match.start(1)].rstrip()
    return os.path.join(folder, f"{stem}.{match[1]}") if stem else None


def plan_dots(paths):
    changes, folders, targets = [], Folders(), set()
    for old in paths:
        new = add_dot(old)
        if new:
            change = Change(old, new, check(old, new, folders))
            if not change.problem and new.lower() in targets:
                change.problem = "another file would get the same name"
            targets.add(new.lower())
            changes.append(change)
    return changes


# ---- one folder per movie
def safe_name(text):
    text = text.replace(":", " ")
    text = re.sub(r'[<>"/\\|?*\x00-\x1f]', "", text)
    return re.sub(r"\s+", " ", text).strip(" .")


_snapshot = (None, {})


def jellyfin_items(types=("Movie", "Video", "MusicVideo")):
    """file path -> item of the given types, from the newest scan's Jellyfin snapshot (empty without one)."""
    global _snapshot
    last = scan.latest_scan()
    source = os.path.join(last[0], "jellyfin_snapshot.json") if last else ""
    if not os.path.isfile(source):
        return {}
    if _snapshot[0] != (source, types):
        with open(source, encoding="utf-8") as f:
            data = json.load(f)
        jf = Jellyfin(settings.load())
        known = {}
        for item in data["items"]:
            if item["Type"] not in types or not item.get("Path"):
                continue
            known[jf.local_path(item["Path"])] = item
            for media in item.get("MediaSources") or []:
                if media.get("Path"):
                    known.setdefault(jf.local_path(media["Path"]), item)
            for part in item.get("PartPaths") or []:
                known.setdefault(jf.local_path(part), item)
        _snapshot = ((source, types), known)
    return _snapshot[1]


def split_format(stem, keep=""):
    """(name without format markers, label) for a movie file name.

    Markers may be bracketed ("[3D MVC]") or bare ("Shrek 3 3D"). keep is a title
    whose own words are not markers.
    """
    words = [w for group in QUALITY.findall(stem) for w in group.split()]
    plain = QUALITY.sub("", stem)
    bare = BARE_FORMAT.findall(plain)
    if "3d" not in (w.lower() for w in bare):       # "tab" alone is an ordinary word
        bare = [w for w in bare if w.lower() not in ("sbs", "tab", "mvc")]
    own = {w.lower() for w in BARE_FORMAT.findall(keep)}
    bare = [w for w in bare if w.lower() not in own]
    if bare:
        drop = {w.lower() for w in bare}
        # Each marker goes with the separator before it; others in the name stay.
        plain = re.sub(r"[ _.-]*" + BARE_FORMAT.pattern,
                       lambda m: "" if m[1].lower() in drop else m[0], plain, flags=re.I)
    label = " ".join({w.lower(): w for w in words + bare}.values())
    return plain.strip(" -_."), label


def movie_target(path, item):
    """(folder name, version label, id tag, note) for a movie file."""
    stem = os.path.splitext(os.path.basename(path))[0]
    ids_title = (item or {}).get("Name", "") if (item or {}).get("ProviderIds") else ""
    plain, label = split_format(stem, ids_title)
    ids = (item or {}).get("ProviderIds") or {}
    tag = (f"[tmdbid-{ids['Tmdb']}]" if ids.get("Tmdb") else
           f"[imdbid-{ids['Imdb']}]" if ids.get("Imdb") else "")
    if not tag:
        # Not identified: keep the file's own name, nothing from a guess.
        return safe_name(scan.drop_article(plain)), label, "", "no online ID" if item else ""
    title, year = item["Name"], item.get("ProductionYear")
    short = scan.drop_article(title)
    name = safe_name(f"{short} ({year})" if year else short)
    notes = []
    wanted = scan.YEAR.search(stem)
    if wanted and year and abs(int(wanted[1]) - year) > 1:
        notes.append("year differs")
    ours = "".join(w for w in scan.words(plain) if w not in FORMAT_WORDS)
    if ours not in ("".join(scan.words(t)) for t in (title, item.get("OriginalTitle") or title)):
        notes.append("title differs")
    return f"{name} {tag}", label, tag, ", ".join(notes)


def companions(video, folders):
    """Files that belong to this video alone, such as its NFO and subtitles."""
    folder, name = os.path.split(video)
    stem = os.path.splitext(name)[0]
    names = folders.names(folder).values()
    if any(n != name and os.path.splitext(n)[0].lower() == stem.lower()
           and os.path.splitext(n)[1].lower() in scan.VIDEO_EXT for n in names):
        return []                       # shared with another video: leave them
    return [(n, n[len(stem):]) for n in sorted(names)
            if n.startswith(stem) and COMPANION.fullmatch(n[len(stem):])]


def plan_movie_folders(paths):
    known, folders = jellyfin_items(), Folders()
    changes, targets, ids_here = [], set(), defaultdict(set)
    years = defaultdict(set)            # title -> release years Jellyfin has for it
    for item in known.values():
        if item.get("ProductionYear"):
            years[tuple(scan.words(item["Name"]))].add(item["ProductionYear"])
    for old in paths:
        if not folders.has(old):
            continue
        parent, filename = os.path.split(old)
        stem, ext = os.path.splitext(filename)
        item = known.get(old)
        folder, label, tag, note = movie_target(old, item)
        if known and not item:
            note = "not in the last Jellyfin scan"
        year = item.get("ProductionYear") if tag else None
        # A remake is easy to pick by mistake when the file name has no year.
        if year and not scan.YEAR.search(stem) and len(years[tuple(scan.words(item["Name"]))]) > 1:
            note = ", ".join(filter(None, [note, "title has two years"]))
        base = f"{folder} - [{label}]" if label else folder
        new = os.path.join(parent, folder, base + ext.lower())
        change = Change(old, new, note=note, year=str(year or ""))
        if (item or {}).get("PartPaths") or PART.search(stem):
            change.problem = "one of several parts: move by hand"
        elif EXTRA.search(stem):
            change.problem = "looks like a trailer or extra: move by hand"
        elif not ext:
            change.problem = "add the missing dot first"
        elif scan.words(os.path.basename(parent)) == scan.words(QUALITY.sub("", stem)):
            change.problem = "already in a folder of its own name"
        else:
            change.problem = check(old, new, folders)
        if not change.problem and new.lower() in targets:
            change.problem = "another file would get the same name"
        targets.add(new.lower())
        change.extras = [(os.path.join(parent, name), os.path.join(parent, folder, base + rest))
                         for name, rest in companions(old, folders)]
        if tag:
            ids_here[parent, tag].add(tuple(scan.words(QUALITY.sub("", stem))))
        changes.append(change)
    for change in changes:
        for (parent, tag), names in ids_here.items():
            if len(names) > 1 and os.path.dirname(change.old) == parent and tag in change.new:
                change.note = ", ".join(filter(None, [change.note, "another file here has this ID"]))
    return changes


# ---- versions of one movie
def plan_versions(paths):
    """Bring the versions of each movie together in one folder, named as Jellyfin wants."""
    known, folders = jellyfin_items(), Folders()
    movies = defaultdict(list)
    years = defaultdict(set)            # title -> release years Jellyfin has for it
    for item in known.values():
        if item.get("ProductionYear"):
            years[tuple(scan.words(item["Name"]))].add(item["ProductionYear"])
    for path in paths:
        if path in known and folders.has(path):
            movies[known[path]["Id"] if not (known[path].get("ProviderIds") or {}).get("Tmdb")
                   else known[path]["ProviderIds"]["Tmdb"]].append(path)
    changes, targets = [], set()
    for copies in movies.values():
        if len(copies) < 2:
            continue

        def own_folder(path):
            """Whether this copy already has a folder for just this movie."""
            name = re.sub(r"\[[^\]]*\]", "", os.path.basename(os.path.dirname(path)))
            return scan.words(name) == scan.words(known[path]["Name"])

        # Prefer a copy outside the 3D libraries, then one that has its folder already.
        best = min(copies, key=lambda p: (bool(scan.THREE_D.search(os.path.dirname(p))), not own_folder(p), p))
        home = os.path.dirname(best)
        if not own_folder(best):
            home = os.path.join(home, movie_target(best, known[best])[0])
        for old in sorted(copies):
            parent, filename = os.path.split(old)
            stem, ext = os.path.splitext(filename)
            _, label, _, note = movie_target(old, known[old])
            # A remake is easy to pick by mistake when the file name has no year.
            if not scan.YEAR.search(stem) and len(years[tuple(scan.words(known[old]["Name"]))]) > 1:
                note = ", ".join(filter(None, [note, "title has two years"]))
            # A 3D library's name may say which kind of 3D the file name leaves out.
            library = os.path.basename(os.path.dirname(parent) if own_folder(old) else parent)
            if scan.THREE_D.search(library):
                have = set(re.findall(r"[a-z0-9]+", label.lower()))
                label = " ".join([label] + [w for w in BARE_FORMAT.findall(library) if w.lower() not in have]).strip()
            name = os.path.basename(home)
            new = os.path.join(home, (f"{name} - [{label}]" if label else name) + ext.lower())
            if new == old:
                targets.add(new.lower())
                continue
            change = Change(old, new, note=note, tidy=own_folder(old) and parent != home)
            if PART.search(stem):
                change.problem = "one of several parts: move by hand"
            elif EXTRA.search(stem):
                change.problem = "looks like a trailer or extra: move by hand"
            elif not ext:
                change.problem = "add the missing dot first"
            else:
                change.problem = check(old, new, folders)
            if not change.problem and new.lower() in targets:
                change.problem = "another file would get the same name"
            targets.add(new.lower())
            change.extras = [(os.path.join(parent, n), os.path.join(home, os.path.splitext(os.path.basename(new))[0] + rest))
                             for n, rest in companions(old, folders)]
            changes.append(change)
    return changes


# ---- episode files without SxxEyy
NUMBERED = re.compile(r"(?<![a-z0-9])Episode[ _.]*(\d{1,3})(?![0-9])", re.I)
LECTURE = re.compile(r"(?<![a-z0-9])Lect(?:ure)?[ _.]*(\d{1,3})(?![0-9])", re.I)


def plan_episode_names(paths):
    folder_list = settings.folders(settings.load())
    known, folders = jellyfin_items(("Episode",)), Folders()
    changes, targets = [], set()
    for old in paths:
        if not folders.has(old):
            continue
        parent, filename = os.path.split(old)
        stem, ext = os.path.splitext(filename)
        root, kind = next(((r, k) for r, k in folder_list if old.startswith(r + os.sep)), ("", ""))
        season_dir = scan.SEASON_DIR.match(os.path.basename(parent))
        season = int(season_dir[1]) if season_dir else 1 if kind == "courses" else None
        numbered = NUMBERED.search(stem)
        lecture = LECTURE.search(stem) if kind == "courses" else None
        match = numbered or lecture
        if not match or season is None or not ext:
            changes.append(Change(old, "", "no episode number in the name" if not match else
                                  "no Season folder to take the season from" if season is None else
                                  "add the missing dot first"))
            continue
        number = int(match[1])
        code = f"S{season:02}E{number:02}"
        if lecture and not numbered:
            # Lecture files are named after the course folder, like the other courses.
            new_stem = f"{os.path.relpath(old, root).split(os.sep)[0]} {code}"
        else:
            new_stem = stem[:match.start()] + code + stem[match.end():]
        new = os.path.join(parent, new_stem + ext)
        change = Change(old, new, check(old, new, folders))
        for name in folders.names(parent).values():
            other = scan.EPISODE.search(name)
            if other and scan.is_video(name) and (int(other[1]), int(other[2])) == (season, number):
                change.problem = f"{code} already exists in this folder"
        if not change.problem and (parent, code) in targets:
            change.problem = f"another file would also be {code}"
        targets.add((parent, code))
        item = known.get(old)
        # Jellyfin's numbers for course files without SxxEyy are meaningless.
        if kind == "tv" and item and item.get("IndexNumber") not in (None, number):
            change.note = f"Jellyfin has episode {item['IndexNumber']}"
        change.extras = [(os.path.join(parent, name), os.path.join(parent, new_stem + rest))
                         for name, rest in companions(old, folders)]
        changes.append(change)
    return changes


# ---- episode in the wrong season folder
def plan_season_folders(paths):
    folders, changes, targets = Folders(), [], set()
    for old in paths:
        if not folders.has(old):
            continue
        parent, name = os.path.split(old)
        match = scan.EPISODE.search(name)
        current = scan.SEASON_DIR.match(os.path.basename(parent))
        if not match or not current:
            continue
        season, number = int(match[1]), int(match[2])
        if season == int(current[1]):
            continue
        # The file name says which season; keep the show's "Season_" or "Season " style.
        gap = os.path.basename(parent)[len("Season")]
        folder = os.path.join(os.path.dirname(parent), f"Season{gap}{season:02}")
        new = os.path.join(folder, name)
        change = Change(old, new, check(old, new, folders), tidy=True)
        if not change.problem and new.lower() in targets:
            change.problem = "another file would get the same name"
        targets.add(new.lower())
        for other in folders.names(folder).values():
            found = scan.EPISODE.search(other)
            if found and scan.is_video(other) and (int(found[1]), int(found[2])) == (season, number):
                change.note = "that season already has this episode"
        change.extras = [(os.path.join(parent, n), os.path.join(folder, n))
                         for n, _ in companions(old, folders)]
        changes.append(change)
    return changes


# ---- stray files
def plan_stray(paths):
    """Move leftovers into a folder Jellyfin ignores, keeping their relative place."""
    folder_list = settings.folders(settings.load())
    folders, changes = Folders(), []
    for old in paths:
        root = next((r for r, _ in folder_list if old.startswith(r + os.sep)), None)
        keep = not scan.is_video(old) and not scan.is_stray(old)         # from an older scan
        if root and folders.has(old) and not keep:
            new = os.path.join(root, scan.SET_ASIDE, os.path.relpath(old, root))
            marker = os.path.join(root, scan.SET_ASIDE, ".ignore")      # tells Jellyfin to skip it
            changes.append(Change(old, new, check(old, new, folders), marker=marker))
    return changes


# ---- one spelling of the show name
def plan_show_names(paths):
    """Looks at every episode of the shows concerned, not only the flagged files."""
    folder_list = settings.folders(settings.load())
    shows = set()
    for path in paths:
        root = next((r for r, _ in folder_list if path.startswith(r + os.sep)), None)
        if root:
            shows.add(os.path.join(root, os.path.relpath(path, root).split(os.sep)[0]))
    folders, changes, targets = Folders(), [], set()
    for show in sorted(shows):
        found = []
        for parent, _, names in os.walk(show):
            for name in names:
                match = scan.EPISODE.search(name)
                if match and scan.is_video(name):
                    found.append((parent, name, match.start()))
        wanted = scan.show_name(Counter(name[:start] for _, name, start in found), os.path.basename(show))
        if not wanted:
            continue
        for parent, name, start in sorted(found):
            if name[:start] == wanted + " ":
                continue
            new_name = f"{wanted} {name[start:]}"
            old, new = os.path.join(parent, name), os.path.join(parent, new_name)
            change = Change(old, new, check(old, new, folders))
            if not change.problem and new.lower() in targets:
                change.problem = "another file would get the same name"
            targets.add(new.lower())
            stem, new_stem = os.path.splitext(name)[0], os.path.splitext(new_name)[0]
            change.extras = [(os.path.join(parent, n), os.path.join(parent, new_stem + rest))
                             for n, rest in companions(old, folders) if n.startswith(stem)]
            changes.append(change)
    return changes


# ---- name a movie after what Jellyfin says it is
def plan_jellyfin_names(paths):
    """Title, year and ID from Jellyfin. A folder that belongs to the movie is renamed with it."""
    known, folders = jellyfin_items(), Folders()
    changes, targets = [], set()
    for old in paths:
        if not folders.has(old):
            continue
        parent, filename = os.path.split(old)
        stem, ext = os.path.splitext(filename)
        item = known.get(old)
        name, label, tag, note = movie_target(old, item)
        if os.path.isdir(old) or not tag or item.get("PartPaths"):
            why = ("a folder: rename it by hand" if os.path.isdir(old) else
                   "one of several parts: rename by hand" if tag else "not identified in the last scan")
            changes.append(Change(old, old, why))
            continue
        base = f"{name} - [{label}]" if label else name
        entries = sorted(folders.names(parent).values())
        videos = [n for n in entries if scan.is_video(n)]
        folder_words = scan.words(split_format(os.path.basename(parent))[0])
        own = folder_words == scan.words(split_format(stem)[0])
        folder = os.path.join(os.path.dirname(parent), name) if own else parent
        change = Change(old, os.path.join(folder, base + ext.lower()), year=str(item.get("ProductionYear") or ""),
                        note=", ".join(what for what, found in (("title changes", "title differs"),
                                                                 ("year changes", "year differs"))
                                       if found in note), tidy=folder != parent)
        if folder != parent and len(videos) == 1:       # everything in its folder goes along
            if any(os.path.isdir(os.path.join(parent, n)) for n in entries):
                change.problem = "its folder has subfolders: rename by hand"
            change.extras = [(os.path.join(parent, n), os.path.join(
                folder, base + n[len(stem):] if n.startswith(stem) else n)) for n in entries if n != filename]
        else:
            change.extras = [(os.path.join(parent, n), os.path.join(folder, base + rest))
                             for n, rest in companions(old, folders)]
        if change.new == old:
            change.problem = "already has Jellyfin's name"
        change.problem = change.problem or check(old, change.new, folders)
        if not change.problem and change.new.lower() in targets:
            change.problem = "another file would get the same name"
        targets.add(change.new.lower())
        changes.append(change)
    return changes


# ---- removing broken videos and stray files
def still_broken(path):
    """False once a good file has replaced the one the scan found."""
    try:
        return not os.path.islink(path) and os.path.isfile(path) and os.path.getsize(path) < scan.TOO_SMALL
    except OSError:
        return False


def still_stray(path):
    """A leftover that is still there, never a video or a video's companion."""
    return not os.path.islink(path) and os.path.isfile(path) and scan.is_stray(path)


def still_copy(path):
    """A video that is still there, so one of the copies can be removed."""
    return not os.path.islink(path) and os.path.isfile(path) and scan.is_video(path)


def plan_copies(paths):
    """Set copies of a video aside, each with its NFO, subtitles and pictures."""
    folders, changes = Folders(), plan_stray(paths)
    for change in changes:
        parent, target = os.path.dirname(change.old), os.path.dirname(change.new)
        change.extras = [(os.path.join(parent, name), os.path.join(target, name))
                         for name, _ in companions(change.old, folders)]
    return changes


def still_empty(path):
    """A folder with no file anywhere inside it."""
    return (os.path.isdir(path) and not os.path.islink(path)
            and not any(files for _, _, files in os.walk(path)))


COPIES = ("duplicate", "duplicate_episode")     # their NFO, subtitles and pictures go with them
REMOVABLE = {"broken": still_broken, "stray": still_stray, "empty_folder": still_empty,
             "duplicate": still_copy, "duplicate_episode": still_copy}      # check code -> may it still go?


def delete(code, paths, log=lambda path, error: None):
    """Delete for good; there is no undo. Returns the files deleted."""
    deleted = []
    for path in paths:
        error = ""
        if not REMOVABLE[code](path):
            error = "it is gone, or is no longer what the scan found"
        else:
            try:
                extras = companions(path, Folders()) if code in COPIES else []
                if os.path.isdir(path):
                    for folder, _, _ in os.walk(path, topdown=False):
                        os.rmdir(folder)        # refuses anything that is not empty
                else:
                    os.remove(path)
                deleted.append(path)
                for name, _ in extras:
                    extra = os.path.join(os.path.dirname(path), name)
                    if os.path.isdir(extra) and not os.path.islink(extra):
                        shutil.rmtree(extra)        # Jellyfin's .trickplay pictures
                    else:
                        os.remove(extra)
            except OSError as failure:
                error = failure.strerror
        log(path, error)
    return deleted


# ---- leading "A", "An" or "The"
def plan_articles(paths):
    """Rename movie folders and files and show folders. A movie folder's files go with it."""
    movie_roots = tuple(r + os.sep for r, kind in settings.folders(settings.load()) if kind == "movies")
    folders, changes, targets = Folders(), [], set()
    for old in paths:
        parent, name = os.path.split(old)
        if not folders.has(old) or scan.drop_article(name) == name:
            continue
        new = os.path.join(parent, scan.drop_article(name))
        change = Change(old, new, check(old, new, folders))
        if not change.problem and new.lower() in targets:
            change.problem = "another one would get the same name"
        targets.add(new.lower())
        if not os.path.isdir(old):
            change.extras = [(os.path.join(parent, n), os.path.join(parent, scan.drop_article(n)))
                             for n, _ in companions(old, folders)]
        elif old.startswith(movie_roots):
            # Renamed after the folder, so they are looked for under its new name.
            for n in sorted(folders.names(old).values()):
                short = scan.drop_article(n)
                if short != n and os.path.isfile(os.path.join(old, n)):
                    change.extras.append((os.path.join(new, n), os.path.join(new, short)))
                    if short.lower() in folders.names(old):
                        change.problem = f"'{short}' is already in the folder"
        changes.append(change)
    return changes


FIXES = {
    "title_differs": plan_jellyfin_names,
    "year_differs": plan_jellyfin_names,
    "article": plan_articles,
    "stray": plan_stray,
    "show_name": plan_show_names,
    "season_folder": plan_season_folders,
    "episode_name": plan_episode_names,
    "no_dot": plan_dots,
    "loose_movie": plan_movie_folders,
    "versions": plan_versions,
}


def plan(code, paths):
    """The dry run: what applying the fix for this check would do."""
    return FIXES[code](paths)


# ---- apply and undo
def rename(old, new, via=""):
    """os.rename, going through the name via when one is given.

    Samba shares ignore a rename that changes only capitals, so those take two steps.
    """
    if not via:
        os.rename(old, new)
        return
    os.rename(old, via)
    try:
        _finish_rename(via, new)
    except OSError:
        _finish_rename(via, old)
        raise


def _finish_rename(via, new, pauses=(0, 1.5)):
    """Rename via to new, and see that it happened.

    If something has recently looked the new spelling up, a Linux Samba mount can
    take it for the same file and report success while doing nothing. Nothing
    here looks it up (see check), and the listing shows whether it worked.
    """
    folder, name = os.path.split(new)
    for pause in pauses:
        time.sleep(pause)
        os.rename(via, new)
        if name in os.listdir(folder):
            return
    raise OSError(0, "the share ignored the change of capitals; try again in a while")


def apply(changes, log=lambda change, error: None):
    """Move files, recording each step first. Returns (journal file or None, videos moved)."""
    os.makedirs(JOURNAL_DIR, mode=0o700, exist_ok=True)
    journal = os.path.join(JOURNAL_DIR, datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f") + ".jsonl")
    done, temporary = [], []
    with open(journal, "x", encoding="utf-8") as f:

        def record(**step):
            f.write(json.dumps(step) + "\n")
            f.flush()
            os.fsync(f.fileno())

        def move(old, new):
            # Checked again: the preview may be old. os.rename would silently overwrite.
            error = check(old, new)
            if error:
                raise OSError(0, error)
            parent = os.path.dirname(new)
            missing = []
            while not os.path.isdir(parent):
                missing.append(parent)
                parent = os.path.dirname(parent)
            for folder in reversed(missing):
                record(mkdir=folder)
                os.mkdir(folder)
            parent = os.path.dirname(new)
            via = ""
            if old.lower() == new.lower():
                via = old + ".renaming"
                if os.path.exists(via):
                    raise OSError(0, f"'{os.path.basename(via)}' is in the way")
            record(old=old, new=new, **({"via": via} if via else {}))
            if via:
                temporary.append(via)
            rename(old, new, via)

        for change in changes:
            error = ""
            try:
                move(change.old, change.new)
                done.append((change.old, change.new))
                if change.marker and not os.path.exists(change.marker):
                    record(create=change.marker)
                    open(change.marker, "x").close()
                for old, new in change.extras:
                    move(old, new)
                source = os.path.dirname(change.old)
                if change.tidy and not os.listdir(source):
                    record(rmdir=source)
                    os.rmdir(source)
            except OSError as failure:
                error = failure.strerror
            log(change, error)
    if not done and not any(map(os.path.exists, temporary)):    # else undo must still be able to help
        os.remove(journal)
        return None, done
    return journal, done


def _steps(journal):
    with open(journal, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def last_journal():
    """(journal file, [(old, new)]) for the newest apply not yet undone, or None."""
    if not os.path.isdir(JOURNAL_DIR):
        return None
    names = sorted(n for n in os.listdir(JOURNAL_DIR) if n.endswith(".jsonl"))
    if not names:
        return None
    journal = os.path.join(JOURNAL_DIR, names[-1])
    steps = _steps(journal)
    return (journal, [(s["old"], s["new"]) for s in steps if "old" in s],
            [s["create"] for s in steps if "create" in s])


def imports(journal):
    """[(source, target)] of an import journal."""
    return [(s["source"], s["imported"]) for s in _steps(journal) if "imported" in s]


def _undo_import(step):
    source, target = step["source"], step["imported"]
    if not os.path.exists(target):
        return
    if step["move"]:
        if os.path.exists(source):
            raise OSError(0, "a file is back under the original name")
        shutil.move(target, source)
    elif os.path.isfile(source) and os.path.getsize(source) == os.path.getsize(target):
        os.remove(target)
    else:                               # the copy may be the only one left
        raise OSError(0, "the original is gone or changed, so the copy is kept")


def undo(journal, log=lambda change, error: None):
    """Put everything in the journal back. Returns the (new, old) moves done."""
    done, failed = [], False
    for step in reversed(_steps(journal)):
        if "imported" in step:
            try:
                _undo_import(step)
                done.append((step["imported"], None))
                log(Change(step["imported"], step["source"]), "")
            except OSError as failure:
                failed = True
                log(Change(step["imported"], step["source"]), failure.strerror or str(failure))
            continue
        if "create" in step:
            try:
                os.remove(step["create"])
            except FileNotFoundError:
                pass
            except OSError as failure:
                failed = True
                log(Change(step["create"], step["create"]), failure.strerror)
            continue
        if "rmdir" in step:
            os.makedirs(step["rmdir"], exist_ok=True)
            continue
        if "mkdir" in step:
            try:
                os.rmdir(step["mkdir"])
            except OSError:
                pass                    # not empty (Jellyfin may have added files)
            continue
        old, new, via = step["old"], step["new"], step.get("via", "")
        if via and os.path.exists(via):     # interrupted halfway
            os.rename(via, old)
            done.append((new, old))
            continue
        if via:                             # "old" and "new" are one file to a Samba share
            if os.path.basename(new) not in os.listdir(os.path.dirname(new)):
                continue
        elif os.path.exists(old) and not os.path.exists(new):
            continue                    # recorded but never moved
        error = check(new, old)
        if not error:
            try:
                rename(new, old, new + ".renaming" if via else "")
                done.append((new, old))
            except OSError as failure:
                error = failure.strerror
        failed = failed or bool(error)
        log(Change(new, old), error)
    if not failed:                      # otherwise keep it, so undo can be tried again
        os.replace(journal, journal + ".undone")
    return done
