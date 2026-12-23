"""The "Get course details" window."""

import os
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import courses
import scan
import settings
from jellyfin import Jellyfin
from tk_style import AMBER, BORDER, MUTED, TEXT, flat_button, section


class CourseWindow(tk.Toplevel):
    def __init__(self, app, scrolled_tree):
        """Lists every course folder; those with missing NFO files come first."""
        super().__init__(app.root, bg="white")
        self.app, ui = app, app.ui
        self.title("Get course details")
        self.transient(app.root)
        self.geometry("1050x680")
        cfg = settings.load()
        saved = cfg.get("course_pages", {})
        self.planned = {}           # course folder -> writes
        self.written = []           # course folders written, not yet sent to Jellyfin

        main = tk.Frame(self, bg="white")
        main.pack(fill=tk.BOTH, expand=True, padx=15, pady=12)

        buttons = tk.Frame(main, bg="white")
        buttons.pack(side=tk.BOTTOM, fill=tk.X, pady=(10, 0))
        self.find_button = flat_button(buttons, "Find addresses", self.find, ui, primary=False)
        self.preview_button = flat_button(buttons, "Preview selected", self.preview, ui)
        self.write_button = flat_button(buttons, "Write files", self.write, ui)
        self.update_button = flat_button(buttons, "Update Jellyfin", self.update_jellyfin, ui, primary=False)
        for button in (self.find_button, self.preview_button, self.write_button, self.update_button):
            button.pack(side=tk.LEFT, padx=(0, 8))
        flat_button(buttons, "Close", self.close, ui, primary=False).pack(side=tk.RIGHT)

        outer, box = section(main, "Preview", ui)
        outer.pack(side=tk.BOTTOM, fill=tk.X, pady=(10, 0))
        self.text = tk.Text(box, height=11, font=(ui, 10), fg=TEXT, relief="flat", highlightthickness=0,
                            padx=8, pady=6, wrap="word", state="disabled")
        self.text.pack(fill=tk.X)

        row = tk.Frame(main, bg="white")
        row.pack(side=tk.BOTTOM, fill=tk.X, pady=(8, 0))
        tk.Label(row, text="Page address", bg="white", fg=TEXT, font=(ui, 11)).pack(side=tk.LEFT)
        self.address = tk.StringVar()
        entry = ttk.Entry(row, textvariable=self.address, font=(ui, 11))
        entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=8)
        entry.bind("<Return>", lambda e: self.set_address())
        entry.bind("<FocusOut>", lambda e: self.set_address())
        flat_button(row, "Saved page...", self.choose_file, ui, primary=False).pack(side=tk.LEFT)

        outer, box = section(main, "Courses  (select one or more)", ui, expand=True)
        outer.pack(fill=tk.BOTH, expand=True)
        self.tree = scrolled_tree(box, [("name", "Course folder", 420, True), ("count", "Missing", 70, False),
                                        ("page", "Page address", 450, True)], ui)
        found = []
        for root, kind in settings.folders(cfg):
            if kind == "courses" and os.path.isdir(root):
                for entry in os.scandir(root):
                    if entry.is_dir():
                        found.append((self.missing(entry.path), entry.path))
        for missing, folder in sorted(found, key=lambda f: (not f[0], f[1])):
            name = os.path.basename(folder)
            self.tree.insert("", "end", iid=folder, values=(name, missing, saved.get(name, "")))
        self.tree.bind("<<TreeviewSelect>>", self.picked)
        self.current = None
        self.show("Press Find addresses, select a course, check its address, then Preview selected.")
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.buttons()

    # ---- helpers
    @staticmethod
    def missing(folder):
        return sum(not courses.nfo_is_good(os.path.splitext(p)[0] + ".nfo") for _, p in courses.videos(folder))

    def show(self, text):
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        self.text.insert("end", text)
        self.text.configure(state="disabled")

    def buttons(self):
        idle = not self.app.busy
        for button, on in ((self.find_button, True), (self.preview_button, self.tree.selection()),
                           (self.write_button, self.planned),
                           (self.update_button, (self.written or self.tree.selection())
                            and settings.load()["api_key"])):
            button.configure(state="normal" if on and idle else "disabled")
        count = sum(map(len, self.planned.values()))
        self.write_button.configure(text=f"Write {count} files" if count else "Write files")

    def run(self, work, finish):
        def done(result):
            if self.winfo_exists():
                finish(result)
                self.after(50, self.buttons)

        self.app.run(work, done)
        self.buttons()
        self.watch()

    def watch(self):
        if self.app.busy:
            self.after(300, self.watch)
        else:
            self.buttons()

    def close(self):
        if self.app.busy:
            messagebox.showinfo("Still working", "Please wait for the current job to finish.", parent=self)
        elif not self.written or not settings.load()["api_key"] or messagebox.askyesno(
                "Jellyfin has not been updated", "Close without pressing Update Jellyfin?", parent=self):
            self.destroy()

    def picked(self, _event=None):
        selection = self.tree.selection()
        self.current = selection[0] if len(selection) == 1 else None
        self.address.set(self.tree.set(self.current, "page") if self.current else "")
        self.buttons()

    def set_address(self):
        if self.current and self.address.get().strip() != self.tree.set(self.current, "page"):
            self.tree.set(self.current, "page", self.address.get().strip())
            self.planned.pop(self.current, None)
            self.remember()
            self.buttons()

    def remember(self):
        cfg = settings.load()
        pages = cfg.setdefault("course_pages", {})
        for folder in self.tree.get_children():
            if self.tree.set(folder, "page"):
                pages[os.path.basename(folder)] = self.tree.set(folder, "page")
        settings.save(cfg)

    def choose_file(self):
        if self.current:
            path = filedialog.askopenfilename(parent=self, filetypes=[("Web page", "*.html *.htm")])
            if path:
                self.address.set(path)
                self.set_address()

    # ---- actions
    def find(self):
        empty = [f for f in self.tree.get_children() if not self.tree.set(f, "page")]
        self.show("Reading the shop's site map ...")

        def work():
            addresses = courses.site_addresses()
            return {f: courses.guess_address(os.path.basename(f), addresses) for f in empty}

        def finish(found):
            for folder, address in found.items():
                self.tree.set(folder, "page", address)
            self.remember()
            self.picked()
            self.show(f"Found likely addresses for {sum(map(bool, found.values()))} of {len(found)} courses.\n"
                      "They are guesses from the folder name. Preview confirms the course number.\n"
                      "For the others, paste the address from your browser, or save the page and use Saved page.")

        self.run(work, finish)

    def preview(self):
        self.set_address()
        wanted = [(f, self.tree.set(f, "page")) for f in self.tree.selection()]
        self.planned = {}
        self.show("Fetching ...")

        def work():
            results = []
            for i, (folder, address) in enumerate(wanted):
                if i:
                    time.sleep(2)           # be gentle with the shop
                try:
                    if not address:
                        raise courses.CourseError("no page address")
                    course = courses.load(address)
                    results.append((folder, course, *courses.plan(folder, course), ""))
                except courses.CourseError as error:
                    results.append((folder, None, [], [], str(error)))
            return results

        def finish(results):
            lines = []
            for folder, course, writes, warnings, error in results:
                lines.append(os.path.basename(folder))
                if error:
                    lines.append(f"    Not used: {error}")
                    continue
                if writes:
                    self.planned[folder] = writes
                lines.append(f"    Page: {course.title}  (course {course.number}, {len(course.lectures)} lectures);"
                             f" {len(writes)} files to write")
                lines += [f"    Check: {w}" for w in warnings[:5]]
                lines += [f"    {os.path.basename(path)}  <-  {kind}" for path, kind, _ in writes]
            self.show("\n".join(lines))

        self.run(work, finish)

    def write(self):
        count = sum(map(len, self.planned.values()))
        if not messagebox.askyesno("Write files", f"Write {count} files for {len(self.planned)} course(s)?\n\n"
                                   "Check in the preview that the titles fit your lectures.", parent=self):
            return
        planned = dict(self.planned)
        everything = [w for writes in planned.values() for w in writes]

        def log(path, error):
            if error:
                self.app.events.put(("log", None, (f"Could not write {path}: {error}", "error")))

        def finish(written):
            self.app.say(f"{written} course file(s) written. Undo last apply removes them.", "done")
            self.written = sorted(set(self.written) | set(planned))
            self.planned = {}
            for folder in planned:
                self.tree.set(folder, "count", self.missing(folder))
            self.show(f"{written} files written."
                      + (" Press Update Jellyfin to load them." if settings.load()["api_key"] else ""))

        self.run(lambda: courses.write(everything, log), finish)

    def update_jellyfin(self):
        cfg, folders = settings.load(), sorted(set(self.written) | set(self.tree.selection()))
        self.show("Updating these courses in Jellyfin. This takes a minute or two ...")

        def finish(count):
            self.written = []
            self.show(f"Jellyfin now has the titles and descriptions for {count} lectures.")

        self.run(lambda: courses.update_jellyfin(Jellyfin(cfg), folders), finish)
