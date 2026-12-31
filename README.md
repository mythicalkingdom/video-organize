# Video Organize

Tidy a video library: movies, TV shows and lecture courses. Video Organize finds
naming and organization problems, **shows you what it would change before it
changes anything**, and can undo renames and moves. It is made for
[Jellyfin](https://jellyfin.org) libraries, and much of it works without Jellyfin.

![The main window: a list of problems and a preview of the fix](docs/screenshots/preview.png)

*The screenshots show an invented library.*

> **This is early software that renames, moves and deletes your files.** Keep a
> backup, and try one file before a batch.

## What it can do

- Give each movie its own folder, named the way Jellyfin likes it.
- Find the same movie or episode twice, compare the copies, and remove one.
- Bring the versions of a movie (DVD and 1080p, 2D and 3D) together.
- Fix episode names, wrong season folders and inconsistent show names.
- Find stray files, empty folders and broken videos.
- Name and file new movies, TV episodes and course lectures.

## Install

Download from the [Releases page](https://github.com/mythicalkingdom/video-organize/releases).

- **Windows:** run `VideoOrganize_setup.exe`. It is not signed, so Windows may
  warn you the first time: choose **More info**, then **Run anyway**. The Windows
  version has had little testing.
- **Debian, Ubuntu and similar:** in the folder you downloaded to, run
  `sudo apt install ./video-organize_<version>_all.deb`

Installing [FFmpeg](https://ffmpeg.org) as well is optional. With it, the app can
show the length and resolution of each video. The `.deb` normally installs it.

## First use

1. Press **Settings** and add your video folders. Say what each one holds:
   *movies*, *tv* (one folder per show) or *courses* (lecture series).
2. If you use Jellyfin, enter its address (such as `http://192.168.1.10:8096`)
   and an API key, which you create in Jellyfin under **Dashboard > API Keys**.
3. If this computer sees your files under a different path than the server does,
   fill in the folder mapping, for example `/srv/media/ => Z:\`.
4. Press **Scan library**. Scanning changes nothing.

## Fixing things

1. Pick a problem on the left. The files are listed on the right.
2. Where the app can fix it, you see the old and new names. Tick the files you
   want. Click a row and Shift-click another to choose a range, then press Space.
3. Press **Apply**.
4. Changed your mind? **Undo last apply** puts the names back.
5. Press **Tell Jellyfin** when you have finished.

**Give Jellyfin time.** After files move it needs a while to notice: seconds for
one file, possibly many minutes for a large batch. Until then, playing an old
entry gives an error. The file is not damaged.

**Make a Jellyfin backup first** (**Dashboard > Backups**) before large changes.
Moving files can lose watched marks and manual identification.

Read the **Check first** column, and look at the **Year** shown for a movie. If
Jellyfin has identified the wrong film, correct it there (**Identify**) and scan
again before renaming.

| Problem | What you can do |
|---|---|
| Movie not in own folder | Move it to `Title (Year) [tmdbid-N]/`, with its subtitles and other files. The ID comes from Jellyfin |
| Same movie twice, Same episode twice | Compare, play, set aside or delete |
| Versions kept apart | Move them into one folder, so Jellyfin offers a choice |
| Name and title differ, Year differs | Rename the file to match Jellyfin |
| Episode without SxxEyy, Wrong season folder, Show name inconsistent | Rename or move |
| Starts with A, An or The | Rename so that it sorts by the next word |
| Missing dot before extension | Add it |
| Stray files, Broken video (under 1 MB) | Set aside or delete |
| Empty folder | Delete |
| Course NFO problems | Get details for The Great Courses |

Other problems are listed for you to look into. Some need Jellyfin, such as those
comparing your file names with how it identified them. If a listed file is fine,
press **Looks fine** and it stays off the list.

## Comparing duplicates

![Two copies of each movie with size, length and resolution](docs/screenshots/duplicates.png)

Copies are shaded in groups, with size, length and resolution. Select one, or
several with Ctrl or Shift, then:

- **Play** opens them in your usual video player.
- **Move to set aside** moves them into a `_set_aside` folder, which you can undo.
- **Delete...** removes them for good.

Subtitles, pictures and NFO files that belong to a copy go with it. You are
warned if no other copy would be left. A bigger file is not always a better
picture, so play both when in doubt.

Right-click a row in the file lists for **Play** and **Open folder**.

## Adding new videos

![Importing TV episodes, with the show chosen and titles filled in](docs/screenshots/import-tv.png)

**Import TV**: add files or a folder. The show is picked from the file names, and
standard episode titles are filled in from [TVmaze](https://www.tvmaze.com)
(CC BY-SA). Check the season and numbers, then press **Copy**. Tick **Move** if
you do not want to keep the originals. A highlighted row deserves a second look:
DVD episode order often differs from broadcast order.

A file that is still being recorded or converted is not imported. It shows as
"still being written" if it changed in the last minute or has a temporary file
beside it (such as `name.tmp.mkv`), and is checked again every few seconds. A
`.tmp` file left over from a job that failed has to be deleted first.

A file holding two episodes is recognised from a name like `S01E01-E02`;
otherwise select it and use **Episodes in file...**.

**Import movies** (needs Jellyfin) puts each film in its own folder in the library
you choose. Check the **Film** column; double-click a row to pick another. Give a
**version label**, such as `1080p`, to a second copy of a film you already have.

## More tools

- **Check running times** finds movies Jellyfin has matched to the wrong film,
  such as a remake instead of the original.
- **Labels** changes a tag like `[SBS]` to `[3D SBS]` in every file name at once.
- **Write NFO files** has Jellyfin save each item's details beside the video, as a
  backup. Turn on the **Nfo** metadata saver for the library in Jellyfin, and
  make sure Jellyfin may write to your folders.

## Checking permissions

Jellyfin can only play files its user is allowed to read. **Check permissions**
(Linux and macOS) lists what it cannot get at and suggests commands to fix that.
It changes nothing.

It must run on the computer that runs Jellyfin. For a server without a desktop,
download `permissions.py` from the Releases page, copy it there and run:

    sudo python3 permissions.py /path/to/movies /path/to/tv

Add `--user NAME` if Jellyfin does not run as `jellyfin`, and `--write` to check
that it can also write.

## Privacy

The app has no account and collects nothing. It connects only to:

- your Jellyfin server;
- TVmaze, with the show's name, when importing TV (you can switch this off);
- Wikidata, with film ID numbers, to compare running times (during a scan with
  Jellyfin, and in **Check running times**);
- The Great Courses, only when you ask for course details.

Your settings, including the Jellyfin API key, are in `~/.video_organize.json`.
Keep that file private. Scan reports and undo records are in
`~/video_organize_data`; old reports can be deleted.

## Help and license

Report problems on the
[issues page](https://github.com/mythicalkingdom/video-organize/issues).
Developers: see [docs/DEVELOPING.md](docs/DEVELOPING.md).

Video Organize is free software under the GNU General Public License, version 3
or later. See [LICENSE](LICENSE). There is no warranty.
