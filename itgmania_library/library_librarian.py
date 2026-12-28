"""The shell: the main window, the menu, and the app's entry point.

LibraryApp builds the window and wires the app together. It creates
the two stores (the snapshot store and the settings store) and the Tk
variables seeded from the saved settings, then constructs every
component — the loader, the filter, the table, the song page, the
distribution panel, the course builder, the Advanced Search dialog
and the Data paths dialog — and subscribes the table refresh to the
filter's change notification. The menu, the settings save, the CSV
export and the About dialog live here, and so does the song-page
opening: the shell resolves the song's media, holds the one preview
player, and hands the page its play, stop and open-folder callbacks.

The shell is thin on purpose: load and sync are thin load_data /
sync_scores delegation to the loader, and any behaviour that needs
the window lives in a component while anything that does not need it
lives in a Tk-free data module. The startup order is part of the
contract: the window, then the stores, then the variables, then the
components, then the loader starts and the saved snapshot loads once
the window has painted. main() declares DPI awareness, builds the
root window and the app, and runs the event loop; launch.py imports
main().

Tests: tests/test_library_librarian.py (including the live window
tests and the song-page tests).
"""

from __future__ import annotations

import csv
import os
import queue
import sys
import threading

try:
    from PIL import ImageTk
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
except ImportError:
    ImageTk = None
    tk = None
    filedialog = None
    messagebox = None
    ttk = None
from pathlib import Path

# The release number, shown in Help > About. Keep it equal to the newest heading in CHANGELOG.md (a test checks).
__version__ = "1.5.0"

from itgmania_library import theme
from itgmania_library.advanced_search import AdvancedSearch
from itgmania_library.course_builder import CourseBuilder
from itgmania_library.data_paths_dialog import DataPathsDialog
from itgmania_library.library_course_management import (
    resolve_courses_dir,
)
from itgmania_library.library_filter import (
    LibraryFilter,
    compute_choices,
    picks_for_settings,
    read_saved_picks,
)
from itgmania_library.library_loader import LibraryLoader
from itgmania_library.library_media import (
    SongPreviewPlayer,
    build_song_media,
    charts_for_song,
    find_install_songs_dir,
    open_song_folder,
    packages_dirs,
    player_available,
    root_mount_dirs,
    song_roots,
)
from itgmania_library import library_packs
from itgmania_library.library_images import ImageCache
from itgmania_library.library_table import LibraryTable
from itgmania_library.library_tree import LibraryTree
from itgmania_library.multi_select_button import MultiSelectButton
from itgmania_library.song_page import SongPage
from itgmania_library.distribution_panel import DistributionPanel
from itgmania_library.library_constants import (
    APP_NAME, COLUMN_GROUPS, DEFAULT_VISIBLE_COLUMNS, HEADERS)
from itgmania_library.library_geometry import (
    canonical_geometry,
    decide_main_window_save,
    declare_dpi_awareness,
    dpi_scale_factor,
    opening_geometry,
    parse_window_geometry,
    parse_window_size,
    saved_geometry_visible,
    scale_geometry,
    scale_pixels,
    work_area_of,
)
from itgmania_library.library_fonts import load_fonts
from itgmania_library.window_placement import WindowPlacement
from itgmania_library.library_sources import (
    _normalized_source_path,
    cache_dir_candidates,
    discover_profiles,
    first_existing_directory,
    profile_display_for,
    profile_display_values,
    profile_stats_path,
)
from itgmania_library.library_stores import (
    LIBRARY_CACHE_SCHEMA_VERSION,
    ManifestStore,
    SettingsStore,
    SnapshotStore,
    _migrate_config_dir,
    _settings_file_path,
    _valid_window_geometry,
    _valid_window_position,
)


def _pack_data_roots(cache_dir, install_songs_dir):
    """The (song roots, mount dirs, Packages dirs) for a pack read.

    A small composition (Proposal 0025, D8; Proposal 0026, D1): the
    cache dir gives the user-data root, and the saved install Songs
    folder gives the install root. It runs on the UI thread, because
    it needs the settings values, but it only does a handful of path
    checks and two small INI reads — the slow part, reading each
    pack's Pack.ini, stays on the worker in `library_packs`. The
    mount dirs are the engine's `/` mounts (install root plus
    AdditionalFolders parents, library_media.root_mount_dirs), so a
    `../../` Banner= value lists the install folder and the
    AdditionalFolders entries. The Packages dirs are the folders
    whose archives mount at `/` (library_media.packages_dirs,
    Proposal 0033); only the derivation runs here — walking them
    and reading archive indexes stays on the worker, lazily. Not
    quite everything the game lists at `/`: the user-data
    subfolders at `/Themes`, `/Save`, … are not modeled; with a
    bare Songs folder the install root is unknown, so the
    install folder and its Packages folder are not listed.
    """
    cache_path = (Path(cache_dir) if cache_dir
                  else first_existing_directory(cache_dir_candidates()))
    songs_dir, install_root = find_install_songs_dir(
        (install_songs_dir or "").strip() or None)
    return (song_roots(cache_path, install_root=install_root,
                       install_songs_dir=songs_dir),
            root_mount_dirs(cache_path, install_root=install_root),
            packages_dirs(cache_path, install_root=install_root))


