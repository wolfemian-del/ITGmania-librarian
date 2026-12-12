"""The song page: one window for a song's media and charts.

Display only (Proposal 0011, stage 3): the page is given the song and its
already-resolved media and calls back for everything else. It never
resolves a path itself and never touches the filter, the loader, or the
stores. Playback (stage 4) runs through the on_play/on_stop callbacks:
the page owns the stop timer and stops the preview whenever the page
closes, shows another song, or Stop is pressed. Sizing (Proposal 0013):
the window opens at the height its song needs, capped at the screen, and
the chart list scrolls when the song has more charts than fit; a move or
resize is remembered, and any other open sizes to its song again. Memory
(Proposal 0016): a resize is remembered as a full geometry, a move alone as
a position, so the page keeps fitting each song; both persist across
sessions through the saved_geometry and report_geometry inputs.

Tests: tests/test_library_librarian.py (the SongPage*Tests classes).
"""

from __future__ import annotations

import math
from pathlib import Path
try:
    import tkinter as tk
    from tkinter import ttk
except ImportError:
    tk = None
    ttk = None

from itgmania_library import theme
from itgmania_library.library_format import chart_type_display, format_duration
from itgmania_library.library_geometry import parse_window_size, scale_geometry, scale_pixels
from itgmania_library.window_placement import WindowPlacement

# The page's fixed content widths, in canonical 100% units: the banner
# spans the window, the three small images share a row.
_BANNER_MAX_WIDTH = 700
_SMALL_IMAGE_MAX_WIDTH = 220
_PAGE_PADX = 18

# Placeholder texts for media the page does not have.
_NO_BANNER = "No banner"
_NO_BACKGROUND = "No background"
_NO_JACKET = "No jacket"
_NO_CD_TITLE = "No CD title"
_NO_MUSIC = "No music file"
_NOT_IN_FOLDERS = "Not in the known song folders"


def _cell(value):
    """A row value the way the table shows it: floats with :g, else as text."""
    if isinstance(value, float):
        return f"{value:g}"
    return str(value)


