"""Check the video folders (and Jellyfin, if set up) and list what could be cleaned up.

Read-only: nothing in the video folders or in Jellyfin is changed.

    python3 scan.py
"""

import csv
import datetime
import json
import os
import re
import tarfile
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict

import settings
from jellyfin import Jellyfin
DATA_DIR = settings.DATA_DIR

VIDEO_EXT = {".mp4", ".mkv", ".m4v", ".mpg", ".mpeg", ".avi", ".mov", ".webm", ".vob", ".ts", ".iso",
             ".wmv", ".m2ts", ".mts", ".flv", ".divx", ".ogm", ".ogv", ".asf", ".3gp", ".rmvb"}
SIDECAR_EXT = {".nfo", ".srt", ".sub", ".idx", ".ass", ".ssa", ".smi", ".vtt", ".sup", ".mks",
               ".jpg", ".jpeg", ".png", ".webp", ".tbn", ".pdf",
               # sound: theme music and audio tracks kept beside a video
               ".mp3", ".m4a", ".aac", ".ac3", ".eac3", ".dts", ".flac", ".mka", ".ogg", ".wav"}
# Folders that make up a DVD or Blu-ray copy. Nothing in them is renamed, moved or called stray.
DISC_DIRS = {"video_ts", "audio_ts", "bdmv", "certificate", "hvdvd_ts"}
DISC_EXT = {".ifo", ".bup", ".bdmv", ".mpls", ".clpi"}
KEEP_NAMES = {".ignore", ".plexignore", ".nomedia"}      # they tell media servers what to skip
EXTRA_DIRS = {"extras", "featurettes", "trailers", "behind the scenes", "deleted scenes",
              "interviews", "shorts", "scenes", "samples", "backdrops", "theme-music"}

SET_ASIDE = "_set_aside"      # where stray files are moved; never scanned
NO_DOT = re.compile(r"[^./](mp4|mkv|m4v|mpg)$", re.I)
EPISODE = re.compile(r"(?<![a-z0-9])S(\d{1,4}) ?E(\d{1,4})", re.I)
SEASON_DIR = re.compile(r"^Season[ _](\d{1,4})$", re.I)
YEAR = re.compile(r"\((19\d\d|20\d\d)\)")
THREE_D = re.compile(r"(?<![a-z0-9])3D(?![a-z0-9])", re.I)
VERSION_TAG = re.compile(r"\s*-?\s*\[[^\]]*\]")

# (code, description) in the order they are reported.
TOO_SMALL = 1_000_000     # bytes; a video smaller than this has almost certainly failed
CHECKS = [
    ("broken", "Video file is almost empty (under 1 MB): play it, or replace it"),
    ("no_dot", "Video is missing the dot before its extension"),
    ("not_in_jellyfin", "Video on disk that Jellyfin does not list"),
    ("gone", "Jellyfin lists a file that is not on disk"),
    ("unidentified", "Movie or series with no online ID (not identified)"),
    ("title_differs", "File name and Jellyfin title look different (check identification)"),
    ("year_differs", "Year in file name differs from Jellyfin"),
    ("duplicate", "Same movie more than once, with nothing to tell the copies apart"),
    ("versions", "Versions of one movie kept apart (different labels, or 2D and 3D)"),
    ("loose_movie", "Movie shares a folder with other movies"),
    ("episode_name", "Episode file name has no SxxEyy"),
    ("season_folder", "Episode season does not match its folder"),
    ("episode_differs", "Jellyfin season/episode differs from the file name"),
    ("show_name", "Episode file name differs from the rest of its show"),
    ("course_nfo", "Course lecture NFO missing, broken or empty"),
    ("article", "Movie, show or course name starts with A, An or The"),
    ("duplicate_episode", "Same episode more than once, with nothing to tell the copies apart"),
    ("empty_folder", "Folder with nothing in it"),
    ("bad_char", "Name has a character Windows and Samba cannot use"),
    ("stray", "File that is neither a video nor a recognised companion"),
]


class ScanError(Exception):
    pass


def display_path(path, folders):
    """Path starting at the name of the configured folder, e.g. tv/Show/file."""
    for root, _ in folders:
        if path.startswith(root + os.sep):
            return os.path.relpath(path, os.path.dirname(root))
    return path


def words(text):
    text = VERSION_TAG.sub("", YEAR.sub("", text)).lower().replace("&", "and")
    return [w for w in re.findall(r"[a-z0-9]+", text) if w not in ("the", "a", "an")]


def drop_article(name):
    """Leave a leading "A", "An" or "The" off a name, so that files sort by the next word."""
    return re.sub(r"^(?:the|an|a)[ _]+(?=[^ _])", "", name, flags=re.I)


