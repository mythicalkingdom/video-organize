#!/usr/bin/env python3
"""Video Organize: find problems in a video library, preview fixes, apply and undo."""

import os
import queue
import concurrent.futures
import threading
import tkinter as tk
from collections import Counter, defaultdict
from tkinter import filedialog, ttk
from tkinter import font as tkfont

import dialogs
import player
import fixes
import permissions
import mediainfo
import review
import scan
import settings
from course_window import CourseWindow
from import_window import ImportWindow
from jellyfin import Jellyfin
from movie_window import MovieWindow
from nfo_window import NfoWindow
from permission_window import PermissionWindow
from runtime_window import RuntimeWindow
from tag_window import TagWindow
from ticks import bind_ticks
from tk_style import (AMBER, BORDER, GREEN, MUTED, PRIMARY, RED, TEXT, ThinScrollbar,
                      apply_theme, enable_high_dpi, flat_button, pick_family, section)
from version import __version__

ON, OFF = "\u2611", "\u2610"
# Renaming to Jellyfin's name is only right if Jellyfin has the right film.
MATCHED = ("title_differs", "year_differs")
COMPARE = ("duplicate", "duplicate_episode")        # lists shown with size, length and resolution
MOVES = ("loose_movie", "season_folder", "stray", "versions")        # fixes that change a file's folder

SHORT = {
    "broken": "Broken video",
    "duplicate_episode": "Same episode twice",
    "empty_folder": "Empty folder",
    "article": "Starts with A, An or The",
    "no_dot": "Missing dot before extension",
    "not_in_jellyfin": "Not listed by Jellyfin",
    "gone": "Listed but not on disk",
    "unidentified": "Not identified",
    "title_differs": "Name and title differ",
    "year_differs": "Year differs",
    "duplicate": "Same movie twice",
    "versions": "Versions kept apart",
    "loose_movie": "Movie not in own folder",
    "episode_name": "Episode without SxxEyy",
    "season_folder": "Wrong season folder",
    "episode_differs": "Episode number differs",
    "show_name": "Show name inconsistent",
    "course_nfo": "Course NFO problems",
    "bad_char": "Unusable characters",
    "stray": "Stray files",
}


def scrolled_tree(parent, columns, ui, **options):
    """Treeview with a thin scrollbar. columns is [(id, heading, width, stretch)]."""
    tree = ttk.Treeview(parent, columns=[c[0] for c in columns], show="headings", **options)
    for name, heading, width, stretch in columns:
        tree.heading(name, text=heading, anchor="w")
        tree.column(name, width=width, minwidth=30, stretch=stretch, anchor="w")
    tree.pack(fill=tk.BOTH, expand=True, padx=1, pady=1)
    bar = ThinScrollbar(parent, command=tree.yview)
    tree.configure(yscrollcommand=bar.set)
    return tree