class SongPage:
    """The song page: one window for a song's media and charts.

    parent: the root window, for the Toplevel
    on_play: starts the preview — on_play(path, start, length) -> float
        | None; the effective preview length in seconds, or None when
        it could not start. None when there is no player (no pygame-ce),
        which is how the page knows to disable Play. (The proposal's
        contract said bool; the page needs the effective length for its
        stop timer, so the callback returns it — None still means "could
        not start".)
    on_stop: stops the preview, None when there is no player
    on_open_folder: opens the song's folder — on_open_folder(path) -> bool;
        None where the folder cannot be opened (off Windows, where
        os.startfile does not exist)
    on_navigate: the Previous/Next callback (issue #263) — on_navigate(action)
        where action is "previous", "next", or "state"; "state" answers
        (has_previous, has_next) for the buttons, the other two open the
        neighbouring song. None where there is no table to walk (a bare
        test instance), which leaves both buttons disabled.
    dpi_scale: the display scale factor
    button_factory: makes a themed button (LibraryApp._button)
    saved_geometry: the place remembered last time, in canonical 100% units:
        "WxH+X+Y" after a resize, "+X+Y" after a move alone, or None
    report_geometry: called with the canonical geometry when a new place is
        to be remembered; None keeps the memory to this session
    """

    def __init__(self, parent, on_play, on_stop, on_open_folder, dpi_scale,
                 button_factory, saved_geometry=None, report_geometry=None,
                 image_cache=None, on_navigate=None):
        self.parent = parent
        self.on_play = on_play
        self.on_stop = on_stop
        self.on_open_folder = on_open_folder
        self.on_navigate = on_navigate
        self.dpi_scale = dpi_scale
        self.button_factory = button_factory
        # The shared image layer (Proposal 0025, stage 3): the same
        # loader and cache the tree's banner strip uses, so a JPEG or
        # BMP banner displays here too. None (a bare test instance)
        # means the old PNG-only path, below.
        self._image_cache = image_cache
        # The window and its content while it is open.
        self.window = None
        # Where the window opens and what it remembers (Proposal 0016): the
        # placement owns the geometry saved last time and the geometry the
        # window opened with, so close() can tell a plain close from a move
        # or resize. The page sizes itself to its song, so a move alone is
        # remembered as a position only.
        self._placement = WindowPlacement(
            parent, dpi_scale, saved_geometry, report_geometry,
            content_sized=True, min_size=theme.SONG_PAGE_MIN_SIZE)
        self._song = None
        self._media = None
        self._images = {}
        self._banner_label = None
        self._title_label = None
        self._artist_label = None
        self._playlists_label = None
        self._music_label = None
        self._folder_label = None
        self._charts_frame = None
        self._charts_canvas = None
        self._charts_scrollbar = None
        self._charts_window_id = None
        self._image_labels = {}
        self._play_button = None
        self._stop_button = None
        self._folder_button = None
        self._previous_button = None
        self._next_button = None
        # The pending stop timer's after id, or None when nothing plays:
        # the page stops the preview after the effective length, since
        # the player takes no length of its own. _playing is the
        # preview's state: the timer id alone cannot say it, because
        # after the timer fires the audio is still playing until
        # on_stop is called.
        self._stop_after_id = None
        self._playing = False

    def show(self, song, media):
        """Show the song page for one song, raising it if it is already open.

        song: the song — a dict with "title", "artist", "pack",
            "charts" (every row sharing the song's "Course path", in
            the page's type-then-difficulty order), "opened" (the
            opened chart's row, or None — the grid bolds its row),
            and "playlists" (the loaded profile's playlists
            containing the song, in name order, Proposal 0034; a
            dict without the key reads as no membership).
        media: the SongMedia record for the song.
        """
        # Showing another song ends the one playing: the preview is one
        # at a time, and a stale timer must never cut the next one short.
        self._stop_preview()
        self._song = song
        self._media = media
        if self.window is not None and self.window.winfo_exists():
            self._fill()
            self.window.lift()
            self.window.focus_force()
            return
        self._build_window()

    def _build_window(self):
        window = tk.Toplevel(self.parent)
        self.window = window
        # Withdrawn while it is built, so it appears once, at its final size
        # and place, instead of at the corner first and then jumping
        # (Proposal 0016). Shown again at the end of this method.
        window.withdraw()
        window.title(self._song.get("title") or "Song")
        placement = self._placement
        if placement.has_saved_size:
            window.geometry(placement.geometry_for_open(theme.SONG_PAGE_GEOMETRY))
        else:
            # The size is known only once the content is built; lay it out
            # at the default size until then.
            window.geometry(scale_geometry(theme.SONG_PAGE_GEOMETRY, self.dpi_scale))
        window.minsize(scale_pixels(theme.SONG_PAGE_MIN_SIZE[0], self.dpi_scale),
                       scale_pixels(theme.SONG_PAGE_MIN_SIZE[1], self.dpi_scale))
        window.configure(bg=theme.BG_WINDOW)
        window.transient(self.parent)

        pad = scale_pixels(_PAGE_PADX, self.dpi_scale)
        # The button row is built and packed first, at the bottom of the
        # window: pack hands out space in packing order, so a row packed
        # after the content gets nothing when the window is shorter than
        # it (issue #220 — after a manual resize to a short height the
        # buttons were cut off). First in packing order, the row keeps
        # its space and the chart list absorbs the shortfall, which is
        # what it is for. It still appears at the bottom, because of
        # side="bottom" — only the packing order, not the layout, moves.
        btn_row = tk.Frame(window, bg=theme.BG_WINDOW)
        btn_row.pack(fill="x", padx=pad, side="bottom",
                     pady=(scale_pixels(12, self.dpi_scale), pad))
        self._play_button = self.button_factory(btn_row, "Play preview", self._play)
        self._play_button.pack(side="left")
        self._stop_button = self.button_factory(btn_row, "Stop", self._stop)
        self._stop_button.pack(side="left", padx=(scale_pixels(8, self.dpi_scale), 0))
        self._folder_button = self.button_factory(btn_row, "Open song folder",
                                                  self._open_folder)
        self._folder_button.pack(side="left", padx=(scale_pixels(8, self.dpi_scale), 0))
        self._previous_button = self.button_factory(
            btn_row, "Previous", lambda: self._navigate("previous"))
        self._previous_button.pack(side="left", padx=(scale_pixels(8, self.dpi_scale), 0))
        self._next_button = self.button_factory(
            btn_row, "Next", lambda: self._navigate("next"))
        self._next_button.pack(side="left", padx=(scale_pixels(8, self.dpi_scale), 0))
        self.button_factory(btn_row, "Close", self.close).pack(side="right")
        self._banner_label = tk.Label(window, bg=theme.BG_WINDOW, fg=theme.TEXT_MUTED,
                                      font=theme.FONT_BODY)
        self._banner_label.pack(fill="x", padx=pad, pady=(pad, 0))
        self._title_label = tk.Label(window, bg=theme.BG_WINDOW, fg=theme.TEXT_TITLE,
                                     font=theme.FONT_SONG_TITLE, anchor="w")
        self._title_label.pack(fill="x", padx=pad,
                               pady=(scale_pixels(10, self.dpi_scale), 0))
        self._artist_label = tk.Label(window, bg=theme.BG_WINDOW, fg=theme.TEXT_MUTED,
                                      font=theme.FONT_BODY, anchor="w")
        self._artist_label.pack(fill="x", padx=pad)
        # Playlist membership (Proposal 0034), under the artist ·
        # pack line. _fill packs it only when the song belongs to
        # a playlist: an always-packed empty label would reserve
        # its line on every page, enough to push the chart list
        # into scrolling on a short window. The wraplength starts
        # at the default window's content width and follows the
        # actual width on resize (_on_window_configure), so a
        # long membership list wraps inside a narrowed window
        # instead of clipping at the default width.
        self._playlists_label = tk.Label(
            window, bg=theme.BG_WINDOW, fg=theme.TEXT_MUTED,
            font=theme.FONT_BODY, anchor="w", justify="left",
            wraplength=scale_pixels(
                parse_window_size(theme.SONG_PAGE_GEOMETRY)[0]
                - 2 * _PAGE_PADX, self.dpi_scale))
        window.bind("<Configure>", self._on_window_configure)
        images_row = tk.Frame(window, bg=theme.BG_WINDOW)
        images_row.pack(fill="x", padx=pad, pady=(scale_pixels(10, self.dpi_scale), 0))
        self._image_labels = {}
        for name, caption in (("background", "Background"), ("jacket", "Jacket"),
                              ("cd_title", "CD title")):
            cell = tk.Frame(images_row, bg=theme.BG_WINDOW)
            cell.pack(side="left", padx=(0, scale_pixels(12, self.dpi_scale)))
            tk.Label(cell, text=caption, bg=theme.BG_WINDOW, fg=theme.TEXT_FIELD_LABEL,
                     font=theme.FONT_BODY).pack(anchor="w")
            label = tk.Label(cell, bg=theme.BG_PANEL, fg=theme.TEXT_MUTED,
                             font=theme.FONT_BODY)
            label.pack(anchor="w")
            self._image_labels[name] = label
        self._music_label = tk.Label(window, bg=theme.BG_WINDOW, fg=theme.TEXT_PRIMARY,
                                     font=theme.FONT_BODY, anchor="w")
        self._music_label.pack(fill="x", padx=pad,
                               pady=(scale_pixels(10, self.dpi_scale), 0))
        self._folder_label = tk.Label(window, bg=theme.BG_WINDOW, fg=theme.TEXT_MUTED,
                                      font=theme.FONT_BODY, anchor="w")
        self._folder_label.pack(fill="x", padx=pad)
        tk.Label(window, text="Charts", bg=theme.BG_WINDOW, fg=theme.TEXT_FIELD_LABEL,
                 font=theme.FONT_BODY_BOLD, anchor="w").pack(
                     fill="x", padx=pad, pady=(scale_pixels(10, self.dpi_scale), 0))
        # The chart list scrolls inside the window (Proposal 0013): the
        # labels live in a frame inside a canvas, so a song with more
        # charts than fit scrolls instead of pushing the buttons off.
        charts_outer = tk.Frame(window, bg=theme.BG_WINDOW)
        charts_outer.pack(fill="both", expand=True, padx=pad)
        charts_outer.columnconfigure(0, weight=1)
        charts_outer.rowconfigure(0, weight=1)
        self._charts_canvas = tk.Canvas(charts_outer, bg=theme.BG_WINDOW,
                                        highlightthickness=0, borderwidth=0)
        self._charts_canvas.grid(row=0, column=0, sticky="nsew")
        self._charts_scrollbar = ttk.Scrollbar(
            charts_outer, orient="vertical",
            command=self._charts_canvas.yview)
        self._charts_scrollbar.grid(row=0, column=1, sticky="ns")
        self._charts_canvas.configure(yscrollcommand=self._on_charts_scroll)
        self._charts_frame = tk.Frame(self._charts_canvas, bg=theme.BG_WINDOW)
        self._charts_window_id = self._charts_canvas.create_window(
            (0, 0), window=self._charts_frame, anchor="nw")
        self._charts_frame.bind("<Configure>",
                                self._on_charts_frame_configure)
        self._charts_canvas.bind("<Configure>",
                                 self._on_charts_canvas_configure)
        self._bind_wheel(self._charts_canvas)
        self._bind_wheel(self._charts_frame)

        window.protocol("WM_DELETE_WINDOW", self.close)
        window.bind("<Escape>", lambda _event: self.close() or "break")
        self._fill()
        # An untouched open sizes the window to the song it shows; once
        # the owner moves or resizes it, the saved geometry is used
        # instead (Proposal 0013, the refinement).
        if not placement.has_saved_size:
            self._size_to_content(placement)
        window.deiconify()
        # A new window does not always take keyboard focus (seen on
        # Windows); without it Escape would go to the main window instead
        # of closing this one. After the window is shown: the window
        # manager ignores a focus request on a withdrawn window.
        window.focus_force()
        # Note the geometry the window opened with, once the event loop has
        # placed and sized it: close() compares against it to tell a plain
        # close from a move or resize. Last, after the content sizing above:
        # its update_idletasks() would run the capture too early.
        self._placement.record_opening(window)

    def _fill(self):
        """Refill the open window with the current song and media."""
        song, media = self._song, self._media
        self.window.title(song.get("title") or "Song")
        self._title_label.configure(text=song.get("title") or "")
        artist = song.get("artist") or ""
        pack = song.get("pack") or ""
        self._artist_label.configure(
            text=" · ".join(part for part in (artist, pack) if part))
        playlists = song.get("playlists") or []
        self._playlists_label.configure(
            text=f"Playlists: {', '.join(playlists)}" if playlists else "")
        if playlists:
            self._playlists_label.pack(
                fill="x", padx=self._artist_label.pack_info()["padx"],
                after=self._artist_label)
        else:
            self._playlists_label.pack_forget()
        self._images = {}
        banner = self._load_image(
            media.banner, scale_pixels(_BANNER_MAX_WIDTH, self.dpi_scale))
        if banner is not None:
            self._images["banner"] = banner
        self._set_image(self._banner_label, banner, _NO_BANNER)
        for name, placeholder in (("background", _NO_BACKGROUND),
                                  ("jacket", _NO_JACKET),
                                  ("cd_title", _NO_CD_TITLE)):
            image = self._load_image(
                getattr(media, name),
                scale_pixels(_SMALL_IMAGE_MAX_WIDTH, self.dpi_scale))
            if image is not None:
                self._images[name] = image
            self._set_image(self._image_labels[name], image, placeholder)
        self._music_label.configure(text=self._music_text(media))
        if media.folder is None:
            self._folder_label.configure(text=_NOT_IN_FOLDERS)
        else:
            self._folder_label.configure(text=str(media.folder))
        for child in self._charts_frame.winfo_children():
            child.destroy()
        self._build_chart_grid(song.get("charts") or [], song.get("opened"))
        self.refresh_navigation()
        play_state = ("normal" if self.on_play is not None
                      and media.music is not None else "disabled")
        self._play_button.configure(state=play_state)
        # Nothing is playing after a fill (show() stops any preview
        # first), so Stop stays disabled until Play starts one.
        self._stop_button.configure(state="disabled")
        folder_state = ("normal" if self.on_open_folder is not None
                        and media.folder is not None else "disabled")
        self._folder_button.configure(state=folder_state)

    def refresh_navigation(self):
        """Re-read the Previous/Next state and update the buttons
        (issue #263).

        Called after a fill and whenever the table's order or visible
        rows change while the page is open, so the buttons match the
        live order instead of the order at fill time. A closed page
        is a no-op.
        """
        if self.window is None or not self.window.winfo_exists():
            return
        # Previous/Next (issue #263): the buttons ask the table where
        # this song sits, so they disable at the ends of the list — and
        # where there is no table to ask, they stay disabled.
        if self.on_navigate is not None:
            has_previous, has_next = self.on_navigate("state")
        else:
            has_previous, has_next = False, False
        self._previous_button.configure(
            state="normal" if has_previous else "disabled")
        self._next_button.configure(
            state="normal" if has_next else "disabled")

    def _on_window_configure(self, event):
        """The window changed size: wrap the playlists line to fit.

        The label's wraplength is the window's content width (the
        window less the page padding on both sides), so a long
        membership list wraps within a narrowed window instead
        of clipping at the default width. Child widgets' Configure
        events reach this binding through their bindtags, so only
        the window's own events count; the equality guard keeps a
        height-only change (the wrap itself growing the label)
        from reconfiguring the label again.
        """
        if event.widget is not self.window or self._playlists_label is None:
            return
        width = event.width - 2 * scale_pixels(_PAGE_PADX, self.dpi_scale)
        width = max(width, 1)
        if int(self._playlists_label["wraplength"]) != width:
            self._playlists_label.configure(wraplength=width)

    def _on_charts_frame_configure(self, _event):
        """The chart labels changed size: follow them with the canvas.

        The scroll region is the labels' bounding box, so the scrollbar
        and the wheel know how far the list runs. The canvas also asks
        for the labels' height, so the window's requested height is the
        content's height — that is what _size_to_content measures. The
        guard keeps a width change from feeding back into a height
        change (the labels never wrap, so the height cannot change
        through the width).
        """
        frame_height = self._charts_frame.winfo_reqheight()
        if self._charts_canvas["height"] != frame_height:
            self._charts_canvas.configure(height=frame_height)
        self._charts_canvas.configure(
            scrollregion=self._charts_canvas.bbox("all"))

    def _on_charts_canvas_configure(self, event):
        """The canvas changed size: keep the chart labels as wide as it.

        The labels fill the inner frame, so the frame must be as wide as
        the canvas or the list would end at its widest label.
        """
        self._charts_canvas.itemconfigure(self._charts_window_id,
                                          width=event.width)

    def _on_charts_scroll(self, first, last):
        """The canvas view changed: move the scrollbar, hiding it when
        the whole list fits — a fitting list looks exactly as it did
        before the scrolling was added."""
        self._charts_scrollbar.set(first, last)
        if float(first) <= 0.0 and float(last) >= 1.0:
            self._charts_scrollbar.grid_remove()
        else:
            self._charts_scrollbar.grid()

    def _bind_wheel(self, widget):
        """Scroll the chart list from the mouse wheel over a widget.

        <MouseWheel> is the Windows and macOS event (delta is ±120 per
        notch); <Button-4>/<Button-5> are the X11 events, so the binding
        also works in the sandbox. Bound on the canvas, the inner frame,
        and each chart label, since a binding on a parent does not fire
        for events on its children.
        """
        widget.bind("<MouseWheel>", self._on_mousewheel)
        widget.bind("<Button-4>", self._on_mousewheel)
        widget.bind("<Button-5>", self._on_mousewheel)

    def _on_mousewheel(self, event):
        """Scroll the chart list one line per wheel notch."""
        if event.num == 4:
            self._charts_canvas.yview_scroll(-1, "units")
        elif event.num == 5:
            self._charts_canvas.yview_scroll(1, "units")
        else:
            self._charts_canvas.yview_scroll(int(-event.delta / 120),
                                             "units")
        return "break"

    def _size_to_content(self, placement):
        """Size and place a newly built window for the song it shows.

        The height is the window's requested height after the fill — the
        chrome plus one line per chart — never below the window's minimum
        height (a shorter request would only be clamped by the window
        manager, leaving the recorded geometry disagreeing with the
        window). The placement caps it at the monitor's work area less the
        window frame, so a song with more charts than fit opens as tall as
        the usable screen with a scrollbar instead of pushing the buttons
        off or under the taskbar, and centers the window over the main
        window (Proposal 0016). The width is the theme default's, scaled.
        """
        window = self.window
        window.update_idletasks()
        min_height = scale_pixels(theme.SONG_PAGE_MIN_SIZE[1],
                                  self.dpi_scale)
        height = max(window.winfo_reqheight(), min_height)
        width = scale_pixels(parse_window_size(theme.SONG_PAGE_GEOMETRY)[0],
                             self.dpi_scale)
        window.geometry(placement.geometry_for_content(width, height))

    @staticmethod
    def _music_text(media):
        """The music line: the file with its length and preview window, or
        just the file when the opened chart carries its own #MUSIC (the
        record then carries no length and no sample window), or a
        placeholder when there is no music file at all."""
        if media.music is None:
            return _NO_MUSIC
        name = media.music.name
        if (media.music_length is None or media.sample_start is None
                or media.sample_length is None):
            return f"Music: {name}"
        start = format_duration(media.sample_start)
        end = format_duration(media.sample_start + media.sample_length)
        return (f"Music: {name} · {format_duration(media.music_length)} · "
                f"preview {start}–{end}")

    # The chart grid's columns, in order (issue #259): the chart's
    # type and difficulty, its meter and BPM, then the profile's Grade
    # and Best % and the machine's. The numbers among them right-align.
    _CHART_COLUMNS = ("Type", "Difficulty", "Meter", "BPM", "Profile Grade",
                      "Profile Best %", "Machine Grade", "Machine Best %")
    _CHART_NUMBER_COLUMNS = frozenset((2, 3, 5, 7))

    def _build_chart_grid(self, charts, opened):
        """The chart grid: a header row for the Profile/Machine groups,
        a header row for the columns, and one row per chart (issue #259).

        Numbers right-align, so Meter, BPM and the Best % columns line
        up down the list; the opened chart's row is bold, so it is easy
        to find in its sorted place.
        """
        for column, text in ((4, "Profile"), (6, "Machine")):
            self._grid_cell(text, 0, column, theme.FONT_BODY_BOLD,
                            theme.TEXT_FIELD_LABEL, columnspan=2)
        for column, text in enumerate(self._CHART_COLUMNS):
            self._grid_cell(text, 1, column, theme.FONT_BODY_BOLD,
                            theme.TEXT_FIELD_LABEL)
        for index, row in enumerate(charts, start=2):
            font = theme.FONT_BODY_BOLD if row is opened else theme.FONT_BODY
            for column, text in enumerate(self._chart_cells(row)):
                self._grid_cell(text, index, column, font,
                                theme.TEXT_PRIMARY)

    def _grid_cell(self, text, row, column, font, fg, columnspan=1):
        """One chart-grid cell: numbers right-align, the rest left,
        with a gap after every column but the last (issue #259)."""
        numeric = column in self._CHART_NUMBER_COLUMNS
        label = tk.Label(self._charts_frame, text=text, bg=theme.BG_WINDOW,
                         fg=fg, font=font, anchor="e" if numeric else "w")
        label.grid(row=row, column=column, columnspan=columnspan,
                   sticky="e" if numeric else "w",
                   padx=(0, scale_pixels(12, self.dpi_scale))
                   if column + columnspan < len(self._CHART_COLUMNS)
                   else (0, 0))
        self._bind_wheel(label)
        return label

    @staticmethod
    def _chart_cells(row):
        """One chart's grid row (issue #259): type, difficulty, meter,
        BPM, and the profile and machine Grade and Best %. The raw
        Score is gone — no one is aware of that number — and a missing
        value leaves its cell blank. A real 0.00% Best % still shows
        as 0%, the way a real 0.00% score counts as scored."""
        best = row.get("Best %")
        machine_best = row.get("Machine Best %")
        return (
            chart_type_display(row.get("Type", "")),
            str(row.get("Difficulty") or ""),
            _cell(row.get("Meter")) if row.get("Meter") not in (None, "") else "",
            str(row.get("BPM") or ""),
            str(row.get("Grade") or ""),
            f"{_cell(best)}%" if best not in (None, "") else "",
            str(row.get("Machine Grade") or ""),
            f"{_cell(machine_best)}%" if machine_best not in (None, "") else "",
        )

    def _navigate(self, direction):
        """Move to the neighbouring song (issue #263)."""
        if self.on_navigate is not None:
            self.on_navigate(direction)

    def _load_image(self, path, max_width):
        """A Tk image for a file at the display size, or None.

        With the shared image layer (the app's ImageCache), any format
        Pillow decodes — PNG, JPEG, GIF, BMP — loads, resized to fit
        the box before it is handed to Tk, and a missing, unsupported,
        or corrupt file returns None and takes the placeholder path.
        Without a cache (a bare test instance), the old PNG-only path:
        a non-PNG takes the placeholder path without trying to load
        it, and a corrupt PNG takes it through the TclError, with the
        integer-factor subsample fit.
        """
        if self._image_cache is not None:
            return self._image_cache.get(path, (max_width, max_width))
        if path is None:
            return None
        if Path(path).suffix.casefold() != ".png":
            return None
        try:
            image = tk.PhotoImage(file=str(path))
        except tk.TclError:
            return None
        return self._fit_image(image, max_width)

    @staticmethod
    def _fit_image(image, max_width):
        """The image subsampled by an integer factor so it fits max_width.

        PhotoImage subsample takes integer factors only, so a wide banner
        lands at or under the width rather than exactly on it.
        """
        width = image.width()
        if width <= max_width:
            return image
        return image.subsample(math.ceil(width / max_width))

    @staticmethod
    def _set_image(label, image, placeholder):
        """Show the image on the label, or the placeholder text where there is none."""
        if image is None:
            label.configure(image="", text=placeholder)
        else:
            label.configure(image=image, text="")

    def _play(self):
        """Start the preview from the sample window.

        The player returns the effective length — the window it is
        actually playing, after normalization — and the page stops it
        after that length, since the player takes no length of its own.
        A new Play stops the old preview first, and a preview that
        could not start (None) leaves Stop disabled with no timer.
        """
        if self.on_play is None or self._media is None or self._media.music is None:
            return
        self._stop_preview()
        length = self.on_play(self._media.music, self._media.sample_start,
                              self._media.sample_length)
        if length is None:
            return
        self._playing = True
        self._stop_button.configure(state="normal")
        try:
            self._stop_after_id = self.window.after(
                int(length * 1000), self._on_preview_finished)
        except (tk.TclError, OverflowError):
            # A garbage window the seam did not bound (a hand-edited
            # snapshot with a huge sample length and no music length)
            # cannot be scheduled; the preview still plays, and Stop
            # still stops it.
            self._stop_after_id = None

    def _on_preview_finished(self):
        """The preview's length elapsed: stop it and drop the timer."""
        self._stop_after_id = None
        self._stop_preview()

    def _stop(self):
        """Stop the preview."""
        self._stop_preview()

    def _stop_preview(self):
        """Stop any playing preview and its timer; safe when nothing plays.

        Called by show() on another song, by a new Play, by Stop, by
        the timer, and by close(), so playback never outlives the page
        or the song it is playing for. on_stop is only called when a
        preview is actually playing — the player is idempotent, but
        the page should not ask it to stop nothing.
        """
        if self._stop_after_id is not None and self.window is not None:
            if self.window.winfo_exists():
                self.window.after_cancel(self._stop_after_id)
            self._stop_after_id = None
        if self._playing:
            self._playing = False
            if self.on_stop is not None:
                self.on_stop()
        if self._stop_button is not None:
            self._stop_button.configure(state="disabled")

    def _open_folder(self):
        """Open the song's folder in the file manager."""
        if (self.on_open_folder is None or self._media is None
                or self._media.folder is None):
            return
        self.on_open_folder(self._media.folder)

    def save_window_geometry(self):
        """Remember the open window's place if it was moved or resized.

        close() calls this, and so does the app's exit path, because the
        page is otherwise torn down with the main window without close()
        running. Does nothing when no page is open.
        """
        self._placement.save(self.window)

    def close(self):
        """Close the song page. A move or resize is remembered for the
        next open (and reported, to be saved with the settings); a plain
        close records nothing, so the next open sizes to its song again."""
        self._stop_preview()
        self.save_window_geometry()
        if self.window is not None:
            self.window.destroy()
        self.window = None
        self._song = None
        self._media = None
        self._images = {}
        self._banner_label = None
        self._title_label = None
        self._artist_label = None
        self._playlists_label = None
        self._music_label = None
        self._folder_label = None
        self._charts_frame = None
        self._charts_canvas = None
        self._charts_scrollbar = None
        self._charts_window_id = None
        self._image_labels = {}
        self._play_button = None
        self._stop_button = None
        self._folder_button = None
        self._previous_button = None
        self._next_button = None
        self._stop_after_id = None