def titles_match(filename, title):
    a, b = "".join(words(filename)), "".join(words(title))
    return not a or not b or a in b or b in a


SMALL_WORDS = {"a", "an", "and", "are", "at", "by", "for", "from", "in", "of", "on", "or", "the", "to", "with"}


def clean_prefix(prefix):
    """The show name part of an episode file name, with plain spaces."""
    text = prefix.replace("_", " ")
    if " " not in text.strip(" ."):
        text = text.replace(".", " ")
    return re.sub(r"\s+", " ", text).strip(" -.")


def show_name(prefixes, folder):
    """The name the files of one show should start with, or None if they already agree.

    prefixes is a Counter of what comes before SxxEyy in each file name.
    """
    agree = len({p.strip(" -_") for p in prefixes}) < 2
    if agree and all(drop_article(clean_prefix(p)) == clean_prefix(p) for p in prefixes):
        return None
    spellings = defaultdict(Counter)            # lower case -> spelling -> files
    for prefix, count in prefixes.items():
        text = drop_article(clean_prefix(prefix))
        if text:
            spellings[text.lower()][text] += count
    if not spellings:
        return None
    wanted = drop_article(clean_prefix(folder))
    same = max(spellings.items(), key=lambda s: (sum(s[1].values()), s[0] == wanted.lower()))[1]
    best = max(same, key=lambda text: (same[text], text == wanted)).split(" ")
    for i, word in enumerate(best):             # "Night live" -> "Night Live"
        if word.islower() and word not in SMALL_WORDS:
            best[i] = next((t.split(" ")[i] for t in same if not t.split(" ")[i].islower()), word)
    return " ".join(best)


def walk(roots):
    for root in roots:
        if not os.path.isdir(root):
            raise ScanError(f"{root} is not available - is the drive or share connected?")

        def fail(error):
            raise ScanError(f"Could not read {error.filename}: {error.strerror}")

        for folder, dirs, files in os.walk(root, onerror=fail):
            dirs[:] = sorted(d for d in dirs if d != SET_ASIDE)
            for name in sorted(files):
                yield os.path.join(folder, name)


def is_video(path):
    return os.path.splitext(path)[1].lower() in VIDEO_EXT or bool(NO_DOT.search(path))


def in_disc(path):
    """Part of a DVD or Blu-ray copy."""
    return (any(part.lower() in DISC_DIRS for part in path.split(os.sep)[:-1])
            or os.path.splitext(path)[1].lower() in DISC_EXT)


def is_stray(path):
    """Neither a video nor something that belongs with one."""
    return not (is_video(path) or in_disc(path) or os.path.basename(path).lower() in KEEP_NAMES
                or os.path.splitext(path)[1].lower() in SIDECAR_EXT
                or re.search(r"\.nfo\.old\d*$", path, re.I))


def episodes(name):
    """(season, [episodes], start, end) of the SxxEyy in a file name, or None.

    Understands several in one file: S01E01-E02, S01E01E02 and S01E01-02.
    """
    match = EPISODE.search(name)
    if not match:
        return None
    first, end = int(match[2]), match.end()
    last = first
    while True:
        more = re.match(r"(?:[ ._]?-?[ ._]?E(\d{1,4})|-(\d{2}))(?![a-z0-9])(?![ ._]?[a-z]?\d)", name[end:], re.I) \
            or re.match(r"-?E(\d{1,4})()(?=-?E\d)", name[end:], re.I)
        if not more:
            break
        number = int(more[1] or more[2])
        if not last < number <= first + 10:         # "S01E01-24 Hours" is a title
            break
        last, end = number, end + more.end()
    return int(match[1]), list(range(first, last + 1)), match.start(), end


def empty_folders(folder_list):
    """Folders with no file anywhere inside them; only the outermost of a nest."""
    found = []
    for root, kind in folder_list:
        empty = set()
        for folder, dirs, files in os.walk(root, topdown=False):
            if not files and all(os.path.join(folder, d) in empty for d in dirs):
                empty.add(folder)
        for folder in sorted(empty):
            parts = os.path.relpath(folder, root).split(os.sep)
            # A movie folder's top level is usually a Jellyfin library, even when empty.
            if folder == root or SET_ASIDE in parts or (kind == "movies" and len(parts) == 1):
                continue
            if any(p.lower() in DISC_DIRS for p in parts):
                continue
            if os.path.dirname(folder) not in empty or os.path.dirname(folder) == root:
                found.append(folder)
    return found


