"""The pack and series tree view (Proposal 0025, stage 2).

LibraryTree owns the tree the pack/series view shows: series parent
rows expand to pack rows, which expand to song rows. The tree is a
separate widget subscribing to the filter — the flat table's
diff/detach/key-cache machinery is chart-keyed, so the tree is not a
mode of LibraryTable — and the flat table does not refresh while the
tree is active.

The tree reads its rows through the filter (like the table) and its
pack data through a callable the app supplies (the app re-reads the
Pack.ini data on a load and on view open, Proposal 0025 D8). It sends
the filtered chart rows to the distribution panel through the same
show_rows push the table uses, so the panel stays live in tree mode.
A song row hands the song page the chart rows for that song, and
Previous/Next in tree mode moves by song in the tree's order (the
ordered-songs seam in library_packs).

Tests: tests/test_library_tree.py (live-Tk) and the headless
structure tests in tests/test_library_packs.py.
"""

import tkinter as tk
from tkinter import ttk

from itgmania_library import library_packs as packs
from itgmania_library.library_geometry import scale_pixels

__all__ = ["LibraryTree"]

# The tree's columns: the pack folder name (a pack row's secondary
# label; blank on series and song rows), and the distinct-song count
# (series and pack rows; blank on song rows). The label itself lives
# in the tree (#0) column, headed "Name" — it is not repeated in a
# Name column.
_COLUMNS = ("Folder", "Songs")

# The labels for the two synthetic groups (group_packs carries them
# as "" and None).
_NO_SERIES_LABEL = "No series"
_SERIES_UNKNOWN_LABEL = "Series unknown"



