"""The song table: the Treeview, its columns and sorting, and selection.

LibraryTable (proposal 0009 Step 6) owns the Treeview, the column order,
widths and sort keys, the row insertion, and the selection. It does not
touch the stores, the paths, or the status line (except through the count
label, which it owns): it reads the rows to display from the filter, and
the Distribution Panel receives them through the show_rows push.

Tests: tests/test_library_table.py.
"""

from __future__ import annotations

import time
try:
    from tkinter import ttk
except ImportError:
    ttk = None

from itgmania_library import row_tints
from itgmania_library.library_constants import (
    COLUMN_GROUPS,
    DEFAULT_VISIBLE_COLUMNS,
    HEADERS,
    NUMERIC_COLUMNS,
)
from itgmania_library.library_format import (
    bpm_sort_key,
    difficulty_sort_key,
    format_duration,
    grade_sort_key,
    number,
)
from itgmania_library.library_geometry import scale_pixels
from itgmania_library.library_stores import _valid_column_width

# How long one batch of table-row inserts may run before yielding to the event
# loop (see _insert_batch): long enough to fill quickly, short enough that the
# window stays responsive while a big library streams in.
ROW_INSERT_BUDGET_SECONDS = 0.012

# The insert budget for the first build only (issue #310): on the initial
# load the UI is not interactive yet, so there is nothing to keep
# responsive, and the 12 ms budget is pure overhead — about 40% of a
# 12-second startup build. A quarter of a second still yields often
# enough for the window to paint and show the loading count.
FIRST_BUILD_BUDGET_SECONDS = 0.25

# Above this many rows to place, a diff walk goes through one
# set_children call instead of per-item tree.index/tree.move and
# insert-at-index (PR #271 Lane A, finding 2, and the §6 widen):
# both calls cost time proportional to the item's position, so a full
# re-sort is O(n^2) — 5.2 s at 20,000 rows against 0.39 s for the
# rebuild — while set_children reorders 42,375 rows in 28.7 ms, and
# insert-at-index is 160 µs/row at 20,000 rows against 5 µs/row at
# "end". A handful of placements still go one by one. The count is
# total placements — inserts plus displaced rows — because a filter
# widen inserts thousands of rows without displacing any survivor.
SET_CHILDREN_PLACEMENT_THRESHOLD = 50


def _chart_key_tuple(row):
    """The key tuple itself: the scores join key plus the chart
    description, which is what distinguishes two Edit charts of the same
    type and difficulty in one song. The loader builds fresh row dicts
    on every refresh, so identity cannot be id(row). The engine does not
    guarantee this key is unique (Song::AddSteps appends without dedup,
    and two Edits can share a description), so a key that collides
    inside one song is never matched — the diff re-inserts that song's
    rows as a block instead (see _apply_diff)."""

    return (row.get("Course path", ""), row.get("Type", ""),
            row.get("Difficulty", ""), row.get("Chart", ""))


def _chart_key(row, cache=None):
    """The chart key that identifies a row across refreshes (Proposal 0019,
    D3). When `cache` is given — one dict per refresh, keyed by id(row)
    — the tuple is built once per row dict and the later lookups are
    dict hits: the diff asks for the same row's key a dozen times per
    refresh (§6 profile: 508,500 calls for 42,375 rows on a Title click,
    a fifth of the click), and rebuilding the tuple each time is the
    second cost in the refresh after the display tuples. The cache never
    outlives its refresh, so a row dict freed and its id reused cannot
    return a stale key: every dict it covers is alive for the refresh
    (held by the filter and the table), and the cache is dropped when
    the refresh ends."""

    if cache is None:
        return _chart_key_tuple(row)
    key = cache.get(id(row))
    if key is None:
        key = _chart_key_tuple(row)
        cache[id(row)] = key
    return key


def _display_tuple(row, selected=False):
    """The (values, tags) a row is shown with: the display values and
    the difficulty/selection tags. One shared helper for the insert path
    and the in-place update path, so the two cannot drift — on tags as
    well as values, so a sync that changes difficulty or selection state
    cannot leave the tint behind (Proposal 0019, Revision 1)."""

    values = []
    for col in HEADERS:
        value = row.get(col, "")
        if col == "Time" and value != "":
            value = format_duration(value)
        elif isinstance(value, float):
            value = f"{value:g}"
        values.append(value)
    return tuple(values), row_tints.row_tags(row, selected)


def _default_column_width(column):
    """The default width of a column, in canonical 100% units."""
    if column in ("Title", "Subtitle", "Artist", "Pack"):
        return 130
    if column in ("Type", "Difficulty", "Meter", "Time", "BPM", "Score",
                  "Grade", "Best %", "Favorite", "Machine Grade",
                  "Machine Best %",
                  "Plays", "Jumps", "Holds", "Rolls",
                  "Mines", "Hands", "Lifts", "W1", "W2", "W3", "W4", "W5",
                  "Miss"):
        return 76
    if column == "Last played":
        return 105
    if column == "Chart":
        return 150
    return 92