def compare_copies(paths):
    """Sort the files of one movie into ({duplicate: the others like it}, {version: the others}).

    Copies are duplicates when nothing tells them apart: the same label or one without,
    both 2D or both 3D, and the same part. The rest are versions, listed unless they
    already sit together under their folder's name, as Jellyfin wants them.
    """
    import fixes            # imports this module

    def marks(path):
        stem = os.path.splitext(os.path.basename(path))[0]
        part = fixes.PART.search(stem)
        return (bool(THREE_D.search(path)), part[0].lower() if part else "",
                frozenset(re.findall(r"[a-z0-9]+", fixes.split_format(stem)[1].lower())))

    def alike(a, b):
        a, b = marks(a), marks(b)
        return a[:2] == b[:2] and (a[2] == b[2] or not a[2] or not b[2])

    same = {p: [q for q in paths if q != p and alike(p, q)] for p in paths}
    duplicates = {p: others for p, others in same.items() if others}
    rest = [p for p in paths if p not in duplicates and not marks(p)[1]]    # parts are not versions
    folders = {os.path.dirname(p) for p in rest}
    named = all(os.path.basename(p).lower().startswith(os.path.basename(os.path.dirname(p)).lower()) for p in rest)
    if len(rest) < 2 or (len(folders) == 1 and named):
        return duplicates, {}
    return duplicates, {p: [q for q in rest if q != p] for p in rest}


def is_extra(path):
    return any(part.lower() in EXTRA_DIRS for part in path.split(os.sep)[:-1])