class SettingsDialog(tk.Toplevel):
    def __init__(self, app):
        super().__init__(app.root, bg="white")
        self.app, ui = app, app.ui
        self.title("Settings")
        self.transient(app.root)
        self.geometry("720x650")
        cfg = settings.load()

        main = tk.Frame(self, bg="white")
        main.pack(fill=tk.BOTH, expand=True, padx=15, pady=12)

        buttons = tk.Frame(main, bg="white")
        buttons.pack(side=tk.BOTTOM, fill=tk.X, pady=(12, 0))
        flat_button(buttons, "Save", self.save, ui).pack(side=tk.RIGHT)
        flat_button(buttons, "Cancel", self.destroy, ui, primary=False).pack(side=tk.RIGHT, padx=8)

        outer, box = section(main, "Video folders", ui)
        outer.pack(fill=tk.BOTH, expand=True)
        self.tree = scrolled_tree(box, [("path", "Folder", 500, True), ("kind", "Contains", 120, False)],
                                  ui, height=5)
        for folder in cfg["folders"]:
            self.tree.insert("", "end", values=(folder["path"], folder["kind"]))
        row = tk.Frame(main, bg="white")
        row.pack(fill=tk.X, pady=(6, 12))
        tk.Label(row, text="New folder contains", bg="white", fg=TEXT, font=(ui, 11)).pack(side=tk.LEFT)
        self.kind = ttk.Combobox(row, values=settings.KINDS, state="readonly", width=10)
        self.kind.set(settings.KINDS[0])
        self.kind.pack(side=tk.LEFT, padx=8)
        flat_button(row, "Add folder...", self.add_folder, ui, primary=False).pack(side=tk.LEFT)
        flat_button(row, "Remove", self.remove_folder, ui, primary=False).pack(side=tk.LEFT, padx=8)

        outer, box = section(main, "Jellyfin (optional)", ui)
        outer.pack(fill=tk.X)
        grid = tk.Frame(box, bg="white")
        grid.pack(fill=tk.X, padx=10, pady=10)
        grid.columnconfigure(1, weight=1)
        self.server = tk.StringVar(value=cfg["server"])
        self.key = tk.StringVar(value=cfg["api_key"])
        for line, (label, var, show) in enumerate((("Server address", self.server, ""),
                                                   ("API key", self.key, "*"))):
            tk.Label(grid, text=label, bg="white", fg=TEXT, font=(ui, 11)).grid(row=line, column=0, sticky="w")
            ttk.Entry(grid, textvariable=var, show=show, font=(ui, 11)).grid(
                row=line, column=1, sticky="ew", padx=(10, 0), pady=3)
        tk.Label(grid, bg="white", fg=MUTED, font=(ui, 10), justify="left", anchor="w",
                 text="Example: http://192.168.1.10:8096\nMake a key in Jellyfin under Dashboard > API Keys."
                 ).grid(row=2, column=1, sticky="w", padx=(10, 0))
        tk.Label(grid, bg="white", fg=TEXT, font=(ui, 11), text="Folder mapping").grid(
            row=3, column=0, sticky="nw", pady=(8, 0))
        self.mapping = tk.Text(grid, height=3, font=(ui, 11), relief="flat", highlightthickness=1,
                               highlightbackground=BORDER, highlightcolor=BORDER, fg=TEXT)
        self.mapping.grid(row=3, column=1, sticky="ew", padx=(10, 0), pady=(8, 0))
        self.mapping.insert("1.0", "\n".join(f"{a} => {b}" for a, b in cfg["path_map"].items()))
        tk.Label(grid, bg="white", fg=MUTED, font=(ui, 10), justify="left",
                 text="Only if this computer sees the files under a different path than the server does.\n"
                      "One per line:  folder on the server => the same folder here"
                 ).grid(row=4, column=1, sticky="w", padx=(10, 0))
        self.grab_set()

    def add_folder(self):
        path = filedialog.askdirectory(parent=self, mustexist=True)
        if path:
            self.tree.insert("", "end", values=(os.path.normpath(path), self.kind.get()))

    def remove_folder(self):
        for row in self.tree.selection():
            self.tree.delete(row)

    def save(self):
        mapping = {}
        for line in self.mapping.get("1.0", "end").splitlines():
            if line.strip():
                server, arrow, local = line.partition("=>")
                if not arrow or not server.strip() or not local.strip():
                    dialogs.showerror("Folder mapping", f"Expected 'server => here':\n{line}", parent=self)
                    return
                mapping[server.strip()] = local.strip()
        cfg = settings.load()
        cfg.update(server=self.server.get().strip(), api_key=self.key.get().strip(), path_map=mapping,
                   folders=[{"path": str(self.tree.set(r, "path")), "kind": self.tree.set(r, "kind")}
                            for r in self.tree.get_children()])
        settings.save(cfg)
        self.app.say("Settings saved. Scan again to use them.")
        self.destroy()


