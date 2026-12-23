"""The "Labels" window: see the [labels] in use and respell one everywhere."""

import os
import tkinter as tk
from tkinter import ttk

import dialogs
import player
import fixes
import review
import scan
import settings
import tags
from ticks import bind_ticks
from tk_style import MUTED, TEXT, flat_button, section

ON, OFF = "\u2611", "\u2610"


class TagWindow(tk.Toplevel):
    def __init__(self, app, scrolled_tree):
        super().__init__(app.root, bg="white")
        self.app, ui = app, app.ui
        self.title("Labels")
        self.transient(app.root)
        self.geometry("1100x650")
        self.found, self.changes, self.label = {}, {}, None

        main = tk.Frame(self, bg="white")
        main.pack(fill=tk.BOTH, expand=True, padx=15, pady=12)
        buttons = tk.Frame(main, bg="white")
        buttons.pack(side=tk.BOTTOM, fill=tk.X, pady=(10, 0))
        self.apply_button = flat_button(buttons, "Apply", self.apply, ui)
        self.apply_button.pack(side=tk.LEFT)
        flat_button(buttons, "Refresh", self.load, ui, primary=False).pack(side=tk.LEFT, padx=8)
        flat_button(buttons, "Close", self.close, ui, primary=False).pack(side=tk.RIGHT)
        self.text = tk.Label(main, bg="white", fg=MUTED, font=(ui, 10), anchor="w", justify="left",
                             wraplength=1060, height=3)
        self.text.pack(side=tk.BOTTOM, fill=tk.X, pady=(6, 0))

        left, box = section(main, "Labels in use", ui, expand=True)
        left.pack(side=tk.LEFT, fill=tk.Y)
        self.labels = scrolled_tree(box, [("label", "Label", 170, True), ("count", "Files", 70, False)], ui,
                                    selectmode="browse")
        self.labels.bind("<<TreeviewSelect>>", self.pick)

        right = tk.Frame(main, bg="white")
        right.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(12, 0))
        row = tk.Frame(right, bg="white")
        row.pack(fill=tk.X, pady=(0, 6))
        tk.Label(row, text="Change to  [", bg="white", fg=TEXT, font=(ui, 11)).pack(side=tk.LEFT)
        self.new = tk.StringVar()
        ttk.Entry(row, textvariable=self.new, width=24, font=(ui, 11)).pack(side=tk.LEFT, padx=2)
        tk.Label(row, text="]", bg="white", fg=TEXT, font=(ui, 11)).pack(side=tk.LEFT)
        self.new.trace_add("write", lambda *_: self.preview())
        outer, box = section(right, "Files with that label", ui, expand=True)
        outer.pack(fill=tk.BOTH, expand=True)
        self.files = scrolled_tree(box, [("mark", "", 34, False), ("folder", "Folder", 160, True),
                                         ("name", "File now", 260, True), ("new", "New name", 260, True),
                                         ("problem", "Problem", 120, True)], ui)
        self.files.tag_configure("blocked", foreground="#9a6700")
        bind_ticks(self.files, lambda r: r in self.changes and not self.changes[r].problem,
                   lambda r: self.files.set(r, "mark") == ON,
                   lambda r, on: self.files.set(r, "mark", ON if on else OFF), self.buttons)
        self.files.bind("<<TreeviewSelect>>", self.show_full)
        self.paths = {}             # row in the file list -> its file
        player.add_menu(self.files, self.paths.get)
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.buttons()
        self.load()

    def chosen(self):
        return [c for r, c in self.changes.items() if self.files.set(r, "mark") == ON]

    def buttons(self):
        count = len(self.chosen())
        self.apply_button.configure(text=f"Apply {count} rename{'' if count == 1 else 's'}",
                                    state="normal" if count and not self.app.busy else "disabled")

    def run(self, work, finish):
        def done(result):
            if self.winfo_exists():
                finish(result)

        self.app.run(work, done)
        self.buttons()

    def load(self):
        if self.app.busy:
            return
        roots = [root for root, _ in settings.folders(settings.load())]
        self.text.configure(text="Reading the video folders ...")

        def finish(found):
            self.found = found
            self.fill_labels()

        self.run(lambda: tags.find(roots), finish)
        self.watch()

    def watch(self):
        if not self.winfo_exists():
            return
        if self.app.busy:
            self.after(300, self.watch)
        else:
            if self.text["text"] == "Reading the video folders ...":
                self.text.configure(text="Could not read the folders. See the log in the main window.")
            self.buttons()

    def fill_labels(self, keep=None):
        self.labels.delete(*self.labels.get_children())
        self.rows = {}
        for label in sorted(self.found, key=lambda t: (-len(self.found[t]), t.lower(), t)):
            row = self.labels.insert("", "end", values=("", len(self.found[label])))
            self.labels.set(row, "label", f"[{label}]")
            self.rows[row] = label
        self.label = None
        self.preview()
        self.text.configure(text=f"{len(self.found)} labels. Pick one, then type its new spelling."
                            if self.found else "No [labels] in any video file name.")
        for row, label in self.rows.items():
            if label == keep:
                self.labels.selection_set(row)
                self.labels.see(row)

    def pick(self, _event=None):
        selection = self.labels.selection()
        if selection and self.rows[selection[0]] != self.label:
            self.label = self.rows[selection[0]]
            self.new.set(self.label)            # which fills the list

    def preview(self):
        self.files.delete(*self.files.get_children())
        self.changes = {}
        self.paths.clear()
        if self.label in self.found:
            folders = settings.folders(settings.load())
            wanted = tags.clean(self.new.get())
            planned = {c.old: c for c in tags.plan(self.found[self.label], self.label, wanted)} if wanted else {}
            for path in self.found[self.label]:
                change = planned.get(path)
                folder, name = os.path.split(scan.display_path(path, folders))
                if change:
                    row = self.files.insert("", "end", values=(
                        "" if change.problem else ON, folder, name, os.path.basename(change.new), change.problem),
                        tags=("blocked",) if change.problem else ())
                    self.changes[row] = change
                else:
                    row = self.files.insert("", "end", values=("", folder, name, "", ""))
                self.paths[row] = path
        self.buttons()

    def show_full(self, _event=None):
        rows = self.files.selection()
        if rows and rows[0] in self.changes:
            c = self.changes[rows[0]]
            self.text.configure(text=f"Now:  {c.old}\nNew:  {c.new}\n{c.problem}")

    def apply(self):
        changes, new = self.chosen(), tags.clean(self.new.get())
        if not changes or not dialogs.askyesno(
                "Apply", f"Change [{self.label}] to [{new}] in {len(changes)} file name(s)?\n\n"
                "Undo last apply in the main window reverses it.", parent=self):
            return

        def finish(result):
            done = dict(result[1])
            review.moved(result[1])
            self.app.renamed += result[1]
            self.app.say(f"{len(done)} label(s) changed to [{new}].", "done" if done else "warn")
            # Update the lists without reading the whole share again.
            left = [p for p in self.found.pop(self.label) if p not in done]
            if left:
                self.found[self.label] = left
            if done:
                self.found[new] = self.found.get(new, []) + list(done.values())
            self.fill_labels(keep=new if done else self.label)

        self.run(lambda: fixes.apply(changes, self.app.log_change), finish)

    def close(self):
        if self.app.busy:
            dialogs.showinfo("Still working", "Please wait for the current job to finish.", parent=self)
        else:
            self.destroy()