def find_issues(files, folder_list, snapshot=None, jf=None):
    """folder_list is [(path, kind)]; without a snapshot the Jellyfin checks are skipped."""
    issues = []
    items = snapshot["items"] if snapshot else []

    def under(*kinds):
        return tuple(root + os.sep for root, kind in folder_list if kind in kinds)

    def show_folder(path):
        root = next(r for r, _ in folder_list if path.startswith(r + os.sep))
        return os.path.join(root, os.path.relpath(path, root).split(os.sep)[0])

    def add(code, path, detail=""):
        issues.append((code, path, detail))

    videos = [f for f in files if is_video(f) and not in_disc(f)]
    on_disk = set(files)
    known = {}                                  # local file path -> Jellyfin item
    folders = []                                # series folders and disc folders
    for item in items:
        if item.get("LocationType") == "Virtual" or not item.get("Path"):
            continue
        path = jf.local_path(item["Path"])
        item["local"] = path
        if item["Type"] in ("Movie", "Episode", "Video", "MusicVideo"):
            known[path] = item
            for source in item.get("MediaSources") or []:
                if source.get("Path"):
                    known.setdefault(jf.local_path(source["Path"]), item)
            for part in item.get("PartPaths") or []:
                known.setdefault(jf.local_path(part), item)

    scanned = under(*settings.KINDS)
    if known and videos and not on_disk.intersection(known):
        raise ScanError("None of the files Jellyfin lists are in your folders. "
                        "Check the folder mapping in Settings.")
    for path, item in sorted(known.items()):
        if path.startswith(scanned) and path not in on_disk:
            if os.path.isdir(path):
                folders.append(path + os.sep)
            else:
                add("gone", path, item["Name"])

    for path in videos:
        try:
            if os.path.getsize(path) < TOO_SMALL:
                add("broken", path, f"{os.path.getsize(path):,} bytes")
        except OSError:
            pass
        if NO_DOT.search(path):
            add("no_dot", path, "add the '.'")
        if snapshot and path not in known and not is_extra(path) and not path.startswith(tuple(folders)):
            add("not_in_jellyfin", path)

    # Identification
    movies_by_id = defaultdict(set)
    for item in items:
        path = item.get("local", "")
        if not path.startswith(scanned) or item["Type"] not in ("Movie", "Series"):
            continue
        ids = item.get("ProviderIds") or {}
        real = {k: v for k, v in ids.items() if k in ("Tmdb", "Imdb", "Tvdb")}
        if path.startswith(under("courses")):
            continue
        if not real:
            add("unidentified", path, item["Name"])
            continue
        stem = os.path.basename(path)
        if item["Type"] == "Movie":
            stem = os.path.splitext(stem)[0]
            movies_by_id[real.get("Tmdb") or real.get("Imdb")].add(path)
        year = YEAR.search(stem)
        if year and item.get("ProductionYear") and abs(int(year[1]) - item["ProductionYear"]) > 1:
            add("year_differs", path, f"Jellyfin: {item['Name']} ({item['ProductionYear']})")
        title = re.sub(r"[ _](19|20)\d\d$", "", stem)
        if not titles_match(title, item["Name"]) and not titles_match(title, item.get("OriginalTitle") or item["Name"]):
            add("title_differs", path, f"Jellyfin: {item['Name']} ({item.get('ProductionYear') or '?'})")

    for same in movies_by_id.values():
        for code, group in zip(("duplicate", "versions"), compare_copies(same)):
            for path in sorted(group):
                others = sorted(display_path(p, folder_list) for p in group[path])
                add(code, path, "also: " + "; ".join(others))

    # One folder per movie
    by_folder = defaultdict(list)
    for path in videos:
        if path.startswith(under("movies")) and not is_extra(path):
            by_folder[os.path.dirname(path)].append(path)
    for folder, inside in by_folder.items():
        titles = {tuple(words(os.path.splitext(os.path.basename(p))[0])) for p in inside}
        if len(titles) > 1:
            for path in inside:
                add("loose_movie", path, f"{len(inside)} videos in {display_path(folder, folder_list)}")

    # Leading articles. Loose movies lose theirs when moved, episodes under show_name.
    for root, kind in folder_list:
        inside = [p for p in videos if p.startswith(root + os.sep) and not is_extra(p)]
        if kind != "movies":
            shows = {os.path.join(root, os.path.relpath(p, root).split(os.sep)[0])
                     for p in inside if os.path.dirname(p) != root}
            for show in sorted(shows):
                if drop_article(os.path.basename(show)) != os.path.basename(show):
                    add("article", show, "show folder")
            continue
        here = defaultdict(list)
        for path in inside:
            here[os.path.dirname(path)].append(path)
        for folder, found in sorted(here.items()):
            titles = {tuple(words(os.path.splitext(os.path.basename(p))[0])) for p in found}
            if len(titles) != 1:
                continue
            name = os.path.basename(folder)
            own = folder != root and titles == {tuple(words(name))}
            if own and drop_article(name) != name:
                add("article", folder, "movie folder")
                continue
            for path in found:
                if drop_article(os.path.basename(path)) != os.path.basename(path):
                    add("article", path, "movie file")

    # Episodes
    prefixes = defaultdict(Counter)
    numbered = []
    for path in videos:
        if not path.startswith(under("tv", "courses")):
            continue
        parts = path.split(os.sep)
        show, name = show_folder(path), parts[-1]
        match = EPISODE.search(name)
        if not match:
            add("episode_name", path)
            continue
        season, number = int(match[1]), int(match[2])
        prefix = name[:match.start()]
        prefixes[show][prefix] += 1
        numbered.append((path, show, prefix))
        folder = SEASON_DIR.match(parts[-2])
        if folder and int(folder[1]) != season:
            add("season_folder", path, f"folder says season {int(folder[1])}")
        item = known.get(path)
        if item and item["Type"] == "Episode":
            js, jn = item.get("ParentIndexNumber"), item.get("IndexNumber")
            if (js, jn) != (season, number):
                add("episode_differs", path, f"Jellyfin: season {js} episode {jn}")
    names = {show: show_name(found, os.path.basename(show)) for show, found in prefixes.items()}
    for path, show, prefix in numbered:
        if names[show] and prefix != names[show] + " ":
            add("show_name", path, f"should start with '{names[show]}'")

    # Great Courses NFO files
    for path in videos:
        if not path.startswith(under("courses")):
            continue
        nfo = os.path.splitext(path)[0] + ".nfo"
        if nfo not in on_disk:
            add("course_nfo", path, "no NFO")
            continue
        try:
            root = ET.parse(nfo).getroot()
        except (ET.ParseError, OSError):
            add("course_nfo", path, "NFO is not valid XML")
            continue
        missing = [tag for tag in ("title", "plot") if not (root.findtext(tag) or "").strip()]
        if missing:
            add("course_nfo", path, "empty " + " and ".join(missing))

    for path in files:
        if any(c in '"*:<>?|\\' for c in os.path.splitdrive(path)[1].replace(os.sep, "/")):
            add("bad_char", path)
        if is_stray(path):
            add("stray", path)

    import fixes            # imports this module
    copies = defaultdict(set)       # (show, season, episode, label, part) -> files
    for path in videos:
        found = path.startswith(under("tv", "courses")) and not is_extra(path) and episodes(os.path.basename(path))
        if found:
            stem = os.path.splitext(os.path.basename(path))[0]
            part = fixes.PART.search(stem)
            mark = (frozenset(fixes.split_format(stem)[1].lower().split()),
                    part[0].lower() if part else "")
            for number in found[1]:
                copies[show_folder(path), found[0], number, mark].add(path)
    repeated = defaultdict(set)     # file -> the others with the same episode
    for same in copies.values():
        for path in same if len(same) > 1 else ():
            repeated[path] |= same - {path}
    for path, others in sorted(repeated.items()):
        add("duplicate_episode", path, "also: " + "; ".join(sorted(map(os.path.basename, others))))

    for folder in empty_folders(folder_list):
        add("empty_folder", folder)
    return issues


