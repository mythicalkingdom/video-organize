"""Details and pictures for The Great Courses, written as NFO files.

Only the shop's sitemap and the product pages of the courses asked for are
fetched, one at a time, which its robots.txt allows. A page saved from a web
browser can be used instead of an address.
"""

import datetime
import gzip
import html
import json
import os
import re
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass

import fixes
import scan

SHOP = "https://shop.thegreatcourses.com"
SITEMAP = SHOP + "/media/sitemap_shop.xml"
AGENT = "video-organize/0.1"
NUMBER = re.compile(r"\(TGC ?(\d+)\)", re.I)


class CourseError(Exception):
    pass


@dataclass
class Course:
    number: str
    title: str
    plot: str
    image: str
    lectures: list              # [(title, description, minutes)] in lecture order
    outline: str = ""           # the short summary; plot is the full overview
    professors: tuple = ()


def fetch(url):
    request = urllib.request.Request(url, headers={"User-Agent": AGENT})
    try:
        with urllib.request.urlopen(request, timeout=60) as reply:
            data = reply.read()
    except OSError as error:
        raise CourseError(f"Could not fetch {url}: {error}")
    return gzip.decompress(data) if data[:2] == b"\x1f\x8b" else data


def shop_address(address):
    """The shop form of a course page address, without any ?query part."""
    parts = urllib.parse.urlsplit(address if "//" in address else "https://" + address)
    if not parts.netloc.endswith("thegreatcourses.com"):
        raise CourseError("That is not a thegreatcourses.com address.")
    path = parts.path[len("/courses"):] if parts.path.startswith("/courses/") else parts.path
    return SHOP + path


def parse(page):
    """Course details from the structured data inside a product page."""
    block = re.search(r'<script\b[^>]*?id="course-schema"(?:[^>"]|"[^"]*")*>(.*?)</script>', page, re.S)
    if not block:
        raise CourseError("No course information found on that page.")
    try:
        data = json.loads(block[1], strict=False)
    except ValueError as error:
        raise CourseError(f"Could not read the course information: {error}")
    lectures = []

    def walk(node):
        if isinstance(node, dict):
            if node.get("@type") == "Episode":
                minutes = re.fullmatch(r"PT(?:(\d+)H)?(?:(\d+)M)?.*", node.get("timeRequired") or "")
                minutes = int(minutes[1] or 0) * 60 + int(minutes[2] or 0) if minutes else 0
                lectures.append((clean(node.get("name")), clean(node.get("description")),
                                 str(minutes or "")))
            node = list(node.values())
        if isinstance(node, list):
            for child in node:
                walk(child)

    walk(data)
    if not lectures:
        raise CourseError("That page lists no lectures.")
    number = re.search(r'data-bv-product-id="(\d+)"', page)
    overview = re.search(r'id="overview-section-content"[^>]*>(.*?)</div>\s*</div>', page, re.S)
    short = clean(data.get("description"))
    authors = data.get("author") or []
    authors = authors if isinstance(authors, list) else [authors]
    return Course(number[1] if number else "", clean(data.get("name")),
                  clean(overview[1]) if overview else short, data.get("image") or "", lectures, short,
                  tuple(clean(a.get("name")) for a in authors if a.get("name")))


def clean(text):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", text or ""))).strip()


def load(address):
    """A course from a web address or a saved .html page."""
    if os.path.isfile(address):
        with open(address, "rb") as f:
            return parse(f.read().decode("utf-8", "replace"))
    return parse(fetch(shop_address(address)).decode("utf-8", "replace"))


def site_addresses():
    return re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", fetch(SITEMAP).decode("utf-8", "replace"))


