"""Range selection and tick boxes for a list whose first column is the tick."""


def bind_ticks(tree, can_tick, is_ticked, set_tick, changed):
    """Click highlights a row and Shift-click a range.

    Clicking a tick box of a highlighted row, or pressing Space, ticks or unticks
    every highlighted row. Shift-clicking a tick box does the whole range at once.
    """
    anchor = [""]                   # the row a range starts from

    def tick(rows, on):
        for row in rows:
            if can_tick(row):
                set_tick(row, on)
        changed()

    def click(event):
        row = tree.identify_row(event.y)
        if not row:
            return None             # heading or empty space
        box = tree.identify_column(event.x) == "#1" and can_tick(row)
        if event.state & 0x0001:    # Shift
            rows = tree.get_children()
            start = anchor[0] if anchor[0] in rows else row
            first, last = sorted((rows.index(start), rows.index(row)))
            chosen = rows[first:last + 1]
            tree.selection_set(chosen)
            tree.focus(row)
            if box:
                tick(chosen, not is_ticked(row))
            return "break"
        anchor[0] = row
        if box:
            highlighted = tree.selection()
            several = row in highlighted and len(highlighted) > 1
            tick(highlighted if several else [row], not is_ticked(row))
            if several:
                return "break"      # keep the highlight
        return None

    def space(_event):
        rows = [row for row in tree.selection() if can_tick(row)]
        if rows:
            tick(rows, not all(is_ticked(row) for row in rows))
        return "break"

    tree.bind("<Button-1>", click)
    tree.bind("<Shift-Button-1>", click)
    tree.bind("<space>", space)
