"""Question and message boxes in the application's own style.

The calls mirror tkinter's messagebox and simpledialog, whose own boxes do not
follow the theme. The default button is the red one, and Enter presses it.
"""

import tkinter as tk
from tkinter import ttk

from tk_style import PRIMARY, TEXT, flat_button, pick_family


def _ask(title, message, parent, buttons, default, cancel, entry=None, check=None, initial=None):
    """Show a box and wait. buttons is [(text, value)]; returns the chosen value."""
    parent = (parent or tk._get_default_root()).winfo_toplevel()
    ui = pick_family(parent, "Segoe UI", "Noto Sans", "DejaVu Sans", fallback="TkDefaultFont")
    held = parent.grab_current()
    box = tk.Toplevel(parent, bg="white")
    box.withdraw()                          # until it has its place
    box.title(title)
    box.resizable(False, False)
    box.transient(parent)
    result = [cancel]

    def choose(value):
        if entry is not None and value is not None:
            value = check(field.get())
            if value is None:               # not usable: say why and stay
                warning.configure(text=entry)
                field.focus_set()
                return
        result[0] = value
        box.destroy()

    frame = tk.Frame(box, bg="white")
    frame.pack(padx=22, pady=16)
    tk.Label(frame, text=title, bg="white", fg=PRIMARY, font=(ui, 14), anchor="w").pack(fill=tk.X)
    tk.Label(frame, text=message, bg="white", fg=TEXT, font=(ui, 11), justify="left", anchor="w",
             wraplength=520).pack(fill=tk.X, pady=(8, 0))
    if entry is not None:
        field = ttk.Entry(frame, width=36, font=(ui, 11))
        field.pack(anchor="w", pady=(10, 0))
        if initial is not None:
            field.insert(0, str(initial))
            field.select_range(0, "end")
        warning = tk.Label(frame, bg="white", fg=PRIMARY, font=(ui, 10), anchor="w")
        warning.pack(fill=tk.X)
    row = tk.Frame(frame, bg="white")
    row.pack(fill=tk.X, pady=(14, 0))
    made = {}
    for text, value in reversed(buttons):
        button = flat_button(row, text, lambda v=value: choose(v), ui, primary=value == default)
        button.configure(width=6, highlightthickness=2, highlightcolor=TEXT)
        if value == default:
            button.configure(highlightbackground="white")
        button.pack(side=tk.RIGHT, padx=(8, 0))
        button.bind("<Return>", lambda e: e.widget.invoke())
        made[value] = button

    box.bind("<Escape>", lambda e: choose(cancel))
    box.protocol("WM_DELETE_WINDOW", lambda: choose(cancel))
    if entry is not None:
        field.bind("<Return>", lambda e: choose(default))

    box.update_idletasks()
    width, height = box.winfo_reqwidth(), box.winfo_reqheight()
    x = parent.winfo_rootx() + (parent.winfo_width() - width) // 2
    y = parent.winfo_rooty() + (parent.winfo_height() - height) // 3
    box.geometry(f"+{max(x, 0)}+{max(y, 0)}")
    box.deiconify()
    box.wait_visibility()
    box.grab_set()
    (field if entry is not None else made[default]).focus_set()
    parent.wait_window(box)
    if held is not None and held.winfo_exists():
        held.grab_set()
    return result[0]


def askyesno(title, message, parent=None, default="yes", **_):
    return _ask(title, message, parent, [("Yes", True), ("No", False)], default == "yes", False)


def askyesnocancel(title, message, parent=None, **_):
    return _ask(title, message, parent, [("Yes", True), ("No", False), ("Cancel", None)], True, None)


def showinfo(title, message, parent=None, **_):
    _ask(title, message, parent, [("OK", True)], True, True)


showerror = showinfo


def askstring(title, message, parent=None, initialvalue=None, **_):
    """The text typed, or None when cancelled."""
    return _ask(title, message, parent, [("OK", True), ("Cancel", None)], True, None,
                entry="", check=str, initial=initialvalue)


def askinteger(title, message, parent=None, minvalue=None, maxvalue=None, initialvalue=None, **_):
    """The number typed, or None when cancelled."""
    def check(text):
        try:
            number = int(text)
        except ValueError:
            return None
        low = minvalue is None or number >= minvalue
        return number if low and (maxvalue is None or number <= maxvalue) else None

    limits = f" from {minvalue}" if minvalue is not None else ""
    limits += f" to {maxvalue}" if maxvalue is not None else ""
    return _ask(title, message, parent, [("OK", True), ("Cancel", None)], True, None,
                entry=f"Enter a whole number{limits}.", check=check, initial=initialvalue)