class App:
    def __init__(self, root):
        self.root = root
        self.ui = ui = pick_family(root, "Segoe UI", "Noto Sans", "DejaVu Sans",
                                   fallback=tkfont.nametofont("TkDefaultFont").actual("family"))
        apply_theme(ui)
        root.title(f"Video Organize {__version__}")
        self.set_icon()
        root.configure(bg="white")
        root.geometry(f"{min(1350, root.winfo_screenwidth() - 40)}x800")
        root.minsize(900, 600)
        root.protocol("WM_DELETE_WINDOW", self.close)

        self.events = queue.Queue()
        self.busy = False
        self.closed = False
        self.issues = {}            # check code -> [(path, detail)]
        self.changes = {}           # tree row -> fixes.Change
        self.plan = []              # every Change for the chosen issue
        self.ticked = set()         # old paths ticked for applying
        self.code = None

        main = tk.Frame(root, bg="white")
        main.pack(fill=tk.BOTH, expand=True, padx=15, pady=(10, 15))

        head = tk.Frame(main, bg="white")
        head.pack(fill=tk.X, pady=(0, 8))
        tk.Label(head, text="Video Organize", font=(ui, 18), fg=PRIMARY, bg="white").pack(side=tk.LEFT)
        flat_button(head, "Close", self.close, ui).pack(side=tk.RIGHT)
        self.settings_button = flat_button(head, "Settings", lambda: SettingsDialog(self), ui, primary=False)
        self.settings_button.pack(side=tk.RIGHT, padx=8)
        if permissions.SUPPORTED:          # Windows has no owners and modes to check
            flat_button(head, "Check permissions...", lambda: PermissionWindow(self, scrolled_tree), ui,
                        primary=False).pack(side=tk.RIGHT)

        bar = tk.Frame(main, bg="white")
        bar.pack(fill=tk.X, pady=(0, 8))
        self.scan_button = flat_button(bar, "Scan library", self.start_scan, ui)
        self.scan_button.pack(side=tk.LEFT)
        self.times_button = flat_button(bar, "Check running times...",
                                        lambda: RuntimeWindow(self, scrolled_tree), ui, primary=False)
        self.times_button.pack(side=tk.LEFT, padx=(8, 0))
        self.movie_button = flat_button(bar, "Import movies...", lambda: MovieWindow(self, scrolled_tree), ui,
                                        primary=False)
        self.movie_button.pack(side=tk.LEFT, padx=(8, 0))
        self.import_button = flat_button(bar, "Import TV...", lambda: ImportWindow(self, scrolled_tree), ui,
                                         primary=False)
        self.import_button.pack(side=tk.LEFT, padx=(8, 0))
        self.labels_button = flat_button(bar, "Labels...", lambda: TagWindow(self, scrolled_tree), ui,
                                         primary=False)
        self.labels_button.pack(side=tk.LEFT, padx=(8, 0))
        self.nfo_button = flat_button(bar, "Write NFO files...", lambda: NfoWindow(self, scrolled_tree), ui,
                                      primary=False)
        self.nfo_button.pack(side=tk.LEFT, padx=(8, 0))
        line = tk.Frame(main, bg="white")
        line.pack(fill=tk.X, pady=(0, 6))
        self.status = tk.Label(line, bg="white", fg=MUTED, font=(ui, 11), anchor="w")
        self.status.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self.progress = ttk.Progressbar(line, style="Red.Horizontal.TProgressbar",
                                        mode="indeterminate", length=180)

        # Log first from the bottom, so it keeps its height when the window shrinks.
        outer, box = section(main, "Log", ui)
        outer.pack(side=tk.BOTTOM, fill=tk.X, pady=(10, 0))
        self.log = tk.Text(box, height=6, font=(ui, 10), fg=TEXT, bg="white", relief="flat",
                           highlightthickness=0, padx=8, pady=6, wrap="word", state="disabled")
        self.log.pack(fill=tk.X)
        scrollbar = ThinScrollbar(box, command=self.log.yview)
        self.log.configure(yscrollcommand=scrollbar.set)
        for tag, colour in (("done", GREEN), ("error", RED), ("warn", AMBER)):
            self.log.tag_configure(tag, foreground=colour)

        body = tk.Frame(main, bg="white")
        body.pack(fill=tk.BOTH, expand=True)

        left, box = section(body, "Issues", ui, expand=True)
        left.pack(side=tk.LEFT, fill=tk.Y)
        self.checks = scrolled_tree(box, [("name", "Issue", 250, False), ("count", "Count", 75, False)], ui,
                                    selectmode="browse")
        self.checks.bind("<<TreeviewSelect>>", self.pick_check)

        right = tk.Frame(body, bg="white")
        right.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(12, 0))
        self.heading = tk.Label(right, bg="white", fg="#3d5a8a", font=(ui, 12), anchor="w", text="Files")
        self.heading.pack(fill=tk.X, pady=(0, 4))
        row = tk.Frame(right, bg="white")
        row.pack(fill=tk.X, pady=(0, 4))
        tk.Label(row, text="Filter", bg="white", fg=TEXT, font=(ui, 11)).pack(side=tk.LEFT)
        self.filter = tk.StringVar()
        ttk.Entry(row, textvariable=self.filter, font=(ui, 11)).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=8)
        self.shown = tk.Label(row, bg="white", fg=MUTED, font=(ui, 10))
        self.shown.pack(side=tk.LEFT)
        self.filter.trace_add("write", lambda *_: self.fill_files())
        self.show_hidden = tk.BooleanVar(value=False)
        self.hidden_box = ttk.Checkbutton(row, variable=self.show_hidden, command=self.fill_files)
        self.hidden = {}            # check code -> {path: (detail, why hidden)}

        actions = tk.Frame(right, bg="white")
        actions.pack(side=tk.BOTTOM, fill=tk.X, pady=(8, 0))
        self.apply_button = flat_button(actions, "Apply", self.start_apply, ui)
        self.apply_button.pack(side=tk.LEFT)
        self.all_button = flat_button(actions, "Select all / none", self.toggle_all, ui, primary=False)
        self.all_button.pack(side=tk.LEFT, padx=8)
        self.undo_button = flat_button(actions, "Undo last apply", self.start_undo, ui, primary=False)
        self.undo_button.pack(side=tk.LEFT)
        self.fine_button = flat_button(actions, "Looks fine", self.mark_fine, ui)
        self.details_button = flat_button(actions, "Get course details...", self.open_courses, ui)
        self.tell_button = flat_button(actions, "Tell Jellyfin", self.tell_jellyfin, ui, primary=False)
        self.tell_button.pack(side=tk.RIGHT)
        self.renamed = []           # (old, new) not yet reported to Jellyfin

        self.actions = actions
        self.broken_row = tk.Frame(right, bg="white")
        self.aside_button = flat_button(self.broken_row, "Move to set aside", self.set_aside, ui)
        self.aside_button.pack(side=tk.LEFT)
        self.delete_button = flat_button(self.broken_row, "Delete...", self.delete_chosen, ui, primary=False)
        self.delete_button.pack(side=tk.LEFT, padx=8)
        self.play_button = flat_button(self.broken_row, "Play", self.play_chosen, ui, primary=False)

        # Full text of the clicked row; long names do not fit in the columns.
        self.full = tk.Text(right, height=4, font=(ui, 10), fg=MUTED, bg="white", relief="flat",
                            highlightthickness=0, wrap="char", state="disabled")
        self.full.pack(side=tk.BOTTOM, fill=tk.X, pady=(4, 0))
        box = tk.Frame(right, bg="white", highlightthickness=1, highlightbackground=BORDER)
        box.pack(fill=tk.BOTH, expand=True)
        self.files = scrolled_tree(box, [("mark", "", 34, False), ("folder", "Folder", 140, True),
                                         ("name", "File now", 220, True), ("result", "Details", 230, True),
                                         ("year", "Year", 55, False), ("note", "Check first", 140, True),
                                         ("size", "Size", 80, False), ("length", "Length", 70, False),
                                         ("res", "Resolution", 95, False)], ui)
        self.files.tag_configure("shade", background="#f3f4f8")
        self.info_run = 0
        self.files.tag_configure("blocked", foreground=AMBER)
        bind_ticks(self.files,
                   lambda row: row in self.changes and not self.changes[row].problem,
                   lambda row: self.changes[row].old in self.ticked,
                   self.set_tick, self.update_buttons)
        self.files.bind("<<TreeviewSelect>>", self.show_full)
        self.files.bind("<Double-1>", self.open_folder)
        player.add_menu(self.files, self.row_path)
        self.hint = tk.Label(box, bg="white", fg=MUTED, font=(ui, 11), justify="center")

        self.load_last_scan()
        self.root.after(100, self.poll)

    def set_icon(self):
        """For the window and task bar; dialogs inherit it."""
        folder = os.path.join(os.path.dirname(os.path.abspath(__file__)), "icons")
        try:
            self.icons = [tk.PhotoImage(file=os.path.join(folder, f"video_organize-{size}.png"))
                          for size in (256, 64, 48, 32, 16)]
            self.root.iconphoto(True, *self.icons)
        except tk.TclError:
            pass                    # the icon is only decoration

    # ---- log and background work
    def say(self, text, tag=""):
        self.log.configure(state="normal")
        self.log.insert("end", text + "\n", tag)
        self.log.see("end")
        self.log.configure(state="disabled")

    def run(self, work, finish):
        """Run work() in a thread; finish(result) is called back in the window."""
        self.busy = True
        self.update_buttons()
        self.progress.pack(side=tk.RIGHT)
        self.progress.start(12)

        def target():
            try:
                self.events.put(("finished", finish, work()))
            except Exception as error:          # shown to the user rather than lost in a thread
                self.events.put(("failed", None, str(error) or type(error).__name__))

        threading.Thread(target=target, daemon=True).start()

    def poll(self):
        while not self.events.empty():
            kind, finish, value = self.events.get()
            if kind == "info":
                if self.files.exists(finish) and self.code in COMPARE:
                    for column, text in zip(("size", "length", "res"), value):
                        self.files.set(finish, column, text)
            elif kind == "progress":
                self.status.configure(text=value)
            elif kind == "log":
                self.say(*value)
            else:
                self.busy = False
                self.progress.stop()
                self.progress.pack_forget()
                if kind == "failed":
                    self.status.configure(text="Stopped.")
                    self.say(value, "error")
                else:
                    finish(value)
                    if self.closed:
                        return
                self.update_buttons()
        self.root.after(100, self.poll)

    def close(self):
        if self.busy:
            dialogs.showinfo("Still working", "Please wait for the current job to finish.", parent=self.root)
            return
        if self.renamed and settings.load()["api_key"]:
            count = len(self.renamed)
            answer = dialogs.askyesnocancel(
                "Jellyfin has not been told",
                f"{count} file change{'' if count == 1 else 's'} not sent to Jellyfin.\n\n"
                "Yes: tell Jellyfin, then close\nNo: close without telling it\nCancel: stay open",
                icon="warning", parent=self.root)
            if answer is None:
                return
            if answer:
                self.tell_jellyfin(then=self.destroy)         # stays open if that fails
                return
        self.destroy()

    def destroy(self):
        self.closed = True
        self.root.destroy()

    # ---- scanning
    def start_scan(self):
        cfg = settings.load()
        if not cfg["folders"]:
            SettingsDialog(self)
            return
        self.say("Scanning (nothing is changed) ...")
        self.run(lambda: scan.run_scan(cfg, lambda text: self.events.put(("progress", None, text))),
                 self.show_scan)

    def load_last_scan(self):
        last = scan.latest_scan()
        if last:
            self.show_scan(last, fresh=False)
        else:
            self.fill_checks()
            self.status.configure(text="Set your folders under Settings, then scan.")

    def show_scan(self, result, fresh=True):
        out_dir, issues, totals = result
        self.issues = defaultdict(list)
        self.hidden = defaultdict(dict)
        marked, lengths = review.marked(), review.length_ok(out_dir)
        folders = fixes.Folders()
        for code, path, detail in issues:
            # Skip what has been fixed since the scan was made.
            if code in fixes.FIXES and not folders.has(path):
                continue
            if (code, path) in marked:
                self.hidden[code][path] = (detail, "marked fine")
            elif (code, path) in lengths:
                self.hidden[code][path] = (detail, "length fits")
            else:
                self.issues[code].append((path, detail))
        when = os.path.basename(out_dir)[5:]
        when = f"{when[:4]}-{when[4:6]}-{when[6:8]} {when[9:11]}:{when[11:13]}"
        self.status.configure(text=f"Scan of {when}: {totals}")
        if fresh:
            self.say(f"Scan finished. Report saved in {out_dir}", "done")
        self.fill_checks()

    def fill_checks(self):
        keep = self.code
        self.checks.delete(*self.checks.get_children())
        counts = Counter({code: len(rows) for code, rows in self.issues.items()})
        for code, _ in scan.CHECKS:
            if counts[code] or self.hidden.get(code):
                self.checks.insert("", "end", iid=code, values=(SHORT.get(code, code), counts[code]))
        rows = self.checks.get_children()
        self.code = keep if keep in rows else (rows[0] if rows else None)
        if self.code:
            self.checks.selection_set(self.code)
        self.show_files()

    # ---- the file list (the dry run)
    def pick_check(self, _event):
        selection = self.checks.selection()
        if selection and selection[0] != self.code:
            self.code = selection[0]
            self.show_hidden.set(False)
            self.show_files()

    def show_files(self):
        """Work out the preview for the chosen issue, then list it."""
        self.hint.place_forget()
        rows = self.issues.get(self.code, [])
        fixable = self.code in fixes.FIXES
        title = dict(scan.CHECKS).get(self.code, "Files")
        self.heading.configure(text=title + ("  -  preview" if fixable else
                                             "  -  list only, no automatic fix yet"
                                             if self.code and self.code not in fixes.REMOVABLE else ""))
        if self.code == "stray":
            self.heading.configure(text=title + "  -  tick or select files")
        self.files.heading("result", text="New folder" if self.code in MOVES else "New name" if fixable else "Details")
        columns = ("mark", "folder", "name", "result", "year", "note")
        compare = self.code in COMPARE
        self.details_button.pack_forget()
        self.fine_button.pack_forget()
        self.broken_row.pack_forget()
        self.apply_button.pack_forget()
        self.aside_button.pack_forget()
        self.play_button.pack_forget()
        if self.code in fixes.COPIES or self.code == "broken":
            self.play_button.pack(side=tk.LEFT)
        if self.code != "empty_folder":      # nothing there to keep
            self.aside_button.pack(side=tk.LEFT, before=self.delete_button)
        if self.code in fixes.REMOVABLE:     # these have their own buttons
            self.broken_row.pack(side=tk.BOTTOM, fill=tk.X, pady=(8, 0), after=self.actions)
        if self.code in review.CODES:
            self.fine_button.pack(side=tk.LEFT, padx=8, after=self.undo_button)
        if fixable and self.code not in fixes.REMOVABLE:
            self.apply_button.pack(side=tk.LEFT, before=self.all_button)
        if self.code == "course_nfo":
            self.heading.configure(text=title)
            self.details_button.pack(side=tk.LEFT, padx=8, after=self.undo_button)
        self.files.configure(displaycolumns=columns if self.code == "loose_movie" else
                             ("mark", "folder", "name", "result", "note") if fixable else
                             ("folder", "name", "size", "length", "res") if compare else
                             ("folder", "name", "result"))
        paths = [path for path, _ in rows]
        fits = set()
        if self.code in MATCHED:    # hidden because the length fits: the safest ones to rename
            fits = {p for p, (_, why) in self.hidden.get(self.code, {}).items() if why == "length fits"}
        self.fit_columns()
        self.plan = fixes.plan(self.code, paths + sorted(fits)) if fixable else []
        if self.code in MATCHED:
            for change in self.plan:
                change.note = "" if change.old in fits else ", ".join(filter(None, ["check the match", change.note]))
        # Renames of obvious mistakes start ticked; moves are chosen batch by batch.
        self.ticked = {c.old for c in self.plan if self.code == "no_dot" and not c.problem}
        if self.filter.get():
            self.filter.set("")         # which lists the rows
        else:
            self.fill_files()
        if not rows and not self.hidden.get(self.code):
            self.hint.configure(text="Nothing to show.\nPress Scan library to check your folders.")
            self.hint.place(relx=0.5, rely=0.45, anchor="center")

    def read_info(self, rows):
        """Fill in size, length and resolution without holding up the window."""
        self.info_run += 1
        run = self.info_run

        def target():
            with concurrent.futures.ThreadPoolExecutor(4) as pool:
                def one(row):
                    if run == self.info_run:            # the list is still the same one
                        self.events.put(("info", row, mediainfo.info(rows[row])))
                list(pool.map(one, rows))
            try:
                mediainfo.save()
            except (OSError, RuntimeError):             # only a cache
                pass

        threading.Thread(target=target, daemon=True).start()

    def fit_columns(self):
        """Share the width among the columns shown; Tk leaves the last one off the edge."""
        fixed = {"mark": 34, "year": 55, "size": 80, "length": 70, "res": 95}
        weights = {"folder": 140, "name": 230, "result": 230, "note": 160}
        shown = self.files["displaycolumns"]
        width = self.files.winfo_width()
        if width < 200:             # not on screen yet
            return
        spare = width - sum(fixed.get(c, 0) for c in shown) - 4
        total = sum(weights.get(c, 0) for c in shown)
        for column in shown:
            self.files.column(column, width=fixed.get(column) or spare * weights[column] // total)

    def fill_files(self):
        self.files.delete(*self.files.get_children())
        self.changes = {}
        folders = settings.folders(settings.load())
        wanted = self.filter.get().lower().split()

        def split(path):
            return os.path.split(scan.display_path(path, folders))

        def matches(*texts):
            text = " ".join(texts).lower()
            return all(word in text for word in wanted)

        hidden = self.hidden.get(self.code, {})
        if self.code in fixes.FIXES:
            for change in self.plan:
                if change.old in hidden and not self.show_hidden.get():
                    continue
                new = os.path.basename(change.new)
                if self.code == "versions":
                    new = os.path.join(os.path.basename(os.path.dirname(change.new)), new)
                elif self.code in MOVES:
                    new = os.path.basename(os.path.dirname(change.new))
                note = change.problem or change.note or ("length fits" if change.old in hidden else "")
                if self.code == "stray":
                    size = os.path.getsize(change.old) if os.path.exists(change.old) else 0
                    new = f"{scan.SET_ASIDE}  ({size / 1e9:.1f} GB)" if size >= 1e8 else scan.SET_ASIDE
                if not matches(scan.display_path(change.old, folders), new, note):
                    continue
                mark = "" if change.problem else ON if change.old in self.ticked else OFF
                row = self.files.insert("", "end", values=(mark, *split(change.old), new, change.year, note),
                                        tags=("blocked",) if change.problem else ())
                self.changes[row] = change
            total = sum(c.old not in hidden or self.show_hidden.get() for c in self.plan)
        else:
            rows = self.issues.get(self.code, [])
            compare = self.code in COMPARE
            if compare:                 # copies of one thing next to each other
                copies = self.copies_of(self.code, rows)

                def group(row):
                    return min([row[0], *copies[row[0]]]).lower(), row[0].lower()
                rows = sorted(rows, key=group)
            previous, shade, listed = None, True, {}
            for path, detail in rows:
                if matches(scan.display_path(path, folders), detail):
                    tags = (path,)
                    if compare:
                        if group((path, detail))[0] != previous:
                            previous, shade = group((path, detail))[0], not shade
                        tags = (path, "shade") if shade else (path,)
                    row = self.files.insert("", "end", values=("", *split(path), detail, "", ""), tags=tags)
                    if compare:
                        listed[row] = path
            if listed:
                self.read_info(listed)
            total = len(rows)
        if self.show_hidden.get():
            planned = {c.old for c in self.changes.values()}
            for path, (detail, why) in hidden.items():
                if path not in planned and matches(scan.display_path(path, folders), detail, why):
                    self.files.insert("", "end", values=("", *split(path), f"[{why}] {detail}", "", ""),
                                      tags=(path,))
                    total += 1
        count = len(self.hidden.get(self.code, {}))
        if count:
            self.hidden_box.configure(text=f"Show {count} hidden")
            self.hidden_box.pack(side=tk.LEFT, padx=(10, 0))
        else:
            self.hidden_box.pack_forget()
            self.show_hidden.set(False)
        self.shown.configure(text=f"{len(self.files.get_children())} of {total}")
        self.set_full("Click a row to see its full path. Double-click opens its folder." if self.code else "")
        self.update_buttons()

    def open_courses(self):
        CourseWindow(self, scrolled_tree)

    def set_full(self, text):
        self.full.configure(state="normal")
        self.full.delete("1.0", "end")
        self.full.insert("end", text)
        self.full.configure(state="disabled")

    def review_selection(self):
        """(paths selected in a review list, whether all of them are already hidden)."""
        paths = [self.changes[row].old if row in self.changes else self.files.item(row, "tags")[0]
                 for row in self.files.selection()]
        hidden = self.hidden.get(self.code, {})
        return paths, bool(paths) and all(p in hidden for p in paths)

    def mark_fine(self):
        paths, hidden = self.review_selection()
        if not paths:
            return
        rows, set_aside = self.issues[self.code], self.hidden[self.code]
        if hidden:
            paths = [p for p in paths if set_aside[p][1] == "marked fine"]
            if not paths:
                self.say("These are hidden because the length fits; there is no mark to remove.", "warn")
                return
            review.mark([(self.code, p) for p in paths], fine=False)
            rows += [(p, set_aside.pop(p)[0]) for p in paths]
        else:
            paths = [p for p in paths if p not in set_aside]
            review.mark([(self.code, p) for p in paths])
            set_aside.update({p: (d, "marked fine") for p, d in rows if p in paths})
            self.issues[self.code] = [(p, d) for p, d in rows if p not in paths]
        self.fill_checks()

    # ---- broken videos and stray files
    def chosen_paths(self):
        """The ticked files; with nothing ticked, the highlighted rows."""
        ticked = [c.old for c in self.selected_changes()]
        if ticked:
            return ticked
        return [self.changes[row].old if row in self.changes else self.files.item(row, "tags")[0]
                for row in self.files.selection()]

    def still_removable(self):
        paths = self.chosen_paths()
        chosen = [p for p in paths if fixes.REMOVABLE[self.code](p)]
        if len(chosen) < len(paths):
            self.say(f"{len(paths) - len(chosen)} file(s) are gone or have changed; they are left alone. "
                     "Scan again to refresh the list.", "warn")
        return chosen

    def name_list(self, paths):
        folders = settings.folders(settings.load())
        lines = [scan.display_path(p, folders) for p in paths[:8]]
        if len(paths) > 8:
            lines.append(f"... and {len(paths) - 8} more")
        return "\n".join(lines)

    def copies_of(self, code, rows):
        """{path: the other listed or hidden copies of it} for a duplicate list."""
        folders = settings.folders(settings.load())
        where = defaultdict(list)       # as the details name them: by path, or for episodes by file name
        for path, _ in [*rows, *((p, d) for p, (d, _) in self.hidden.get(code, {}).items())]:
            name = os.path.basename(path) if code == "duplicate_episode" else scan.display_path(path, folders)
            where[name].append(path)
        return {path: [q for name in detail.removeprefix("also: ").split("; ") for q in where.get(name, ())
                       if q != path] for path, detail in rows}

    def last_copies(self, chosen):
        """Those of the chosen files that leave no other copy behind."""
        rows = [*self.issues[self.code], *((p, d) for p, (d, _) in self.hidden.get(self.code, {}).items())]
        copies, going = self.copies_of(self.code, rows), set(chosen)
        return [p for p in chosen
                if not any(q not in going and os.path.isfile(q) for q in copies.get(p, []))]

    def copy_warning(self, chosen):
        """What to say before removing copies; empty for other lists."""
        if self.code not in fixes.COPIES:
            return ""
        text = "Each file's NFO, subtitles and pictures go with it.\n\n"
        last = self.last_copies(chosen)
        if last:
            text += f"WARNING: no other copy would be left of:\n{self.name_list(last)}\n\n"
        return text

    def removed(self, paths, message):
        """Take files that have left the library off the lists."""
        gone = set(paths)
        for code, rows in list(self.issues.items()):
            self.issues[code] = [(p, d) for p, d in rows if p not in gone]
        for rows in self.hidden.values():
            for path in gone:
                rows.pop(path, None)
        for code in fixes.COPIES:       # a file with no other copy left is no longer a duplicate
            rows = self.issues.get(code, [])
            copies = self.copies_of(code, rows)
            self.issues[code] = [(p, d) for p, d in rows if any(map(os.path.isfile, copies[p]))]
        if self.code != "stray":            # Jellyfin does not list stray files
            self.renamed += [(path, None) for path in paths]
        self.say(message, "done" if paths else "warn")
        self.fill_checks()

    def set_aside(self):
        chosen = self.still_removable()
        if not chosen or not dialogs.askyesno(
                "Set aside", f"Move {len(chosen)} file(s) into {scan.SET_ASIDE}?\n\n{self.name_list(chosen)}\n\n"
                f"{self.copy_warning(chosen)}Undo last apply puts them back.", parent=self.root):
            return
        changes = fixes.plan_copies(chosen) if self.code in fixes.COPIES else fixes.plan("stray", chosen)

        def finish(result):
            done = [old for old, _ in result[1]]
            self.removed(done, f"{len(done)} file(s) set aside.")

        self.run(lambda: fixes.apply(changes, self.log_change), finish)

    def delete_chosen(self):
        chosen = self.still_removable()
        if not chosen or not dialogs.askyesno(
                "Delete for good", f"Permanently delete {len(chosen)} file(s)?\n\n{self.name_list(chosen)}\n\n"
                f"{self.copy_warning(chosen)}This cannot be undone.", icon="warning", default="no",
                parent=self.root):
            return

        def log(path, error):
            name = os.path.basename(path)
            self.events.put(("log", None, (f"Could not delete {name}: {error}", "error") if error
                             else (f"Deleted {name}", "done")))

        code = self.code
        self.run(lambda: fixes.delete(code, chosen, log),
                 lambda done: self.removed(done, f"{len(done)} file(s) deleted."))

    def show_full(self, _event=None):
        self.update_buttons()
        selection = self.files.selection()
        if not selection:
            return
        row = selection[0]
        if row in self.changes:
            change = self.changes[row]
            text = f"Now:  {change.old}\nNew:  {change.new}"
            if change.extras:
                text += "\nAlso moves: " + ", ".join(os.path.basename(old) for old, _ in change.extras)
            if change.problem or change.note:
                text += "\n" + (f"Blocked: {change.problem}" if change.problem else f"Check: {change.note}")
        else:
            text = f"{self.files.item(row, 'tags')[0]}\n{self.files.set(row, 'result')}"
        self.set_full(text)

    def selected_changes(self):
        """Ticked rows among those listed: nothing hidden by the filter is applied."""
        return [c for c in self.changes.values() if c.old in self.ticked and not c.problem]

    def set_tick(self, row, on):
        change = self.changes[row]
        self.ticked.add(change.old) if on else self.ticked.discard(change.old)
        self.files.set(row, "mark", ON if on else OFF)

    def toggle_all(self):
        """Tick or untick the listed rows. Rows with a "check first" note are never ticked here."""
        usable = [r for r, c in self.changes.items() if not c.problem]
        safe = [r for r in usable if not self.changes[r].note]
        on = not all(self.changes[r].old in self.ticked for r in safe)
        for row in safe if on else usable:
            self.set_tick(row, on)
        self.update_buttons()

    def open_folder(self, event):
        row = self.files.identify_row(event.y)
        if not row or self.files.identify_column(event.x) == "#1":
            return
        player.open_folder(self.row_path(row), self.root)

    def row_path(self, row):
        return self.changes[row].old if row in self.changes else self.files.item(row, "tags")[0]

    def play_chosen(self):
        player.play([self.row_path(row) for row in self.files.selection()], self.root)

    def update_buttons(self):
        count = len(self.selected_changes())
        journal = fixes.last_journal()

        def enable(button, on):
            button.configure(state="normal" if on and not self.busy else "disabled")

        word = "move" if self.code in MOVES else "rename"
        self.apply_button.configure(text=f"Apply {count} {word}{'' if count == 1 else 's'}")
        removable = self.chosen_paths() if self.code in fixes.REMOVABLE else []
        paths, hidden = self.review_selection()
        self.fine_button.configure(text="Show again" if hidden else "Looks fine")
        enable(self.fine_button, paths)
        enable(self.aside_button, removable)
        enable(self.delete_button, removable)
        enable(self.play_button, player.playable([self.row_path(row) for row in self.files.selection()]))
        enable(self.apply_button, count)
        enable(self.all_button, self.changes)
        enable(self.undo_button, journal)
        enable(self.tell_button, self.renamed and settings.load()["api_key"])
        enable(self.scan_button, True)
        enable(self.import_button, True)
        enable(self.movie_button, True)
        enable(self.labels_button, settings.load()["folders"])
        enable(self.times_button, settings.load()["api_key"])
        enable(self.settings_button, True)

    # ---- apply and undo
    def log_change(self, change, error):
        old, new = os.path.basename(change.old), os.path.basename(change.new)
        if os.path.dirname(change.old) != os.path.dirname(change.new):
            new = os.path.join(os.path.basename(os.path.dirname(change.new)), new)
        self.events.put(("log", None, (f"Could not move {old}: {error}", "error") if error
                         else (f"{old}  ->  {new}", "done")))

    def start_apply(self):
        changes = self.selected_changes()
        if not changes or not dialogs.askyesno(
                "Apply", f"Apply {len(changes)} change(s) as previewed?\n\n"
                "You can reverse this with Undo last apply. Before large changes, "
                "also make a backup in Jellyfin (Dashboard > Backups).", parent=self.root):
            return
        self.run(lambda: fixes.apply(changes, self.log_change), self.applied)

    def applied(self, result):
        journal, done = result
        review.moved(done)
        if self.code != "stray":            # Jellyfin does not list stray files
            self.renamed += done
        fixed = {old for old, _ in done}
        self.issues[self.code] = [(p, d) for p, d in self.issues[self.code] if p not in fixed]
        self.say(f"{len(done)} file(s) changed.", "done" if done else "warn")
        self.fill_checks()

    def start_undo(self):
        last = fixes.last_journal()
        if not last:
            return
        journal, renames, created = last
        brought = fixes.imports(journal)
        if brought:
            if dialogs.askyesno("Undo", f"Undo the import of {len(brought)} file(s)?", parent=self.root):
                self.run(lambda: fixes.undo(journal, self.log_change), self.undone)
            return
        if created and not renames:
            if dialogs.askyesno("Undo", f"Remove the {len(created)} course file(s) written last?",
                                   parent=self.root):
                self.run(lambda: fixes.undo(journal, self.log_change), self.undone)
            return
        renames = [r for r in renames if scan.is_video(r[1]) or os.path.isdir(r[1])]
        sample = "\n".join(os.path.basename(new) for _, new in renames[:8])
        if len(renames) > 8:
            sample += f"\n... and {len(renames) - 8} more"
        if dialogs.askyesno("Undo", f"Put these {len(renames)} item(s) back where and how they were?\n\n{sample}",
                               parent=self.root):
            self.run(lambda: fixes.undo(journal, self.log_change), self.undone)

    def undone(self, done):
        done = [r for r in done if scan.is_video(r[1] or r[0]) or (r[1] and os.path.isdir(r[1]))]
        review.moved(done)
        self.renamed += done
        self.say(f"{len(done)} rename(s) undone.", "done" if done else "warn")
        last = scan.latest_scan()
        if last:
            self.show_scan(last, fresh=False)

    def tell_jellyfin(self, then=None):
        cfg, renames = settings.load(), list(self.renamed)

        def finished(_):
            del self.renamed[:len(renames)]
            self.say("Jellyfin was told about the changed files. It may take a few minutes.", "done")
            if then:
                then()

        self.run(lambda: Jellyfin(cfg).media_updated(renames), finished)


def main():
    enable_high_dpi()
    root = tk.Tk(className="VideoOrganize")
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