def guess_address(folder_name, addresses):
    """The sitemap address that best matches the folder name, or "".

    Nearly all the folder's words must appear; among those, the fewest extra words.
    """
    wanted = set(scan.words(NUMBER.sub("", scan.EPISODE.sub("", folder_name))))
    best, score = "", (0.8, 0.0)
    for address in addresses:
        slug = address.rstrip("/").rsplit("/", 1)[-1].removesuffix(".html")
        found = set(scan.words(slug))
        if found and wanted:
            match = (len(wanted & found) / len(wanted), len(wanted & found) / len(wanted | found))
            if match > score:
                best, score = address, match
    return best


def videos(folder):
    """[(lecture number, path)] for the course folder."""
    found = []
    for parent, _, names in os.walk(folder):
        for name in names:
            match = scan.EPISODE.search(name)
            if match and scan.is_video(name):
                found.append((int(match[2]), os.path.join(parent, name)))
    return sorted(found)


def nfo_is_good(path):
    try:
        root = ET.parse(path).getroot()
    except (ET.ParseError, OSError):
        return False
    return all((root.findtext(tag) or "").strip() for tag in ("title", "plot"))


def check_number(folder, course):
    """Why this page cannot belong to this folder, or an empty string."""
    wanted = NUMBER.search(os.path.basename(folder))
    if wanted and course.number and int(wanted[1]) != int(course.number):
        return f"that page is course {course.number}, the folder is {wanted[1]}"
    return ""


def merge(path, kind, wanted):
    """(new file contents, names of the fields added or improved) for one NFO.

    Anything already in the file that the page cannot better is kept.
    """
    try:
        root = ET.parse(path).getroot()
    except (ET.ParseError, OSError):
        root = ET.Element(kind)
    changed = []
    for tag, value in wanted.items():
        if not value:
            continue
        old = root.find(tag)
        have = (old.text or "").strip() if old is not None else ""
        # A description is better if it is longer; the old scraper's were often cut short.
        better = (not have
                  or tag == "plot" and len(value) > len(have.removesuffix("...")) + 20
                  or tag == "title" and kind == "tvshow" and have != value)
        if better:
            if old is None:
                old = ET.SubElement(root, tag)
            old.text = value
            changed.append(tag)
    return root, changed


def nfo(root):
    ET.indent(root)
    return b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n' + ET.tostring(root, encoding="utf-8") + b"\n"


def plan(folder, course):
    """What would be written: ([(path, label, data)], [warnings])."""
    wrong = check_number(folder, course)
    if wrong:
        raise CourseError(wrong)
    writes, warnings = [], []
    files = videos(folder)
    highest = max((n for n, _ in files), default=0)
    other_edition = highest > len(course.lectures)
    if other_edition:
        warnings.append(f"files go up to lecture {highest} but the page has {len(course.lectures)}: "
                        "this may be a different edition, so existing files are left alone")

    def add(target, kind, wanted, professors=()):
        exists = os.path.exists(target)
        if exists and other_edition and nfo_is_good(target):
            return
        root, changed = merge(target, kind, wanted)
        have = {(a.findtext("name") or "").split(",")[0] for a in root.findall("actor")}
        for name in professors:
            if name.split(",")[0] not in have:
                actor = ET.SubElement(root, "actor")
                ET.SubElement(actor, "name").text = name
                ET.SubElement(actor, "role").text = "Professor"
                changed.append("professor")
        if changed:
            label = "update " + ", ".join(dict.fromkeys(changed)) if exists else "new"
            writes.append((target, f"{label}:  {root.findtext('title') or ''}", nfo(root)))

    add(os.path.join(folder, "tvshow.nfo"), "tvshow",
        {"title": course.title, "plot": course.plot, "outline": course.outline, "studio": "The Great Courses"},
        course.professors)
    for number, path in files:
        target = os.path.splitext(path)[0] + ".nfo"
        if not 1 <= number <= len(course.lectures):
            warnings.append(f"no lecture {number} on the page: {os.path.basename(path)}")
            continue
        title, plot, minutes = course.lectures[number - 1]
        try:
            have = (ET.parse(target).getroot().findtext("title") or "").strip()
        except (ET.ParseError, OSError):
            have = ""
        if have and not scan.titles_match(have, title) and not have.startswith(os.path.basename(folder)[:12]):
            warnings.append(f"lecture {number} is '{have}' in its NFO but '{title}' on the page; left alone")
            continue
        add(target, "episodedetails",
            {"title": title, "season": "1", "episode": str(number), "plot": plot, "runtime": minutes,
             "studio": "The Great Courses"})
    if course.image:
        for name in ("fanart.jpg", "folder.jpg"):        # background and cover
            picture = os.path.join(folder, name)
            if not os.path.exists(picture):
                writes.append((picture, "picture", course.image))
    return writes, warnings


