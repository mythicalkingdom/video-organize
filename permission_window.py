"""The "Permissions" window: what Jellyfin's user cannot get at."""

import tkinter as tk
from tkinter import ttk

import permissions
import player
import scan
import settings
from tk_style import MUTED, TEXT, ThinScrollbar, flat_button, section


class PermissionWindow(tk.Toplevel):
    def __init__(self, app, scrolled_tree):
        super().__init__(app.root, bg="white")
        self.app, ui = app, app.ui
        self.title("Permissions")
        self.transient(app.root)
        self.geometry("1100x700")
        cfg = settings.load()
        self.folders = settings.folders(cfg)
        self.commands = []

        main = tk.Frame(self, bg="white")
        main.pack(fill=tk.BOTH, expand=True, padx=15, pady=12)
        row = tk.Frame(main, bg="white")
        row.pack(fill=tk.X, pady=(0, 6))
        tk.Label(row, text="Jellyfin runs as user", bg="white", fg=TEXT, font=(ui, 11)).pack(side=tk.LEFT)
        self.user = tk.StringVar(value=cfg.get("jellyfin_user") or "jellyfin")
        ttk.Entry(row, textvariable=self.user, width=16, font=(ui, 11)).pack(side=tk.LEFT, padx=8)
        self.write = tk.BooleanVar(value=bool(cfg.get("jellyfin_writes", True)))
        ttk.Checkbutton(row, text="It also needs to write (NFO files, deleting)",
                        variable=self.write).pack(side=tk.LEFT, padx=8)
        self.check_button = flat_button(row, "Check", self.check, ui)
        self.check_button.pack(side=tk.LEFT, padx=8)

        buttons = tk.Frame(main, bg="white")
        buttons.pack(side=tk.BOTTOM, fill=tk.X, pady=(10, 0))
        self.copy_button = flat_button(buttons, "Copy commands", self.copy, ui, primary=False)
        self.copy_button.pack(side=tk.LEFT)
        self.copy_button.configure(state="disabled")
        flat_button(buttons, "Close", self.close, ui, primary=False).pack(side=tk.RIGHT)

        outer, box = section(main, "Commands that would fix this (run them yourself in a terminal)", ui)
        outer.pack(side=tk.BOTTOM, fill=tk.X, pady=(10, 0))
        self.command_text = tk.Text(box, height=6, font=("TkFixedFont", 10), fg=TEXT, bg="white", relief="flat",
                                    highlightthickness=0, padx=8, pady=6, wrap="none", state="disabled")
        self.command_text.pack(fill=tk.X)
        bar = ThinScrollbar(box, command=self.command_text.yview)
        self.command_text.configure(yscrollcommand=bar.set)
        self.text = tk.Label(main, bg="white", fg=MUTED, font=(ui, 10), anchor="w", justify="left",
                             wraplength=1060, height=3)
        self.text.pack(side=tk.BOTTOM, fill=tk.X, pady=(6, 0))

        outer, box = section(main, "Problems", ui, expand=True)
        outer.pack(fill=tk.BOTH, expand=True)
        self.tree = scrolled_tree(box, [("path", "File or folder", 520, True), ("owner", "Owner", 100, False),
                                        ("group", "Group", 100, False), ("mode", "Mode", 100, False),
                                        ("problem", "Problem", 200, True)], ui)
        self.tree.bind("<<TreeviewSelect>>", self.show_full)
        player.add_menu(self.tree, str)         # the rows are named by their paths
        self.empty = tk.Label(box, bg="white", fg=MUTED, font=(ui, 11))
        self.hint("Press Check. Nothing is changed.")
        self.protocol("WM_DELETE_WINDOW", self.close)

        shared = permissions.network_mounts([root for root, _ in self.folders])
        if shared:
            self.text.configure(text="These folders are on a network share, so this computer cannot see the "
                                     "server's real permissions. Run the check on the server: copy "
                                     "permissions.py there and run  sudo python3 permissions.py FOLDER")

    def hint(self, text):
        self.empty.configure(text=text)
        if text:
            self.empty.place(relx=0.5, rely=0.45, anchor="center")
        else:
            self.empty.place_forget()

    def show_commands(self, lines):
        self.commands = lines
        self.command_text.configure(state="normal")
        self.command_text.delete("1.0", "end")
        self.command_text.insert("end", "\n".join(lines))
        self.command_text.configure(state="disabled")
        self.copy_button.configure(state="normal" if lines else "disabled")

    def check(self):
        if self.app.busy:
            return
        roots = [root for root, _ in self.folders]
        if not roots:
            self.text.configure(text="Set your folders in Settings first.")
            return
        user, write = self.user.get().strip(), self.write.get()
        who = permissions.account(user) if user else None
        if who is None:
            self.text.configure(text=f"There is no user '{user}' on this computer. Run this on the computer "
                                     "that runs Jellyfin, with the user it runs as.")
            return
        settings.save({**settings.load(), "jellyfin_user": user, "jellyfin_writes": write})
        self.tree.delete(*self.tree.get_children())
        self.show_commands([])
        self.hint("Checking ...")
        self.check_button.configure(state="disabled")

        def work():
            return permissions.check(roots, who, write,
                                     lambda text: self.app.events.put(("progress", None, text)))

        def finish(problems):
            if self.winfo_exists():
                self.fill(problems, roots, who, write)

        self.app.run(work, finish)
        self.watch()

    def watch(self):
        if not self.winfo_exists():
            return
        if self.app.busy:
            self.after(300, self.watch)
        else:
            self.check_button.configure(state="normal")
            if self.empty["text"] == "Checking ...":
                self.hint("Stopped. See the log in the main window.")

    def fill(self, problems, roots, who, write):
        for p in problems[:5000]:
            path = scan.display_path(p.path, self.folders) if not p.above else p.path
            self.tree.insert("", "end", iid=p.path, values=(path, p.owner, p.group, p.mode, p.text))
        self.hint("" if problems else f"'{who.name}' can get at everything.")
        self.show_commands(permissions.suggestions(problems, roots, who, write))
        more = " The first 5000 are listed." if len(problems) > 5000 else ""
        self.text.configure(text=f"{len(problems)} problem(s) for '{who.name}'.{more} A closed folder is listed "
                                 "once, not everything in it." if problems else "No problems found.")
        self.app.status.configure(text="")

    def show_full(self, _event=None):
        selection = self.tree.selection()
        if selection:
            self.text.configure(text=f"{selection[0]}\n{self.tree.set(selection[0], 'problem')}")

    def copy(self):
        self.clipboard_clear()
        self.clipboard_append("\n".join(self.commands))

    def close(self):
        if self.app.busy:
            self.text.configure(text="Please wait for the check to finish.")
        else:
            self.destroy()
