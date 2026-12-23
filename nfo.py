"""Have Jellyfin write NFO files for the items that have none.

Jellyfin saves an item's NFO when the item is saved, so each one is sent back
to it exactly as it was read. Nothing about the item is changed.
"""

import os
import time

import scan

KINDS = "Movie,Series,Season,Episode,Video,MusicVideo"
NAMES = {"Series": "Show", "MusicVideo": "Music video"}
GIVE_UP = 5         # this many failures in a row means something is wrong with them all


def candidates(kind, path):
    """The names Jellyfin may use for this item's NFO; the first is the usual one."""
    if kind == "Series":
        return [os.path.join(path, "tvshow.nfo")]
    if kind == "Season":
        return [os.path.join(path, "season.nfo")]
    if os.path.isdir(path):                             # a DVD or Blu-ray folder
        return [os.path.join(path, "movie.nfo"), os.path.join(path, os.path.basename(path) + ".nfo"),
                os.path.join(path, "VIDEO_TS", "VIDEO_TS.nfo")]
    found = [os.path.splitext(path)[0] + ".nfo"]
    if kind == "Movie":
        found.append(os.path.join(os.path.dirname(path), "movie.nfo"))
    return found


def has_nfo(kind, path, listed):
    """listed caches folder listings. Listing avoids the share's memory of missing names."""
    for name in candidates(kind, path):
        folder = os.path.dirname(name)
        if folder not in listed:
            try:
                listed[folder] = {n.lower() for n in os.listdir(folder)}
            except OSError:
                listed[folder] = set()
        if os.path.basename(name).lower() in listed[folder]:
            return True
    return False


def saving_on(server_path, libraries):
    """(library name, whether it saves NFO files) for a path on the server."""
    for library in libraries:
        for location in library.get("Locations") or []:
            if server_path.startswith(location.rstrip("/") + "/"):
                savers = (library.get("LibraryOptions") or {}).get("MetadataSavers")
                return library["Name"], savers is None or "Nfo" in savers
    return "", False


def missing(jf, folders, progress=print):
    """Items in the video folders that have no NFO file."""
    libraries = jf.get("/Library/VirtualFolders")
    progress("Reading items from Jellyfin ...")
    items = list(jf.items(Recursive="true", IncludeItemTypes=KINDS, Fields="Path"))
    roots = tuple(os.path.join(os.path.normpath(root), "") for root, _ in folders)
    listed, rows = {}, []
    for count, item in enumerate(items, 1):
        if count % 500 == 0:
            progress(f"Looking for NFO files: {count} of {len(items)} ...")
        server = item.get("Path")
        if not server or item.get("LocationType") != "FileSystem":
            continue
        path = jf.local_path(server)
        if not path.startswith(roots) or scan.SET_ASIDE in path.split(os.sep) or not os.path.exists(path):
            continue
        if has_nfo(item["Type"], path, listed):
            continue
        library, on = saving_on(server, libraries)
        rows.append({"id": item["Id"], "kind": item["Type"], "name": item.get("Name") or "",
                     "path": path, "library": library,
                     "problem": "" if on else "NFO saving is off for this library"})
    rows.sort(key=lambda r: (r["library"].lower(), r["path"].lower()))
    return rows


def write(jf, rows, progress=print, stop=None, wait=(0, 1, 2, 3)):
    """Re-save each item. Returns (written ids, [(row, reason)])."""
    user = next((u["Id"] for u in jf.get("/Users") if u.get("Policy", {}).get("IsAdministrator")), None)
    if user is None:
        raise RuntimeError("Jellyfin has no administrator user to save items as")
    written, failed, in_a_row = [], [], 0
    for count, row in enumerate(rows, 1):
        if stop is not None and stop.is_set():
            break
        progress(f"Writing NFO files: {count} of {len(rows)} ...")
        reason = "no NFO appeared; Jellyfin's log says why (often write permission)"
        try:
            jf.set_fields(user, row["id"], {})
            for pause in wait:
                time.sleep(pause)
                if has_nfo(row["kind"], row["path"], {}):
                    reason = ""
                    break
        except OSError as error:            # includes what the server refuses
            reason = str(error)
        if reason:
            failed.append((row, reason))
            in_a_row += 1
            if in_a_row >= GIVE_UP:
                break
        else:
            written.append(row["id"])
            in_a_row = 0
    return written, failed
