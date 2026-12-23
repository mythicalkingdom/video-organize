"""Items the user, or a matching running time, has found to be fine."""

import json
import os

import runtimes
import settings

# Lists with no automatic fix: their rows can be marked "Looks fine".
CODES = ("broken", "not_in_jellyfin", "gone", "unidentified", "title_differs", "year_differs",
         "duplicate", "versions", "episode_differs", "bad_char", "duplicate_episode")
FILE = os.path.join(settings.DATA_DIR, "looks_fine.json")
LENGTH_FILE = "length_ok.json"      # written into each scan folder


def _read(path):
    try:
        with open(path, encoding="utf-8") as f:
            return {(code, item) for code, item in json.load(f)}
    except (OSError, ValueError):
        return set()


def _write(path, pairs):
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    with open(path + ".new", "w", encoding="utf-8") as f:
        json.dump(sorted(pairs), f, indent=0)
    os.replace(path + ".new", path)


def marked():
    """{(check code, path)} the user has marked as fine."""
    return _read(FILE)


def mark(pairs, fine=True):
    _write(FILE, marked() | set(pairs) if fine else marked() - set(pairs))


def moved(renames):
    """Keep marks attached to files that have been renamed or moved."""
    new_names = {old: new for old, new in renames if old and new}
    pairs = marked()
    if any(path in new_names for _, path in pairs):
        _write(FILE, {(code, new_names.get(path, path)) for code, path in pairs})


def length_ok(out_dir):
    return _read(os.path.join(out_dir, LENGTH_FILE))


def check_lengths(issues, snapshot, out_dir):
    """Note the title and year differences where the file is as long as the matched film.

    Needs snapshot items to carry "local" (scan.find_issues adds it). Returns how many.
    """
    movies = {item["local"]: item for item in snapshot["items"]
              if item.get("Type") == "Movie" and item.get("local") and item.get("RunTimeTicks")
              and (item.get("PartCount") or 1) == 1}
    wanted = [(code, path, movies[path]) for code, path, _ in issues
              if code in ("title_differs", "year_differs") and path in movies]
    ids = [(item.get("ProviderIds") or {}).get("Tmdb", "") for *_, item in wanted]
    known = runtimes.wikidata_minutes(ids) if ids else {}
    fine = []
    for (code, path, item), tmdb in zip(wanted, ids):
        minutes = item["RunTimeTicks"] / 6e8
        off = runtimes.fits(minutes, known.get(tmdb, []))
        if off is not None and off <= runtimes.tolerance(minutes):
            fine.append((code, path))
    _write(os.path.join(out_dir, LENGTH_FILE), fine)
    return len(fine)