class LibraryTree:
    """The pack/series Treeview, its rows, and its selection.

    parent: the tree frame, for the Treeview.
    library_filter: the LibraryFilter component, for filter_rows and
        the change notification the tree subscribes to.
    dpi_scale: the display scale factor.
    pack_data: a zero-argument callable returning the current pack →
        PackInfo mapping (the app re-reads it on a load and on view
        open). A pack missing from the mapping is treated as "Series
        unknown".
    show_rows: a callable the tree invokes with the visible (filtered)
        chart rows after each refresh, so the Distribution Panel keeps
        receiving its push.
    on_open_song: a callable the tree invokes with the chart rows for
        a song when the user double-clicks a song row or presses Enter
        on it, so the app can open that song's page. None (the
        default) means the gestures do nothing.
    is_active: a zero-argument callable returning True when the tree
        view is the active view. When it returns False the subscribed
        refresh does nothing, so the tree does not rebuild while
        hidden. None (the default) means always active.
    count_label: the footer label the tree writes its settled count
        to, in the table's text shape (LibraryTable._set_final_count).
        None (the default) means the tree writes no count — the table
        is the only writer then, and the footer sits at "0 charts"
        after a load in tree mode.

    The tree groups by song, not by chart row: a song row is the song,
    and the chart detail stays on the flat table and the song page.
    Songs inside a pack sort by the game's title rule (Title/Subtitle
    as the approximation — the cache keeps no transliterated fields),
    and the tree's order is the game's composite sort key, with
    case-variant series grouped by runs (library_packs).
    """

    def __init__(self, parent, library_filter, dpi_scale, pack_data,
                 show_rows, on_open_song=None, is_active=None,
                 count_label=None):
        self._parent = parent
        self._filter = library_filter
        self._dpi_scale = dpi_scale
        self._pack_data = pack_data
        self._show_rows = show_rows
        self._on_open_song = on_open_song
        self._is_active = is_active
        self._count_label = count_label
        self._song_rows = {}
        self._build_tree()

    def _build_tree(self):
        """Create the Treeview in the parent frame.

        The Treeview takes the frame (expanding), with its
        scrollbar.
        """
        container = tk.Frame(self._parent)
        container.pack(side="left", fill="both", expand=True)
        self.tree = ttk.Treeview(
            container, columns=_COLUMNS, show="tree headings")
        self.tree.heading("#0", text="Name")
        for column in _COLUMNS:
            self.tree.heading(column, text=column)
        self.tree.column("#0", width=scale_pixels(280, self._dpi_scale))
        self.tree.column("Folder", width=scale_pixels(160, self._dpi_scale))
        self.tree.column("Songs", width=scale_pixels(60, self._dpi_scale),
                         anchor="e")
        vs = ttk.Scrollbar(container, orient="vertical",
                           command=self.tree.yview)
        self.tree.configure(yscrollcommand=vs.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        vs.grid(row=0, column=1, sticky="ns")
        container.grid_rowconfigure(0, weight=1)
        container.grid_columnconfigure(0, weight=1)
        self.tree.bind("<Double-Button-1>", self._open_focused_song,
                       add="+")
        self.tree.bind("<Return>", self._open_focused_song_key, add="+")

    def refresh_on_filter_change(self):
        """The filter's subscribed refresh.

        Rebuilds the tree from the filtered rows and the current pack
        data, and pushes the filtered chart rows to the distribution
        panel. Does nothing when the tree view is not the active view.
        """
        if self._is_active is not None and not self._is_active():
            return
        self.refresh_tree()

    def refresh_tree(self):
        """Rebuild the tree from the filtered rows and pack data."""
        rows = self._filter.filter_rows()
        pack_data = self._pack_data() or {}
        self._rebuild(rows, pack_data)
        self._set_final_count(pack_data)
        self._show_rows(rows)

    def _set_final_count(self, pack_data):
        """The footer label's settled text, once a refresh has landed.

        The tree's rows are songs, so the footer counts distinct
        songs: the shown count is the songs the rebuild displayed,
        the total is the songs in the whole library, in the table's
        text shape, plus the invalid-search hint when there is one.
        The tree is the writer in tree mode — the table's refresh is
        gated off there — so without this the footer sits at "0 charts"
        after a load in tree mode.
        """
        if self._count_label is None:
            return
        shown = len(self._song_rows)
        total = len(packs.ordered_songs(
            self._filter.library_rows(), pack_data))
        count_text = f"{shown:,} songs shown · {total:,} total"
        hint = self._filter.search_hint()
        if hint:
            count_text += f" — {hint}"
        self._count_label.set(count_text)

    def _rebuild(self, rows, pack_data):
        """Replace the tree's rows with the filtered rows' hierarchy."""
        for item in self.tree.get_children():
            self.tree.delete(item)
        self._song_rows = {}
        if not rows:
            return
        pack_names = {row.get("Pack") or "" for row in rows}
        infos = []
        for name in sorted(pack_names):
            info = pack_data.get(name)
            if info is None:
                info = packs.PackInfo(pack=name, display_title=name,
                                      sort_title=name)
            infos.append(info)
        groups = packs.group_packs(infos)
        entries = packs.ordered_songs(rows, pack_data)
        songs_by_pack = {}
        for entry in entries:
            songs_by_pack.setdefault(entry.pack, []).append(entry)
        for group in groups:
            series_label = self._series_label(group.series)
            series_count = sum(
                len(songs_by_pack.get(info.pack, ()))
                for info in group.packs)
            series_id = self.tree.insert(
                "", "end", text=series_label,
                values=("", series_count))
            for info in group.packs:
                pack_label = self._pack_label(info)
                pack_songs = songs_by_pack.get(info.pack, ())
                pack_id = self.tree.insert(
                    series_id, "end", text=pack_label,
                    values=(info.pack, len(pack_songs)))
                for entry in pack_songs:
                    song_label = self._song_label(entry.rows)
                    song_id = self.tree.insert(
                        pack_id, "end", text=song_label,
                        values=("", ""))
                    self._song_rows[song_id] = list(entry.rows)

    @staticmethod
    def _series_label(series):
        """A series group's label: the Series text, or the synthetic
        label for the no-series and unknown buckets."""
        if series is None:
            return _SERIES_UNKNOWN_LABEL
        if series == "":
            return _NO_SERIES_LABEL
        return series

    @staticmethod
    def _pack_label(info):
        """A pack row's label: its DisplayTitle, with the Pack.ini-
        ignored hint when its Pack.ini is present but lacks a valid
        Version= (Proposal 0025 §4)."""
        label = info.display_title or info.pack
        if info.pack_ini_ignored:
            label += " (Pack.ini ignored)"
        return label

    @staticmethod
    def _song_label(rows):
        """A song row's label: its Title, with the Subtitle after an
        em dash when one is present."""
        first = rows[0] if rows else {}
        title = first.get("Title") or ""
        subtitle = first.get("Subtitle") or ""
        if subtitle:
            return f"{title} — {subtitle}"
        return title

    def _open_focused_song(self, event=None):
        """Open the focused song row's page on double-click.

        Only a row opens the page — a heading, the empty space below
        the rows, and the separators do not (the flat table's rule,
        library_table.py). The label lives in the tree (#0) column,
        which Tk reports as the "tree" region, and the data columns
        report "cell", so both open the page. Without the guard a
        double-click on a heading or blank space reopens whatever
        song is focused. An eventless call (no mouse position) opens
        the focused row.
        """
        if event is not None and \
                self.tree.identify_region(event.x, event.y) not in (
                    "tree", "cell"):
            return
        focused = self.tree.focus()
        self._open_song(focused)

    def _open_focused_song_key(self, event=None):
        """Open the focused song row's page on Enter.

        The focused row is the criterion, not the mouse position — the
        pointer may be anywhere when Enter is pressed — so there is no
        region guard here (the flat table's rule, library_table.py).
        """
        focused = self.tree.focus()
        self._open_song(focused)

    def _open_song(self, item_id):
        """Open the song page for a song row's chart rows.

        Only song rows open a page: series and pack rows are not
        songs, so activating one does nothing. The focused row is the
        one opened, never selection()[0], so a multi-selection is left
        untouched (the table's rule, library_table.py).
        """
        if self._on_open_song is None:
            return
        rows = self._song_rows.get(item_id)
        if rows:
            self._on_open_song(rows)