class LibraryTable:
    """The Treeview, its columns and sorting, and selection.

    parent: the table frame, for the Treeview.
    filter: the LibraryFilter component, for filter_rows,
        library_rows, and the change notification the table
        subscribes to (see below).
    dpi_scale: the display scale factor.
    column_visibility, group_visibility: shared objects; the View menu
        binds them, and the table mutates them in place (it never
        rebinds them).
    saved_layout: the initial column order, widths, and sort keys, read
        from settings at build — a dict with the "column_order",
        "column_widths", and "sort_keys" settings values. An empty
        "sort_keys" list means unsorted; a missing or non-list value,
        or a non-empty list with no valid item, falls back to Pack
        ascending (Proposal 0024).
    count_label: the label showing the row count.
    save_settings: callable, invoked when the sort, the columns, or the
        layout change.
    show_rows: a callable the table invokes with the visible rows after
        each refresh, so the Distribution Panel keeps receiving its push.
    on_open_row: a callable the table invokes with the focused row when
        the user double-clicks a cell or presses Enter on it, so the app
        can open that row's song page. None (the default) means the
        gestures do nothing; the focused row is the one opened, never
        selection()[0], so a multi-selection is left untouched.
    is_active: a zero-argument callable returning True when the flat
        table is the active view. When it returns False the subscribed
        refresh does nothing, so the table does not rebuild while the
        tree view is active (Proposal 0025, stage 2). None (the
        default) means always active.

    The table owns its sort and column state — _sort_keys, _column_order,
    and _column_widths are not inputs, because sort_by rebinds _sort_keys
    and reset_column_layout rebinds _column_order, so a shared input
    would go stale in the app after a sort click or a reset. It exposes
    layout_state(), which _save_settings reads (it reads the actual
    widths back from tree.column), so the app never holds a stale copy.
    The table reads the rows through the filter (library_rows()),
    which is the single holder of the rows inside the UI (option C,
    PR #168 review): a load sets the filter's rows, a sync re-scores
    them in place, and the table displays what the filter returns.

    The table subscribes its own refresh to the filter's change
    notification: subscribe it once, after construction, with
    library_filter.subscribe(table.refresh_on_filter_change).
    """

    def __init__(self, parent, library_filter, dpi_scale, column_visibility,
                 group_visibility, saved_layout, count_label, save_settings,
                 show_rows, on_open_row=None, is_active=None,
                 on_display_changed=None):
        self._parent = parent
        self._filter = library_filter
        self._dpi_scale = dpi_scale
        self.column_visibility = column_visibility
        self.group_visibility = group_visibility
        self.count_label = count_label
        self._save_settings = save_settings
        self._show_rows = show_rows
        self._on_open_row = on_open_row
        self._is_active = is_active
        # Called after every refresh_table (issue #263): the shell uses
        # it to re-read the open song page's Previous/Next state, so
        # the buttons match the live order after a sort or filter
        # change instead of the order at fill time.
        self._on_display_changed = on_display_changed
        # The render state refresh_table and _insert_batch keep between
        # batches. The rows themselves live in the filter (option C):
        # the table reads them through filter.library_rows().
        self._render_generation = 0
        self._tree_item_rows = {}
        # The diff's state (Proposal 0019): the chart keys in tree order,
        # and the display tuple each item was last shown with. All three
        # maps are maintained together by the table's own insert, delete,
        # and move paths — nothing else mutates the tree.
        self._tree_item_order = []
        self._tree_item_display = {}
        # The detached subset (Proposal 0021, D3): the item ids the
        # table owns but is not showing. _tree_item_rows holds every
        # owned item, visible or detached; _tree_item_order stays
        # visible-only. A large restore reattaches with the deferred
        # arm (Proposal 0021, D5): no tree call per item, the subset
        # discard and the order assignment land with the final
        # set_children.
        self._tree_item_detached = set()
        self._dragged_column = None
        self._drag_start_x = None
        self._tree_tint = None
        self._parse_seed(saved_layout)
        self._default_column_widths = {
            column: _default_column_width(column) for column in HEADERS}
        self._build_tree()

    def _parse_seed(self, saved_layout):
        """Build the column order, widths, and sort keys from the saved layout.

        The saved order keeps only columns that still exist, in order,
        with the rest appended; Time, BPM, Subtitle, and Favorite are
        placed beside their neighbours when the saved order predates
        them (the same placement the app applied when it owned this
        state).
        """
        saved_order = saved_layout.get("column_order", [])
        if not isinstance(saved_order, list):
            saved_order = []
        valid_order = []
        for column in saved_order:
            if column in HEADERS and column not in valid_order:
                valid_order.append(column)
        self._column_order = valid_order + [
            column for column in HEADERS if column not in valid_order]
        if "Time" not in valid_order:
            self._column_order.remove("Time")
            meter_index = self._column_order.index("Meter")
            self._column_order.insert(meter_index + 1, "Time")
        if "BPM" not in valid_order:
            self._column_order.remove("BPM")
            time_index = self._column_order.index("Time")
            self._column_order.insert(time_index + 1, "BPM")
        if "Subtitle" not in valid_order:
            # A saved order from before Subtitle existed appends it at the
            # far right; put it beside Title instead, like Time/BPM above.
            self._column_order.remove("Subtitle")
            title_index = self._column_order.index("Title")
            self._column_order.insert(title_index + 1, "Subtitle")
        if "Favorite" not in valid_order:
            # A saved order from before Favorite existed (Proposal
            # 0030) appends it at the far right; put it beside Best %
            # instead, where HEADERS places it.
            self._column_order.remove("Favorite")
            best_index = self._column_order.index("Best %")
            self._column_order.insert(best_index + 1, "Favorite")
        saved_widths = saved_layout.get("column_widths", {})
        if not isinstance(saved_widths, dict):
            saved_widths = {}
        self._column_widths = {
            column: _valid_column_width(saved_widths.get(column), column)
            for column in HEADERS
        }
        self._sort_keys = []
        saved_sort_keys = saved_layout.get("sort_keys")
        if isinstance(saved_sort_keys, list):
            for item in saved_sort_keys:
                if (isinstance(item, list) and len(item) == 2
                        and item[0] in HEADERS
                        and isinstance(item[1], bool)
                        and item[0] not in {col for col, _ in self._sort_keys}):
                    self._sort_keys.append((item[0], item[1]))
            if saved_sort_keys and not self._sort_keys:
                # Had items, none valid: fall back to the default.
                self._sort_keys = [("Pack", False)]
        else:
            # Missing, None, or not a list: no saved sort, so the
            # first-launch default. A present-but-empty list stays
            # empty (unsorted, Proposal 0024).
            self._sort_keys = [("Pack", False)]

    def _build_tree(self):
        """Create the Treeview in the parent frame, with its scrollbars,
        headings, bindings, and tint helper."""
        self.tree = ttk.Treeview(self._parent, columns=HEADERS,
                                 show="headings", selectmode="extended")
        for col in HEADERS:
            self.tree.heading(col, text=col,
                              command=lambda c=col: self.sort_by(c))
            width = self._column_widths[col] or self._default_column_widths[col]
            # Canonical widths (saved or default), scaled to this display.
            self.tree.column(col, width=scale_pixels(width, self._dpi_scale),
                             minwidth=scale_pixels(55, self._dpi_scale),
                             stretch=False, anchor="w" if col in
                             ("Title", "Subtitle", "Artist", "Pack", "Chart")
                             else "center")
        vs = ttk.Scrollbar(self._parent, orient="vertical",
                           command=self.tree.yview)
        hs = ttk.Scrollbar(self._parent, orient="horizontal",
                           command=self.tree.xview)
        self.tree.configure(yscrollcommand=vs.set, xscrollcommand=hs.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        vs.grid(row=0, column=1, sticky="ns")
        hs.grid(row=1, column=0, sticky="ew")
        self._parent.grid_rowconfigure(0, weight=1)
        self._parent.grid_columnconfigure(0, weight=1)
        self.tree.bind("<ButtonPress-1>", self._column_drag_start, add="+")
        self.tree.bind("<ButtonRelease-1>", self._column_drag_end, add="+")
        self.tree.bind("<ButtonRelease-1>", self._shift_sort_click, add="+")
        self.tree.bind("<ButtonRelease-1>", self._save_settings, add="+")
        self.tree.bind("<Control-a>", self._select_all_rows, add="+")
        self.tree.bind("<Control-A>", self._select_all_rows, add="+")
        self.tree.bind("<Double-Button-1>", self._open_focused_row, add="+")
        self.tree.bind("<Return>", self._open_focused_row_key, add="+")
        visible_columns = [column for column in self._column_order
                           if self.column_visibility[column].get()]
        if visible_columns:
            self.tree.configure(displaycolumns=visible_columns)
        self._update_sort_headings()
        row_tints.configure_tree_tags(self.tree)
        self._tree_tint = row_tints.SelectedRowTint(self.tree)
        self.tree.bind("<<TreeviewSelect>>", self._tree_tint.on_select, add="+")
        self._sync_group_checks()

    def layout_state(self):
        """The layout _save_settings persists: the column order, the widths
        read back from the tree in canonical units, and the sort keys.

        The table owns _sort_keys, _column_order, and _column_widths (sort_by
        and reset_column_layout rebind them), so the app reads the state
        from here instead of holding a copy that would go stale.
        """
        return {
            "column_order": list(self._column_order),
            "column_widths": {
                column: scale_pixels(self.tree.column(column, "width"),
                                     1.0 / self._dpi_scale)
                for column in HEADERS
            },
            "sort_keys": [[column, descending]
                          for column, descending in self._sort_keys],
        }

    def column_visibility_changed(self, changed_column):
        visible = [column for column in self._column_order if self.column_visibility[column].get()]
        if not visible:
            self.column_visibility[changed_column].set(True)
            return
        self._sync_group_checks()
        self.tree.configure(displaycolumns=visible)
        self._save_settings()

    def _sync_group_checks(self):
        for group, variable in self.group_visibility.items():
            variable.set(all(self.column_visibility[column].get() for column in COLUMN_GROUPS[group]))

    def group_visibility_changed(self, group):
        """Show or hide every column of a group at once, then redraw and save a single time."""
        show = self.group_visibility[group].get()
        previous = {column: self.column_visibility[column].get() for column in COLUMN_GROUPS[group]}
        for column in previous:
            self.column_visibility[column].set(show)
        visible = [column for column in self._column_order if self.column_visibility[column].get()]
        if not visible:
            # Same rule as a single column: at least one column must stay on, so the click is undone.
            for column, was_visible in previous.items():
                self.column_visibility[column].set(was_visible)
            self._sync_group_checks()
            return
        self._sync_group_checks()
        self.tree.configure(displaycolumns=visible)
        self._save_settings()

    def reset_column_layout(self):
        self._column_order = list(HEADERS)
        for column, variable in self.column_visibility.items():
            variable.set(column in DEFAULT_VISIBLE_COLUMNS)
        self._sync_group_checks()
        for column, width in self._default_column_widths.items():
            self.tree.column(column, width=scale_pixels(width, self._dpi_scale))
        visible = [column for column in self._column_order if self.column_visibility[column].get()]
        self.tree.configure(displaycolumns=visible)
        self._save_settings()

    def _column_drag_start(self, event):
        if self.tree.identify_region(event.x, event.y) == "heading":
            column = self._displayed_column_at(event.x, event.y)
            self._dragged_column = column
            self._drag_start_x = event.x
        else:
            self._dragged_column = None
            self._drag_start_x = None

    def _column_drag_end(self, event):
        source = self._dragged_column
        start_x = self._drag_start_x
        self._dragged_column = None
        self._drag_start_x = None
        if source is None or start_x is None or abs(event.x - start_x) < 5:
            return
        target = self._displayed_column_at(event.x, event.y)
        if target is None or target == source:
            return
        visible = [column for column in self._column_order if self.column_visibility[column].get()]
        target_index = visible.index(target)
        bounds = self._displayed_column_bounds(target_index)
        insert_after = bounds is not None and event.x >= (bounds[0] + bounds[1]) / 2
        self._column_order.remove(source)
        insert_at = self._column_order.index(target) + int(insert_after)
        self._column_order.insert(insert_at, source)
        visible = [column for column in self._column_order if self.column_visibility[column].get()]
        self.tree.configure(displaycolumns=visible)
        self._save_settings()
        return "break"

    def _displayed_column_at(self, x, y):
        if self.tree.identify_region(x, y) != "heading":
            return None
        display_id = self.tree.identify_column(x)
        try:
            index = int(display_id[1:]) - 1
            visible = [column for column in self._column_order
                       if self.column_visibility[column].get()]
            return visible[index] if 0 <= index < len(visible) else None
        except (ValueError, IndexError):
            return None

    def _displayed_column_bounds(self, index):
        display_id = f"#{index + 1}"
        matches = [x for x in range(self.tree.winfo_width())
                   if self.tree.identify_column(x) == display_id]
        return (matches[0], matches[-1] + 1) if matches else None

    def _open_focused_row(self, event):
        """Double-click on a chart row: open the focused row's song page.

        Only a cell opens the page — a heading, the empty space below the
        rows, and the separators do not. The focused row is the one opened,
        never selection()[0]: with a multi-selection, the double-click
        opens the focused row's song and leaves the selection untouched.
        """
        if self.tree.identify_region(event.x, event.y) != "cell":
            return
        self._invoke_open_row()

    def _open_focused_row_key(self, _event=None):
        """Enter on a focused row: open that row's song page.

        The focused row is the criterion, not the mouse position — the
        pointer may be anywhere when Enter is pressed.
        """
        self._invoke_open_row()

    def _invoke_open_row(self):
        """Call on_open_row with the focused row, if there is one.

        The focused item must be visible, not merely owned (Proposal
        0021, D4): a detached row keeps its stored binding, so without
        the gate Enter on a filter-hidden row would open it. The
        detach step normally relocates focus first; the gate is the
        defense for any path that did not.
        """
        if self._on_open_row is None:
            return
        focused = self.tree.focus()
        if not focused or focused in self._tree_item_detached:
            return
        row = self._tree_item_rows.get(focused)
        if row is not None:
            self._on_open_row(row)

    def reset_table_state(self):
        """Empty the tree and clear the table's saved diff state together.

        The timing driver's reset (Proposal 0021, §4.4): deleting the
        items without clearing the maps leaves the diff thinking every
        row is already showing, so the next refresh skips every insert.
        Detached items are not children, so they are deleted from the
        owned set, not from get_children() — a reset through
        get_children() alone would orphan them invisibly while the
        maps are cleared. The tint tracker and the focus go with them,
        so no stale tag or focused row survives the reset.
        """
        self.tree.delete(*self._tree_item_rows)
        self._tree_item_rows.clear()
        self._tree_item_order.clear()
        self._tree_item_display.clear()
        self._tree_item_detached.clear()
        self._tree_tint.reset()
        self.tree.focus("")

    def _detach_item(self, item, selected_items):
        """Detach one owned item: it leaves the tree but stays owned.

        (Proposal 0021, D4.) The selection and the tint are synced
        here, explicitly — detaching fires no <<TreeviewSelect>> event,
        so the tracker would never hear about it otherwise, and the
        item stays addressable, so a stale white tag would survive
        until it is reattached. The key leaves the order list in
        _apply_diff's one-pass rebuild, not here: removing it per item
        is O(n) per key, the cost the rebuild exists to avoid.
        """
        if item in selected_items:
            self.tree.selection_remove(item)
            selected_items.discard(item)
        self._tree_tint.forget(item)
        self.tree.detach(item)
        self._tree_item_detached.add(item)

    def _select_all_rows(self, _event=None):
        """Ctrl+A in the table (issue #36): select every displayed row.

        The tree's contents are the filtered set, so selecting all of
        get_children() selects exactly what is shown. The selection
        event then updates the selected-row tint like any other
        selection change. Bound on the tree, not the root, so Ctrl+A
        in the search box or a path entry keeps its text meaning."""
        self.tree.selection_set(self.tree.get_children())

    def _shift_sort_click(self, event):
        if not event.state & 0x0001 or self.tree.identify_region(event.x, event.y) != "heading":
            return
        column = self._displayed_column_at(event.x, event.y)
        if column is not None:
            self.sort_by(column, additive=True)
            return "break"

    def sort_by(self, column, additive=False):
        keys = list(self._sort_keys)
        existing_index = next((index for index, (name, _) in enumerate(keys) if name == column), None)
        if additive:
            if existing_index is None:
                keys.append((column, False))
            else:
                name, descending = keys[existing_index]
                keys[existing_index] = (name, not descending)
        else:
            if existing_index == 0:
                name, descending = keys[0]
                keys[0] = (name, not descending)
            else:
                keys = [(column, False)]
        self._sort_keys = keys
        # A sort changes order, not data, so no tuple is rebuilt
        # except the forced ones (Proposal 0022).
        self.refresh_table(preserve_selection=True, changed_keys=set())
        self._save_settings()

    def clear_sort(self):
        """Clear the sort back to load order (Proposal 0024).

        A no-op when already unsorted, so the View-menu item needs no
        enabled/disabled state and a redundant clear does not redraw
        the distribution chart for no reason.
        """
        if not self._sort_keys:
            return
        self._sort_keys = []
        if self._is_active is not None and not self._is_active():
            # The table is hidden (the tree view is active): the sort
            # state is saved, and the refresh waits until the table
            # is visible again — a refresh now would rewrite the
            # shared footer in chart wording over the tree's song
            # wording, and re-render a table nobody sees.
            self._save_settings()
            return
        # A sort changes order, not data, so no tuple is rebuilt
        # except the forced ones (Proposal 0022).
        self.refresh_table(preserve_selection=True, changed_keys=set())
        self._save_settings()

    def _update_sort_headings(self):
        priorities = {
            column: (index, descending)
            for index, (column, descending) in enumerate(self._sort_keys, 1)}
        for column in HEADERS:
            if column in priorities:
                index, descending = priorities[column]
                marker = "↓" if descending else "↑"
                heading = f"{column} {marker}{index}"
            else:
                heading = column
            self.tree.heading(column, text=heading)

    def cancel_pending_refresh(self):
        """Stop a refresh already running in batches.

        A refresh that streams rows in through after() callbacks stops
        only when _render_generation changes, and a new refresh is the
        only thing that changes it — so a refresh that started before
        the table was hidden keeps running, and its last batch
        overwrites the footer with the table's older count (Greptile
        P2 on #298). Hiding the table bumps the generation, so the
        pending batches return at once; the table refreshes normally
        when it returns (the view switch calls refresh_table).
        """
        self._render_generation += 1

    def display_rows(self):
        """The rows the table shows, in display order (issue #263).

        The filter's rows, in the table's current sort order — the
        same order refresh_table renders. A read-only view of the
        order: it touches neither the tree nor the selection, so the
        song page's Previous/Next can walk the table without reading
        the Treeview back, and later callers (multi-select, theme 6
        recommendations) can share it.
        """
        return self.sorted_rows(self._filter.filter_rows())

    def sorted_rows(self, rows):
        """Rows in the table's current sort order (Proposal 0035).

        The sort display_rows renders, extracted so the course
        builder's playlist expansion orders wildcard songs and a
        song's charts by the same table sort; the two orders cannot
        drift because there is one implementation. Read-only: the
        input list is not mutated.
        """
        visible = list(rows)
        for column, descending in reversed(self._sort_keys):
            present = [row for row in visible if row.get(column) not in (None, "")]
            missing = [row for row in visible if row.get(column) in (None, "")]
            if column in NUMERIC_COLUMNS:
                present.sort(key=lambda row: number(str(row.get(column))), reverse=descending)
            elif column == "Difficulty":
                present.sort(
                    key=lambda row: difficulty_sort_key(row.get(column, "")),
                    reverse=descending)
            elif column == "BPM":
                present.sort(key=bpm_sort_key, reverse=descending)
            elif column in ("Grade", "Machine Grade"):
                present.sort(
                    key=lambda row: grade_sort_key(row.get(column, "")),
                    reverse=descending)
            else:
                present.sort(
                    key=lambda row: str(row.get(column, "")).casefold(),
                    reverse=descending)
            visible = present + missing
        return visible

    def refresh_table(self, preserve_selection=False, changed_keys=None):
        """Rebuild the tree from the filter's rows, by diff (Proposal 0019).

        changed_keys says which chart keys changed since the last
        refresh (Proposal 0022): the update loop rebuilds a display
        tuple only for those keys, plus the forced set. None means
        unknown — rebuild every tuple, exactly as before — and is the
        safe default for any caller that cannot say what changed. An
        empty set means nothing changed. Callers that know: a sync
        passes the set merge_scores reports; a sort passes an empty
        set; the filter subscription decides from rows_replaced (see
        refresh_on_filter_change). A set also means membership is
        unchanged (Proposal 0021, D2): only a load can remove a song
        from the library, so only a load (None) builds the library
        key-to-row dict the diff uses to tell a detach from a delete.
        """
        # One key cache for the whole refresh (see _chart_key): the diff
        # asks for the same row's key a dozen times, and the cache is
        # what keeps that to one tuple build per row dict.
        key_cache = {}
        # Selection is carried by chart key, not by item id (Proposal
        # 0019, step 3): the loader builds fresh row dicts on a load, so
        # id(row) cannot survive a refresh that replaces the list.
        selected_keys = set()
        if preserve_selection:
            selected_keys = {
                _chart_key(row, key_cache)
                for item in self.tree.selection()
                if (row := self._tree_item_rows.get(item)) is not None
            }
        self._render_generation += 1
        generation = self._render_generation
        self._update_sort_headings()
        visible = self.display_rows()
        if not self._tree_item_rows:
            # The table owns nothing (first load, or the last refresh
            # emptied it): a full insert, streaming in through the
            # existing batched inserter. This is an ownership-empty
            # test, not a "tree empty" test — a table that owns only
            # detached items has something to reattach, so it takes
            # the diff path below (Proposal 0021, §4.1). The selection
            # bridges by key back to the row ids the inserter keeps.
            selected_rows = {
                id(row) for row in visible
                if _chart_key(row, key_cache) in selected_keys
            }
            self._tree_tint.reset()
            # The first build uses the larger first-build budget
            # (issue #310): the UI is not interactive yet, so there
            # is nothing to keep responsive. The table stays visible
            # while it streams in — hiding it measured no better than
            # the budget alone on Tk 9.0 (PR #313 review), and the
            # blank area was not worth the restore hazards.
            self._insert_batch(visible, 0, generation, selected_rows,
                               key_cache,
                               budget=FIRST_BUILD_BUDGET_SECONDS)
        else:
            self._apply_diff(visible, generation, selected_keys, key_cache,
                             changed_keys)
        self._show_rows(visible)
        if self._on_display_changed is not None:
            self._on_display_changed()

    def refresh_on_filter_change(self):
        """The filter's subscribed refresh (Proposal 0022, §4.4).

        The subscription carries both filter edits and loads, so it
        cannot always pass the empty set: a load replaces the rows
        (set_rows), and its fresh dicts may carry new values for
        unchanged keys, so that refresh rebuilds every tuple
        (changed_keys=None); a filter edit only changes visibility,
        so nothing is rebuilt except the forced items. Does nothing
        when the flat table is not the active view (the tree view is),
        so the table does not rebuild while hidden (Proposal 0025) —
        but a load still clears the paused table's selection first,
        so Build course cannot queue charts from the old library
        through the stale selection. A load while active needs no
        clearing here: the rebuild drops the selection itself.
        """
        if self._is_active is not None and not self._is_active():
            if self._filter.rows_replaced():
                self.clear_selection()
            return
        if self._filter.rows_replaced():
            self.refresh_table(changed_keys=None)
        else:
            self.refresh_table(changed_keys=set())

    def clear_selection(self):
        """Empty the table's selection (and its tint and focus).

        A load calls this even while the table is paused: the rows
        the selection points at belong to the old library, and the
        rebuild that would drop them does not run while hidden.
        """
        selection = self.tree.selection()
        if selection:
            self.tree.selection_remove(*selection)
        self._tree_tint.reset()
        self.tree.focus("")

    def _apply_diff(self, visible, generation, selected_keys,
                    key_cache=None, changed_keys=None):
        """Make the tree show `visible` by changing only what differs
        from what is already showing (Proposal 0019, step 2).

        Deletes and in-place value updates run synchronously here — they
        are cheap Tcl calls. Inserts and moves run in time-boxed batches
        through _apply_diff_batch, reusing _insert_batch's shape. The
        count label and the tint reset land when the last batch does.

        A row that leaves the visible set is detached, not deleted,
        when its key is still in the library (Proposal 0021, D2): the
        item stays owned, keeps its row and display tuple, and the
        batch walk reattaches it when it comes back. Only a load can
        remove a song from the library, so the library key-to-row dict
        is built only when changed_keys is None; a sort, a sync, or a
        filter edit passes a set, and on those refreshes every leaving
        item is detached. Every loop below that reads the survivors
        splits visible-owned from detached-owned: the tree-side
        collision scan, the selection sync, the update loop, and the
        order rebuild all take visible-owned items only.
        """

        new_keys = set()
        new_by_key = {}
        colliding_songs = set()
        for row in visible:
            key = _chart_key(row, key_cache)
            if key in new_keys:
                # Two rows share one key in this song: never guess which
                # is which — the song's rows are re-inserted as a block.
                colliding_songs.add(key[0])
            new_keys.add(key)
            new_by_key.setdefault(key, row)
        # The library membership check (Proposal 0021, D2): only a load
        # builds the key-to-row dict, and it rebinds detached items to
        # their current row dicts on the spot. On any other refresh the
        # dict stays None, meaning membership is unchanged and every
        # leaving item is detached. The build runs before the detach
        # arm below, so it rebinds only items already detached — an
        # item detached by this refresh keeps its old row dict until
        # the batch walk rebinds it at the recompute (§4.3).
        library_by_key = None
        if changed_keys is None:
            library_by_key = {}
            for row in self._filter.library_rows():
                library_by_key.setdefault(_chart_key(row, key_cache), row)
            for item in list(self._tree_item_detached):
                row = self._tree_item_rows.get(item)
                if row is not None:
                    current = library_by_key.get(
                        _chart_key(row, key_cache))
                    if current is not None:
                        self._tree_item_rows[item] = current
        # A key the current tree holds twice is a collision too: the
        # previous refresh re-inserted that song as a block, so both of
        # its items share the key, and neither may be matched. Only
        # visible-owned items count here (Proposal 0021, D8): two
        # hidden rows sharing a key must not keep their song colliding
        # and delete the song's visible rows.
        seen_keys = set()
        for item, row in self._tree_item_rows.items():
            if item in self._tree_item_detached:
                continue
            key = _chart_key(row, key_cache)
            if key in seen_keys:
                colliding_songs.add(key[0])
            seen_keys.add(key)
        selected_items = set(self.tree.selection())
        for item, row in list(self._tree_item_rows.items()):
            key = _chart_key(row, key_cache)
            if key[0] in colliding_songs:
                # A colliding song is deleted as a block, detached or
                # not (Proposal 0021, D8): its rows are re-inserted
                # fresh by the walk.
                self.tree.delete(item)
                del self._tree_item_rows[item]
                del self._tree_item_display[item]
                self._tree_item_detached.discard(item)
                selected_items.discard(item)
            elif key not in new_keys:
                if (library_by_key is not None
                        and key not in library_by_key):
                    # A load, and the song is gone from the library:
                    # a true deletion, not a detach.
                    self.tree.delete(item)
                    del self._tree_item_rows[item]
                    del self._tree_item_display[item]
                    self._tree_item_detached.discard(item)
                    selected_items.discard(item)
                elif item not in self._tree_item_detached:
                    self._detach_item(item, selected_items)
                # Else already detached and still hidden: a no-op —
                # it is not re-detached, and its key is already out
                # of the order list.
        # Focus follows the detach (Proposal 0021, D4): if the focused
        # row was hidden, focus moves to the first visible row, or
        # clears when none is showing. Once, after the loop, not per
        # item — a per-item relocation would chase a moving neighbour
        # through a large detach block. _invoke_open_row is gated on
        # visibility as well, so a stale focus can never open a
        # hidden row.
        focused = self.tree.focus()
        if focused and focused in self._tree_item_detached:
            children = self.tree.get_children()
            self.tree.focus(children[0] if children else "")
        # The order list is rebuilt in one pass from the survivors,
        # never edited item by item: removing each deleted key from the
        # list is O(n) per key, so a narrow that drops 31,591 rows
        # spends 10 s on list.remove alone (§6: the same operation in
        # isolation took 10.53 s, the rebuild 0.003 s). The survivors
        # keep their relative order, and a key a deleted item shared
        # with a survivor cannot occur — a colliding song is deleted
        # as a block — so filtering on the survivor keys is exact.
        # Two key sets pin the trigger's terms (Proposal 0021, §4.2):
        # owned keys are every item in _tree_item_rows, detached or
        # visible; attached keys are the visible-owned items only. The
        # order list is visible-only, so the rebuild filters on
        # attached keys — a detached item stays in _tree_item_rows, so
        # its key would otherwise remain in the list. Detaching
        # removes the key from the order list here, in this one pass,
        # not per item in the detach step.
        owned_keys = {_chart_key(row, key_cache)
                      for row in self._tree_item_rows.values()}
        attached_keys = {_chart_key(row, key_cache)
                         for item, row in self._tree_item_rows.items()
                         if item not in self._tree_item_detached}
        detached_keys = {_chart_key(row, key_cache)
                         for item, row in self._tree_item_rows.items()
                         if item in self._tree_item_detached}
        self._tree_item_order = [key for key in self._tree_item_order
                                 if key in attached_keys]
        # Selection first, so the tags the update below writes already
        # agree with the selection the tree shows. Visible-owned items
        # only (Proposal 0021, D4): selection_add on a detached item
        # does not raise and may set the selected bit invisibly, so a
        # detached iid must never reach it.
        for item, row in self._tree_item_rows.items():
            if item in self._tree_item_detached:
                continue
            key = _chart_key(row, key_cache)
            if key in selected_keys and item not in selected_items:
                self.tree.selection_add(item)
                selected_items.add(item)
                self._tree_tint.note_selected(item)
            elif key not in selected_keys and item in selected_items:
                self.tree.selection_remove(item)
                selected_items.discard(item)
        # What changed comes from the caller, not from a comparison
        # (Proposal 0022): merge_scores re-derives score fields in
        # place, so on a sync the old and new dicts are the same objects
        # and a dict comparison would see no change — and rebuilding
        # every tuple to compare is the cost this removes. changed_keys
        # says which keys changed (None: unknown, rebuild all). The
        # surviving item still takes the new row dict: on a load the
        # filter's rows are fresh dicts, and the song page and the
        # course builder read their row back through _tree_item_rows.
        # The saved tuple does not know about the white tag on_select
        # writes directly onto the tree item (PR #271 Lane A, finding
        # 1): an unchanged refresh would leave a stale selected_row tag
        # behind, so force a rewrite of every item the tint tracker or
        # the selection touches, even when its saved tuple matches.
        forced = set(self._tree_tint.items) | selected_items
        # Visible-owned items only: new_by_key holds only the new
        # visible rows, so a detached item's key raises KeyError here.
        # A detached item keeps its saved display tuple until it is
        # reattached, when its tuple is recomputed and its row binding
        # is refreshed (§4.3).
        for item, row in list(self._tree_item_rows.items()):
            if item in self._tree_item_detached:
                continue
            key = _chart_key(row, key_cache)
            row = new_by_key[key]
            self._tree_item_rows[item] = row
            if (changed_keys is None or key in changed_keys
                    or item in forced):
                shown = _display_tuple(row, key in selected_keys)
                if shown != self._tree_item_display.get(item) or item in forced:
                    self.tree.item(item, values=shown[0], tags=shown[1])
                    self._tree_item_display[item] = shown
        key_to_item = {
            _chart_key(row, key_cache): item
            for item, row in self._tree_item_rows.items()
        }
        # The reorder plan (PR #271 Lane A, finding 2, and the §6
        # widen): per-item tree.index/tree.move and insert-at-index
        # are O(n^2), so a large placement goes through one
        # set_children call instead. Displaced counts the attached
        # survivors out of place against the order they should appear
        # in; inserts counts the visible rows the walk must add; and
        # reattaches counts the visible rows whose key is owned but
        # detached (Proposal 0021, §4.2). The trigger is total
        # placements, not displaced rows alone: a filter widen inserts
        # thousands of rows while displacing no survivor, so a
        # displaced-only trigger never fires for it — and the widen is
        # where the insert arm is slowest. A pure reattach widen has
        # inserts = 0 and, under an unchanged sort, displaced = 0, so
        # without the reattaches term it would fall through to
        # per-item moves at full scale. The walk also needs to know
        # whether there is anything to place at all, so a refresh with
        # nothing to insert, move, or reattach does not show a
        # "Loading …" progress count (the owner's smoke check). The
        # counts are taken after the delete loop, so a colliding
        # song's detached items (deleted as a block, D8) count as
        # inserts, not reattaches.
        target_order = [_chart_key(row, key_cache) for row in visible
                        if _chart_key(row, key_cache) in attached_keys]
        displaced = sum(1 for a, b in zip(self._tree_item_order,
                                          target_order) if a != b)
        inserts = sum(1 for row in visible
                      if _chart_key(row, key_cache) not in owned_keys)
        reattaches = sum(1 for row in visible
                         if _chart_key(row, key_cache) in detached_keys)
        large_reorder = (displaced + inserts + reattaches
                         > SET_CHILDREN_PLACEMENT_THRESHOLD)
        show_progress = inserts > 0 or displaced > 0 or reattaches > 0
        placed = [] if large_reorder else None
        self._apply_diff_batch(visible, 0, generation, selected_keys,
                               key_to_item, selected_items,
                               colliding_songs, large_reorder, placed,
                               show_progress, key_cache)

    def _apply_diff_batch(self, visible, start, generation, selected_keys,
                          key_to_item, selected_items, colliding_songs,
                          large_reorder, placed, show_progress,
                          key_cache=None):
        """Insert the new rows and move the reordered ones, in time-boxed
        batches under the same deadline and rescheduling as _insert_batch.
        Deletes and in-place updates already ran synchronously in
        _apply_diff, so this walk only places rows: for each position in
        `visible` order it leaves the item that is already there, moves
        the item that belongs there, reattaches the item that is
        detached there, or inserts a fresh one. The reattach branch is
        checked before the move branch, and never reads tree.index: a
        detached item's index() is a misleading 0 (Proposal 0021,
        §4.3). On a large restore the deferred arm makes no tree call
        per reattached item — the subset discard and the order
        assignment land with the final set_children. On a large
        placement the walk skips the per-item
        moves and the per-item inserts at index — both are O(position)
        in Tk — and collects the items in visible order instead,
        appending new rows at the end; the last batch reorders the
        whole level with one set_children call. The order list mirrors
        the tree throughout the walk (a new row is appended to both),
        so a refresh that supersedes a half-finished walk still reads
        a true tree order.
        """

        if generation != self._render_generation:
            return
        deadline = time.perf_counter() + ROW_INSERT_BUDGET_SECONDS
        index = start
        while index < len(visible):
            row = visible[index]
            key = _chart_key(row, key_cache)
            if key[0] in colliding_songs or key not in key_to_item:
                # The tag and the selection agree by construction
                # (Greptile P2, retrigger 2026-11-23): the tag is
                # key-based, the selection is item-based and drops
                # colliding keys, so a colliding key that kept its
                # key-based tag would stay white although unselected.
                selected = (key in selected_keys
                            and key[0] not in colliding_songs)
                values, tags = _display_tuple(row, selected)
                if large_reorder:
                    # A new row goes to the end, not to its index:
                    # insert-at-index costs time proportional to the
                    # position (§6: 160 µs/row at 20,000 rows against
                    # 5 µs/row at "end"), and the single set_children
                    # at the end puts it in its place. The order list
                    # mirrors the tree, so the key is appended.
                    item = self.tree.insert("", "end", values=values,
                                            tags=tags)
                    self._tree_item_order.append(key)
                    placed.append(item)
                else:
                    item = self.tree.insert("", index, values=values,
                                            tags=tags)
                    self._tree_item_order.insert(index, key)
                self._tree_item_rows[item] = row
                self._tree_item_display[item] = (values, tags)
                if key not in colliding_songs:
                    key_to_item[key] = item
                # Selection is carried by exact item, never expanded
                # across a colliding key (Greptile P1 #2, PR #271 Lane B):
                # a block re-insert destroys the selected item's identity,
                # and positional matching is forbidden, so the selection
                # drops for that key instead of landing on every row that
                # shares it. A unique key keeps its item through a sort
                # or sync, so the one-row choice survives there.
                if selected:
                    self.tree.selection_add(item)
                    selected_items.add(item)
                    self._tree_tint.note_selected(item)
            elif key_to_item[key] in self._tree_item_detached:
                # Reattach (Proposal 0021, §4.3): the key is owned but
                # its item is detached, so the move branch below must
                # never see it — that branch reads the item's position
                # with tree.index, and a detached item's index() is a
                # misleading 0, so its pop would remove the wrong key
                # and corrupt the order list. The tuple is recomputed
                # from the row at this position and the item is
                # re-bound to it at the same moment; the saved tuple
                # is written only on a difference, and updated at the
                # moment of each write, so it always equals what the
                # widget holds. The rebind rides with the recompute
                # because the stored binding can be stale: an item
                # detached during a load keeps its old row dict, and
                # the open path reads the stored binding.
                item = key_to_item[key]
                shown = _display_tuple(row, key in selected_keys)
                self._tree_item_rows[item] = row
                if shown != self._tree_item_display.get(item):
                    self.tree.item(item, values=shown[0], tags=shown[1])
                    self._tree_item_display[item] = shown
                if large_reorder:
                    # Deferred arm (Proposal 0021, D5): no tree call
                    # per item and no flag change — the item joins
                    # placed, and the subset discard and the order
                    # assignment land with the final set_children
                    # below.
                    placed.append(item)
                else:
                    # Small restore: move to its index now.
                    self._tree_item_detached.discard(item)
                    self.tree.move(item, "", index)
                    self._tree_item_order.insert(index, key)
            elif (index >= len(self._tree_item_order)
                    or self._tree_item_order[index] != key):
                item = key_to_item[key]
                if large_reorder:
                    placed.append(item)
                else:
                    current = self.tree.index(item)
                    self.tree.move(item, "", index)
                    self._tree_item_order.pop(current)
                    self._tree_item_order.insert(index, key)
            elif large_reorder:
                placed.append(key_to_item[key])
            index += 1
            if time.perf_counter() >= deadline:
                break
        if index < len(visible):
            if show_progress:
                self.count_label.set(f"Loading {index:,} of {len(visible):,} charts…")
            self._parent.after(1, lambda: self._apply_diff_batch(
                visible, index, generation, selected_keys, key_to_item,
                selected_items, colliding_songs, large_reorder, placed,
                show_progress, key_cache))
        else:
            if large_reorder:
                self.tree.set_children("", *placed)
                self._tree_item_order = [
                    _chart_key(row, key_cache) for row in visible]
                # The subset discard lands here, with the order
                # assignment, in the same synchronous step as the
                # set_children — a cancelled walk never reaches this,
                # so no item is ever marked visible while still
                # detached. The reattached items are exactly the
                # detached ones in placed; the stored rebind is not
                # part of this step, it already happened per item at
                # the recompute above.
                self._tree_item_detached.difference_update(
                    item for item in placed
                    if item in self._tree_item_detached)
            self._set_final_count(visible)
            # Reset to the tree's current selection, not the walk's
            # start-of-walk snapshot: a row selected mid-walk (issue
            # #284) is in the tree's selection and carries the tag, so
            # resetting to the snapshot would drop it from the tracker
            # while the tag stays — and a later deselect would never
            # clear the tag, leaving the visible row white while
            # unselected. The current selection is the ground truth
            # for which rows carry the tag.
            self._tree_tint.reset(self.tree.selection())

    def _set_final_count(self, rows):
        """The count label's settled text, once a refresh has landed.

        The invalid-search hint and the playlist hint (Proposal
        0034: unresolved entries, or a playlist that could not be
        read, while playlist picks are active) ride along; with
        neither, the label is exactly the count.
        """
        total = len(self._filter.library_rows())
        count_text = f"{len(rows):,} charts shown · {total:,} total"
        hint = self._filter.search_hint()
        if hint:
            count_text += f" — {hint}"
        playlist_hint = self._filter.playlist_hint()
        if playlist_hint:
            count_text += f" · {playlist_hint}"
        self.count_label.set(count_text)

    def _insert_batch(self, rows, start, generation, selected_rows=None,
                      key_cache=None, budget=None):
        if generation != self._render_generation:
            # A first-build insert cancelled mid-stream (a new refresh
            # bumped the generation): stop, and let the newer refresh
            # own the table from here.
            return
        # None means the module default, re-read each batch: a caller
        # that passes a budget threads it through the whole insert, so
        # the first build keeps its larger budget past the first batch.
        # (The lambda below passes the original argument, not the
        # resolved value, so a None still re-reads the module global
        # on the next batch — the batching tests patch it between
        # batches and rely on that.)
        effective = ROW_INSERT_BUDGET_SECONDS if budget is None else budget
        selected_rows = selected_rows or set()
        # Insert for a short time budget rather than a fixed count: fast
        # machines finish in fewer, fuller batches; slow ones stay responsive.
        # At least one row always goes in, so the loop cannot stall.
        deadline = time.perf_counter() + effective
        stop = start
        while stop < len(rows):
            row = rows[stop]
            keep_selected = id(row) in selected_rows
            values, tags = _display_tuple(row, keep_selected)
            item = self.tree.insert("", "end", values=values, tags=tags)
            self._tree_item_rows[item] = row
            self._tree_item_order.append(_chart_key(row, key_cache))
            self._tree_item_display[item] = (values, tags)
            if keep_selected:
                self.tree.selection_add(item)
                self._tree_tint.note_selected(item)
            stop += 1
            if time.perf_counter() >= deadline:
                break
        if stop < len(rows):
            self.count_label.set(f"Loading {stop:,} of {len(rows):,} charts…")
            self._parent.after(1, lambda: self._insert_batch(
                rows, stop, generation, selected_rows, key_cache, budget))
        else:
            # The count label is set by _insert_batch: a progress count while rows
            # are still streaming in, the final totals once the last batch lands.
            self._set_final_count(rows)

    def selected_rows(self):
        """The chart rows currently selected in the main table (for the course builder)."""
        return [row for item in self.tree.selection()
                if (row := self._tree_item_rows.get(item)) is not None]

    def library_rows(self):
        """Every chart row in the loaded library (for the course builder's ambiguity check).

        Read through the filter, which is the single holder of the rows
        inside the UI (option C): there is no second copy to keep in step.
        """
        return self._filter.library_rows()
