"""The Build-a-course dialog: queue charts and save or append .CRS files.

Tk-side companion to the course helpers in library_course.py. The component
owns its dialog and queue; everything it needs from the main window arrives
through its constructor.
"""

from __future__ import annotations

import re
try:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
except ImportError:
    tk = None
    filedialog = None
    messagebox = None
    ttk = None

from itgmania_library import row_tints
from itgmania_library import theme
from itgmania_library.library_course import (
    course_append_bytes,
    course_song_lines,
    expand_playlist,
    find_ambiguous_course_entries,
    format_new_course,
    mixed_chart_types,
    validate_course_fields,
    validate_queue,
)
from itgmania_library.library_format import format_duration, number
from itgmania_library.library_geometry import (
    scale_pixels,
)
from itgmania_library.window_placement import WindowPlacement

# A bulk add (filtered rows or a playlist expansion) confirms before
# appending more than this many charts in one operation, so one
# misclick cannot queue an unfiltered library (Proposal 0035). The
# count is this operation's append, not the queue's resulting total:
# 100 adds unprompted, 101 prompts.
BULK_ADD_CONFIRM_THRESHOLD = 100

# How many unresolved playlist lines the status report lists before
# "and N more" (Proposal 0035); the ambiguity save dialog caps its
# listing the same way.
REPORT_LIST_LIMIT = 20


