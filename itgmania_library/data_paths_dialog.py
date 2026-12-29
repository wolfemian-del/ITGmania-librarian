"""The Data paths dialog: the one place the library paths are edited.

Tk-side companion to the path helpers in library_sources.py. The component
owns its dialog; everything it needs from the main window arrives through
its constructor. It never touches the table, the stores, or the status line.
"""

from __future__ import annotations

from pathlib import Path
try:
    import tkinter as tk
    from tkinter import filedialog
except ImportError:
    tk = None
    filedialog = None

from itgmania_library import theme
from itgmania_library.library_geometry import scale_pixels
from itgmania_library.library_media import install_songs_dir_for_exe
from itgmania_library.library_sources import invalid_paths_note
from itgmania_library.window_placement import WindowPlacement


def _is_dir(path):
    try:
        return Path(path).is_dir()
    except OSError:
        return False


def _is_file(path):
    try:
        return Path(path).is_file()
    except OSError:
        return False


class DataPathsDialog:
    """The dialog where the library paths are edited.

    parent:             the root window, for the Toplevel
    cache_var:          the cache-path variable, shared with the app and
                        the loader; the dialog edits it, they read it
    stats_var:          the Stats.xml-path variable, shared the same way
    install_songs_var:  the install Songs-folder variable, shared the
                        same way; empty means "not set, discover it"
                        (Proposal 0025, D6)
    courses_var:        the Courses-folder variable, shared the same
                        way; empty means "derive it" (Proposal 0040)
    load_callback:      a zero-argument callable, invoked when the user
                        presses Load (today's load_data)
    save_settings:      callable, invoked when a path is chosen
    button_factory:     makes a themed button (LibraryApp._button)
    entry_factory:      makes a themed entry (LibraryApp._entry)
    dpi_scale:          the display scale factor, for the path rows and
                        the note line
    paths_match_loaded: a zero-argument callable returning whether the
                        dialog's paths match the loaded snapshot's sources
                        (the loader's paths_match_loaded)
    courses_dir_provider: () -> (path, source), the shell's resolved
                        courses folder, for the Courses Browse
                        starting folder; None starts wherever the
                        folder dialog last was
    """

    # The dialog's note texts (UI redesign): the first-run note is the
    # sketch's wording; the dead-paths sentence is a Muse proposal, to be
    # settled in the build review.
    _DATA_PATHS_FIRST_RUN_NOTE = ("We couldn't find your ITGmania folders automatically — "
                                  "point the app at them once and it will remember.")
    _DATA_PATHS_DEAD_NOTE = ("Your saved paths no longer exist — "
                             "point the app at them again and it will remember.")
    _DATA_PATHS_DIFFER_NOTE = ("These paths differ from the library on screen — "
                               "Load / refresh to rebuild it.")
    _INSTALL_SONGS_INVALID_EXE_NOTE = ("That exe has no Songs folder beside it — "
                                       "pick the ITGmania.exe in your install's Program folder, "
                                       "or a Songs folder.")
    _INSTALL_SONGS_INVALID_FOLDER_NOTE = ("That folder holds no Songs folder and is not one — "
                                          "pick the ITGmania install folder, or a Songs folder.")

    def __init__(self, parent, cache_var, stats_var, install_songs_var,
                 courses_var, load_callback, save_settings,
                 button_factory, entry_factory, dpi_scale,
                 paths_match_loaded, *, courses_dir_provider=None):
        self.parent = parent
        self.cache_var = cache_var
        self.stats_var = stats_var
        self.install_songs_var = install_songs_var
        self.courses_var = courses_var
        self.load_callback = load_callback
        self.save_settings = save_settings
        self.button_factory = button_factory
        self.entry_factory = entry_factory
        self.dpi_scale = dpi_scale
        self.paths_match_loaded = paths_match_loaded
        self._courses_dir_provider = courses_dir_provider
        # The window and its note line while it is open, and whether the
        # first-run popup has already shown this session (it never reappears
        # after being dismissed).
        self._data_paths_window = None
        self._data_paths_note = None
        self._data_paths_form = None
        self._data_paths_popup_shown = False
        self._opened_paths = None
        self._saved_while_open = False

    def open(self, note=None):
        """Open the Data paths dialog — the one place the paths are edited.

        Modal: a local grab keeps the main window unusable until the dialog is
        dismissed (Cancel, the X button, or Escape), so the app never sits
        behind an unanswered first-run question. The dialog does not remember
        its geometry: it is a fixed small form, sized for four path rows.
        """
        if self._data_paths_window is not None and self._data_paths_window.winfo_exists():
            self._data_paths_window.lift()
            self._data_paths_window.focus_force()
            return
        self._opened_paths = (self.cache_var.get(), self.stats_var.get(),
                              self.install_songs_var.get(),
                              self.courses_var.get())
        self._saved_while_open = False
        window = tk.Toplevel(self.parent)
        self._data_paths_window = window
        window.title("Where is your library?")
        window.geometry(
            WindowPlacement(self.parent, self.dpi_scale).geometry_for_open("560x340"))
        window.resizable(False, False)
        window.configure(bg=theme.BG_WINDOW)
        window.transient(self.parent)

        form = tk.Frame(window, bg=theme.BG_WINDOW, padx=scale_pixels(18, self.dpi_scale))
        form.pack(fill="x")
        self._data_paths_form = form
        # The note explains why the dialog opened (first run, dead saved
        # paths, invalid paths at Load, paths differing from the snapshot).
        # It is empty when opened from the menu with nothing to explain.
        # When no note is given, show the differ note if a snapshot is loaded
        # and the paths have already moved away from it.
        if note is None:
            note = "" if self.paths_match_loaded() else self._DATA_PATHS_DIFFER_NOTE
        self._data_paths_note = tk.Label(
            window, text="", wraplength=scale_pixels(520, self.dpi_scale), anchor="w", justify="left",
            fg=theme.TEXT_MUTED, bg=theme.BG_WINDOW, font=theme.FONT_BODY)
        self.set_note(note or "")

        cache_entry = self._path_row(form, "Cache / Songs", self.cache_var, self.choose_cache)
        stats_entry = self._path_row(form, "Player Stats.xml", self.stats_var, self.choose_stats)
        # The install Songs folder is optional: empty means "discover it"
        # (Proposal 0025, D6), and Load never requires it.
        self._path_row(form, "Install Songs", self.install_songs_var, self.choose_install_songs)
        # The Courses folder is optional the same way: empty means
        # "derive it" (Proposal 0040), Load never requires it, and
        # clearing the row returns to derivation.
        self._path_row(form, "Courses", self.courses_var,
                       self.choose_courses)

        btn_row = tk.Frame(window, bg=theme.BG_WINDOW, padx=scale_pixels(18, self.dpi_scale))
        btn_row.pack(fill="x", pady=(scale_pixels(14, self.dpi_scale), scale_pixels(16, self.dpi_scale)))
        self.button_factory(btn_row, "Load library", self._load, primary=True).pack(side="right")
        self.button_factory(btn_row, "Cancel", self.close).pack(side="right", padx=(0, scale_pixels(8, self.dpi_scale)))

        window.protocol("WM_DELETE_WINDOW", self.close)
        window.bind("<Escape>", lambda _event: self.close() or "break")
        # A new window does not always take keyboard focus (seen on Windows); without it Escape
        # would go to the main window instead of closing this one.
        window.grab_set()
        # Focus the entry that needs an answer: the invalid side, or the cache
        # entry when both are missing or both are fine.
        cache_ok = bool(self.cache_var.get()) and _is_dir(self.cache_var.get())
        stats_ok = bool(self.stats_var.get()) and _is_file(self.stats_var.get())
        target = stats_entry if cache_ok and not stats_ok else cache_entry
        target.focus_force()

    def set_note(self, text):
        """Show the Data paths dialog's note line, or hide it when empty.

        Nothing happens when the dialog is closed: the note label exists only
        while it is open.
        """
        note = getattr(self, "_data_paths_note", None)
        if note is None:
            return
        note.configure(text=text)
        if text:
            # The note sits above the path rows even when it appears later (a
            # path edited while the dialog is open).
            form = getattr(self, "_data_paths_form", None)
            if form is not None:
                note.pack(anchor="w", padx=scale_pixels(18, self.dpi_scale), pady=(scale_pixels(14, self.dpi_scale), scale_pixels(2, self.dpi_scale)), before=form)
            else:
                note.pack(anchor="w", padx=scale_pixels(18, self.dpi_scale), pady=(scale_pixels(14, self.dpi_scale), scale_pixels(2, self.dpi_scale)))
        else:
            note.pack_forget()

    def note_external_stats(self, stats_file):
        """Rebase the opened Stats baseline on a profile switch (#416).

        The dialog can be opened while a switch is in flight; the
        delivery then sets stats_var and saves settings underneath
        it. Without this, Cancel would restore the old profile's
        Stats over the switch (or save nothing and leave a typed
        Cache the delivery's save captured). Rebasing the opened
        Stats entry makes Cancel keep the new profile's path, and
        the saved-while-open flag makes it save once after
        restoring, so the box and the settings file agree. A
        typed Stats edit is overwritten by the delivery either
        way. Nothing happens when the dialog is closed.
        """
        opened = getattr(self, "_opened_paths", None)
        if opened is None:
            return
        self._opened_paths = (opened[0], stats_file,
                              opened[2], opened[3])
        self._saved_while_open = True

    def note_settings_saved(self):
        """Mark a settings save that landed while the dialog is open.

        A course queue report is a settings save (Proposal 0042),
        and one can land while this dialog is open — a title
        debounce flush or a reload report, even though the grab
        makes builder mutation unreachable — capturing the live
        typed path variables into the file. Marking it
        saved-while-open makes Cancel save once after restoring,
        first run included, so the box and the settings file
        agree; without the mark, a first-run Cancel (Stats
        opened empty) restores the box but saves nothing and
        leaves the typed path on disk. The shell calls this only
        after the save succeeds; a failed report marks nothing.
        Nothing happens when the dialog is closed.
        """
        if getattr(self, "_opened_paths", None) is None:
            return
        self._saved_while_open = True

    def close(self, keep_required=False):
        """Dismiss the Data paths dialog without loading.

        Cancel (including Escape and the X button) restores the
        required Cache and Stats rows to their values when the
        dialog opened, so an accidental edit cannot overwrite
        good saved paths. Typed optional Install Songs and
        Courses edits are kept and saved when they differ, so a
        typed or cleared Courses row does not silently revert on
        restart. Load passes keep_required=True: it has already
        validated the typed required paths. Nothing is saved
        when nothing kept differs, so a first-run Cancel writes
        no empty path keys. Any Browse saves all four live
        values at once, and a profile switch delivering while
        the dialog is open saves too (note_external_stats
        rebases the Stats baseline), so Cancel saves again
        after restoring, or a discarded typed path would
        survive in the settings file. A course queue report
        saving while the dialog is open is marked the same way
        (note_settings_saved, Proposal 0042), so Cancel saves
        after restoring there too, first run included. Other
        saves can also land while the dialog is open without
        the dialog knowing — a moved song page, Advanced
        Search, or course builder window saving its geometry
        on a delivery or its own close writes all four live
        values too — so Cancel also saves whenever it
        actually restored a required row, unless either
        required row opened empty (a first-run Cancel, even
        with an auto-detected cache and no Stats.xml yet,
        still writes no path keys). Closing the app with
        the dialog open dismisses it this same way (#417).
        A required row already holding its
        opened value is not set again: a same-value set still
        fires the loader's write trace, which would replace
        the current status line on a no-edit Cancel.
        """
        opened = getattr(self, "_opened_paths", None)
        if opened is not None:
            restored = (
                not keep_required and all(opened[:2])
                and (self.cache_var.get(),
                     self.stats_var.get()) != opened[:2])
            if not keep_required:
                if self.cache_var.get() != opened[0]:
                    self.cache_var.set(opened[0])
                if self.stats_var.get() != opened[1]:
                    self.stats_var.set(opened[1])
            current = (self.cache_var.get(), self.stats_var.get(),
                       self.install_songs_var.get(),
                       self.courses_var.get())
            if (restored or current != opened
                    or getattr(self, "_saved_while_open", False)):
                save = getattr(self, "save_settings", None)
                if save is not None:
                    save()
            self._opened_paths = None
            self._saved_while_open = False
        window = getattr(self, "_data_paths_window", None)
        if window is not None and window.winfo_exists():
            if window.grab_status():
                window.grab_release()
            window.destroy()
        self._data_paths_window = None
        self._data_paths_note = None
        self._data_paths_form = None

    def paths_changed(self):
        """Return the note the dialog should show when the paths may have moved.

        Empty when the dialog's paths match the loaded snapshot's sources,
        the differ note when they have moved away from it. [CODE] The loader's
        _source_paths_changed calls this instead of importing the dialog's
        note constant.
        """
        return "" if self.paths_match_loaded() else self._DATA_PATHS_DIFFER_NOTE

    def maybe_show_first_run(self, snapshot_loaded, had_saved_paths):
        """Open the Data paths dialog once at startup when there is nothing to show.

        Only when no snapshot is loaded and the two current paths are not both
        usable. A user with a loaded snapshot never sees it (the moved-folders
        status note covers dead paths there instead), and it never reappears
        in the same session after being dismissed. The two facts it cannot
        derive from its inputs arrive as arguments: whether a snapshot is
        loaded, and whether saved settings contained path keys (the
        paths_match_loaded callable returns True both when nothing is loaded
        and when the paths match, so it cannot tell the two apart).
        """
        if self._data_paths_popup_shown:
            return
        if snapshot_loaded:
            return
        cache_ok = bool(self.cache_var.get()) and _is_dir(self.cache_var.get())
        stats_ok = bool(self.stats_var.get()) and _is_file(self.stats_var.get())
        if cache_ok and stats_ok:
            return
        self._data_paths_popup_shown = True
        # Saved settings that point at dead folders get the dead-paths note;
        # anything else is a first run (or a partial guess).
        note = (self._DATA_PATHS_DEAD_NOTE if had_saved_paths
                else self._DATA_PATHS_FIRST_RUN_NOTE)
        self.open(note=note)

    def choose_cache(self):
        path = filedialog.askdirectory(title="Select the ITGmania Cache/Songs folder")
        if path:
            self.cache_var.set(path)
            self._saved_while_open = True
            self.save_settings()

    def choose_stats(self):
        path = filedialog.askopenfilename(title="Select player Stats.xml", filetypes=[("Stats.xml", "Stats.xml"),
                                                                                       ("XML files", "*.xml"),
                                                                                       ("All files", "*.*")])
        if path:
            self.stats_var.set(path)
            self._saved_while_open = True
            self.save_settings()

    def choose_install_songs(self):
        """Pick the install Songs folder, or the install root above it.

        D6: the picker accepts Program/ITGmania.exe or a Songs folder.
        The file dialog comes first; cancelling it offers the folder
        dialog instead. The stored value is always a Songs folder:
        picking the exe stores <install>/Songs, picking the install
        root stores its Songs folder, picking a Songs folder stores
        it directly. A pick that is neither gets a note instead of
        being stored. Leaving the row empty means "discover it" (D6).
        """
        exe = filedialog.askopenfilename(
            title="Select ITGmania.exe (Cancel to pick a folder instead)",
            filetypes=[("ITGmania.exe", "ITGmania.exe"),
                       ("Executable files", "*.exe"),
                       ("All files", "*.*")])
        if exe:
            songs = install_songs_dir_for_exe(exe)
            if songs is not None:
                self.install_songs_var.set(str(songs))
                self._saved_while_open = True
                self.save_settings()
            else:
                self.set_note(self._INSTALL_SONGS_INVALID_EXE_NOTE)
            return
        path = filedialog.askdirectory(title="Select the install Songs folder")
        if not path:
            return
        picked = Path(path)
        songs = picked / "Songs"
        if songs.is_dir():
            self.install_songs_var.set(str(songs))
        elif picked.name == "Songs" and picked.is_dir():
            self.install_songs_var.set(path)
        else:
            self.set_note(self._INSTALL_SONGS_INVALID_FOLDER_NOTE)
            return
        self._saved_while_open = True
        self.save_settings()

    def choose_courses(self):
        """Pick the Courses folder (Proposal 0040).

        The picker starts in the currently resolved folder when
        one exists — the derived folder included, so choosing the
        folder the app already found is one click. Leaving the
        row empty means "derive it".
        """
        options = {}
        provider = getattr(self, "_courses_dir_provider", None)
        resolved = provider()[0] if provider is not None else None
        if resolved and _is_dir(resolved):
            options["initialdir"] = resolved
        path = filedialog.askdirectory(
            title="Select the Courses folder", **options)
        if path:
            self.courses_var.set(path)
            self._saved_while_open = True
            self.save_settings()

    def _path_row(self, parent, label, variable, command):
        row = tk.Frame(parent, bg=theme.BG_PANEL)
        row.pack(fill="x", pady=scale_pixels(3, self.dpi_scale))
        tk.Label(row, text=label, width=17, anchor="w", bg=theme.BG_PANEL, fg=theme.TEXT_FIELD_LABEL,
                 font=theme.FONT_BODY).pack(side="left")
        entry = self.entry_factory(row, "", variable)
        entry.pack(side="left", fill="x", expand=True, padx=scale_pixels(8, self.dpi_scale))
        self.button_factory(row, "Browse…", command).pack(side="left")
        return entry

    def _load(self):
        """Load the library from the dialog's paths, or name what is wrong.

        With an invalid path the dialog stays open and the note says which
        side is wrong, instead of closing onto a Load that would only open
        the dialog again.
        """
        cache, stats = Path(self.cache_var.get()), Path(self.stats_var.get())
        if not cache.is_dir() or not stats.is_file():
            self.set_note(invalid_paths_note(cache, stats))
            return
        self.close(keep_required=True)
        self.load_callback()
