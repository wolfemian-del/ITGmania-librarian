"""The pack and series tree view (Proposal 0025, stage 2) and its banner
detail strip (stage 3).

LibraryTree owns the tree the pack/series view shows: series parent
rows expand to pack rows, which expand to song rows, with the selected
series or pack's banner shown in a detail strip beside the tree. The
tree is a separate widget subscribing to the filter — the flat table's
diff/detach/key-cache machinery is chart-keyed, so the tree is not a
mode of LibraryTable — and the flat table does not refresh while the
tree is active.

The tree reads its rows through the filter (like the table) and its
pack data through a callable the app supplies (the app re-reads the
Pack.ini data on a load and on view open, Proposal 0025 D8). It sends
the filtered chart rows to the distribution panel through the same
show_rows push the table uses, so the panel stays live in tree mode.
A song row hands the song page the chart rows for that song. The
ordered-songs seam in library_packs gives the tree's song order, which
song-page Previous/Next will use once it lands (issue #263, theme 3).

The banner detail strip (BannerStrip) shows the selected row's banner
at its display size, with the pack's DisplayTitle and folder name and
its distinct-song count. It loads lazily on <<TreeviewSelect>>: a
cache hit displays at once, and a miss decodes off the UI thread, one
image at a time, through the shared ImageCache (library_images) — so
a large banner never blocks the window. A banner that resolves to a
folder or a non-image file shows a placeholder, not an image.

Tests: tests/test_library_tree.py (live-Tk) and the headless
structure tests in tests/test_library_packs.py.
"""

import queue
import threading
try:
    import tkinter as tk
    from tkinter import ttk
except ImportError:
    tk = None
    ttk = None

from itgmania_library import library_images as images
from itgmania_library import library_packs as packs
from itgmania_library.library_geometry import scale_pixels

__all__ = ["LibraryTree", "BannerStrip"]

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

# The banner detail strip's target box, in canonical 100% units: the
# banner's display size, capped at 700 px wide (the song page's cap,
# song_page.py _BANNER_MAX_WIDTH), and 700 px tall so a tall image
# fits too. The strip's width is the banner's display width, capped
# at the same 700 — and further capped so the tree keeps its minimum
# width of the frame (issue #303, _TREE_MIN_WIDTH below): at the
# 900-pixel minimum window a wide banner used to squeeze the tree
# until its columns collapsed to Tk's 20-pixel minimums.
_STRIP_MAX_WIDTH = 700
_STRIP_MAX_HEIGHT = 700
_STRIP_DEFAULT_WIDTH = 256
# The tree's minimum width, in canonical 100% units: the sum of the
# tree's column widths (280 + 160 + 60), so the tree keeps its
# columns at their configured widths. The strip's banner is capped
# so the tree keeps at least this much of the frame; with the
# distribution panel open at the 900-pixel minimum the frame is
# about 557, so the strip shrinks to about 57 there.
_TREE_MIN_WIDTH = 500
_NO_BANNER = "No banner"


