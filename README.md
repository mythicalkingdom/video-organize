# Video Organize

Finds naming and organization problems in a video library, previews the fixes,
applies them and can undo them. It works on its own; Jellyfin is optional.

This is early software that renames and moves your files. Keep a backup, and try
one file before a batch.

## Download

From the [Releases](https://github.com/mythicalkingdom/video-organize/releases) page:

- **Windows:** run `VideoOrganize_setup.exe`. Python is not needed. It is not
  signed, so SmartScreen may warn on first run ("More info", "Run anyway").
- **Debian/Ubuntu:** `sudo apt install ./video-organize_<version>_all.deb`

## Requirements

To run from source: Python 3.11 or newer with Tk, and nothing else to install.
`ffmpeg` (for `ffprobe`) is optional; movie import uses it to read file lengths.

- Debian/Ubuntu: `sudo apt install python3-tk`
- Windows: the python.org installer includes Tk

## Use

    python3 video_organize_gui.py

1. **Settings**: add your video folders and say what each holds:
   `movies`, `tv` (one folder per show) or `courses` (lecture series).
2. Optionally give the Jellyfin address and an API key (Dashboard > API Keys).
   This adds checks that compare file names with how Jellyfin identified them.
   If the server sees the files under other paths, fill in the folder mapping,
   for example `/srv/media/ => Z:\` or `/media/sdb2/ => /media/`.
3. **Scan library.** Scanning changes nothing.
4. Pick an issue. Where there is an automatic fix, the list is a preview of old
   and new names; untick what you do not want, then **Apply**.
5. **Undo last apply** restores the old names. **Tell Jellyfin** asks the server
   to pick up the renamed files. Changes add up until you press it, and closing
   the window with unsent changes asks what to do.

**Jellyfin is not up to date immediately.** After a rename or move it needs time
to notice, and the more files changed, the longer it takes (seconds for one
file, possibly many minutes for a large batch). Until it has finished, pressing
play on an old entry fails with a playback error. Wait, then reload the page. The
file is not damaged.

Before large changes, make a backup in Jellyfin (Dashboard > Backups): moving or
renaming files can lose watched marks and manual identification.

Automatic fixes so far:

- **Missing dot before the extension.**
- **Movie not in its own folder.** Moves each movie, with its NFO and subtitles,
  to `Title (Year) [tmdbid-N]/` inside the folder it is in now, using Jellyfin's
  identification. Unidentified movies keep their file name. Quality tags such as
  `[dvd]` become Jellyfin version labels (` - [dvd]`); a bare `3D` in a name moves into the label (` - [3D]`). Nothing is ticked to start
  with: filter the list, tick a small batch, apply, and check the result before
  doing more. Rows with a "check first" note are only ticked one at a time.
  **Look at the Year column**: the folder name records Jellyfin's match, and a
  remake picked by mistake is not always flagged. Correct it in Jellyfin
  (Identify) and scan again before moving that file.

- **Episode without SxxEyy.** `Show Episode 05 Title` in a `Season_02` folder
  becomes `Show S02E05 Title`; a course file with `Lect14` becomes
  `Course Folder S01E14`. Files with no episode number in the name are left.

- **Wrong season folder.** Moves the episode to the season its file name says,
  and removes the old season folder if that leaves it empty.

- **Show name inconsistent.** Gives every episode of a show the same start:
  the most common spelling, with spaces rather than underscores. Cosmetic, so
  apply it only where you care; filter by show.

- **Course details.** For The Great Courses. **Get course details** finds
  each course's page on their shop (or you paste the address, or use a page
  saved from your browser), checks the course number against `(TGC1234)` in the
  folder name, previews, and writes `tvshow.nfo`, lecture NFOs and the course
  picture (`fanart.jpg`, `folder.jpg`). An existing NFO is updated when the page
  has more (full overview, professor, running time); other fields in it are
  kept and the earlier file is saved as `.old`. **Update
  Jellyfin** sets each title and description from the NFO files. Avoid Jellyfin's
  "Replace all metadata" on these courses: it puts the file names back as titles.

- **Starts with A, An or The.** Renames movie folders (with the files in them),
  lone movie files and show folders. Loose movies and episodes are renamed by
  the fixes above.
- **Stray files.** Moves leftovers (old copies, temporary files) into a
  `_set_aside` folder in the same video folder. Nothing is deleted: empty that
  folder yourself when you are sure. PDFs, such as course guidebooks, are kept.

**Same episode twice** lists episodes you have more than once. Copies with
different labels (`[dvd]`, `[720p]`, `3D`) or part numbers are not listed.
**Same movie twice** and **Same episode twice** show each copy's size, length
and resolution (with FFmpeg installed), so you can decide which to keep.
**Play** opens the selected files in your usual video player, to compare them.
Right-click a row in any file list to play it or open its folder.

To remove a copy, click it (Ctrl or Shift for more) and use **Move to set
aside** or **Delete...**. Its NFO, subtitles and pictures go with it, and you
are warned if no other copy would be left.
**Versions kept apart** lists copies of one movie that differ by label or are 2D
and 3D: ticking them moves them into one folder, where Jellyfin offers them as
versions of a single movie.

**Empty folder** lists folders with nothing in them; select and **Delete...**.

The other issues are listed for you to deal with.

## Checking permissions

Jellyfin can only play what its user is allowed to read. **Check permissions...**
lists the files and folders that user cannot get at, with their owner, group and
mode, and suggests `setfacl` commands. It changes nothing and runs nothing.

It has to run on the computer that runs Jellyfin (Linux or macOS): a network
share does not show the server's real permissions. On a server without a
desktop, copy `permissions.py` to it (no other file is needed) and run:

    sudo python3 permissions.py /srv/media/movies /srv/media/tv

`sudo` lets it look inside folders your own account cannot. `--user NAME` names
the user Jellyfin runs as (default `jellyfin`); `--write` also checks what
writing NFO files needs. For Jellyfin in a container, give the user number it
runs as, and the folders as they are on the host.

## Writing NFO files

**Write NFO files...** lists the movies, shows, seasons and episodes that have no
NFO file, a backup of their details kept beside the videos. Tick the ones you
want and Jellyfin writes them, by saving each item again unchanged. It needs the
API key of your server, the NFO metadata saver turned on for the library, and
permission for Jellyfin to write to the video folders. **Broken video** lists files
under 1 MB, which have usually failed to copy or convert. Select rows there and
**Move to set aside** (undoable, into `_set_aside`) or **Delete...** (permanent,
after a confirmation). Then **Tell Jellyfin**. A file that has been replaced by a
good one since the scan is left alone. **Stray files** have the same two
buttons: they act on the ticked rows, or on the highlighted ones.

**Name and title differ** and **Year differs** can also rename: tick rows and
**Apply** to give the file Jellyfin's title, year and ID (and rename its own
folder, if it has one). Renaming is only right if Jellyfin has the right film,
so rows marked "check the match" are never ticked by **Select all**. **Show
hidden** adds the rows whose length fits, which **Select all** does tick.

**Ranges:** click a row, then Shift-click another to highlight everything
between them (Ctrl-click adds single rows). Clicking the tick box of a
highlighted row, or pressing Space, ticks them all; Shift-clicking a tick box
does the range in one go.

In those lists, select rows and press **Looks fine** to stop them being shown;
**Show hidden** brings them into view, and **Show again** restores them. A scan
also hides title and year differences where the file is about as long as the
matched film. That is good evidence, not proof.

**Labels** lists every `[label]` in your video file names, most used first. Pick
one, type the spelling you want (for example `3D SBS` for `SBS`), untick any
file to leave alone, and apply. Samba shares ignore a change of capitals
(`DVD` to `dvd`), so the app renames through a temporary name. **Undo last apply** reverses it; then **Tell
Jellyfin**. Markers written without brackets are not listed.

**Check running times** (needs Jellyfin) finds movies matched to the wrong film,
such as a remake in place of the original: it compares each file's length with
the matched film and with other films of the same title, using running times
from Wikidata. Tick the rows you agree with and **Apply**; this re-identifies
them in Jellyfin (files are not touched) and can be undone. Scan again before
moving those movies.

New names leave off a leading "A", "An" or "The" so that files sort sensibly
(`Lion King (1994)`). Jellyfin still shows the full title.

**Import movies** gives each new movie a folder of its own,
`Title (Year) [tmdbid-N]`, in the library you pick. The film is found from the
file name (and its length, if `ffprobe` is installed); check the **Film**
column and double-click a row to choose another or type the name yourself. Add a
**version label** for a second copy of a film you have. Copy, move, undo and
**Tell Jellyfin** work as below.

**Import TV** names new files and files them into a TV show or course:

1. Add files or a folder. The show named at the start of the file names is
   chosen for you; check it, or choose another (or make a new one). Banner words
   such as "online for free" are dropped from titles. For TV shows, standard
   episode titles come from [TVmaze](https://www.tvmaze.com) (CC BY-SA); only
   the show's name is sent, and the box turns this off.
   A file holding several episodes is recognised from `S01E01-E02` (or
   `S01E01E02`); otherwise select it and use **Episodes in file...**.
2. Episode numbers come from `S02E05`, `Episode 5` or (courses) `Lect05` in the
   file name. Other files are numbered in list order, from **Start at**, which
   begins after the last episode you have. Reorder or set numbers as needed.
3. **Copy** keeps the originals. Tick **Move** to delete each one after its copy
   has been checked. **Undo last apply** reverses an import.
4. **Tell Jellyfin**. For a course, then use **Get course details**.

The icon is `icons/video_organize.svg`; `tools/mkicons.py` rebuilds the sizes.

## Installing and building packages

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

## License

Video Organize is free software under the GNU General Public License, version 3
or (at your option) any later version. See `LICENSE`. There is no warranty.
