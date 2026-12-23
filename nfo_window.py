"""The "Write NFO files" window: list what has none, then have Jellyfin write them."""

import os
import threading
import tkinter as tk

import dialogs
import player
import nfo
import scan
import settings
from jellyfin import Jellyfin
from ticks import bind_ticks
from tk_style import MUTED, flat_button, section

ON, OFF = "\u2611", "\u2610"


class NfoWindow(tk.Toplevel):
    def __init__(self, app, scrolled_tree):
        super().__init__(app.root, bg="white")
        self.app, ui = app, app.ui
        self.title("Write NFO files")
        self.transient(app.root)
        self.geometry("1100x650")
        self.rows, self.stop = {}, threading.Event()

        main = tk.Frame(self, bg="white")
        main.pack(fill=tk.BOTH, expand=True, padx=15, pady=12)
        buttons = tk.Frame(main, bg="white")
        buttons.pack(side=tk.BOTTOM, fill=tk.X, pady=(10, 0))
        self.write_button = flat_button(buttons, "Write", self.write, ui)
        self.write_button.pack(side=tk.LEFT)
        self.all_button = flat_button(buttons, "Select all / none", self.toggle_all, ui, primary=False)
        self.all_button.pack(side=tk.LEFT, padx=8)
        self.stop_button = flat_button(buttons, "Stop", self.stop.set, ui, primary=False)
        self.stop_button.pack(side=tk.LEFT)
        flat_button(buttons, "Refresh", self.load, ui, primary=False).pack(side=tk.LEFT, padx=8)
        flat_button(buttons, "Close", self.close, ui, primary=False).pack(side=tk.RIGHT)
        self.text = tk.Label(main, bg="white", fg=MUTED, font=(ui, 10), anchor="w", justify="left",
                             wraplength=1060, height=3)
        self.text.pack(side=tk.BOTTOM, fill=tk.X, pady=(6, 0))

        outer, box = section(main, "Items without an NFO file", ui, expand=True)
        outer.pack(fill=tk.BOTH, expand=True)
        self.tree = scrolled_tree(box, [("mark", "", 34, False), ("library", "Library", 130, False),
                                        ("kind", "Type", 90, False), ("name", "Title in Jellyfin", 250, True),
                                        ("file", "File or folder", 330, True), ("problem", "Problem", 180, True)], ui)
        self.tree.tag_configure("blocked", foreground="#9a6700")
        self.empty = tk.Label(box, bg="white", fg=MUTED, font=(ui, 11))
        bind_ticks(self.tree, lambda r: not self.rows[r]["problem"],
                   lambda r: self.tree.set(r, "mark") == ON,
                   lambda r, on: self.tree.set(r, "mark", ON if on else OFF), self.buttons)
        self.tree.bind("<<TreeviewSelect>>", self.show_full)
        player.add_menu(self.tree, lambda row: self.rows[row]["path"])
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.buttons()
        self.load()

    def chosen(self):
        return [r for i, r in self.rows.items() if self.tree.set(i, "mark") == ON]

    def buttons(self):
        count, idle = len(self.chosen()), not self.app.busy
        self.write_button.configure(text=f"Write {count} NFO file{'' if count == 1 else 's'}",
                                    state="normal" if count and idle else "disabled")
        self.all_button.configure(state="normal" if self.rows and idle else "disabled")
        self.stop_button.configure(state="disabled" if idle else "normal")

    def toggle_all(self):
        free = [i for i, r in self.rows.items() if not r["problem"]]
        on = OFF if free and all(self.tree.set(i, "mark") == ON for i in free) else ON
        for i in free:
            self.tree.set(i, "mark", on)
        self.buttons()

    def hint(self, text):
        if text:
            self.empty.configure(text=text)
            self.empty.place(relx=0.5, rely=0.45, anchor="center")
        else:
            self.empty.place_forget()

    def run(self, work, finish):
        """The app's background job, reporting progress in this window too."""
        def done(result):
            if self.winfo_exists():
                finish(result)
        self.app.run(work, done)
        self.buttons()
        self.watch()

    def watch(self):
        if not self.winfo_exists():
            return
        if self.app.busy:
            self.text.configure(text=self.app.status["text"])
            self.after(300, self.watch)
        else:
            if self.text["text"] == self.app.status["text"]:
                self.text.configure(text="Stopped. See the log in the main window.")
            self.buttons()

    def progress(self, text):
        self.app.events.put(("progress", None, text))

    def load(self):
        if self.app.busy:
            return
        cfg = settings.load()
        self.tree.delete(*self.tree.get_children())
        self.rows = {}
        if not (cfg["api_key"] and cfg["server"] and cfg["folders"]):
            self.hint("Set the Jellyfin server, API key and folders in Settings first.")
            return
        self.hint("Looking for items without an NFO file ...")
        self.app.status.configure(text="Reading from Jellyfin ...")
        self.folders = settings.folders(cfg)
        self.run(lambda: nfo.missing(Jellyfin(cfg), self.folders, self.progress), self.fill)

    def fill(self, rows):
        for row in rows:
            item = self.tree.insert("", "end", values=(
                "" if row["problem"] else OFF, row["library"], nfo.NAMES.get(row["kind"], row["kind"]),
                row["name"], scan.display_path(row["path"], self.folders), row["problem"]),
                tags=("blocked",) if row["problem"] else ())
            self.rows[item] = row
        self.hint("" if rows else "Everything Jellyfin lists has an NFO file.")
        self.app.status.configure(text="")
        ready = sum(not r["problem"] for r in rows)
        self.text.configure(text=f"{len(rows)} without an NFO file, {ready} can be written. Tick some, "
                                 "or Select all. Jellyfin writes them; no details are changed."
                            if rows else "")
        self.buttons()

    def show_full(self, _event=None):
        selection = self.tree.selection()
        if selection and not self.app.busy:
            row = self.rows[selection[0]]
            self.text.configure(text=f"{row['path']}\nWill write:  "
                                     f"{os.path.basename(nfo.candidates(row['kind'], row['path'])[0])}\n"
                                     f"{row['problem']}")

    def write(self):
        rows = self.chosen()
        if not rows or not dialogs.askyesno(
                "Write NFO files", f"Have Jellyfin write {len(rows)} NFO file(s)?\n\n"
                "Each item is saved again unchanged. This can take a few seconds per item; "
                "Stop ends it after the current one.", parent=self):
            return
        cfg = settings.load()
        self.stop.clear()
        self.app.status.configure(text="Writing NFO files ...")

        def finish(result):
            written, failed = result
            done = set(written)
            for item, row in list(self.rows.items()):
                if row["id"] in done:
                    self.tree.delete(item)
                    del self.rows[item]
            reasons = {r["id"]: why for r, why in failed}
            for item, row in self.rows.items():
                if row["id"] in reasons:
                    self.tree.set(item, "problem", reasons[row["id"]])
            self.app.say(f"{len(written)} NFO file(s) written.", "done" if written else "warn")
            for row, why in failed:
                self.app.say(f"{row['path']}: {why}", "error")
            left = len(rows) - len(written) - len(failed)
            if left:
                self.app.say(f"{left} not tried" + (" (stopped)." if self.stop.is_set()
                             else f": gave up after {nfo.GIVE_UP} failures in a row."), "warn")
            self.app.status.configure(text="")
            self.text.configure(text=f"{len(written)} written, {len(failed)} failed, {left} not tried.")
            self.hint("" if self.rows else "All done.")
            self.buttons()

        self.run(lambda: nfo.write(Jellyfin(cfg), rows, self.progress, self.stop), finish)

    def close(self):
        if self.app.busy:
            dialogs.showinfo("Still working", "Please wait, or press Stop first.", parent=self)
        else:
            self.destroy()
