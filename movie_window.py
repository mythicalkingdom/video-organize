"""The "Import movies" window."""

import os
import tkinter as tk
from tkinter import filedialog, ttk

import dialogs
import player
import importer
import movie_import
import settings
from jellyfin import Jellyfin
from tk_style import AMBER, MUTED, TEXT, flat_button, section


class Entry:
    def __init__(self, source):
        self.source = source
        self.title, self.year, self.label = movie_import.guess(source)
        self.minutes, self.film, self.note = None, None, ""


class MovieWindow(tk.Toplevel):
    def __init__(self, app, scrolled_tree):
        super().__init__(app.root, bg="white")
        self.app, self.scrolled_tree, ui = app, scrolled_tree, app.ui
        self.title("Import movies")
        self.transient(app.root)
        self.geometry("1150x700")
        cfg = settings.load()
        self.jf = Jellyfin(cfg) if cfg["server"] and cfg["api_key"] else None
        self.libraries = movie_import.libraries(cfg, self.jf)
        self.entries, self.planned, self.have = [], [], {}

        main = tk.Frame(self, bg="white")
        main.pack(fill=tk.BOTH, expand=True, padx=15, pady=12)
        row = tk.Frame(main, bg="white")
        row.pack(fill=tk.X, pady=(0, 6))
        for n, (text, command) in enumerate((("Add files...", self.add_files), ("Add folder...", self.add_folder),
                                             ("Remove", self.remove), ("Choose film...", self.choose),
                                             ("Version label...", self.set_label))):
            flat_button(row, text, command, ui, primary=False).pack(side=tk.LEFT, padx=(0, 8))
        row = tk.Frame(main, bg="white")
        row.pack(fill=tk.X, pady=(0, 6))
        tk.Label(row, text="Into library", bg="white", fg=TEXT, font=(ui, 11)).pack(side=tk.LEFT)
        self.library = ttk.Combobox(row, values=list(self.libraries), state="readonly", width=60, height=20)
        self.library.pack(side=tk.LEFT, padx=8)
        self.library.bind("<<ComboboxSelected>>", lambda e: self.refresh())

        buttons = tk.Frame(main, bg="white")
        buttons.pack(side=tk.BOTTOM, fill=tk.X, pady=(10, 0))
        self.go_button = flat_button(buttons, "Copy", self.go, ui)
        self.go_button.pack(side=tk.LEFT)
        self.move = tk.BooleanVar(value=False)
        ttk.Checkbutton(buttons, text="Move (delete the originals once copied)", variable=self.move,
                        command=self.refresh).pack(side=tk.LEFT, padx=12)
        flat_button(buttons, "Close", self.close, ui, primary=False).pack(side=tk.RIGHT)
        self.text = tk.Label(main, bg="white", fg=MUTED, font=(ui, 10), anchor="w", justify="left",
                             wraplength=1100, height=4)
        self.text.pack(side=tk.BOTTOM, fill=tk.X, pady=(6, 0))
        outer, box = section(main, "Movies", ui, expand=True)
        outer.pack(fill=tk.BOTH, expand=True)
        self.tree = scrolled_tree(box, [("source", "File now", 250, True), ("film", "Film", 270, True),
                                        ("target", "Folder and name", 380, True),
                                        ("problem", "Problem or note", 210, True)], ui)
        self.tree.tag_configure("blocked", foreground=AMBER)
        self.tree.bind("<<TreeviewSelect>>", self.show_full)
        player.add_menu(self.tree, lambda row: self.entries[int(row)].source)
        self.tree.bind("<Double-1>", lambda e: self.choose())
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.refresh()

    def rows(self):
        return [int(row) for row in self.tree.selection()]

    def background(self, work, finish):
        """Run in the app's worker thread, showing progress here."""
        def done(result):
            if self.winfo_exists():
                finish(result)

        self.app.run(work, done)
        self.watch()

    def watch(self):
        if not self.winfo_exists():
            return
        if self.app.busy:
            self.text.configure(text=self.app.status["text"])
            self.go_button.configure(state="disabled")
            self.after(300, self.watch)
        elif self.text["text"] == self.app.status["text"]:
            self.refresh()

    # ---- adding and identifying
    def add(self, paths):
        known = {e.source for e in self.entries}
        new = [Entry(os.path.normpath(p)) for p in paths if os.path.normpath(p) not in known]
        if not new or self.app.busy:
            return
        cfg = settings.load()
        cfg["import_folder"] = os.path.dirname(paths[0])
        settings.save(cfg)
        self.entries += new
        self.refresh()
        jf, libraries = self.jf, list(self.libraries.values())

        def work():
            for number, entry in enumerate(new):
                self.app.events.put(("progress", None,
                                     f"Identifying {number + 1} of {len(new)}: {os.path.basename(entry.source)}"))
                entry.minutes = movie_import.file_minutes(entry.source)
                if jf:
                    try:
                        films = movie_import.search(jf, entry.title)
                    except OSError:
                        continue
                    entry.film, entry.note = movie_import.pick(entry.title, entry.year, entry.minutes, films)
            return movie_import.holdings(libraries)

        def finish(have):
            self.have = have
            self.app.status.configure(text="Identification finished.")
            self.refresh()

        self.background(work, finish)

    def add_files(self):
        self.add(list(filedialog.askopenfilenames(parent=self, initialdir=settings.load().get("import_folder"))))

    def add_folder(self):
        folder = filedialog.askdirectory(parent=self, mustexist=True,
                                         initialdir=settings.load().get("import_folder"))
        if folder:
            self.add(importer.videos_in(folder))

    def remove(self):
        if not self.app.busy:
            for index in sorted(self.rows(), reverse=True):
                del self.entries[index]
            self.refresh()

    def set_label(self):
        rows = self.rows()
        if not rows:
            return
        label = dialogs.askstring("Version label", "Label that tells versions apart, e.g. dvd or 1080p:",
                                       initialvalue=self.entries[rows[0]].label, parent=self)
        if label is not None:
            for i in rows:
                self.entries[i].label = label
            self.refresh()

    def choose(self):
        if self.rows() and not self.app.busy:
            ChooseFilm(self, self.entries[self.rows()[0]])

    # ---- preview and import
    def refresh(self):
        keep = self.tree.selection()
        self.tree.delete(*self.tree.get_children())
        library = self.libraries.get(self.library.get())
        self.planned = movie_import.plan([(e.source, e.film, e.label) for e in self.entries],
                                         library or "", self.have)
        for i, (entry, (item, note)) in enumerate(zip(self.entries, self.planned)):
            target = os.path.join(*item.target.split(os.sep)[-2:]) if item.target else ""
            said = item.problem or note or entry.note
            if not library:
                said = item.problem or "choose a library"
            self.tree.insert("", "end", iid=str(i), tags=("blocked",) if item.problem or not library else (),
                             values=(os.path.basename(item.source), str(entry.film or ""), target, said))
        self.tree.selection_set([row for row in keep if self.tree.exists(row)])
        self.recheck(any(item.problem.startswith(importer.BUSY) for item, _ in self.planned))
        ready = self.ready()
        self.text.configure(text="Add movie files. Each gets a folder of its own, named from the film."
                            if not self.entries else
                            f"{len(ready)} of {len(self.entries)} ready. Check the Film column; "
                            "double-click a row to choose another.")
        word = "Move" if self.move.get() else "Copy"
        self.go_button.configure(text=f"{word} {len(ready)} movie{'' if len(ready) == 1 else 's'}",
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

    def ready(self):
        if self.library.get() not in self.libraries:
            return []
        return [item for item, _ in self.planned if not item.problem]

    def show_full(self, _event=None):
        rows = self.rows()
        if rows:
            entry, (item, note) = self.entries[rows[0]], self.planned[rows[0]]
            length = f"{round(entry.minutes)} min" if entry.minutes else "length unknown"
            self.text.configure(text=f"Now:  {item.source}  ({length})\nWill be:  {item.target or '-'}\n"
                                     f"{item.problem or note or entry.note}")

    def go(self):
        ready, move = self.ready(), self.move.get()
        if not ready or not dialogs.askyesno(
                "Import", f"{'Move' if move else 'Copy'} {len(ready)} movie(s) into\n{self.library.get()}?",
                parent=self):
            return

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
            self.app.say(f"{len(done)} movie(s) imported. Press Tell Jellyfin to have them picked up.", "done")
            finished = {source for source, _ in done}
            self.entries = [e for e in self.entries if e.source not in finished]
            self.app.status.configure(text="Import finished.")
            self.refresh()
            self.text.configure(text=f"{len(done)} movie(s) imported.")

        self.background(lambda: importer.run(ready, move, log, progress), finish)

    def close(self):
        if self.app.busy:
            dialogs.showinfo("Still working", "Please wait for the current job to finish.", parent=self)
        else:
            self.destroy()


class ChooseFilm(tk.Toplevel):
    """Search by title and pick the film, or name it by hand."""

    def __init__(self, window, entry):
        super().__init__(window, bg="white")
        self.window, self.entry, self.films = window, entry, []
        ui = window.app.ui
        self.title("Choose film")
        self.transient(window)
        self.geometry("720x500")
        main = tk.Frame(self, bg="white")
        main.pack(fill=tk.BOTH, expand=True, padx=15, pady=12)
        length = f", {round(entry.minutes)} min" if entry.minutes else ""
        tk.Label(main, text=f"{os.path.basename(entry.source)}{length}", bg="white", fg=MUTED,
                 font=(ui, 10), anchor="w").pack(fill=tk.X, pady=(0, 6))
        row = tk.Frame(main, bg="white")
        row.pack(fill=tk.X, pady=(0, 6))
        self.name = tk.StringVar(value=entry.title)
        self.year = tk.StringVar(value=str(entry.year or ""))
        for text, var, width in (("Title", self.name, 40), ("Year", self.year, 6)):
            tk.Label(row, text=text, bg="white", fg=TEXT, font=(ui, 11)).pack(side=tk.LEFT)
            field = ttk.Entry(row, textvariable=var, width=width)
            field.pack(side=tk.LEFT, padx=(6, 12))
            field.bind("<Return>", lambda e: self.search())
        flat_button(row, "Search", self.search, ui, primary=False).pack(side=tk.LEFT)
        buttons = tk.Frame(main, bg="white")
        buttons.pack(side=tk.BOTTOM, fill=tk.X, pady=(10, 0))
        flat_button(buttons, "Use selected", self.use, ui).pack(side=tk.LEFT)
        flat_button(buttons, "Use typed name, no online ID", self.typed, ui, primary=False).pack(side=tk.LEFT,
                                                                                               padx=8)
        flat_button(buttons, "Cancel", self.destroy, ui, primary=False).pack(side=tk.RIGHT)
        self.text = tk.Label(main, bg="white", fg=MUTED, font=(ui, 10), anchor="w")
        self.text.pack(side=tk.BOTTOM, fill=tk.X)
        outer, box = section(main, "Films", ui, expand=True)
        outer.pack(fill=tk.BOTH, expand=True)
        self.tree = window.scrolled_tree(box, [("title", "Title", 420, True), ("year", "Year", 70, False),
                                               ("minutes", "Minutes", 90, False)], ui)
        self.tree.bind("<Double-1>", lambda e: self.use())
        self.wait_visibility()
        self.grab_set()
        self.search()

    def search(self):
        title, jf = self.name.get().strip(), self.window.jf
        if not jf:
            self.text.configure(text="Searching needs Jellyfin (see Settings). Type the title and year.")
        elif title and not self.window.app.busy:
            self.text.configure(text="Searching ...")
            self.window.app.run(lambda: movie_import.search(jf, title), self.show)
            self.watch()

    def watch(self):
        if self.winfo_exists() and self.text["text"] == "Searching ...":
            if self.window.app.busy:
                self.after(300, self.watch)
            else:
                self.after(300, lambda: self.winfo_exists() and self.text["text"] == "Searching ..."
                           and self.text.configure(text="Search failed. See the log in the main window."))

    def show(self, films):
        if not self.winfo_exists():
            return
        year = self.year.get()
        self.films = sorted(films, key=lambda f: (str(f.year) != year, -(f.year or 0)) if year else 0)
        self.tree.delete(*self.tree.get_children())
        for i, film in enumerate(self.films):
            self.tree.insert("", "end", iid=str(i), values=(
                film.title, film.year or "", round(film.minutes) if film.minutes else ""))
        self.text.configure(text=f"{len(films)} film(s) found.")

    def use(self):
        if self.tree.selection():
            self.finish(self.films[int(self.tree.selection()[0])], "chosen by you")

    def typed(self):
        title, year = self.name.get().strip(), self.year.get().strip()
        if title:
            self.finish(movie_import.Film(title, int(year) if year.isdigit() else None), "no online ID")

    def finish(self, film, note):
        self.entry.film, self.entry.note = film, note
        self.destroy()
        self.window.refresh()
