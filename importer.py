"""Name new videos and file them into a TV show or course folder."""

import datetime
import filecmp
import json
import os
import re
import shutil
import time
from collections import Counter
from dataclasses import dataclass, field

import fixes
import scan
import settings
import titles


@dataclass
class Item:
    source: str
    target: str = ""
    season: int = 1
    episode: int = 0
    problem: str = ""
    extras: list = field(default_factory=list)      # companion files: (source, target)
    last: int = 0                                   # last episode, when the file holds several
    kept: list = field(default_factory=list)        # companions left behind: (source, target)
    note: str = ""                                  # worth checking; does not stop the import

    @property
    def number(self):
        """S01E02, or S01E02-E03."""
        text = f"S{self.season:02}E{self.episode:02}"
        return text + f"-E{self.last:02}" if self.last > self.episode else text


def shows(cfg):
    """{display name: (folder, kind)} for every show and course."""
    found = {}
    for root, kind in settings.folders(cfg):
        if kind in ("tv", "courses") and os.path.isdir(root):
            for entry in os.scandir(root):
                if entry.is_dir() and entry.name != scan.SET_ASIDE:
                    found[f"{os.path.basename(root)}/{entry.name}"] = (entry.path, kind)
    return dict(sorted(found.items(), key=lambda s: s[0].lower()))


def natural(path):
    """Sort so that Title2 comes before Title10."""
    return [int(p) if p.isdigit() else p.lower() for p in re.split(r"(\d+)", path)]


def videos_in(folder):
    found = [os.path.join(parent, name) for parent, _, names in os.walk(folder)
             for name in names if scan.is_video(name)]
    return sorted(found, key=natural)


BUSY = "still being written"
QUIET = 60      # seconds a file must have been left alone
TEMPORARY = re.compile(r"\.tmp\.[^.]+$|\.part$|^\..+\.part\d*\.[^.]+$", re.IGNORECASE)


def being_written(source):
    """Why this file looks unfinished, or ""."""
    folder, name = os.path.split(source)
    if TEMPORARY.search(name):
        return f"{BUSY}: a temporary file"
    stem = os.path.splitext(name)[0]
    starts = (f"{stem}.tmp.", f"{name}.tmp", f"{name}.part", f".{stem}.part", f".{name}.part")
    try:
        for other in os.listdir(folder or "."):
            # ".tmp.json" and the like belong to a program's notes, not the video
            if other.startswith(starts) and (scan.is_video(other) or other.endswith((".part", ".tmp"))):
                return f"{BUSY}: {other} is beside it"
        if abs(time.time() - os.path.getmtime(source)) < QUIET:
            return f"{BUSY}: changed in the last minute"
    except OSError:
        pass        # a missing file is reported as such
    return ""


def stamp(path):
    info = os.stat(path)
    return info.st_size, info.st_mtime_ns


def existing(show):
    """The episodes a show already has, and what their file names start with."""
    episodes, prefixes = set(), Counter()
    for parent, _, names in os.walk(show):
        for name in names:
            match = scan.episodes(name)
            if match and scan.is_video(name):
                episodes.update((match[0], number) for number in match[1])
                prefixes[name[:match[2]]] += 1
    return episodes, prefixes


def next_number(show, season):
    return max((e for s, e in existing(show)[0] if s == season), default=0) + 1


def name_parts(source, kind):
    """(season or None, [episodes], title) found in a source file name."""
    stem = os.path.splitext(os.path.basename(source))[0]
    match = scan.episodes(stem)
    if match:
        title = titles.clean_title(fixes.QUALITY.sub("", stem[match[3]:]))
        return match[0], match[1], title
    match = fixes.NUMBERED.search(stem) or (kind == "courses" and fixes.LECTURE.search(stem))
    if match:
        title = titles.clean_title(stem[match.end():]) if kind == "tv" else ""
        return None, [int(match[1])], title
    return None, [], ""