class LibraryApp:
    # Defaults for state that is only set later, so every instance has these attributes.
    # The display scale factor (1.0 at 100% DPI): bare instances in tests
    # have no window to measure, so they read canonical units as-is.
    _dpi_scale = 1.0
    # The main window's remembered place (Proposal 0023): the saved
    # geometry and maximized flag, loaded at startup and written at
    # exit; the tracked last-normal-geometry, last-shown-maximized and
    # opening baseline, seeded by the placement step. The <Configure>
    # binding keeps the tracked value current; the <Map> binding
    # settles the baseline once, when the window is first shown.
    # Bare instances in tests have no window to place, so these read
    # as "never placed".
    main_window_geometry = None
    main_window_maximized = False
    _main_window_last_geometry = None
    _main_window_last_maximized = False
    _main_window_opening_geometry = None
    _main_window_baseline_settled = False

    def __init__(self, root: tk.Tk):
        self.root = root
        self._init_window()
        self._init_stores()
        self._place_main_window()
        self._init_variables()
        self._declare_late_state()
        self._init_dialog()
        self._style()
        self._build()
        self._init_loader()

    def _init_window(self):
        """Set up the main window itself.

        Needs: self.root. Provides: the title, the DPI scale factor
        (self._dpi_scale), the minimum size, the background. The opening
        geometry is set by _place_main_window, once the settings exist,
        not here (Proposal 0023).
        """
        self.root.title(APP_NAME)
        # The display scale factor (issue #51): 1.0 at 100% DPI, 1.5 at
        # 150%. Every pixel number below is stored in canonical 100%
        # units and scaled here, at the point it reaches the window.
        self._dpi_scale = dpi_scale_factor(self.root.winfo_fpixels("1i"))
        self.root.minsize(scale_pixels(theme.WINDOW_MIN_SIZE[0], self._dpi_scale),
                          scale_pixels(theme.WINDOW_MIN_SIZE[1], self._dpi_scale))
        self.root.configure(bg=theme.BG_WINDOW)

    def _init_stores(self):
        """Create the three stores that own the files on disk.

        Needs: nothing built yet. Provides: self.settings_path,
        self._snapshot_store (library_cache.json), self._manifest_store
        (library_cache_manifest.json), self._settings_store
        (settings.json) and self.saved_settings, the settings read once.
        """
        # The config dir moved with the rename (proposal 0015): migrate it
        # once before anything reads settings or the snapshot.
        self.settings_path = _migrate_config_dir(self._settings_file_path())
        # The snapshot store owns library_cache.json (proposal 0008); its
        # path is derived once here from the settings path, and it is built
        # against the current schema version.
        self._snapshot_store = SnapshotStore(
            self.library_cache_path, HEADERS, LIBRARY_CACHE_SCHEMA_VERSION)
        # The manifest store owns library_cache_manifest.json (proposal
        # 0018); its path is derived the same way, from the settings path.
        self._manifest_store = ManifestStore(self.library_cache_manifest_path)
        # The settings store owns settings.json (proposal 0008). Loading it
        # seeds the store's dedup baseline; a failure is remembered on the
        # store (last_read_error) and reported once the window is built
        # (_report_discarded_settings), since the file is read before the
        # status line exists.
        self._settings_store = SettingsStore(self.settings_path)
        self.saved_settings = self._settings_store.load()

    def _place_main_window(self):
        """Place the main window where it was left, or centered in the work area.

        Needs: self.root, self._dpi_scale, self.saved_settings. Provides:
        the root's opening geometry and maximized state, the saved
        main-window attributes, and the tracked last-normal-geometry,
        last-shown-state and opening-baseline attributes. Runs immediately
        after _init_stores, before _init_variables, so the geometry is set
        before any widget is built (Proposal 0023). The root is not mapped
        until mainloop, so placing it here shows no flash.
        """
        saved = self._valid_main_window_geometry(
            self.saved_settings.get("main_window_geometry"))
        saved_maximized = bool(self.saved_settings.get("main_window_maximized", False))
        self.main_window_geometry = saved
        self.main_window_maximized = saved_maximized
        # The desktop box, from the root's virtual-desktop readings (the
        # same readings WindowPlacement._surroundings uses for the dialogs).
        left = self.root.winfo_vrootx()
        top = self.root.winfo_vrooty()
        desktop = (left, top, left + self.root.winfo_vrootwidth(),
                   top + self.root.winfo_vrootheight())
        # The work area: the monitor holding the saved place when it is
        # visible there, the primary's when it is not or nothing is saved
        # (Proposal 0023, D3). The saved point is in canonical 100%
        # units; MonitorFromPoint takes physical pixels, so it is scaled
        # first. Off Windows the lookup returns None and the opening
        # rule falls back to the desktop.
        work_area = work_area_of()
        if saved is not None:
            parsed = parse_window_geometry(saved)
            if parsed is not None:
                point = (scale_pixels(parsed[2], self._dpi_scale),
                         scale_pixels(parsed[3], self._dpi_scale))
                saved_work_area = work_area_of(point=point)
                if saved_geometry_visible(saved, desktop, self._dpi_scale,
                                          saved_work_area, theme.WINDOW_MIN_SIZE):
                    work_area = saved_work_area
        default_size = parse_window_size(
            scale_geometry(theme.WINDOW_DEFAULT_GEOMETRY, self._dpi_scale))
        geometry = opening_geometry(
            saved, default_size, desktop, self._dpi_scale, anchor=None,
            work=work_area or desktop, min_size=theme.WINDOW_MIN_SIZE)
        self.root.geometry(geometry)
        if saved_maximized:
            # After the geometry is set, so the restored normal geometry
            # is the one behind the maximized window. Some platforms
            # maximize through an attribute, not a state (Proposal 0023,
            # item 5): a saved maximized flag copied to such a machine
            # must not crash startup.
            try:
                self.root.state("zoomed")
            except tk.TclError:
                pass
        canonical = canonical_geometry(geometry, self._dpi_scale)
        self._main_window_opening_geometry = canonical
        self._main_window_last_geometry = canonical
        self._main_window_last_maximized = saved_maximized
        self._main_window_baseline_settled = False
        self.root.bind("<Configure>", self._on_main_window_configure)
        self.root.bind("<Map>", self._on_main_window_map)

    def _on_main_window_configure(self, event):
        """Track the main window's place and shown state (Proposal 0023, D4).

        A binding on the root also receives every descendant's Configure
        events, so only the root's own events count; a resize drag costs
        one assignment per event and no I/O, and nothing is written here.
        The baseline is not touched here: the first normal Configure
        can be the owner's first move, and refining the baseline to it
        would lose the move. An unsettled (1x1) reading records
        nothing. Nothing is tracked before the first Map settles the
        baseline: the placement Configure fires while the window is
        still unmapped and can report "normal" (on Windows), which
        would clear the maximized flag seeded from a saved maximized
        launch. The Map settles before the owner can act, so nothing
        the owner does is lost.
        """
        if (event.widget is not self.root
                or not self._main_window_baseline_settled):
            return
        state = self.root.state()
        if state == "normal":
            geometry = self.root.geometry()
            parsed = parse_window_geometry(geometry)
            if parsed is None or parsed[0] <= 1 or parsed[1] <= 1:
                return
            self._main_window_last_geometry = canonical_geometry(
                geometry, self._dpi_scale)
            self._main_window_last_maximized = False
        elif state == "zoomed":
            self._main_window_last_maximized = True
        # "iconic" (minimized) records nothing: minimizing does not clear
        # a saved maximized flag.

    def _on_main_window_map(self, event):
        """Settle the opening baseline when the window is first shown.

        The geometry the window manager actually gives can differ from
        the geometry requested (Proposal 0023, D4): the baseline — and
        the tracked last-normal-geometry, which at the opening is the
        same geometry — must be the geometry the window opened with, so
        a close without a move compares against the placed geometry,
        not the requested one. The proposal sketched this at first
        idle, but before the content is laid out geometry() still reads
        1x1, and an idle callback that reschedules until the size
        settles spins the idle queue without end (observed under Xvfb);
        a <Configure> is no better, because the placement Configure
        fires while the window is still unmapped and no Configure
        follows the mapping. The <Map> event fires once, when the
        window becomes visible, with the state normal and the geometry
        settled — the window actually placed. Only while normal: the
        geometry() reading of a zoomed root is the stale pre-maximize
        value, so for a window that opens maximized the seeded values
        stand. The baseline settles on the first Map either way, so a
        later Map (after a minimize and restore) never redefines it
        to a place the owner moved to.
        """
        if event.widget is not self.root:
            return
        if self._main_window_baseline_settled:
            return
        self._main_window_baseline_settled = True
        if self.root.state() != "normal":
            return
        geometry = self.root.geometry()
        parsed = parse_window_geometry(geometry)
        if parsed is None or parsed[0] <= 1 or parsed[1] <= 1:
            return
        canonical = canonical_geometry(geometry, self._dpi_scale)
        self._main_window_opening_geometry = canonical
        self._main_window_last_geometry = canonical

    def _init_variables(self):
        """Create the Tk variables, seeded from the saved settings.

        Needs: self.saved_settings. Provides: the path, filter, search,
        column-visibility, group-visibility and distribution variables.
        """
        default_cache = first_existing_directory(cache_dir_candidates())
        default_stats = Path.cwd() / "Stats.xml"
        self.cache_var = tk.StringVar(value=self.saved_settings.get(
            "cache_dir", str(default_cache) if default_cache is not None else ""))
        self.stats_var = tk.StringVar(value=self.saved_settings.get(
            "stats_file", str(default_stats) if default_stats.is_file() else ""))
        # The install Songs folder (Proposal 0025, D6): empty means
        # "not set, discover it", and discovery falls back to the
        # registry, the .smzip association, and the common paths.
        self.install_songs_var = tk.StringVar(value=self.saved_settings.get(
            "install_songs_dir", ""))
        self._watch_install_songs()
        # The Courses folder (Proposal 0040): empty means "derive
        # it" from the cache path, then the install root. A
        # settings file predating the key loads with "".
        self.courses_var = tk.StringVar(value=self.saved_settings.get(
            "courses_dir", ""))
        self.search_var = tk.StringVar()
        # The dropdown pick sets (proposal 0032), read from settings
        # here and handed to the filter in _build; the filter owns
        # them from then on. The filter-bar controls are
        # MultiSelectButtons, built in _build over these sets.
        self._initial_pack_picks = read_saved_picks(
            self.saved_settings.get("filter_pack"), "All packs")
        self._initial_type_picks = read_saved_picks(
            self.saved_settings.get("filter_type"), "All types")
        self._initial_difficulty_picks = read_saved_picks(
            self.saved_settings.get("filter_difficulty"),
            "All difficulties")
        # The playlist picks (Proposal 0034) persist like the other
        # dropdowns: one global list, pruned to the loaded profile's
        # playlist names on every delivery.
        self._initial_playlist_picks = read_saved_picks(
            self.saved_settings.get("filter_playlist"),
            "All playlists")
        self.scored_var = tk.BooleanVar(value=False)
        # Favorites only (Proposal 0030) is a session lens like Scored
        # only: it starts off and is not persisted.
        self.favorites_var = tk.BooleanVar(value=False)
        saved_visibility = self.saved_settings.get("column_visibility", {})
        if not isinstance(saved_visibility, dict):
            saved_visibility = {}
        # A column with no saved choice follows the default set; saved choices are always kept.
        self.column_visibility = {
            column: tk.BooleanVar(value=saved_visibility.get(column)
                                  if isinstance(saved_visibility.get(column), bool)
                                  else column in DEFAULT_VISIBLE_COLUMNS)
            for column in HEADERS
        }
        if not any(variable.get() for variable in self.column_visibility.values()):
            self.column_visibility[HEADERS[0]].set(True)
        # One check box per group in the Columns menu; it is checked while every column of the group is shown.
        self.group_visibility = {group: tk.BooleanVar() for group in COLUMN_GROUPS}
        self.show_distribution_panel = tk.BooleanVar(
            value=bool(self.saved_settings.get("show_distribution", False))
        )
        # The pack/series tree view (Proposal 0025, stage 2): off by
        # default, so the flat table is what a fresh session shows.
        # Persisted like the distribution panel's visibility.
        self.show_tree_view = tk.BooleanVar(
            value=bool(self.saved_settings.get("show_tree_view", False))
        )
        saved_metric = self.saved_settings.get("distribution_metric", "Meter")
        self.distribution_metric = tk.StringVar(
            value=saved_metric if saved_metric in ("Meter", "Difficulty", "BPM") else "Meter"
        )

    def _declare_late_state(self):
        """Declare, as None, every attribute that a later step fills in.

        Needs: nothing. Provides: the names _build, _init_loader and the
        dialogs assign later, listed in one place with who fills each.
        """
        # Attributes that are filled in after this point. Declaring them here lists everything the window
        # holds in one place; the comments name where each one is filled in.
        # Widgets and variables created by _build(); None until then:
        self.status = None
        self.search_entry = None
        self._filter = None  # the filter pipeline, built in _build once the search bar exists
        self._table = None  # the song table, built in _build after the filter and the panel
        self._tree = None  # the pack/series tree, built in _build beside the table
        # The shared image cache, built in _build before the page and the tree.
        self._image_cache = None
        # The pack → PackInfo mapping, read on a load and on view open
        # (Proposal 0025, D8).
        self._pack_data = {}
        # The loader is built last, by _init_loader. Until then the dialog's
        # delegates and the buttons read this attribute only when clicked,
        # and Tk delivers no click before mainloop (proposal 0014).
        self._loader = None  # the load/sync engine, built by _init_loader
        self.advanced_button = None
        self.export_button = None
        self.scored_check = None
        self.favorites_check = None
        self.pack_filter = None
        self.type_filter = None
        self.diff_filter = None
        self.playlist_filter = None
        # The dropdown choice lists from the last delivery (proposal
        # 0032; playlists from Proposal 0034), handed to the
        # filter-bar controls in load order.
        self._filter_choices = ([], [], [], [])
        self.dist_button = None
        self.content_frame = None
        # The profile selector (proposal 0027, D3), built in _build:
        # its variable, the dropdown, and the shown-value ↔ folder maps
        # rebuilt on each refresh.
        self.profile_var = None
        self._profile_combo = None
        self._profile_folder_by_shown = {}
        self._profile_shown_by_folder = {}
        self.table_frame = None
        # The pack/series tree's frame, built in _build beside the table frame.
        self.tree_frame = None
        self.progress = None
        self.count_label = None
        self.load_button = None
        self._course_button = None
        self._file_menu = None  # the File menu, built in _build_menubar
        # Window geometry remembered for the two dialogs, set in _build:
        self.course_geometry = None
        self.advanced_search_geometry = None
        self.song_page_geometry = None
        # The saved fresh course queue record (Proposal 0042), seeded
        # from settings in _build before the builder is constructed;
        # None when settings hold no record. The raw value is carried
        # as-is, future and malformed records included: the builder
        # decides what it means when it opens.
        self.course_queue = None
        # Dialogs: a window attribute is None while that dialog is closed. The course builder is a
        # separate component (course_builder.py) that owns its window and queue; it is created in
        # _build, once the status variable exists. The Advanced Search component
        # (advanced_search.py) and the distribution panel component (distribution_panel.py)
        # follow the same pattern.
        self.advanced_search = None
        self.about_window = None
        self.course_builder = None
        self.distribution_panel = None
        # The song page (song_page.py, proposal 0011 stage 3): built in
        # _build, once, and re-raised by show(); None until then. The
        # preview player (stage 4) is built with it; the media record
        # for the song the page is showing is kept for the play callback,
        # which needs the song's music length to normalize the window.
        self.song_page = None
        self._preview_player = None
        self._song_media = None
        # The song the page is showing, by "Course path" (issue #263):
        # the anchor Previous/Next walks from. None while no page
        # has been opened.
        self._song_page_course_path = None

    def _init_dialog(self):
        """Build the Data paths dialog, before the loader that drives it.

        Needs: the path variables, _save_settings, the widget factories and
        the DPI scale. Provides: self._data_paths_dialog.
        """
        # The dialog and the loader need each other: the dialog calls the
        # loader's load and path check, and the loader drives the dialog. One
        # has to be built first, so the dialog gets two shell delegates that
        # read self._loader when called (proposal 0009; 0014 Q6). The late-bound
        # references in this window, all safe because Tk runs no callback
        # before mainloop:
        #   - these two delegates and the buttons/menu items bound to load_data,
        #     sync_scores and export_csv read self._loader;
        #   - the Course Builder's two row delegates read self._table, which
        #     _build creates after the builder;
        #   - the Distribution Panel's table-frame callable (proposal 0005 Q5)
        #     reads self.table_frame, created after the panel.
        self._data_paths_dialog = DataPathsDialog(
            self.root, self.cache_var, self.stats_var,
            getattr(self, "install_songs_var", None),
            getattr(self, "courses_var", None),
            load_callback=self.load_data,
            save_settings=self._save_settings,
            button_factory=self._button, entry_factory=self._entry,
            dpi_scale=self._dpi_scale,
            paths_match_loaded=self._paths_match_loaded,
            courses_dir_provider=self._courses_dir_provider)

    def _init_loader(self):
        """Build the loader, report discarded settings, and start the loader.

        Needs: the status, progress and Load button made in _build, the
        dialog, and the stores. Provides: self._loader, started. The order is
        part of the contract: report any discarded settings first, then start.
        """
        saved = self.saved_settings
        self._loader = LibraryLoader(
            snapshot_store=self._snapshot_store,
            manifest_store=self._manifest_store,
            cache_var=self.cache_var,
            stats_var=self.stats_var,
            status=self.status,
            progress=self.progress,
            load_button=self.load_button,
            set_sync_menu_state=self._set_sync_menu_state,
            on_library_changed=self._on_library_changed,
            on_nothing_loaded=self._on_nothing_loaded,
            on_switch_succeeded=self._on_switch_succeeded,
            on_switch_failed=self._on_switch_failed,
            report_discarded_settings=self._report_discarded_settings,
            save_settings=self._save_settings,
            dialog=self._data_paths_dialog,
            had_saved_paths=bool(saved.get("cache_dir")
                                 or saved.get("stats_file")),
            root=self.root)
        self._report_discarded_settings()
        self._loader.start()

    def _style(self):
        style = ttk.Style()
        style.theme_use("clam")
        style.configure("Treeview", background=theme.BG_TABLE, foreground=theme.TEXT_TABLE, fieldbackground=theme.BG_TABLE,
                        rowheight=scale_pixels(theme.TABLE_ROW_HEIGHT, self._dpi_scale), borderwidth=0, font=theme.FONT_BODY)
        style.configure("Treeview.Heading", background=theme.BG_TABLE_HEADING, foreground=theme.TEXT_HEADING, relief="flat",
                        font=theme.FONT_BODY_BOLD)
        style.map("Treeview", background=[("selected", theme.SELECTION_BG)], foreground=[("selected", theme.TEXT_ON_ACCENT)])
        style.configure("TCombobox", fieldbackground=theme.BG_INPUT, background=theme.BG_INPUT, foreground=theme.TEXT_PRIMARY)
        style.map(
            "TCombobox",
            fieldbackground=[
                ("readonly", "focus", theme.BG_INPUT),
                ("readonly", "pressed", theme.BG_INPUT),
                ("readonly", theme.BG_INPUT),
                ("focus", theme.BG_INPUT),
                ("pressed", theme.BG_INPUT),
                ("active", theme.BG_INPUT),
            ],
            foreground=[
                ("disabled", theme.TEXT_DISABLED),
                ("readonly", "focus", theme.TEXT_PRIMARY),
                ("readonly", "pressed", theme.TEXT_PRIMARY),
                ("readonly", theme.TEXT_PRIMARY),
                ("focus", theme.TEXT_PRIMARY),
                ("pressed", theme.TEXT_PRIMARY),
                ("active", theme.TEXT_PRIMARY),
            ],
            selectbackground=[("readonly", theme.ACCENT_BG), ("focus", theme.ACCENT_BG)],
            selectforeground=[("readonly", theme.WHITE), ("focus", theme.WHITE)],
            background=[("pressed", theme.BG_INPUT), ("active", theme.BG_INPUT)],
            arrowcolor=[("disabled", theme.TEXT_DISABLED), ("!disabled", theme.TEXT_PRIMARY)],
        )
        style.configure("Horizontal.TProgressbar", troughcolor=theme.BG_TABLE_HEADING, background=theme.ACCENT)
        self.root.option_add("*TCombobox*Listbox.background", theme.BG_INPUT)
        self.root.option_add("*TCombobox*Listbox.foreground", theme.TEXT_PRIMARY)
        self.root.option_add("*TCombobox*Listbox.selectBackground", theme.ACCENT_BG)
        self.root.option_add("*TCombobox*Listbox.selectForeground", theme.WHITE)

    def _layout_seed(self):
        """The seed dict the table is built from, read from settings.

        The sort_keys entry is passed through with no default: a missing
        key reaches the table as None (Pack ascending), while a present-
        but-empty list reaches it as [] (unsorted, Proposal 0024). A
        default here would erase that distinction, so there is none —
        the headless LayoutSeedTests pin this (issue #292).
        """
        return {"column_order": self.saved_settings.get("column_order", []),
                "column_widths": self.saved_settings.get("column_widths", {}),
                "sort_keys": self.saved_settings.get("sort_keys")}

    def _build(self):
        top = tk.Frame(self.root, bg=theme.BG_WINDOW, padx=scale_pixels(18, self._dpi_scale), pady=scale_pixels(14, self._dpi_scale))
        top.pack(fill="x")
        tk.Label(top, text=APP_NAME, fg=theme.TEXT_TITLE, bg=theme.BG_WINDOW,
                 font=theme.FONT_APP_TITLE).pack(side="left")
        # The profile selector (proposal 0027, D3): a readonly dropdown
        # in the top row between the title and the status messages, so
        # picking a profile switches the scores without a Load.
        tk.Label(top, text="Profile", fg=theme.TEXT_MUTED, bg=theme.BG_WINDOW,
                 font=theme.FONT_BODY).pack(
                     side="left",
                     padx=(scale_pixels(8, self._dpi_scale),
                           scale_pixels(4, self._dpi_scale)))
        self.profile_var = tk.StringVar()
        self._profile_combo = self._combo(top, self.profile_var, [])
        self._profile_combo.pack(side="left",
                                 padx=scale_pixels(4, self._dpi_scale))
        self._profile_combo.bind("<<ComboboxSelected>>",
                                 self._on_profile_selected)
        # A wheel over the focused combobox would otherwise change the
        # value and fire <<ComboboxSelected>> — a switch the user never
        # asked for. Returning "break" swallows the scroll.
        self._profile_combo.bind("<MouseWheel>", lambda _event: "break")
        self._profile_combo.configure(postcommand=self._refresh_profile_values)
        self._refresh_profile_selector()
        self.status = tk.StringVar(value="No saved library yet. Choose File → Data paths…, then Load / refresh.")
        tk.Label(top, textvariable=self.status, fg=theme.TEXT_MUTED, bg=theme.BG_WINDOW,
                 font=theme.FONT_BODY).pack(side="right", padx=scale_pixels(8, self._dpi_scale))
        # The course builder component (course_builder.py):
        # created here because it needs the status variable
        # above; the Build course button below calls its
        # open_dialog directly. The geometry it opens with
        # comes from settings (issue #25); it is initialized
        # here, before any save can run, so a session that
        # never opens the dialog carries the stored value
        # through unchanged. The saved fresh queue record
        # (Proposal 0042) is seeded the same way, raw: a future
        # or malformed value is carried through every save
        # until the builder opens and decides what it means, so
        # seeding must not validate it away.
        self.course_geometry = self._valid_course_geometry(
            self.saved_settings.get("course_geometry"))
        self.course_queue = self.saved_settings.get("course_queue")
        # The Proposal 0035 inputs are lambdas evaluated at click
        # time: the builder is built here, before the filter and
        # table exist, so bound methods captured now would read
        # state that is not there yet.
        self.course_builder = CourseBuilder(
            self.root, self.status, self._button,
            self._selected_rows_for_course,
            self._library_rows_for_course,
            saved_geometry=self.course_geometry,
            report_geometry=self._course_geometry_changed,
            dpi_scale=self._dpi_scale,
            filtered_rows=lambda: self._table.display_rows(),
            playlist_names=lambda: self._filter.playlist_names(),
            playlist_records=lambda name: self._filter.playlist_records(name),
            chart_picks=lambda: (self._filter.type_picks(),
                                 self._filter.difficulty_picks()),
            chart_choices=lambda: compute_choices(
                self._library_rows_for_course())[1:],
            display_order_rows=lambda: self._table.sorted_rows(
                self._library_rows_for_course()),
            courses_dir_provider=self._courses_dir_provider,
            open_data_paths=self.open_data_paths_dialog,
            saved_queue=self.course_queue,
            report_queue=self._report_course_queue,
            library_loaded=self._library_loaded)
        # The Advanced Search component (advanced_search.py): it edits the search variable's
        # text through its field form; the Advanced… button below calls its open_dialog directly.
        self.advanced_search_geometry = self._valid_advanced_search_geometry(
            self.saved_settings.get("advanced_search_geometry"))
        self.advanced_search = AdvancedSearch(self.root, self._entry, self._button, self._combo, self.search_var,
                                              saved_geometry=self.advanced_search_geometry,
                                              report_geometry=self._advanced_search_geometry_changed,
                                              dpi_scale=self._dpi_scale)
        # The main window's X button goes through the same exit path as File → Exit (issue #87).
        self.root.protocol("WM_DELETE_WINDOW", self._close_app)
        bar = tk.Frame(self.root, bg=theme.BG_WINDOW, padx=scale_pixels(18, self._dpi_scale), pady=scale_pixels(12, self._dpi_scale))
        bar.pack(fill="x")
        tk.Label(bar, text="Search", fg=theme.TEXT_MUTED, bg=theme.BG_WINDOW, font=theme.FONT_BODY).pack(side="left", padx=(0, scale_pixels(6, self._dpi_scale)))
        self.search_entry = self._entry(bar, "", self.search_var)
        self.search_entry.pack(side="left", fill="x", expand=True, padx=(0, scale_pixels(4, self._dpi_scale)))
        self.advanced_button = self._button(
            bar, "Advanced…", self.advanced_search.open_dialog)
        self.advanced_button.pack(
            side="left", padx=(0, scale_pixels(8, self._dpi_scale)))
        self.load_button = self._button(
            bar, "Load / refresh", self.load_data, primary=True)
        self.load_button.pack(
            side="left", padx=scale_pixels(4, self._dpi_scale))
        self.export_button = self._button(
            bar, "Export CSV", self.export_csv)
        self.export_button.pack(
            side="left", padx=scale_pixels(4, self._dpi_scale))
        self._course_button = self._button(
            bar, "Build course…", self.course_builder.open_dialog)
        self._course_button.pack(
            side="left", padx=scale_pixels(4, self._dpi_scale))
        # The filter controls sit in a second row (issue #386):
        # search and the action buttons keep the first row, so
        # every control stays reachable at the 900-pixel minimum
        # window width instead of the row overflowing and Tk
        # leaving the rightmost buttons unmapped. The
        # Distribution button still joins the first row further
        # down. The frame packs after the first row and before
        # the content frame below, which is what places it
        # between them.
        filter_bar = tk.Frame(
            self.root, bg=theme.BG_WINDOW,
            padx=scale_pixels(18, self._dpi_scale))
        filter_bar.pack(
            fill="x", pady=(0, scale_pixels(12, self._dpi_scale)))
        # The filter dropdowns (proposals 0032, 0034): a
        # MultiSelectButton each. A user tick in one replaces
        # that pick set and saves the settings at once
        # (proposals 0006, 0032); a chart click or a load prune
        # updates the controls silently through the filter
        # subscription below. Before any load their choices are
        # empty and they show the saved picks' summary or their
        # "All …" label; each delivery sets the choices.
        self.pack_filter = MultiSelectButton(
            filter_bar, choices=[],
            selected=self._initial_pack_picks,
            empty_label="All packs",
            on_change=lambda picks: self._on_filter_pick_changed(
                "pack", picks),
            button_factory=self._button, dpi_scale=self._dpi_scale)
        self.pack_filter.button.pack(
            side="left", padx=(0, scale_pixels(4, self._dpi_scale)))
        self.type_filter = MultiSelectButton(
            filter_bar, choices=[],
            selected=self._initial_type_picks,
            empty_label="All types",
            on_change=lambda picks: self._on_filter_pick_changed(
                "type", picks),
            button_factory=self._button, dpi_scale=self._dpi_scale)
        self.type_filter.button.pack(
            side="left", padx=scale_pixels(4, self._dpi_scale))
        self.diff_filter = MultiSelectButton(
            filter_bar, choices=[],
            selected=self._initial_difficulty_picks,
            empty_label="All difficulties",
            on_change=lambda picks: self._on_filter_pick_changed(
                "difficulty", picks),
            button_factory=self._button, dpi_scale=self._dpi_scale)
        self.diff_filter.button.pack(
            side="left", padx=scale_pixels(4, self._dpi_scale))
        self.playlist_filter = MultiSelectButton(
            filter_bar, choices=[],
            selected=self._initial_playlist_picks,
            empty_label="All playlists",
            on_change=lambda picks: self._on_filter_pick_changed(
                "playlist", picks),
            button_factory=self._button, dpi_scale=self._dpi_scale)
        self.playlist_filter.button.pack(
            side="left", padx=scale_pixels(4, self._dpi_scale))
        self.scored_check = tk.Checkbutton(
            filter_bar, text="Scored only",
            variable=self.scored_var, bg=theme.BG_WINDOW,
            fg=theme.TEXT_LABEL,
            activebackground=theme.BG_WINDOW,
            activeforeground=theme.TEXT_ON_ACCENT,
            selectcolor=theme.BG_INPUT, font=theme.FONT_BODY)
        self.scored_check.pack(
            side="left", padx=scale_pixels(9, self._dpi_scale))
        self.favorites_check = tk.Checkbutton(
            filter_bar, text="Favorites only",
            variable=self.favorites_var, bg=theme.BG_WINDOW,
            fg=theme.TEXT_LABEL,
            activebackground=theme.BG_WINDOW,
            activeforeground=theme.TEXT_ON_ACCENT,
            selectcolor=theme.BG_INPUT, font=theme.FONT_BODY)
        self.favorites_check.pack(
            side="left", padx=scale_pixels(9, self._dpi_scale))
        # The filter pipeline (proposal 0009 Step 5): constructed once the search bar
        # widgets it takes exist. It installs the variable traces itself; the app
        # subscribes the table refresh to its change notification.
        self._filter = LibraryFilter(
            self.search_var, self.scored_var, self.favorites_var,
            self._initial_pack_picks, self._initial_type_picks,
            self._initial_difficulty_picks,
            self.search_entry, self.root,
            playlist_picks=self._initial_playlist_picks)
        # The filter-bar controls follow the pick sets silently: a
        # chart click or a load prune updates their labels and ticks
        # without firing their change callbacks.
        self._filter.subscribe(self._sync_filter_controls)
        # The distribution panel component (distribution_panel.py): it owns the chart panel
        # beside the table. It reads the filter values through getter callbacks (proposal
        # 0031); its show/metric variables stay the app's own (the View menu binds one,
        # the settings save reads two), row pulls go through the filter, and the panel's
        # click/Clear changes come back through the filter's apply_chart_filter so they
        # batch into one refresh. Its widgets are built by build_panel, below, once their
        # parent exists.
        self.distribution_panel = DistributionPanel(
            button_factory=self._button,
            get_search_text=self.search_var.get,
            get_difficulty=self._filter.difficulty_picks,
            get_favorites_only=self.favorites_var.get,
            get_playlist_picks=self._filter.playlist_picks,
            show_distribution_panel=self.show_distribution_panel,
            distribution_metric=self.distribution_metric,
            filter_rows=self._filter.filter_rows,
            apply_chart_filter=self._filter.apply_chart_filter,
            save_settings=self._save_settings,
            dpi_scale=self._dpi_scale)
        # The label is the component's to set: build_panel (below) puts the saved state's
        # ◀/▶ text on the button, and the component rewrites it on every visibility change.
        self.dist_button = self._button(bar, "", self.distribution_panel.toggle)
        self.dist_button.pack(side="left", padx=scale_pixels(4, self._dpi_scale))
        self.content_frame = tk.Frame(self.root, bg=theme.BG_WINDOW)
        self.content_frame.pack(fill="both", expand=True, padx=scale_pixels(18, self._dpi_scale), pady=(0, scale_pixels(8, self._dpi_scale)))
        self.distribution_panel.build_panel(
            self.content_frame, self.dist_button,
            self._active_view_frame)
        self.table_frame = tk.Frame(self.content_frame, bg=theme.BG_WINDOW)
        self.table_frame.pack(side="left", fill="both", expand=True)
        self.count_label = tk.StringVar(value="0 charts")
        # The song page component (song_page.py, proposal 0011 stage 3):
        # built once at startup and re-raised by show(). Playback (stage
        # 4) runs through one preview player, handed to the page as its
        # play/stop callbacks; the callbacks are None when pygame-ce is
        # not installed, which is how the page knows to disable Play,
        # and the folder button stays disabled off Windows, where
        # os.startfile does not exist.
        self._preview_player = SongPreviewPlayer()
        player_on = player_available()
        play_callback = (self._play_preview if player_on else None)
        stop_callback = (self._stop_preview if player_on else None)
        # The place it was last moved or resized to comes from settings
        # (Proposal 0016); it is initialized here, before any save can run, so
        # a session that never opens the page carries the stored value through.
        self.song_page_geometry = self._valid_song_page_geometry(
            self.saved_settings.get("song_page_geometry"))
        # The shared image layer (Proposal 0025, stage 3): one cache
        # for the tree's banner strip and the song page, constructed
        # with ImageTk.PhotoImage (the Tk image the cache holds). It
        # is built here, before the song page and the tree, so both
        # take the same cache.
        self._image_cache = ImageCache(ImageTk.PhotoImage)
        self.song_page = SongPage(
            self.root, on_play=play_callback, on_stop=stop_callback,
            on_open_folder=open_song_folder if hasattr(os, "startfile") else None,
            dpi_scale=self._dpi_scale, button_factory=self._button,
            saved_geometry=self.song_page_geometry,
            report_geometry=self._song_page_geometry_changed,
            image_cache=self._image_cache,
            on_navigate=self._song_page_navigate)
        # The table (proposal 0009 Step 6): constructed after the filter
        # and the Distribution Panel, taking the filter and the panel's
        # show_rows; it subscribes its refresh to the filter's change
        # notification, so a filter change redraws the table. It does
        # not refresh while the tree view is active (Proposal 0025).
        self._table = LibraryTable(
            self.table_frame, self._filter, self._dpi_scale,
            self.column_visibility, self.group_visibility,
            self._layout_seed(),
            self.count_label, self._save_settings,
            self.distribution_panel.show_rows,
            on_open_row=self._open_song_page,
            on_display_changed=self._refresh_song_page_navigation,
            is_active=lambda: not self._tree_view_active())
        self._filter.subscribe(self._table.refresh_on_filter_change)
        # The pack/series tree (Proposal 0025, stage 2): a separate
        # widget in its own frame beside the table frame, hidden until
        # the view switch shows it. It subscribes its refresh to the
        # filter like the table, reads the pack data through the
        # mapping the app re-reads on a load and on view open, and
        # pushes the filtered chart rows to the panel through the same
        # show_rows callback, so the panel stays live in tree mode.
        self.tree_frame = tk.Frame(self.content_frame, bg=theme.BG_WINDOW)
        self._tree = LibraryTree(
            self.tree_frame, self._filter, self._dpi_scale,
            pack_data=lambda: self._pack_data,
            show_rows=self.distribution_panel.show_rows,
            on_open_song=self._open_song_page_for_rows,
            is_active=lambda: self._tree_view_active(),
            count_label=self.count_label,
            image_cache=self._image_cache,
            on_display_changed=self._refresh_song_page_navigation)
        self._filter.subscribe(self._tree.refresh_on_filter_change)
        if self._tree_view_active():
            self.table_frame.pack_forget()
            self.tree_frame.pack(side="left", fill="both", expand=True)
            self._refresh_pack_data()
            self._apply_view_controls()
            # Issue #312, Revision 2: an app that starts in tree mode
            # never switches, so the switch's focus move never runs —
            # focus the shown tree here, or Enter has nowhere to go
            # until the user clicks.
            self._focus_active_view()
        self.progress = ttk.Progressbar(self.root, mode="indeterminate", style="Horizontal.TProgressbar")
        self.progress.pack(fill="x", padx=scale_pixels(18, self._dpi_scale), pady=(0, scale_pixels(4, self._dpi_scale)))
        footer = tk.Frame(self.root, bg=theme.BG_WINDOW, padx=scale_pixels(18, self._dpi_scale), pady=scale_pixels(7, self._dpi_scale))
        footer.pack(fill="x")
        tk.Label(footer, textvariable=self.count_label, fg=theme.TEXT_MUTED, bg=theme.BG_WINDOW,
                 font=theme.FONT_BODY).pack(side="left")
        self._footer_hint = tk.Label(
            footer, text=self._footer_hint_text(),
            fg=theme.TEXT_FOOTER, bg=theme.BG_WINDOW,
            font=theme.FONT_BODY)
        self._footer_hint.pack(side="right")
        self._build_menubar()
        self._apply_view_controls()

    def _close_app(self):
        """The app's single exit path (issue #87): File → Exit and the main
        window's X button both land here. Destroying the root would tear
        down the course dialog without running its discard prompt, so ask
        the course builder first; if it says no, nothing is destroyed and
        the app stays exactly as it was. An approved exit with the dialog
        open also captures the dialog's geometry for next time (issue #25).
        The Advanced Search dialog needs no prompt; its geometry is
        captured the same way (issue #98). The main window's own place is
        captured the same way (Proposal 0023): only when the owner moved,
        resized or maximized it since it opened. The Data paths dialog
        is dismissed as Cancel first (#417): its rows edit the live
        path variables, so any geometry save below would otherwise
        capture an unfinished required-path edit into settings."""
        if self.course_builder is not None:
            if not self.course_builder.confirm_discard_for_app_exit():
                return
        dialog = getattr(self, "_data_paths_dialog", None)
        if dialog is not None:
            dialog.close()
        if self.course_builder is not None:
            self.course_builder.save_window_geometry()
        if self.advanced_search is not None:
            self.advanced_search.save_window_geometry()
        if self.song_page is not None:
            self.song_page.save_window_geometry()
        self._save_main_window_geometry()
        if getattr(self, "_loader", None) is not None:
            # Stop a scan still parsing: without this the window is
            # gone but the process waits for the queued pool work to
            # drain (Revision 1, Claude option A). The loader is
            # None only before _init_loader has built it; getattr
            # because bare test instances skip __init__.
            self._loader.cancel_scan()
        self.root.destroy()

    def _save_main_window_geometry(self):
        """Store the main window's place if the owner moved, resized
        or maximized it (Proposal 0023, D5).

        The tracked values are compared against the opening baseline and
        the saved flag; only what changed is stored, and only then is
        _save_settings called, so closing untouched writes nothing. A
        bare instance in tests has never been placed, so the decision is
        None and nothing is saved.
        """
        decision = decide_main_window_save(
            self._main_window_last_geometry, self._main_window_opening_geometry,
            self._main_window_last_maximized, self.main_window_maximized)
        if decision is None:
            return
        if "main_window_geometry" in decision:
            self.main_window_geometry = decision["main_window_geometry"]
        if "main_window_maximized" in decision:
            self.main_window_maximized = decision["main_window_maximized"]
        self._save_settings()

    def _course_geometry_changed(self, geometry):
        """The course window closed with a new geometry (issue #25): remember it in settings."""
        self.course_geometry = geometry
        self._save_settings()

    def _advanced_search_geometry_changed(self, geometry):
        """The Advanced Search window closed with a new geometry (issue #98): remember it in settings."""
        self.advanced_search_geometry = geometry
        self._save_settings()

    def _build_menubar(self):
        menubar = tk.Menu(self.root, tearoff=False)

        file_menu = tk.Menu(menubar, tearoff=False)
        file_menu.add_command(label="Load / refresh library", command=self.load_data)
        file_menu.add_command(label="Sync scores from Stats.xml", command=self.sync_scores)
        file_menu.add_command(label="Export CSV…", command=self.export_csv)
        file_menu.add_separator()
        file_menu.add_command(label="Data paths…", command=self.open_data_paths_dialog)
        file_menu.add_separator()
        file_menu.add_command(label="Exit", command=self._close_app)
        menubar.add_cascade(label="File", menu=file_menu)
        self._file_menu = file_menu  # the sync entry is disabled while a scan runs (issue #147)

        edit_menu = tk.Menu(menubar, tearoff=False)
        edit_menu.add_command(label="Find", accelerator="Ctrl+F", command=self._filter.focus_search)
        edit_menu.add_command(label="Advanced search…", accelerator="Ctrl+Shift+F", command=self.advanced_search.open_dialog)
        edit_menu.add_command(label="Clear search", accelerator="Esc",
                              command=self._filter.clear_search)
        menubar.add_cascade(label="Edit", menu=edit_menu)

        view_menu = tk.Menu(menubar, tearoff=False)
        # The pack/series tree view (Proposal 0025, stage 2): a view
        # mode switched from the flat table. It sits at the top, set
        # apart by a divider — Columns and Clear sort are a clear,
        # related pair below it, and the tree switch is not part of
        # that pair (the owner's placement call on #298).
        view_menu.add_checkbutton(
            label="Pack/Series view",
            variable=self.show_tree_view,
            command=self._switch_view,
        )
        view_menu.add_separator()
        columns_menu = tk.Menu(view_menu, tearoff=False)
        for group, columns in COLUMN_GROUPS.items():
            group_menu = tk.Menu(columns_menu, tearoff=False)
            group_menu.add_checkbutton(
                label="Show whole group",
                variable=self.group_visibility[group],
                command=lambda name=group: self._table.group_visibility_changed(name),
            )
            group_menu.add_separator()
            for column in columns:
                group_menu.add_checkbutton(
                    label=column,
                    variable=self.column_visibility[column],
                    command=lambda col=column: self._table.column_visibility_changed(col),
                )
            columns_menu.add_cascade(label=group, menu=group_menu)
        # The reset lives here, with the column controls, not in the
        # View menu beside Clear sort (issue #293): "column layout"
        # reads as if it included the sort, and the two do disjoint
        # things. A separator sets it apart from the group toggles.
        columns_menu.add_separator()
        columns_menu.add_command(label="Reset column layout",
                                 command=self._table.reset_column_layout)
        view_menu.add_cascade(label="Columns", menu=columns_menu)
        self._columns_menu_index = view_menu.index("end")
        view_menu.add_command(label="Clear sort", command=self._table.clear_sort)
        self._clear_sort_menu_index = view_menu.index("end")
        self._view_menu = view_menu
        view_menu.add_separator()
        view_menu.add_checkbutton(
            label="Show distribution panel",
            variable=self.show_distribution_panel,
            command=self.distribution_panel.sync_toggle,
        )
        menubar.add_cascade(label="View", menu=view_menu)

        help_menu = tk.Menu(menubar, tearoff=False)
        help_menu.add_command(label=f"About {APP_NAME}…", command=self.open_about)
        menubar.add_cascade(label="Help", menu=help_menu)
        self.root.configure(menu=menubar)
        self.root.bind("<Control-f>", lambda _event: self._filter.focus_search())
        self.root.bind("<Control-F>", lambda _event: self._filter.focus_search())
        self.root.bind("<Control-Shift-f>", lambda _event: self.advanced_search.open_dialog())
        self.root.bind("<Control-Shift-F>", lambda _event: self.advanced_search.open_dialog())
        self.root.bind("<Escape>", self._on_main_escape)

    @staticmethod
    def _settings_file_path():
        # Thin wrapper over the module-level helper (proposal 0008): the
        # seventeen live-test patch sites redirect the settings file here.
        # The bare name is the imported helper, not this method.
        return _settings_file_path()
    def _song_page_geometry_changed(self, geometry):
        """The song page closed in a new place (Proposal 0016): remember it in settings."""
        self.song_page_geometry = geometry
        self._save_settings()

    @property
    def library_cache_path(self):
        return self.settings_path.with_name("library_cache.json")

    @property
    def library_cache_manifest_path(self):
        return self.settings_path.with_name("library_cache_manifest.json")

    @staticmethod
    def _valid_course_geometry(value):
        """The canonical geometry string to restore the course window with, or None (issue #25).

        Proposal 0041 raised the minimum width from 700 to
        720 for Add special ▾: a geometry saved at the old
        width validates against 700 and clamps up to the new
        minimum, preserving height and position, rather than
        being discarded whole. A geometry invalid even at 700
        is discarded as before.
        """
        valid = _valid_window_geometry(
            value, (700, theme.COURSE_BUILDER_MIN_SIZE[1]))
        if valid is None:
            return None
        width, height, x, y = parse_window_geometry(valid)
        width = max(width, theme.COURSE_BUILDER_MIN_SIZE[0])
        return f"{width}x{height}+{x}+{y}"

    @staticmethod
    def _valid_advanced_search_geometry(value):
        """The canonical geometry string to restore the Advanced Search window with, or None (issue #98)."""
        return _valid_window_geometry(value, theme.ADVANCED_SEARCH_MIN_SIZE)

    @staticmethod
    def _valid_song_page_geometry(value):
        """The canonical geometry to restore the song page with, or None (Proposal 0016).

        Two forms are valid: the full "WxH+X+Y" of a resized page, at least the page's
        minimum size, and the position-only "+X+Y" of a page that was only moved.
        Anything else is dropped, as for the other windows.
        """
        return (_valid_window_geometry(value, theme.SONG_PAGE_MIN_SIZE)
                or _valid_window_position(value))

    @staticmethod
    def _valid_main_window_geometry(value):
        """The canonical geometry string to restore the main window with, or None (Proposal 0023).

        The full "WxH+X+Y" form only, at least the main window's minimum
        size — a position alone is not a place the main window can open
        at, since it has a fixed default size. Anything else is dropped,
        as for the other windows.
        """
        return _valid_window_geometry(value, theme.WINDOW_MIN_SIZE)

    def _report_discarded_settings(self):
        """Append the discarded-settings note to the status line, once.

        The wording mirrors the snapshot reader's ("Saved library snapshot
        could not be read (…)", load_cached_data): the file, the reason it
        could not be used, and what the app did instead — run on defaults.
        Appending, rather than replacing, keeps whatever the snapshot load
        reported; the status line is rewritten by the next load or refresh,
        so the notice is startup-scoped like the snapshot messages.
        """
        reason = self._settings_store.last_read_error
        if reason is None:
            return
        message = f"Settings file could not be read ({reason}); using defaults."
        current = self.status.get()
        if message in current:
            return
        self.status.set(f"{current} {message}" if current else message)

    def _install_songs_dir_value(self):
        """The install Songs folder to persist (Proposal 0025, D6).

        The dialog's variable, which _init_variables seeds from the
        saved setting; tests build the variable directly.
        """
        return self.install_songs_var.get()

    def _courses_dir_value(self):
        """The Courses folder to persist (Proposal 0040).

        The dialog's variable, seeded the same way; a bare
        instance in a test may not have built it, which reads as
        the empty "derive it" value.
        """
        courses_var = getattr(self, "courses_var", None)
        return courses_var.get() if courses_var is not None else ""

    def _courses_dir_provider(self):
        """The resolved (courses folder, source) at call time.

        The shell owns this wiring (Proposal 0040, section 4.1):
        computed from the path variables and the provenance-known
        install root on every call, so editing Data paths takes
        effect without a reload and nothing is cached.
        """
        cache_var = getattr(self, "cache_var", None)
        install_var = getattr(self, "install_songs_var", None)
        saved = (install_var.get().strip()
                 if install_var is not None else "")
        _songs_dir, install_root = find_install_songs_dir(
            saved or None)
        return resolve_courses_dir(
            self._courses_dir_value(),
            cache_var.get() if cache_var is not None else "",
            install_root)

    def _sync_filter_controls(self):
        """Show the filter's pick sets in the filter-bar controls, silently.

        Subscribed to the filter: a chart click, a load prune or a
        user tick itself lands here. set_choices/set_selected fire
        no change callback, so this never writes back into the
        filter or saves; and set_choices only closes an open popup
        when the choices actually changed, so a tick never closes
        the popup it came from.
        """
        if getattr(self, "_filter", None) is None:
            return
        # A bare instance in a test may hold only some of the
        # controls, or a choice tuple from before playlists; that
        # is "nothing to show there", not an error (the delivery
        # path's rule for its controls).
        choices = getattr(self, "_filter_choices", ())
        packs, types, difficulties, playlists = (
            *choices, [], [], [], [])[:4]
        for control, values, picks in (
                (getattr(self, "pack_filter", None), packs,
                 self._filter.pack_picks),
                (getattr(self, "type_filter", None), types,
                 self._filter.type_picks),
                (getattr(self, "diff_filter", None), difficulties,
                 self._filter.difficulty_picks),
                (getattr(self, "playlist_filter", None), playlists,
                 self._filter.playlist_picks)):
            if control is not None:
                control.set_choices(values)
                control.set_selected(picks())

    def _on_filter_pick_changed(self, which, picks):
        """A user tick in a filter control replaces that dropdown's
        pick set (proposal 0032) and saves at once, as a dropdown
        pick always has (0006)."""
        self._filter.set_picks(**{which: picks})
        self._save_settings()

    def _save_settings(self, _event=None):
        """Save the settings file; return "" or the save error text.

        Returns "" when the settings saved (or there was nothing to
        save), or the error text when the write failed — the switch
        and Load deliveries append a failure to their final message,
        since the status set here would otherwise be overwritten by
        it. Other callers read the failure from the status line, as
        before.
        """
        if self._table is None:
            return ""
        # The column order, widths, and sort keys come from the table's
        # layout_state(): the table owns that state (sort_by and
        # reset_column_layout rebind it), and the widths are read back
        # from the tree in canonical 100% units (issue #51).
        layout = self._table.layout_state()
        settings = {
            "cache_dir": self.cache_var.get(),
            "stats_file": self.stats_var.get(),
            "install_songs_dir": self._install_songs_dir_value(),
            "courses_dir": self._courses_dir_value(),
            "column_order": layout["column_order"],
            "column_visibility": {
                column: variable.get()
                for column, variable in self.column_visibility.items()},
            "column_widths": layout["column_widths"],
            "sort_keys": layout["sort_keys"],
            "show_distribution": self.show_distribution_panel.get(),
            "show_tree_view": self._tree_view_active(),
            "distribution_metric": self.distribution_metric.get(),
            "filter_pack": picks_for_settings(self._filter.pack_picks()),
            "filter_type": picks_for_settings(self._filter.type_picks()),
            "filter_difficulty": picks_for_settings(
                self._filter.difficulty_picks(), difficulty=True),
            "filter_playlist": picks_for_settings(
                self._filter.playlist_picks()),
        }
        # The course window's geometry joins the file only once the user has
        # actually placed the window (issue #25); a settings file that predates
        # the feature stays without the key until then.
        if self.course_geometry is not None:
            settings["course_geometry"] = self.course_geometry
        # The Advanced Search window's geometry, on the same terms (issue #98).
        if self.advanced_search_geometry is not None:
            settings["advanced_search_geometry"] = self.advanced_search_geometry
        # The song page's place, on the same terms (Proposal 0016): a full geometry
        # once resized, a position alone once only moved.
        if self.song_page_geometry is not None:
            settings["song_page_geometry"] = self.song_page_geometry
        # The saved fresh course queue (Proposal 0042): emitted
        # whenever one is held, so an unrelated save — a filter
        # pick, a profile switch delivery, a geometry — carries it
        # through untouched, future and malformed records included,
        # even before the builder first opens. A bare instance in
        # tests may not have the attribute yet; that reads as no
        # record. Clearing the queue sets it to None, and the key
        # leaves the file.
        course_queue = getattr(self, "course_queue", None)
        if course_queue is not None:
            settings["course_queue"] = course_queue
        # The main window's place (Proposal 0023): the full geometry once
        # the owner has placed the window, and the maximized flag once
        # the window has been placed in any way — moved, resized, or
        # maximized. The flag is also re-emitted when it was already in
        # the file at startup, so un-maximizing after a past maximize
        # still clears it; a bare instance in tests has no saved
        # settings, which reads as "never set".
        if self.main_window_geometry is not None:
            settings["main_window_geometry"] = self.main_window_geometry
        if (self.main_window_maximized or self.main_window_geometry is not None
                or getattr(self, "saved_settings", {}).get("main_window_maximized", False)):
            settings["main_window_maximized"] = self.main_window_maximized
        # The store owns the dedup baseline and the atomic write (proposal
        # 0008); a failed write raises OSError, which the store leaves for
        # the app to report — and the baseline stays stale so the next
        # gesture retries.
        try:
            self._settings_store.save(settings)
        except OSError as exc:
            self.status.set(f"Could not save settings: {exc}")
            return str(exc)
        return ""

    def _library_loaded(self):
        """Whether a library load has completed (Proposal 0042).

        The builder's stale note stays quiet until one has: before
        that, a restored chart's absence cannot be told from
        not-yet-loaded. The loader is built after the builder, so
        this reads it when called; no loader yet, or a loader with
        no loaded source paths, is not loaded. A completed load
        that found zero charts still counts — its source paths
        are set.
        """
        loader = getattr(self, "_loader", None)
        if loader is None:
            return False
        return getattr(loader, "loaded_source_paths", None) is not None

    def _report_course_queue(self, record):
        """Persist the builder's fresh queue record, or clear it.

        The Proposal 0042 report seam: record is the new record
        dict, or None to clear. Returns "" on success or the save
        error text. Transactional: the shell value is set, the
        settings saved, and on failure the previous value is
        restored, so a later unrelated save can never write a
        queue the builder was told did not save (and the store's
        stale baseline retries the real record on the next
        report). The missing-table no-op in _save_settings must
        not read as success here — nothing would have been
        written — so it returns an error instead. A successful
        report is a settings save, so if it lands while the Data
        paths dialog is open it captures that dialog's live path
        variables; the dialog is marked saved-while-open, only
        after the save succeeds, so its Cancel saves once after
        restoring and the box and the file agree.
        """
        previous = getattr(self, "course_queue", None)
        if getattr(self, "_table", None) is None:
            return "settings cannot be saved yet"
        self.course_queue = record
        error = self._save_settings()
        if error:
            self.course_queue = previous
            return error
        dialog = getattr(self, "_data_paths_dialog", None)
        if dialog is not None:
            dialog.note_settings_saved()
        return ""

    def _selected_rows_for_course(self):
        """The chart rows currently selected in the main table (for the course builder)."""
        return self._table.selected_rows()

    def _open_song_page(self, row):
        """Open the song page for the focused row's song (proposal 0011).

        The song is every row sharing the row's "Course path", read from
        the filter's rows rather than the visible rows, so a filtered
        table still shows every chart; the opened chart sits in its
        sorted place (issue #259), bold in the grid. The roots are
        derived from the selected cache dir every time the page opens,
        so the record is built from the rows as they are now.
        """
        course_path = row.get("Course path")
        if not course_path:
            return
        rows = charts_for_song(self._filter.library_rows(), course_path)
        if not rows:
            return
        self._song_page_course_path = course_path
        cache_dir = self.cache_var.get().strip()
        cache_path = (Path(cache_dir) if cache_dir
                      else first_existing_directory(cache_dir_candidates()))
        # The install root, for the Static.ini override, and the
        # install Songs folder, the lowest-priority root (Proposal
        # 0025, D6/D7; Proposal 0026, D1-D4): the pair discovery
        # found. Empty when the install cannot be found, which
        # leaves song_roots as it was. A successful discovery is
        # persisted into the setting, so the row fills in; nothing
        # found stays blank (D6). The probes run on every call even
        # when the setting is set, so a saved Songs folder that
        # matches a fresh discovery run still yields its root (D4).
        saved = self._install_songs_dir_value().strip()
        songs_dir, install_root = find_install_songs_dir(saved or None)
        if not saved and songs_dir is not None:
            self.install_songs_var.set(str(songs_dir))
            self._save_settings()
        media = build_song_media(
            course_path,
            song_roots(cache_path, install_root=install_root,
                       install_songs_dir=songs_dir),
            # The media record reads its music from the opened chart
            # (build_song_media takes the opened chart first), while
            # the page lists the charts in their sorted order.
            [row] + [other for other in rows if other is not row])
        song = {
            "title": row.get("Title") or "",
            "artist": row.get("Artist") or "",
            "pack": row.get("Pack") or "",
            "charts": rows,
            "opened": row,
            # The loaded profile's playlists containing this song
            # (Proposal 0034), in name order; the filter owns the
            # records and the matching, the page only shows them.
            "playlists": list(self._filter.playlist_membership(
                course_path, row.get("Pack") or "")),
        }
        self._song_media = media
        self.song_page.show(song, media)

    def _song_page_neighbours(self):
        """The songs around the open song page, in view order (#263/#361).

        The visible rows, deduped by "Course path" at first
        occurrence, in the active view's display order — the table's
        sort order in flat mode, the tree's series/pack/song order
        in tree mode. Returns (previous, current, next)
        course paths, with None at the ends; all three None when the
        page's song is no longer in the visible rows (the filter
        changed while the page was open), so the buttons have no
        anchor and do nothing. A bare instance has no active view;
        that is no anchor either, not an error.
        """
        course_path = getattr(self, "_song_page_course_path", None)
        view = self._active_navigation_view()
        if course_path is None or view is None:
            return None, None, None
        songs = []
        seen = set()
        for visible_row in view.display_rows():
            path = visible_row.get("Course path")
            if path and path not in seen:
                seen.add(path)
                songs.append(path)
        if course_path not in songs:
            return None, None, None
        index = songs.index(course_path)
        previous = songs[index - 1] if index > 0 else None
        following = songs[index + 1] if index + 1 < len(songs) else None
        return previous, course_path, following

    def _song_page_navigate(self, action):
        """The song page's Previous/Next callback (issue #263).

        "state" answers whether each button is enabled; "previous" and
        "next" open the neighbouring song through the existing open
        path, so a filtered table still shows every chart of the song
        it lands on. Anything else, and a song with no anchor, does
        nothing.
        """
        previous, _current, following = self._song_page_neighbours()
        if action == "state":
            return (previous is not None, following is not None)
        target = None
        if action == "previous":
            target = previous
        elif action == "next":
            target = following
        if target is None:
            return
        view = self._active_navigation_view()
        if view is None:
            return
        for visible_row in view.display_rows():
            if visible_row.get("Course path") == target:
                self._open_song_page(visible_row)
                return

    def _active_navigation_view(self):
        """The view whose display order Previous/Next walks (#361)."""
        if self._tree_view_active():
            return getattr(self, "_tree", None)
        return getattr(self, "_table", None)

    def _refresh_song_page_navigation(self):
        """Re-read the open song page's Previous/Next state (#263/#361).

        The active view calls this after every refresh — a sort, a
        filter change, a load, a sync, or late pack data — so the
        page's buttons match the live order instead of the order at
        fill time. A closed page, or a bare instance, is a no-op.
        """
        page = getattr(self, "song_page", None)
        if page is not None:
            page.refresh_navigation()

    def _open_song_page_for_rows(self, rows):
        """Open the song page for a tree song row's chart rows.

        The tree hands over the chart rows for one song; the page is
        opened for the first of them, which re-derives every chart for
        that song from the filter's rows (so a filtered view still
        shows every chart) and leaves the opened chart in its sorted
        place.
        """
        if not rows:
            return
        self._open_song_page(rows[0])

    def _tree_view_active(self):
        """Whether the pack/series tree view is the active view.

        A bare instance built for a test has no show_tree_view
        variable; that is "flat table", not an error (the
        _install_songs_dir_value rule).
        """
        var = getattr(self, "show_tree_view", None)
        return bool(var.get()) if var is not None else False

    def _active_view_frame(self):
        """The active view's frame, for the distribution panel's pack.

        The panel packs itself before the chart container with
        pack(before=…), so the frame must be the one actually
        packed: the tree frame in tree mode, the table frame in
        flat mode. Passing the table frame in tree mode raises
        TclError — it is unpacked there.
        """
        return self.tree_frame if self._tree_view_active() \
            else self.table_frame

    def _watch_install_songs(self):
        """Re-read pack data when the Install Songs path changes (#349).

        Changing Install Songs moves only the Pack.ini/banner roots;
        the loaded rows stay valid, so the tree can be corrected at
        once instead of waiting for a Load or a view switch. A cache
        change is deliberately not watched here: without a Load the
        old rows stay on screen, and pairing them with pack data
        from the new cache would be a hybrid — the status line and
        the dialog note already say a Load is needed there. The same
        hybrid could sneak in the other order (cache changed first,
        then Install Songs), so the refresh itself is gated on the
        selected cache still matching the loaded library's; a
        Stats.xml mismatch alone does not block it.
        """
        self._install_songs_refresh_after = None
        self.install_songs_var.trace_add(
            "write", lambda *_: self._install_songs_changed())

    def _install_songs_changed(self):
        """Debounce Install Songs writes into one pack-data re-read.

        Typing in the dialog entry writes per keystroke; only the
        settled value should start a read. The existing worker and
        generation guard do the rest, and _pack_data is not cleared
        first — the old data stands until the new read lands (the
        view-switch precedent), so a failed read leaves it in place.
        """
        root = getattr(self, "root", None)
        if root is None:
            self._run_install_songs_refresh()
            return
        pending = getattr(self, "_install_songs_refresh_after", None)
        if pending is not None:
            root.after_cancel(pending)
        self._install_songs_refresh_after = root.after(
            400, self._run_install_songs_refresh)

    def _run_install_songs_refresh(self):
        self._install_songs_refresh_after = None
        # Checked at run time, not schedule time: a cache path edited
        # back to the loaded one during the debounce still refreshes,
        # and one edited away during it does not (#349 hybrid guard).
        loader = getattr(self, "_loader", None)
        if loader is not None and not loader.cache_matches_loaded():
            return
        self._refresh_pack_data()

    def _refresh_pack_data(self):
        """Ask the pack-data worker to re-read the Pack.ini data.

        The pack names come from the filter's rows and the roots from
        the selected cache dir (plus the install root, as the song
        page derives it), so a load that changes the packs or the
        roots gives the tree fresh data. The read itself runs on the
        pack-data worker (Proposal 0025, D8) and the result is applied
        on the UI thread with a generation guard, the same shape the
        banner strip uses for off-thread decodes — so this returns at
        once and never blocks the window, even on a slow Songs folder.
        Until the result arrives the tree shows the packs it already
        knows (a pack with no data yet shows under its folder name, no
        series, no banner). A bare instance built for a test may have
        no filter; that is "no packs to read", not an error.
        """
        library_filter = getattr(self, "_filter", None)
        if library_filter is None:
            return
        self._ensure_pack_data_worker()
        self._pack_data_generation += 1
        rows = library_filter.library_rows()
        pack_names = {row.get("Pack") or "" for row in rows}
        # A bare instance built for a test may not have the path
        # variables; that is "no cache dir set", not an error, and the
        # cache path falls back to the first candidate (the _open_song_page
        # rule).
        cache_var = getattr(self, "cache_var", None)
        cache_dir = cache_var.get().strip() if cache_var is not None else ""
        install_var = getattr(self, "install_songs_var", None)
        install_songs_dir = (install_var.get()
                             if install_var is not None else "")
        # The roots and the virtual-root mounts are built here, on
        # the UI thread, and passed in: the worker only does the
        # slow Pack.ini read. (The layer guard forbids the data
        # modules importing each other, so the composition cannot
        # live in library_packs.)
        self._pack_data_queue.put((
            self._pack_data_generation, pack_names,
            _pack_data_roots(cache_dir, install_songs_dir)))

    def _ensure_pack_data_worker(self):
        """Start the pack-data worker (Proposal 0025, D8), once.

        The worker reads Pack.ini files off the UI thread, one
        request at a time; the UI thread drains its results on a
        timer (see _poll_pack_data). A bare instance built for a test
        has no root, so the poll is only scheduled when one exists —
        tests drive _poll_pack_data directly.
        """
        if getattr(self, "_pack_data_queue", None) is not None:
            return
        self._pack_data_queue = queue.Queue()
        self._pack_data_results = queue.Queue()
        self._pack_data_generation = 0
        thread = threading.Thread(target=self._run_pack_data_worker,
                                  daemon=True)
        thread.start()
        root = getattr(self, "root", None)
        if root is not None:
            root.after(30, self._poll_pack_data)

    def _run_pack_data_worker(self):
        """The pack-data worker: one read at a time, off the UI thread.

        Only the latest queued request matters, so the queue is
        drained before each read, and a result for an older generation
        is ignored on arrival (see _apply_pack_data). The read is
        handed back through a results queue the UI thread drains on a
        timer — Tk is not thread-safe, and calling `after` from a
        worker thread is silently dropped by some Tk builds (Tk 9.0),
        so the worker never touches Tk. A read that fails unexpectedly
        must not end the worker thread: the tree keeps its
        placeholders, and the next load still reads.
        """
        while True:
            request = self._pack_data_queue.get()
            while True:
                try:
                    request = self._pack_data_queue.get_nowait()
                except queue.Empty:
                    break
            generation, pack_names, (roots, root_dirs, packages) = request
            try:
                pack_data = library_packs.read_pack_data(
                    pack_names, roots, root_dirs=root_dirs,
                    packages_dirs=packages)
            except Exception:
                pack_data = None
            self._pack_data_results.put((generation, pack_data))

    def _poll_pack_data(self):
        """Drain finished pack reads to the tree, on the UI thread.

        The worker hands results back through a queue (see
        _run_pack_data_worker), and this poll — scheduled on a 30 ms
        timer, the banner strip's pattern — delivers them. It runs for
        the life of the app.
        """
        while True:
            try:
                generation, pack_data = self._pack_data_results.get_nowait()
            except queue.Empty:
                break
            self._apply_pack_data(generation, pack_data)
        root = getattr(self, "root", None)
        if root is not None:
            root.after(30, self._poll_pack_data)

    def _apply_pack_data(self, generation, pack_data):
        """Apply a finished pack read, on the UI thread.

        A result for an older generation (a load or view switch has
        since asked for a newer read) is ignored, and a failed read
        (None) leaves the tree as it is. A current result replaces
        the pack data and refreshes the tree, if the tree view is
        active — in flat mode the tree refreshes when the view opens.
        """
        if generation != getattr(self, "_pack_data_generation", None):
            return
        if pack_data is None:
            return
        self._pack_data = pack_data
        tree = getattr(self, "_tree", None)
        if tree is not None and self._tree_view_active():
            tree.refresh_tree()

    def _footer_hint_text(self):
        """The footer's right-hand hint for the active view (#351)."""
        if self._tree_view_active():
            return ("Expand a series or pack · "
                    "Double-click a song to open it")
        return ("Click to sort · Shift-click adds sort keys · "
                "Drag headings to reorder · Drag dividers to resize")

    def _apply_view_controls(self):
        """Set the view-dependent controls from the active view.

        Build course, View → Columns and Clear sort are disabled in
        tree mode — a selected song does not import to the course
        builder, and the tree's columns and order are its own — and
        enabled in flat mode; the footer hint follows the view too
        (issue #351). The switch calls this, and so does _build
        after the footer and menubar exist — the view choice is
        remembered, so an app that starts in tree mode must grey
        the controls out without waiting for a switch (Claude's
        finding 1 on #298).
        """
        state = "disabled" if self._tree_view_active() else "normal"
        if getattr(self, "_course_button", None) is not None:
            self._course_button.configure(state=state)
        view_menu = getattr(self, "_view_menu", None)
        if view_menu is not None:
            view_menu.entryconfigure(
                self._columns_menu_index, state=state)
            view_menu.entryconfigure(
                self._clear_sort_menu_index, state=state)
        footer_hint = getattr(self, "_footer_hint", None)
        if footer_hint is not None:
            footer_hint.configure(text=self._footer_hint_text())

    def _focus_active_view(self):
        """Move keyboard focus to the active view's Treeview.

        Deferred to idle time: the switch is usually invoked from
        the View menu, and on Windows the View menu can restore
        focus to the widget that had it before the menu opened when
        it closes, undoing a focus_set() done inside the command
        (issue #312, Revision 2 — the synchronous move did not
        survive the menu on Windows).
        The deferred move runs after the menu is gone, and it
        re-reads the active view then, so the move targets the view
        that is active when it runs. A bare instance built for a
        test has no root, so the move happens at once there.
        """
        root = getattr(self, "root", None)
        if root is None:
            self._move_focus_to_active_view()
            return
        root.after_idle(self._move_focus_to_active_view)

    def _move_focus_to_active_view(self):
        """Move keyboard focus to the active view's Treeview, at once.

        In tree mode, also give the first row item focus when none
        has it, so Enter acts on the shown tree instead of doing
        nothing (issue #352).
        """
        if self._tree_view_active():
            self._tree.ensure_row_focused()
            widget = self._tree.tree
        else:
            widget = self._table.tree
        widget.focus_set()

    def _switch_view(self):
        """Switch between the flat table and the pack/series tree.

        The view switch (Proposal 0025, D1): the flat table's frame
        and the tree's frame trade places in the content area, the
        active view refreshes, the keyboard focus moves to the shown
        view, and the choice is saved. The focus move is deferred to
        idle time (see _focus_active_view): on Windows, the View
        menu can restore focus to the widget that had it before the
        menu opened when it closes.
        The flat table does not refresh while hidden — its subscribed
        refresh is gated on the view — and resumes when the flat view
        returns.
        Build course is disabled in tree mode: a selected song does
        not import to it (a difficulty-free song has no chart to
        queue), and the course builder theme will decide how a song
        import works — until then the button is greyed out rather
        than silently doing nothing.
        """
        if self._tree_view_active():
            self.table_frame.pack_forget()
            self._table.cancel_pending_refresh()
            self.tree_frame.pack(side="left", fill="both", expand=True)
            self._refresh_pack_data()
            self._tree.refresh_tree()
        else:
            self.tree_frame.pack_forget()
            self.table_frame.pack(side="left", fill="both", expand=True)
            self._table.refresh_table()
        self._refresh_song_page_navigation()
        self._focus_active_view()
        self._apply_view_controls()
        self._save_settings()

    def _play_preview(self, path, start, length):
        """Start the song page's preview; the effective length, or None.

        The player normalizes the window against the song's music
        length, which the page does not pass (its contract is the
        path and the raw window), so it comes from the record kept
        when the page opened. A bare instance built for a test may
        not have a player; that reads as "could not start".
        """
        player = getattr(self, "_preview_player", None)
        if player is None:
            return None
        media = getattr(self, "_song_media", None)
        total = media.music_length if media is not None else None
        return player.play(path, start, length, total)

    def _stop_preview(self):
        """Stop the song page's preview, if one is playing."""
        player = getattr(self, "_preview_player", None)
        if player is not None:
            player.stop()

    def _library_rows_for_course(self):
        """Every chart row in the loaded library (for the course builder's ambiguity check)."""
        return self._table.library_rows()

    def _dialog_is_open(self):
        for window in (self.advanced_search.window if self.advanced_search is not None else None,
                       self.course_builder.window if self.course_builder is not None else None,
                       self.song_page.window if self.song_page is not None else None,
                       self.about_window):
            if window is not None and window.winfo_exists():
                return True
        return False

    def _on_main_escape(self, _event=None):
        # Escape in a dialog is handled by the dialog. This covers focus left in the main window while a
        # dialog is open, where Escape should not silently wipe the search bar.
        if not self._dialog_is_open():
            self._filter.clear_search()

    @staticmethod
    def _entry(parent, placeholder, variable):
        entry = tk.Entry(parent, textvariable=variable, bg=theme.BG_INPUT, fg=theme.TEXT_PRIMARY, insertbackground=theme.CURSOR,
                         relief="flat", font=theme.FONT_BODY, highlightthickness=1,
                         highlightbackground=theme.BORDER, highlightcolor=theme.ACCENT)
        if placeholder:
            entry.insert(0, placeholder)
            entry.bind("<FocusIn>", lambda e: e.widget.delete(0, "end") if e.widget.get() == placeholder else None)
        return entry

    @staticmethod
    def _combo(parent, variable, values):
        return ttk.Combobox(parent, textvariable=variable, values=values, state="readonly", width=18,
                            font=theme.FONT_BODY)

    def _button(self, parent, text, command, primary=False):
        # An instance method so the padding can scale with this display
        # (issue #51); callers pass it around bound.
        return tk.Button(parent, text=text, command=command, bg=theme.ACCENT_BG if primary else theme.BG_BUTTON,
                         fg=theme.TEXT_ON_ACCENT, activebackground=theme.ACCENT_BG_HOVER if primary else theme.BG_BUTTON_HOVER,
                         activeforeground=theme.TEXT_ON_ACCENT, relief="flat",
                         padx=scale_pixels(theme.BUTTON_PADX, self._dpi_scale), pady=scale_pixels(theme.BUTTON_PADY, self._dpi_scale),
                         font=theme.FONT_BODY_BOLD, cursor="hand2")

    def open_data_paths_dialog(self, note=None):
        """Open the Data paths dialog (proposal 0009 Step 3).

        A thin delegation to the DataPathsDialog component, which owns the
        dialog. Kept so the File menu and the loader paths that open it do
        not change.
        """
        self._data_paths_dialog.open(note)

    def load_data(self):
        """Start a library load (thin delegation to the loader)."""
        self._loader.load_data()

    def _paths_match_loaded(self):
        """Whether the selected paths match the loaded library (the dialog's check)."""
        return self._loader.paths_match_loaded()

    def sync_scores(self):
        """Start a scores-only sync (thin delegation to the loader)."""
        self._loader.sync_scores()

    def _profile_anchor(self):
        """The stats path discovery is anchored to (proposal 0027, D2).

        The loaded profile's stats file whenever a library is loaded,
        falling back to the selected stats path only when nothing is
        loaded — so Data paths edited without a Load never move the
        selector off the loaded profile.
        """
        loader = getattr(self, "_loader", None)
        loaded = getattr(loader, "loaded_source_paths", None) if loader is not None else None
        if loaded:
            return loaded[1]
        return self.stats_var.get()

    def _refresh_profile_values(self):
        """Re-derive the selector's choices from the anchor, keeping the shown value.

        The dropdown's postcommand: opening it mid-switch must not reset
        the shown value to the old profile, so this touches the values
        only — the displayed value is set by _refresh_profile_selector.
        """
        if getattr(self, "_profile_combo", None) is None:
            return
        profiles = discover_profiles(self._profile_anchor())
        pairs = profile_display_values(profiles)
        self._profile_folder_by_shown = dict(pairs)
        self._profile_shown_by_folder = dict(
            (folder, shown) for shown, folder in pairs)
        self._profile_combo.configure(values=[shown for shown, _folder in pairs])

    def _refresh_profile_selector(self):
        """Re-derive the selector's choices and show the loaded profile.

        Called at startup, after a load, and after a switch delivery:
        the displayed value is always the loaded profile's shown value —
        or its own display when the stats file sits outside Save, in
        which case it is shown though it is not a choice.
        """
        if getattr(self, "_profile_combo", None) is None:
            return
        self._refresh_profile_values()
        folder, display = profile_display_for(self._profile_anchor())
        shown = self._profile_shown_by_folder.get(folder)
        if shown is None:
            shown = display
        self.profile_var.set(shown)

    def _on_profile_selected(self, _event=None):
        """A pick in the profile selector: switch to that profile (proposal 0027, D3)."""
        shown = self.profile_var.get()
        folder = self._profile_folder_by_shown.get(shown)
        if folder is None:
            # An unknown value (the current profile shown though outside
            # Save, or a stale value): put the loaded profile back.
            self._refresh_profile_selector()
            return
        self.switch_profile(folder)

    def switch_profile(self, folder):
        """Switch the scores to the profile in `folder`; revert on refusal.

        Returns True when the switch started. A synchronous refusal
        (scan or sync in flight, no library, cache mismatch, deleted
        target) changes neither stats_var nor the saved settings, and
        the selector goes back to the loaded profile.
        """
        loader = getattr(self, "_loader", None)
        if loader is None:
            self._refresh_profile_selector()
            return False
        target = profile_stats_path(self._profile_anchor(), folder)
        if target is None:
            self._refresh_profile_selector()
            return False
        loaded = getattr(loader, "loaded_source_paths", None)
        if loaded and _normalized_source_path(target) == _normalized_source_path(loaded[1]):
            # Reselecting the loaded profile is a no-op.
            self._refresh_profile_selector()
            return False
        if not loader.switch_scores(target):
            self._refresh_profile_selector()
            return False
        return True

    def _on_switch_succeeded(self, _stats_file):
        """A switch delivery succeeded: show the new profile (proposal 0027, D1)."""
        self._refresh_profile_selector()

    def _on_switch_failed(self, _target):
        """A switch delivery failed: show the loaded profile again."""
        self._refresh_profile_selector()

    def _deliver_playlists(self):
        """Hand the loader's playlist records to the filter; return
        the loaded profile's playlist names (Proposal 0034).

        The one delivery step both paths share: set_playlists
        replaces the records and derives the membership sets,
        without notifying — the load path's batch exit and the
        Sync/switch path's preserving refresh are each the one
        draw, and a notification here (a batch() around the prune
        included) would refresh with preserve_selection=False and
        destroy the selection a Sync is about to keep. The caller
        prunes the picks to these names on its own terms (inside
        the batch on a load, prune_picks(notify=False) on a
        Sync/switch). The dropdown's choices follow the names at
        once; its selected label is synced by the caller (the
        batch exit's subscription on a load, explicitly on a
        Sync/switch). A bare instance may have no loader or no
        control yet; that is "no playlists", not an error.
        """
        loader = getattr(self, "_loader", None)
        playlists = getattr(loader, "playlists", None) or {}
        names = sorted(playlists)
        library_filter = getattr(self, "_filter", None)
        if library_filter is not None:
            library_filter.set_playlists(playlists)
        control = getattr(self, "playlist_filter", None)
        if control is not None:
            # A changed list closes an open popup (proposal
            # 0032); an unchanged one leaves it open.
            control.set_choices(names)
        return names

    def _on_library_changed(self, rows, preserve_selection, changed_keys=None):
        """The app-side part of a finished load or sync (Q2).

        preserve_selection distinguishes a sync from a load: a sync
        re-scores the same rows, so only the table refreshes (keeping
        the selection); a load brings fresh rows, so the filter takes
        them and the dropdowns reset (batched, so the table refreshes
        exactly once) and the Course Builder is told the library
        changed. changed_keys is the set merge_scores reports on a
        sync (Proposal 0022); a load passes nothing, so the table
        rebuilds every tuple. Both paths deliver the profile's
        playlists first (Proposal 0034): a hand-edited file, a new
        playlist, or a profile switch moves the records, choices
        and picks with the delivery, silently on the sync path so
        the selection survives it.
        """
        # A reload or a sync replaces the rows the page shows; close it so
        # a stale page never shows old scores (proposal 0011). A bare
        # instance built for a loader test may not have a page; that is
        # "no page to close", not an error.
        page = getattr(self, "song_page", None)
        if page is not None:
            page.close()
        self._song_media = None
        if preserve_selection:
            # Invariant: the filter and the loader share one rows list.
            # A sync re-scores that list in place (merge_scores never
            # replaces it), so there is nothing to re-set — only the
            # refresh, keeping the selection. If the sync ever built a
            # fresh list, the filter would keep showing the old scores.
            # The playlist step runs silently before the refresh
            # (Proposal 0034): records, choices and pruned picks
            # change without a notification, the controls are
            # synced explicitly, and the preserving refresh below
            # is the one draw — so the banner, footer and rows it
            # paints already read the new profile's playlists, and
            # the selection survives. The other dropdowns' choices
            # stand: a sync re-scores the same rows.
            playlist_names = self._deliver_playlists()
            choices = getattr(self, "_filter_choices", ())
            self._filter_choices = (
                *(*choices, [], [], [])[:3], playlist_names)
            if getattr(self, "_filter", None) is not None:
                # Silent: notify=False, never batch() (above).
                self._filter.prune_picks(
                    self._filter_choices, notify=False)
            self._sync_filter_controls()
            # The refresh goes to the active view (Proposal 0025): the
            # tree in tree mode, the table in flat mode.
            if self._tree_view_active():
                self._tree.refresh_tree()
            else:
                self._table.refresh_table(preserve_selection=True,
                                          changed_keys=changed_keys)
            return
        playlist_names = self._deliver_playlists()
        choices = (*compute_choices(rows), playlist_names)
        self._filter_choices = choices
        for control, values in (
                (getattr(self, "pack_filter", None), choices[0]),
                (getattr(self, "type_filter", None), choices[1]),
                (getattr(self, "diff_filter", None), choices[2]),
                (getattr(self, "playlist_filter", None), choices[3])):
            if control is not None:
                # A changed list closes an open popup (proposal
                # 0032); an unchanged one leaves it open.
                control.set_choices(values)
        with self._filter.batch():
            self._filter.set_rows(rows)
            self._filter.prune_picks(choices)
            # A load may have changed the packs, so the Pack.ini data
            # is re-read (Proposal 0025, D8): the read runs on the
            # worker thread, so it is unconditional now — in flat mode
            # it no longer blocks the load for data nothing shows. The
            # old mapping is cleared first, so the tree's refresh on
            # the batch exit shows placeholders, not the previous
            # library's series and banners, until the new data arrives
            # — and a failed read leaves placeholders, not stale data
            # (ChatGPT-6's finding 1 on #322).
            self._pack_data = {}
            self._refresh_pack_data()
        if self.course_builder is not None:
            # A fresh library may no longer match a course queue built from the old
            # one; the builder asks the user what to do with it (issue #82).
            self.course_builder.on_library_reloaded()
        # A load may have changed the profile (through Data paths, or a
        # restore after a switch): the selector shows the loaded profile.
        # A bare instance built for a loader test has no selector; that
        # is "no selector to refresh", not an error.
        if getattr(self, "_profile_combo", None) is not None:
            self._refresh_profile_selector()

    def _on_nothing_loaded(self):
        """Repaint the empty active view when no snapshot was restored."""
        if self._tree_view_active():
            self._tree.refresh_tree()
        else:
            self._table.refresh_table()

    def _set_sync_menu_state(self, state):
        """Enable or disable the File -> Sync scores entry (issue #147).

        Before _build_menubar has run there is no menu to update, which is
        not an error.
        """
        file_menu = self._file_menu
        if file_menu is None:
            return
        file_menu.entryconfigure("Sync scores from Stats.xml", state=state)

    def export_csv(self):
        if not self._loader.rows:
            messagebox.showinfo("No charts", "Load a library before exporting.")
            return
        path = filedialog.asksaveasfilename(title="Export chart library", defaultextension=".csv",
                                            filetypes=[("CSV files", "*.csv")],
                                            initialfile="itgmania-library.csv")
        if not path:
            return
        try:
            with open(path, "w", newline="", encoding="utf-8-sig") as handle:
                writer = csv.DictWriter(handle, fieldnames=HEADERS, extrasaction="ignore")
                writer.writeheader()
                writer.writerows(self._loader.rows)
            self.status.set(f"Exported {len(self._loader.rows):,} charts to {path}")
        except OSError as exc:
            self.status.set(f"Could not export CSV: {exc}")
            messagebox.showerror("Export failed", f"Could not write to {path}:\n\n{exc}")

    def open_about(self):
        if self.about_window is not None and self.about_window.winfo_exists():
            self.about_window.lift()
            self.about_window.focus_force()  # raised from behind the main window: give it the keys too
            return

        window = tk.Toplevel(self.root)
        self.about_window = window
        # Withdrawn while it is built, so it appears once, centered, instead
        # of at the corner first and then jumping (Proposal 0016).
        window.withdraw()
        window.title(f"About {APP_NAME}")
        window.resizable(False, False)
        window.configure(bg=theme.BG_WINDOW)
        window.transient(self.root)

        tk.Label(window, text=APP_NAME, fg=theme.TEXT_TITLE, bg=theme.BG_WINDOW,
                 font=theme.FONT_DIALOG_TITLE).pack(anchor="w", padx=scale_pixels(24, self._dpi_scale), pady=(scale_pixels(18, self._dpi_scale), scale_pixels(2, self._dpi_scale)))
        tk.Label(window, text=f"Version {__version__}", fg=theme.TEXT_PRIMARY, bg=theme.BG_WINDOW,
                 font=theme.FONT_BODY_BOLD).pack(anchor="w", padx=scale_pixels(24, self._dpi_scale))
        tk.Label(window, text="Released under the MIT License (see the LICENSE file).", fg=theme.TEXT_MUTED,
                 bg=theme.BG_WINDOW, font=theme.FONT_BODY).pack(anchor="w", padx=scale_pixels(24, self._dpi_scale), pady=(scale_pixels(10, self._dpi_scale), scale_pixels(14, self._dpi_scale)))

        btn_row = tk.Frame(window, bg=theme.BG_WINDOW, padx=scale_pixels(24, self._dpi_scale))
        btn_row.pack(fill="x", pady=(0, scale_pixels(16, self._dpi_scale)))
        self._button(btn_row, "Close", window.destroy, primary=True).pack(side="right")

        def _close(_event=None):
            window.destroy()
            return "break"

        window.bind("<Escape>", _close)
        window.bind("<Return>", _close)
        # The window is sized by its content: make the requested size real,
        # then center it over the main window.
        window.update_idletasks()
        window.geometry(WindowPlacement(self.root, self._dpi_scale).geometry_for_content(
            window.winfo_reqwidth(), window.winfo_reqheight()))
        window.deiconify()
        # A new window does not always take keyboard focus (seen on Windows); without it Escape and Return
        # would go to the main window instead of closing this one. After the map: the window manager
        # ignores the request on a withdrawn window.
        window.focus_force()

def main():
    if tk is None:
        sys.exit(f"Tkinter is required to run the {APP_NAME} GUI.")
    # Declare DPI awareness before the first window exists (issue #51):
    # without it Windows bitmap-stretches the app at 125%/150%.
    declare_dpi_awareness()
    # Load the bundled fonts before the first window exists (Proposal 0017):
    # the theme switches to the sets that loaded, and a family that did
    # not load keeps today's Segoe sizes.
    loaded = load_fonts()
    if loaded.failed:
        # Erratum (Proposal 0017): the smoke check cannot read a
        # dataclass field, so say on stderr why the app is in Segoe.
        print("Bundled fonts failed to load:",
              ", ".join(loaded.failed), file=sys.stderr)
    theme.apply_fonts(barlow=loaded.barlow, wendy=loaded.wendy)
    root = tk.Tk()
    LibraryApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
