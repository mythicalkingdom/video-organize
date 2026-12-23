"""The "Check running times" window."""

import os
import tkinter as tk

import dialogs
import player
import runtimes
import scan
import settings
from jellyfin import Jellyfin
from ticks import bind_ticks
from tk_style import MUTED, flat_button, section

ON, OFF = "\u2611", "\u2610"


class RuntimeWindow(tk.Toplevel):
    def __init__(self, app, scrolled_tree):
        super().__init__(app.root, bg="white")
        self.app, ui = app, app.ui
        self.title("Check running times")
        self.transient(app.root)
        self.geometry("1150x700")
        self.findings = {}          # row -> Finding

        main = tk.Frame(self, bg="white")
        main.pack(fill=tk.BOTH, expand=True, padx=15, pady=12)
        buttons = tk.Frame(main, bg="white")
        buttons.pack(side=tk.BOTTOM, fill=tk.X, pady=(10, 0))
        self.check_button = flat_button(buttons, "Check movies", self.check, ui)
        self.apply_button = flat_button(buttons, "Apply", self.apply, ui)
        self.undo_button = flat_button(buttons, "Undo last", self.undo, ui, primary=False)
        for button in (self.check_button, self.apply_button, self.undo_button):
            button.pack(side=tk.LEFT, padx=(0, 8))
        flat_button(buttons, "Close", self.close, ui, primary=False).pack(side=tk.RIGHT)

        self.full = tk.Label(main, bg="white", fg=MUTED, font=(ui, 10), anchor="w", justify="left",
                             wraplength=1100, height=4,
                             text="Press Check movies. Nothing changes until you tick rows and press Apply.")
        self.full.pack(side=tk.BOTTOM, fill=tk.X, pady=(6, 0))
        outer, box = section(main, "Movies that may be matched to the wrong film", ui, expand=True)
        outer.pack(fill=tk.BOTH, expand=True)
        self.tree = scrolled_tree(box, [("mark", "", 34, False), ("file", "File", 250, True),
                                        ("minutes", "Min", 50, False), ("now", "Matched now", 250, True),
                                        ("best", "Better match", 250, True), ("verdict", "Result", 200, True)], ui)
        bind_ticks(self.tree, lambda row: bool(self.tree.set(row, "mark")),
                   lambda row: self.tree.set(row, "mark") == ON,
                   lambda row, on: self.tree.set(row, "mark", ON if on else OFF), self.buttons)
        self.tree.bind("<<TreeviewSelect>>", self.show_full)
        player.add_menu(self.tree, lambda row: self.findings[row].path)
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.buttons()

    def selected(self):
        return [f for row, f in self.findings.items() if self.tree.set(row, "mark") == ON]

    def buttons(self):
        idle = not self.app.busy
        count = len(self.selected())
        self.apply_button.configure(text=f"Apply {count} match{'' if count == 1 else 'es'}")
        for button, on in ((self.check_button, True), (self.apply_button, count),
                           (self.undo_button, runtimes.last_journal())):
            button.configure(state="normal" if on and idle else "disabled")

    def run(self, work, finish):
        self.succeeded = False

        def done(result):
            self.succeeded = True
            if self.winfo_exists():
                finish(result)

        self.app.run(work, done)
        self.buttons()
        self.watch()

    def watch(self):
        if not self.winfo_exists():
            return
        if self.app.busy:
            self.full.configure(text=self.app.status["text"])
            self.after(300, self.watch)
        else:
            if not self.succeeded:
                self.full.configure(text="Stopped. See the log in the main window.")
            self.buttons()

    def check(self):
        cfg = settings.load()

        def progress(text):
            self.app.events.put(("progress", None, text))

        def finish(findings):
            self.tree.delete(*self.tree.get_children())
            self.findings = {}
            for f in findings:
                mark = OFF if f.result and not f.blocked else ""
                row = self.tree.insert("", "end", values=(
                    mark, os.path.basename(f.path), f.minutes, f.now, f.best, f.blocked or f.verdict))
                self.findings[row] = f
            better = sum(f.confident and not f.blocked for f in findings)
            text = (f"{len(findings)} movies examined more closely; {better} have a clearly better match. "
                    "Tick the ones to correct.")
            self.full.configure(text=text)
            self.app.status.configure(text=text)
            self.buttons()

        self.run(lambda: runtimes.check(Jellyfin(cfg), cfg, progress), finish)

    def show_full(self, _event=None):
        if self.tree.selection():
            f = self.findings[self.tree.selection()[0]]
            self.full.configure(text=f"{f.path}\nFile: {f.minutes} min.   Now: {f.now}\n"
                                     f"Better: {f.best or '-'}   ({f.blocked or f.verdict})")

    def apply(self):
        chosen = self.selected()
        if not chosen or not dialogs.askyesno(
                "Apply", f"Change how Jellyfin identifies {len(chosen)} movie(s)?\n\n"
                "Titles, descriptions and posters are replaced. Undo last puts the old matches back.",
                parent=self):
            return
        cfg = settings.load()

        def log(f, error):
            self.app.events.put(("log", None, (f"Could not change {os.path.basename(f.path)}: {error}", "error")
                                 if error else (f"{os.path.basename(f.path)}  is now  {f.best}", "done")))

        def finish(count):
            for row, f in list(self.findings.items()):
                if f in chosen:
                    self.tree.delete(row)
                    del self.findings[row]
            self.full.configure(text=f"{count} movie(s) re-identified. Scan library again before moving them.")

        self.run(lambda: runtimes.apply(Jellyfin(cfg), chosen, log), finish)

    def undo(self):
        journal = runtimes.last_journal()
        if not journal or not dialogs.askyesno("Undo", "Restore the matches from before the last Apply?",
                                                  parent=self):
            return
        cfg = settings.load()

        def finish(result):
            restored, failed = result
            text = f"{restored} match(es) restored."
            if failed:
                text += " Could not restore: " + ", ".join(map(os.path.basename, failed))
            self.full.configure(text=text)

        self.run(lambda: runtimes.undo(Jellyfin(cfg), journal), finish)

    def close(self):
        if self.app.busy:
            dialogs.showinfo("Still working", "Please wait for the current job to finish.", parent=self)
        else:
            self.destroy()
