"""Settings kept in ~/.video_organize.json (may hold a Jellyfin API key)."""

import json
import os

CONFIG_FILE = os.path.expanduser("~/.video_organize.json")
DATA_DIR = os.path.expanduser("~/video_organize_data")
KINDS = ("movies", "tv", "courses")


def load():
    cfg = {}
    try:
        with open(CONFIG_FILE, encoding="utf-8") as f:
            cfg = json.load(f)
    except FileNotFoundError:
        pass
    cfg.setdefault("server", "")
    cfg.setdefault("api_key", "")
    cfg.setdefault("folders", [])       # [{"path": ..., "kind": one of KINDS}]
    cfg.setdefault("path_map", {})      # server folder -> the same folder on this computer
    return cfg


def save(cfg):
    fd = os.open(CONFIG_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=1)


def folders(cfg):
    return [(os.path.normpath(f["path"]), f["kind"]) for f in cfg["folders"]]
