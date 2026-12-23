# Developing Video Organize

## Running from source

To run from source: Python 3.11 or newer with Tk, and nothing else to install.
`ffmpeg` (for `ffprobe`) is optional; it gives file lengths and resolution.

- Debian/Ubuntu: `sudo apt install python3-tk`
- Windows: the python.org installer includes Tk

    python3 video_organize_gui.py

The icon is `icons/video_organize.svg`; `tools/mkicons.py` rebuilds the sizes.

## Building packages

The version is in `version.py`. Both builds write to `dist/`.

- **Debian/Ubuntu:** `packaging/build_deb.sh`, then
  `sudo apt install ./dist/video-organize_<version>_all.deb`. It adds a menu
  entry and the `video-organize` command.
- **Windows:** `packaging/win/build-win.sh installer` (on Linux, needs wine and
  Inno Setup) makes `dist/installer/VideoOrganize_setup.exe`. Python is not
  needed on the Windows computer. `ffprobe` (from FFmpeg) is optional.

On Windows, set the folder mapping in Settings to the share as Windows sees it,
for example `/media/sdb2/ => Z:\`.

Command line scan only: `python3 scan.py`

## Files it writes

- `~/.video_organize.json`: settings, including the API key (keep it private)
- `~/video_organize_data/scan-DATE/`: `report.md`, `issues.csv`, a copy of the
  NFO files and, with Jellyfin, a snapshot of its items, IDs, watched marks,
  collections and playlists. Old scans can be deleted.
- `~/video_organize_data/journal/`: what was renamed, used by Undo

## Adding a check or a fix

- Check: add `(code, description)` to `CHECKS` in `scan.py` and call
  `add(code, path, detail)` in `find_issues`.
- Fix: in `fixes.py`, write a function from a path to the corrected path and add
  it to `FIXES` under the check's code. Preview, apply and undo then work.
- Tests: `python3 -m unittest discover tests`