def plan(sources, show, kind, season, start, label="", numbers=None, counts=None, standard=None):
    """Where each source would go. numbers overrides episode numbers: {source: n};
    counts says how many episodes a file holds: {source: n}; standard holds the
    titles to use in place of the files' own: {(season, episode): title}.

    Numbers come from the file name when it has one; the rest count up from start.
    """
    numbers, counts = numbers or {}, counts or {}
    have, prefixes = existing(show)
    common = prefixes.most_common(1)[0][0] if prefixes else ""
    prefix = (scan.show_name(prefixes, os.path.basename(show)) or scan.clean_prefix(common)
              or os.path.basename(show))
    prefix = scan.drop_article(prefix)
    folders, items, taken, counter = fixes.Folders(), [], set(), start
    label = fixes.safe_name(label.strip(" []"))
    for source in sources:
        found_season, found, title = name_parts(source, kind)
        if kind == "courses" or found_season is None:
            found_season = season
        item = Item(source, season=found_season)
        count = counts.get(source) or len(found) or 1
        if source in numbers:
            item.episode = numbers[source]
        elif found:
            item.episode = found[0]
        else:
            item.episode, counter = counter, counter + count
        item.last = item.episode + count - 1
        name = f"{prefix} {item.number}"
        known = [(standard or {}).get((item.season, n)) for n in range(item.episode, item.last + 1)]
        if standard is not None and all(known):
            better = " & ".join(known)
            if title and titles.differs(title, better):
                item.note = f"file says '{title}': check the number"
            title = better
        elif standard:
            item.note = "no standard title for this number"
        title = fixes.safe_name(title)
        if title:
            name += f" {title}"
        if label:
            name += f" - [{label}]"
        ext = os.path.splitext(source)[1].lower()
        folder = show
        if kind == "tv":                            # courses keep their lectures together
            folder = os.path.join(show, f"Season_{item.season:02}")
        item.target = os.path.join(folder, name + ext)
        keys = [(item.season, n) for n in range(item.episode, item.last + 1)]
        busy = being_written(source)
        exists = next((n for s, n in keys if (s, n) in have), None)
        twice = next((n for s, n in keys if (s, n) in taken), None)
        if not os.path.isfile(source):
            item.problem = "file is no longer there"
        elif not ext:
            item.problem = "no file extension"
        elif busy:
            item.problem = busy
        elif source.startswith(show + os.sep):
            item.problem = "already in this show"
        elif exists is not None:
            item.problem = f"S{item.season:02}E{exists:02} already exists"
        elif twice is not None:
            item.problem = f"two files would be S{item.season:02}E{twice:02}"
        elif folders.names(folder).get((name + ext).lower()):
            item.problem = "new name is taken"
        if not busy:            # a temporary copy must not claim the number
            taken.update(keys)
        item.extras = [(os.path.join(os.path.dirname(source), n), os.path.join(folder, name + rest))
                       for n, rest in fixes.companions(source, folders)]
        items.append(item)
    return items


def transfer(source, target, move):
    """Copy or move one file without ever leaving a part-file under a video name."""
    if os.path.exists(target):
        raise OSError(0, "new name is taken")
    if move and os.stat(source).st_dev == os.stat(os.path.dirname(target)).st_dev:
        os.rename(source, target)
        return
    part = target + ".part"
    try:
        before = stamp(source)
        shutil.copyfile(source, part)
        # Before deleting an original, read the copy back and compare.
        good = filecmp.cmp(source, part, shallow=False) if move else \
            os.path.getsize(source) == os.path.getsize(part)
        if stamp(source) != before:
            raise OSError(0, "the file changed while it was being copied: import it again "
                             "when it is finished")
        if not good:
            raise OSError(0, "the copy does not match the original")
        os.rename(part, target)
    finally:
        if os.path.exists(part):
            os.remove(part)
    if move:
        os.remove(source)


def run(items, move, log=lambda item, error: None, progress=lambda text: None):
    """Copy or move the files, recording each for undo. Returns [(source, target)] done."""
    os.makedirs(fixes.JOURNAL_DIR, mode=0o700, exist_ok=True)
    journal = os.path.join(fixes.JOURNAL_DIR, datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f") + ".jsonl")
    done = []
    with open(journal, "x", encoding="utf-8") as f:

        def record(**step):
            f.write(json.dumps(step) + "\n")
            f.flush()
            os.fsync(f.fileno())

        for number, item in enumerate(items):
            progress(f"{'Moving' if move else 'Copying'} {number + 1} of {len(items)}: "
                     f"{os.path.basename(item.source)}")
            error = ""
            try:
                busy = being_written(item.source)     # the preview may be old
                if busy:
                    raise OSError(0, busy)
                missing, parent = [], os.path.dirname(item.target)
                while not os.path.isdir(parent):
                    missing.append(parent)
                    parent = os.path.dirname(parent)
                for folder in reversed(missing):
                    record(mkdir=folder)
                    os.mkdir(folder)
                for source, target in [(item.source, item.target)] + item.extras:
                    if os.path.exists(target):
                        if source != item.source:   # keep the one already there
                            item.kept.append((source, target))
                            continue
                        raise OSError(0, "new name is taken")
                    record(imported=target, source=source, move=move)
                    transfer(source, target, move)
                    if source == item.source:
                        done.append((source, target))
            except OSError as failure:
                error = failure.strerror or str(failure)
            log(item, error)
    if not done:
        os.remove(journal)
    return done