def nfo_fields(path):
    """Jellyfin field values from an NFO file (empty if there is none)."""
    try:
        root = ET.parse(path).getroot()
    except (ET.ParseError, OSError):
        return {}
    fields = {}
    for tag, name in (("title", "Name"), ("plot", "Overview")):
        value = (root.findtext(tag) or "").strip()
        if value:
            fields[name] = value
    for tag, name in (("season", "ParentIndexNumber"), ("episode", "IndexNumber")):
        value = (root.findtext(tag) or "").strip()
        if value.isdigit() and root.tag == "episodedetails":
            fields[name] = int(value)
    return fields


def update_jellyfin(jf, folders, pause=45):
    """Put the NFO details of these course folders into Jellyfin. Returns lectures updated.

    A refresh alone does not change titles, and "replace all" resets them to the
    file names, so titles and descriptions are set directly.
    """
    wanted = {jf.server_path(f) for f in folders}
    items = []                                  # (item id, NFO file)
    for show in jf.items(Recursive="true", IncludeItemTypes="Series", Fields="Path"):
        if show.get("Path") in wanted:
            items.append((show["Id"], os.path.join(jf.local_path(show["Path"]), "tvshow.nfo")))
            for episode in jf.items(ParentId=show["Id"], Recursive="true", IncludeItemTypes="Episode",
                                    Fields="Path"):
                if episode.get("Path"):
                    items.append((episode["Id"], os.path.splitext(jf.local_path(episode["Path"]))[0] + ".nfo"))
    if not items:
        raise CourseError("Jellyfin does not list these folders yet.")
    # Read first: Jellyfin may rewrite the NFO files while refreshing.
    values = [(item, nfo_fields(path)) for item, path in items]
    for item, _ in values:
        jf.refresh(item)                        # descriptions, professor, pictures
    time.sleep(pause)
    user = jf.get("/Users")[0]["Id"]
    for item, fields in values:
        if fields:
            jf.set_fields(user, item, fields)
    return sum(1 for _, fields in values if "IndexNumber" in fields)


def write(writes, log=lambda path, error: None, pause=1.0):
    """Create the files, recording each in the undo journal. Returns how many."""
    os.makedirs(fixes.JOURNAL_DIR, mode=0o700, exist_ok=True)
    journal = os.path.join(fixes.JOURNAL_DIR, datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f") + ".jsonl")
    count, pictures = 0, {}
    with open(journal, "x", encoding="utf-8") as f:

        def record(**step):
            f.write(json.dumps(step) + "\n")
            f.flush()

        for path, kind, data in writes:
            try:
                if kind == "picture":
                    if data not in pictures:
                        time.sleep(pause)
                        pictures[data] = fetch(data)
                    data = pictures[data]
                if os.path.exists(path):        # keep the earlier file beside the new one
                    old, i = path + ".old", 1
                    while os.path.exists(old):
                        i += 1
                        old = f"{path}.old{i}"
                    record(old=path, new=old)
                    os.replace(path, old)
                record(create=path)
                with open(path, "xb") as out:
                    out.write(data)
                count += 1
                log(path, "")
            except (OSError, CourseError) as error:
                log(path, str(error))
    if not count:
        os.remove(journal)
    return count