def save_nfo_backup(files, target):
    with tarfile.open(target, "w:gz") as tar:
        for path in files:
            if path.lower().endswith(".nfo"):
                tar.add(path, arcname=os.path.splitdrive(path)[1].lstrip("/\\"))


def write_report(issues, out_dir, totals, folders):
    with open(os.path.join(out_dir, "issues.csv"), "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["check", "path", "detail"])
        writer.writerows(issues)
    grouped = defaultdict(list)
    for code, path, detail in issues:
        grouped[code].append((display_path(path, folders), detail))
    lines = ["# Library scan", "", totals, "", "| Check | Count | Meaning |", "|---|---:|---|"]
    lines += [f"| {code} | {len(grouped[code])} | {text} |" for code, text in CHECKS]
    for code, text in CHECKS:
        if not grouped[code]:
            continue
        areas = Counter("/".join(p.split(os.sep)[:2]) for p, _ in grouped[code])
        lines += ["", f"## {code}: {text} ({len(grouped[code])})", "",
                  "Mostly in: " + ", ".join(f"{a} ({n})" for a, n in areas.most_common(8)), ""]
        lines += [f"- {p}" + (f"  -- {d}" if d else "") for p, d in grouped[code][:15]]
        if len(grouped[code]) > 15:
            lines.append(f"- ... {len(grouped[code]) - 15} more in issues.csv")
    with open(os.path.join(out_dir, "report.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def latest_scan():
    """(folder, issues, totals line) of the newest complete scan, or None."""
    if not os.path.isdir(DATA_DIR):
        return None
    for name in sorted(os.listdir(DATA_DIR), reverse=True):
        out_dir = os.path.join(DATA_DIR, name)
        report, table = os.path.join(out_dir, "report.md"), os.path.join(out_dir, "issues.csv")
        if name.startswith("scan-") and os.path.isfile(report) and os.path.isfile(table):
            with open(table, newline="", encoding="utf-8") as f:
                issues = [tuple(row) for row in list(csv.reader(f))[1:]]
            with open(report, encoding="utf-8") as f:
                totals = f.read().split("\n")[2]
            return out_dir, issues, totals
    return None


def run_scan(cfg, progress=print):
    """Scan the folders in cfg. Returns (report folder, issues, totals line)."""
    folders = settings.folders(cfg)
    if not folders:
        raise ScanError("No video folders are set up yet.")
    jf = snapshot = None
    if cfg.get("server") and cfg.get("api_key"):
        jf = Jellyfin(cfg)
        try:
            snapshot = jf.snapshot(progress)
        except (OSError, ValueError) as error:
            raise ScanError(f"Could not read from Jellyfin: {error}")
    progress("Reading the video folders ...")
    files = list(walk([root for root, _ in folders]))

    out_dir = os.path.join(DATA_DIR, "scan-" + datetime.datetime.now().strftime("%Y%m%d-%H%M%S"))
    os.makedirs(out_dir, mode=0o700, exist_ok=True)
    if snapshot:
        with open(os.path.join(out_dir, "jellyfin_snapshot.json"), "w", encoding="utf-8") as f:
            json.dump(snapshot, f)
    progress("Saving a copy of the NFO files ...")
    save_nfo_backup(files, os.path.join(out_dir, "nfo_backup.tar.gz"))
    progress("Checking ...")
    issues = find_issues(files, folders, snapshot, jf)
    totals = (f"{len(files)} files, {sum(map(is_video, files))} of them videos; "
              + (f"{len(snapshot['items'])} Jellyfin items." if snapshot else "Jellyfin not set up."))
    if snapshot:
        import review           # imports this module
        progress("Comparing running times ...")
        try:
            review.check_lengths(issues, snapshot, out_dir)
        except (OSError, ValueError) as error:          # only hides fewer rows
            progress(f"Running times not checked: {error}")
    write_report(issues, out_dir, totals, folders)
    return out_dir, issues, totals


def main():
    try:
        out_dir, issues, totals = run_scan(settings.load())
    except ScanError as error:
        raise SystemExit(str(error))
    print(totals)
    counts = Counter(code for code, _, _ in issues)
    for code, text in CHECKS:
        print(f"{counts[code]:6}  {code:16} {text}")
    print("Report:", out_dir)


if __name__ == "__main__":
    main()
