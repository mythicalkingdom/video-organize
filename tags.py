"""The bracketed version labels in video file names, and renaming one everywhere."""

import os
import re
from collections import defaultdict

import fixes
import scan

TAG = re.compile(r"\[([^\[\]]+)\]")
ID_TAG = re.compile(r"(tmdb|imdb|tvdb)id-", re.I)       # an online ID, not a label


def find(roots):
    """{label as spelled: [video paths]} for everything under the folders."""
    found = defaultdict(list)
    for path in scan.walk(roots):
        if scan.is_video(path):
            stem = os.path.splitext(os.path.basename(path))[0]
            for label in dict.fromkeys(TAG.findall(stem)):
                if not ID_TAG.match(label):
                    found[label].append(path)
    return dict(found)


def clean(label):
    """What the user typed, as a label: no brackets or characters a name cannot hold."""
    return fixes.safe_name(label.replace("[", "").replace("]", ""))


def plan(paths, old_label, new_label):
    """Changes that respell [old_label] as [new_label]; companion files follow the video."""
    folders, changes, targets = fixes.Folders(), [], set()
    for old in paths:
        if not folders.has(old):
            continue
        parent, name = os.path.split(old)
        stem, ext = os.path.splitext(name)
        new_stem = stem.replace(f"[{old_label}]", f"[{new_label}]")
        new = os.path.join(parent, new_stem + ext)
        if new == old:
            continue
        change = fixes.Change(old, new, fixes.check(old, new, folders))
        if not change.problem and new.lower() in targets:
            change.problem = "another file would get the same name"
        targets.add(new.lower())
        change.extras = [(os.path.join(parent, n), os.path.join(parent, new_stem + rest))
                         for n, rest in fixes.companions(old, folders) if n.startswith(stem)]
        changes.append(change)
    return changes
