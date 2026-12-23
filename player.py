"""Play files in the system's own video player, from any list."""

import os
import platform
import subprocess
import tkinter as tk

import dialogs
import scan
from tk_style import PRIMARY, TEXT

MOST = 4        # players opened at once; more is surely a mistake


def start(path):
    """Open a file or folder with whatever the system uses for it."""
    if platform.system() == "Windows":
        os.startfile(path)
    else:
        subprocess.Popen(["open" if platform.system() == "Darwin" else "xdg-open", path],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


def playable(paths):
    return [p for p in paths if p and scan.is_video(p) and os.path.isfile(p)]


def play(paths, parent):
    videos = playable(paths)
    if len(videos) > MOST:
        dialogs.showinfo("Play", f"Select up to {MOST} files to play at once.", parent=parent)
        return
    if not videos:
        dialogs.showinfo("Play", "There is no video file there to play.", parent=parent)
    for path in videos:
        _try(path, parent)


def open_folder(path, parent):
    _try(path if os.path.isdir(path) else os.path.dirname(path), parent)


def _try(path, parent):
    try:
        start(path)
    except OSError as error:
        dialogs.showerror("Could not open", f"{path}\n{error.strerror or error}", parent=parent)


def add_menu(tree, path_of):
    """Right-click a row for Play and Open folder. path_of(row) gives its file."""
    menu = tk.Menu(tree, tearoff=0, bg="white", fg=TEXT, activebackground=PRIMARY, activeforeground="white",
                   relief="solid", borderwidth=1, activeborderwidth=0)

    def chosen():
        return [p for p in map(path_of, tree.selection()) if p]

    menu.add_command(label="Play", command=lambda: play(chosen(), tree.winfo_toplevel()))
    menu.add_command(label="Open folder",
                     command=lambda: chosen() and open_folder(chosen()[0], tree.winfo_toplevel()))

    def popup(event):
        row = tree.identify_row(event.y)
        if not row:
            return
        if row not in tree.selection():     # a right-click on a chosen row keeps the choice
            tree.selection_set(row)
        menu.entryconfigure(0, state="normal" if playable(chosen()) else "disabled")
        menu.entryconfigure(1, state="normal" if chosen() else "disabled")
        menu.tk_popup(event.x_root, event.y_root)

    for button in ("<Button-2>", "<Control-Button-1>") if platform.system() == "Darwin" else ("<Button-3>",):
        tree.bind(button, popup)
    tree.bind("<Button-1>", lambda e: menu.unpost(), add="+")
    tree.menu = menu
    return menu