class BannerStrip:
    """The banner detail strip beside the tree (Proposal 0025, D2).

    parent: the frame to build the strip in.
    dpi_scale: the display scale factor, sizing the target box.
    image_cache: the shared ImageCache (library_images), constructed
        with ImageTk.PhotoImage by the app; None means no images are
        loaded and every selection shows the placeholder.

    The strip shows the selected row's banner at its display size,
    with a title, a folder name, and a distinct-song count. show() is
    called with the banner path and the labels for the selected row;
    the text updates at once, and the banner loads lazily: a cache
    hit displays at once, and a miss decodes off the UI thread, one
    image at a time, and only the latest selection's image is ever
    displayed. The current image is kept referenced (self._image) so
    Tk does not drop it, and the cache is not a substitute for that.
    A banner path of None, or a file that does not decode, shows the
    placeholder.
    """

    def __init__(self, parent, dpi_scale, image_cache=None):
        self._parent = parent
        self._dpi_scale = dpi_scale
        self._cache = image_cache
        self._image = None
        self._generation = 0
        self._banner_path = None
        self._full_box = (scale_pixels(_STRIP_MAX_WIDTH, dpi_scale),
                          scale_pixels(_STRIP_MAX_HEIGHT, dpi_scale))
        # The box the current banner is displayed at: the full box,
        # capped so the tree keeps its minimum width (issue #303,
        # _display_box). It changes when the frame is resized.
        self._box = self._full_box
        # The tree's minimum width in display pixels: the column sum
        # by default, refined by LibraryTree once the tree and its
        # scrollbar exist (see set_tree_min_width).
        self._tree_min_width_px = scale_pixels(_TREE_MIN_WIDTH,
                                               dpi_scale)
        self._frame = tk.Frame(parent, bg="white")
        # padx, borderwidth and highlightthickness are 0: a Label's
        # default 1-pixel border would make the strip 2 pixels wider
        # than the banner, and the tree 2 pixels narrower than its
        # minimum (issue #303).
        label_opts = {"anchor": "w", "padx": 0, "borderwidth": 0,
                      "highlightthickness": 0}
        self._image_label = tk.Label(self._frame, text=_NO_BANNER,
                                     padx=0, borderwidth=0,
                                     highlightthickness=0)
        self._image_label.pack(fill="x")
        self._title_label = tk.Label(self._frame, **label_opts)
        self._title_label.pack(fill="x")
        self._folder_label = tk.Label(self._frame, **label_opts)
        self._folder_label.pack(fill="x")
        self._count_label = tk.Label(self._frame, **label_opts)
        self._count_label.pack(fill="x")
        self._frame.pack(side="right", fill="y")
        self._queue = queue.Queue()
        self._results = queue.Queue()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        self._parent.after(30, self._poll)
        # A narrower frame means a smaller banner (issue #303), so
        # the strip re-fits when the frame is resized.
        self._parent.bind("<Configure>", self._on_parent_resized,
                          add="+")
        # The labels, kept for tests (the labels are Mocks headlessly).
        self.title = ""
        self.folder = ""
        self.count = ""

    def show(self, banner_path, title, folder, count):
        """Show the banner and labels for the selected row."""
        self.title = title
        self.folder = folder
        self.count = count
        self._banner_path = banner_path
        self._title_label.configure(text=title)
        self._folder_label.configure(text=folder)
        self._count_label.configure(
            text=(f"{count} song" if count == 1 else f"{count} songs")
            if count != "" else "")
        self._generation += 1
        generation = self._generation
        if banner_path is None or self._cache is None:
            self._show_placeholder()
            return
        self._box = self._display_box()
        photo = self._cache.peek(banner_path, self._box)
        if photo is not None:
            self._display(photo)
            return
        # The frame is already at the display width while the decode
        # runs, so the tree does not jump when the photo arrives.
        self._show_placeholder(self._box[0])
        self._queue.put((generation, banner_path, self._box))

    def _run(self):
        """The decode worker: one image at a time, off the UI thread.

        Only the latest queued request matters, so the queue is
        drained before each decode, and a result for an older
        generation is ignored on arrival (see _on_decoded). The
        decoded image is handed back through a results queue the UI
        thread drains on a timer (see _poll) — Tk is not
        thread-safe, and calling `after` from a worker thread is
        silently dropped by some Tk builds (Tk 9.0), so the worker
        never touches Tk.
        """
        while True:
            generation, path, box = self._queue.get()
            while True:
                try:
                    generation, path, box = self._queue.get_nowait()
                except queue.Empty:
                    break
            # The key is captured before the decode, and travels
            # with the result to _on_decoded: if the file was
            # replaced while it decoded, put discards the stale
            # pixels instead of caching them under the new file's
            # key.
            try:
                key = images.image_cache_key(path, box)
                image = images.decode_image(path)
                resized = (images.resize_to_fit(image, box[0], box[1])
                           if image is not None else None)
            except Exception:
                # A decode that fails unexpectedly must not end the
                # worker thread: the placeholder stays, and the next
                # selection still decodes.
                resized = None
                key = None
            self._results.put((generation, path, box, resized, key))

    def _poll(self):
        """Drain decoded banners to the strip, on the UI thread.

        The worker hands results back through a queue (see _run),
        and this poll — scheduled on a 30 ms timer, the loader's
        pattern — delivers them. It runs for the life of the strip.
        """
        while True:
            try:
                generation, path, box, resized, key = self._results.get_nowait()
            except queue.Empty:
                break
            self._on_decoded(generation, path, box, resized, key)
        self._parent.after(30, self._poll)

    def _on_decoded(self, generation, path, box, resized, key=None):
        """Display a decoded banner, on the UI thread.

        A result for an older generation (a selection that has since
        moved on) is ignored. A None image means the file did not
        decode, so the placeholder stays. key is the cache key
        captured before the decode (see _run); put discards the
        result when the file changed in the meantime.
        """
        if generation != self._generation:
            return
        if resized is None:
            return
        photo = self._cache.put(path, box, resized, key)
        if photo is not None:
            self._display(photo)

    def clear(self):
        """Reset the strip to the placeholder.

        Called when the tree rebuilds: the rebuild deletes every
        row, so the selected pack may be gone, and the old banner,
        title, folder, and count must not linger. A decode still
        queued for the old selection must not display afterwards
        either — the generation bump makes _on_decoded ignore it.
        """
        self._generation += 1
        self._banner_path = None
        self.title = ""
        self.folder = ""
        self.count = ""
        self._title_label.configure(text="")
        self._folder_label.configure(text="")
        self._count_label.configure(text="")
        self._show_placeholder()

    def _display(self, photo):
        """Show a Tk image on the strip, keeping it referenced."""
        self._image = photo
        self._image_label.configure(image=photo, text="")
        self._set_text_width(self._photo_width(photo))

    def _show_placeholder(self, width=None):
        """Show the placeholder where there is no banner to show.

        width is the width the strip is showing at: the placeholder
        width by default, or the display box width while a banner is
        decoding (so the frame is already at the display width when
        the photo arrives). The image label wraps at the same width:
        its "No banner" text would otherwise request more than the
        cap at a narrow frame (issue #303, Revision 2).
        """
        self._image = None
        if width is None:
            width = self._placeholder_width()
        self._image_label.configure(image="", text=_NO_BANNER,
                                    wraplength=width)
        self._set_text_width(width)

    def _placeholder_width(self):
        """The text width with no banner: the default, capped so the
        strip keeps the tree's minimum width (issue #303)."""
        width = scale_pixels(_STRIP_DEFAULT_WIDTH, self._dpi_scale)
        available = self._available_width()
        if available is None:
            return width
        return min(width, max(1, available - self._tree_min_width()))

    def _display_box(self):
        """The box a banner is decoded and displayed at.

        The width is the banner's display width capped at 700, and
        further capped so the tree keeps its minimum width of the
        frame (issue #303): the strip's share shrinks instead of
        the tree. Before the parent is laid out its width reads 1,
        so the full box is the fallback — the first Configure event
        re-fits it (see _on_parent_resized).
        """
        width, height = self._full_box
        available = self._available_width()
        if available is None:
            return (width, height)
        capped = max(1, available - self._tree_min_width())
        return (min(width, capped), height)

    def _available_width(self):
        """The parent frame's width, or None before it is laid out.

        A frame that has not been laid out yet reports a width of 1,
        and a test double may not report a number at all — both read
        as "unknown", and the strip falls back to its full box.
        """
        try:
            width = self._parent.winfo_width()
        except Exception:
            return None
        if not isinstance(width, int) or width < 2:
            return None
        return width

    def _tree_min_width(self):
        """The tree's minimum width in display pixels."""
        return self._tree_min_width_px

    def set_tree_min_width(self, width):
        """Use a measured tree minimum instead of the column sum.

        LibraryTree calls this once the tree and its scrollbar
        exist: the container also holds the scrollbar and the
        Treeview's border, so the columns sit at their configured
        widths (issue #303, Revision 2). A value that is not a
        usable number (a test double) leaves the default in place.
        """
        if isinstance(width, int) and width > 0:
            self._tree_min_width_px = width

    def _on_parent_resized(self, event):
        """Re-fit the banner when the frame's width changes.

        The strip's display width is capped so the tree keeps its
        minimum width (issue #303), so a narrower frame means a
        smaller banner: re-queue the current banner at the new box.
        The generation bump makes a decode already in flight for
        the old box stale, so it never displays. A resize that
        leaves the box unchanged (a height-only change, or a width
        change inside the 700 cap) does nothing, and the current
        photo stays up while the new one decodes.
        """
        box = self._display_box()
        if box == self._box:
            return
        shrinking = box[0] < self._box[0]
        self._box = box
        if self._banner_path is None or self._cache is None:
            self._set_text_width(self._placeholder_width())
            return
        self._generation += 1
        photo = self._cache.peek(self._banner_path, box)
        if photo is not None:
            self._display(photo)
            return
        if shrinking:
            # Give up the old width at once: the old photo would
            # keep the strip wide until the new size decodes, and
            # a failed decode would leave it there indefinitely.
            # The placeholder sits at the new width meanwhile.
            self._show_placeholder(box[0])
        self._queue.put((self._generation, self._banner_path, box))

    def _set_text_width(self, width):
        """Wrap the strip's text at the banner's display width.

        The text labels have no width limit of their own, so a long
        DisplayTitle or folder name would widen the strip past the
        banner and squeeze the tree — at a 900-pixel window a very
        long title hid the tree entirely. Wrapping the text at the
        banner's width keeps the strip as wide as the banner.
        """
        self._title_label.configure(wraplength=width)
        self._folder_label.configure(wraplength=width)
        self._count_label.configure(wraplength=width)

    def _photo_width(self, photo):
        """The display width of a Tk photo, or the box width.

        A real PhotoImage reports its width; a test double (a plain
        string, or a Mock without a numeric width) does not, so the
        box width — the widest a banner can display — is the
        fallback. The lookup is best-effort: any failure falls back
        to the box width, which is always safe.
        """
        try:
            width = photo.width()
        except Exception:
            return self._box[0]
        return width if isinstance(width, int) else self._box[0]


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
    image_cache: the shared ImageCache (library_images) for the
        banner strip, constructed with ImageTk.PhotoImage by the app.
        None (the default) means the strip shows placeholders and no
        banner is ever loaded.

    The tree groups by song, not by chart row: a song row is the song,
    and the chart detail stays on the flat table and the song page.
    Songs inside a pack sort by the game's title rule (Title/Subtitle
    as the approximation — the cache keeps no transliterated fields),
    and the tree's order is the game's composite sort key, with
    case-variant series grouped by runs (library_packs).
    """

    def __init__(self, parent, library_filter, dpi_scale, pack_data,
                 show_rows, on_open_song=None, is_active=None,
                 count_label=None, image_cache=None):
        self._parent = parent
        self._filter = library_filter
        self._dpi_scale = dpi_scale
        self._pack_data = pack_data
        self._show_rows = show_rows
        self._on_open_song = on_open_song
        self._is_active = is_active
        self._count_label = count_label
        self._image_cache = image_cache
        self._song_rows = {}
        self._strip_info = {}
        self._item_identities = {}
        self._build_tree()

    def _build_tree(self):
        """Create the Treeview and the banner strip in the parent frame.

        The banner detail strip takes the right of the frame and the
        Treeview takes the left (expanding), with its scrollbar. The
        strip is built by BannerStrip, which packs its own frame —
        and it is built first, so it is packed before the expanding
        container and gets its requested width, with the tree taking
        the remainder. Packed the other way round, the container
        takes the whole frame and a banner is clipped to the strip's
        leftover slice at a narrow window (the 900 px minimum).
        """
        self.strip = BannerStrip(self._parent, self._dpi_scale,
                                 self._image_cache)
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
        # The strip's cap must leave room for the whole tree
        # container, not just its columns (issue #303, Revision 2):
        # the container also holds the scrollbar and the Treeview's
        # border, so the columns sit at their configured widths.
        # The widths are read from the widgets, so they track the
        # theme and the DPI scale; a test double that reports no
        # number leaves the column-sum default in place.
        try:
            tree_minimum = (self.tree.winfo_reqwidth()
                            + vs.winfo_reqwidth())
        except Exception:
            tree_minimum = None
        if tree_minimum is not None:
            self.strip.set_tree_min_width(tree_minimum)
        self.tree.bind("<Double-Button-1>", self._open_focused_song,
                       add="+")
        self.tree.bind("<Return>", self._open_focused_song_key, add="+")
        self.tree.bind("<<TreeviewSelect>>", self._on_select, add="+")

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
        """Replace the tree's rows with the filtered rows' hierarchy.

        The rebuild deletes every row, so the open rows, the focus,
        and the selection are snapshotted first and restored after
        the new rows are in (issue #301): a filter change or a score
        sync no longer collapses everything the user had open.
        """
        snapshot = self._snapshot_state()
        for item in self.tree.get_children():
            self.tree.delete(item)
        self._song_rows = {}
        self._strip_info = {}
        self._item_identities = {}
        # The rebuild deletes every row, so the selection is gone:
        # the strip must not keep showing the removed pack's banner,
        # and a decode queued before the rebuild must not display.
        self.strip.clear()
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
        # A series is identified by its string plus its run number
        # among the runs of that string (issue #301, Revision 2):
        # case-variant series can interleave by SortTitle, giving
        # repeated parent rows with the same series string, and the
        # run number tells them apart while surviving a change in
        # the run's membership. If a whole earlier run disappears,
        # a later run takes its number and its open state.
        run_counts = {}
        for group in groups:
            run_index = run_counts.get(group.series, 0)
            run_counts[group.series] = run_index + 1
            series_label = self._series_label(group.series)
            series_count = sum(
                len(songs_by_pack.get(info.pack, ()))
                for info in group.packs)
            series_id = self.tree.insert(
                "", "end", text=series_label,
                values=("", series_count))
            self._item_identities[series_id] = (
                "series", group.series, run_index)
            # A real series has a series banner (explicit SeriesBanner
            # or the fallback); the "No series" and "Series unknown"
            # buckets have none, so their rows show the placeholder.
            if group.series:
                series_banner = packs.resolve_series_banner(
                    group.series, group.packs)
            else:
                series_banner = None
            self._strip_info[series_id] = (series_banner, series_label,
                                           "", series_count)
            for info in group.packs:
                pack_label = self._pack_label(info)
                pack_songs = songs_by_pack.get(info.pack, ())
                pack_id = self.tree.insert(
                    series_id, "end", text=pack_label,
                    values=(info.pack, len(pack_songs)))
                self._item_identities[pack_id] = ("pack", info.pack)
                self._strip_info[pack_id] = (
                    info.banner_path, info.display_title or info.pack,
                    info.pack, len(pack_songs))
                for entry in pack_songs:
                    song_label = self._song_label(entry.rows)
                    song_id = self.tree.insert(
                        pack_id, "end", text=song_label,
                        values=("", ""))
                    self._item_identities[song_id] = (
                        "song", entry.pack, entry.song_folder)
                    self._song_rows[song_id] = list(entry.rows)
                    self._strip_info[song_id] = (
                        info.banner_path, info.display_title or info.pack,
                        info.pack, len(pack_songs))
        self._restore_state(snapshot)

    def _snapshot_state(self):
        """The open rows, focus, and selection before a rebuild.

        Item ids are rebuilt with the rows, so the snapshot records
        identities, not ids: a series by its series string plus its
        run number among the runs of that string, a pack by its
        folder name, a song by its pack and song folder. A
        DisplayTitle can repeat across packs, and a song title can
        repeat within a pack, so the folder names are the exact
        form of the issue's "match by label" — the folder is the
        pack row's label in the Folder column, and the song folder
        is unique per song in a pack.
        The series needs the run number as well: case-variant
        series can interleave by SortTitle, giving repeated parent
        rows with the same series string, and the run number tells
        them apart while surviving a change in the run's
        membership. If a whole earlier run disappears, a later run
        takes its number and its open state.
        """
        open_series = set()
        open_packs = set()
        for series_id in self.tree.get_children():
            identity = self._item_identities.get(series_id)
            if identity is None:
                continue
            if self.tree.item(series_id, "open"):
                open_series.add(identity)
            for pack_id in self.tree.get_children(series_id):
                identity = self._item_identities.get(pack_id)
                if identity is not None and self.tree.item(pack_id,
                                                            "open"):
                    open_packs.add(identity)
        return {
            "open_series": open_series,
            "open_packs": open_packs,
            "focus": self._item_identities.get(self.tree.focus()),
            "selection": {self._item_identities[item]
                          for item in self.tree.selection()
                          if item in self._item_identities},
        }

    def _restore_state(self, snapshot):
        """Re-open the snapshot's rows and restore its focus and selection.

        Rows are matched by identity, so a row whose series, pack,
        or song folder is gone after the rebuild is skipped — a
        narrowed filter drops state it cannot keep, and keeps the
        rest. The focused row is scrolled into view, and the strip
        shows it again (the rebuild cleared it).
        """
        by_identity = {}
        for series_id in self.tree.get_children():
            identity = self._item_identities.get(series_id)
            if identity is not None:
                by_identity[identity] = series_id
            for pack_id in self.tree.get_children(series_id):
                identity = self._item_identities.get(pack_id)
                if identity is not None:
                    by_identity[identity] = pack_id
                for song_id in self.tree.get_children(pack_id):
                    identity = self._item_identities.get(song_id)
                    if identity is not None:
                        by_identity[identity] = song_id
        for identity in snapshot["open_series"]:
            item = by_identity.get(identity)
            if item is not None:
                self.tree.item(item, open=True)
        for identity in snapshot["open_packs"]:
            item = by_identity.get(identity)
            if item is not None:
                self.tree.item(item, open=True)
        focused = by_identity.get(snapshot["focus"])
        if focused is not None:
            self.tree.focus(focused)
            self.tree.see(focused)
        selected = [by_identity[identity]
                    for identity in snapshot["selection"]
                    if identity in by_identity]
        if selected:
            self.tree.selection_set(*selected)
        self._on_select()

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

    def _on_select(self, event=None):
        """Show the selected row's banner in the detail strip.

        The focused row is the one shown, never selection()[0], so a
        multi-selection is left untouched (the table's rule,
        library_table.py). A row with no strip info (nothing selected)
        leaves the strip as it is.
        """
        focused = self.tree.focus()
        info = self._strip_info.get(focused)
        if info is not None:
            self.strip.show(*info)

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
