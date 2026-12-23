"""Find movies matched to the wrong film by comparing running times.

Jellyfin knows how long each file is and can search for films by title; the
films' running times come from Wikidata (free, no key). Only titles and public
film IDs are sent out.
"""

import datetime
import json
import os
import time
import urllib.parse
import urllib.request
from collections import defaultdict
from dataclasses import dataclass

import fixes
import scan
import settings

WIKIDATA = "https://query.wikidata.org/sparql"
CACHE = os.path.join(settings.DATA_DIR, "runtimes.json")
UNDO_DIR = os.path.join(settings.DATA_DIR, "identify")


@dataclass
class Finding:
    item_id: str
    path: str               # on this computer
    minutes: int            # length of the file
    now: str                # current match, for display
    old: dict               # current match: name, year, ProviderIds
    verdict: str
    best: str = ""          # suggested match, for display
    result: dict = None     # Jellyfin search result to apply
    confident: bool = False
    blocked: str = ""


def tolerance(minutes):
    """Discs, TV cuts and faster PAL transfers differ by a few minutes."""
    return max(5, minutes * 0.07)


def fits(file_minutes, lengths):
    """Smallest difference between the file and any listed length, or None."""
    return min((abs(file_minutes - m) for m in lengths), default=None)


def judge(file_minutes, current, candidates):
    """current: lengths of the matched film; candidates: [(key, lengths)] of the others.

    Returns (verdict, key or None, confident).
    """
    limit = tolerance(file_minutes)
    now = fits(file_minutes, current)
    ranked = sorted(((fits(file_minutes, lengths), key) for key, lengths in candidates if lengths),
                    key=lambda r: r[0])
    if now is not None and now <= limit:
        return "current match fits", None, False
    if not ranked or ranked[0][0] > limit:
        return ("current length does not fit, nothing better" if now is not None
                else "no running times to compare"), None, False
    if len(ranked) > 1 and ranked[1][0] <= limit and ranked[1][0] - ranked[0][0] < 3:
        return "more than one film fits", ranked[0][1], False
    if now is None:
        return "likely (current film has no listed length)", ranked[0][1], ranked[0][0] <= 3
    return "wrong match", ranked[0][1], True


def wikidata_minutes(tmdb_ids, progress=lambda text: None):
    """{TMDb id: [minutes]} from Wikidata, remembered between runs."""
    try:
        with open(CACHE, encoding="utf-8") as f:
            cache = json.load(f)
    except (OSError, ValueError):
        cache = {}
    missing = sorted({i for i in tmdb_ids if i.isdigit() and i not in cache})
    for start in range(0, len(missing), 200):
        progress(f"Looking up running times ({start} of {len(missing)}) ...")
        batch = missing[start:start + 200]
        query = ('SELECT ?tmdb ?min WHERE { VALUES ?tmdb {%s} ?film wdt:P4947 ?tmdb; wdt:P2047 ?min }'
                 % " ".join(f'"{i}"' for i in batch))
        request = urllib.request.Request(
            WIKIDATA, data=urllib.parse.urlencode({"query": query, "format": "json"}).encode(),
            headers={"User-Agent": "video-organize/0.1"})
        with urllib.request.urlopen(request, timeout=90) as reply:
            rows = json.load(reply)["results"]["bindings"]
        cache.update({i: [] for i in batch})
        for row in rows:
            cache[row["tmdb"]["value"]].append(float(row["min"]["value"]))
        time.sleep(1)
    os.makedirs(settings.DATA_DIR, mode=0o700, exist_ok=True)
    with open(CACHE, "w", encoding="utf-8") as f:
        json.dump(cache, f)
    return cache


def label(name, year, lengths):
    length = f"{round(lengths[0])} min" if lengths else "length unknown"
    return f"{name} ({year or '?'}), {length}"