class CourseBuilder:
    """The course-builder dialog and its chart queue.

    parent:         the main window (the dialog's parent)
    status:         the main window's status variable (set on save/append)
    button_factory: makes a themed button (LibraryApp._button)
    selected_rows:  callable returning the main table's selected chart rows
    library_rows:   callable returning every chart row in the loaded library
                    (the save-time ambiguity check compares the queue against it)

    The Proposal 0035 inputs are keyword-only, optional callables
    evaluated at click time (the builder is constructed before the
    filter and table exist); a missing input disables its button
    rather than removing it, so the layout never shifts:
    filtered_rows:      () -> filtered rows in table order (Add filtered)
    playlist_names:     () -> the loaded profile's playlist names
    playlist_records:   (name) -> ordered records, () absent, None unreadable
    chart_picks:        () -> (type_picks, difficulty_picks) from the filter
    chart_choices:      () -> (types, difficulties) for the ask dialog
    display_order_rows: () -> every library row in table sort order
    """

    # The display scale factor (1.0 at 100% DPI): bare instances in tests
    # have no window to measure, so they read canonical units as-is.
    _dpi_scale = 1.0

    def __init__(self, parent, status, button_factory, selected_rows, library_rows,
                 saved_geometry=None, report_geometry=None, dpi_scale=1.0, *,
                 filtered_rows=None, playlist_names=None, playlist_records=None,
                 chart_picks=None, chart_choices=None, display_order_rows=None):
        self.parent = parent
        self._status = status
        self._button = button_factory
        self._selected_rows = selected_rows
        self._library_rows = library_rows
        self._filtered_rows = filtered_rows
        self._playlist_names = playlist_names
        self._playlist_records = playlist_records
        self._chart_picks = chart_picks
        self._chart_choices = chart_choices
        self._display_order_rows = display_order_rows
        # Window geometry memory (issue #25, proposal 0003, proposal 0016): the
        # geometry to restore on open, and the callback that receives a new one
        # when the owner has moved or resized the window. Both are optional;
        # without them the window opens centered at the theme default and
        # reports nothing. The placement owns the saved value.
        self._placement = WindowPlacement(
            parent, dpi_scale, saved_geometry, report_geometry,
            min_size=theme.COURSE_BUILDER_MIN_SIZE)
        # The display scale factor (issue #51): 1.0 at 100% DPI, 1.5 at
        # 150%. Geometry and pixel sizes are stored in canonical 100%
        # units and scaled to physical pixels on open.
        self._dpi_scale = dpi_scale
        self.window = None
        self.entries: list[dict] = []
        self._last_removal = None  # [(index, row), ...] of the latest removal, for Undo remove (issue #85)
        self.title_var = None
        self.tree = None
        self.count_var = None
        # The dialog's own status line and validation preview
        # (Proposal 0035), built in open_dialog; the report text
        # persists until the next add replaces it.
        self._dialog_status_var = None
        self._status_text = None
        self._status_scroll = None
        self._status_width = None
        self._preview_labels = []
        self._buttons = {}
        self._move_menu = None
        # The tint exists from construction so selection bookkeeping never meets
        # None (issue #92); open_dialog replaces it with one bound to the queue tree.
        self._tint = row_tints.SelectedRowTint(None)

    def _geometry_for_open(self):
        """The geometry string to open the dialog with (issue #25).

        The remembered geometry when it is still on screen, otherwise the
        theme default centered over the main window (Proposal 0016).
        """
        return self._placement.geometry_for_open(theme.COURSE_BUILDER_GEOMETRY)

    def open_dialog(self):
        if self.window is not None and self.window.winfo_exists():
            self.window.lift()
            self.window.focus_force()
            return

        window = tk.Toplevel(self.parent)
        self.window = window
        window.title("Build a course")
        window.geometry(self._geometry_for_open())
        window.minsize(scale_pixels(theme.COURSE_BUILDER_MIN_SIZE[0], self._dpi_scale),
                          scale_pixels(theme.COURSE_BUILDER_MIN_SIZE[1], self._dpi_scale))
        window.configure(bg=theme.BG_WINDOW)
        window.transient(self.parent)
        self.entries: list[dict] = []
        self._last_removal = None  # a reopened window starts a fresh queue, with nothing to undo

        side_pad = scale_pixels(12, self._dpi_scale)
        tk.Label(window, text="Build a new course", fg=theme.TEXT_TITLE,
                 bg=theme.BG_WINDOW, font=theme.FONT_COURSE_TITLE).pack(
                     anchor="w", padx=side_pad,
                     pady=(scale_pixels(4, self._dpi_scale),
                           scale_pixels(2, self._dpi_scale)))
        tk.Label(window,
                 text="Select charts in the library, then add them "
                      "here and arrange the course order.",
                 fg=theme.TEXT_MUTED, bg=theme.BG_WINDOW,
                 font=theme.FONT_BODY).pack(
                     anchor="w", padx=side_pad,
                     pady=(0, scale_pixels(2, self._dpi_scale)))

        title_row = tk.Frame(window, bg=theme.BG_WINDOW, padx=scale_pixels(18, self._dpi_scale))
        title_row.pack(fill="x", pady=(0, scale_pixels(2, self._dpi_scale)))
        tk.Label(title_row, text="Course title", width=13, anchor="w", fg=theme.TEXT_FIELD_LABEL, bg=theme.BG_WINDOW,
                 font=theme.FONT_BODY).pack(side="left")
        self.title_var = tk.StringVar()
        tk.Entry(title_row, textvariable=self.title_var, bg=theme.BG_INPUT, fg=theme.TEXT_PRIMARY,
                 insertbackground=theme.CURSOR, relief="flat", font=theme.FONT_ENTRY_LARGE,
                 highlightthickness=scale_pixels(1, self._dpi_scale), highlightbackground=theme.BORDER, highlightcolor=theme.ACCENT).pack(
                     side="left", fill="x", expand=True)

        # The queue and everything under it (Proposal 0035). The
        # controls, preview and status line pack from the bottom
        # BEFORE the queue, so at the 700x440 minimum the queue
        # shrinks and every control keeps its requested size —
        # packing the queue first is what used to lose the buttons
        # at minimum size. Pack order from the bottom: status line,
        # preview, row 2, row 1, then the expanding queue last, so
        # row 1 ends up above row 2 and both above the preview.
        queue_frame = tk.Frame(window, bg=theme.BG_WINDOW)
        columns = ("Pack", "Title", "Type", "Difficulty", "Meter", "Time")
        self.tree = ttk.Treeview(queue_frame, columns=columns, show="headings", selectmode="extended")
        widths = {"Pack": 180, "Title": 300, "Type": 130, "Difficulty": 120, "Meter": 80, "Time": 80}
        for column in columns:
            self.tree.heading(column, text=column)
            self.tree.column(column, width=scale_pixels(widths[column], self._dpi_scale), minwidth=scale_pixels(65, self._dpi_scale), stretch=column == "Title",
                                    anchor="w" if column in ("Pack", "Title") else "center")
        queue_scroll = ttk.Scrollbar(queue_frame, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=queue_scroll.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        queue_scroll.grid(row=0, column=1, sticky="ns")
        queue_frame.grid_rowconfigure(0, weight=1)
        queue_frame.grid_columnconfigure(0, weight=1)
        # Difficulty tints and the white selected-row tag, shared with the song table (row_tints).
        row_tints.configure_tree_tags(self.tree)
        self._tint = row_tints.SelectedRowTint(self.tree)  # a new tree starts with no rows selected
        self.tree.bind("<<TreeviewSelect>>", self._tint.on_select)
        # The Remove button has keyboard equivalents while the queue has focus.
        self.tree.bind("<Delete>", self._remove_on_key)
        self.tree.bind("<BackSpace>", self._remove_on_key)
        # So does Undo remove. Tk names the key "z" or "Z" depending on Caps Lock (and Shift),
        # so both are bound; without the second, Ctrl+Z does nothing while Caps Lock is on.
        self.tree.bind("<Control-z>", self._undo_on_key)
        self.tree.bind("<Control-Z>", self._undo_on_key)

        gap = scale_pixels(6, self._dpi_scale)
        self._buttons = {}

        def make_button(parent, text, command, primary=False, enabled=True):
            button = self._button(parent, text, command, primary=primary)
            if not enabled:
                button.configure(state="disabled")
            self._buttons[text] = button
            return button

        # Row 1: the three add sources, then the save actions.
        row1 = tk.Frame(window, bg=theme.BG_WINDOW, padx=side_pad,
                        pady=scale_pixels(1, self._dpi_scale))
        make_button(row1, "Add selected charts", self.add_selected,
                    primary=True).pack(side="left")
        make_button(row1, "Add filtered", self.add_filtered,
                    enabled=self._filtered_rows is not None).pack(
                        side="left", padx=(gap, 0))
        playlist_ready = all(callback is not None for callback in (
            self._playlist_names, self._playlist_records,
            self._chart_picks, self._chart_choices,
            self._display_order_rows))
        make_button(row1, "Add playlist…", self.add_playlist,
                    enabled=playlist_ready).pack(side="left", padx=(gap, 0))
        make_button(row1, "Append to .CRS…",
                    self.append_to_existing).pack(
                        side="right", padx=(0, gap))
        make_button(row1, "Save new .CRS…", self.save_new,
                    primary=True).pack(side="right")

        # Row 2: queue editing. Move to top/bottom live in a menu:
        # as two buttons the row measured wider than the minimum
        # window (Proposal 0035).
        row2 = tk.Frame(window, bg=theme.BG_WINDOW, padx=side_pad,
                        pady=scale_pixels(1, self._dpi_scale))
        make_button(row2, "Remove", self.remove_entries).pack(side="left")
        make_button(row2, "Undo remove", self.undo_remove).pack(
            side="left", padx=(gap, 0))
        make_button(row2, "Duplicate", self.duplicate_entries).pack(
            side="left", padx=(gap, 0))
        make_button(row2, "Move up", lambda: self.move_entry(-1)).pack(
            side="left", padx=(gap, 0))
        make_button(row2, "Move down", lambda: self.move_entry(1)).pack(
            side="left", padx=(gap, 0))
        self._move_menu = tk.Menu(window, tearoff=0)
        self._move_menu.add_command(
            label="Move to top", command=lambda: self.move_to_end(True))
        self._move_menu.add_command(
            label="Move to bottom",
            command=lambda: self.move_to_end(False))
        make_button(row2, "Move to ▾", self._popup_move_menu).pack(
            side="left", padx=(gap, 0))
        make_button(row2, "Clear", self.clear_queue).pack(
            side="left", padx=(gap, 0))

        # The validation preview: the summary line plus issue lines,
        # capped at four lines total and reserving that full height
        # whether or not every line is used, so the queue does not
        # jump as issues come and go (Proposal 0035).
        preview = tk.Frame(window, bg=theme.BG_WINDOW, padx=side_pad)
        self.count_var = tk.StringVar(value="0 charts · 0:00 total")
        summary = tk.Label(preview, textvariable=self.count_var,
                           fg=theme.TEXT_MUTED, bg=theme.BG_WINDOW,
                           font=theme.FONT_SMALL, anchor="w")
        summary.pack(fill="x")
        self._preview_labels = []
        for _ in range(3):
            label = tk.Label(preview, text="", fg=theme.TEXT_MUTED,
                             bg=theme.BG_WINDOW, font=theme.FONT_SMALL,
                             anchor="w")
            label.pack(fill="x")
            self._preview_labels.append(label)

        # The dialog's own status report: add reports land here, where
        # the builder cannot cover them, not in the main window's
        # status variable and not in a message box (Proposal 0035).
        # A read-only text box capped at three lines with a scrollbar:
        # a long "Not matched" list scrolls inside it instead of
        # growing until it pushes the add/save buttons off the
        # minimum-size window (PR #390 panel).
        self._dialog_status_var = tk.StringVar(value="")
        status_frame = tk.Frame(window, bg=theme.BG_WINDOW)
        status_text = tk.Text(
            status_frame, height=1, wrap="word",
            fg=theme.TEXT_MUTED, bg=theme.BG_WINDOW,
            font=theme.FONT_SMALL, relief="flat", borderwidth=0,
            highlightthickness=0, padx=0, pady=0,
            insertwidth=0, takefocus=0)
        status_scroll = ttk.Scrollbar(
            status_frame, orient="vertical", command=status_text.yview)
        status_text.configure(yscrollcommand=status_scroll.set,
                              state="disabled")
        # Pack the text and place the scrollbar over a reserved
        # gutter: sharing a grid row let the scrollbar's requested
        # height centre and clip the text inside the capped frame
        # (PR #390 Revision 1 panel). The gutter stays reserved
        # when the scrollbar is hidden, so wrapping does not
        # change as it comes and goes.
        status_text.pack(
            fill="x", padx=(0, scale_pixels(18, self._dpi_scale)))
        self._status_text = status_text
        self._status_scroll = status_scroll
        self._status_frame = status_frame
        self._status_width = None
        # A report set in a wide window wraps to fewer lines than
        # the same report narrowed; recount when the width moves.
        status_text.bind("<Configure>", self._status_resized)

        status_frame.pack(side="bottom", fill="x", padx=side_pad,
                          pady=(0, scale_pixels(4, self._dpi_scale)))
        preview.pack(side="bottom", fill="x")
        row2.pack(side="bottom", fill="x")
        row1.pack(side="bottom", fill="x")
        queue_frame.pack(fill="both", expand=True, padx=side_pad)

        def _close(_event=None):
            # Reopening this window starts an empty queue, so closing with charts queued loses them.
            queued = len(self.entries)
            if queued and not messagebox.askyesno(
                    "Discard course queue?",
                    f"Closing this window discards the {queued} queued chart(s). Close anyway?",
                    parent=window):
                return "break"
            self.save_window_geometry()
            window.destroy()
            return "break"

        window.bind("<Escape>", _close)
        window.protocol("WM_DELETE_WINDOW", _close)  # the X button gets the same discard prompt as Escape
        # A new window does not always take keyboard focus by itself (seen on Windows);
        # without this, Escape would go to the main window instead of closing this one.
        window.focus_force()
        self._placement.record_opening(window)

        self._refresh_preview()  # the preview shows even with an empty queue
        self.add_selected()

    def on_library_reloaded(self):
        """Ask what to do with the queue after the main window loads a fresh library.

        The queued rows came from the previous library, so if it changed they may
        no longer match what a save would suggest. The owner's choice (issue #82,
        option 1) is to ask here, at reload time; agreeing clears the queue so it
        can be rebuilt from the new library. Called by LibraryApp after a load;
        does nothing unless the dialog is open. With an empty queue there is
        nothing to ask about, but a removal remembered for Undo remove still holds
        rows from the previous library, so it is forgotten here.
        """
        if self.window is None or not self.window.winfo_exists():
            return
        if not self.entries:
            self._last_removal = None  # no prompt, but undo must not bring back previous-library rows
            self.refresh_queue()
            return
        queued = len(self.entries)
        if messagebox.askyesno(
                "Library reloaded",
                f"The library was reloaded while a course is being built. The {queued} queued "
                "chart(s) came from the previous library and may no longer match it.\n\n"
                "Clear the queue so it can be rebuilt from the reloaded library?",
                parent=self.window):
            self.entries = []
            self._last_removal = None  # the remembered removal belonged to the cleared queue
            self.refresh_queue()
        else:
            # Keeping the queue still refreshes (Proposal 0035), so
            # entries the reload made stale show in the preview at
            # once, with the selection preserved; the remembered
            # removal stays undoable, as before.
            selected = [int(item) for item in self.tree.selection()]
            self.refresh_queue(selected)

    def confirm_discard_for_app_exit(self):
        """Ask whether quitting the app may discard the queue (issue #87).

        The main window calls this on its single exit path: destroying the
        root would tear this dialog down without running its own close
        prompt, so the discard decision has to be asked for here, where the
        queue lives. Returns True when quitting may proceed — the dialog is
        closed, the queue is empty, or the user agrees to discard it.
        """
        if self.window is None or not self.window.winfo_exists() or not self.entries:
            return True
        queued = len(self.entries)
        return messagebox.askyesno(
            "Discard course queue?",
            f"Quitting the app discards the {queued} queued chart(s). Quit anyway?",
            parent=self.window)

    def save_window_geometry(self):
        """Remember the dialog's place if the owner moved or resized it (issue #25).

        Called when the dialog closes and when the app exits with the dialog
        open. A dialog closed where it opened records nothing, so it
        re-centers over the main window next time (Proposal 0016); the rule
        is WindowPlacement.save's. Does nothing when the dialog is closed,
        and nothing while the window is minimized or maximized.
        """
        self._placement.save(self.window)

    def add_selected(self):
        added = 0
        for row in self._selected_rows():
            self.entries.append(row)
            added += 1
        if added:
            self._last_removal = None  # the queue changed, so the remembered positions no longer apply
            self.refresh_queue()

    def _append_rows(self, rows):
        """Append rows once, forgetting the remembered removal."""
        if rows:
            self.entries.extend(rows)
            self._last_removal = None  # the queue changed, so positions no longer apply
        self.refresh_queue()

    def _confirm_bulk_add(self, count, description):
        """Confirm a bulk append above the threshold (Proposal 0035)."""
        if count <= BULK_ADD_CONFIRM_THRESHOLD:
            return True
        return messagebox.askyesno(
            "Add many charts?", description, parent=self.window)

    def add_filtered(self):
        """Append the filtered rows in table order (Proposal 0035)."""
        if self._filtered_rows is None:
            return
        rows = list(self._filtered_rows())
        if not rows:
            self._set_dialog_status(
                "Added 0 charts: no charts match the current filter.")
            return
        if not self._confirm_bulk_add(
                len(rows),
                f"Add {len(rows):,} filtered charts to the queue?"):
            self._set_dialog_status("Added 0 charts (cancelled).")
            return
        self._append_rows(rows)
        self._set_dialog_status(
            f"Added {len(rows)} filtered chart(s) to the queue.")

    def add_playlist(self):
        """Pick a playlist and add its songs in file order (Proposal 0035)."""
        if any(callback is None for callback in (
                self._playlist_names, self._playlist_records,
                self._chart_picks, self._chart_choices,
                self._display_order_rows)):
            return
        names = list(self._playlist_names())
        if not names:
            self._set_dialog_status(
                "Added 0 charts: the loaded profile has no playlists.")
            return
        self._pick_playlist(names, self._add_playlist_named)

    def _pick_playlist(self, names, on_pick):
        """A small dialog listing playlist names; on_pick(name) on choice."""
        dialog = tk.Toplevel(self.window)
        dialog.title("Add playlist")
        dialog.configure(bg=theme.BG_WINDOW)
        dialog.transient(self.window)
        tk.Label(dialog, text="Add which playlist?",
                 fg=theme.TEXT_PRIMARY, bg=theme.BG_WINDOW,
                 font=theme.FONT_BODY).pack(
                     anchor="w", padx=scale_pixels(18, self._dpi_scale),
                     pady=(scale_pixels(14, self._dpi_scale),
                           scale_pixels(8, self._dpi_scale)))
        listbox = tk.Listbox(
            dialog, bg=theme.BG_INPUT, fg=theme.TEXT_PRIMARY,
            font=theme.FONT_BODY, relief="flat",
            highlightthickness=scale_pixels(1, self._dpi_scale),
            highlightbackground=theme.BORDER,
            selectbackground=theme.SELECTION_BG,
            height=min(len(names), 12), exportselection=False)
        for name in names:
            listbox.insert("end", name)
        listbox.selection_set(0)
        listbox.pack(fill="both", expand=True,
                     padx=scale_pixels(18, self._dpi_scale))
        buttons = tk.Frame(dialog, bg=theme.BG_WINDOW,
                           padx=scale_pixels(18, self._dpi_scale),
                           pady=scale_pixels(12, self._dpi_scale))
        buttons.pack(fill="x")

        def choose(_event=None):
            selection = listbox.curselection()
            if not selection:
                return
            name = names[selection[0]]
            dialog.destroy()
            on_pick(name)

        self._button(buttons, "Cancel", dialog.destroy).pack(side="right")
        self._button(buttons, "Add", choose, primary=True).pack(
            side="right", padx=(0, scale_pixels(8, self._dpi_scale)))
        listbox.bind("<Double-Button-1>", choose)
        dialog.bind("<Escape>", lambda _event: dialog.destroy())
        # Modal while open: a second click on Add playlist... must
        # not stack a second picker behind this one.
        dialog.grab_set()
        dialog.focus_force()
        listbox.focus_set()

    def _add_playlist_named(self, name):
        """Resolve the chart choice, then expand and add (Proposal 0035).

        Both pick sets non-empty: used as-is, no dialog. Either
        empty: ask once for the empty dimension(s) only. The asked
        choice is for this add only and never writes back into the
        filter picks.
        """
        records = self._playlist_records(name)
        if records is None:
            self._set_dialog_status(
                f"Added 0 charts from {name}: the playlist file "
                "could not be read.")
            return
        type_picks, difficulty_picks = self._chart_picks()
        type_picks = frozenset(type_picks)
        difficulty_picks = frozenset(difficulty_picks)
        if type_picks and difficulty_picks:
            self._expand_and_add(name, records, type_picks, difficulty_picks)
        else:
            self._ask_chart_choice(
                type_picks, difficulty_picks,
                lambda types, difficulties: self._expand_and_add(
                    name, records, types, difficulties))

    def _ask_chart_choice(self, type_picks, difficulty_picks, on_choice):
        """Ask for each empty dimension: single choice plus Any.

        on_choice(type_picks, difficulty_picks) receives the
        resolved pick sets — a one-element set, or empty for Any —
        for this add only. Cancelling adds nothing.
        """
        types, difficulties = self._chart_choices()
        dialog = tk.Toplevel(self.window)
        dialog.title("Choose charts")
        dialog.configure(bg=theme.BG_WINDOW)
        dialog.transient(self.window)
        tk.Label(dialog,
                 text="No Type/Difficulty filter is set for every "
                      "dimension. Which charts should each song "
                      "contribute?",
                 fg=theme.TEXT_PRIMARY, bg=theme.BG_WINDOW,
                 font=theme.FONT_BODY, justify="left",
                 wraplength=scale_pixels(360, self._dpi_scale)).pack(
                     anchor="w", padx=scale_pixels(18, self._dpi_scale),
                     pady=(scale_pixels(14, self._dpi_scale),
                           scale_pixels(10, self._dpi_scale)))
        variables = {}
        for label, picks, choices in (
                ("Type", type_picks, types),
                ("Difficulty", difficulty_picks, difficulties)):
            if picks:
                continue
            row = tk.Frame(dialog, bg=theme.BG_WINDOW,
                           padx=scale_pixels(18, self._dpi_scale))
            row.pack(fill="x", pady=(0, scale_pixels(8, self._dpi_scale)))
            tk.Label(row, text=label, width=13, anchor="w",
                     fg=theme.TEXT_FIELD_LABEL, bg=theme.BG_WINDOW,
                     font=theme.FONT_BODY).pack(side="left")
            variable = tk.StringVar(value="Any")
            variables[label] = variable
            ttk.Combobox(row, textvariable=variable,
                         values=["Any", *choices], state="readonly",
                         font=theme.FONT_BODY).pack(
                             side="left", fill="x", expand=True)
        buttons = tk.Frame(dialog, bg=theme.BG_WINDOW,
                           padx=scale_pixels(18, self._dpi_scale),
                           pady=scale_pixels(12, self._dpi_scale))
        buttons.pack(fill="x")

        def choose():
            resolved = {}
            for label, picks in (("Type", type_picks),
                                 ("Difficulty", difficulty_picks)):
                if picks:
                    resolved[label] = picks
                else:
                    value = variables[label].get()
                    resolved[label] = (frozenset() if value == "Any"
                                       else frozenset({value}))
            dialog.destroy()
            on_choice(resolved["Type"], resolved["Difficulty"])

        self._button(buttons, "Cancel", dialog.destroy).pack(side="right")
        self._button(buttons, "Add", choose, primary=True).pack(
            side="right", padx=(0, scale_pixels(8, self._dpi_scale)))
        dialog.bind("<Escape>", lambda _event: dialog.destroy())
        dialog.grab_set()
        dialog.focus_force()

    def _expand_and_add(self, name, records, type_picks, difficulty_picks):
        """Expand, confirm if large, append once, report (Proposal 0035).

        The atomic sequence: declining the confirmation appends
        nothing, and the report always states Added N — including
        zero — with unresolved raw lines listed after it, capped.
        """
        rows, unresolved = expand_playlist(
            records, self._library_rows(), self._display_order_rows(),
            type_picks, difficulty_picks)
        description = f"Add {len(rows):,} charts from {name} to the queue?"
        if unresolved:
            description += (
                f"\n\n{len(unresolved)} playlist "
                f"entr{'y' if len(unresolved) == 1 else 'ies'} "
                "matched no chart and will be listed, not added.")
        if not self._confirm_bulk_add(len(rows), description):
            self._set_dialog_status(
                f"Added 0 charts from {name} (cancelled).")
            return
        self._append_rows(rows)
        report = f"Added {len(rows)} charts from {name}."
        if unresolved:
            listed = unresolved[:REPORT_LIST_LIMIT]
            report += ("\nNot matched: " + ", ".join(listed))
            if len(unresolved) > len(listed):
                report += f", and {len(unresolved) - len(listed)} more"
        self._set_dialog_status(report)

    def refresh_queue(self, selected_indices=None):
        selected_indices = selected_indices or []
        valid = [index for index in selected_indices if 0 <= index < len(self.entries)]
        if self.tree is not None:
            self.tree.delete(*self.tree.get_children())
            for index, row in enumerate(self.entries):
                self.tree.insert("", "end", iid=str(index), values=(
                    row.get("Pack", ""), row.get("Title", ""), row.get("Type", ""),
                    row.get("Difficulty", ""), row.get("Meter", ""),
                    format_duration(row.get("Time", 0)) if row.get("Time", "") != "" else "",
                ), tags=row_tints.row_tags(
                    row, index in valid))  # a kept selection is born white-tagged
            if valid:
                self.tree.selection_set(*(str(index) for index in valid))
                self.tree.focus(str(valid[0]))
                self.tree.see(str(valid[0]))
        self._refresh_preview()
        self._tint.reset(str(index) for index in valid)

    def _refresh_preview(self):
        """Recompute the summary line and validation preview (Proposal 0035).

        Runs inside refresh_queue, so every add/remove/move/clear
        and both reload branches update it. The preview is capped
        at four lines total — summary, at most two issue lines
        (blocking first, as validate_queue orders them), then
        "and N more issues" — in labels whose height is reserved
        whether or not they carry text.
        """
        total_seconds = sum(number(row.get("Time")) for row in self.entries)
        summary = (f"{len(self.entries)} charts · "
                   f"{format_duration(total_seconds)} total")
        meters = []
        for row in self.entries:
            try:
                meters.append(float(row.get("Meter")))
            except (TypeError, ValueError):
                pass  # a missing or unreadable meter is simply not counted
        if meters:
            def show(value):
                return str(int(value)) if float(value).is_integer() else str(value)
            low, high = min(meters), max(meters)
            summary += (f" · meter {show(low)}" if low == high
                        else f" · meters {show(low)}–{show(high)}")
        if self.count_var is not None:
            self.count_var.set(summary)
        labels = getattr(self, "_preview_labels", [])
        if not labels:
            return
        issues = validate_queue(self.entries, self._library_rows())
        lines = [(issue.message,
                  theme.TEXT_ERROR if issue.severity == "blocking"
                  else theme.TEXT_MUTED)
                 for issue in issues[:2]]
        if len(issues) > 2:
            lines.append((f"and {len(issues) - 2} more issues",
                          theme.TEXT_MUTED))
        for index, label in enumerate(labels):
            text, color = (lines[index] if index < len(lines)
                           else ("", theme.TEXT_MUTED))
            label.configure(text=text, fg=color)

    def _set_dialog_status(self, text):
        """Put an add report in the dialog's capped status box."""
        if getattr(self, "_dialog_status_var", None) is not None:
            self._dialog_status_var.set(text)
        widget = getattr(self, "_status_text", None)
        if widget is None:
            return
        try:
            if not widget.winfo_exists():
                return
        except Exception:
            return
        widget.configure(state="normal")
        widget.delete("1.0", "end")
        widget.insert("1.0", text)
        widget.configure(state="disabled")
        widget.yview_moveto(0)
        # Height is fitted after idle so wrapping uses the box's
        # real width.
        widget.after_idle(self._fit_status_height)

    def _status_resized(self, event):
        """Refit the status box when its width changes.

        Height changes also fire <Configure>; only a width change
        can change the wrapped line count, so those are the only
        ones acted on — that also keeps the refit from looping.
        """
        if event.width == getattr(self, "_status_width", None):
            return
        self._status_width = event.width
        self._fit_status_height()

    def _fit_status_height(self):
        """Grow the status box to its report, capped at 3 lines.

        The rest scrolls, and the scrollbar shows only when there
        is something to scroll. displaylines counts the line
        breaks crossed, not the lines: one line is None, two
        lines is (1,) — hence the +1 (PR #390 Revision 1 panel).
        """
        widget = getattr(self, "_status_text", None)
        if widget is None:
            return
        try:
            if not widget.winfo_exists():
                return
            lines = widget.count("1.0", "end-1c", "displaylines")
            count = (lines[0] if isinstance(lines, tuple)
                     else lines or 0) + 1
            capped = max(1, min(3, count))
            if int(widget.cget("height")) != capped:
                widget.configure(height=capped)
            scroll = getattr(self, "_status_scroll", None)
            if scroll is not None:
                if count > capped:
                    scroll.place(relx=1.0, rely=0, relheight=1.0,
                                 anchor="ne")
                else:
                    scroll.place_forget()
        except Exception:
            pass

    def _remove_on_key(self, _event=None):
        self.remove_entries()
        return "break"

    def remove_entries(self):
        indices = sorted((int(item) for item in self.tree.selection()), reverse=True)
        if indices:
            # Remember the removal (ascending, with positions) so Undo remove can put the
            # entries back where they were; a new removal replaces the remembered one.
            self._last_removal = [(index, self.entries[index]) for index in reversed(indices)]
        for index in indices:
            del self.entries[index]
        if not indices:
            self.refresh_queue()
            return
        # Keep a selection where the removal happened, so repeated removals (the Remove
        # button or the Delete key) do not need a fresh click each time: the entry that
        # slid into the first removed slot, or the new last entry when the tail was
        # removed. An emptied queue selects nothing.
        keep = min(indices[-1], len(self.entries) - 1)
        self.refresh_queue([keep] if keep >= 0 else [])

    def _undo_on_key(self, _event=None):
        self.undo_remove()
        return "break"

    def undo_remove(self):
        """Put back the entries the last removal took out (issue #85, option A).

        Only the most recent removal is remembered, with its positions, and
        anything else that changes the queue — adding entries, moving them, a
        library reload clearing the queue, reopening the window — forgets it,
        because the stored positions would no longer mean the same thing. The
        restored entries come back selected, so the user sees what returned.
        """
        if not self._last_removal:
            return
        restored = []
        for index, row in self._last_removal:
            self.entries.insert(index, row)
            restored.append(index)
        self._last_removal = None
        self.refresh_queue(restored)

    def move_entry(self, direction):
        moving = {int(item) for item in self.tree.selection()}
        selected_before = sorted(moving)
        if direction < 0:
            for index in sorted(moving):
                if index > 0 and index - 1 not in moving:
                    self.entries[index - 1], self.entries[index] = (
                        self.entries[index], self.entries[index - 1])
                    moving.remove(index)
                    moving.add(index - 1)
        else:
            for index in sorted(moving, reverse=True):
                if index + 1 < len(self.entries) and index + 1 not in moving:
                    self.entries[index + 1], self.entries[index] = (
                        self.entries[index], self.entries[index + 1])
                    moving.remove(index)
                    moving.add(index + 1)
        if sorted(moving) != selected_before:
            self._last_removal = None  # entries moved, so the remembered positions no longer apply
        self.refresh_queue(sorted(moving))

    def _popup_move_menu(self):
        button = self._buttons["Move to ▾"]
        self._move_menu.tk_popup(
            button.winfo_rootx(),
            button.winfo_rooty() + button.winfo_height())

    def _selected_indices(self):
        return sorted(int(item) for item in self.tree.selection())

    def duplicate_entries(self):
        """Copy each selected entry in after its original (Proposal 0035).

        Multi-select order is preserved and the copies come back
        selected. No selection changes nothing and keeps the
        remembered removal.
        """
        selected = self._selected_indices()
        if not selected:
            return
        for index in reversed(selected):
            self.entries.insert(index + 1, dict(self.entries[index]))
        copies = [index + 1 + rank for rank, index in enumerate(selected)]
        self._last_removal = None  # the queue changed, so positions no longer apply
        self.refresh_queue(copies)

    def move_to_end(self, top):
        """Move the selected entries as a block to an end (Proposal 0035).

        Relative order is preserved and the selection follows.
        Already at the end (or no selection) is a no-op that keeps
        the remembered removal, as move_entry does.
        """
        selected = self._selected_indices()
        if not selected:
            return
        chosen = set(selected)
        block = [self.entries[index] for index in selected]
        rest = [row for index, row in enumerate(self.entries)
                if index not in chosen]
        moved = block + rest if top else rest + block
        if moved == self.entries:
            self.refresh_queue(selected)
            return
        self.entries = moved
        self._last_removal = None  # entries moved, so positions no longer apply
        start = 0 if top else len(rest)
        self.refresh_queue(list(range(start, start + len(block))))

    def clear_queue(self):
        """Empty the queue after confirming the count (Proposal 0035)."""
        if not self.entries:
            return
        queued = len(self.entries)
        if not messagebox.askyesno(
                "Clear course queue?",
                f"Remove all {queued} queued chart(s)?",
                parent=self.window):
            return
        self.entries = []
        self._last_removal = None  # the remembered removal belonged to the cleared queue
        self.refresh_queue()

    def validate(self, title=None):
        error = validate_course_fields(self.entries, title)
        if error:
            # One title for every validation error: the message says what is wrong, and this check runs for
            # both saving a new course and appending to one.
            messagebox.showerror("Course problem", error, parent=self.window)
            return False

        types = mixed_chart_types(self.entries)
        if len(types) > 1:
            description = (
                "This course contains multiple chart types:\n\n" + "\n".join(types) +
                "\n\nA .CRS entry stores the song and difficulty, not its specific chart type. "
                "ITGmania may resolve an entry to a different chart type when the course is played.\n\n"
                "Save the course anyway?"
            )
            if not messagebox.askyesno("Mixed chart types", description, parent=self.window):
                return False

        ambiguous = find_ambiguous_course_entries(self.entries, self._library_rows())
        if ambiguous:
            # Capped at 20 plus "and N more" (Proposal 0035): bulk
            # adds make a thousand-line listing reachable, with the
            # Yes/No buttons potentially off screen.
            listing = "\n".join(
                f"{row.get('Title', '')} — {row.get('Difficulty', '')}"
                for row in ambiguous[:REPORT_LIST_LIMIT])
            if len(ambiguous) > REPORT_LIST_LIMIT:
                listing += f"\nand {len(ambiguous) - REPORT_LIST_LIMIT} more"
            description = (
                "A .CRS entry stores the song and difficulty, not the chart type or which "
                "Edit chart. More than one chart in the library matches each of these "
                "entries, so the entry does not say which chart was picked:\n\n" + listing +
                "\n\nSave the course anyway?"
            )
            if not messagebox.askyesno("Ambiguous chart entries", description, parent=self.window):
                return False
        return True

    def save_new(self):
        title = self.title_var.get().strip()
        if not self.validate(title):
            return

        safe_name = re.sub(r'[<>:"/\\|?*]+', "_", title).strip(" .") or "Course"
        path = filedialog.asksaveasfilename(
            parent=self.window, title="Save new course", defaultextension=".crs",
            filetypes=[("ITGmania course files", "*.crs")], initialfile=safe_name + ".crs",
            confirmoverwrite=True,
        )
        if not path:
            return
        song_lines = course_song_lines(self.entries)
        body = format_new_course(title, song_lines)
        try:
            with open(path, "w", encoding="utf-8", newline="") as handle:
                handle.write(body)
        except OSError as exc:
            messagebox.showerror("Could not save course", str(exc), parent=self.window)
            return
        self._status.set(f"Saved course with {len(self.entries)} charts to {path}")
        messagebox.showinfo("Course saved", f"Saved {title} with {len(self.entries)} charts.\n\n{path}",
                            parent=self.window)

    def append_to_existing(self):
        if not self.validate():
            return
        path = filedialog.askopenfilename(
            parent=self.window, title="Choose course to append to",
            filetypes=[("ITGmania course files", "*.crs"), ("All files", "*.*")],
        )
        if not path:
            return

        try:
            with open(path, "rb") as handle:
                existing = handle.read()
        except (OSError, UnicodeError) as exc:
            messagebox.showerror("Could not read course", str(exc), parent=self.window)
            return
        try:
            addition = course_append_bytes(existing, course_song_lines(self.entries))
        except UnicodeError as exc:
            messagebox.showerror("Could not read course", f"The course could not be read as UTF-8.\n\n{exc}",
                                 parent=self.window)
            return
        except ValueError as exc:
            title = "Cannot append safely" if "ends with #" in str(exc) else "Not a readable course"
            messagebox.showwarning(title, str(exc), parent=self.window)
            return

        try:
            with open(path, "ab") as handle:
                handle.write(addition)
        except OSError as exc:
            messagebox.showerror("Could not append to course", str(exc), parent=self.window)
            return

        self._status.set(f"Appended {len(self.entries)} charts to {path}")
        messagebox.showinfo("Course updated", f"Appended {len(self.entries)} charts.\n\n{path}",
                            parent=self.window)
