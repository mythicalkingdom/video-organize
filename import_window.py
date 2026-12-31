"""The "Import" window: name new files and file them into a show or course."""

import os
import queue
import re
import threading
import tkinter as tk
from tkinter import filedialog, ttk

import dialogs
import player
import fixes
import importer
import scan
import settings
import titles
from tk_style import AMBER, MUTED, TEXT, flat_button, section

NEW = "New show or course..."


class ImportWindow(tk.Toplevel):
    def __init__(self, app, scrolled_tree):
        super().__init__(app.root, bg="white")
        self.app, ui = app, app.ui
        self.title("Import")
        self.transient(app.root)
        self.geometry("1100x700")
        self.sources, self.numbers, self.counts, self.items = [], {}, {}, []
        self.cfg = settings.load()
        self.shows = importer.shows(self.cfg)
        self.guess = ""             # show name found in the file names
        self.titles = {}            # show key -> {"choices": [(id, name)], "episodes": {id: {...}}}
        self.replies = queue.Queue()
        self.waiting = 0

        main = tk.Frame(self, bg="white")
        main.pack(fill=tk.BOTH, expand=True, padx=15, pady=12)

        def label(parent, text):
            tk.Label(parent, text=text, bg="white", fg=TEXT, font=(ui, 11)).pack(side=tk.LEFT)

        row = tk.Frame(main, bg="white")
        row.pack(fill=tk.X, pady=(0, 6))
        flat_button(row, "Add files...", self.add_files, ui, primary=False).pack(side=tk.LEFT)
        flat_button(row, "Add folder...", self.add_folder, ui, primary=False).pack(side=tk.LEFT, padx=8)
        flat_button(row, "Remove", self.remove, ui, primary=False).pack(side=tk.LEFT)
        flat_button(row, "Move up", lambda: self.shift(-1), ui, primary=False).pack(side=tk.LEFT, padx=8)
        flat_button(row, "Move down", lambda: self.shift(1), ui, primary=False).pack(side=tk.LEFT)
        flat_button(row, "Set episode number...", self.set_number, ui, primary=False).pack(side=tk.LEFT, padx=8)
        flat_button(row, "Episodes in file...", self.set_count, ui, primary=False).pack(side=tk.LEFT)

        titles_row = tk.Frame(main, bg="white")
        row = tk.Frame(main, bg="white")
        row.pack(fill=tk.X, pady=(0, 6))
        titles_row.pack(fill=tk.X, pady=(0, 6))
        self.standard = tk.BooleanVar(value=bool(self.cfg.get("standard_titles", True)))
        ttk.Checkbutton(titles_row, text="Use standard episode titles from TVmaze.com",
                        variable=self.standard, command=self.standard_changed).pack(side=tk.LEFT)
        self.match = ttk.Combobox(titles_row, state="readonly", width=40)
        self.match.pack(side=tk.LEFT, padx=10)
        self.match.bind("<<ComboboxSelected>>", lambda e: self.fetch_episodes())
        self.title_note = tk.Label(titles_row, bg="white", fg=MUTED, font=(ui, 10))
        self.title_note.pack(side=tk.LEFT)
        label(row, "Into")
        self.show = ttk.Combobox(row, values=[NEW, *self.shows], state="readonly", width=48, height=20)
        self.show.pack(side=tk.LEFT, padx=(8, 14))
        self.show.bind("<<ComboboxSelected>>", self.pick_show)
        label(row, "Season")
        self.season = tk.StringVar(value="1")
        ttk.Entry(row, textvariable=self.season, width=4).pack(side=tk.LEFT, padx=(8, 14))
        label(row, "Start at")
        self.start = tk.StringVar(value="1")
        ttk.Entry(row, textvariable=self.start, width=4).pack(side=tk.LEFT, padx=(8, 14))
        label(row, "Version label")
        self.label = tk.StringVar()
        ttk.Entry(row, textvariable=self.label, width=10).pack(side=tk.LEFT, padx=8)

        buttons = tk.Frame(main, bg="white")
        buttons.pack(side=tk.BOTTOM, fill=tk.X, pady=(10, 0))
        self.go_button = flat_button(buttons, "Import", self.go, ui)
        self.go_button.pack(side=tk.LEFT)
        self.move = tk.BooleanVar(value=False)
        ttk.Checkbutton(buttons, text="Move (delete the originals once copied)", variable=self.move,
                        command=self.refresh).pack(side=tk.LEFT, padx=12)
        flat_button(buttons, "Close", self.close, ui, primary=False).pack(side=tk.RIGHT)
        self.note = tk.Label(main, bg="white", fg=MUTED, font=(ui, 10), anchor="w", justify="left",
                             wraplength=1060, height=3)
        self.note.pack(side=tk.BOTTOM, fill=tk.X, pady=(6, 0))

        outer, box = section(main, "Files, in episode order", ui, expand=True)
        outer.pack(fill=tk.BOTH, expand=True)
        self.tree = scrolled_tree(box, [("source", "File now", 330, True), ("episode", "Episode", 110, False),
                                        ("target", "Will be", 450, True), ("problem", "Problem / check", 200, True)], ui)
        self.tree.tag_configure("blocked", foreground=AMBER)
        self.tree.bind("<<TreeviewSelect>>", self.show_full)
        player.add_menu(self.tree, lambda row: self.sources[int(row)])
        for var in (self.season, self.start, self.label):
            var.trace_add("write", lambda *_: self.refresh())
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.refresh()

    # ---- choosing files and the destination
    def add(self, paths):
        self.sources += [os.path.normpath(p) for p in paths if os.path.normpath(p) not in self.sources]
        if paths:
            cfg = settings.load()
            cfg["import_folder"] = os.path.dirname(paths[0])
            settings.save(cfg)
        self.suggest()
        self.refresh()

    def suggest(self):
        """Pick the show the file names point to, unless one is chosen already."""
        if self.show.get():
            return
        self.guess = titles.guess_show(self.sources)
        found = titles.match_show(self.guess, self.shows)
        if found:
            self.show.set(found)
            self.pick_show()

    # ---- standard titles
    def standard_changed(self):
        settings.save({**settings.load(), "standard_titles": self.standard.get()})
        self.refresh()

    def fetch(self, show, work):
        """Run a lookup in the background; its answer is taken up by collect()."""
        def target():
            try:
                self.replies.put((show, work(), ""))
            except (OSError, ValueError, KeyError) as error:
                self.replies.put((show, None, str(error)))

        self.title_note.configure(text="Looking up titles ...")
        threading.Thread(target=target, daemon=True).start()
        self.waiting += 1
        if self.waiting == 1:
            self.after(100, self.collect)

    def collect(self):
        if not self.winfo_exists():
            return
        changed = False
        while not self.replies.empty():
            show, result, error = self.replies.get()
            self.waiting -= 1
            found = self.titles[show]
            if error:
                found["error"] = f"Could not get titles: {error}"
            elif result[0] == "choices":
                found["choices"] = result[1]
                if result[1]:
                    found["picked"] = result[1][0][0]
                    self.fetch(show, lambda i=result[1][0][0]: ("episodes", i, titles.episodes(i)))
                else:
                    found["error"] = "TVmaze has no show of this name"
            else:
                found["episodes"][result[1]] = result[2]
            changed = True
        if changed:
            self.refresh()
        if self.waiting:
            self.after(100, self.collect)

    def fetch_episodes(self):
        show = self.show.get()
        found = self.titles.get(show)
        if not found or self.match.current() < 0:
            return
        found["picked"] = number = found["choices"][self.match.current()][0]
        if number in found["episodes"]:
            self.refresh()
        else:
            self.fetch(show, lambda: ("episodes", number, titles.episodes(number)))

    def standard_titles(self, show, kind):
        """{(season, episode): title} for the chosen show, or None while not to be had."""
        found = self.titles.get(show)
        wanted = self.standard.get() and kind == "tv" and self.sources
        if wanted and found is None:
            found = self.titles[show] = {"choices": [], "picked": None, "episodes": {}, "error": ""}
            name = show.split("/", 1)[-1]
            year = re.search(r"\((19|20)\d\d\)", " ".join([name, *map(os.path.basename, self.sources)]))
            self.fetch(show, lambda: ("choices", titles.search(name, year and year[0][1:-1])))
        choices = found["choices"] if wanted and found else []
        self.match.configure(values=[name for _, name in choices])
        ids = [number for number, _ in choices]
        if found and found["picked"] in ids:
            self.match.current(ids.index(found["picked"]))
        else:
            self.match.set("")
        episodes = found["episodes"].get(found["picked"]) if wanted and found else None
        if not wanted:
            self.title_note.configure(text="")
        elif found["error"]:
            self.title_note.configure(text=found["error"])
        elif episodes is not None:
            self.title_note.configure(text="Check this is the right show.")
        return episodes

    def add_files(self):
        self.add(list(filedialog.askopenfilenames(parent=self, initialdir=settings.load().get("import_folder"))))

    def add_folder(self):
        folder = filedialog.askdirectory(parent=self, mustexist=True,
                                         initialdir=settings.load().get("import_folder"))
        if folder:
            self.add(importer.videos_in(folder))

    def selected(self):
        return [int(row) for row in self.tree.selection()]

    def remove(self):
        for index in sorted(self.selected(), reverse=True):
            source = self.sources.pop(index)
            self.numbers.pop(source, None)
            self.counts.pop(source, None)
        self.refresh()

    def shift(self, step):
        rows = self.selected()
        order = rows if step < 0 else rows[::-1]
        moved = []
        for i in order:
            j = i + step
            if 0 <= j < len(self.sources) and j not in moved:
                self.sources[i], self.sources[j] = self.sources[j], self.sources[i]
                i = j
            moved.append(i)
        self.refresh()
        self.tree.selection_set([str(i) for i in moved])

    def set_number(self):
        rows = self.selected()
        if not rows:
            return
        first = dialogs.askinteger("Episode number", "Episode number (further selected files follow on):",
                                        parent=self, minvalue=0)
        if first is not None:
            for i in rows:
                self.numbers[self.sources[i]] = first
                first += self.items[i].last - self.items[i].episode + 1 if self.items else 1
            self.refresh()

    def set_count(self):
        rows = self.selected()
        if not rows:
            return
        count = dialogs.askinteger("Episodes in file", "How many episodes does each selected file hold?",
                                        parent=self, minvalue=1, maxvalue=10, initialvalue=2)
        if count:
            for i in rows:
                self.counts[self.sources[i]] = count
            self.refresh()

    def pick_show(self, _event=None):
        if self.show.get() == NEW:
            self.new_show()
        if self.show.get() in self.shows:
            folder, _ = self.shows[self.show.get()]
            episodes = importer.existing(folder)[0]
            season = max((s for s, _ in episodes), default=1)
            named = {importer.name_parts(source, "tv")[0] for source in self.sources} - {None}
            if self.shows[self.show.get()][1] == "tv" and len(named) == 1:
                season = named.pop()        # the files say which season they are
            self.season.set(str(season))
            self.start.set(str(importer.next_number(folder, season)))
        self.refresh()

    def new_show(self):
        roots = {f"{os.path.basename(r)}  ({kind})": (r, kind) for r, kind in settings.folders(self.cfg)
                 if kind in ("tv", "courses")}
        dialog = tk.Toplevel(self, bg="white")
        dialog.title("New show or course")
        dialog.transient(self)
        ui = self.app.ui
        frame = tk.Frame(dialog, bg="white")
        frame.pack(padx=15, pady=12)
        for line, text in enumerate(("In", "Folder name")):
            tk.Label(frame, text=text, bg="white", fg=TEXT, font=(ui, 11)).grid(row=line, column=0, sticky="w")
        where = ttk.Combobox(frame, values=list(roots), state="readonly", width=40)
        where.grid(row=0, column=1, padx=8, pady=3)
        if roots:
            where.current(0)
        name = tk.StringVar(value=scan.drop_article(fixes.safe_name(self.guess)))
        entry = ttk.Entry(frame, textvariable=name, width=43)
        entry.grid(row=1, column=1, padx=8, pady=3)
        tk.Label(frame, bg="white", fg=MUTED, font=(ui, 10), justify="left",
                 text="For a course, end with its number, e.g. History of Art (TGC7100),\n"
                      "so its details can be fetched afterwards.").grid(row=2, column=1, sticky="w", padx=8)

        def done():
            title = scan.drop_article(fixes.safe_name(name.get()))
            if title and where.get():
                root, kind = roots[where.get()]
                shown = f"{os.path.basename(root)}/{title}"
                self.shows.setdefault(shown, (os.path.join(root, title), kind))
                self.show.configure(values=[NEW, *self.shows])
                self.show.set(shown)
                dialog.destroy()

        flat_button(frame, "OK", done, ui).grid(row=3, column=1, sticky="e", pady=(10, 0), padx=8)
        entry.focus_set()
        entry.bind("<Return>", lambda e: done())
        dialog.wait_visibility()
        dialog.grab_set()
        self.show.set("")
        self.wait_window(dialog)

    # ---- preview and import
    def refresh(self):
        keep = self.tree.selection()
        self.tree.delete(*self.tree.get_children())
        self.items, message = [], ""
        chosen = self.shows.get(self.show.get())
        try:
            season, start = int(self.season.get()), int(self.start.get())
        except ValueError:
            chosen, message = None, "Season and Start at must be numbers."
        if chosen:
            folder, kind = chosen
            self.items = importer.plan(self.sources, folder, kind, season, start, self.label.get(),
                                       self.numbers, self.counts,
                                       self.standard_titles(self.show.get(), kind))
            for i, item in enumerate(self.items):
                self.tree.insert("", "end", iid=str(i), values=(
                    os.path.basename(item.source), item.number,
                    os.path.relpath(item.target, os.path.dirname(folder)), item.problem or item.note),
                    tags=("blocked",) if item.problem or item.note else ())
        else:
            for i, source in enumerate(self.sources):
                self.tree.insert("", "end", iid=str(i), values=(os.path.basename(source), "", "", ""))
        self.tree.selection_set([row for row in keep if self.tree.exists(row)])
        self.recheck(any(i.problem.startswith(importer.BUSY) for i in self.items))
        ready = [i for i in self.items if not i.problem]
        size = sum(os.path.getsize(i.source) for i in ready)
        if self.sources and not chosen and not message and self.guess:
            message = (f"No show folder matches '{self.guess}'. Choose one under Into, or "
                       "New show or course... (the name is filled in).")
        self.note.configure(text=message or ("Add files, then choose where they belong." if not self.items else
                            f"{len(ready)} of {len(self.items)} files ready, {size / 1e9:.1f} GB. "
                            "Check the order: numbers not found in a file name follow the list order."))
        word = "Move" if self.move.get() else "Copy"
        self.go_button.configure(text=f"{word} {len(ready)} file{'' if len(ready) == 1 else 's'}",
                                 state="normal" if ready and not self.app.busy else "disabled")

    def recheck(self, waiting):
        """Look again in a while if a file is unfinished."""
        if getattr(self, "timer", None):
            self.after_cancel(self.timer)
        self.timer = self.after(15000, self.look_again) if waiting else None

    def look_again(self):
        self.timer = None
        if self.app.busy:
            self.recheck(True)
        else:
            self.refresh()

    def destroy(self):
        self.recheck(False)
        super().destroy()

    def show_full(self, _event=None):
        rows = self.selected()
        if rows and self.items:
            item = self.items[rows[0]]
            self.note.configure(text=f"Now:  {item.source}\nWill be:  {item.target}\n{item.problem or item.note}")

    def go(self):
        ready, move = [i for i in self.items if not i.problem], self.move.get()
        if not ready or not dialogs.askyesno(
                "Import", f"{'Move' if move else 'Copy'} {len(ready)} file(s) into {self.show.get()}?",
                parent=self):
            return
        kind = self.shows[self.show.get()][1]

        def log(item, error):
            name = os.path.basename(item.source)
            self.app.events.put(("log", None, (f"Could not import {name}: {error}", "error") if error
                                 else (f"{name}  ->  {os.path.basename(item.target)}", "done")))
            for source, target in item.kept:
                self.app.events.put(("log", None, (
                    f"Left behind {source}: {os.path.basename(target)} is already there.", "warn")))

        def progress(text):
            self.app.events.put(("progress", None, text))

        def finish(done):
            self.app.renamed += [(None, target) for _, target in done]
            self.app.say(f"{len(done)} file(s) imported. Press Tell Jellyfin to have them picked up."
                         + (" Then use Course NFO problems > Get course details."
                            if kind == "courses" else ""), "done")
            self.app.status.configure(text="Import finished.")
            if not self.winfo_exists():
                return
            finished = {source for source, _ in done}
            self.sources = [s for s in self.sources if s not in finished]
            self.refresh()
            self.note.configure(text=f"{len(done)} file(s) imported.")

        self.app.run(lambda: importer.run(ready, move, log, progress), finish)
        self.go_button.configure(state="disabled")
        self.watch()

    def watch(self):
        if self.winfo_exists() and self.app.busy:
            self.note.configure(text=self.app.status["text"])
            self.after(300, self.watch)

    def close(self):
        if self.app.busy:
            dialogs.showinfo("Still working", "Please wait for the current job to finish.", parent=self)
        else:
            self.destroy()
