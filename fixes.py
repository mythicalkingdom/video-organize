"""Preview, apply and undo renames and moves.

To add a fix: write a function that takes a list of file paths and returns the
proposed Changes, and list it in FIXES under the check's code.
"""

import datetime
import json
import os
import re
import shutil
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
FORMAT_WORDS = {"3d", "sbs", "tab", "mvc", "720p", "1080p"}
# What may follow a video's name in the name of a file that belongs to it.
COMPANION = re.compile(r"(-(poster|fanart|thumb|banner|logo|backdrop))?(\.[a-z]{2,3})?(\.(forced|sdh|default))?"
                       r"(\.(nfo|srt|sub|idx|ass|jpg|jpeg|png|webp)|\.trickplay)", re.I)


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
        return "new name is taken" if os.path.exists(new) and not os.path.samefile(old, new) else ""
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
    text = re.sub(r"\s*:\s*", " - ", text)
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


def movie_target(path, item):
    """(folder name, version label, id tag, note) for a movie file."""
    stem = os.path.splitext(os.path.basename(path))[0]
    label = " ".join(QUALITY.findall(stem))
    plain = QUALITY.sub("", stem).strip(" -_")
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
        base = f"{folder} - {label}" if label else folder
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
        keep = os.path.splitext(old)[1].lower() in scan.SIDECAR_EXT      # from an older scan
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
    "article": plan_articles,
    "stray": plan_stray,
    "show_name": plan_show_names,
    "season_folder": plan_season_folders,
    "episode_name": plan_episode_names,
    "no_dot": plan_dots,
    "loose_movie": plan_movie_folders,
}


def plan(code, paths):
    """The dry run: what applying the fix for this check would do."""
    return FIXES[code](paths)


# ---- apply and undo
def apply(changes, log=lambda change, error: None):
    """Move files, recording each step first. Returns (journal file or None, videos moved)."""
    os.makedirs(JOURNAL_DIR, mode=0o700, exist_ok=True)
    journal = os.path.join(JOURNAL_DIR, datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f") + ".jsonl")
    done = []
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
            record(old=old, new=new)
            os.rename(old, new)
            if old.lower() == new.lower() and os.path.basename(new) not in os.listdir(parent):
                raise OSError(0, "the drive or share ignored the change of capitals")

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
    if not done:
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
        old, new = step["old"], step["new"]
        if os.path.exists(old) and not os.path.exists(new):
            continue                    # recorded but never moved
        error = check(new, old)
        if not error:
            try:
                os.rename(new, old)
                done.append((new, old))
            except OSError as failure:
                error = failure.strerror
        failed = failed or bool(error)
        log(Change(new, old), error)
    if not failed:                      # otherwise keep it, so undo can be tried again
        os.replace(journal, journal + ".undone")
    return done