def check(jf, cfg, progress=lambda text: None):
    """Findings for every movie that looks as if it might be matched to the wrong film."""
    roots = tuple(r + os.sep for r, kind in settings.folders(cfg) if kind == "movies")
    progress("Reading movies from Jellyfin ...")
    movies = []
    for item in jf.items(Recursive="true", IncludeItemTypes="Movie", Fields="Path,ProviderIds,ProductionYear"):
        path = jf.local_path(item.get("Path", ""))
        if (path.startswith(roots) and item.get("RunTimeTicks") and (item.get("PartCount") or 1) == 1
                and (item.get("ProviderIds") or {}).get("Tmdb")):
            movies.append((item, path))
    years = defaultdict(set)
    for item, _ in movies:
        years[tuple(scan.words(item["Name"]))].add(item.get("ProductionYear"))
    known = wikidata_minutes([m["ProviderIds"]["Tmdb"] for m, _ in movies], progress)

    suspects = []
    for item, path in movies:
        minutes = item["RunTimeTicks"] / 6e8
        wanted = scan.YEAR.search(os.path.basename(path))
        year = item.get("ProductionYear")
        off = fits(minutes, known.get(item["ProviderIds"]["Tmdb"], []))
        if (len(years[tuple(scan.words(item["Name"]))]) > 1
                or (wanted and year and abs(int(wanted[1]) - year) > 1)
                or (off is not None and off > max(12, minutes * 0.15))):
            suspects.append((item, path, minutes))

    searched = []
    for number, (item, path, minutes) in enumerate(suspects):
        progress(f"Searching for films with the same title ({number + 1} of {len(suspects)}) ...")
        # The matched title may itself be wrong, so search the file's own name too.
        stem = os.path.splitext(os.path.basename(path))[0]
        own = scan.YEAR.sub("", fixes.QUALITY.sub("", stem)).strip(" -_")
        names = {tuple(scan.words(n)): n for n in (own, item["Name"]) if scan.words(n)}
        results = {r["ProviderIds"]["Tmdb"]: r
                   for name in names.values() for r in jf.search_movie(item["Id"], name)
                   if tuple(scan.words(r.get("Name", ""))) in names and r.get("ProviderIds", {}).get("Tmdb")}
        results = list(results.values())
        searched.append((item, path, minutes, results))
    known = wikidata_minutes([r["ProviderIds"]["Tmdb"] for *_, results in searched for r in results], progress)

    findings = []
    for item, path, minutes, results in searched:
        mine = item["ProviderIds"]["Tmdb"]
        others = {r["ProviderIds"]["Tmdb"]: r for r in results if r["ProviderIds"]["Tmdb"] != mine}
        # A year in the file name narrows the choice.
        wanted = scan.YEAR.search(os.path.basename(path))
        same_year = {k: r for k, r in others.items()
                     if wanted and r.get("ProductionYear") and abs(r["ProductionYear"] - int(wanted[1])) <= 1}
        current = known.get(mine, [])
        verdict, key, confident = judge(minutes, current,
                                        [(k, known.get(k, [])) for k in (same_year or others)])
        finding = Finding(item["Id"], path, round(minutes), label(item["Name"], item.get("ProductionYear"), current),
                          {"Name": item["Name"], "ProductionYear": item.get("ProductionYear"),
                           "ProviderIds": item["ProviderIds"]}, verdict, confident=confident)
        if key:
            finding.result = others[key]
            finding.best = label(others[key]["Name"], others[key].get("ProductionYear"), known.get(key, []))
            if f"[tmdbid-{mine}]" in path:
                finding.blocked = "the folder name holds the old ID: undo that move first"
        findings.append(finding)
    findings.sort(key=lambda f: (f.result is None, not f.confident, f.verdict == "current match fits", f.path))
    return findings


def apply(jf, findings, log=lambda finding, error: None):
    """Re-identify movies in Jellyfin, remembering the old matches. Returns how many."""
    os.makedirs(UNDO_DIR, mode=0o700, exist_ok=True)
    journal = os.path.join(UNDO_DIR, datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f") + ".jsonl")
    count = 0
    with open(journal, "x", encoding="utf-8") as f:
        for finding in findings:
            try:
                f.write(json.dumps({"id": finding.item_id, "path": finding.path, "old": finding.old}) + "\n")
                f.flush()
                jf.identify(finding.item_id, finding.result)
                count += 1
                log(finding, "")
            except OSError as error:
                log(finding, str(error))
    return count


def last_journal():
    if not os.path.isdir(UNDO_DIR):
        return None
    names = sorted(n for n in os.listdir(UNDO_DIR) if n.endswith(".jsonl"))
    return os.path.join(UNDO_DIR, names[-1]) if names else None


def undo(jf, journal):
    """Put the earlier matches back. Returns (restored, not restored)."""
    with open(journal, encoding="utf-8") as f:
        steps = [json.loads(line) for line in f if line.strip()]
    restored, failed = 0, []
    for step in steps:
        old = step["old"]
        tmdb = old["ProviderIds"]["Tmdb"]
        matches = [r for r in jf.search_movie(step["id"], old["Name"], {"Tmdb": tmdb})
                   if r.get("ProviderIds", {}).get("Tmdb") == tmdb]
        if matches:
            jf.identify(step["id"], matches[0])
            restored += 1
        else:
            failed.append(step["path"])
    if not failed:
        os.replace(journal, journal + ".undone")
    return restored, failed
