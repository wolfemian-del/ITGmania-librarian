import contextlib
import csv
import functools
import io
import json
import os
import re
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

from PIL import Image

from itgmania_library import data_paths_dialog as dialog
from itgmania_library import distribution_panel as dp
from itgmania_library import library_geometry as geometry
from itgmania_library.library_fonts import FontLoadResult
from itgmania_library import library_media
from itgmania_library import library_packs
from itgmania_library import library_packs as packs
from itgmania_library import library_sources as sources
from itgmania_library import library_stores as stores
from itgmania_library import library_table
from itgmania_library import library_librarian as app
from itgmania_library import theme
from itgmania_library.library_sources import parse_playlist_text
from tests.window_fakes import main_window_fake, no_work_area, settle_opening


def _mock_table(column_width=100):
    """A Mock table whose layout_state reports the given layout.

    The table owns column order, widths, and sort keys now, so the
    save tests use this instead of setting them on the app; the
    returned dict is mutable, so a test can mutate it in place (the
    way a drag mutates the real table's column_order) and the next
    save must carry the change.
    """
    table = Mock()
    table.layout_state.return_value = {
        "column_order": list(app.HEADERS),
        "column_widths": {col: column_width for col in app.HEADERS},
        "sort_keys": [["Pack", False]]}
    return table


class CourseGeometryAppTests(unittest.TestCase):
    """Issue #25: validating, storing, and wiring the course window's geometry."""

    def test_valid_course_geometry_accepts_and_canonicalizes(self):
        self.assertEqual(app.LibraryApp._valid_course_geometry("1000x620+10+10"), "1000x620+10+10")
        # A negative coordinate is rebuilt in Tk's own spelling ("+-8"): the
        # shorter "-8" form means "8px from the right edge" to Tk and would
        # restore the window to the wrong side of the screen.
        self.assertEqual(app.LibraryApp._valid_course_geometry("1000x620+-8+100"), "1000x620+-8+100")
        self.assertEqual(app.LibraryApp._valid_course_geometry("1000x620-8+100"), "1000x620+-8+100")

    def test_valid_course_geometry_rejects_unusable_values(self):
        for value in (None, 42, "garbage", "1000x620", "1x1+0+0",
                      "699x620+0+0", "1000x439+0+0"):
            with self.subTest(value=value):
                self.assertIsNone(app.LibraryApp._valid_course_geometry(value))

    def make_saving_app(self, directory, course_geometry):
        instance = object.__new__(app.LibraryApp)
        instance.settings_path = Path(directory) / "settings.json"
        instance.cache_var = Mock(get=Mock(return_value="/cache"))
        instance.stats_var = Mock(get=Mock(return_value="/stats.xml"))
        instance.install_songs_var = Mock(get=Mock(return_value=""))
        instance.column_visibility = {col: Mock(get=Mock(return_value=True)) for col in app.HEADERS}
        instance._table = _mock_table()
        instance.show_distribution_panel = Mock(get=Mock(return_value=False))
        instance.distribution_metric = Mock(get=Mock(return_value="Meter"))
        instance._filter = Mock(
            pack_picks=Mock(return_value=frozenset()),
            type_picks=Mock(return_value=frozenset()),
            difficulty_picks=Mock(return_value=frozenset()),
            playlist_picks=Mock(return_value=frozenset()))
        instance.course_geometry = course_geometry
        instance.advanced_search_geometry = None
        instance.song_page_geometry = None
        instance._settings_store = stores.SettingsStore(instance.settings_path)
        instance._settings_store.load()
        return instance

    def test_save_settings_includes_the_key_only_when_a_geometry_is_set(self):
        with tempfile.TemporaryDirectory() as directory:
            instance = self.make_saving_app(directory, "1000x620+10+10")
            instance._save_settings()
            data = json.loads(instance.settings_path.read_text(encoding="utf-8"))
            self.assertEqual(data["course_geometry"], "1000x620+10+10")
        with tempfile.TemporaryDirectory() as directory:
            instance = self.make_saving_app(directory, None)
            instance._save_settings()
            data = json.loads(instance.settings_path.read_text(encoding="utf-8"))
            self.assertNotIn("course_geometry", data)

    def test_save_settings_stores_column_widths_in_canonical_units(self):
        # _save_settings persists the widths layout_state reports, and
        # the table reports them in canonical 100% units (issue #51) —
        # a 130-wide layout is stored as 130 at any scale. The scaling
        # itself is pinned in tests/test_library_table.py (LayoutStateTests),
        # on a real table.
        with tempfile.TemporaryDirectory() as directory:
            instance = self.make_saving_app(directory, None)
            instance._table.layout_state.return_value["column_widths"] = {
                col: 130 for col in app.HEADERS}
            instance._save_settings()
            data = json.loads(instance.settings_path.read_text(encoding="utf-8"))
            self.assertTrue(data["column_widths"])
            self.assertEqual(set(data["column_widths"].values()), {130})

    def test_stored_geometry_survives_a_save_triggered_by_an_unrelated_change(self):
        # __init__ seeds course_geometry from the file, so a routine save in a
        # session that never opens the dialog must carry the key through.
        with tempfile.TemporaryDirectory() as directory:
            instance = self.make_saving_app(directory, "1000x620+10+10")
            instance._save_settings()
            instance._table.layout_state.return_value["column_widths"] = {
                col: 150 for col in app.HEADERS}  # an unrelated change forces a rewrite
            instance._save_settings()
            data = json.loads(instance.settings_path.read_text(encoding="utf-8"))
            self.assertEqual(data["course_geometry"], "1000x620+10+10")

    def test_geometry_callback_stores_the_value_and_saves(self):
        instance = object.__new__(app.LibraryApp)
        instance.course_geometry = None
        instance._save_settings = Mock()
        instance._course_geometry_changed("900x620+5+5")
        self.assertEqual(instance.course_geometry, "900x620+5+5")
        instance._save_settings.assert_called_once_with()

    def test_approved_exit_saves_the_geometry_before_destroying_the_root(self):
        instance = object.__new__(app.LibraryApp)
        instance.root = Mock()
        builder = Mock()
        builder.confirm_discard_for_app_exit.return_value = True
        instance.course_builder = builder
        instance.advanced_search = None
        instance.song_page = None
        manager = Mock()
        manager.attach_mock(builder, "builder")
        manager.attach_mock(instance.root, "root")
        instance._close_app()
        names = [call[0] for call in manager.mock_calls]
        self.assertLess(names.index("builder.confirm_discard_for_app_exit"),
                        names.index("builder.save_window_geometry"))
        self.assertLess(names.index("builder.save_window_geometry"), names.index("root.destroy"))

    def test_live_app_passes_the_saved_place_to_the_song_page(self):
        """Wiring guard (live Tk; skipped headless): a construction that forgot to
        pass the song page its place and callback would silently keep it session-only."""
        if app.tk is None:
            self.skipTest("Tkinter is not installed")
        try:
            root = app.tk.Tk()
        except app.tk.TclError:
            self.skipTest("No display available for Tk")
        settings_dir = tempfile.TemporaryDirectory()
        self.addCleanup(settings_dir.cleanup)
        settings_path = Path(settings_dir.name) / "settings.json"
        settings_path.write_text(json.dumps({"song_page_geometry": "+30+40"}), encoding="utf-8")
        patcher = patch.object(
            app.LibraryApp, "_settings_file_path", staticmethod(lambda: settings_path))
        patcher.start()
        self.addCleanup(patcher.stop)
        try:
            application = app.LibraryApp(root)
            self.assertEqual(application.song_page_geometry, "+30+40")
            self.assertEqual(application.song_page._placement.saved_geometry, "+30+40")
            self.assertEqual(application.song_page._placement._report_geometry,
                             application._song_page_geometry_changed)
        finally:
            root.destroy()

    def test_live_app_passes_the_saved_geometry_to_the_builder(self):
        """Wiring guard (live Tk; skipped headless): a construction that forgot to
        pass the geometry inputs would silently disable the whole feature."""
        if app.tk is None:
            self.skipTest("Tkinter is not installed")
        try:
            root = app.tk.Tk()
        except app.tk.TclError:
            self.skipTest("No display available for Tk")
        settings_dir = tempfile.TemporaryDirectory()
        self.addCleanup(settings_dir.cleanup)
        settings_path = Path(settings_dir.name) / "settings.json"
        settings_path.write_text(json.dumps({"course_geometry": "900x620+30+40"}), encoding="utf-8")
        patcher = patch.object(
            app.LibraryApp, "_settings_file_path", staticmethod(lambda: settings_path))
        patcher.start()
        self.addCleanup(patcher.stop)
        try:
            application = app.LibraryApp(root)
            self.assertEqual(application.course_geometry, "900x620+30+40")
            self.assertEqual(application.course_builder._placement.saved_geometry, "900x620+30+40")
            self.assertEqual(application.course_builder._placement._report_geometry,
                             application._course_geometry_changed)
            # Proposal 0035 wiring guard: all six callbacks supplied,
            # so a None default cannot silently ship disabled buttons.
            builder = application.course_builder
            for callback in (builder._filtered_rows,
                             builder._playlist_names,
                             builder._playlist_records,
                             builder._chart_picks,
                             builder._chart_choices,
                             builder._display_order_rows):
                self.assertIsNotNone(callback)
            # And each lambda reaches the intended shell part, read
            # live: swapping the table/filter after construction is
            # seen, and chart_choices drops the packs element.
            rows = [{"Pack": "PackA", "Title": "A",
                     "Type": "dance-single", "Difficulty": "Hard"}]
            application._library_rows_for_course = lambda: list(rows)
            application._table = Mock()
            application._table.display_rows.return_value = ["filtered"]
            application._table.sorted_rows.return_value = ["sorted"]
            application._filter = Mock()
            application._filter.playlist_names.return_value = ["Mine"]
            application._filter.playlist_records.return_value = ["rec"]
            application._filter.type_picks.return_value = {"dance-single"}
            application._filter.difficulty_picks.return_value = {"Hard"}
            self.assertEqual(builder._filtered_rows(), ["filtered"])
            self.assertEqual(builder._playlist_names(), ["Mine"])
            self.assertEqual(builder._playlist_records("Mine"), ["rec"])
            application._filter.playlist_records.assert_called_with("Mine")
            self.assertEqual(builder._chart_picks(),
                             ({"dance-single"}, {"Hard"}))
            self.assertEqual(builder._chart_choices(),
                             (["dance-single"], ["Hard"]))
            self.assertEqual(builder._display_order_rows(), ["sorted"])
            application._table.sorted_rows.assert_called_with(rows)
        finally:
            root.destroy()


class AdvancedSearchGeometryAppTests(unittest.TestCase):
    """Issue #98: validating, storing, and wiring the Advanced Search window's geometry.

    The app-side half; the component half is in tests/test_advanced_search.py.
    The rules are the course window's (issue #25) with this dialog's own
    minimum size, through the shared validator.
    """

    def test_valid_advanced_search_geometry_accepts_and_canonicalizes(self):
        self.assertEqual(app.LibraryApp._valid_advanced_search_geometry("700x640+10+10"), "700x640+10+10")
        self.assertEqual(app.LibraryApp._valid_advanced_search_geometry("700x640-8+100"), "700x640+-8+100")

    def test_valid_advanced_search_geometry_rejects_unusable_values(self):
        for value in (None, "", "abc", "400x600+0+0", "900x500+0+0", "700x640+0", "0x0+0+0"):
            with self.subTest(value=value):
                self.assertIsNone(app.LibraryApp._valid_advanced_search_geometry(value))

    def test_saved_course_geometry_clamps_to_the_new_minimum(self):
        # Proposal 0041: 700-719 wide was valid before Add
        # special ▾; it clamps to 720, position preserved.
        for saved in ("700x440+10+10", "719x500+-8+100"):
            with self.subTest(saved=saved):
                clamped = app.LibraryApp._valid_course_geometry(saved)
                self.assertTrue(clamped.startswith("720x"), clamped)
                self.assertTrue(
                    clamped.endswith(saved[saved.index("+"):]),
                    clamped)
        self.assertIsNone(
            app.LibraryApp._valid_course_geometry("699x440+10+10"))
        self.assertEqual(
            app.LibraryApp._valid_course_geometry("800x500+10+10"),
            "800x500+10+10")

    def test_the_floor_is_this_dialogs_own_minimum_not_the_course_windows(self):
        # Big enough for Advanced Search (480x520) but below the course floor (720 wide).
        self.assertEqual(
            app.LibraryApp._valid_advanced_search_geometry(
                "500x530+10+10"),
            "500x530+10+10")
        self.assertIsNone(app.LibraryApp._valid_course_geometry("500x530+10+10"))
        # Big enough for the course window (440 tall) but below this dialog's floor (520).
        self.assertEqual(app.LibraryApp._valid_course_geometry("900x500+10+10"), "900x500+10+10")
        self.assertIsNone(app.LibraryApp._valid_advanced_search_geometry("900x500+10+10"))

    def make_saving_app(self, directory, advanced_search_geometry, song_page_geometry=None):
        instance = object.__new__(app.LibraryApp)
        instance.settings_path = Path(directory) / "settings.json"
        instance.cache_var = Mock(get=Mock(return_value="/cache"))
        instance.stats_var = Mock(get=Mock(return_value="/stats.xml"))
        instance.install_songs_var = Mock(get=Mock(return_value=""))
        instance.column_visibility = {col: Mock(get=Mock(return_value=True)) for col in app.HEADERS}
        instance._table = _mock_table()
        instance.show_distribution_panel = Mock(get=Mock(return_value=False))
        instance.distribution_metric = Mock(get=Mock(return_value="Meter"))
        instance._filter = Mock(
            pack_picks=Mock(return_value=frozenset()),
            type_picks=Mock(return_value=frozenset()),
            difficulty_picks=Mock(return_value=frozenset()),
            playlist_picks=Mock(return_value=frozenset()))
        instance.course_geometry = None
        instance.advanced_search_geometry = advanced_search_geometry
        instance.song_page_geometry = song_page_geometry
        instance._settings_store = stores.SettingsStore(instance.settings_path)
        instance._settings_store.load()
        return instance

    def test_save_settings_includes_the_key_only_when_a_geometry_is_set(self):
        with tempfile.TemporaryDirectory() as directory:
            instance = self.make_saving_app(directory, "700x640+10+10")
            instance._save_settings()
            data = json.loads((Path(directory) / "settings.json").read_text(encoding="utf-8"))
            self.assertEqual(data["advanced_search_geometry"], "700x640+10+10")
        with tempfile.TemporaryDirectory() as directory:
            instance = self.make_saving_app(directory, None)
            instance._save_settings()
            data = json.loads((Path(directory) / "settings.json").read_text(encoding="utf-8"))
            self.assertNotIn("advanced_search_geometry", data)

    def test_geometry_callback_stores_the_value_and_saves(self):
        instance = object.__new__(app.LibraryApp)
        instance.advanced_search_geometry = None
        instance.song_page_geometry = None
        instance._save_settings = Mock()
        instance._advanced_search_geometry_changed("700x640+5+5")
        self.assertEqual(instance.advanced_search_geometry, "700x640+5+5")
        instance._save_settings.assert_called_once_with()


class CacheDefaultTests(unittest.TestCase):
    """Issue #21: the cache field is seeded from the first existing
    per-platform candidate, or left empty when none exists."""

    def make_root(self):
        if app.tk is None:
            self.skipTest("Tkinter is not installed")
        try:
            root = app.tk.Tk()
        except app.tk.TclError:
            self.skipTest("No display available for Tk")

        def destroy_quietly():
            with contextlib.suppress(Exception):
                root.destroy()

        self.addCleanup(destroy_quietly)
        return root

    def construct(self, settings, first_existing):
        root = self.make_root()
        settings_dir = tempfile.TemporaryDirectory()
        self.addCleanup(settings_dir.cleanup)
        settings_path = Path(settings_dir.name) / "settings.json"
        settings_path.write_text(json.dumps(settings), encoding="utf-8")
        patcher = patch.object(
            app.LibraryApp, "_settings_file_path", staticmethod(lambda: settings_path))
        patcher.start()
        self.addCleanup(patcher.stop)
        guesser = patch.object(app, "first_existing_directory", return_value=first_existing)
        guesser.start()
        self.addCleanup(guesser.stop)
        return app.LibraryApp(root)

    def test_cache_field_prefills_with_the_first_existing_candidate(self):
        with tempfile.TemporaryDirectory() as directory:
            candidate = Path(directory) / "Cache" / "Songs"
            application = self.construct({}, candidate)
            self.assertEqual(application.cache_var.get(), str(candidate))

    def test_cache_field_starts_empty_when_no_candidate_exists(self):
        application = self.construct({}, None)
        self.assertEqual(application.cache_var.get(), "")

    def test_saved_cache_dir_still_wins_over_the_guess(self):
        with tempfile.TemporaryDirectory() as directory:
            candidate = Path(directory) / "Cache" / "Songs"
            application = self.construct({"cache_dir": "/saved/cache"}, candidate)
            self.assertEqual(application.cache_var.get(), "/saved/cache")


class InstallSongsRefreshTests(unittest.TestCase):
    """Issue #349: an Install Songs change re-reads pack data (debounced);
    cache and Stats.xml changes do not."""

    class FakeVar:
        def __init__(self):
            self.value = ""
            self.traces = []

        def trace_add(self, mode, callback):
            self.traces.append(callback)

        def get(self):
            return self.value

        def set(self, value):
            self.value = value
            for callback in self.traces:
                callback()

    class FakeRoot:
        def __init__(self):
            self.scheduled = {}
            self.cancelled = []
            self._next = 0

        def after(self, delay, callback):
            self._next += 1
            self.scheduled[self._next] = (delay, callback)
            return self._next

        def after_cancel(self, ident):
            self.cancelled.append(ident)
            self.scheduled.pop(ident, None)

    def make_instance(self):
        instance = object.__new__(app.LibraryApp)
        instance.root = self.FakeRoot()
        instance.install_songs_var = self.FakeVar()
        instance.cache_var = self.FakeVar()
        instance.stats_var = self.FakeVar()
        instance.cache_var.value = "/cache"
        instance.stats_var.value = "/stats.xml"
        # A real (bare) loader for the cache-match gate, sharing the
        # shell's cache variable as the built app does.
        instance._loader = object.__new__(app.LibraryLoader)
        instance._loader.loaded_source_paths = ("/cache", "/stats.xml")
        instance._loader.cache_var = instance.cache_var
        instance.refreshes = 0
        instance._refresh_pack_data = lambda: setattr(
            instance, "refreshes", instance.refreshes + 1)
        instance._watch_install_songs()
        return instance

    def test_install_songs_change_schedules_a_refresh(self):
        instance = self.make_instance()
        instance.install_songs_var.set("/games/ITGmania/Songs")
        self.assertEqual(len(instance.root.scheduled), 1)
        delay, callback = next(iter(instance.root.scheduled.values()))
        self.assertGreater(delay, 0)
        callback()
        self.assertEqual(instance.refreshes, 1)

    def test_cache_and_stats_changes_do_not_schedule_a_refresh(self):
        instance = self.make_instance()
        instance.cache_var.set("/other/Cache/Songs")
        instance.stats_var.set("/other/Stats.xml")
        self.assertEqual(instance.root.scheduled, {})
        self.assertEqual(instance.refreshes, 0)

    def test_install_change_after_cache_change_does_not_refresh(self):
        # The hybrid guard: cache moved without a Load, then Install
        # Songs moved — re-reading would pair new pack data with the
        # old rows, so the debounced refresh is skipped.
        instance = self.make_instance()
        instance.cache_var.set("/other/Cache/Songs")
        instance.install_songs_var.set("/games/ITGmania/Songs")
        _, callback = next(iter(instance.root.scheduled.values()))
        callback()
        self.assertEqual(instance.refreshes, 0)

    def test_install_change_after_stats_change_still_refreshes(self):
        # A Stats.xml mismatch alone does not block: the rows' pack
        # roots are unaffected by which profile's scores are shown.
        instance = self.make_instance()
        instance.stats_var.set("/other/Stats.xml")
        instance.install_songs_var.set("/games/ITGmania/Songs")
        _, callback = next(iter(instance.root.scheduled.values()))
        callback()
        self.assertEqual(instance.refreshes, 1)

    def test_rapid_writes_coalesce_into_one_refresh(self):
        instance = self.make_instance()
        for value in ("/g", "/ga", "/games/ITGmania/Songs"):
            instance.install_songs_var.set(value)
        self.assertEqual(len(instance.root.scheduled), 1)
        self.assertEqual(len(instance.root.cancelled), 2)
        _, callback = next(iter(instance.root.scheduled.values()))
        callback()
        self.assertEqual(instance.refreshes, 1)


class LibrarySnapshotTests(unittest.TestCase):
    @staticmethod
    def make_app(settings_path, cache_dir, stats_file):
        instance = object.__new__(app.LibraryApp)
        instance.settings_path = settings_path
        instance.cache_var = Mock()
        instance.cache_var.get.return_value = str(cache_dir)
        instance.stats_var = Mock()
        instance.stats_var.get.return_value = str(stats_file)
        instance.install_songs_var = Mock()
        instance.install_songs_var.get.return_value = ""
        instance._filter = Mock(
            pack_picks=Mock(return_value=frozenset()),
            type_picks=Mock(return_value=frozenset()),
            difficulty_picks=Mock(return_value=frozenset()),
            playlist_picks=Mock(return_value=frozenset()))
        instance.status = Mock()
        instance.refresh_table = Mock()
        instance._loaded = Mock()
        # The snapshot store the delegate reads through (proposal 0008):
        # the path is derived from the settings path, as in __init__.
        instance._snapshot_store = stores.SnapshotStore(
            instance.library_cache_path, app.HEADERS, stores.LIBRARY_CACHE_SCHEMA_VERSION)
        instance.course_geometry = None
        instance.advanced_search_geometry = None
        instance.song_page_geometry = None
        return instance

    @staticmethod
    def sample_row():
        return {key: "" for key in (*app.HEADERS, "Course path")}

    @unittest.skipIf(sys.version_info < (3, 11),
                     "the int-string conversion limit is 3.11+")
    def test_distribution_settings_round_trip(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            instance = self.make_app(root / "settings.json", root / "Cache", root / "Stats.xml")
            instance._settings_store = stores.SettingsStore(root / "settings.json")
            instance._settings_store.load()
            instance.column_visibility = {col: Mock(get=Mock(return_value=True)) for col in app.HEADERS}
            instance._table = _mock_table()
            instance.show_distribution_panel = Mock(get=Mock(return_value=True))
            instance.distribution_metric = Mock(get=Mock(return_value="Difficulty"))

            instance._save_settings()

            saved = instance._settings_store.load()
            self.assertTrue(saved.get("show_distribution"))
            self.assertEqual(saved.get("distribution_metric"), "Difficulty")

    def test_clear_chart_filter_resets_diff_and_search_directives(self):
        instance = object.__new__(app.LibraryApp)
        instance.search_var = Mock()
        instance.search_var.get.return_value = 'pack:"In The Groove" diff:Challenge meter:10'
        instance.search_entry = Mock()
        instance.refresh_table = Mock()
        instance.scored_var = Mock()
        instance.favorites_var = Mock(get=Mock(return_value=False))
        instance.pack_filter = Mock()
        instance.type_filter = Mock()
        instance.diff_filter = Mock()
        instance.playlist_filter = Mock()
        instance.root = Mock()
        instance._filter = app.LibraryFilter(
            instance.search_var, instance.scored_var,
            instance.favorites_var,
            frozenset(), frozenset(), frozenset({"Challenge"}),
            instance.search_entry, instance.root)
        instance._filter_choices = ([], [], [], [])
        instance._filter.subscribe(instance._sync_filter_controls)
        instance._filter.subscribe(instance.refresh_table)
        # The panel component, wired to the app the way _build wires it; the Clear
        # itself is the component's since the split (proposal 0005, step 3).
        panel = object.__new__(dp.DistributionPanel)
        panel._get_difficulty = instance._filter.difficulty_picks
        panel._get_favorites_only = instance.favorites_var.get
        panel._get_playlist_picks = instance._filter.playlist_picks
        panel._get_search_text = instance.search_var.get
        panel._apply_chart_filter = instance._filter.apply_chart_filter
        instance.distribution_panel = panel

        panel.clear_chart_filter()

        # Clear removes every chart filter (difficulty and meter here), keeping the pack filter.
        instance.diff_filter.set_selected.assert_called_with(frozenset())
        instance.search_var.set.assert_called_with('pack:"In The Groove"')
        instance.refresh_table.assert_called_once()


class LiveSavedColumnOrderTests(unittest.TestCase):
    """A saved column order from before Subtitle existed (issue #49):
    live Tk, so these stay here — the windows-ui job runs this file."""

    def test_saved_order_without_subtitle_places_it_after_title(self):
        """Issue #49, Finding A: a saved column order from before Subtitle
        existed puts the new column right after Title (mirroring the
        Time/BPM placement), instead of appending it at the far right."""
        if app.tk is None:
            self.skipTest("Tkinter is not installed")
        try:
            root = app.tk.Tk()
        except app.tk.TclError:
            self.skipTest("No display available for Tk")
        try:
            with tempfile.TemporaryDirectory() as directory:
                settings_path = Path(directory) / "settings.json"
                saved = [col for col in app.HEADERS if col != "Subtitle"]
                settings_path.write_text(json.dumps({"column_order": saved}), encoding="utf-8")
                with patch.object(app.LibraryApp, "_settings_file_path",
                                 staticmethod(lambda: settings_path)):
                    application = app.LibraryApp(root)
                order = application._table.layout_state()["column_order"]
                self.assertEqual(order[0], "Title")
                self.assertEqual(order[1], "Subtitle")
                self.assertEqual(order[2:], saved[1:])
        finally:
            root.destroy()

    def test_saved_order_with_subtitle_keeps_its_place(self):
        """A saved order that already places Subtitle is left alone: the
        placement only fills in orders from before the column existed."""
        if app.tk is None:
            self.skipTest("Tkinter is not installed")
        try:
            root = app.tk.Tk()
        except app.tk.TclError:
            self.skipTest("No display available for Tk")
        try:
            with tempfile.TemporaryDirectory() as directory:
                settings_path = Path(directory) / "settings.json"
                saved = [col for col in app.HEADERS if col != "Subtitle"] + ["Subtitle"]
                settings_path.write_text(json.dumps({"column_order": saved}), encoding="utf-8")
                with patch.object(app.LibraryApp, "_settings_file_path",
                                 staticmethod(lambda: settings_path)):
                    application = app.LibraryApp(root)
                order = application._table.layout_state()["column_order"]
                self.assertEqual(order, saved)
        finally:
            root.destroy()


class _ValueVar:
    """A minimal value-carrying stand-in for a Tk variable: get/set over a
    stored string, so tests can preset a value and observe the result."""

    def __init__(self, value, on_set=None):
        self.value = value
        self.on_set = on_set
        self._traces = []

    def get(self):
        return self.value

    def set(self, value):
        self.value = value
        if self.on_set is not None:
            self.on_set()
        for callback in self._traces:
            callback()

    def trace_add(self, mode, callback):
        """Record a write-trace callback, like tk.Variable.trace_add; set() fires it."""
        self._traces.append(callback)
        return f"trace-{len(self._traces)}"


class FilterPersistenceTests(unittest.TestCase):
    """Persisting the Pack/Type/Difficulty dropdowns (proposal 0006):
    the restore rule in _loaded, the saved keys, and the capture of a
    chart-clicked Difficulty by the next save."""

    @staticmethod
    def make_loaded_instance(pack="All packs", type_="All types",
                             difficulty="All difficulties",
                             playlist="All playlists"):
        instance = object.__new__(app.LibraryApp)
        instance.load_button = Mock()
        instance.progress = Mock()
        instance.status = Mock()
        instance.refresh_table = Mock()
        instance.pack_filter = Mock()
        instance.type_filter = Mock()
        instance.diff_filter = Mock()
        instance.playlist_filter = Mock()
        instance.search_entry = Mock()
        instance.root = Mock()
        instance.search_var = _ValueVar("")
        instance.scored_var = _ValueVar(False)
        instance.favorites_var = _ValueVar(False)
        # The real filter, built from the pick sets the way _build
        # builds it; it installs the variable traces itself.
        instance._filter = app.LibraryFilter(
            instance.search_var, instance.scored_var,
            instance.favorites_var,
            app.read_saved_picks(pack, "All packs"),
            app.read_saved_picks(type_, "All types"),
            app.read_saved_picks(difficulty, "All difficulties"),
            instance.search_entry, instance.root,
            playlist_picks=app.read_saved_picks(
                playlist, "All playlists"))
        instance._filter_choices = ([], [], [], [])
        instance._filter.subscribe(instance._sync_filter_controls)
        instance._filter.subscribe(instance.refresh_table)
        instance.course_builder = None
        return instance

    @staticmethod
    def rows(*specs):
        return [{"Pack": pack, "Type": type_, "Difficulty": difficulty, "Title": "Song"}
                for pack, type_, difficulty in specs]

    @staticmethod
    def add_save_machinery(instance, settings_path):
        instance.settings_path = settings_path
        instance.cache_var = Mock(get=Mock(return_value="cache"))
        instance.stats_var = Mock(get=Mock(return_value="stats"))
        instance.install_songs_var = Mock(get=Mock(return_value=""))
        instance.search_var = _ValueVar("distinctive-search-text")
        instance.column_visibility = {column: Mock(get=Mock(return_value=True)) for column in app.HEADERS}
        instance._table = _mock_table()
        instance.show_distribution_panel = Mock(get=Mock(return_value=False))
        instance.distribution_metric = Mock(get=Mock(return_value="Meter"))
        instance.course_geometry = None
        instance.advanced_search_geometry = None
        instance.song_page_geometry = None
        instance._settings_store = stores.SettingsStore(instance.settings_path)
        instance._settings_store.load()

    def test_save_settings_writes_the_filter_keys_and_never_search_text(self):
        with tempfile.TemporaryDirectory() as directory:
            settings_path = Path(directory) / "settings.json"
            instance = self.make_loaded_instance(
                pack="Pack2", type_="dance-double", difficulty="Hard",
                playlist=["Warmup", "Stamina"])
            self.add_save_machinery(instance, settings_path)

            instance._save_settings()

            saved = json.loads(settings_path.read_text(encoding="utf-8"))
        self.assertEqual(saved["filter_pack"], ["Pack2"])
        self.assertEqual(saved["filter_type"], ["dance-double"])
        self.assertEqual(saved["filter_difficulty"], ["Hard"])
        # Playlist picks persist as one sorted list (Proposal 0034).
        self.assertEqual(saved["filter_playlist"],
                         ["Stamina", "Warmup"])
        self.assertFalse(any("search" in key for key in saved))
        self.assertNotIn("distinctive-search-text", saved.values())

    def test_a_playlist_tick_replaces_the_set_and_saves_at_once(self):
        # Proposal 0034: the fourth dropdown's tick rides the same
        # _on_filter_pick_changed path as the other three.
        with tempfile.TemporaryDirectory() as directory:
            settings_path = Path(directory) / "settings.json"
            instance = self.make_loaded_instance()
            self.add_save_machinery(instance, settings_path)

            instance._on_filter_pick_changed(
                "playlist", frozenset({"Warmup", "Stamina"}))

            self.assertEqual(instance._filter.playlist_picks(),
                             frozenset({"Warmup", "Stamina"}))
            saved = json.loads(settings_path.read_text(encoding="utf-8"))
            self.assertEqual(saved["filter_playlist"],
                             ["Stamina", "Warmup"])
            instance.playlist_filter.set_selected.assert_called_with(
                frozenset({"Warmup", "Stamina"}))

    def test_a_chart_clicked_difficulty_is_captured_by_the_next_save(self):
        with tempfile.TemporaryDirectory() as directory:
            settings_path = Path(directory) / "settings.json"
            instance = self.make_loaded_instance()
            self.add_save_machinery(instance, settings_path)

            instance._filter.apply_chart_filter(difficulty=frozenset({"Hard"}))
            instance.diff_filter.set_selected.assert_called_with(
                frozenset({"Hard"}))
            # The click alone writes nothing (proposal §3): the value
            # reaches disk only at the next save, here the unrelated one.
            self.assertFalse(settings_path.exists())
            instance._save_settings()

            saved = json.loads(settings_path.read_text(encoding="utf-8"))
        self.assertEqual(saved["filter_difficulty"], ["Hard"])
















class CourseQueueShellTests(unittest.TestCase):
    """Proposal 0042 §4.3/§6, shell half: the saved fresh queue
    record is carried through unrelated saves before the builder
    ever opens, the report seam writes and clears it
    transactionally, and a report landing while Data paths is
    open marks that dialog so its Cancel restores the file."""

    RECORD = {"version": 1, "kind": "fresh", "title": "Friday",
              "details": {}, "entries": []}
    FUTURE = {"version": 99, "kind": "fresh", "title": "Later",
              "details": {}, "entries": []}

    def make_saving_app(self, directory):
        # A bare shell with just the save machinery, on the
        # CourseGeometryAppTests pattern. course_queue is left
        # unset: each test seeds it (or not) itself.
        instance = object.__new__(app.LibraryApp)
        instance.settings_path = Path(directory) / "settings.json"
        instance.cache_var = _ValueVar("/cache")
        instance.stats_var = _ValueVar("/stats.xml")
        instance.install_songs_var = _ValueVar("")
        instance.courses_var = _ValueVar("")
        instance.column_visibility = {
            col: Mock(get=Mock(return_value=True))
            for col in app.HEADERS}
        instance._table = _mock_table()
        instance.show_distribution_panel = Mock(
            get=Mock(return_value=False))
        instance.distribution_metric = Mock(
            get=Mock(return_value="Meter"))
        instance._filter = Mock(
            pack_picks=Mock(return_value=frozenset()),
            type_picks=Mock(return_value=frozenset()),
            difficulty_picks=Mock(return_value=frozenset()),
            playlist_picks=Mock(return_value=frozenset()))
        instance.course_geometry = None
        instance.advanced_search_geometry = None
        instance.song_page_geometry = None
        instance.status = Mock()
        instance._settings_store = stores.SettingsStore(
            instance.settings_path)
        instance._settings_store.load()
        return instance

    @staticmethod
    def saved(instance):
        return json.loads(
            instance.settings_path.read_text(encoding="utf-8"))

    def test_future_record_carried_through_unrelated_saves(self):
        # Before the builder ever opens: a filter pick, a
        # geometry save, and a profile switch delivery's save
        # each rewrite the file for their own reason and must
        # carry the future record through untouched, or a
        # downgrade session would destroy a newer queue by
        # clicking a filter.
        with tempfile.TemporaryDirectory() as directory:
            instance = self.make_saving_app(directory)
            instance.course_queue = dict(self.FUTURE)
            picks = [frozenset()]
            instance._filter.pack_picks = Mock(
                side_effect=lambda: picks[0])
            instance._save_settings()
            self.assertEqual(
                self.saved(instance)["course_queue"], self.FUTURE)

            picks[0] = frozenset({"Pack"})
            instance._on_filter_pick_changed(
                "pack", frozenset({"Pack"}))
            saved = self.saved(instance)
            self.assertEqual(saved["filter_pack"], ["Pack"])
            self.assertEqual(saved["course_queue"], self.FUTURE)

            instance._course_geometry_changed("900x620+5+5")
            saved = self.saved(instance)
            self.assertEqual(
                saved["course_geometry"], "900x620+5+5")
            self.assertEqual(saved["course_queue"], self.FUTURE)

            # The switch delivery sets stats_var and saves
            # (library_loader); that save carries the record too.
            instance.stats_var.set("/other/Stats.xml")
            instance._save_settings()
            saved = self.saved(instance)
            self.assertEqual(saved["stats_file"], "/other/Stats.xml")
            self.assertEqual(saved["course_queue"], self.FUTURE)

    def test_malformed_record_carried_until_the_builder_opens(self):
        # The shell does not validate the raw value: a malformed
        # record rides unrelated saves until the builder opens,
        # discards it, and reports the clear.
        with tempfile.TemporaryDirectory() as directory:
            instance = self.make_saving_app(directory)
            instance.course_queue = "not a record"
            instance._save_settings()
            self.assertEqual(
                self.saved(instance)["course_queue"],
                "not a record")

    def test_no_record_omits_the_key(self):
        # Absent attribute (a bare instance that never seeded)
        # and an explicit None both omit the key.
        with tempfile.TemporaryDirectory() as directory:
            instance = self.make_saving_app(directory)
            instance._save_settings()
            self.assertNotIn("course_queue", self.saved(instance))
            instance.course_queue = None
            instance._course_geometry_changed("900x620+5+5")
            self.assertNotIn("course_queue", self.saved(instance))

    def test_report_writes_then_clears_the_key(self):
        with tempfile.TemporaryDirectory() as directory:
            instance = self.make_saving_app(directory)
            instance.course_queue = None
            self.assertEqual(
                instance._report_course_queue(
                    dict(self.RECORD)), "")
            self.assertEqual(instance.course_queue, self.RECORD)
            self.assertEqual(
                self.saved(instance)["course_queue"], self.RECORD)
            # A later unrelated save emits the reported record.
            instance._course_geometry_changed("900x620+5+5")
            self.assertEqual(
                self.saved(instance)["course_queue"], self.RECORD)

            self.assertEqual(
                instance._report_course_queue(None), "")
            self.assertIsNone(instance.course_queue)
            self.assertNotIn("course_queue", self.saved(instance))

    def test_failed_report_reverts_the_shell_value(self):
        # The builder is told the report failed and keeps the
        # queue pending; the shell value must go back, or the
        # next unrelated save would write the discarded queue
        # the prompt says was not saved. The Data paths dialog
        # is not marked either: nothing was written.
        with tempfile.TemporaryDirectory() as directory:
            instance = self.make_saving_app(directory)
            instance.course_queue = dict(self.RECORD)
            instance._data_paths_dialog = Mock()
            instance._save_settings()
            newer = dict(self.RECORD, title="Newer")
            with patch("itgmania_library.library_stores.os",
                       wraps=os) as mock_os:
                mock_os.replace.side_effect = OSError("locked")
                error = instance._report_course_queue(newer)
            self.assertEqual(error, "locked")
            self.assertEqual(instance.course_queue, self.RECORD)
            instance._data_paths_dialog \
                .note_settings_saved.assert_not_called()

            instance._course_geometry_changed("900x620+5+5")
            saved = self.saved(instance)
            self.assertEqual(saved["course_queue"], self.RECORD)
            self.assertEqual(
                saved["course_geometry"], "900x620+5+5")

    def test_report_without_a_table_is_an_error_not_a_no_op(self):
        # _save_settings returns "" when the table does not
        # exist, for bare test instances; a queue report must
        # not claim that success, and must revert.
        with tempfile.TemporaryDirectory() as directory:
            instance = self.make_saving_app(directory)
            instance.course_queue = dict(self.RECORD)
            instance._data_paths_dialog = Mock()
            instance._table = None
            error = instance._report_course_queue(
                dict(self.RECORD, title="Newer"))
            self.assertTrue(error)
            self.assertEqual(instance.course_queue, self.RECORD)
            instance._data_paths_dialog \
                .note_settings_saved.assert_not_called()
            self.assertFalse(instance.settings_path.exists())

    def test_report_while_data_paths_open_then_cancel(self):
        # The #420 shape at its sharpest (Proposal 0042 §6):
        # first run, Stats opened empty, a typed Stats path, a
        # queue report landing mid-edit captures the typed path
        # into the file, and Cancel must restore the required
        # paths in the settings file, not only in the box.
        with tempfile.TemporaryDirectory() as directory:
            instance = self.make_saving_app(directory)
            instance.cache_var.set("/cache")
            instance.stats_var.set("")
            instance.course_queue = None
            paths = object.__new__(dialog.DataPathsDialog)
            paths.cache_var = instance.cache_var
            paths.stats_var = instance.stats_var
            paths.install_songs_var = instance.install_songs_var
            paths.courses_var = instance.courses_var
            paths.save_settings = instance._save_settings
            paths._opened_paths = ("/cache", "", "", "")
            paths._saved_while_open = False
            paths._data_paths_window = None
            instance._data_paths_dialog = paths

            instance.stats_var.set("typed-stats")
            self.assertEqual(
                instance._report_course_queue(
                    dict(self.RECORD)), "")
            saved = self.saved(instance)
            self.assertEqual(saved["stats_file"], "typed-stats")
            self.assertEqual(saved["course_queue"], self.RECORD)

            paths.close()  # Cancel
            saved = self.saved(instance)
            self.assertEqual(saved["stats_file"], "")
            self.assertEqual(saved["cache_dir"], "/cache")
            self.assertEqual(saved["course_queue"], self.RECORD)
            self.assertEqual(instance.stats_var.get(), "")

    def test_library_loaded_follows_the_loader(self):
        instance = object.__new__(app.LibraryApp)
        self.assertFalse(instance._library_loaded())
        instance._loader = None
        self.assertFalse(instance._library_loaded())
        instance._loader = Mock(loaded_source_paths=None)
        self.assertFalse(instance._library_loaded())
        # A completed load that found zero charts still counts:
        # its source paths are set.
        instance._loader = Mock(
            loaded_source_paths=("/cache", "/stats.xml"))
        self.assertTrue(instance._library_loaded())

    def test_live_app_seeds_the_saved_queue_raw(self):
        """Wiring guard (live Tk; skipped headless): the shell
        seeds course_queue from settings before constructing
        the builder, future record included, and the builder
        accepts the Proposal 0042 inputs."""
        if app.tk is None:
            self.skipTest("Tkinter is not installed")
        try:
            root = app.tk.Tk()
        except app.tk.TclError:
            self.skipTest("No display available for Tk")
        settings_dir = tempfile.TemporaryDirectory()
        self.addCleanup(settings_dir.cleanup)
        settings_path = Path(settings_dir.name) / "settings.json"
        settings_path.write_text(json.dumps(
            {"course_queue": self.FUTURE}), encoding="utf-8")
        patcher = patch.object(
            app.LibraryApp, "_settings_file_path",
            staticmethod(lambda: settings_path))
        patcher.start()
        self.addCleanup(patcher.stop)
        try:
            application = app.LibraryApp(root)
            self.assertEqual(application.course_queue, self.FUTURE)
            builder = application.course_builder
            self.assertEqual(builder._saved_queue, self.FUTURE)
            self.assertEqual(builder._report_queue,
                             application._report_course_queue)
            self.assertEqual(builder._library_loaded_cb,
                             application._library_loaded)
        finally:
            root.destroy()


class PlaylistDeliveryTests(unittest.TestCase):
    """The playlist delivery step on both paths (Proposal 0034 §4/§6):
    records, choices and pruned picks move with a load and with a
    Sync/switch, and the Sync/switch step is silent so the
    preserving refresh keeps the selection."""

    ROWS = [
        {"Pack": "P", "Type": "dance-single", "Difficulty": "Hard",
         "Title": "One", "Course path": "P/One", "Grade": ""},
        {"Pack": "Q", "Type": "dance-single", "Difficulty": "Hard",
         "Title": "Two", "Course path": "Q/Two", "Grade": ""},
    ]

    def make_instance(self, picks=frozenset(), playlists=None):
        instance = object.__new__(app.LibraryApp)
        instance.pack_filter = Mock()
        instance.type_filter = Mock()
        instance.diff_filter = Mock()
        instance.playlist_filter = Mock()
        instance.search_entry = Mock()
        instance.root = Mock()
        instance.search_var = _ValueVar("")
        instance.scored_var = _ValueVar(False)
        instance.favorites_var = _ValueVar(False)
        instance.show_tree_view = _ValueVar(False)
        instance.refresh_table = Mock()
        instance._filter = app.LibraryFilter(
            instance.search_var, instance.scored_var,
            instance.favorites_var,
            frozenset(), frozenset(), frozenset(),
            instance.search_entry, instance.root,
            playlist_picks=picks)
        instance._filter_choices = ([], [], [], [])
        instance._filter.subscribe(instance._sync_filter_controls)
        instance._filter.subscribe(instance.refresh_table)
        instance._loader = Mock(playlists=playlists or {})
        instance._table = Mock()
        instance._tree = Mock()
        instance.song_page = Mock()
        instance.course_builder = None
        instance._profile_combo = None
        instance._refresh_pack_data = Mock()
        instance._save_settings = Mock()
        return instance

    def test_a_load_delivers_records_choices_and_prunes_picks(self):
        instance = self.make_instance(
            picks=frozenset({"Warmup", "Ghost"}),
            playlists={
                "Warmup": parse_playlist_text("P/*\n"),
                "Stamina": parse_playlist_text("P/One\n")})

        instance._on_library_changed(
            list(self.ROWS), preserve_selection=False)

        # Records and choices landed; the ghost pick pruned inside
        # the load's batch, the surviving pick filters the rows.
        self.assertEqual(instance._filter.playlist_names(),
                         ["Stamina", "Warmup"])
        self.assertEqual(instance._filter_choices[3],
                         ["Stamina", "Warmup"])
        self.assertEqual(instance._filter.playlist_picks(),
                         frozenset({"Warmup"}))
        instance.playlist_filter.set_choices.assert_called_with(
            ["Stamina", "Warmup"])
        instance.playlist_filter.set_selected.assert_called_with(
            frozenset({"Warmup"}))
        self.assertEqual(
            [row["Title"] for row in instance._filter.filter_rows()],
            ["One"])
        # One batched refresh for the whole load, and the prune
        # alone saves nothing (the pinned persistence contract).
        instance.refresh_table.assert_called_once_with()
        instance._save_settings.assert_not_called()

    def test_a_sync_switch_is_silent_and_prunes_to_the_new_profile(self):
        # The test the silent-update design rests on: a switch to a
        # profile without the picked playlist prunes it without a
        # filter notification (batch() here would refresh with
        # preserve_selection=False and destroy the selection), then
        # the preserving refresh draws once.
        instance = self.make_instance(
            picks=frozenset({"Warmup", "Stamina"}),
            playlists={"Stamina": parse_playlist_text("Q/*\n")})
        instance._filter.set_rows(list(self.ROWS))
        instance._filter.set_playlists({
            "Warmup": parse_playlist_text("P/*\n"),
            "Stamina": parse_playlist_text("P/*\n")})
        instance._filter_choices = (
            ["P", "Q"], ["dance-single"], ["Hard"],
            ["Stamina", "Warmup"])
        instance.refresh_table.reset_mock()
        instance.playlist_filter.reset_mock()

        instance._on_library_changed(
            list(self.ROWS), preserve_selection=True,
            changed_keys=set())

        instance.refresh_table.assert_not_called()
        instance._table.refresh_table.assert_called_once_with(
            preserve_selection=True, changed_keys=set())
        self.assertEqual(instance._filter.playlist_picks(),
                         frozenset({"Stamina"}))
        self.assertEqual(instance._filter_choices[3], ["Stamina"])
        instance.playlist_filter.set_choices.assert_called_with(
            ["Stamina"])
        instance.playlist_filter.set_selected.assert_called_with(
            frozenset({"Stamina"}))
        # The surviving pick now means the new profile's list.
        self.assertEqual(
            [row["Title"] for row in instance._filter.filter_rows()],
            ["Two"])
        instance._save_settings.assert_not_called()

    def test_a_same_named_playlist_keeps_its_pick_across_a_switch(self):
        instance = self.make_instance(
            picks=frozenset({"Warmup"}),
            playlists={"Warmup": parse_playlist_text("Q/Two\n")})
        instance._filter.set_rows(list(self.ROWS))
        instance._filter.set_playlists(
            {"Warmup": parse_playlist_text("P/One\n")})
        instance._filter_choices = (
            ["P", "Q"], ["dance-single"], ["Hard"], ["Warmup"])
        instance.refresh_table.reset_mock()

        instance._on_library_changed(
            list(self.ROWS), preserve_selection=True,
            changed_keys=set())

        instance.refresh_table.assert_not_called()
        self.assertEqual(instance._filter.playlist_picks(),
                         frozenset({"Warmup"}))
        self.assertEqual(
            [row["Title"] for row in instance._filter.filter_rows()],
            ["Two"])

    def test_a_new_playlist_file_appears_in_the_choices_after_a_sync(self):
        instance = self.make_instance(playlists={
            "Warmup": parse_playlist_text("P/One\n"),
            "Cool down": parse_playlist_text("Q/Two\n")})
        instance._filter.set_rows(list(self.ROWS))
        instance._filter.set_playlists(
            {"Warmup": parse_playlist_text("P/One\n")})
        instance._filter_choices = (
            ["P", "Q"], ["dance-single"], ["Hard"], ["Warmup"])
        instance.refresh_table.reset_mock()

        instance._on_library_changed(
            list(self.ROWS), preserve_selection=True,
            changed_keys=set())

        self.assertEqual(instance._filter_choices[3],
                         ["Cool down", "Warmup"])
        instance.playlist_filter.set_choices.assert_called_with(
            ["Cool down", "Warmup"])
        self.assertEqual(instance._filter.playlist_picks(),
                         frozenset())


class LayoutSeedTests(unittest.TestCase):
    """Issue #292: the librarian's layout seed must pass sort_keys
    through with no default, so a missing key and an empty list reach
    the table differently (Proposal 0024, D2). Headless, so a
    reintroduced default fails here, not only under live Tk."""

    @staticmethod
    def make_seed(saved_settings):
        # A bare app instance, no window: _layout_seed reads only
        # saved_settings, so nothing else needs building.
        instance = object.__new__(app.LibraryApp)
        instance.saved_settings = saved_settings
        return instance._layout_seed()

    def test_missing_sort_keys_reaches_the_table_as_none(self):
        seed = self.make_seed({})
        self.assertIsNone(seed["sort_keys"])
        self.assertEqual(seed["column_order"], [])
        self.assertEqual(seed["column_widths"], {})

    def test_empty_sort_keys_reaches_the_table_as_empty(self):
        seed = self.make_seed({"sort_keys": []})
        self.assertEqual(seed["sort_keys"], [])

    def test_present_sort_keys_pass_through_unchanged(self):
        seed = self.make_seed({"sort_keys": [["Title", False]]})
        self.assertEqual(seed["sort_keys"], [["Title", False]])


class _StubStatus:
    """A status line without a window: a str behind get/set, like StringVar."""

    def __init__(self, value=""):
        self._value = value

    def get(self):
        return self._value

    def set(self, value):
        self._value = value


class DiscardedSettingsStatusTests(unittest.TestCase):
    """A settings file that exists but cannot be read is discarded for
    defaults, and the status line must say so once the window is built —
    including after the deferred snapshot load rewrites the status line."""

    def test_report_appends_the_message_once_and_keeps_the_snapshot_line(self):
        instance = object.__new__(app.LibraryApp)
        instance._settings_store = stores.SettingsStore(Path("settings.json"))
        instance._settings_store.last_read_error = "Expecting value: line 1 column 1 (char 0)"
        instance.status = _StubStatus("Showing saved library snapshot · 3 charts · last refreshed 2026-11-10 08:00.")

        instance._report_discarded_settings()
        instance._report_discarded_settings()  # the build-time and deferred reports must not duplicate it

        self.assertTrue(instance.status.get().startswith("Showing saved library snapshot"))
        self.assertEqual(instance.status.get().count("Settings file could not be read"), 1)
        self.assertIn("using defaults.", instance.status.get())

    def test_report_does_nothing_without_a_recorded_failure(self):
        instance = object.__new__(app.LibraryApp)
        instance._settings_store = stores.SettingsStore(Path("settings.json"))
        instance.status = _StubStatus("Choose your cache's Songs folder and player Stats.xml, then click Load / refresh.")

        instance._report_discarded_settings()

        self.assertEqual(instance.status.get(),
                         "Choose your cache's Songs folder and player Stats.xml, then click Load / refresh.")


class LiveDiscardedSettingsTests(unittest.TestCase):
    """The same notice in a real window (live Tk; skipped headless)."""

    def make_root(self):
        if app.tk is None:
            self.skipTest("Tkinter is not installed")
        try:
            root = app.tk.Tk()
        except app.tk.TclError:
            self.skipTest("No display available for Tk")
        self.addCleanup(root.destroy)
        return root

    def make_settings(self, content, binary=False):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        settings_path = Path(tmp.name) / "settings.json"
        if binary:
            settings_path.write_bytes(content)
        else:
            settings_path.write_text(content, encoding="utf-8")
        patcher = patch.object(
            app.LibraryApp, "_settings_file_path", staticmethod(lambda: settings_path))
        patcher.start()
        self.addCleanup(patcher.stop)
        return Path(tmp.name), settings_path

    def pump_until(self, root, predicate, timeout=10):
        deadline = time.monotonic() + timeout
        while not predicate() and time.monotonic() < deadline:
            root.update()
            time.sleep(0.02)
        self.assertTrue(predicate(), "timed out waiting for the deferred startup load")

    def test_live_window_reports_corrupt_settings_and_keeps_the_notice(self):
        root = self.make_root()
        self.make_settings("{not json")

        application = app.LibraryApp(root)
        # Visible as soon as the window is built, before the deferred load.
        self.assertIn("Settings file could not be read", application.status.get())
        self.assertIn("using defaults.", application.status.get())
        # And still there once the deferred snapshot load has rewritten the
        # status line (no snapshot file here, so it reports that instead).
        self.pump_until(root, lambda: "No saved library yet." in application.status.get())
        self.assertIn("Settings file could not be read", application.status.get())

    def test_live_window_with_readable_settings_shows_no_notice(self):
        root = self.make_root()
        self.make_settings(json.dumps({"cache_dir": "/cache"}))

        application = app.LibraryApp(root)
        self.pump_until(root, lambda: "No saved library yet." in application.status.get())
        self.assertNotIn("Settings file could not be read", application.status.get())

    def test_live_window_with_a_snapshot_still_reports_discarded_settings(self):
        root = self.make_root()
        settings_dir, settings_path = self.make_settings("{not json")
        # With the settings discarded, the app falls back to its guessed
        # default paths, so the snapshot must be written for those paths
        # to restore — the same paths __init__ derives from the defaults.
        default_cache = app.first_existing_directory(app.cache_dir_candidates())
        cache_dir = str(default_cache) if default_cache is not None else ""
        default_stats = Path.cwd() / "Stats.xml"
        stats_file = str(default_stats) if default_stats.is_file() else ""
        row = {header: "" for header in app.HEADERS}
        row.update({"Title": "Song", "Pack": "P", "Type": "dance-single",
                    "Difficulty": "Hard", "Meter": 10, "Course path": "P/Song"})
        payload = {"schema_version": stores.LIBRARY_CACHE_SCHEMA_VERSION,
                   "cache_dir": cache_dir, "stats_file": stats_file,
                   "refreshed_at": "2026-11-10T08:00:00-05:00", "files": 1,
                   "skipped_files": 0, "files_without_charts": 0,
                   "nested_song_tree": False, "rows": [dict(row) for _ in range(3)]}
        (settings_dir / "library_cache.json").write_text(json.dumps(payload))

        application = app.LibraryApp(root)
        # The snapshot load owns the status line while it runs.
        self.assertEqual(application.status.get(), "Loading saved library…")
        self.pump_until(root, lambda: len(application._table.tree.get_children()) >= 3)
        self.assertTrue(application.status.get().startswith("Showing saved library snapshot"))
        self.assertIn("Settings file could not be read", application.status.get())


class LiveStartupSnapshotTests(unittest.TestCase):
    """Startup with a saved snapshot, in a real window: construction returns
    before the snapshot is read; the load lands once the event loop runs."""

    def test_the_snapshot_loads_after_construction_not_during_it(self):
        if app.tk is None:
            self.skipTest("Tkinter is not installed")
        try:
            root = app.tk.Tk()
        except app.tk.TclError:
            self.skipTest("No display available for Tk")
        self.addCleanup(root.destroy)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        settings_dir = Path(tmp.name)
        settings_path = settings_dir / "settings.json"
        cache_dir = settings_dir / "Cache"
        stats_file = settings_dir / "Stats.xml"
        stats_file.write_text("<Stats/>")
        settings_path.write_text(json.dumps(
            {"cache_dir": str(cache_dir), "stats_file": str(stats_file)}))
        row = {header: "" for header in app.HEADERS}
        row.update({"Title": "Song", "Pack": "P", "Type": "dance-single",
                    "Difficulty": "Hard", "Meter": 10, "Course path": "P/Song"})
        payload = {"schema_version": stores.LIBRARY_CACHE_SCHEMA_VERSION,
                   "cache_dir": str(cache_dir), "stats_file": str(stats_file),
                   "refreshed_at": "2026-11-10T08:00:00-05:00", "files": 1,
                   "skipped_files": 0, "files_without_charts": 0,
                   "nested_song_tree": False, "rows": [dict(row) for _ in range(3)]}
        (settings_dir / "library_cache.json").write_text(json.dumps(payload))
        patcher = patch.object(
            app.LibraryApp, "_settings_file_path", staticmethod(lambda: settings_path))
        patcher.start()
        self.addCleanup(patcher.stop)

        application = app.LibraryApp(root)
        # Nothing has been read yet: the load is scheduled, not done.
        self.assertEqual(application._loader.rows, [])
        self.assertEqual(application.status.get(), "Loading saved library…")
        # Pump the event loop until the deferred load lands and the rows fill in.
        deadline = time.monotonic() + 10
        while len(application._table.tree.get_children()) < 3 and time.monotonic() < deadline:
            root.update()
            time.sleep(0.02)
        self.assertEqual(len(application._loader.rows), 3)
        self.assertTrue(application.status.get().startswith("Showing saved library snapshot"))
        self.assertEqual(len(application._table.tree.get_children()), 3)

    def test_moved_cache_folder_is_noted_on_the_status_line(self):
        if app.tk is None:
            self.skipTest("Tkinter is not installed")
        try:
            root = app.tk.Tk()
        except app.tk.TclError:
            self.skipTest("No display available for Tk")
        self.addCleanup(root.destroy)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        settings_dir = Path(tmp.name)
        settings_path = settings_dir / "settings.json"
        # The cache folder is named in settings and in the snapshot but was
        # never created on disk: ITGmania moved after the snapshot was saved.
        cache_dir = settings_dir / "Cache"
        stats_file = settings_dir / "Stats.xml"
        stats_file.write_text("<Stats/>")
        settings_path.write_text(json.dumps(
            {"cache_dir": str(cache_dir), "stats_file": str(stats_file)}))
        row = {header: "" for header in app.HEADERS}
        row.update({"Title": "Song", "Pack": "P", "Type": "dance-single",
                    "Difficulty": "Hard", "Meter": 10, "Course path": "P/Song"})
        payload = {"schema_version": stores.LIBRARY_CACHE_SCHEMA_VERSION,
                   "cache_dir": str(cache_dir), "stats_file": str(stats_file),
                   "refreshed_at": "2026-11-10T08:00:00-05:00", "files": 1,
                   "skipped_files": 0, "files_without_charts": 0,
                   "nested_song_tree": False, "rows": [dict(row) for _ in range(3)]}
        (settings_dir / "library_cache.json").write_text(json.dumps(payload))
        patcher = patch.object(
            app.LibraryApp, "_settings_file_path", staticmethod(lambda: settings_path))
        patcher.start()
        self.addCleanup(patcher.stop)

        application = app.LibraryApp(root)
        deadline = time.monotonic() + 10
        while len(application._table.tree.get_children()) < 3 and time.monotonic() < deadline:
            root.update()
            time.sleep(0.02)
        self.assertEqual(len(application._loader.rows), 3)
        self.assertIn("The saved cache folder no longer exists.", application.status.get())
        self.assertIn("Choose File → Data paths…, then Load / refresh.", application.status.get())


class LiveDataPathsDialogTests(unittest.TestCase):
    """The Data paths dialog in a real window (UI redesign): the paths panel
    is gone from the main window, the dialog is modal and dismissible, the
    first-run popup appears once at startup, Load with invalid paths opens
    the dialog, and the dialog's note tracks paths differing from the snapshot."""

    def make_root(self):
        if app.tk is None:
            self.skipTest("Tkinter is not installed")
        try:
            root = app.tk.Tk()
        except app.tk.TclError:
            self.skipTest("No display available for Tk")

        def destroy_quietly():
            with contextlib.suppress(Exception):
                root.destroy()

        self.addCleanup(destroy_quietly)
        return root

    @staticmethod
    def pump_until(root, condition, timeout=10):
        deadline = time.monotonic() + timeout
        while not condition() and time.monotonic() < deadline:
            root.update()
            time.sleep(0.02)
        assert condition(), "timed out waiting for the condition"

    def make_settings(self, write_settings=True, snapshot_rows=None):
        """A temp settings directory. write_settings writes settings.json
        pointing at its cache and stats paths (nonexistent unless the caller
        creates them); snapshot_rows writes a snapshot payload when given."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        settings_dir = Path(tmp.name)
        settings_path = settings_dir / "settings.json"
        cache_dir = settings_dir / "Cache"
        stats_file = settings_dir / "Stats.xml"
        stats_file.write_text("<Stats/>")
        if write_settings:
            settings_path.write_text(json.dumps(
                {"cache_dir": str(cache_dir), "stats_file": str(stats_file)}))
        if snapshot_rows is not None:
            payload = {"schema_version": stores.LIBRARY_CACHE_SCHEMA_VERSION,
                       "cache_dir": str(cache_dir), "stats_file": str(stats_file),
                       "refreshed_at": "2026-11-10T08:00:00-05:00", "files": 1,
                       "skipped_files": 0, "files_without_charts": 0,
                       "nested_song_tree": False, "rows": snapshot_rows}
            (settings_dir / "library_cache.json").write_text(json.dumps(payload))
        patcher = patch.object(
            app.LibraryApp, "_settings_file_path", staticmethod(lambda: settings_path))
        patcher.start()
        self.addCleanup(patcher.stop)
        return settings_dir, cache_dir, stats_file

    @staticmethod
    def sample_row(**overrides):
        row = {header: "" for header in app.HEADERS}
        row.update({"Title": "Song", "Pack": "P", "Type": "dance-single",
                    "Difficulty": "Hard", "Meter": 10, "Course path": "P/Song"})
        row.update(overrides)
        return row

    @staticmethod
    def find_button(widget, text):
        for child in widget.winfo_children():
            if isinstance(child, app.tk.Button) and child.cget("text") == text:
                return child
            found = LiveDataPathsDialogTests.find_button(child, text)
            if found is not None:
                return found
        return None

    @staticmethod
    def all_label_texts(widget):
        texts = []
        for child in widget.winfo_children():
            if isinstance(child, app.tk.Label):
                texts.append(child.cget("text"))
            texts.extend(LiveDataPathsDialogTests.all_label_texts(child))
        return texts

    def test_paths_panel_is_gone_from_the_main_window(self):
        root = self.make_root()
        self.make_settings()
        app.LibraryApp(root)
        labels = self.all_label_texts(root)
        self.assertNotIn("Cache / Songs", labels)
        self.assertNotIn("Player Stats.xml", labels)
        self.assertIn("Search", labels)  # the walk itself works

    def test_data_paths_item_is_in_the_file_menu_and_opens_the_dialog(self):
        root = self.make_root()
        self.make_settings()
        application = app.LibraryApp(root)
        menubar = root.nametowidget(root.cget("menu"))
        file_menu = menubar.nametowidget(menubar.entrycget(0, "menu"))
        # Separators have no -label option, so they are skipped.
        labels = [file_menu.entrycget(i, "label") for i in range(file_menu.index("end") + 1)
                  if file_menu.type(i) != "separator"]
        self.assertIn("Data paths…", labels)
        application.open_data_paths_dialog()
        window = application._data_paths_dialog._data_paths_window
        self.assertTrue(window.winfo_exists())
        self.assertEqual(window.title(), "Where is your library?")
        self.find_button(window, "Cancel").invoke()
        self.assertFalse(window.winfo_exists())
        self.assertIsNone(application._data_paths_dialog._data_paths_window)

    def test_dialog_has_four_path_rows_including_courses(self):
        # Proposal 0040 stage 1: the Courses row joins the three
        # existing rows, bound to the shared courses variable, in
        # the taller 560x340 window.
        root = self.make_root()
        _dir, cache_dir, _stats = self.make_settings()
        cache_dir.mkdir(parents=True)
        application = app.LibraryApp(root)
        application.open_data_paths_dialog()
        root.update_idletasks()
        root.update()
        window = application._data_paths_dialog._data_paths_window
        # The canonical 560x340, scaled by the display factor:
        # everything requested fits inside it.
        self.assertGreaterEqual(
            window.winfo_width(), window.winfo_reqwidth())
        self.assertGreaterEqual(
            window.winfo_height(), window.winfo_reqheight())
        labels = [text for text in self.all_label_texts(window)
                  if text]
        self.assertEqual(labels, [
            "Cache / Songs", "Player Stats.xml",
            "Install Songs", "Courses"])

        def entries(widget):
            found = []
            for child in widget.winfo_children():
                if isinstance(child, app.tk.Entry):
                    found.append(child)
                found.extend(entries(child))
            return found

        rows = entries(window)
        self.assertEqual(len(rows), 4)
        rows[3].insert(0, "/my/courses")
        self.assertEqual(
            application.courses_var.get(), "/my/courses")
        self.find_button(window, "Cancel").invoke()

    def test_dialog_is_modal_and_dismisses_with_escape(self):
        root = self.make_root()
        # Usable paths, so the deferred startup load does not open the
        # first-run popup of its own accord while this test pumps.
        _dir, cache_dir, _stats = self.make_settings()
        cache_dir.mkdir(parents=True)
        application = app.LibraryApp(root)
        application.open_data_paths_dialog()
        window = application._data_paths_dialog._data_paths_window
        self.assertEqual(window.grab_status(), "local")
        # A generated key event needs a mapped window: wait until the dialog
        # is viewable, then send Escape and let it land.
        self.pump_until(root, lambda: window.winfo_viewable())
        window.event_generate("<Escape>", when="now")
        for _ in range(3):
            root.update()
            time.sleep(0.02)
        self.assertFalse(window.winfo_exists())
        self.assertIsNone(application._data_paths_dialog._data_paths_window)

    def test_first_run_popup_opens_at_startup_and_does_not_reappear(self):
        root = self.make_root()
        self.make_settings(write_settings=False)
        application = app.LibraryApp(root)
        self.pump_until(root, lambda: application._data_paths_dialog._data_paths_window is not None
                        and application._data_paths_dialog._data_paths_window.winfo_exists())
        window = application._data_paths_dialog._data_paths_window
        self.assertEqual(application._data_paths_dialog._data_paths_note.cget("text"),
                         dialog.DataPathsDialog._DATA_PATHS_FIRST_RUN_NOTE)
        self.assertIn("No saved library yet.", application.status.get())
        self.find_button(window, "Cancel").invoke()
        self.assertFalse(window.winfo_exists())
        # Pumping on must not bring it back: dismissed once per session.
        deadline = time.monotonic() + 0.5
        while time.monotonic() < deadline:
            root.update()
            time.sleep(0.02)
        self.assertIsNone(application._data_paths_dialog._data_paths_window)

    def test_dead_saved_paths_popup_names_the_dead_paths(self):
        root = self.make_root()
        self.make_settings(write_settings=True)  # paths do not exist on disk
        application = app.LibraryApp(root)
        self.pump_until(root, lambda: application._data_paths_dialog._data_paths_window is not None
                        and application._data_paths_dialog._data_paths_window.winfo_exists())
        self.assertEqual(application._data_paths_dialog._data_paths_note.cget("text"),
                         dialog.DataPathsDialog._DATA_PATHS_DEAD_NOTE)
        self.find_button(application._data_paths_dialog._data_paths_window, "Cancel").invoke()

    def test_load_with_invalid_paths_opens_the_dialog(self):
        root = self.make_root()
        self.make_settings(write_settings=True)  # paths do not exist on disk
        application = app.LibraryApp(root)
        # No pumping: the deferred startup load has not run yet, so the
        # dialog here comes from Load, not from the first-run popup.
        application.load_data()
        window = application._data_paths_dialog._data_paths_window
        self.assertTrue(window.winfo_exists())
        self.assertIn("cache folder", application._data_paths_dialog._data_paths_note.cget("text"))
        self.find_button(window, "Cancel").invoke()
        self.assertFalse(window.winfo_exists())

    def test_dialog_load_button_starts_a_scan_with_valid_paths(self):
        root = self.make_root()
        _dir, cache_dir, _stats = self.make_settings(write_settings=True)
        cache_dir.mkdir(parents=True)
        application = app.LibraryApp(root)
        application.open_data_paths_dialog()
        window = application._data_paths_dialog._data_paths_window
        self.find_button(window, "Load library").invoke()
        self.assertFalse(window.winfo_exists())
        self.assertEqual(application.status.get(), "Reading chart cache and player scores…")
        self.assertEqual(str(application.load_button["state"]), "disabled")
        # Wait for the scan to finish before the temp directory is cleaned
        # up: its thread writes the snapshot into that directory. An empty
        # cache reports "No files found", so the button state is the signal.
        self.pump_until(root, lambda: str(application.load_button["state"]) == "normal")

    def test_dialog_note_tracks_paths_differing_from_the_snapshot(self):
        root = self.make_root()
        _dir, cache_dir, _stats = self.make_settings(
            write_settings=True, snapshot_rows=[self.sample_row()])
        application = app.LibraryApp(root)
        self.pump_until(root, lambda: application.status.get().startswith(
            "Showing saved library snapshot"))
        application.open_data_paths_dialog()
        self.assertEqual(application._data_paths_dialog._data_paths_note.cget("text"), "")
        application.cache_var.set("/somewhere/else")
        self.assertEqual(application._data_paths_dialog._data_paths_note.cget("text"),
                         dialog.DataPathsDialog._DATA_PATHS_DIFFER_NOTE)
        application.cache_var.set(str(cache_dir))
        self.assertEqual(application._data_paths_dialog._data_paths_note.cget("text"), "")
        # And when the dialog opens with the paths already moved, the differ
        # note is there from the start, not only after a later edit.
        self.find_button(application._data_paths_dialog._data_paths_window, "Cancel").invoke()
        application.cache_var.set("/somewhere/else")
        application.open_data_paths_dialog()
        self.assertEqual(application._data_paths_dialog._data_paths_note.cget("text"),
                         dialog.DataPathsDialog._DATA_PATHS_DIFFER_NOTE)
        self.find_button(application._data_paths_dialog._data_paths_window, "Cancel").invoke()

    def test_dialog_load_button_with_invalid_paths_stays_open_and_names_them(self):
        root = self.make_root()
        self.make_settings(write_settings=True)  # paths do not exist on disk
        application = app.LibraryApp(root)
        application.open_data_paths_dialog()
        window = application._data_paths_dialog._data_paths_window
        self.find_button(window, "Load library").invoke()
        self.assertTrue(window.winfo_exists())
        # Only the cache is missing here (make_settings writes Stats.xml),
        # so the note names that side alone.
        self.assertIn("cache folder", application._data_paths_dialog._data_paths_note.cget("text"))
        self.assertNotIn("Stats.xml", application._data_paths_dialog._data_paths_note.cget("text"))
        self.find_button(window, "Cancel").invoke()


class LiveFilterPersistenceTests(unittest.TestCase):
    """The persisted filter dropdowns in a real window (proposal 0006):
    seeding at construction, restore on the first load, picks — including
    keyboard picks — saving at once, and the fallback's lazy correction
    surviving a real exit and relaunch. Snapshots are built with the
    app's own snapshot writer, as §6 specifies."""

    def make_root(self):
        if app.tk is None:
            self.skipTest("Tkinter is not installed")
        try:
            root = app.tk.Tk()
        except app.tk.TclError:
            self.skipTest("No display available for Tk")

        def destroy_quietly():
            with contextlib.suppress(Exception):
                root.destroy()

        self.addCleanup(destroy_quietly)
        return root

    @staticmethod
    def pump_until(root, condition, timeout=10):
        deadline = time.monotonic() + timeout
        while not condition() and time.monotonic() < deadline:
            root.update()
            time.sleep(0.02)

    def prepare_library(self, settings_extra, row_specs):
        """A temp settings directory plus its settings path, with the
        snapshot written by the app's own snapshot writer: a throwaway
        application pointed at the same settings file, never pumped, so
        its own deferred snapshot load never runs."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        settings_dir = Path(tmp.name)
        settings_path = settings_dir / "settings.json"
        cache_dir = settings_dir / "Cache"
        stats_file = settings_dir / "Stats.xml"
        stats_file.write_text("<Stats/>")
        settings = {"cache_dir": str(cache_dir), "stats_file": str(stats_file)}
        settings.update(settings_extra)
        settings_path.write_text(json.dumps(settings))
        rows = []
        for title, pack, type_, difficulty in row_specs:
            row = {header: "" for header in app.HEADERS}
            row.update({"Title": title, "Pack": pack, "Type": type_,
                        "Difficulty": difficulty, "Meter": 10,
                        "Course path": f"{pack}/{title}"})
            rows.append(row)
        root = self.make_root()
        with patch.object(app.LibraryApp, "_settings_file_path", staticmethod(lambda: settings_path)):
            writer = app.LibraryApp(root)
            writer._snapshot_store.write(cache_dir, stats_file, rows, len(rows), 0, 0, False)
        root.destroy()
        return settings_path

    def construct(self, root, settings_path):
        patcher = patch.object(
            app.LibraryApp, "_settings_file_path", staticmethod(lambda: settings_path))
        patcher.start()
        self.addCleanup(patcher.stop)
        return app.LibraryApp(root)

    def test_saved_filters_are_seeded_restored_and_applied(self):
        settings_path = self.prepare_library(
            {"filter_pack": "P2", "filter_type": "dance-single", "filter_difficulty": "Challenge"},
            [("One", "P2", "dance-single", "Challenge"),
             ("Two", "P2", "dance-single", "Hard"),
             ("Three", "P1", "dance-single", "Challenge"),
             ("Four", "P2", "dance-double", "Challenge")],
        )
        root = self.make_root()
        application = self.construct(root, settings_path)
        # Seeded at construction, before any load runs.
        self.assertEqual(application.pack_filter.label_text(), "P2")
        self.assertEqual(application.type_filter.label_text(), "dance-single")
        self.assertEqual(application.diff_filter.label_text(), "Challenge")

        self.pump_until(root, lambda: len(application._loader.rows) == 4)
        self.pump_until(root, lambda: len(application._table.tree.get_children()) >= 1)
        for _ in range(10):
            root.update()

        # All three survived the load, and together they filter the
        # table down to the one row that matches all three.
        self.assertEqual(application.pack_filter.label_text(), "P2")
        self.assertEqual(application.type_filter.label_text(), "dance-single")
        self.assertEqual(application.diff_filter.label_text(), "Challenge")
        self.assertEqual(len(application._table.tree.get_children()), 1)

    def test_saved_playlist_pick_is_seeded_restored_and_applied(self):
        # Proposal 0034: the saved pick shows before any load, the
        # load delivers the profile's playlist choices and keeps
        # the pick, and the table narrows to the playlist's songs.
        # The dropdown sits in the second filter row with the
        # other filter controls, below the search row
        # (Proposal 0034 Q5; issue #386).
        settings_path = self.prepare_library(
            {"filter_playlist": ["Warmup"]},
            [("One", "P2", "dance-single", "Hard"),
             ("Two", "P1", "dance-single", "Hard")],
        )
        playlists_dir = settings_path.parent / "Playlists"
        playlists_dir.mkdir()
        (playlists_dir / "Warmup.txt").write_text(
            "P2/One\n", encoding="utf-8")
        (playlists_dir / "Stamina.txt").write_text(
            "P1/*\n", encoding="utf-8")
        root = self.make_root()
        application = self.construct(root, settings_path)
        self.assertEqual(application.playlist_filter.label_text(),
                         "Warmup")
        root.update()
        self.assertIs(
            application.playlist_filter.button.master,
            application.pack_filter.button.master)
        self.assertGreater(
            application.playlist_filter.button.winfo_rooty(),
            application.search_entry.winfo_rooty())

        self.pump_until(root, lambda: len(application._loader.rows) == 2)
        self.pump_until(
            root,
            lambda: len(application._table.tree.get_children()) >= 1)
        for _ in range(10):
            root.update()
        self.assertEqual(application.playlist_filter.label_text(),
                         "Warmup")
        self.assertEqual(application._filter.playlist_picks(),
                         frozenset({"Warmup"}))
        self.assertEqual(application._filter_choices[3],
                         ["Stamina", "Warmup"])
        self.assertEqual(len(application._table.tree.get_children()), 1)

        # Unticking the pick from the keyboard saves at once, like
        # the other dropdowns.
        control = application.playlist_filter
        control.button.focus_force()
        root.update()
        control.button.event_generate("<Key-space>", when="now")
        time.sleep(0.15)
        for _ in range(5):
            root.update()
        self.assertTrue(control.is_open())
        warmup_check = control._popup_checks[2]
        self.assertEqual(warmup_check["text"], "Warmup")
        warmup_check.event_generate("<KeyPress-space>", when="now")
        for _ in range(5):
            root.update()
        self.assertEqual(application._filter.playlist_picks(),
                         frozenset())
        self.assertEqual(control.label_text(), "All playlists")
        saved = json.loads(settings_path.read_text(encoding="utf-8"))
        self.assertEqual(saved.get("filter_playlist"), [])
        control.close()

    def test_multi_pick_settings_round_trip_in_deterministic_order(self):
        # Hand-edited multi-pick lists seed both picks; the next save
        # rewrites them in the deterministic settings order.
        settings_path = self.prepare_library(
            {"filter_pack": ["P2", "P1"],
             "filter_difficulty": ["Challenge", "Easy"]},
            [("One", "P1", "dance-single", "Easy"),
             ("Two", "P2", "dance-single", "Challenge"),
             ("Three", "P3", "dance-single", "Hard")],
        )
        root = self.make_root()
        application = self.construct(root, settings_path)
        self.pump_until(root, lambda: len(application._loader.rows) == 3)
        self.assertEqual(application._filter.pack_picks(),
                         frozenset({"P1", "P2"}))
        self.assertEqual(application._filter.difficulty_picks(),
                         frozenset({"Easy", "Challenge"}))
        application._save_settings()
        saved = json.loads(settings_path.read_text(encoding="utf-8"))
        self.assertEqual(saved["filter_pack"], ["P1", "P2"])
        self.assertEqual(saved["filter_difficulty"],
                         ["Easy", "Challenge"])

    def test_non_string_saved_filters_fall_back_at_startup(self):
        # Proposal 0032 inverts the old pin: a list is now the saved
        # shape, so ["Hard"] seeds the pick; a wholly non-list,
        # non-string value (42) still falls back to unfiltered.
        settings_path = self.prepare_library(
            {"filter_pack": 42, "filter_difficulty": ["Hard"]},
            [("One", "P1", "dance-single", "Hard")],
        )
        root = self.make_root()
        application = self.construct(root, settings_path)

        self.assertEqual(application.pack_filter.label_text(), "All packs")
        self.assertEqual(application.diff_filter.label_text(), "Hard")
        self.assertEqual(application._filter.difficulty_picks(),
                         frozenset({"Hard"}))

    def test_keyboard_picks_in_each_dropdown_save_at_once(self):
        """The live wiring guard (proposal 0032 stage 2): each of the
        three filter buttons drives its pick set from the keyboard —
        Space opens the popup, Space on the focused checkbutton ticks
        it — and the tick saves at once."""
        settings_path = self.prepare_library(
            {},
            [("One", "P1", "dance-single", "Hard"),
             ("Two", "P2", "dance-double", "Challenge")],
        )
        root = self.make_root()
        application = self.construct(root, settings_path)
        self.pump_until(root, lambda: len(application._table.tree.get_children()) >= 2)

        def pump(turns=5):
            for _ in range(turns):
                root.update()

        for control, picks, key in (
                (application.pack_filter,
                 application._filter.pack_picks, "filter_pack"),
                (application.type_filter,
                 application._filter.type_picks, "filter_type"),
                (application.diff_filter,
                 application._filter.difficulty_picks,
                 "filter_difficulty")):
            control.button.focus_force()
            root.update()
            # Space on the button opens the popup (the native Button
            # binding invokes after a short delay, so the loop turns
            # past it); opening an empty control focuses the first
            # choice, and Space on that checkbutton ticks it.
            control.button.event_generate("<Key-space>", when="now")
            time.sleep(0.15)
            pump()
            self.assertTrue(control.is_open())
            first_choice = control._popup_checks[1]
            self.assertIs(root.focus_get(), first_choice)
            expected = first_choice["text"]
            first_choice.event_generate("<KeyPress-space>", when="now")
            pump()
            self.assertEqual(picks(), frozenset({expected}))
            self.assertEqual(control.label_text(), expected)
            saved = json.loads(settings_path.read_text(encoding="utf-8"))
            self.assertEqual(saved.get(key), [expected])
            control.close()
            pump()

    def test_a_fallback_survives_exit_and_relaunch_uncorrected(self):
        settings_path = self.prepare_library(
            {"filter_pack": "Ghost Pack"},
            [("One", "P1", "dance-single", "Hard"),
             ("Two", "P1", "dance-double", "Challenge")],
        )
        root = self.make_root()
        application = self.construct(root, settings_path)
        self.pump_until(root, lambda: len(application._loader.rows) == 2)
        # The saved Pack is not in this library: the load falls back.
        self.assertEqual(application.pack_filter.label_text(), "All packs")

        # Exit through the app's real close path with neither dialog
        # ever opened: no save fires, so the stale value stays on disk,
        # exactly as proposal §3 accepted.
        application._close_app()
        saved = json.loads(settings_path.read_text(encoding="utf-8"))
        self.assertEqual(saved.get("filter_pack"), "Ghost Pack")

        # Relaunch on the same settings: the stale value seeds, the
        # load falls back again, and nothing errors.
        root2 = self.make_root()
        relaunched = self.construct(root2, settings_path)
        self.pump_until(root2, lambda: len(relaunched._loader.rows) == 2)
        self.assertEqual(relaunched.pack_filter.label_text(), "All packs")
        self.assertTrue(relaunched.status.get().startswith("Showing saved library snapshot"))


class LiveFilterWiringTests(unittest.TestCase):
    """The Step 5 wiring guard, live (GLM, PR #167 review): the headless
    guard builds the filter from its own variables, so only a real app
    proves _build wired the filter to the app's variables and the panel
    to the filter."""

    def test_the_filter_and_panel_are_wired_to_the_apps_variables(self):
        if app.tk is None:
            self.skipTest("Tkinter is not installed")
        try:
            root = app.tk.Tk()
        except app.tk.TclError:
            self.skipTest("No display available for Tk")
        try:
            with tempfile.TemporaryDirectory() as directory:
                settings_path = Path(directory) / "settings.json"
                settings_path.write_text("{}", encoding="utf-8")
                with patch.object(app.LibraryApp, "_settings_file_path",
                                 staticmethod(lambda: settings_path)):
                    application = app.LibraryApp(root)
                self.assertIs(application._filter.search_var,
                              application.search_var)
                # The pick sets start empty and the controls
                # display the "All …" labels (proposal 0032).
                self.assertEqual(application._filter.pack_picks(),
                                 frozenset())
                self.assertEqual(application._filter.difficulty_picks(),
                                 frozenset())
                self.assertEqual(application.pack_filter.label_text(),
                                 "All packs")
                self.assertEqual(
                    application.playlist_filter.label_text(),
                    "All playlists")
                self.assertEqual(
                    application.distribution_panel._get_difficulty,
                    application._filter.difficulty_picks)
                self.assertEqual(
                    application.distribution_panel._get_playlist_picks,
                    application._filter.playlist_picks)
                self.assertIs(application._filter.scored_var,
                              application.scored_var)
                self.assertIs(application._filter.favorites_var,
                              application.favorites_var)
                self.assertIs(
                    application.distribution_panel._apply_chart_filter.__self__,
                    application._filter)
                self.assertIs(
                    application.distribution_panel._filter_rows.__self__,
                    application._filter)
                # The shell control itself exists, starts off, and is
                # bound to the app's session-only variable.
                self.assertFalse(application.favorites_var.get())

                def widgets(parent):
                    for child in parent.winfo_children():
                        yield child
                        yield from widgets(child)

                favorites_checks = [
                    widget for widget in widgets(root)
                    if widget.winfo_class() == "Checkbutton"
                    and widget.cget("text") == "Favorites only"]
                self.assertEqual(len(favorites_checks), 1)
                self.assertEqual(str(favorites_checks[0].cget("variable")),
                                 str(application.favorites_var))
                application.favorites_var.set(True)
                self.assertEqual(application._save_settings(), "")
                saved = json.loads(settings_path.read_text(encoding="utf-8"))
                self.assertNotIn("filter_favorites", saved)
                self.assertNotIn("favorites_only", saved)
        finally:
            root.destroy()

    def test_every_bar_control_is_mapped_at_900px(self):
        """Issue #386: at the 900-pixel minimum window every
        search/action and filter control is mapped and inside
        the window, even with every dropdown label maxed."""
        if app.tk is None:
            self.skipTest("Tkinter is not installed")
        try:
            root = app.tk.Tk()
        except app.tk.TclError:
            self.skipTest("No display available for Tk")
        try:
            with tempfile.TemporaryDirectory() as directory:
                settings_path = Path(directory) / "settings.json"
                settings_path.write_text("{}", encoding="utf-8")
                with patch.object(app.LibraryApp, "_settings_file_path",
                                 staticmethod(lambda: settings_path)):
                    application = app.LibraryApp(root)
                long_name = "A very long name that crowds the bar"
                for control in (application.pack_filter,
                                application.type_filter,
                                application.diff_filter,
                                application.playlist_filter):
                    control.set_choices([long_name, "Other"])
                    control.set_selected({long_name, "Other"})
                    self.assertLessEqual(
                        len(control.label_text()), 14)
                # The minimum window size, DPI-scaled: 900x550
                # at 100% scaling.
                min_width, min_height = root.minsize()
                root.geometry(f"{min_width}x{min_height}+0+0")
                root.update()
                controls = [
                    application.search_entry,
                    application.advanced_button,
                    application.load_button,
                    application.export_button,
                    application._course_button,
                    application.dist_button,
                    application.pack_filter.button,
                    application.type_filter.button,
                    application.diff_filter.button,
                    application.playlist_filter.button,
                    application.scored_check,
                    application.favorites_check,
                ]
                for control in controls:
                    self.assertTrue(
                        control.winfo_ismapped(),
                        f"{control} is not mapped at 900px")
                    self.assertLessEqual(
                        control.winfo_rootx()
                        + control.winfo_width(),
                        root.winfo_rootx() + min_width,
                        f"{control} extends past the minimum "
                        "window width")
                # Search and actions share row one; the filter
                # controls share row two.
                self.assertIs(application.advanced_button.master,
                              application.search_entry.master)
                self.assertIs(application.load_button.master,
                              application.search_entry.master)
                self.assertIs(application.dist_button.master,
                              application.search_entry.master)
                self.assertIs(application.scored_check.master,
                              application.pack_filter.button.master)
                self.assertIsNot(application.pack_filter.button.master,
                                 application.search_entry.master)
        finally:
            root.destroy()


class LiveTreeViewSwitchTests(unittest.TestCase):
    """The pack/series view switch, live (Proposal 0025, stage 2): the
    View-menu toggle swaps the flat table's frame for the tree's frame
    and back, and the tree is built and wired to the filter and the
    panel's show_rows.
    """

    def _make_app(self, root, directory):
        settings_path = Path(directory) / "settings.json"
        settings_path.write_text("{}", encoding="utf-8")
        with patch.object(app.LibraryApp, "_settings_file_path",
                         staticmethod(lambda: settings_path)):
            return app.LibraryApp(root)

    @staticmethod
    def _rows(*specs):
        """Chart rows from (title, pack) specs, shaped like the
        snapshot rows a load hands the app."""
        rows = []
        for title, pack in specs:
            row = {header: "" for header in app.HEADERS}
            row.update({"Title": title, "Pack": pack,
                        "Type": "dance-single",
                        "Difficulty": "Challenge", "Meter": 10,
                        "Course path": f"{pack}/{title}"})
            rows.append(row)
        return rows

    @staticmethod
    def pump_until(root, condition, timeout=10):
        deadline = time.monotonic() + timeout
        while not condition() and time.monotonic() < deadline:
            root.update()
            time.sleep(0.02)

    def test_the_distribution_panel_opens_in_tree_mode(self):
        # Greptile on library_librarian.py:1049: the panel packs
        # itself before the sibling callback's frame, and in tree
        # mode the table frame is unpacked, so pack(before=…) raised
        # TclError. The sibling is the active view's frame now.
        if app.tk is None:
            self.skipTest("Tkinter is not installed")
        try:
            root = app.tk.Tk()
        except app.tk.TclError:
            self.skipTest("No display available for Tk")
        try:
            with tempfile.TemporaryDirectory() as directory:
                application = self._make_app(root, directory)
                application.show_tree_view.set(True)
                application._switch_view()
                root.update()
                application.distribution_panel.set_visible(True)
                root.update()
                self.assertTrue(
                    application.distribution_panel.dist_panel
                    .winfo_ismapped())
                packed = application.content_frame.pack_slaves()
                self.assertLess(packed.index(
                    application.distribution_panel.dist_panel),
                    packed.index(application.tree_frame))
        finally:
            root.destroy()

    def test_a_load_in_tree_mode_clears_the_paused_tables_selection(self):
        # Greptile on library_table.py:652: on a load in tree mode
        # the table's subscribed refresh returns early at the
        # is_active gate, so the table keeps the old library's
        # selection and Build course queues stale charts.
        if app.tk is None:
            self.skipTest("Tkinter is not installed")
        try:
            root = app.tk.Tk()
        except app.tk.TclError:
            self.skipTest("No display available for Tk")
        try:
            with tempfile.TemporaryDirectory() as directory:
                application = self._make_app(root, directory)
                # The app schedules its startup snapshot load 50ms
                # after creation; on a slow machine it fires mid-test
                # and its no-snapshot repaint clears the selection
                # this test sets below. A load pressed inside the
                # deferral window supersedes the startup restore, so
                # mark one in flight and the callback returns at once.
                application._loader._load_generation = 1
                application._filter.set_rows(self._rows(
                    ("One", "P1"), ("Two", "P1"), ("Three", "P2")))
                self.pump_until(
                    root, lambda: len(application._table.tree
                                      .get_children()) >= 3)
                first = application._table.tree.get_children()[0]
                application._table.tree.selection_set(first)
                root.update()
                self.assertEqual(
                    application._table.selected_rows()[0]["Title"],
                    "One")
                application.show_tree_view.set(True)
                application._switch_view()
                root.update()
                application._on_library_changed(
                    self._rows(("Four", "P3"), ("Five", "P3")),
                    preserve_selection=False)
                root.update()
                self.assertEqual(
                    application._table.tree.selection(), ())
                self.assertEqual(application._table.selected_rows(), [])
        finally:
            root.destroy()

    def test_the_first_build_lands_all_rows(self):
        # Issue #310: the first build (the table owns nothing yet)
        # uses the larger first-build budget, so all three rows must
        # land.
        if app.tk is None:
            self.skipTest("Tkinter is not installed")
        try:
            root = app.tk.Tk()
        except app.tk.TclError:
            self.skipTest("No display available for Tk")
        try:
            with tempfile.TemporaryDirectory() as directory:
                application = self._make_app(root, directory)
                application._loader._load_generation = 1
                application._filter.set_rows(self._rows(
                    ("One", "P1"), ("Two", "P1"), ("Three", "P2")))
                self.pump_until(
                    root, lambda: len(application._table.tree
                                      .get_children()) >= 3)
                self.assertEqual(
                    len(application._table.tree.get_children()), 3)
        finally:
            root.destroy()

    def test_a_load_in_flat_mode_reads_pack_data_without_refreshing_the_tree(self):
        # Proposal 0025, D8: the load-path pack read is unconditional
        # once it runs on the worker — flat mode no longer skips it —
        # but the hidden tree does not refresh for it.
        if app.tk is None:
            self.skipTest("Tkinter is not installed")
        try:
            root = app.tk.Tk()
        except app.tk.TclError:
            self.skipTest("No display available for Tk")
        try:
            with tempfile.TemporaryDirectory() as directory:
                application = self._make_app(root, directory)
                sentinel = {"sentinel": True}
                application._pack_data = sentinel
                application._on_library_changed(
                    self._rows(("One", "P1")), preserve_selection=False)
                # The read runs on the worker (issue #302), so the
                # data arrives after the load returns. The load clears
                # the mapping first (Revision 2), so waiting for the
                # sentinel to go would return at once — wait for the
                # new pack to be in the data instead.
                self.pump_until(
                    root, lambda: "P1" in application._pack_data)
                self.assertIsNot(application._pack_data, sentinel)
                self.assertIn("P1", application._pack_data)
                self.assertEqual(
                    len(application._tree.tree.get_children()), 0)
        finally:
            root.destroy()

    def test_a_load_in_tree_mode_re_reads_the_pack_data(self):
        if app.tk is None:
            self.skipTest("Tkinter is not installed")
        try:
            root = app.tk.Tk()
        except app.tk.TclError:
            self.skipTest("No display available for Tk")
        try:
            with tempfile.TemporaryDirectory() as directory:
                application = self._make_app(root, directory)
                application._filter.set_rows(self._rows(("One", "P1")))
                application.show_tree_view.set(True)
                application._switch_view()
                # Drain the switch's read first: its result must land
                # before the sentinel is set, so it cannot satisfy the
                # load's assertion below (Gemini's finding 1 on #322).
                # This class's pump_until does not assert on a timeout,
                # so the drain is checked explicitly.
                self.pump_until(
                    root, lambda: application._pack_data != {})
                self.assertNotEqual(application._pack_data, {})
                sentinel = {"sentinel": True}
                application._pack_data = sentinel
                application._on_library_changed(
                    self._rows(("One", "P1")), preserve_selection=False)
                # The read runs on the worker (issue #302), so the
                # data arrives after the load returns. The load clears
                # the mapping first (Revision 2), so waiting for the
                # sentinel to go would return at once — wait for the
                # new pack to be in the data instead.
                self.pump_until(
                    root, lambda: "P1" in application._pack_data)
                self.assertIsNot(application._pack_data, sentinel)
                self.assertIn("P1", application._pack_data)
        finally:
            root.destroy()

    def test_the_switch_swaps_the_table_frame_for_the_tree_frame(self):
        if app.tk is None:
            self.skipTest("Tkinter is not installed")
        try:
            root = app.tk.Tk()
        except app.tk.TclError:
            self.skipTest("No display available for Tk")
        try:
            with tempfile.TemporaryDirectory() as directory:
                application = self._make_app(root, directory)
                root.update()
                self.assertTrue(application.table_frame.winfo_ismapped())
                self.assertFalse(application.tree_frame.winfo_ismapped())
                application.show_tree_view.set(True)
                application._switch_view()
                root.update()
                self.assertFalse(application.table_frame.winfo_ismapped())
                self.assertTrue(application.tree_frame.winfo_ismapped())
                application.show_tree_view.set(False)
                application._switch_view()
                root.update()
                self.assertTrue(application.table_frame.winfo_ismapped())
                self.assertFalse(application.tree_frame.winfo_ismapped())
        finally:
            root.destroy()

    def test_switching_views_moves_the_keyboard_focus_to_the_shown_view(self):
        # Issue #312: _switch_view swapped the frames but never moved
        # focus, so after switching to the tree the flat table — now
        # hidden — still had focus, and Enter opened a song page from
        # its focused row.
        if app.tk is None:
            self.skipTest("Tkinter is not installed")
        try:
            root = app.tk.Tk()
        except app.tk.TclError:
            self.skipTest("No display available for Tk")
        try:
            with tempfile.TemporaryDirectory() as directory:
                application = self._make_app(root, directory)
                # Stop the 50 ms startup load: it would open the modal
                # "Where is your library?" dialog, which takes the
                # keyboard focus (Claude's finding 1 on #329 Rev 3).
                application._loader._load_generation = 1
                root.update()
                # focus_force, not focus_set: the Xvfb harness's idiom
                # (LiveSongPageTests._press_enter). A plain focus_set
                # does not land when the window is not the active one.
                application._table.tree.focus_force()
                root.update()
                self.assertIs(root.focus_get(),
                              application._table.tree)
                application.show_tree_view.set(True)
                application._switch_view()
                # Pump, not a single update: the focus move is deferred
                # to idle time, and the pump gives the callback
                # repeated chances to settle. The pump only adds
                # patience — it does not pin the deferral itself; the
                # spy test below does that (Claude's finding 2).
                self.pump_until(
                    root, lambda: root.focus_get() is application._tree.tree)
                self.assertIs(root.focus_get(),
                              application._tree.tree)
                application.show_tree_view.set(False)
                application._switch_view()
                self.pump_until(
                    root, lambda: root.focus_get() is application._table.tree)
                self.assertIs(root.focus_get(),
                              application._table.tree)
        finally:
            root.destroy()

    def test_the_focus_move_runs_after_the_switch_returns_not_inside_it(self):
        # Issue #312 / Claude's finding 2 on #329 Rev 3: the pumped
        # assertions pass even if after_idle is replaced with a direct
        # call, so they do not pin the deferral itself. A spy on the
        # move does: the switch must return before the move runs.
        if app.tk is None:
            self.skipTest("Tkinter is not installed")
        try:
            root = app.tk.Tk()
        except app.tk.TclError:
            self.skipTest("No display available for Tk")
        try:
            with tempfile.TemporaryDirectory() as directory:
                application = self._make_app(root, directory)
                # Stop the 50 ms startup load: it would open the modal
                # "Where is your library?" dialog, which takes the
                # keyboard focus (Claude's finding 1 on #329 Rev 3).
                application._loader._load_generation = 1
                application._table.tree.focus_force()
                root.update()
                self.assertIs(root.focus_get(),
                              application._table.tree)
                calls = []
                original = application._move_focus_to_active_view

                def spy():
                    calls.append("moved")
                    original()

                application._move_focus_to_active_view = spy
                application.show_tree_view.set(True)
                application._switch_view()
                self.assertEqual(calls, [], "the move ran inside the switch")
                root.update()
                self.assertEqual(calls, ["moved"])
                self.assertIs(root.focus_get(), application._tree.tree)
        finally:
            root.destroy()

    @staticmethod
    def _tree_song_item(application, pack, song_folder):
        """The tree item for one song, by its (pack, song folder) identity."""
        for item, identity in application._tree._item_identities.items():
            if identity == ("song", pack, song_folder):
                return item
        return None

    def test_enter_after_switching_views_opens_the_shown_views_song(self):
        # Issue #312 / Gemini's gap 1 on #329: the focus test proves
        # the widget focus moved, not that Enter opens the shown
        # view's song. Load two songs in different packs, focus the
        # table's row for one, switch to the tree, and press Enter on
        # the focused widget: the song page must open for the tree's
        # song, not the table's. Then switch back and press Enter for
        # the table's song.
        if app.tk is None:
            self.skipTest("Tkinter is not installed")
        try:
            root = app.tk.Tk()
        except app.tk.TclError:
            self.skipTest("No display available for Tk")
        try:
            with tempfile.TemporaryDirectory() as directory:
                application = self._make_app(root, directory)
                # The app schedules its startup snapshot load 50ms
                # after creation; mark one in flight so it returns at
                # once instead of repainting mid-test (the
                # LiveTreeViewSwitchTests pattern).
                application._loader._load_generation = 1
                application._on_library_changed(
                    self._rows(("TableSong", "P1"), ("TreeSong", "P2")),
                    preserve_selection=False)
                self.pump_until(
                    root, lambda: len(application._table.tree
                                      .get_children()) >= 2)
                self.assertEqual(
                    len(application._table.tree.get_children()), 2)
                table = application._table.tree
                title_at = app.HEADERS.index("Title")
                table_rows = {table.item(item, "values")[title_at]: item
                              for item in table.get_children()}
                table.focus(table_rows["TableSong"])
                table.selection_set(table_rows["TableSong"])
                table.focus_force()
                root.update()
                self.assertIs(root.focus_get(), table)
                application.show_tree_view.set(True)
                application._switch_view()
                # A late pack-data rebuild would recreate the item
                # ids under the assertions below; make it stale.
                application._pack_data_generation += 1
                self.pump_until(
                    root, lambda: self._tree_song_item(
                        application, "P2", "P2/TreeSong") is not None)
                tree_song = self._tree_song_item(
                    application, "P2", "P2/TreeSong")
                self.assertIsNotNone(tree_song)
                tree = application._tree.tree
                tree.focus(tree_song)
                tree.selection_set(tree_song)
                root.update()
                self.assertIs(root.focus_get(), tree)
                root.focus_get().event_generate("<Return>", when="now")
                for _ in range(5):
                    root.update()
                page = application.song_page
                self.assertIsNotNone(page.window)
                self.assertEqual(page._title_label["text"], "TreeSong")
                application.show_tree_view.set(False)
                application._switch_view()
                self.pump_until(
                    root, lambda: root.focus_get() is table)
                self.assertIs(root.focus_get(), table)
                table.focus(table_rows["TableSong"])
                table.selection_set(table_rows["TableSong"])
                root.focus_get().event_generate("<Return>", when="now")
                for _ in range(5):
                    root.update()
                self.assertEqual(page._title_label["text"], "TableSong")
        finally:
            root.destroy()

    def test_switching_to_the_tree_focuses_its_first_row(self):
        # Issue #352: after a switch from a table with a focused
        # row, the tree previously had keyboard focus but no item
        # focus, so Enter did nothing. The first tree row now takes
        # item focus; Enter acts on that shown row (toggling it),
        # never on the hidden table's focused row.
        if app.tk is None:
            self.skipTest("Tkinter is not installed")
        try:
            root = app.tk.Tk()
        except app.tk.TclError:
            self.skipTest("No display available for Tk")
        try:
            with tempfile.TemporaryDirectory() as directory:
                application = self._make_app(root, directory)
                # Stop the 50 ms startup load: it would open the modal
                # "Where is your library?" dialog, which takes the
                # keyboard focus (Claude's finding 1 on #329 Rev 3).
                application._loader._load_generation = 1
                application._on_library_changed(
                    self._rows(("TableSong", "P1"), ("TreeSong", "P2")),
                    preserve_selection=False)
                self.pump_until(
                    root, lambda: len(application._table.tree
                                      .get_children()) >= 2)
                self.assertEqual(
                    len(application._table.tree.get_children()), 2)
                table = application._table.tree
                title_at = app.HEADERS.index("Title")
                table_rows = {table.item(item, "values")[title_at]: item
                              for item in table.get_children()}
                table.focus(table_rows["TableSong"])
                table.selection_set(table_rows["TableSong"])
                table.focus_force()
                root.update()
                self.assertIs(root.focus_get(), table)
                application.show_tree_view.set(True)
                application._switch_view()
                # A late pack-data rebuild would recreate the item
                # ids under the assertions below; make it stale.
                application._pack_data_generation += 1
                self.pump_until(
                    root, lambda: self._tree_song_item(
                        application, "P2", "P2/TreeSong") is not None)
                self.assertIsNotNone(self._tree_song_item(
                    application, "P2", "P2/TreeSong"))
                self.pump_until(
                    root, lambda: root.focus_get() is application._tree.tree)
                self.assertIs(root.focus_get(), application._tree.tree)
                tree = application._tree.tree
                first = tree.get_children()[0]
                self.assertEqual(tree.focus(), first)
                was_open = bool(tree.item(first, "open"))
                root.focus_get().event_generate("<Return>", when="now")
                for _ in range(5):
                    root.update()
                # A late pack-data rebuild may recreate the item ids;
                # the row identity and its toggled open state survive.
                first = tree.get_children()[0]
                self.assertEqual(bool(tree.item(first, "open")),
                                 not was_open)
                self.assertIsNone(application.song_page.window)
        finally:
            root.destroy()

    def test_the_tree_is_wired_to_the_filter_and_the_panel(self):
        if app.tk is None:
            self.skipTest("Tkinter is not installed")
        try:
            root = app.tk.Tk()
        except app.tk.TclError:
            self.skipTest("No display available for Tk")
        try:
            with tempfile.TemporaryDirectory() as directory:
                application = self._make_app(root, directory)
                self.assertIsNotNone(application._tree)
                self.assertIs(application._tree._filter,
                              application._filter)
                # A bound method is a fresh object on each access, so
                # compare the bound object and the function, not the
                # method itself (the LiveFilterWiringTests rule).
                self.assertIs(
                    application._tree._show_rows.__self__,
                    application.distribution_panel)
                self.assertIs(
                    application._tree._show_rows.__func__,
                    application.distribution_panel.show_rows.__func__)
        finally:
            root.destroy()

    def test_the_tree_view_choice_is_saved(self):
        if app.tk is None:
            self.skipTest("Tkinter is not installed")
        try:
            root = app.tk.Tk()
        except app.tk.TclError:
            self.skipTest("No display available for Tk")
        try:
            with tempfile.TemporaryDirectory() as directory:
                application = self._make_app(root, directory)
                application.show_tree_view.set(True)
                application._save_settings()
                settings_path = Path(directory) / "settings.json"
                saved = json.loads(settings_path.read_text(
                    encoding="utf-8"))
                self.assertTrue(saved["show_tree_view"])
        finally:
            root.destroy()

    def test_switching_to_the_tree_after_a_flat_load_re_reads_pack_data(self):
        # Claude's finding 2 on #298: the interim Pack.ini-read state
        # is safe only because opening the view re-reads. With the
        # read unconditional (Proposal 0025, D8, issue #302), the flat
        # load already reads once, and the switch reads again — so a
        # stale flat-load read can never be the tree's only data.
        if app.tk is None:
            self.skipTest("Tkinter is not installed")
        try:
            root = app.tk.Tk()
        except app.tk.TclError:
            self.skipTest("No display available for Tk")
        try:
            with tempfile.TemporaryDirectory() as directory:
                application = self._make_app(root, directory)
                application._loader._load_generation = 1
                reads = []
                original = library_packs.read_pack_data

                def counting(pack_names, roots, root_dirs=None,
                             packages_dirs=None):
                    reads.append(1)
                    return original(pack_names, roots,
                                    root_dirs=root_dirs,
                                    packages_dirs=packages_dirs)

                with patch.object(library_packs, "read_pack_data",
                                  counting):
                    application._on_library_changed(
                        self._rows(("One", "P1")),
                        preserve_selection=False)
                    # The read runs on the worker (issue #302).
                    self.pump_until(root, lambda: len(reads) == 1)
                    self.assertEqual(len(reads), 1)
                    self.assertEqual(
                        len(application._tree.tree.get_children()), 0)
                    # The switch's read must land, not just start:
                    # clear the mapping first so its delayed result is
                    # the only thing that can put the pack back.
                    sentinel = {"sentinel": True}
                    application._pack_data = sentinel
                    application.show_tree_view.set(True)
                    application._switch_view()
                    self.pump_until(root, lambda: len(reads) == 2)
                    self.assertEqual(len(reads), 2)
                    self.pump_until(
                        root,
                        lambda: application._pack_data is not sentinel)
                    self.assertIsNot(application._pack_data, sentinel)
                    self.assertIn("P1", application._pack_data)
                    tree = application._tree.tree
                    series = tree.get_children()
                    self.assertEqual(len(series), 1)
                    packs = tree.get_children(series[0])
                    self.assertEqual(len(packs), 1)
                    songs = tree.get_children(packs[0])
                    self.assertEqual(len(songs), 1)
        finally:
            root.destroy()

    def test_a_filter_change_in_tree_mode_rebuilds_the_tree_not_the_table(self):
        # Claude's N1 and Grok's gap 2 on #298: the app subscribes
        # the tree to the filter's change notification. If the
        # subscribe line were dropped, a filter change in tree mode
        # would leave the tree stale and no test would fail — the
        # component test calls refresh by hand.
        if app.tk is None:
            self.skipTest("Tkinter is not installed")
        try:
            root = app.tk.Tk()
        except app.tk.TclError:
            self.skipTest("No display available for Tk")
        try:
            with tempfile.TemporaryDirectory() as directory:
                application = self._make_app(root, directory)
                application._loader._load_generation = 1
                application._on_library_changed(
                    self._rows(("One", "P1"), ("Two", "P2")),
                    preserve_selection=False)
                root.update()
                application.show_tree_view.set(True)
                application._switch_view()
                root.update()
                tree = application._tree.tree

                def song_count():
                    total = 0
                    for series in tree.get_children():
                        for pack in tree.get_children(series):
                            total += len(tree.get_children(pack))
                    return total

                self.assertEqual(song_count(), 2)
                self.assertEqual(
                    len(application._table.tree.get_children()), 2)
                application._filter.set_picks(pack=frozenset({"P1"}))
                root.update()
                self.assertEqual(song_count(), 1)
                self.assertEqual(
                    tree.item(tree.get_children(
                        tree.get_children()[0])[0], "text"), "P1")
                # The paused table keeps the flat rows it had.
                self.assertEqual(
                    len(application._table.tree.get_children()), 2)
        finally:
            root.destroy()

    def test_opening_a_song_from_the_tree_shows_every_chart(self):
        # Claude's N2/N3 and Grok's gap 1 on #298: the tree hands the
        # song's visible rows to _open_song_page_for_rows, which opens
        # the page from the whole library — so a chart hidden by the
        # filter still shows on the page.
        if app.tk is None:
            self.skipTest("Tkinter is not installed")
        try:
            root = app.tk.Tk()
        except app.tk.TclError:
            self.skipTest("No display available for Tk")
        try:
            with tempfile.TemporaryDirectory() as directory:
                application = self._make_app(root, directory)
                application._loader._load_generation = 1
                rows = []
                for difficulty in ("Challenge", "Hard"):
                    row = {header: "" for header in app.HEADERS}
                    row.update({"Title": "One", "Pack": "P1",
                                "Type": "dance-single",
                                "Difficulty": difficulty, "Meter": 10,
                                "Course path": "P1/One"})
                    rows.append(row)
                application._on_library_changed(
                    rows, preserve_selection=False)
                root.update()
                application._filter.set_picks(difficulty=frozenset({"Challenge"}))
                root.update()
                application.show_tree_view.set(True)
                application._switch_view()
                root.update()
                tree = application._tree.tree
                series = tree.get_children()[0]
                pack = tree.get_children(series)[0]
                song = tree.get_children(pack)[0]
                application._tree._open_song(song)
                root.update()
                page = application.song_page
                self.assertIsNotNone(page._song)
                self.assertEqual(
                    sorted(chart["Difficulty"]
                           for chart in page._song["charts"]),
                    ["Challenge", "Hard"])
        finally:
            root.destroy()

    def test_switching_back_to_flat_refreshes_the_table(self):
        # Claude's N4 and GLM's gap 1 on #298: _switch_view's flat
        # branch calls the table's refresh, so the table resumes with
        # the current library. If the call were dropped, the table
        # would return stale and no test would fail.
        if app.tk is None:
            self.skipTest("Tkinter is not installed")
        try:
            root = app.tk.Tk()
        except app.tk.TclError:
            self.skipTest("No display available for Tk")
        try:
            with tempfile.TemporaryDirectory() as directory:
                application = self._make_app(root, directory)
                application._loader._load_generation = 1
                application._on_library_changed(
                    self._rows(("One", "P1")),
                    preserve_selection=False)
                root.update()
                self.assertEqual(
                    len(application._table.tree.get_children()), 1)
                application.show_tree_view.set(True)
                application._switch_view()
                root.update()
                application._on_library_changed(
                    self._rows(("Two", "P2"), ("Three", "P2")),
                    preserve_selection=False)
                root.update()
                # The paused table still shows the old library.
                self.assertEqual(
                    len(application._table.tree.get_children()), 1)
                application.show_tree_view.set(False)
                application._switch_view()
                root.update()
                self.assertEqual(
                    len(application._table.tree.get_children()), 2)
                titles = [application._table.tree.item(child, "values")[0]
                          for child in
                          application._table.tree.get_children()]
                self.assertEqual(sorted(titles), ["Three", "Two"])
        finally:
            root.destroy()

    def test_a_sync_in_tree_mode_refreshes_the_tree_not_the_table(self):
        # Claude's N6 on #298: a sync (preserve_selection) refreshes
        # the active view — the tree in tree mode. If it refreshed
        # the table instead, the tree would go stale and no test
        # would fail.
        if app.tk is None:
            self.skipTest("Tkinter is not installed")
        try:
            root = app.tk.Tk()
        except app.tk.TclError:
            self.skipTest("No display available for Tk")
        try:
            with tempfile.TemporaryDirectory() as directory:
                application = self._make_app(root, directory)
                application._loader._load_generation = 1
                application._on_library_changed(
                    self._rows(("One", "P1")),
                    preserve_selection=False)
                root.update()
                application.show_tree_view.set(True)
                application._switch_view()
                root.update()
                rows = application._filter.library_rows()
                rows[0]["Title"] = "One (edited)"
                application._on_library_changed(
                    rows, preserve_selection=True)
                root.update()
                tree = application._tree.tree
                series = tree.get_children()[0]
                pack = tree.get_children(series)[0]
                song = tree.get_children(pack)[0]
                self.assertEqual(tree.item(song, "text"),
                                 "One (edited)")
                # The table was not refreshed: it still shows the
                # title as it was at load time.
                table_child = application._table.tree.get_children()[0]
                self.assertEqual(
                    application._table.tree.item(table_child,
                                                 "values")[0], "One")
        finally:
            root.destroy()

    def test_switching_to_the_tree_cancels_a_pending_table_refresh(self):
        # Greptile P2 on #298: a table refresh already running in
        # batches keeps going after the switch to the tree, and its
        # last batch overwrites the footer with the table's older
        # count. If the cancel were dropped, filtering the tree and
        # then letting the pending batch land would put the table's
        # count back in the footer.
        if app.tk is None:
            self.skipTest("Tkinter is not installed")
        try:
            root = app.tk.Tk()
        except app.tk.TclError:
            self.skipTest("No display available for Tk")
        try:
            with tempfile.TemporaryDirectory() as directory:
                application = self._make_app(root, directory)
                application._loader._load_generation = 1
                # A zero first-build budget makes the load's refresh
                # schedule its continuation through after() instead
                # of finishing in one batch. (The load is the table's
                # first build, so it uses FIRST_BUILD_BUDGET_SECONDS,
                # not the 12 ms responsive budget.)
                with patch.object(library_table,
                                  "FIRST_BUILD_BUDGET_SECONDS", 0):
                    application._on_library_changed(
                        self._rows(("One", "P1"), ("Two", "P2")),
                        preserve_selection=False)
                    # No root.update() here: the continuation batch
                    # must still be pending when the view switches.
                    application.show_tree_view.set(True)
                    application._switch_view()
                # The filter change refreshes the tree synchronously,
                # so the footer already shows the filtered count
                # before the loop runs the pending table batch.
                application._filter.set_picks(pack=frozenset({"P1"}))
                self.assertEqual(
                    application.count_label.get(),
                    "1 songs shown · 2 total")
                root.update()
                self.assertEqual(
                    application.count_label.get(),
                    "1 songs shown · 2 total")
        finally:
            root.destroy()

    def test_build_course_is_greyed_out_in_tree_mode(self):
        # Ian's call on #298: a selected song does not import to the
        # course builder (a difficulty-free song has no chart to
        # queue), so the button is greyed out in tree mode until the
        # course builder theme decides how a song import works.
        # Export CSV stays enabled — it exports the same file in
        # either view.
        if app.tk is None:
            self.skipTest("Tkinter is not installed")
        try:
            root = app.tk.Tk()
        except app.tk.TclError:
            self.skipTest("No display available for Tk")
        try:
            with tempfile.TemporaryDirectory() as directory:
                application = self._make_app(root, directory)
                application._loader._load_generation = 1
                application._on_library_changed(
                    self._rows(("One", "P1")),
                    preserve_selection=False)
                root.update()
                self.assertEqual(
                    application._course_button.cget("state"), "normal")
                application.show_tree_view.set(True)
                application._switch_view()
                root.update()
                self.assertEqual(
                    application._course_button.cget("state"), "disabled")
                application.show_tree_view.set(False)
                application._switch_view()
                root.update()
                self.assertEqual(
                    application._course_button.cget("state"), "normal")
        finally:
            root.destroy()

    def test_tree_mode_disables_table_controls_and_rewrites_footer(self):
        # Issue #351: Columns and Clear sort do nothing in tree
        # mode, and the footer hint described sorting there.
        if app.tk is None:
            self.skipTest("Tkinter is not installed")
        try:
            root = app.tk.Tk()
        except app.tk.TclError:
            self.skipTest("No display available for Tk")
        try:
            with tempfile.TemporaryDirectory() as directory:
                application = self._make_app(root, directory)
                root.update()
                menu = application._view_menu
                columns = application._columns_menu_index
                clear = application._clear_sort_menu_index
                self.assertEqual(menu.entrycget(columns, "state"), "normal")
                self.assertEqual(menu.entrycget(clear, "state"), "normal")
                self.assertIn("Click to sort",
                              application._footer_hint.cget("text"))
                application.show_tree_view.set(True)
                application._switch_view()
                root.update()
                self.assertEqual(
                    menu.entrycget(columns, "state"), "disabled")
                self.assertEqual(menu.entrycget(clear, "state"), "disabled")
                self.assertIn("Double-click a song",
                              application._footer_hint.cget("text"))
                application.show_tree_view.set(False)
                application._switch_view()
                root.update()
                self.assertEqual(menu.entrycget(columns, "state"), "normal")
                self.assertEqual(menu.entrycget(clear, "state"), "normal")
                self.assertIn("Click to sort",
                              application._footer_hint.cget("text"))
        finally:
            root.destroy()

    def test_pack_series_view_is_first_in_the_view_menu(self):
        # Ian's placement call on #298: "Pack/Series view" sits at
        # the top of the View menu, set apart by a divider — Columns
        # and Clear sort are a related pair below it.
        if app.tk is None:
            self.skipTest("Tkinter is not installed")
        try:
            root = app.tk.Tk()
        except app.tk.TclError:
            self.skipTest("No display available for Tk")
        try:
            with tempfile.TemporaryDirectory() as directory:
                application = self._make_app(root, directory)
                root.update()
                menubar = root.nametowidget(root["menu"])
                view_menu = None
                for i in range(menubar.index("end") + 1):
                    if menubar.type(i) == "cascade" and \
                            menubar.entrycget(i, "label") == "View":
                        view_menu = root.nametowidget(
                            menubar.entrycget(i, "menu"))
                        break
                self.assertIsNotNone(view_menu)
                labels = []
                for j in range(view_menu.index("end") + 1):
                    kind = view_menu.type(j)
                    labels.append(
                        view_menu.entrycget(j, "label")
                        if kind != "separator" else "---")
                self.assertEqual(
                    labels,
                    ["Pack/Series view", "---", "Columns",
                     "Clear sort", "---", "Show distribution panel"])
        finally:
            root.destroy()

    def test_starting_in_tree_mode_greys_out_build_course(self):
        # Claude's finding 1 on #298: the view choice is remembered,
        # so an app that starts in tree mode must grey out Build
        # course right away — the disable cannot wait for a switch.
        # The startup branch has no test of its own (mutation R7,
        # dropping the frame swap, survived), so this test also pins
        # that the tree frame is mapped and the table frame is not.
        if app.tk is None:
            self.skipTest("Tkinter is not installed")
        try:
            root = app.tk.Tk()
        except app.tk.TclError:
            self.skipTest("No display available for Tk")
        try:
            with tempfile.TemporaryDirectory() as directory:
                settings_path = Path(directory) / "settings.json"
                settings_path.write_text(
                    '{"show_tree_view": true}', encoding="utf-8")
                with patch.object(app.LibraryApp, "_settings_file_path",
                                 staticmethod(lambda: settings_path)):
                    application = app.LibraryApp(root)
                root.update()
                self.assertTrue(application.tree_frame.winfo_ismapped())
                self.assertFalse(application.table_frame.winfo_ismapped())
                self.assertEqual(
                    application._course_button.cget("state"), "disabled")
                # Issue #351: the table controls and footer hint
                # start in their tree-mode state too.
                menu = application._view_menu
                self.assertEqual(menu.entrycget(
                    application._columns_menu_index, "state"), "disabled")
                self.assertEqual(menu.entrycget(
                    application._clear_sort_menu_index, "state"), "disabled")
                self.assertIn("Double-click a song",
                              application._footer_hint.cget("text"))
        finally:
            root.destroy()

    def test_starting_in_tree_mode_focuses_the_tree(self):
        # Issue #312, Revision 2: an app that starts in tree mode
        # never switches, so the switch's focus move never runs — the
        # startup branch focuses the shown tree here. Revision 5: the
        # test no longer asserts on focus_get(), which needs the test
        # window to be the foreground window — on Windows, run after
        # other tests, it is not, and focus_force() cannot steal it
        # (Codex's Rev 4 finding: focus_get() was None, the Codex
        # window active). Instead it spies on the tree's focus_set:
        # the startup branch must schedule the move, and the move must
        # call focus_set() on the tree. That the call lands as real
        # keyboard focus is pinned by the switch test, which runs the
        # same helper and passes in sequence on Windows.
        if app.tk is None:
            self.skipTest("Tkinter is not installed")
        try:
            root = app.tk.Tk()
        except app.tk.TclError:
            self.skipTest("No display available for Tk")
        try:
            with tempfile.TemporaryDirectory() as directory:
                settings_path = Path(directory) / "settings.json"
                settings_path.write_text(
                    '{"show_tree_view": true}', encoding="utf-8")
                with patch.object(app.LibraryApp, "_settings_file_path",
                                 staticmethod(lambda: settings_path)):
                    application = app.LibraryApp(root)
                # Stop the 50 ms startup load: it would open the modal
                # "Where is your library?" dialog, which takes the
                # keyboard focus (Claude's finding 1 on #329 Rev 3).
                application._loader._load_generation = 1
                tree = application._tree.tree
                focus_calls = []
                original_focus_set = tree.focus_set

                def focus_spy():
                    focus_calls.append("focused")
                    original_focus_set()

                tree.focus_set = focus_spy
                root.update()
                self.assertEqual(focus_calls, ["focused"])
                # Revision 6 (Claude's nit on the Rev 5 review): when
                # the window has keyboard focus at all, also assert the
                # tree still holds it — that catches a later startup
                # step moving focus away after the tree got it. Under
                # Xvfb the tree has focus after the first update(), so
                # the check runs there; on Windows in sequence the
                # window may not be foreground, focus_get() is None,
                # and the check is skipped — the spy assertion above is
                # the pin in that case.
                if root.focus_get() is not None:
                    self.assertIs(root.focus_get(), tree)
        finally:
            root.destroy()

class LiveBannerStripTests(unittest.TestCase):
    """The banner strip's worker-to-UI path, live (Proposal 0025,
    stage 3): an uncached banner decodes off the UI thread and
    displays through after. The selection tests prime the cache (a
    hit displays at once) and the stale test calls _on_decoded
    directly, so only this test would fail if uncached banners
    never appeared.

    The wait runs through mainloop, not root.update() pumping: the
    worker calls after() from its thread, which Tk only allows
    while the main thread is inside mainloop — under update()
    pumping the worker dies with "main thread is not in main
    loop" and the banner never displays.
    """

    def _make_app(self, root, directory):
        settings_path = Path(directory) / "settings.json"
        settings_path.write_text("{}", encoding="utf-8")
        with patch.object(app.LibraryApp, "_settings_file_path",
                         staticmethod(lambda: settings_path)):
            return app.LibraryApp(root)

    def test_an_uncached_banner_displays_through_the_worker(self):
        if app.tk is None:
            self.skipTest("Tkinter is not installed")
        try:
            root = app.tk.Tk()
        except app.tk.TclError:
            self.skipTest("No display available for Tk")
        try:
            with tempfile.TemporaryDirectory() as directory:
                banner = Path(directory) / "banner.png"
                Image.new("RGB", (400, 200), (200, 30, 30)).save(
                    banner)
                pack_data = {
                    "Alpha": packs.PackInfo(
                        pack="Alpha", series="S",
                        display_title="Alpha", sort_title="Alpha",
                        folder=Path(directory),
                        folders=(Path(directory),),
                        banner_path=banner)}
                # The pack-data read runs on a worker thread: the
                # worker must return this fixture, not the real disk
                # read — the temp dir has no Pack.ini, so the real
                # read drops the banner, the delivery rebuilds the
                # tree with no banner, and the selection shows the
                # placeholder instead of queuing the decode. (The
                # same race the header test patches around; this test
                # failed consistently in the sandbox until patched.)
                snapshot = patch.object(library_packs,
                                        "read_pack_data")
                snapshot_mock = snapshot.start()
                self.addCleanup(snapshot.stop)
                snapshot_mock.return_value = pack_data
                application = self._make_app(root, directory)
                application.show_tree_view.set(True)
                application._switch_view()
                root.update()
                application._pack_data = pack_data
                application._filter.set_rows(
                    LiveTreeViewSwitchTests._rows(("Song A", "Alpha")))
                root.update()
                tree = application._tree
                deadline = time.monotonic() + 10
                queued = []
                delivered = []

                def select():
                    # The startup snapshot load is deferred 50 ms and
                    # rebuilds the tree (clearing the strip), so the
                    # selection happens after it has run — selecting
                    # before mainloop starts would be wiped by it.
                    # The cache is emptied here, on the UI thread in
                    # the same callback as the selection, so no
                    # worker delivery can interleave and refill it
                    # first (issue #380: asserting it empty before
                    # mainloop raced the startup deliveries). The
                    # spies then pin the miss path itself: the
                    # selection queues a decode, and the worker's
                    # result is delivered back.
                    cache = application._image_cache
                    cache._entries.clear()
                    cache._bytes = 0
                    tree.strip.clear()
                    queue_put = tree.strip._queue.put

                    def spy_put(item):
                        queued.append(item)
                        queue_put(item)

                    tree.strip._queue.put = spy_put
                    on_decoded = tree.strip._on_decoded

                    def spy_decoded(generation, path, box, resized,
                                    key=None):
                        delivered.append(resized)
                        on_decoded(generation, path, box, resized,
                                   key)

                    tree.strip._on_decoded = spy_decoded
                    series = tree.tree.get_children("")[0]
                    pack = tree.tree.get_children(series)[0]
                    tree.tree.selection_set(pack)
                    tree.tree.focus(pack)

                def check():
                    if (any(image is not None for image in delivered)
                            and tree.strip._image is not None) or \
                            time.monotonic() > deadline:
                        root.quit()
                    else:
                        root.after(50, check)

                root.after(200, select)
                root.after(250, check)
                root.mainloop()
                self.assertTrue(queued)
                self.assertTrue(
                    any(image is not None for image in delivered))
                self.assertIsNotNone(tree.strip._image)
                self.assertEqual(tree.strip.title, "Alpha")
        finally:
            root.destroy()


class LiveBannerHeaderTests(unittest.TestCase):
    """The header's fixed height, live (Proposal 0029): at the
    900-pixel minimum window the header stays 80 tall and the tree
    takes the full frame width no matter how wide the selected banner
    is, with the distribution panel open or closed, and the banner
    still displays (contained to the height, not clipped).

    The wait runs through mainloop, not root.update() pumping (see
    LiveBannerStripTests): the worker calls after() from its thread,
    which Tk only allows while the main thread is inside mainloop.
    """

    def _make_app(self, root, directory):
        settings_path = Path(directory) / "settings.json"
        settings_path.write_text("{}", encoding="utf-8")
        with patch.object(app.LibraryApp, "_settings_file_path",
                         staticmethod(lambda: settings_path)):
            return app.LibraryApp(root)

    def _make_tree_app(self, root, directory):
        """The app at 900x550 in tree view, with Alpha (a wide
        1400x400 banner on disk) and Beta (no banner) loaded.
        Returns (application, banner path)."""
        banner = Path(directory) / "banner.png"
        Image.new("RGB", (1400, 400), (200, 30, 30)).save(banner)
        pack_data = {
            "Alpha": packs.PackInfo(
                pack="Alpha", series="S",
                display_title="Alpha", sort_title="Alpha",
                folder=Path(directory),
                folders=(Path(directory),),
                banner_path=banner),
            "Beta": packs.PackInfo(
                pack="Beta", series="S",
                display_title="Beta", sort_title="Beta",
                folder=Path(directory),
                folders=(Path(directory),),
                banner_path=None)}
        # The pack-data read runs on a worker thread (issue #302):
        # the worker must return this fixture, not the real disk
        # read — the temp dir has no Pack.ini, so the real read
        # would drop the banner and the strip would show the
        # placeholder. The return value is set before the view
        # switch queues the read, so the worker cannot catch the
        # mock unset. The direct assignment below also makes worker
        # delivery unobservable here — the test cannot tell whether
        # the worker ever delivered — which is acceptable for a
        # layout test; delivery itself is pinned by
        # PackDataWorkerTests.
        snapshot = patch.object(library_packs, "read_pack_data")
        snapshot_mock = snapshot.start()
        self.addCleanup(snapshot.stop)
        snapshot_mock.return_value = pack_data
        application = self._make_app(root, directory)
        root.geometry("900x550+0+0")
        root.update()
        application.show_tree_view.set(True)
        application._switch_view()
        root.update()
        application._pack_data = pack_data
        application._filter.set_rows(
            LiveTreeViewSwitchTests._rows(
                ("Song A", "Alpha"), ("Song B", "Beta")))
        root.update()
        return application, banner

    def _select_pack(self, root, application, name):
        """Select a pack row after the deferred startup load, which
        rebuilds the tree (clearing the strip) — selecting before
        mainloop starts would be wiped by it."""
        tree = application._tree

        def select():
            series = tree.tree.get_children("")[0]
            for pack in tree.tree.get_children(series):
                if tree.tree.item(pack, "text") == name:
                    tree.tree.selection_set(pack)
                    tree.tree.focus(pack)
                    break

        root.after(200, select)

    def _header_height(self, application):
        # The header's fixed height, in display pixels.
        return geometry.scale_pixels(80, application._dpi_scale)

    def _wait_for_header(self, root, application, timeout=10,
                         expect_image=True):
        """Run mainloop until the header is at its fixed height with
        the tree taking the full frame width, or the deadline — the
        async banner decode and the resize re-fit both have to settle
        before the heights are measured."""
        tree = application._tree
        strip = tree.strip
        header = self._header_height(application)
        deadline = time.monotonic() + timeout

        def check():
            root.update_idletasks()
            container = tree.tree.master
            frame = tree._parent
            if ((strip._image is not None) == expect_image
                    and strip._frame.winfo_height() == header
                    and container.winfo_width()
                    == frame.winfo_width()) or \
                    time.monotonic() > deadline:
                root.quit()
            else:
                root.after(50, check)

        root.after(50, check)
        root.mainloop()

    def _wait_for_failed_decode(self, root, deliveries, timeout=10):
        """Run mainloop until a failed decode (resized is None) is
        delivered to the strip, or the deadline. Waiting only for
        the placeholder would pass the instant a shrink clears the
        photo, before the failure arrives (issue #367)."""
        deadline = time.monotonic() + timeout

        def check():
            root.update_idletasks()
            if any(resized is None for resized in deliveries) or \
                    time.monotonic() > deadline:
                root.quit()
            else:
                root.after(50, check)

        root.after(50, check)
        root.mainloop()

    def _assert_header(self, application, expect_image=True):
        tree = application._tree
        strip = tree.strip
        header = self._header_height(application)
        container = tree.tree.master
        frame = tree._parent
        if expect_image:
            self.assertIsNotNone(strip._image)
        else:
            self.assertIsNone(strip._image)
        self.assertEqual(strip._frame.winfo_height(), header)
        self.assertEqual(container.winfo_width(), frame.winfo_width())
        # The columns keep their full configured width in total,
        # not squeezed by the scrollbar: the tree is full-width now,
        # so the sum is the invariant, not each column — and every
        # column stays readable, not collapsed to Tk's 20-pixel
        # minimums.
        self.assertGreaterEqual(
            sum(tree.tree.column(c, "width")
                for c in ("#0", "Folder", "Songs")),
            sum(geometry.scale_pixels(w, application._dpi_scale)
                for w in (280, 160, 60)))
        for column in ("#0", "Folder", "Songs"):
            self.assertGreater(tree.tree.column(column, "width"), 20)

    def test_the_header_stays_80_tall_and_the_tree_takes_the_full_width_at_900px(self):
        if app.tk is None:
            self.skipTest("Tkinter is not installed")
        try:
            root = app.tk.Tk()
        except app.tk.TclError:
            self.skipTest("No display available for Tk")
        try:
            with tempfile.TemporaryDirectory() as directory:
                application, _banner = self._make_tree_app(
                    root, directory)
                self._select_pack(root, application, "Alpha")
                self._wait_for_header(root, application)
                self._assert_header(application)
                # The distribution panel open: the frame narrows
                # further, and the header re-fits instead of the tree.
                application.distribution_panel.toggle()
                root.update()
                self._wait_for_header(root, application)
                self._assert_header(application)
                # A pack with no banner: the placeholder header keeps
                # the same height — its "No banner" label sits in the
                # fixed-height slot.
                self._select_pack(root, application, "Beta")
                self._wait_for_header(root, application,
                                      expect_image=False)
                self._assert_header(application, expect_image=False)
        finally:
            root.destroy()


    def test_a_shrink_with_a_failed_decode_keeps_the_text_readable(self):
        # Issue #367: the wide photo is cleared at once on a shrink
        # (PR #366); if the re-decode at the narrow box then fails,
        # the placeholder and readable text must remain — the old
        # photo must not push the text frame out of the header.
        if app.tk is None:
            self.skipTest("Tkinter is not installed")
        try:
            root = app.tk.Tk()
        except app.tk.TclError:
            self.skipTest("No display available for Tk")
        try:
            with tempfile.TemporaryDirectory() as directory:
                application, banner = self._make_tree_app(
                    root, directory)
                self._select_pack(root, application, "Alpha")
                self._wait_for_header(root, application)
                self._assert_header(application)
                strip = application._tree.strip
                wide_frame = strip._frame.winfo_width()
                # Spy on deliveries so the wait below proves the
                # post-failure state, not just the instant clear.
                deliveries = []
                on_decoded = strip._on_decoded

                def spy(generation, path, box, resized, key=None):
                    deliveries.append(resized)
                    on_decoded(generation, path, box, resized, key)

                strip._on_decoded = spy
                # The banner vanishes, then the distribution panel
                # narrows the frame: a cache miss at the new box,
                # and the queued decode of the missing file fails.
                banner.unlink()
                application.distribution_panel.toggle()
                root.update()
                self._wait_for_failed_decode(root, deliveries)
                root.update_idletasks()
                self.assertTrue(
                    any(resized is None for resized in deliveries),
                    "the failed decode was never delivered")
                self._assert_header(application, expect_image=False)
                self.assertLess(strip._frame.winfo_width(),
                                wide_frame)
                self.assertEqual(
                    strip._image_label.cget("text"), "No banner")
                text = strip._text_frame
                self.assertLessEqual(
                    text.winfo_x() + text.winfo_width(),
                    strip._frame.winfo_width())
                self.assertLessEqual(
                    int(strip._title_label.cget("wraplength")),
                    text.winfo_width())
        finally:
            root.destroy()


class LiveSelectAllTests(unittest.TestCase):
    """Ctrl+A in the results table in a real window (issue #36): the key
    event on the focused tree selects every displayed row, and the
    selection tint follows through the <<TreeviewSelect>> binding."""

    def make_root(self):
        if app.tk is None:
            self.skipTest("Tkinter is not installed")
        try:
            root = app.tk.Tk()
        except app.tk.TclError:
            self.skipTest("No display available for Tk")

        def destroy_quietly():
            with contextlib.suppress(Exception):
                root.destroy()

        self.addCleanup(destroy_quietly)
        return root

    @staticmethod
    def pump_until(root, condition, timeout=10):
        deadline = time.monotonic() + timeout
        while not condition() and time.monotonic() < deadline:
            root.update()
            time.sleep(0.02)

    def test_ctrl_a_selects_all_displayed_rows_and_tints_them(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        settings_dir = Path(tmp.name)
        settings_path = settings_dir / "settings.json"
        cache_dir = settings_dir / "Cache"
        stats_file = settings_dir / "Stats.xml"
        stats_file.write_text("<Stats/>")
        settings_path.write_text(json.dumps(
            {"cache_dir": str(cache_dir), "stats_file": str(stats_file)}))
        rows = []
        for title in ("One", "Two", "Three"):
            row = {header: "" for header in app.HEADERS}
            row.update({"Title": title, "Pack": "P", "Type": "dance-single",
                        "Difficulty": "Hard", "Meter": 10,
                        "Course path": f"P/{title}"})
            rows.append(row)
        # The snapshot is written by the app's own writer, from a
        # throwaway application that is never pumped.
        writer_root = self.make_root()
        with patch.object(app.LibraryApp, "_settings_file_path", staticmethod(lambda: settings_path)):
            writer = app.LibraryApp(writer_root)
            writer._snapshot_store.write(cache_dir, stats_file, rows, len(rows), 0, 0, False)
        writer_root.destroy()

        root = self.make_root()
        patcher = patch.object(
            app.LibraryApp, "_settings_file_path", staticmethod(lambda: settings_path))
        patcher.start()
        self.addCleanup(patcher.stop)
        application = app.LibraryApp(root)
        self.pump_until(root, lambda: len(application._table.tree.get_children()) == 3)
        children = application._table.tree.get_children()
        self.assertEqual(len(children), 3)
        self.assertEqual(application._table.tree.selection(), ())

        application._table.tree.focus_force()
        for _ in range(5):
            root.update()
        application._table.tree.event_generate("<Control-a>", when="now")
        # The selection itself lands synchronously in the handler; the
        # tint follows through the <<TreeviewSelect>> event, so pump
        # until the tracker has caught up.
        self.pump_until(root, lambda: application._table._tree_tint.items == set(children))

        self.assertEqual(set(application._table.tree.selection()), set(children))
        self.assertEqual(application._table._tree_tint.items, set(children))


class CourseReloadNotificationTests(unittest.TestCase):
    def _run_loaded(self, course_builder):
        """Run the real _on_library_changed for an empty library on a fake window."""
        instance = object.__new__(app.LibraryApp)
        instance.load_button = Mock()
        instance.progress = Mock()
        instance._filter = MagicMock()
        instance._table = Mock()
        instance.pack_filter = Mock()
        instance.type_filter = Mock()
        instance.diff_filter = Mock()
        instance.playlist_filter = Mock()
        instance.status = Mock()
        instance.course_builder = course_builder
        instance.song_page = Mock()
        instance._on_library_changed([], preserve_selection=False)
        return instance

    def test_loaded_tells_the_course_builder_the_library_reloaded(self):
        builder = Mock()
        self._run_loaded(builder)
        builder.on_library_reloaded.assert_called_once_with()

    def test_loaded_without_a_course_builder_still_completes(self):
        self._run_loaded(None)  # the pre-_build state: no builder yet, no error

    def test_loaded_closes_the_song_page_on_a_load_and_on_a_sync(self):
        """The shell closes the song page on a library reload and on a
        score sync, so a stale page never shows old scores (proposal 0011)."""
        instance = self._run_loaded(Mock())
        instance.song_page.close.assert_called_once_with()
        instance._on_library_changed([], preserve_selection=True)
        self.assertEqual(instance.song_page.close.call_count, 2)




class LoaderDelegationTests(unittest.TestCase):
    """The app's thin load_data / sync_scores delegation (proposal 0009
    Step 4): the File menu and startup paths call the app, which hands off
    to the loader — the engine methods are not duplicated in LibraryApp."""

    def test_load_data_and_sync_scores_reach_the_loader(self):
        instance = object.__new__(app.LibraryApp)
        instance._loader = Mock()

        instance.load_data()
        instance._loader.load_data.assert_called_once_with()

        instance.sync_scores()
        instance._loader.sync_scores.assert_called_once_with()

    def test_paths_match_loaded_asks_the_loader(self):
        """The dialog's path check goes through the shell's named delegate
        (proposal 0014), not an anonymous lambda or a private loader name."""
        instance = object.__new__(app.LibraryApp)
        instance._loader = Mock()
        instance._loader.paths_match_loaded.return_value = False

        self.assertFalse(instance._paths_match_loaded())
        instance._loader.paths_match_loaded.assert_called_once_with()


class StartupWiringTests(unittest.TestCase):
    """The named startup steps wire the right shell parts together
    (proposal 0014). Headless: a bare shell with Mock parts, so a swapped or
    misnamed argument fails here, not only in a live window."""

    def test_init_dialog_binds_the_two_delegates(self):
        instance = object.__new__(app.LibraryApp)
        instance.root = Mock()
        instance.cache_var, instance.stats_var = Mock(), Mock()
        instance._dpi_scale = 1.0
        with patch.object(app, "DataPathsDialog") as dialog_class:
            instance._init_dialog()
        kwargs = dialog_class.call_args.kwargs
        self.assertEqual(kwargs["load_callback"], instance.load_data)
        self.assertEqual(kwargs["paths_match_loaded"], instance._paths_match_loaded)
        self.assertEqual(kwargs["save_settings"], instance._save_settings)
        self.assertIs(instance._data_paths_dialog, dialog_class.return_value)

    @staticmethod
    def make_shell(saved_settings=None):
        instance = object.__new__(app.LibraryApp)
        instance.root = Mock()
        instance._snapshot_store = Mock()
        instance._snapshot_store.snapshot_path.is_file.return_value = False
        instance._manifest_store = Mock()
        instance.cache_var, instance.stats_var = Mock(), Mock()
        instance.status, instance.progress = Mock(), Mock()
        instance.load_button = Mock()
        instance._data_paths_dialog = Mock()
        instance.saved_settings = saved_settings or {}
        return instance

    def test_init_loader_hands_each_input_the_intended_shell_part(self):
        instance = self.make_shell()
        instance._report_discarded_settings = Mock()

        instance._init_loader()

        loaded = instance._loader
        self.assertIs(loaded.snapshot_store, instance._snapshot_store)
        self.assertIs(loaded.manifest_store, instance._manifest_store)
        self.assertIs(loaded.cache_var, instance.cache_var)
        self.assertIs(loaded.stats_var, instance.stats_var)
        self.assertIs(loaded.status, instance.status)
        self.assertIs(loaded.progress, instance.progress)
        self.assertIs(loaded.load_button, instance.load_button)
        self.assertEqual(loaded.set_sync_menu_state, instance._set_sync_menu_state)
        self.assertEqual(loaded.on_library_changed, instance._on_library_changed)
        self.assertEqual(loaded.on_nothing_loaded, instance._on_nothing_loaded)
        self.assertIs(loaded.report_discarded_settings,
                      instance._report_discarded_settings)
        self.assertEqual(loaded.save_settings, instance._save_settings)
        self.assertIs(loaded.dialog, instance._data_paths_dialog)
        self.assertIs(loaded.root, instance.root)

    def test_had_saved_paths_follows_the_saved_path_keys(self):
        for saved, expected in (
                ({}, False), ({"cache_dir": "x"}, True),
                ({"stats_file": "y"}, True),
                # Empty required keys beside a saved optional row
                # are still a first run, not dead saved paths.
                ({"cache_dir": "", "stats_file": "",
                  "courses_dir": "z"}, False)):
            instance = self.make_shell(saved)
            instance._report_discarded_settings = Mock()
            instance._init_loader()
            self.assertIs(instance._loader.had_saved_paths, expected, saved)

    def test_init_loader_reports_discarded_settings_before_starting(self):
        instance = self.make_shell()
        events = []
        instance._report_discarded_settings = Mock(
            side_effect=lambda: events.append("report"))
        with patch.object(app.LibraryLoader, "start",
                          lambda self: events.append("start")):
            instance._init_loader()
        self.assertEqual(events, ["report", "start"])

    def test_main_loads_fonts_before_creating_the_window(self):
        # Proposal 0017 §4.3: load_fonts() then theme.apply_fonts()
        # then tk.Tk(). A font loaded after the first window exists
        # would not reach the widgets, so the order is the contract.
        events = []
        applied = {}
        root = Mock()
        fake_tk = Mock()
        fake_tk.Tk.side_effect = lambda: events.append("tk") or root

        def apply_fonts(**kwargs):
            events.append("apply")
            applied.update(kwargs)

        with (patch.object(app, "declare_dpi_awareness",
                           lambda: events.append("dpi")),
              patch.object(app, "load_fonts",
                           lambda: events.append("load")
                           or FontLoadResult(True, False)),
              patch.object(theme, "apply_fonts", apply_fonts),
              patch.object(app, "tk", fake_tk),
              patch.object(app, "LibraryApp")):
            app.main()
        self.assertEqual(events, ["dpi", "load", "apply", "tk"])
        self.assertEqual(applied, {"barlow": True, "wendy": False})

    def test_main_reports_failed_fonts_on_stderr(self):
        # Proposal 0017 erratum: when files failed to load, main()
        # says so on stderr, so the Windows smoke check can read why
        # the app is in Segoe.
        root = Mock()
        fake_tk = Mock()
        fake_tk.Tk.return_value = root
        failed = FontLoadResult(
            False, False, (), ("C:/fonts/BarlowCondensed-Light.ttf",))
        with (patch.object(app, "declare_dpi_awareness"),
              patch.object(app, "load_fonts", return_value=failed),
              patch.object(theme, "apply_fonts"),
              patch.object(app, "tk", fake_tk),
              patch.object(app, "LibraryApp"),
              contextlib.redirect_stderr(io.StringIO()) as err):
            app.main()
        self.assertIn("BarlowCondensed-Light.ttf", err.getvalue())


class SyncMenuStateTests(unittest.TestCase):
    """The app-side _set_sync_menu_state (it stays in the shell: it touches
    the File menu). The engine half of the sync lives in the loader now."""

    def test_set_sync_menu_state_configures_the_entry(self):
        instance = object.__new__(app.LibraryApp)
        instance._file_menu = Mock()
        instance._set_sync_menu_state("disabled")
        instance._file_menu.entryconfigure.assert_called_once_with(
            "Sync scores from Stats.xml", state="disabled")



class LiveLoadProgressTests(unittest.TestCase):
    """A real scan in a real window: the bar goes determinate, the status
    counts files, and the bar is indeterminate again when the load lands."""

    def test_scan_shows_file_progress_and_restores_the_bar(self):
        if app.tk is None:
            self.skipTest("Tkinter is not installed")
        try:
            root = app.tk.Tk()
        except app.tk.TclError:
            self.skipTest("No display available for Tk")
        self.addCleanup(root.destroy)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        settings_dir = Path(tmp.name)
        settings_path = settings_dir / "settings.json"
        cache_dir = settings_dir / "Cache"
        cache_dir.mkdir()
        fixtures = Path(__file__).parent / "fixtures"
        sample = (fixtures / "plain_tune.cache").read_text(encoding="utf-8")
        for index in range(60):
            (cache_dir / f"tune-{index:03}.cache").write_text(sample, encoding="utf-8")
        stats_file = settings_dir / "Stats.xml"
        stats_file.write_text((fixtures / "Stats.xml").read_text(encoding="utf-8"))
        patcher = patch.object(
            app.LibraryApp, "_settings_file_path", staticmethod(lambda: settings_path))
        patcher.start()
        self.addCleanup(patcher.stop)

        application = app.LibraryApp(root)
        application.cache_var.set(str(cache_dir))
        application.stats_var.set(str(stats_file))
        # Record every status the scan sets, including the ones the poller
        # applies in a single drain between pump turns.
        seen = []
        real_set = application.status.set

        def record(value):
            seen.append(value)
            real_set(value)

        application.status.set = record

        application.load_data()
        deadline = time.monotonic() + 15
        while len(application._loader.rows) == 0 and time.monotonic() < deadline:
            root.update()
            time.sleep(0.02)
        self.assertEqual(len(application._loader.rows), 120)  # 60 files, 2 charts each
        # The initial report (0 of 60) and the first loop report (25 of 60)
        # pin the two different progress puts in the worker.
        self.assertIn("Reading chart cache… 0 / 60 files", seen)
        self.assertTrue(any("25 / 60 files" in text for text in seen),
                        f"no loop-report status among: {seen}")
        self.assertTrue(any("about" in text and "s left" in text for text in seen),
                        f"no ETA status among: {seen}")
        self.assertIn("Saving snapshot…", seen)
        self.assertTrue(application.status.get().startswith(
            "Scanned 60 files · parsed 120 charts"))
        # The bar is indeterminate again for the next snapshot restore.
        # ["mode"] is a Tcl index object, so the comparison needs str().
        self.assertEqual(str(application.progress["mode"]), "indeterminate")
        self.assertEqual(application.progress["value"], 0)


class DialogKeyBindingTests(unittest.TestCase):
    # The Advanced Search dialog tests live in tests/test_advanced_search.py,
    # with the component they now test.

    def test_main_escape_clears_search_only_when_no_dialog_is_open(self):
        instance = object.__new__(app.LibraryApp)
        instance._filter = Mock()
        open_window = Mock()
        open_window.winfo_exists.return_value = True
        closed_window = Mock()
        closed_window.winfo_exists.return_value = False

        instance.advanced_search = Mock()
        instance.advanced_search.window = None
        instance.about_window = None
        instance.course_builder = Mock()
        instance.course_builder.window = closed_window
        instance.song_page = Mock()
        instance.song_page.window = None
        instance._on_main_escape()
        # No dialog open: Escape clears the search.
        instance._filter.clear_search.assert_called_once()

        instance._filter.clear_search.reset_mock()
        instance.course_builder.window = open_window
        instance._on_main_escape()
        instance._filter.clear_search.assert_not_called()  # Build course open

        instance.course_builder.window = None
        instance.advanced_search.window = open_window
        instance._on_main_escape()
        instance._filter.clear_search.assert_not_called()  # Advanced Search open

        instance.advanced_search.window = None
        instance.about_window = open_window
        instance._on_main_escape()
        instance._filter.clear_search.assert_not_called()  # About open

        instance._filter.clear_search.reset_mock()
        instance.about_window = None
        instance.song_page.window = open_window
        instance._on_main_escape()
        instance._filter.clear_search.assert_not_called()  # Song page open

    def test_select_all_rows_selects_exactly_the_displayed_rows(self):
        # Issue #36's headless pin: the handler selects the tree's
        # current children — the filtered set — in one selection_set.
        table = object.__new__(app.LibraryTable)
        table.tree = Mock()
        table.tree.get_children.return_value = ("row1", "row2", "row3")
        table._select_all_rows()
        table.tree.selection_set.assert_called_once_with(("row1", "row2", "row3"))

    def test_live_app_constructs_the_advanced_search_component_with_its_search_variable(self):
        # Proposal 0004's wiring guard: all five constructor inputs are required, so a
        # forgotten one fails loudly at startup; this catches passing the wrong object.
        # The geometry pair (issue #98) is optional, so it is pinned here the same
        # way the course builder's is: a forgotten one would silently disable it.
        if app.tk is None:
            self.skipTest("Tkinter is not installed in this environment")
        with tempfile.TemporaryDirectory() as tmp:
            settings_path = Path(tmp) / "settings.json"
            with patch.object(app.LibraryApp, "_settings_file_path", return_value=settings_path), \
                    patch.object(app.LibraryApp, "_valid_advanced_search_geometry",
                                 return_value="700x640+5+5") as mock_valid:
                try:
                    root = app.tk.Tk()
                except app.tk.TclError:
                    self.skipTest("Tk cannot open a display in this environment")
                try:
                    root.withdraw()
                    application = app.LibraryApp(root)
                    self.assertIsNotNone(application.advanced_search)
                    self.assertIs(application.advanced_search._search_var, application.search_var)
                    mock_valid.assert_called_once_with(None)
                    self.assertEqual(
                        application.advanced_search._placement.saved_geometry,
                        "700x640+5+5")
                    self.assertEqual(application.advanced_search._placement._report_geometry,
                                     application._advanced_search_geometry_changed)
                finally:
                    root.destroy()


class AboutDialogTests(unittest.TestCase):
    def setUp(self):
        patcher = no_work_area()
        self.addCleanup(patcher.stop)

    @staticmethod
    def open_about_with_mocks(about_window=None):
        instance = object.__new__(app.LibraryApp)
        instance.root = main_window_fake()
        instance.about_window = about_window
        instance._button = Mock(return_value=Mock())
        mock_window = Mock()
        mock_window.winfo_reqwidth.return_value = 400
        mock_window.winfo_reqheight.return_value = 200
        bindings = {}
        mock_window.bind.side_effect = lambda seq, func: bindings.__setitem__(seq, func)
        mock_tk = Mock()
        mock_tk.Toplevel.return_value = mock_window
        with patch.object(app, "tk", mock_tk):
            instance.open_about()
        return instance, mock_tk, mock_window, bindings

    def test_about_shows_the_name_and_the_version_from_one_place(self):
        _instance, mock_tk, _window, _bindings = self.open_about_with_mocks()
        shown = [call.kwargs.get("text") for call in mock_tk.Label.call_args_list]
        self.assertIn("ITGmania Librarian", shown)
        self.assertIn(f"Version {app.__version__}", shown)

    def test_about_closes_on_escape_and_return_and_stops_the_key_event(self):
        _instance, _tk, window, bindings = self.open_about_with_mocks()
        for key in ("<Escape>", "<Return>"):
            window.destroy.reset_mock()
            self.assertEqual(bindings[key](), "break")
            window.destroy.assert_called_once()

    def test_about_takes_keyboard_focus_so_escape_reaches_it(self):
        _instance, _tk, window, _bindings = self.open_about_with_mocks()
        window.focus_force.assert_called_once()

    def test_about_is_built_withdrawn_then_centered_and_shown_before_it_takes_focus(self):
        # Proposal 0016: sized by its content, so withdrawn while built,
        # then the requested size is made real, the window is centered over
        # the main window and shown, and only then asked for the keyboard.
        _instance, _tk, window, _bindings = self.open_about_with_mocks()
        names = [call[0] for call in window.method_calls]
        self.assertEqual(names[0], "withdraw")
        self.assertLess(names.index("update_idletasks"), names.index("geometry"))
        self.assertLess(names.index("geometry"), names.index("deiconify"))
        self.assertLess(names.index("deiconify"), names.index("focus_force"))

    def test_about_opens_centered_over_the_main_window(self):
        with patch.object(app, "WindowPlacement") as placement_class:
            placement_class.return_value.geometry_for_content.return_value = "400x200+450+375"
            instance, _tk, window, _bindings = self.open_about_with_mocks()
        placement_class.assert_called_once_with(instance.root, instance._dpi_scale)
        window.geometry.assert_called_once_with("400x200+450+375")

    def test_about_opened_twice_raises_the_open_window_instead_of_a_second_one(self):
        existing = Mock()
        existing.winfo_exists.return_value = True
        _instance, mock_tk, _window, _bindings = self.open_about_with_mocks(about_window=existing)
        existing.lift.assert_called_once()
        existing.focus_force.assert_called_once()  # raised from behind the main window: it gets the keys too
        mock_tk.Toplevel.assert_not_called()


class VersionStringTests(unittest.TestCase):
    def test_version_matches_the_newest_changelog_heading(self):
        changelog = (Path(__file__).resolve().parent.parent / "CHANGELOG.md").read_text(encoding="utf-8")
        match = re.search(r"^## (\d+\.\d+\.\d+)\b", changelog, re.MULTILINE)
        self.assertIsNotNone(match, "CHANGELOG.md has no '## x.y.z' heading")
        self.assertEqual(app.__version__, match.group(1))


class PerformanceAndExportTests(unittest.TestCase):
    def test_save_settings_skips_disk_write_when_unchanged(self):
        with tempfile.TemporaryDirectory() as directory:
            settings_path = Path(directory) / "settings.json"
            instance = object.__new__(app.LibraryApp)
            instance.settings_path = settings_path
            instance.cache_var = Mock(get=Mock(return_value="/cache"))
            instance.stats_var = Mock(get=Mock(return_value="/stats.xml"))
            instance.install_songs_var = Mock(get=Mock(return_value=""))
            instance.column_visibility = {col: Mock(get=Mock(return_value=True)) for col in app.HEADERS}
            instance._table = _mock_table()
            instance.show_distribution_panel = Mock(get=Mock(return_value=False))
            instance.distribution_metric = Mock(get=Mock(return_value="Meter"))
            instance._filter = Mock(
                pack_picks=Mock(return_value=frozenset()),
                type_picks=Mock(return_value=frozenset()),
                difficulty_picks=Mock(return_value=frozenset()),
            playlist_picks=Mock(return_value=frozenset()))
            instance.course_geometry = None
            instance.advanced_search_geometry = None
            instance.song_page_geometry = None
            instance._settings_store = stores.SettingsStore(settings_path)
            instance._settings_store.load()

            # First save writes to disk
            instance._save_settings()
            self.assertTrue(settings_path.is_file())
            first_mtime = settings_path.stat().st_mtime_ns

            # Second save with no changes (e.g. routine table row click) skips write
            with patch("itgmania_library.library_stores.json") as mock_json:
                # The mock stands in for the whole json module, so give
                # dumps its real behaviour: the test proves it is never
                # called, not that calling it breaks.
                mock_json.dumps.side_effect = json.dumps
                instance._save_settings()
                mock_json.dumps.assert_not_called()
            self.assertEqual(settings_path.stat().st_mtime_ns, first_mtime)

            # Changing a column width causes it to save
            instance._table.layout_state.return_value["column_widths"] = {
                col: 150 for col in app.HEADERS}
            instance._save_settings()
            data = json.loads(settings_path.read_text(encoding="utf-8"))
            self.assertEqual(data["column_widths"]["Pack"], 150)

    def test_failed_settings_save_leaves_no_temp_file(self):
        # Proposal 0008 §6 step 1: a failed settings dump leaves no
        # settings.tmp behind. The failure is forced inside os.replace —
        # the dump and the replace are the two failure points, and the
        # replace is the one that survives the move to the store, whose
        # save serializes with json.dumps instead of json.dump.
        with tempfile.TemporaryDirectory() as directory:
            settings_path = Path(directory) / "settings.json"
            instance = object.__new__(app.LibraryApp)
            instance.settings_path = settings_path
            instance.cache_var = Mock(get=Mock(return_value="/cache"))
            instance.stats_var = Mock(get=Mock(return_value="/stats.xml"))
            instance.install_songs_var = Mock(get=Mock(return_value=""))
            instance.column_visibility = {col: Mock(get=Mock(return_value=True)) for col in app.HEADERS}
            instance._table = _mock_table()
            instance.show_distribution_panel = Mock(get=Mock(return_value=False))
            instance.distribution_metric = Mock(get=Mock(return_value="Meter"))
            instance._filter = Mock(
                pack_picks=Mock(return_value=frozenset()),
                type_picks=Mock(return_value=frozenset()),
                difficulty_picks=Mock(return_value=frozenset()),
            playlist_picks=Mock(return_value=frozenset()))
            instance.course_geometry = None
            instance.advanced_search_geometry = None
            instance.song_page_geometry = None
            instance._settings_store = stores.SettingsStore(settings_path)
            instance._settings_store.load()
            instance.status = Mock()

            # Patch the store's os reference, not os.replace itself
            # (that patches the shared module and leaks to every
            # module in the process). wraps keeps the rest of os real,
            # including getpid, which names the temp file.
            with patch("itgmania_library.library_stores.os", wraps=os) as mock_os:
                mock_os.replace.side_effect = OSError("locked")
                instance._save_settings()

            self.assertEqual([p for p in Path(directory).iterdir()
                              if p.name.endswith(".tmp")], [])
            self.assertIn("Could not save settings", instance.status.set.call_args.args[0])

    def test_save_settings_persists_in_place_column_reorder_after_earlier_save(self):
        with tempfile.TemporaryDirectory() as directory:
            settings_path = Path(directory) / "settings.json"
            instance = object.__new__(app.LibraryApp)
            instance.settings_path = settings_path
            instance.cache_var = Mock(get=Mock(return_value="/cache"))
            instance.stats_var = Mock(get=Mock(return_value="/stats.xml"))
            instance.install_songs_var = Mock(get=Mock(return_value=""))
            instance.column_visibility = {col: Mock(get=Mock(return_value=True)) for col in app.HEADERS}
            instance._table = _mock_table()
            instance.show_distribution_panel = Mock(get=Mock(return_value=False))
            instance.distribution_metric = Mock(get=Mock(return_value="Meter"))
            instance._filter = Mock(
                pack_picks=Mock(return_value=frozenset()),
                type_picks=Mock(return_value=frozenset()),
                difficulty_picks=Mock(return_value=frozenset()),
            playlist_picks=Mock(return_value=frozenset()))
            instance.course_geometry = None
            instance.advanced_search_geometry = None
            instance.song_page_geometry = None
            instance._settings_store = stores.SettingsStore(settings_path)
            instance._settings_store.load()

            # An earlier save in the session (any routine click) populates the dedup snapshot.
            instance._save_settings()
            self.assertTrue(settings_path.is_file())
            self.assertNotEqual(json.loads(settings_path.read_text(encoding="utf-8"))["column_order"][0], "Meter")

            # The column drag handler mutates column_order in place (remove/insert) and then saves;
            # the new order must reach disk even though nothing was reassigned.
            order = instance._table.layout_state.return_value["column_order"]
            order.remove("Meter")
            order.insert(0, "Meter")
            instance._save_settings()

            data = json.loads(settings_path.read_text(encoding="utf-8"))
            self.assertEqual(data["column_order"], order)
            self.assertEqual(data["column_order"][0], "Meter")

    def test_export_csv_handles_unwritable_file_error(self):
        instance = object.__new__(app.LibraryApp)
        instance._loader = Mock(rows=[{"Title": "Test Song", "Artist": "Artist"}])
        instance.status = Mock()

        mock_filedialog = Mock(asksaveasfilename=Mock(return_value="/unwritable/path/library.csv"))
        mock_messagebox = Mock()

        with patch.object(app, "filedialog", mock_filedialog), \
             patch.object(app, "messagebox", mock_messagebox), \
             patch("itgmania_library.library_librarian.open", create=True,
                   side_effect=PermissionError("Access denied")):
            instance.export_csv()

        mock_messagebox.showerror.assert_called_once()
        self.assertEqual(mock_messagebox.showerror.call_args[0][0], "Export failed")
        self.assertIn("Access denied", mock_messagebox.showerror.call_args[0][1])
        self.assertIn("Could not export CSV", instance.status.set.call_args[0][0])

    def test_export_csv_successful_write(self):
        with tempfile.TemporaryDirectory() as directory:
            out_file = Path(directory) / "export.csv"
            instance = object.__new__(app.LibraryApp)
            instance._loader = Mock(rows=[{"Title": "My Song", "Pack": "My Pack",
                                          "Subtitle": "(Sunset Mix)",
                                          "Favorite": "★"}])
            instance.status = Mock()

            mock_filedialog = Mock(asksaveasfilename=Mock(return_value=str(out_file)))
            mock_messagebox = Mock()

            with patch.object(app, "filedialog", mock_filedialog), \
                 patch.object(app, "messagebox", mock_messagebox):
                instance.export_csv()

            mock_messagebox.showerror.assert_not_called()
            self.assertTrue(out_file.is_file())
            content = out_file.read_text(encoding="utf-8-sig")
            self.assertIn("My Song", content)
            self.assertIn("My Pack", content)
            self.assertIn("Subtitle", content)
            self.assertIn("(Sunset Mix)", content)
            # Proposal 0030: the stored flag exports as itself — the
            # pin a derived column would fail.
            with out_file.open(newline="", encoding="utf-8-sig") as handle:
                exported = list(csv.DictReader(handle))
            self.assertEqual(exported[0]["Favorite"], "★")
            self.assertIn("Exported 1 charts", instance.status.set.call_args[0][0])

    def test_export_csv_writes_row_missing_subtitle_key(self):
        # Issue #202: a row without a Subtitle key exports with an empty
        # subtitle cell instead of failing.
        with tempfile.TemporaryDirectory() as directory:
            out_file = Path(directory) / "export.csv"
            instance = object.__new__(app.LibraryApp)
            instance._loader = Mock(rows=[{"Title": "My Song", "Pack": "My Pack"}])
            instance.status = Mock()

            mock_filedialog = Mock(asksaveasfilename=Mock(return_value=str(out_file)))
            mock_messagebox = Mock()

            with patch.object(app, "filedialog", mock_filedialog), \
                 patch.object(app, "messagebox", mock_messagebox):
                instance.export_csv()

            mock_messagebox.showerror.assert_not_called()
            self.assertTrue(out_file.is_file())
            content = out_file.read_text(encoding="utf-8-sig")
            self.assertIn("My Song", content)
            self.assertIn("Exported 1 charts", instance.status.set.call_args[0][0])
            with out_file.open(newline="", encoding="utf-8-sig") as handle:
                exported = list(csv.DictReader(handle))
            self.assertEqual(len(exported), 1)
            self.assertEqual(exported[0]["Subtitle"], "")




class LibraryAppExitTests(unittest.TestCase):
    """Issue #87: File → Exit and the main window's X share one exit path that
    asks the course builder before destroying the root."""

    @staticmethod
    def make_app(builder_answer=None):
        instance = object.__new__(app.LibraryApp)
        instance.root = Mock()
        instance.advanced_search = None
        instance.song_page = None
        if builder_answer is None:
            instance.course_builder = None
        else:
            instance.course_builder = Mock()
            instance.course_builder.confirm_discard_for_app_exit.return_value = builder_answer
        return instance

    def test_exit_destroys_the_root_when_there_is_no_course_builder(self):
        instance = self.make_app()
        instance._close_app()
        instance.root.destroy.assert_called_once_with()

    def test_exit_destroys_the_root_when_the_builder_agrees(self):
        instance = self.make_app(builder_answer=True)
        instance._close_app()
        instance.course_builder.confirm_discard_for_app_exit.assert_called_once_with()
        instance.root.destroy.assert_called_once_with()

    def test_exit_is_cancelled_when_the_builder_says_no(self):
        instance = self.make_app(builder_answer=False)
        instance._close_app()
        instance.root.destroy.assert_not_called()

    def test_approved_exit_calls_cancel_scan_on_the_loader(self):
        # Claude finding 2 (Revision 4): _close_app must stop a scan
        # still parsing (Revision 1, Claude option A). Deleting the
        # call leaves the suite green, so this pins the wiring: an
        # approved exit calls cancel_scan exactly once, before the
        # root is destroyed.
        instance = self.make_app(builder_answer=True)
        instance._loader = Mock()
        manager = Mock()
        manager.attach_mock(instance._loader, "loader")
        manager.attach_mock(instance.root, "root")
        instance._close_app()
        names = [call[0] for call in manager.mock_calls]
        self.assertEqual(names.count("loader.cancel_scan"), 1)
        self.assertLess(names.index("loader.cancel_scan"),
                        names.index("root.destroy"))
        instance.root.destroy.assert_called_once_with()

    def test_cancelled_exit_calls_neither_cancel_scan_nor_destroy(self):
        # A declined course-discard prompt leaves the app exactly as
        # it was: no cancel_scan, no destroy.
        instance = self.make_app(builder_answer=False)
        instance._loader = Mock()
        instance._close_app()
        instance._loader.cancel_scan.assert_not_called()
        instance.root.destroy.assert_not_called()

    def test_exit_saves_the_advanced_search_geometry(self):
        instance = self.make_app()
        instance.advanced_search = Mock()
        instance._close_app()
        instance.advanced_search.save_window_geometry.assert_called_once_with()
        instance.root.destroy.assert_called_once_with()

    def test_exit_saves_the_song_page_geometry_before_destroying_the_root(self):
        instance = self.make_app()
        instance.song_page = Mock()
        manager = Mock()
        manager.attach_mock(instance.song_page, "page")
        manager.attach_mock(instance.root, "root")
        instance._close_app()
        names = [call[0] for call in manager.mock_calls]
        self.assertLess(names.index("page.save_window_geometry"), names.index("root.destroy"))

    def test_a_cancelled_exit_does_not_touch_the_song_page(self):
        instance = self.make_app(builder_answer=False)
        instance.song_page = Mock()
        instance._close_app()
        instance.song_page.save_window_geometry.assert_not_called()

    def test_approved_exit_closes_data_paths_before_geometry_saves(self):
        # #417: the dialog edits the live path variables, so an
        # approved exit dismisses it as Cancel before any
        # geometry save can capture an unfinished required-path
        # edit into settings.
        instance = self.make_app(builder_answer=True)
        instance._data_paths_dialog = Mock()
        instance.advanced_search = Mock()
        instance.song_page = Mock()
        instance._save_main_window_geometry = Mock()
        manager = Mock()
        manager.attach_mock(instance.course_builder, "builder")
        manager.attach_mock(instance._data_paths_dialog, "dialog")
        manager.attach_mock(instance.advanced_search, "search")
        manager.attach_mock(instance.song_page, "page")
        manager.attach_mock(instance._save_main_window_geometry, "main")
        manager.attach_mock(instance.root, "root")
        instance._close_app()
        names = [call[0] for call in manager.mock_calls]
        self.assertEqual(names.count("dialog.close"), 1)
        self.assertLess(names.index("builder.confirm_discard_for_app_exit"),
                        names.index("dialog.close"))
        for later in ("builder.save_window_geometry",
                      "search.save_window_geometry",
                      "page.save_window_geometry", "main", "root.destroy"):
            self.assertLess(names.index("dialog.close"),
                            names.index(later), later)

    def test_cancelled_exit_does_not_touch_the_data_paths_dialog(self):
        # An aborted exit leaves the dialog exactly as it was.
        instance = self.make_app(builder_answer=False)
        instance._data_paths_dialog = Mock()
        instance._close_app()
        instance._data_paths_dialog.close.assert_not_called()
        instance.root.destroy.assert_not_called()


class SongPageGeometrySettingsTests(unittest.TestCase):
    """The song page's remembered place in settings (Proposal 0016, D5)."""

    def test_full_form_is_accepted_and_canonicalized(self):
        valid = app.LibraryApp._valid_song_page_geometry
        self.assertEqual(valid("900x620+30+40"), "900x620+30+40")
        self.assertEqual(valid("900x620-8+40"), "900x620+-8+40")
        self.assertEqual(valid("900x620+-8+40"), "900x620+-8+40")

    def test_the_song_pages_own_minimum_size_applies(self):
        valid = app.LibraryApp._valid_song_page_geometry
        self.assertEqual(valid("560x420+0+0"), "560x420+0+0")
        self.assertIsNone(valid("559x420+0+0"))
        self.assertIsNone(valid("560x419+0+0"))
        self.assertIsNone(valid("1x1+0+0"))
        # Below the course window's floor (720 wide), accepted here.
        self.assertEqual(valid("600x500+10+10"), "600x500+10+10")

    def test_position_only_form_is_accepted_and_canonicalized(self):
        valid = app.LibraryApp._valid_song_page_geometry
        self.assertEqual(valid("+100+50"), "+100+50")
        self.assertEqual(valid("+-8+40"), "+-8+40")
        self.assertEqual(valid("-8+40"), "+-8+40")

    def test_anything_else_is_dropped(self):
        valid = app.LibraryApp._valid_song_page_geometry
        for value in ("1000x620", "+100", "+100+50+7", "", "garbage", None, 7, ["+1+1"],
                      "+" + "9" * 5000 + "+1", "900x620+30+40 "):
            with self.subTest(value=value):
                self.assertIsNone(valid(value))

    def test_save_settings_includes_the_key_only_when_a_place_is_set(self):
        helper = functools.partial(AdvancedSearchGeometryAppTests.make_saving_app, None)
        for geometry in ("900x620+10+10", "+10+10"):
            with tempfile.TemporaryDirectory() as directory:
                instance = helper(directory, None, song_page_geometry=geometry)
                instance._save_settings()
                data = json.loads((Path(directory) / "settings.json").read_text(encoding="utf-8"))
                self.assertEqual(data["song_page_geometry"], geometry)
        with tempfile.TemporaryDirectory() as directory:
            instance = helper(directory, None)
            instance._save_settings()
            data = json.loads((Path(directory) / "settings.json").read_text(encoding="utf-8"))
            self.assertNotIn("song_page_geometry", data)

    def test_a_stored_place_survives_a_save_triggered_by_something_else(self):
        # The value is seeded at startup, so a routine save in a session that never
        # opens the page carries it through.
        with tempfile.TemporaryDirectory() as directory:
            instance = AdvancedSearchGeometryAppTests.make_saving_app(
                None, directory, None, song_page_geometry="+10+10")
            instance._filter.pack_picks.return_value = frozenset(
                {"Some pack"})  # an unrelated change
            instance._save_settings()
            data = json.loads((Path(directory) / "settings.json").read_text(encoding="utf-8"))
            self.assertEqual(data["filter_pack"], ["Some pack"])
            self.assertEqual(data["song_page_geometry"], "+10+10")

    def test_the_callback_stores_the_value_and_saves(self):
        instance = object.__new__(app.LibraryApp)
        instance.song_page_geometry = None
        instance._save_settings = Mock()
        instance._song_page_geometry_changed("+5+5")
        self.assertEqual(instance.song_page_geometry, "+5+5")
        instance._save_settings.assert_called_once_with()


class MainWindowGeometryValidatorTests(unittest.TestCase):
    """The main window's remembered place in settings (Proposal 0023, D1)."""

    def test_full_geometry_at_and_above_the_minimum_is_accepted(self):
        valid = app.LibraryApp._valid_main_window_geometry
        self.assertEqual(valid("1500x850+10+10"), "1500x850+10+10")
        self.assertEqual(valid("900x550+0+0"), "900x550+0+0")
        self.assertEqual(valid("1500x850-8+100"), "1500x850+-8+100")

    def test_a_smaller_geometry_a_position_only_value_and_garbage_are_dropped(self):
        valid = app.LibraryApp._valid_main_window_geometry
        for value in (None, 42, "garbage", "1500x850", "899x550+0+0",
                      "900x549+0+0", "1x1+0+0", "+100+50"):
            with self.subTest(value=value):
                self.assertIsNone(valid(value))

    def test_the_floor_is_the_main_windows_own_minimum(self):
        # Big enough for the song page (560x420) but below the main
        # window's floor (900 wide).
        self.assertIsNone(app.LibraryApp._valid_main_window_geometry("600x500+10+10"))
        self.assertEqual(app.LibraryApp._valid_song_page_geometry("600x500+10+10"),
                         "600x500+10+10")


class MainWindowPlacementTests(unittest.TestCase):
    """The placement step (Proposal 0023, D2/D3): where the main window opens."""

    DESKTOP = (0, 0, 1920, 1080)

    @staticmethod
    def make_root(vroot=(0, 0, 1920, 1080)):
        root = Mock()
        root.winfo_vrootx.return_value = vroot[0]
        root.winfo_vrooty.return_value = vroot[1]
        root.winfo_vrootwidth.return_value = vroot[2]
        root.winfo_vrootheight.return_value = vroot[3]
        root.state.return_value = "normal"
        root.winfo_exists.return_value = True
        return root

    @staticmethod
    def make_app(root, saved_settings=None, dpi_scale=1.0):
        instance = object.__new__(app.LibraryApp)
        instance.root = root
        instance._dpi_scale = dpi_scale
        instance.saved_settings = saved_settings or {}
        return instance

    def place(self, root, saved_settings=None, dpi_scale=1.0, work_area=None):
        instance = self.make_app(root, saved_settings, dpi_scale)
        # The real lookup asks Windows, so on a Windows machine the
        # answer depends on the display and the taskbar — the CI
        # runner's small work area capped the geometry and failed
        # these tests. With None the placement falls back to the
        # virtual desktop and the expected numbers are the same
        # everywhere (the no_work_area pattern).
        if work_area is None:
            work_area = lambda hwnd=None, point=None: None
        patcher = patch.object(app, "work_area_of", side_effect=work_area)
        patcher.start()
        self.addCleanup(patcher.stop)
        instance._place_main_window()
        return instance

    def test_no_saved_value_centers_the_default_in_the_work_area(self):
        # The work-area lookup is mocked to return None (see place),
        # so the opening rule falls back to the virtual desktop.
        root = self.make_root()
        self.place(root)
        # Centered in the 1920x1080 desktop: x = (1920 - 1516) // 2,
        # y = (1080 - 889) // 2.
        root.geometry.assert_called_once_with("1500x850+202+95")
        root.state.assert_not_called()
        # The whole frame (16 by 39) is inside the desktop.
        width, height, x, y = geometry.parse_window_geometry(
            root.geometry.call_args.args[0])
        self.assertGreaterEqual(x, 0)
        self.assertGreaterEqual(y, 0)
        self.assertLessEqual(x + width + 16, 1920)
        self.assertLessEqual(y + height + 39, 1080)

    def test_a_saved_value_is_restored_at_its_saved_size(self):
        root = self.make_root()
        instance = self.place(root, {"main_window_geometry": "1200x800+100+50"})
        root.geometry.assert_called_once_with("1200x800+100+50")
        root.state.assert_not_called()
        self.assertEqual(instance.main_window_geometry, "1200x800+100+50")
        self.assertFalse(instance.main_window_maximized)
        self.assertEqual(instance._main_window_opening_geometry, "1200x800+100+50")
        self.assertEqual(instance._main_window_last_geometry, "1200x800+100+50")
        self.assertFalse(instance._main_window_last_maximized)

    def test_a_saved_maximized_flag_restores_maximized_after_the_geometry(self):
        # Wiring (Proposal 0023, §6 case 10): geometry(...) is called
        # before state("zoomed"), so the restored normal geometry is the
        # one behind the maximized window.
        root = self.make_root()
        instance = self.place(root, {"main_window_geometry": "1200x800+100+50",
                                     "main_window_maximized": True})
        names = [call[0] for call in root.mock_calls]
        self.assertLess(names.index("geometry"), names.index("state"))
        root.geometry.assert_called_once_with("1200x800+100+50")
        root.state.assert_called_once_with("zoomed")
        self.assertTrue(instance.main_window_maximized)
        self.assertTrue(instance._main_window_last_maximized)

    def test_a_saved_place_on_a_second_monitor_restores_there(self):
        desktop = (0, 0, 3840, 1080)
        primary = (0, 0, 1920, 1032)
        second = (1920, 0, 3840, 1032)

        def fake_work_area(hwnd=None, point=None):
            return primary if point is None else second

        root = self.make_root(vroot=desktop)
        self.place(root, {"main_window_geometry": "1200x800+2000+100"},
                   work_area=fake_work_area)
        root.geometry.assert_called_once_with("1200x800+2000+100")

    def test_a_saved_place_off_every_monitor_centers_on_the_primary(self):
        desktop = (0, 0, 3840, 1080)
        primary = (0, 0, 1920, 1032)
        second = (1920, 0, 3840, 1032)

        def fake_work_area(hwnd=None, point=None):
            return primary if point is None else second

        root = self.make_root(vroot=desktop)
        self.place(root, {"main_window_geometry": "1200x800+5000+100"},
                   work_area=fake_work_area)
        # Centered in the primary work area: x = (1920 - 1216) // 2,
        # y = (1032 - 839) // 2.
        root.geometry.assert_called_once_with("1200x800+352+96")

    def test_a_saved_place_is_scaled_from_canonical_units_before_the_lookup(self):
        # At 150% the saved top-left (100, 50) is the physical point
        # (150, 75); the lookup must see the physical point, not the
        # canonical one.
        seen = []

        def fake_work_area(hwnd=None, point=None):
            seen.append(point)
            return None

        root = self.make_root()
        self.place(root, {"main_window_geometry": "1200x800+100+50"},
                   dpi_scale=1.5, work_area=fake_work_area)
        self.assertEqual(seen, [None, (150, 75)])

    @unittest.skipIf(app.tk is None, "Tkinter is not installed")
    def test_a_tcl_error_on_maximize_does_not_crash_startup(self):
        # Proposal 0023, item 5: a saved maximized flag copied to a
        # machine that maximizes through an attribute, not a state,
        # must not crash startup. The geometry is still set and the
        # attributes are still seeded.
        root = self.make_root()
        root.state.side_effect = app.tk.TclError("bad state")
        instance = self.place(root, {"main_window_geometry": "1200x800+100+50",
                                     "main_window_maximized": True})
        root.geometry.assert_called_once_with("1200x800+100+50")
        self.assertTrue(instance.main_window_maximized)
        self.assertTrue(instance._main_window_last_maximized)
        self.assertEqual(instance._main_window_opening_geometry, "1200x800+100+50")

    def test_init_places_the_window_after_the_stores_and_before_the_variables(self):
        # The placement step reads saved_settings, so it cannot run in
        # _init_window; it runs before any widget is built (Proposal
        # 0023, B1). The order is the contract.
        events = []
        instance = object.__new__(app.LibraryApp)
        instance.root = Mock()
        for name in ("_init_window", "_init_stores", "_place_main_window",
                     "_init_variables", "_declare_late_state", "_init_dialog",
                     "_style", "_build", "_init_loader"):
            setattr(instance, name,
                    Mock(side_effect=lambda n=name: events.append(n)))
        app.LibraryApp.__init__(instance, instance.root)
        self.assertEqual(events, ["_init_window", "_init_stores", "_place_main_window",
                                  "_init_variables", "_declare_late_state", "_init_dialog",
                                  "_style", "_build", "_init_loader"])


class MainWindowConfigureTests(unittest.TestCase):
    """The <Configure> tracking (Proposal 0023, D4): two attributes, one binding."""

    @staticmethod
    def make_app(root, dpi_scale=1.0):
        instance = object.__new__(app.LibraryApp)
        instance.root = root
        instance._dpi_scale = dpi_scale
        instance._main_window_last_geometry = "1500x850+202+95"
        instance._main_window_last_maximized = False
        # Configure tracking starts only once the first Map has settled
        # the baseline, so the fixture is the post-Map state.
        instance._main_window_baseline_settled = True
        return instance

    def test_a_normal_configure_updates_the_geometry_and_clears_maximized(self):
        root = Mock()
        root.state.return_value = "normal"
        root.geometry.return_value = "1600x900+100+50"
        instance = self.make_app(root)
        event = Mock()
        event.widget = root
        instance._on_main_window_configure(event)
        self.assertEqual(instance._main_window_last_geometry, "1600x900+100+50")
        self.assertFalse(instance._main_window_last_maximized)

    def test_a_zoomed_configure_sets_maximized_and_leaves_the_geometry(self):
        root = Mock()
        root.state.return_value = "zoomed"
        instance = self.make_app(root)
        event = Mock()
        event.widget = root
        instance._on_main_window_configure(event)
        self.assertTrue(instance._main_window_last_maximized)
        self.assertEqual(instance._main_window_last_geometry, "1500x850+202+95")

    def test_a_minimized_configure_records_nothing(self):
        root = Mock()
        root.state.return_value = "iconic"
        instance = self.make_app(root)
        event = Mock()
        event.widget = root
        instance._on_main_window_configure(event)
        self.assertFalse(instance._main_window_last_maximized)
        self.assertEqual(instance._main_window_last_geometry, "1500x850+202+95")

    def test_a_descendant_configure_is_ignored(self):
        # A binding on the root also receives every descendant's
        # Configure events; only the root's own events count. The
        # handler must not even ask the root its state for one.
        root = Mock()
        instance = self.make_app(root)
        event = Mock()
        event.widget = Mock()  # a child widget, not the root
        instance._on_main_window_configure(event)
        root.state.assert_not_called()
        self.assertEqual(instance._main_window_last_geometry, "1500x850+202+95")

    def test_the_geometry_is_stored_in_canonical_units(self):
        root = Mock()
        root.state.return_value = "normal"
        root.geometry.return_value = "2400x1350+150+75"
        instance = self.make_app(root, dpi_scale=1.5)
        event = Mock()
        event.widget = root
        instance._on_main_window_configure(event)
        self.assertEqual(instance._main_window_last_geometry, "1600x900+100+50")

    def test_a_configure_before_the_first_map_leaves_a_seeded_maximized_flag_alone(self):
        # The placement Configure fires while the window is still
        # unmapped and can report "normal" (on Windows); for a saved
        # maximized launch that would clear the seeded flag before the
        # window is ever shown, and an untouched close would write it
        # false. Tracking starts only once the first Map has settled
        # the baseline.
        root = Mock()
        root.state.return_value = "normal"
        root.geometry.return_value = "1500x850+202+95"
        instance = self.make_app(root)
        instance._main_window_last_maximized = True
        instance._main_window_baseline_settled = False
        event = Mock()
        event.widget = root
        instance._on_main_window_configure(event)
        self.assertTrue(instance._main_window_last_maximized)
        self.assertEqual(instance._main_window_last_geometry, "1500x850+202+95")


class MainWindowBaselineTests(unittest.TestCase):
    """The opening-baseline refinement (Proposal 0023, D4).

    The baseline settles on the first <Map>, when the window becomes
    visible with the state normal and the geometry settled — not at
    first idle as the proposal sketched, because geometry() still
    reads 1x1 then and an idle callback that reschedules until the
    size settles spins the idle queue without end (observed under
    Xvfb), and not on <Configure>, because the placement Configure
    fires while the window is still unmapped and no Configure follows
    the mapping.
    """

    @staticmethod
    def make_app(root, dpi_scale=1.0):
        instance = object.__new__(app.LibraryApp)
        instance.root = root
        instance._dpi_scale = dpi_scale
        instance._main_window_opening_geometry = "1500x850+202+95"
        instance._main_window_last_geometry = "1500x850+202+95"
        instance._main_window_last_maximized = False
        instance._main_window_baseline_settled = False
        return instance

    @staticmethod
    def map_window(instance, root):
        event = Mock()
        event.widget = root
        instance._on_main_window_map(event)

    @staticmethod
    def configure(instance, root):
        event = Mock()
        event.widget = root
        instance._on_main_window_configure(event)

    def test_the_first_map_refines_the_baseline_to_the_placed_geometry(self):
        # The geometry the window manager actually gives can differ
        # from the geometry requested; the baseline — and the tracked
        # last-normal-geometry, which at the opening is the same
        # geometry — become the placed geometry.
        root = Mock()
        root.state.return_value = "normal"
        root.geometry.return_value = "1561x885+171+77"
        instance = self.make_app(root)
        self.map_window(instance, root)
        self.assertEqual(instance._main_window_opening_geometry, "1561x885+171+77")
        self.assertEqual(instance._main_window_last_geometry, "1561x885+171+77")
        self.assertTrue(instance._main_window_baseline_settled)

    def test_a_later_map_never_redefines_the_baseline(self):
        # A Map also fires after a minimize and restore; the baseline
        # is the opening place, not a place the owner moved to since.
        root = Mock()
        root.state.return_value = "normal"
        root.geometry.return_value = "1561x885+171+77"
        instance = self.make_app(root)
        self.map_window(instance, root)
        root.geometry.return_value = "900x600+50+50"
        self.map_window(instance, root)
        self.assertEqual(instance._main_window_opening_geometry, "1561x885+171+77")
        self.assertEqual(instance._main_window_last_geometry, "1561x885+171+77")

    def test_a_maximized_open_keeps_the_seeded_baseline(self):
        # The geometry() reading of a zoomed root is the stale
        # pre-maximize value, so a window that opens maximized keeps
        # the seeded values — and the baseline still settles, so a
        # later Map after an un-maximize does not redefine it. The
        # geometry is a valid, different place, so it is the
        # "only while normal" guard — not the geometry-parse guard —
        # that stops the refinement.
        root = Mock()
        root.state.return_value = "zoomed"
        root.geometry.return_value = "900x600+50+50"
        instance = self.make_app(root)
        self.map_window(instance, root)
        self.assertEqual(instance._main_window_opening_geometry, "1500x850+202+95")
        self.assertTrue(instance._main_window_baseline_settled)
        root.state.return_value = "normal"
        root.geometry.return_value = "1500x850+202+95"
        self.map_window(instance, root)
        self.assertEqual(instance._main_window_opening_geometry, "1500x850+202+95")

    def test_an_unsettled_map_keeps_the_seeded_baseline(self):
        # Before the content is laid out the size still reads 1x1;
        # that reading must not become the baseline, and the baseline
        # still settles, so a later Map does not redefine it.
        root = Mock()
        root.state.return_value = "normal"
        root.geometry.return_value = "1x1+171+77"
        instance = self.make_app(root)
        self.map_window(instance, root)
        self.assertEqual(instance._main_window_opening_geometry, "1500x850+202+95")
        self.assertTrue(instance._main_window_baseline_settled)
        root.geometry.return_value = "1561x885+171+77"
        self.map_window(instance, root)
        self.assertEqual(instance._main_window_opening_geometry, "1500x850+202+95")

    def test_a_configure_updates_the_tracked_value_not_the_baseline(self):
        # The first normal Configure can be the owner's first move;
        # refining the baseline to it would lose the move. Configure
        # tracking starts only once the first Map has settled the
        # baseline, so the Map comes first here; the Configure after
        # it updates the tracked place and leaves the baseline alone.
        root = Mock()
        root.state.return_value = "normal"
        root.geometry.return_value = "1561x885+171+77"
        instance = self.make_app(root)
        self.map_window(instance, root)
        root.geometry.return_value = "900x600+50+50"
        self.configure(instance, root)
        self.assertEqual(instance._main_window_opening_geometry, "1561x885+171+77")
        self.assertEqual(instance._main_window_last_geometry, "900x600+50+50")
        self.assertTrue(instance._main_window_baseline_settled)


class MainWindowExitSaveTests(unittest.TestCase):
    """The exit save (Proposal 0023, §6 cases 8–10) and the settings re-emit (case 9)."""

    OPENING = "1500x850+202+95"
    MOVED = "1500x850+400+300"

    @staticmethod
    def make_saving_app(directory, main_window_geometry=None,
                        main_window_maximized=False, saved_settings=None):
        instance = object.__new__(app.LibraryApp)
        instance.settings_path = Path(directory) / "settings.json"
        instance.cache_var = Mock(get=Mock(return_value="/cache"))
        instance.stats_var = Mock(get=Mock(return_value="/stats.xml"))
        instance.install_songs_var = Mock(get=Mock(return_value=""))
        instance.column_visibility = {col: Mock(get=Mock(return_value=True)) for col in app.HEADERS}
        instance._table = _mock_table()
        instance.show_distribution_panel = Mock(get=Mock(return_value=False))
        instance.distribution_metric = Mock(get=Mock(return_value="Meter"))
        instance._filter = Mock(
            pack_picks=Mock(return_value=frozenset()),
            type_picks=Mock(return_value=frozenset()),
            difficulty_picks=Mock(return_value=frozenset()),
            playlist_picks=Mock(return_value=frozenset()))
        instance.course_geometry = None
        instance.advanced_search_geometry = None
        instance.song_page_geometry = None
        instance.main_window_geometry = main_window_geometry
        instance.main_window_maximized = main_window_maximized
        instance.saved_settings = saved_settings or {}
        instance._main_window_last_geometry = None
        instance._main_window_opening_geometry = None
        instance._main_window_last_maximized = False
        instance._settings_store = stores.SettingsStore(instance.settings_path)
        instance._settings_store.load()
        return instance

    def read_settings(self, directory):
        return json.loads((Path(directory) / "settings.json").read_text(encoding="utf-8"))

    def test_the_keys_join_only_once_the_window_has_been_placed(self):
        with tempfile.TemporaryDirectory() as directory:
            instance = self.make_saving_app(directory)
            instance._save_settings()
            data = self.read_settings(directory)
            self.assertNotIn("main_window_geometry", data)
            self.assertNotIn("main_window_maximized", data)
        with tempfile.TemporaryDirectory() as directory:
            instance = self.make_saving_app(directory, main_window_geometry=self.MOVED)
            instance._save_settings()
            data = self.read_settings(directory)
            self.assertEqual(data["main_window_geometry"], self.MOVED)
            # A move places the window, so the flag joins too (false).
            self.assertIs(data["main_window_maximized"], False)
        with tempfile.TemporaryDirectory() as directory:
            instance = self.make_saving_app(directory, main_window_maximized=True)
            instance._save_settings()
            data = self.read_settings(directory)
            self.assertIs(data["main_window_maximized"], True)
            self.assertNotIn("main_window_geometry", data)

    def test_case_9_a_later_save_re_emits_both_keys_unchanged(self):
        with tempfile.TemporaryDirectory() as directory:
            instance = self.make_saving_app(directory, main_window_geometry=self.MOVED,
                                            main_window_maximized=True)
            instance._save_settings()
            instance._table.layout_state.return_value["column_widths"] = {
                col: 150 for col in app.HEADERS}  # an unrelated change forces a rewrite
            instance._save_settings()
            data = self.read_settings(directory)
            self.assertEqual(data["main_window_geometry"], self.MOVED)
            self.assertIs(data["main_window_maximized"], True)

    def test_un_maximizing_after_a_past_maximize_clears_the_flag(self):
        # The file holds the flag true and no geometry (a first-ever
        # maximize); the owner opens maximized, un-maximizes, and closes.
        # The exit save must write the flag false, not leave true in place.
        with tempfile.TemporaryDirectory() as directory:
            instance = self.make_saving_app(
                directory, main_window_maximized=True,
                saved_settings={"main_window_maximized": True})
            instance._main_window_last_geometry = self.OPENING
            instance._main_window_opening_geometry = self.OPENING
            instance._main_window_last_maximized = False
            instance._save_main_window_geometry()
            data = self.read_settings(directory)
            self.assertIs(data["main_window_maximized"], False)
            self.assertNotIn("main_window_geometry", data)

    def test_a_minimized_window_keeps_the_tracked_maximized_flag(self):
        # The exit save must use the tracked shown state, not a live
        # state() read: a maximized window that is minimized when the
        # app closes is still maximized, and the flag is written. The
        # root reports "iconic" here, so reading state() instead of
        # the tracked flag would write nothing — and no file at all.
        with tempfile.TemporaryDirectory() as directory:
            instance = self.make_saving_app(
                directory, main_window_maximized=False,
                saved_settings={})
            instance.root = Mock()
            instance.root.state.return_value = "iconic"
            instance._main_window_last_geometry = self.OPENING
            instance._main_window_opening_geometry = self.OPENING
            instance._main_window_last_maximized = True
            instance._save_main_window_geometry()
            settings_file = Path(directory) / "settings.json"
            self.assertTrue(settings_file.is_file(), "the exit save wrote the flag")
            data = json.loads(settings_file.read_text(encoding="utf-8"))
            self.assertIs(data["main_window_maximized"], True)
            self.assertNotIn("main_window_geometry", data)

    def test_case_8_a_cancelled_exit_writes_nothing(self):
        instance = object.__new__(app.LibraryApp)
        instance.root = Mock()
        instance.course_builder = Mock()
        instance.course_builder.confirm_discard_for_app_exit.return_value = False
        instance.advanced_search = None
        instance.song_page = None
        instance.main_window_geometry = self.OPENING
        instance._main_window_last_geometry = self.MOVED
        instance._main_window_opening_geometry = self.OPENING
        instance._main_window_last_maximized = False
        instance.main_window_maximized = False
        instance._save_settings = Mock()
        instance._close_app()
        instance._save_settings.assert_not_called()
        self.assertEqual(instance.main_window_geometry, self.OPENING)
        instance.root.destroy.assert_not_called()

    def test_case_10_the_exit_save_runs_before_the_root_is_destroyed(self):
        # Wiring (Proposal 0023, §6 case 10): the save runs before
        # root.destroy, in the LibraryAppExitTests attach_mock pattern.
        instance = object.__new__(app.LibraryApp)
        instance.root = Mock()
        instance.course_builder = None
        instance.advanced_search = None
        instance.song_page = None
        instance._main_window_last_geometry = self.MOVED
        instance._main_window_opening_geometry = self.OPENING
        instance._main_window_last_maximized = False
        instance.main_window_maximized = False
        instance._save_settings = Mock()
        manager = Mock()
        manager.attach_mock(instance._save_settings, "save")
        manager.attach_mock(instance.root, "root")
        instance._close_app()
        names = [call[0] for call in manager.mock_calls]
        self.assertIn("save", names)
        self.assertLess(names.index("save"), names.index("root.destroy"))
        self.assertEqual(instance.main_window_geometry, self.MOVED)

    def test_an_approved_exit_with_no_change_writes_nothing(self):
        instance = object.__new__(app.LibraryApp)
        instance.root = Mock()
        instance.course_builder = None
        instance.advanced_search = None
        instance.song_page = None
        instance._main_window_last_geometry = self.OPENING
        instance._main_window_opening_geometry = self.OPENING
        instance._main_window_last_maximized = False
        instance.main_window_maximized = False
        instance._save_settings = Mock()
        instance._close_app()
        instance._save_settings.assert_not_called()
        instance.root.destroy.assert_called_once_with()


class LiveMainWindowGeometryTests(unittest.TestCase):
    """The main window's remembered place in a real window (Proposal 0023, §6)."""

    def make_settings(self):
        settings_dir = tempfile.TemporaryDirectory()
        self.addCleanup(settings_dir.cleanup)
        settings_path = Path(settings_dir.name) / "settings.json"
        patcher = patch.object(
            app.LibraryApp, "_settings_file_path", staticmethod(lambda: settings_path))
        patcher.start()
        self.addCleanup(patcher.stop)
        return settings_path

    @staticmethod
    def make_root():
        if app.tk is None:
            raise unittest.SkipTest("Tkinter is not installed")
        try:
            root = app.tk.Tk()
        except app.tk.TclError:
            raise unittest.SkipTest("No display available for Tk")
        return root

    def test_first_open_is_centered_with_its_whole_frame_inside_the_desktop(self):
        self.make_settings()
        root = self.make_root()
        try:
            application = app.LibraryApp(root)
            # Let the geometry manager settle the requested size before
            # reading it back: an unmapped window still reports 1x1
            # (the LiveDpiScaleTests note).
            root.update_idletasks()
            factor = application._dpi_scale
            width, height, x, y = geometry.parse_window_geometry(root.geometry())
            left = root.winfo_vrootx()
            top = root.winfo_vrooty()
            right = left + root.winfo_vrootwidth()
            bottom = top + root.winfo_vrootheight()
            frame_width, frame_height = (
                geometry.scale_pixels(value, factor) for value in geometry.WINDOW_FRAME)
            self.assertGreaterEqual(
                width, geometry.scale_pixels(theme.WINDOW_MIN_SIZE[0], factor))
            self.assertGreaterEqual(
                height, geometry.scale_pixels(theme.WINDOW_MIN_SIZE[1], factor))
            self.assertGreaterEqual(x, left)
            self.assertGreaterEqual(y, top)
            self.assertLessEqual(x + width + frame_width, right)
            self.assertLessEqual(y + height + frame_height, bottom)
        finally:
            with contextlib.suppress(Exception):
                root.destroy()

    def test_a_move_survives_a_restart(self):
        self.make_settings()
        root = self.make_root()
        try:
            application = app.LibraryApp(root)
            factor = application._dpi_scale
            # Let the window be shown (the <Map> settles the opening
            # baseline to the placed geometry) before moving, so the
            # move is a change from it.
            root.update_idletasks()
            # A place that fits on a ~1024-wide display, so the window
            # manager has nothing to clamp. The move is in physical
            # pixels; what is saved is the canonical form of the
            # geometry the window actually shows.
            root.geometry("950x650+50+50")
            root.update()
            placed = root.geometry()
            expected = geometry.canonical_geometry(placed, factor)
            application._close_app()
        finally:
            with contextlib.suppress(Exception):
                root.destroy()
        # Reopen with the same settings file: the window comes back
        # where it was left.
        root2 = self.make_root()
        try:
            application2 = app.LibraryApp(root2)
            root2.update_idletasks()
            self.assertEqual(application2.main_window_geometry, expected)
            # The reopened window's size can grow to fit its content
            # under a bare X server, but its place is the saved one.
            reopened = geometry.parse_window_geometry(
                geometry.canonical_geometry(
                    root2.geometry(), application2._dpi_scale))
            saved = geometry.parse_window_geometry(expected)
            self.assertEqual((reopened[2], reopened[3]), (saved[2], saved[3]))
        finally:
            with contextlib.suppress(Exception):
                root2.destroy()


class LiveDpiScaleTests(unittest.TestCase):
    """DPI awareness (issue #51) in a real window: the factor comes from the
    display, and the window, its minimum size, and its column widths are the
    canonical theme values scaled by it."""

    def test_the_window_opens_at_the_scaled_default_geometry(self):
        if app.tk is None:
            self.skipTest("Tkinter is not installed")
        try:
            root = app.tk.Tk()
        except app.tk.TclError:
            self.skipTest("No display available for Tk")
        settings_dir = tempfile.TemporaryDirectory()
        self.addCleanup(settings_dir.cleanup)
        settings_path = Path(settings_dir.name) / "settings.json"
        patcher = patch.object(
            app.LibraryApp, "_settings_file_path", staticmethod(lambda: settings_path))
        patcher.start()
        self.addCleanup(patcher.stop)
        try:
            application = app.LibraryApp(root)
            # Let the geometry manager settle the requested size before
            # reading it back: an unmapped window still reports 1x1.
            root.update_idletasks()
            factor = application._dpi_scale
            self.assertEqual(factor, geometry.dpi_scale_factor(root.winfo_fpixels("1i")))
            self.assertGreater(factor, 0)
            # The exact window size is not asserted here: the window
            # manager clamps it to the screen (the Windows runner's
            # display is ~1024 wide, so 1500x850 comes back smaller).
            # The requested size is covered exactly by the geometry unit
            # tests; the factor reaching the real window is shown by the
            # minimum size and the column width below.
            self.assertEqual(root.minsize(),
                             (geometry.scale_pixels(theme.WINDOW_MIN_SIZE[0], factor),
                              geometry.scale_pixels(theme.WINDOW_MIN_SIZE[1], factor)))
            self.assertEqual(application._table.tree.column("Title", "width"),
                             geometry.scale_pixels(130, factor))
        finally:
            root.destroy()


class OpenSongPageTests(unittest.TestCase):
    """The shell's _open_song_page (proposal 0011, stage 3): the song is
    every row sharing the focused row's "Course path", the opened chart
    sits in its sorted place, and the record is built from the selected
    cache dir."""

    def _instance(self, rows, cache_dir):
        instance = object.__new__(app.LibraryApp)
        instance._filter = Mock()
        instance._filter.library_rows.return_value = rows
        instance._filter.playlist_membership.return_value = []
        instance.cache_var = Mock()
        instance.cache_var.get.return_value = cache_dir
        instance.install_songs_var = Mock()
        instance.install_songs_var.get.return_value = ""
        instance.song_page = Mock()
        # No table on a bare instance: _save_settings returns at its
        # guard instead of raising when discovery succeeds and the
        # page persists the found Songs folder (issue #319).
        instance._table = None
        return instance

    def test_open_song_page_shows_the_songs_charts_with_the_opened_chart_in_place(self):
        opened = {"Title": "One", "Artist": "A", "Pack": "P",
                  "Course path": "P/One", "Music": "song.ogg",
                  "SongMusic": "song.ogg",
                  "Banner": "", "Background": "", "Jacket": "", "CDTitle": "",
                  "SampleStart": 64.58, "SampleLength": 15.0, "Time": 93.987999,
                  "Type": "dance-double", "Difficulty": "Hard"}
        sibling = dict(opened, Type="dance-single", Difficulty="Challenge")
        other = dict(opened, Title="Two", **{"Course path": "P/Two"})
        with tempfile.TemporaryDirectory() as tmp:
            instance = self._instance(
                [sibling, opened, other], str(Path(tmp) / "Cache" / "Songs"))
            # Pin the media roots off: a real install holding a
            # P/One song would otherwise resolve the record and
            # break the empty-media assertions below (Grok's
            # finding 1 on PR #332).
            with patch.object(app, "song_roots", return_value=[]):
                instance._open_song_page(opened)
        instance.song_page.show.assert_called_once()
        song, media = instance.song_page.show.call_args.args
        self.assertEqual(song["title"], "One")
        self.assertEqual(song["artist"], "A")
        self.assertEqual(song["pack"], "P")
        # The opened chart sits in its sorted place (Single before
        # Double), not first — and the page is told which one it is.
        self.assertIs(song["charts"][0], sibling)
        self.assertIs(song["charts"][1], opened)
        self.assertIs(song["opened"], opened)
        self.assertEqual(len(song["charts"]), 2)
        # The roots are pinned off, so the record is empty.
        self.assertIsNone(media.music)
        self.assertIsNone(media.folder)

    def test_open_song_page_carries_the_playlist_membership(self):
        # Proposal 0034: the shell asks the filter which of the
        # loaded profile's playlists contain the song (by Course
        # path and pack) and hands the names to the page.
        opened = {"Title": "One", "Artist": "A", "Pack": "P",
                  "Course path": "P/One", "Music": "song.ogg",
                  "SongMusic": "song.ogg",
                  "Banner": "", "Background": "", "Jacket": "",
                  "CDTitle": "", "SampleStart": 64.58,
                  "SampleLength": 15.0, "Time": 93.987999}
        with tempfile.TemporaryDirectory() as tmp:
            instance = self._instance(
                [opened], str(Path(tmp) / "Cache" / "Songs"))
            instance._filter.playlist_membership.return_value = [
                "Stamina", "Warmup"]
            with patch.object(app, "song_roots", return_value=[]):
                instance._open_song_page(opened)
        instance._filter.playlist_membership.assert_called_once_with(
            "P/One", "P")
        song = instance.song_page.show.call_args.args[0]
        self.assertEqual(song["playlists"], ["Stamina", "Warmup"])

    def test_open_song_page_builds_the_media_from_the_opened_chart(self):
        """The media record still reads its music from the opened chart
        (issue #259): the page lists the charts sorted, but the record
        is built from the opened chart first."""
        opened = {"Title": "One", "Artist": "A", "Pack": "P",
                  "Course path": "P/One", "Music": "alt.ogg",
                  "SongMusic": "song.ogg",
                  "Banner": "", "Background": "", "Jacket": "", "CDTitle": "",
                  "SampleStart": 64.58, "SampleLength": 15.0, "Time": 93.987999,
                  "Type": "dance-double", "Difficulty": "Hard"}
        sibling = dict(opened, Type="dance-single", Difficulty="Challenge",
                       Music="song.ogg")
        with tempfile.TemporaryDirectory() as tmp:
            instance = self._instance(
                [sibling, opened], str(Path(tmp) / "Cache" / "Songs"))
            with patch.object(app, "find_install_songs_dir",
                             return_value=(None, None)), \
                    patch.object(app, "song_roots", return_value=[]), \
                    patch.object(app, "build_song_media") as builder:
                builder.return_value = Mock()
                instance._open_song_page(opened)
        media_rows = builder.call_args.args[2]
        self.assertIs(media_rows[0], opened)
        self.assertEqual(len(media_rows), 2)

    def test_open_song_page_with_no_course_path_opens_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            instance = self._instance([], str(Path(tmp) / "Cache" / "Songs"))
            instance._open_song_page({"Title": "One"})
        instance.song_page.show.assert_not_called()

    def test_open_song_page_with_no_matching_rows_opens_nothing(self):
        row = {"Title": "One", "Course path": "P/Ghost"}
        with tempfile.TemporaryDirectory() as tmp:
            instance = self._instance([row], str(Path(tmp) / "Cache" / "Songs"))
            instance.song_page = Mock()
            # The focused row is not among the filter's rows, so the song has no charts.
            instance._filter.library_rows.return_value = []
            instance._open_song_page(row)
        instance.song_page.show.assert_not_called()


    def test_open_song_page_keeps_the_media_for_the_play_callback(self):
        opened = {"Title": "One", "Artist": "A", "Pack": "P",
                  "Course path": "P/One", "Music": "song.ogg",
                  "SongMusic": "song.ogg",
                  "Banner": "", "Background": "", "Jacket": "", "CDTitle": "",
                  "SampleStart": 64.58, "SampleLength": 15.0, "Time": 93.987999}
        with tempfile.TemporaryDirectory() as tmp:
            instance = self._instance(
                [opened], str(Path(tmp) / "Cache" / "Songs"))
            # Pin the media roots off, as above, so the shown
            # media does not depend on the machine's install.
            with patch.object(app, "song_roots", return_value=[]):
                instance._open_song_page(opened)
        shown_media = instance.song_page.show.call_args.args[1]
        self.assertIs(instance._song_media, shown_media)

    def test_open_song_page_passes_the_install_root_to_song_roots(self):
        """The song page passes the install root and the install Songs
        folder (Proposal 0025, D7; Proposal 0026, D1): the pair
        discovery found."""
        opened = {"Title": "One", "Artist": "A", "Pack": "P",
                  "Course path": "P/One", "Music": "song.ogg",
                  "SongMusic": "song.ogg",
                  "Banner": "", "Background": "", "Jacket": "", "CDTitle": "",
                  "SampleStart": 64.58, "SampleLength": 15.0, "Time": 93.987999}
        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = str(Path(tmp) / "Cache" / "Songs")
            install_songs = str(Path(tmp) / "install" / "Songs")
            instance = self._instance([opened], cache_dir)
            instance.install_songs_var = Mock()
            instance.install_songs_var.get.return_value = install_songs
            with patch.object(
                    app, "find_install_songs_dir",
                    return_value=(Path(install_songs),
                                  Path(tmp) / "install")) as finder, \
                    patch.object(app, "song_roots", return_value=[]) as roots, \
                    patch.object(app, "build_song_media") as builder:
                builder.return_value = Mock()
                instance._open_song_page(opened)
            finder.assert_called_once_with(install_songs)
            roots.assert_called_once_with(
                Path(cache_dir), install_root=Path(tmp) / "install",
                install_songs_dir=Path(install_songs))

    def test_open_song_page_passes_no_install_root_for_a_bare_songs_folder(self):
        """Proposal 0026, issue #305: a bare Songs-folder setting
        passes no install root, so Static.ini is not read from its
        parent — while the bare folder stays in the roots. A test
        that only calls song_roots directly would pass even if this
        caller kept passing Path(songs_dir).parent, so the caller
        itself is pinned."""
        opened = {"Title": "One", "Artist": "A", "Pack": "P",
                  "Course path": "P/One", "Music": "song.ogg",
                  "SongMusic": "song.ogg",
                  "Banner": "", "Background": "", "Jacket": "", "CDTitle": "",
                  "SampleStart": 64.58, "SampleLength": 15.0, "Time": 93.987999}
        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = str(Path(tmp) / "Cache" / "Songs")
            bare_songs = Path(tmp) / "bare" / "Songs"
            instance = self._instance([opened], cache_dir)
            instance.install_songs_var = Mock()
            instance.install_songs_var.get.return_value = str(bare_songs)
            with patch.object(
                    app, "find_install_songs_dir",
                    return_value=(bare_songs, None)) as finder, \
                    patch.object(app, "song_roots", return_value=[]) as roots, \
                    patch.object(app, "build_song_media") as builder:
                builder.return_value = Mock()
                instance._open_song_page(opened)
            finder.assert_called_once_with(str(bare_songs))
            roots.assert_called_once_with(
                Path(cache_dir), install_root=None,
                install_songs_dir=bare_songs)


    def test_open_song_page_passes_none_when_no_install_is_found(self):
        opened = {"Title": "One", "Artist": "A", "Pack": "P",
                  "Course path": "P/One", "Music": "song.ogg",
                  "SongMusic": "song.ogg",
                  "Banner": "", "Background": "", "Jacket": "", "CDTitle": "",
                  "SampleStart": 64.58, "SampleLength": 15.0, "Time": 93.987999}
        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = str(Path(tmp) / "Cache" / "Songs")
            instance = self._instance([opened], cache_dir)
            instance.install_songs_var = Mock()
            instance.install_songs_var.get.return_value = ""
            with patch.object(
                    app, "find_install_songs_dir",
                    return_value=(None, None)), \
                    patch.object(app, "song_roots", return_value=[]) as roots, \
                    patch.object(app, "build_song_media") as builder:
                builder.return_value = Mock()
                instance._open_song_page(opened)
            roots.assert_called_once_with(
                Path(cache_dir), install_root=None, install_songs_dir=None)

    def test_open_song_page_persists_a_discovered_install_songs_dir(self):
        """A successful discovery is persisted (Proposal 0025, D6):
        the row fills in."""
        opened = {"Title": "One", "Artist": "A", "Pack": "P",
                  "Course path": "P/One", "Music": "song.ogg",
                  "SongMusic": "song.ogg",
                  "Banner": "", "Background": "", "Jacket": "", "CDTitle": "",
                  "SampleStart": 64.58, "SampleLength": 15.0, "Time": 93.987999}
        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = str(Path(tmp) / "Cache" / "Songs")
            install_songs = Path(tmp) / "install" / "Songs"
            instance = self._instance([opened], cache_dir)
            instance._save_settings = Mock()
            with patch.object(
                    app, "find_install_songs_dir",
                    return_value=(install_songs, Path(tmp) / "install")), \
                    patch.object(app, "song_roots", return_value=[]), \
                    patch.object(app, "build_song_media") as builder:
                builder.return_value = Mock()
                instance._open_song_page(opened)
            instance.install_songs_var.set.assert_called_once_with(
                str(install_songs))
            instance._save_settings.assert_called_once_with()

    def test_open_song_page_does_not_persist_when_nothing_is_found(self):
        """Nothing found stays blank: no var write, no save."""
        opened = {"Title": "One", "Artist": "A", "Pack": "P",
                  "Course path": "P/One", "Music": "song.ogg",
                  "SongMusic": "song.ogg",
                  "Banner": "", "Background": "", "Jacket": "", "CDTitle": "",
                  "SampleStart": 64.58, "SampleLength": 15.0, "Time": 93.987999}
        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = str(Path(tmp) / "Cache" / "Songs")
            instance = self._instance([opened], cache_dir)
            instance._save_settings = Mock()
            with patch.object(
                    app, "find_install_songs_dir",
                    return_value=(None, None)), \
                    patch.object(app, "song_roots", return_value=[]), \
                    patch.object(app, "build_song_media") as builder:
                builder.return_value = Mock()
                instance._open_song_page(opened)
            instance.install_songs_var.set.assert_not_called()
            instance._save_settings.assert_not_called()

    def test_open_song_page_does_not_repersist_a_saved_install_songs_dir(self):
        """A setting that is already set is not written again."""
        opened = {"Title": "One", "Artist": "A", "Pack": "P",
                  "Course path": "P/One", "Music": "song.ogg",
                  "SongMusic": "song.ogg",
                  "Banner": "", "Background": "", "Jacket": "", "CDTitle": "",
                  "SampleStart": 64.58, "SampleLength": 15.0, "Time": 93.987999}
        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = str(Path(tmp) / "Cache" / "Songs")
            install_songs = str(Path(tmp) / "install" / "Songs")
            instance = self._instance([opened], cache_dir)
            instance.install_songs_var.get.return_value = install_songs
            instance._save_settings = Mock()
            with patch.object(
                    app, "find_install_songs_dir",
                    return_value=(Path(install_songs),
                                  Path(tmp) / "install")), \
                    patch.object(app, "song_roots", return_value=[]), \
                    patch.object(app, "build_song_media") as builder:
                builder.return_value = Mock()
                instance._open_song_page(opened)
            instance.install_songs_var.set.assert_not_called()
            instance._save_settings.assert_not_called()


class RefreshPackDataTests(unittest.TestCase):
    """The tree's pack-data snapshot (Proposal 0026, D1): it passes
    the pair discovery found to song_roots, not the parent of the
    Songs folder."""

    def test_refresh_pack_data_passes_the_install_root_to_song_roots(self):
        """The tree passes the install root and the install Songs
        folder: the pair discovery found."""
        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = str(Path(tmp) / "Cache" / "Songs")
            install_songs = Path(tmp) / "install" / "Songs"
            with patch.object(
                    app, "find_install_songs_dir",
                    return_value=(install_songs,
                                  Path(tmp) / "install")) as finder, \
                    patch.object(app, "song_roots",
                                 return_value=[]) as roots, \
                    patch.object(app, "root_mount_dirs",
                                 return_value=[]) as mounts, \
                    patch.object(app, "packages_dirs",
                                 return_value=[]) as packages:
                app._pack_data_roots(cache_dir, str(install_songs))
            finder.assert_called_once_with(str(install_songs))
            roots.assert_called_once_with(
                Path(cache_dir), install_root=Path(tmp) / "install",
                install_songs_dir=install_songs)
            mounts.assert_called_once_with(
                Path(cache_dir), install_root=Path(tmp) / "install")
            packages.assert_called_once_with(
                Path(cache_dir), install_root=Path(tmp) / "install")

    def test_refresh_pack_data_passes_no_install_root_for_a_bare_songs_folder(self):
        """Proposal 0026, issue #305: a bare Songs-folder setting
        passes no install root, so Static.ini is not read from its
        parent — while the bare folder stays in the roots."""
        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = str(Path(tmp) / "Cache" / "Songs")
            bare_songs = Path(tmp) / "bare" / "Songs"
            with patch.object(
                    app, "find_install_songs_dir",
                    return_value=(bare_songs, None)) as finder, \
                    patch.object(app, "song_roots",
                                 return_value=[]) as roots, \
                    patch.object(app, "root_mount_dirs",
                                 return_value=[]) as mounts, \
                    patch.object(app, "packages_dirs",
                                 return_value=[]) as packages:
                app._pack_data_roots(cache_dir, str(bare_songs))
            finder.assert_called_once_with(str(bare_songs))
            roots.assert_called_once_with(
                Path(cache_dir), install_root=None,
                install_songs_dir=bare_songs)
            mounts.assert_called_once_with(
                Path(cache_dir), install_root=None)
            packages.assert_called_once_with(
                Path(cache_dir), install_root=None)


class PackDataWorkerTests(unittest.TestCase):
    """The pack-data worker (issue #302, Proposal 0025 D8): the read
    runs off the UI thread, and a superseded read is discarded."""

    def _bare_instance(self, rows, tree_active=True):
        instance = object.__new__(app.LibraryApp)
        instance._filter = MagicMock()
        instance._filter.library_rows.return_value = rows
        instance.cache_var = Mock()
        instance.cache_var.get.return_value = ""
        instance.install_songs_var = Mock()
        instance.install_songs_var.get.return_value = ""
        instance._tree = Mock()
        instance.show_tree_view = Mock()
        instance.show_tree_view.get.return_value = tree_active
        return instance

    def _wait_for_result(self, instance, timeout=5):
        deadline = time.monotonic() + timeout
        while instance._pack_data_results.empty():
            if time.monotonic() > deadline:
                self.fail("the worker never delivered the result")
            time.sleep(0.01)

    def test_a_slow_read_does_not_block_the_ui_thread(self):
        # The request returns at once; the result is applied when the
        # worker finishes, and the tree refreshes then.
        instance = self._bare_instance([{"Pack": "P", "Title": "One"}])
        started = threading.Event()
        release = threading.Event()

        def slow_read(pack_names, roots, root_dirs=None,
                      packages_dirs=None):
            started.set()
            release.wait(timeout=10)
            return {"P": "data"}

        with patch.object(library_packs, "read_pack_data",
                          side_effect=slow_read):
            try:
                before = time.monotonic()
                instance._refresh_pack_data()
                elapsed = time.monotonic() - before
                # The request returned at once, while the read is still
                # blocked: a regression that waits for the worker would
                # take the read's whole 10 seconds instead.
                self.assertLess(elapsed, 1)
                self.assertTrue(started.wait(timeout=5))
                self.assertFalse(release.is_set())
                self.assertFalse(hasattr(instance, "_pack_data"))
            finally:
                release.set()
            self._wait_for_result(instance)
            instance._poll_pack_data()
        self.assertEqual(instance._pack_data, {"P": "data"})
        instance._tree.refresh_tree.assert_called_once()

    def test_the_worker_passes_the_mount_dirs_to_the_read(self):
        # Revision 3 (Claude): the worker must hand the mount dirs
        # to the read — dropping the keyword leaves the packs,
        # media and librarian tests green, so only this test pins
        # it. Proposal 0033 adds the Packages dirs to the same pin.
        instance = self._bare_instance([{"Pack": "P", "Title": "One"}])
        expected_roots = [Path("r")]
        expected_mounts = [Path("m")]
        expected_packages = [Path("p")]
        calls = []

        def recording_read(pack_names, roots, root_dirs=None,
                           packages_dirs=None):
            calls.append((pack_names, roots, root_dirs,
                          packages_dirs))
            return {"P": "data"}

        with patch.object(library_packs, "read_pack_data",
                          side_effect=recording_read), \
             patch.object(app, "_pack_data_roots",
                          return_value=(expected_roots,
                                        expected_mounts,
                                        expected_packages)):
            instance._refresh_pack_data()
            self._wait_for_result(instance)
            instance._poll_pack_data()
        self.assertEqual(calls, [({"P"}, expected_roots,
                                  expected_mounts,
                                  expected_packages)])
        self.assertEqual(instance._pack_data, {"P": "data"})

    def test_apply_discards_a_stale_generation(self):
        # The focused guard: a result for an older generation — a load
        # or view switch has since asked for a newer read — must not
        # overwrite newer data.
        instance = self._bare_instance([{"Pack": "P", "Title": "One"}])
        instance._pack_data_generation = 2
        instance._pack_data = {"P": "old"}
        instance._apply_pack_data(1, {"P": "stale"})
        self.assertEqual(instance._pack_data, {"P": "old"})
        instance._tree.refresh_tree.assert_not_called()
        instance._apply_pack_data(2, {"P": "new"})
        self.assertEqual(instance._pack_data, {"P": "new"})
        instance._tree.refresh_tree.assert_called_once()

    def test_a_superseded_read_is_discarded(self):
        # The full scenario (ChatGPT-6's finding 3 and Gemini's
        # finding 2 on #322): block request 1, queue request 2 while
        # it is in flight, then release request 1 — its result must
        # never land, and request 2's data is what the tree gets.
        instance = self._bare_instance([{"Pack": "P", "Title": "One"}])
        instance._pack_data = {"P": "old"}
        first_started = threading.Event()
        release_first = threading.Event()
        calls = []

        def snapshot(pack_names, roots, root_dirs=None,
                     packages_dirs=None):
            calls.append(1)
            if len(calls) == 1:
                first_started.set()
                release_first.wait(timeout=10)
                return {"P": "stale"}
            return {"P": "new"}

        with patch.object(library_packs, "read_pack_data",
                          side_effect=snapshot):
            try:
                instance._refresh_pack_data()  # generation 1
                self.assertTrue(first_started.wait(timeout=5))
                instance._refresh_pack_data()  # generation 2
            finally:
                release_first.set()
            deadline = time.monotonic() + 5
            while instance._pack_data != {"P": "new"}:
                instance._poll_pack_data()
                if time.monotonic() > deadline:
                    self.fail("the second read never applied")
                time.sleep(0.01)
        self.assertEqual(instance._pack_data, {"P": "new"})
        # The stale result never refreshed the tree — only the current
        # one did.
        instance._tree.refresh_tree.assert_called_once()

    def test_a_failed_read_leaves_the_tree_as_it_is(self):
        # A read that raises must not end the worker or clear the data
        # the tree already shows — and the next read still applies.
        instance = self._bare_instance([{"Pack": "P", "Title": "One"}])
        instance._pack_data = {"P": "old"}
        calls = []

        def snapshot(pack_names, roots, root_dirs=None,
                     packages_dirs=None):
            calls.append(1)
            if len(calls) == 1:
                raise OSError("disk gone")
            return {"P": "new"}

        with patch.object(library_packs, "read_pack_data",
                          side_effect=snapshot):
            instance._refresh_pack_data()  # generation 1, fails
            self._wait_for_result(instance)
            instance._poll_pack_data()
            self.assertEqual(instance._pack_data, {"P": "old"})
            instance._tree.refresh_tree.assert_not_called()
            # The worker survived: a second read applies.
            instance._refresh_pack_data()  # generation 2, succeeds
            deadline = time.monotonic() + 5
            while instance._pack_data != {"P": "new"}:
                instance._poll_pack_data()
                if time.monotonic() > deadline:
                    self.fail("the worker never delivered the second result")
                time.sleep(0.01)
        self.assertEqual(instance._pack_data, {"P": "new"})
        instance._tree.refresh_tree.assert_called_once()

    def test_a_load_clears_the_old_pack_data_until_the_new_read_lands(self):
        # ChatGPT-6's finding 1 on #322: a new load must not show the
        # previous library's series and banners while the new read is
        # in flight — the tree shows placeholders instead.
        instance = self._bare_instance([{"Pack": "P", "Title": "Two"}])
        instance._table = Mock()
        instance.course_builder = None
        instance._pack_data = {"P": "old-library"}
        started = threading.Event()
        release = threading.Event()

        def slow_read(pack_names, roots, root_dirs=None,
                      packages_dirs=None):
            started.set()
            release.wait(timeout=10)
            return {"P": "new-library"}

        with patch.object(library_packs, "read_pack_data",
                          side_effect=slow_read):
            try:
                instance._on_library_changed(
                    [{"Pack": "P", "Title": "Two"}], False)
                # The load cleared the old mapping at once, while the
                # new read is still blocked.
                self.assertTrue(started.wait(timeout=5))
                self.assertEqual(instance._pack_data, {})
            finally:
                release.set()
            deadline = time.monotonic() + 5
            while instance._pack_data != {"P": "new-library"}:
                instance._poll_pack_data()
                if time.monotonic() > deadline:
                    self.fail("the new read never landed")
                time.sleep(0.01)
        self.assertEqual(instance._pack_data, {"P": "new-library"})

    def test_a_failed_load_read_leaves_placeholders_not_stale_data(self):
        # The load cleared the old mapping; a failed read leaves
        # placeholders, not the old library's data.
        instance = self._bare_instance([{"Pack": "P", "Title": "Two"}])
        instance._table = Mock()
        instance.course_builder = None
        instance._pack_data = {"P": "old-library"}
        with patch.object(library_packs, "read_pack_data",
                          side_effect=OSError("disk gone")):
            instance._on_library_changed(
                [{"Pack": "P", "Title": "Two"}], False)
            self.assertEqual(instance._pack_data, {})
            self._wait_for_result(instance)
            instance._poll_pack_data()
            self.assertEqual(instance._pack_data, {})

    def test_a_load_in_flat_mode_still_reads_pack_data(self):
        # Proposal 0025, D8: the read is unconditional once it runs on
        # the worker — flat mode no longer skips it.
        instance = object.__new__(app.LibraryApp)
        instance._filter = MagicMock()
        instance._table = Mock()
        instance.course_builder = None
        with patch.object(app.LibraryApp,
                          "_refresh_pack_data") as refresh:
            instance._on_library_changed([{"Pack": "P"}], False)
        refresh.assert_called_once()


class PlayPreviewShellTests(unittest.TestCase):
    """The shell's play/stop callbacks (proposal 0011, stage 4): the
    player gets the shown song's music length, and a missing player
    reads as "could not start"."""

    def test_play_preview_passes_the_shown_songs_music_length(self):
        player = Mock()
        player.play.return_value = 15.0
        instance = object.__new__(app.LibraryApp)
        instance._preview_player = player
        instance._song_media = library_media.SongMedia(music_length=93.988)
        path = Path("P/One/song.ogg")
        self.assertEqual(instance._play_preview(path, 64.58, 15.0), 15.0)
        player.play.assert_called_once_with(path, 64.58, 15.0, 93.988)

    def test_play_preview_without_a_player_returns_none(self):
        instance = object.__new__(app.LibraryApp)
        self.assertIsNone(
            instance._play_preview(Path("song.ogg"), 0.0, 12.0))

    def test_play_preview_without_shown_media_passes_no_length(self):
        player = Mock()
        player.play.return_value = 12.0
        instance = object.__new__(app.LibraryApp)
        instance._preview_player = player
        self.assertEqual(
            instance._play_preview(Path("song.ogg"), None, None), 12.0)
        player.play.assert_called_once_with(
            Path("song.ogg"), None, None, None)

    def test_stop_preview_stops_the_player(self):
        player = Mock()
        instance = object.__new__(app.LibraryApp)
        instance._preview_player = player
        instance._stop_preview()
        player.stop.assert_called_once_with()

    def test_stop_preview_without_a_player_is_silent(self):
        instance = object.__new__(app.LibraryApp)
        instance._stop_preview()


class LiveSongPageOpenTests(unittest.TestCase):
    """The song page opens from a double-click or Enter on a chart row
    (Proposal 0011, stage 3): the gestures, the focused row, and the
    multi-selection rule, in a real window."""

    def make_root(self):
        if app.tk is None:
            self.skipTest("Tkinter is not installed")
        try:
            root = app.tk.Tk()
        except app.tk.TclError:
            self.skipTest("No display available for Tk")

        def destroy_quietly():
            with contextlib.suppress(Exception):
                root.destroy()

        self.addCleanup(destroy_quietly)
        return root

    @staticmethod
    def pump_until(root, condition, timeout=10):
        deadline = time.monotonic() + timeout
        while not condition() and time.monotonic() < deadline:
            root.update()
            time.sleep(0.02)

    def _rows(self):
        """Five rows: song One (two charts, a good PNG banner), Two (a
        JPEG banner), Three (a corrupt PNG banner), and Four (under no root)."""
        rows = []
        for title, difficulty, meter, bpm, time_value, course_path, banner in (
                ("One", "Hard", 10.0, "150", 93.987999, "P/One", "banner.png"),
                ("One", "Challenge", 13.0, "150-180", 93.987999, "P/One", "banner.png"),
                ("Two", "Medium", 8.0, "120", 80.0, "P/Two", "banner.jpg"),
                ("Three", "Easy", 5.0, "100", 60.0, "P/Three", "banner.png"),
                ("Four", "Beginner", 2.0, "90", 45.0, "Q/Four", "banner.png")):
            row = {header: "" for header in app.HEADERS}
            row.update({"Title": title, "Artist": f"Artist {title}",
                        "Pack": course_path.split("/")[0],
                        "Type": "dance-single", "Difficulty": difficulty, "Meter": meter,
                        "BPM": bpm, "Time": time_value,
                        "Score": 985000.0 if title == "One" and difficulty == "Hard" else "",
                        "Course path": course_path, "Music": "song.ogg",
                        "SongMusic": "song.ogg",
                        "Banner": banner, "Background": "", "Jacket": "", "CDTitle": "",
                        "SampleStart": 64.58 if title == "One" else 10.0,
                        "SampleLength": 15.0 if title == "One" else 12.0})
            rows.append(row)
        return rows

    def _layout_and_app(self, rows=None):
        """A real app on a temp library: the song folders, the Preferences.ini
        pointing at them, and the snapshot the app restores at startup."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        cache_dir = base / "Cache" / "Songs"
        cache_dir.mkdir(parents=True)
        songs_dir = base / "Songs"
        for song in ("One", "Two", "Three"):
            (songs_dir / "P" / song).mkdir(parents=True)
        fixtures = Path(__file__).parent / "fixtures"
        (songs_dir / "P" / "One" / "banner.png").write_bytes(
            (fixtures / "song_banner.png").read_bytes())
        (songs_dir / "P" / "One" / "song.ogg").write_bytes(b"fake ogg")
        (songs_dir / "P" / "Two" / "banner.jpg").write_bytes(
            (fixtures / "song_banner.jpg").read_bytes())
        (songs_dir / "P" / "Three" / "banner.png").write_bytes(
            (fixtures / "song_banner_corrupt.png").read_bytes())
        (base / "Save").mkdir()
        (base / "Save" / "Preferences.ini").write_text(
            "[Options]\n"
            f"AdditionalSongFoldersWritable={songs_dir}\n", encoding="utf-8")
        stats_file = base / "Stats.xml"
        stats_file.write_text("<Stats/>")
        settings_path = base / "settings.json"
        settings_path.write_text(json.dumps(
            {"cache_dir": str(cache_dir), "stats_file": str(stats_file)}))
        rows = self._rows() if rows is None else rows
        # The snapshot is written by the app's own writer, from a
        # throwaway application that is never pumped.
        writer_root = self.make_root()
        patch_settings = patch.object(
            app.LibraryApp, "_settings_file_path",
            staticmethod(lambda: settings_path))
        with patch_settings:
            writer = app.LibraryApp(writer_root)
            writer._snapshot_store.write(cache_dir, stats_file, rows, len(rows), 0, 0, False)
        writer_root.destroy()

        root = self.make_root()
        patcher = patch.object(
            app.LibraryApp, "_settings_file_path",
            staticmethod(lambda: settings_path))
        patcher.start()
        self.addCleanup(patcher.stop)
        application = app.LibraryApp(root)
        self.pump_until(root, lambda: len(application._table.tree.get_children()) == len(rows))
        for _ in range(5):
            root.update()
        return application, root, songs_dir

    def _items_by_row(self, application):
        # The table's item-to-row map is private; find items by the
        # Title/Difficulty the tree displays, which are the row values.
        tree = application._table.tree
        title_at = app.HEADERS.index("Title")
        difficulty_at = app.HEADERS.index("Difficulty")
        return {(tree.item(item, "values")[title_at],
                 tree.item(item, "values")[difficulty_at]): item
                for item in tree.get_children()}

    def _double_click(self, application, root, item):
        # Tk's event generate does not take Double (or Triple/Quadruple)
        # in the pattern, so a double-click is two presses: the second
        # press is what synthesizes the <Double-Button-1> binding.
        tree = application._table.tree
        self.pump_until(root, lambda: tree.bbox(item) != "")
        bbox = tree.bbox(item)
        self.assertNotEqual(bbox, "", "the row is not visible")
        for _ in range(2):
            tree.event_generate("<ButtonPress-1>", x=bbox[0] + 2, y=bbox[1] + 2,
                                when="now")
            tree.event_generate("<ButtonRelease-1>", x=bbox[0] + 2, y=bbox[1] + 2,
                                when="now")
        for _ in range(5):
            root.update()

    def _press_enter(self, application, root):
        # A generated key event needs the tree to hold keyboard focus:
        # focus_force it (the Xvfb harness's idiom) once it is viewable.
        tree = application._table.tree
        self.pump_until(root, lambda: tree.winfo_viewable())
        tree.focus_force()
        for _ in range(3):
            root.update()
            time.sleep(0.02)
        tree.event_generate("<Return>", when="now")
        for _ in range(5):
            root.update()

    def _double_click_at(self, application, root, x, y):
        # Two presses at a point, as in _double_click: the second press
        # synthesizes the <Double-Button-1> binding for that point.
        tree = application._table.tree
        for _ in range(2):
            tree.event_generate("<ButtonPress-1>", x=x, y=y, when="now")
            tree.event_generate("<ButtonRelease-1>", x=x, y=y, when="now")
        for _ in range(5):
            root.update()

    def test_double_click_opens_the_page_for_the_clicked_row(self):
        application, root, songs_dir = self._layout_and_app()
        items = self._items_by_row(application)
        self._double_click(application, root, items[("One", "Hard")])
        page = application.song_page
        self.assertIsNotNone(page.window)
        self.assertEqual(page._title_label["text"], "One")
        self.assertEqual(len(_chart_grid(page)), 4)
        self.assertNotEqual(page._banner_label["image"], "")
        self.assertEqual(page._banner_label["text"], "")
        self.assertEqual(page._music_label["text"],
                         "Music: song.ogg · 1:34 · preview 1:05–1:20")
        self.assertEqual(page._folder_label["text"], str(songs_dir / "P" / "One"))
        # The button is enabled only where the shell could pass a callback:
        # on Windows (os.startfile exists) with the folder present; off
        # Windows it stays disabled even when the folder exists.
        expected = "normal" if hasattr(os, "startfile") else "disabled"
        self.assertEqual(page._folder_button["state"], expected)

    def test_single_click_does_not_open_the_page(self):
        application, root, _songs_dir = self._layout_and_app()
        items = self._items_by_row(application)
        tree = application._table.tree
        bbox = tree.bbox(items[("One", "Hard")])
        tree.event_generate("<ButtonPress-1>", x=bbox[0] + 2, y=bbox[1] + 2,
                            when="now")
        tree.event_generate("<ButtonRelease-1>", x=bbox[0] + 2, y=bbox[1] + 2,
                            when="now")
        for _ in range(5):
            root.update()
        self.assertIsNone(application.song_page.window)

    def test_enter_opens_the_page_for_the_focused_row(self):
        application, root, _songs_dir = self._layout_and_app()
        items = self._items_by_row(application)
        tree = application._table.tree
        tree.focus(items[("Two", "Medium")])
        self._press_enter(application, root)
        page = application.song_page
        self.assertIsNotNone(page.window)
        self.assertEqual(page._title_label["text"], "Two")
        # Proposal 0025, stage 3: the JPEG banner displays through the
        # shared image layer (the old PNG-only gap is closed), so it
        # no longer takes the placeholder path.
        self.assertNotEqual(page._banner_label["image"], "")
        self.assertEqual(page._banner_label["text"], "")
        self.assertEqual(len(_chart_grid(page)), 3)

    def test_next_moves_to_the_next_distinct_song(self):
        # Issue #263: Next walks by song, not by chart — song One has
        # two charts, and the first Next still leaves it.
        application, root, _songs_dir = self._layout_and_app()
        rows = application._filter.library_rows()
        first = next(row for row in rows if row["Title"] == "One"
                     and row["Difficulty"] == "Hard")
        application._open_song_page(first)
        root.update()
        page = application.song_page
        self.assertEqual(page._title_label["text"], "One")
        page._next_button.invoke()
        root.update()
        self.assertEqual(page._title_label["text"], "Two")
        page._next_button.invoke()
        root.update()
        self.assertEqual(page._title_label["text"], "Three")
        page._next_button.invoke()
        root.update()
        self.assertEqual(page._title_label["text"], "Four")
        self.assertEqual(page._next_button["state"], "disabled")
        self.assertEqual(page._previous_button["state"], "normal")

    def test_next_does_not_loop_when_a_songs_charts_are_split_by_a_sort(self):
        # PR #360 review: sorting by Meter splits song A's charts
        # around other songs, so the old adjacent-only dedupe repeated
        # A and Next looped forever. The dedupe is by first occurrence,
        # so Next walks each song once and disables at the end.
        rows = []
        for title, difficulty, meter, course_path in (
                ("A", "Hard", 2.0, "P/A"),
                ("A", "Challenge", 13.0, "P/A"),
                ("B", "Medium", 8.0, "P/B"),
                ("C", "Easy", 5.0, "P/C"),
                ("D", "Beginner", 10.0, "P/D")):
            row = {header: "" for header in app.HEADERS}
            row.update({"Title": title, "Artist": f"Artist {title}",
                        "Pack": "P",
                        "Type": "dance-single", "Difficulty": difficulty,
                        "Meter": meter, "BPM": "120", "Time": 60.0,
                        "Course path": course_path, "Music": "song.ogg",
                        "SongMusic": "song.ogg",
                        "Banner": "", "Background": "", "Jacket": "",
                        "CDTitle": "", "SampleStart": 10.0,
                        "SampleLength": 12.0})
            rows.append(row)
        application, root, _songs_dir = self._layout_and_app(rows)
        application._table.sort_by("Meter")
        root.update()
        first = next(row for row in application._filter.library_rows()
                     if row["Title"] == "A"
                     and row["Difficulty"] == "Hard")
        application._open_song_page(first)
        root.update()
        page = application.song_page
        titles = [page._title_label["text"]]
        for _ in range(6):
            if page._next_button["state"] == "disabled":
                break
            page._next_button.invoke()
            root.update()
            titles.append(page._title_label["text"])
        self.assertEqual(titles, ["A", "C", "B", "D"])
        self.assertEqual(page._next_button["state"], "disabled")
        self.assertEqual(page._previous_button["state"], "normal")
        for _ in range(6):
            if page._previous_button["state"] == "disabled":
                break
            page._previous_button.invoke()
            root.update()
            titles.append(page._title_label["text"])
        self.assertEqual(titles, ["A", "C", "B", "D", "B", "C", "A"])
        self.assertEqual(page._previous_button["state"], "disabled")

    def test_previous_is_disabled_on_the_first_song(self):
        application, root, _songs_dir = self._layout_and_app()
        rows = application._filter.library_rows()
        first = next(row for row in rows if row["Title"] == "One")
        application._open_song_page(first)
        root.update()
        page = application.song_page
        self.assertEqual(page._previous_button["state"], "disabled")
        self.assertEqual(page._next_button["state"], "normal")

    def test_previous_moves_back_by_song(self):
        application, root, _songs_dir = self._layout_and_app()
        rows = application._filter.library_rows()
        third = next(row for row in rows if row["Title"] == "Three")
        application._open_song_page(third)
        root.update()
        page = application.song_page
        self.assertEqual(page._title_label["text"], "Three")
        page._previous_button.invoke()
        root.update()
        self.assertEqual(page._title_label["text"], "Two")
        page._previous_button.invoke()
        root.update()
        self.assertEqual(page._title_label["text"], "One")
        self.assertEqual(page._previous_button["state"], "disabled")

    def test_filter_change_leaves_the_navigation_with_no_anchor(self):
        # Issue #263: when the filter changes while the page is open so
        # the current song is no longer in the visible rows, the buttons
        # have no anchor and do nothing.
        application, root, _songs_dir = self._layout_and_app()
        rows = application._filter.library_rows()
        first = next(row for row in rows if row["Title"] == "One"
                     and row["Difficulty"] == "Hard")
        application._open_song_page(first)
        root.update()
        page = application.song_page
        self.assertEqual(page._title_label["text"], "One")
        application._filter.set_picks(pack=frozenset({"Q"}))
        for _ in range(5):
            root.update()
        # The guard is what makes this a no-op: without it the click
        # raises inside the Tk callback, Tk swallows it, and the title
        # still reads "One" — so the test must watch for the exception
        # itself (PR #360 review).
        recorded = []
        root.report_callback_exception = lambda *args: recorded.append(args)
        page._next_button.invoke()
        root.update()
        self.assertEqual(page._title_label["text"], "One")
        page._previous_button.invoke()
        root.update()
        self.assertEqual(page._title_label["text"], "One")
        self.assertEqual(recorded, [])

    def test_sort_while_the_page_is_open_refreshes_the_navigation_buttons(self):
        # PR #360 review: the buttons asked for their state only at
        # fill time, so a sort that moved the open song off the first
        # place left Previous disabled although it would work.
        application, root, _songs_dir = self._layout_and_app()
        rows = application._filter.library_rows()
        first = next(row for row in rows if row["Title"] == "One"
                     and row["Difficulty"] == "Hard")
        application._open_song_page(first)
        root.update()
        page = application.song_page
        self.assertEqual(page._previous_button["state"], "disabled")
        self.assertEqual(page._next_button["state"], "normal")
        application._table.sort_by("Title")
        root.update()
        self.assertEqual(page._previous_button["state"], "normal")
        self.assertEqual(page._next_button["state"], "normal")

    def test_filter_change_while_the_page_is_open_refreshes_the_navigation_buttons(self):
        # PR #360 review: the same staleness through the filter —
        # opening on Three, then filtering to pack P, leaves Three
        # last, so Next must disable.
        application, root, _songs_dir = self._layout_and_app()
        rows = application._filter.library_rows()
        third = next(row for row in rows if row["Title"] == "Three")
        application._open_song_page(third)
        root.update()
        page = application.song_page
        self.assertEqual(page._previous_button["state"], "normal")
        self.assertEqual(page._next_button["state"], "normal")
        application._filter.set_picks(pack=frozenset({"P"}))
        for _ in range(5):
            root.update()
        self.assertEqual(page._title_label["text"], "Three")
        self.assertEqual(page._previous_button["state"], "normal")
        self.assertEqual(page._next_button["state"], "disabled")

    def test_navigation_walks_the_tree_order_while_the_tree_is_active(self):
        # Issue #361: Previous/Next follows the active view. The
        # flat order is One, Two, Three, Four; the tree groups pack
        # P's songs by title (One, Three, Two) before pack Q's Four.
        application, root, _songs_dir = self._layout_and_app()
        rows = application._filter.library_rows()
        second = next(row for row in rows if row["Title"] == "Two")
        application._open_song_page(second)
        root.update()
        page = application.song_page
        self.assertEqual(page._previous_button["state"], "normal")
        self.assertEqual(page._next_button["state"], "normal")
        application.show_tree_view.set(True)
        application._switch_view()
        root.update()
        self.assertEqual(page._previous_button["state"], "normal")
        self.assertEqual(page._next_button["state"], "normal")
        page._next_button.invoke()
        root.update()
        self.assertEqual(page._title_label["text"], "Four")
        self.assertEqual(page._next_button["state"], "disabled")
        page._previous_button.invoke()
        root.update()
        self.assertEqual(page._title_label["text"], "Two")
        page._previous_button.invoke()
        root.update()
        self.assertEqual(page._title_label["text"], "Three")
        application.show_tree_view.set(False)
        application._switch_view()
        root.update()
        page._previous_button.invoke()
        root.update()
        self.assertEqual(page._title_label["text"], "Two")

    def test_double_click_on_a_heading_opens_nothing(self):
        application, root, _songs_dir = self._layout_and_app()
        items = self._items_by_row(application)
        tree = application._table.tree
        first_bbox = tree.bbox(next(iter(items.values())))
        self._double_click_at(application, root, 10, first_bbox[1] // 2)
        self.assertIsNone(application.song_page.window)

    def test_double_click_on_empty_space_opens_nothing(self):
        application, root, _songs_dir = self._layout_and_app()
        items = self._items_by_row(application)
        tree = application._table.tree
        last_bbox = tree.bbox(list(items.values())[-1])
        self._double_click_at(application, root, 10,
                              last_bbox[1] + last_bbox[3] + 10)
        self.assertIsNone(application.song_page.window)

    def test_enter_with_a_multi_selection_opens_the_focused_row_and_keeps_the_selection(self):
        application, root, _songs_dir = self._layout_and_app()
        items = self._items_by_row(application)
        tree = application._table.tree
        children = tree.get_children()
        tree.selection_set(children)
        tree.focus(items[("Three", "Easy")])
        before = tree.selection()
        self._press_enter(application, root)
        page = application.song_page
        self.assertIsNotNone(page.window)
        self.assertEqual(page._title_label["text"], "Three")
        # A corrupt PNG takes the placeholder path through the TclError.
        self.assertEqual(page._banner_label["text"], "No banner")
        self.assertEqual(tree.selection(), before)

    def test_double_click_on_a_song_under_no_root_shows_the_not_in_folders_note(self):
        application, root, _songs_dir = self._layout_and_app()
        items = self._items_by_row(application)
        self._double_click(application, root, items[("Four", "Beginner")])
        page = application.song_page
        self.assertIsNotNone(page.window)
        self.assertEqual(page._title_label["text"], "Four")
        self.assertEqual(page._folder_label["text"], "Not in the known song folders")
        self.assertEqual(page._folder_button["state"], "disabled")
        self.assertEqual(page._banner_label["text"], "No banner")
        self.assertEqual(page._music_label["text"], "No music file")

    def test_play_reaches_the_preview_player_through_the_shell(self):
        # Stage 4 wiring, end to end with a stub player (no real audio):
        # with pygame-ce "installed", the page gets the shell's play
        # callbacks, and Play on a song reaches the player with the
        # song's file and window.
        stub = _StubPreviewPlayer(play_length=30.0)
        with patch.object(app, "player_available", return_value=True):
            application, root, songs_dir = self._layout_and_app()
        application._preview_player = stub
        items = self._items_by_row(application)
        self._double_click(application, root, items[("One", "Hard")])
        page = application.song_page
        self.assertIsNotNone(page.on_play)
        self.assertEqual(page._play_button["state"], "normal")
        page._play_button.invoke()
        root.update()
        self.assertEqual(stub.play_calls, [(
            songs_dir / "P" / "One" / "song.ogg", 64.58, 15.0, 93.987999)])
        self.assertEqual(page._stop_button["state"], "normal")
        page._stop_button.invoke()
        root.update()
        self.assertEqual(stub.stop_calls, 1)
        self.assertEqual(page._stop_button["state"], "disabled")


class _StubPreviewPlayer:
    """A recording stand-in for SongPreviewPlayer (no real audio)."""

    def __init__(self, play_length):
        self.play_length = play_length
        self.play_calls = []
        self.stop_calls = 0

    def play(self, path, start, length, music_length):
        self.play_calls.append((path, start, length, music_length))
        return self.play_length

    def stop(self):
        self.stop_calls += 1


class SongPageSizingTests(unittest.TestCase):
    """Content sizing and centering without a display (Proposal 0016)."""

    @staticmethod
    def size_with(req_height, dpi_scale=1.0):
        page = object.__new__(app.SongPage)
        page.dpi_scale = dpi_scale
        page.window = Mock()
        page.window.winfo_reqheight.return_value = req_height
        placement = Mock()
        placement.geometry_for_content.return_value = "placed"
        page._size_to_content(placement)
        return page, placement

    def test_the_window_gets_the_geometry_the_placement_computes_for_its_content(self):
        page, placement = self.size_with(580)
        page.window.update_idletasks.assert_called_once()
        placement.geometry_for_content.assert_called_once_with(760, 580)
        page.window.geometry.assert_called_once_with("placed")

    def test_a_short_request_is_raised_to_the_minimum_height(self):
        _page, placement = self.size_with(100)
        placement.geometry_for_content.assert_called_once_with(760, 420)

    def test_width_and_minimum_scale_with_the_display(self):
        _page, placement = self.size_with(100, dpi_scale=1.5)
        placement.geometry_for_content.assert_called_once_with(1140, 630)

    def test_a_tall_request_is_passed_on_for_the_placement_to_cap(self):
        # The cap is the work area less the frame, applied by the placement
        # (and tested there), not here.
        _page, placement = self.size_with(1400)
        placement.geometry_for_content.assert_called_once_with(760, 1400)

    def test_the_opening_is_recorded_last_after_the_content_sizing_and_the_show(self):
        # Proposal 0016 4.2: the content sizing runs update_idletasks(), which would
        # run an earlier capture too early, so every plain close would look like a
        # resize. The order is pinned here without a display.
        page = app.SongPage(Mock(), Mock(), Mock(), Mock(), 1.0, Mock(return_value=Mock()))
        page._song = {"title": "T"}
        window = Mock()
        window.winfo_reqheight.return_value = 600
        placement = Mock(has_saved_size=False)
        placement.geometry_for_content.return_value = "placed"
        page._placement = placement
        order = Mock()
        order.attach_mock(window, "window")
        order.attach_mock(placement, "placement")
        module = sys.modules[app.SongPage.__module__]
        with patch.object(module, "tk") as mock_tk, patch.object(module, "ttk"), \
                patch.object(page, "_fill"):
            mock_tk.Toplevel.return_value = window
            page._build_window()
        names = [call[0] for call in order.mock_calls
                 if call[0] in ("window.withdraw", "window.update_idletasks",
                                "placement.geometry_for_content", "window.deiconify",
                                "window.focus_force", "placement.record_opening")]
        self.assertEqual(names, ["window.withdraw", "window.update_idletasks",
                                 "placement.geometry_for_content", "window.deiconify",
                                 "window.focus_force", "placement.record_opening"])

    def make_page(self, saved=None, report=None):
        return app.SongPage(main_window_fake(), Mock(), Mock(), Mock(), 1.0,
                            Mock(return_value=Mock()), saved_geometry=saved,
                            report_geometry=report)

    def test_the_page_hands_its_saved_place_and_callback_to_a_content_sized_placement(self):
        report = Mock()
        page = self.make_page("+30+40", report)
        self.assertEqual(page._placement.saved_geometry, "+30+40")
        self.assertFalse(page._placement.has_saved_size)
        self.assertIs(page._placement._report_geometry, report)
        self.assertTrue(page._placement._content_sized)
        self.assertEqual(page._placement._min_size, theme.SONG_PAGE_MIN_SIZE)

    def test_a_page_given_nothing_remembers_for_the_session_only(self):
        page = self.make_page()
        self.assertIsNone(page._placement.saved_geometry)
        self.assertIsNone(page._placement._report_geometry)

    def test_save_window_geometry_saves_the_open_window_and_is_safe_with_none_open(self):
        page = self.make_page()
        page._placement = Mock()
        page.window = None
        page.save_window_geometry()  # no page open: must not raise
        window = Mock()
        page.window = window
        page.save_window_geometry()
        page._placement.save.assert_called_with(window)

    def test_close_saves_before_it_destroys_the_window(self):
        page = self.make_page()
        window = Mock()
        page.window = window
        page._placement = Mock()
        manager = Mock()
        manager.attach_mock(page._placement, "placement")
        manager.attach_mock(window, "window")
        page.close()
        names = [call[0] for call in manager.mock_calls]
        self.assertLess(names.index("placement.save"), names.index("window.destroy"))

    def test_a_moved_page_is_reported_and_restored_by_the_next_open(self):
        report = Mock()
        page = self.make_page(report=report)
        window = Mock()
        page.window = window
        page._placement.record_opening(window)
        settle_opening(window, "760x580+470+185")
        window.geometry.return_value = "760x580+30+40"
        page.close()
        report.assert_called_once_with("+30+40")
        self.assertEqual(page._placement.geometry_for_content(760, 580), "760x580+30+40")


def _chart_grid(page):
    """The song page's chart grid as rows of {column: label widget}
    (issue #259): row 0 is the Profile/Machine group header, row 1
    is the column header, and the rest are the charts in grid order.
    The grid tests assert on the visible grid, not on child counts.
    """
    rows = {}
    for child in page._charts_frame.winfo_children():
        info = child.grid_info()
        rows.setdefault(info["row"], {})[info["column"]] = child
    return [rows[index] for index in sorted(rows)]


def _grid_texts(page):
    """The grid's cell texts, as rows of {column: text}."""
    return [{column: cell["text"] for column, cell in row.items()}
            for row in _chart_grid(page)]


class LiveSongPageDirectTests(unittest.TestCase):
    """The song page on its own (Proposal 0011, stage 3): the media it
    shows, the placeholders, and the button states."""

    def make_root(self):
        if app.tk is None:
            self.skipTest("Tkinter is not installed")
        try:
            root = app.tk.Tk()
        except app.tk.TclError:
            self.skipTest("No display available for Tk")

        def destroy_quietly():
            with contextlib.suppress(Exception):
                root.destroy()

        self.addCleanup(destroy_quietly)
        return root

    @staticmethod
    def _button(parent, text, command):
        return app.tk.Button(parent, text=text, command=command)

    def _page(self, root, on_play=None, on_stop=None, on_open_folder=None,
              image_cache=None, on_navigate=None):
        return app.SongPage(root, on_play=on_play, on_stop=on_stop,
                            on_open_folder=on_open_folder, dpi_scale=1.0,
                            button_factory=self._button,
                            image_cache=image_cache,
                            on_navigate=on_navigate)

    def _image_cache(self):
        """The shared image cache, as the app builds it (Proposal 0025,
        stage 3): ImageTk.PhotoImage construction, so the page loads
        every format Pillow decodes."""
        from PIL import ImageTk
        from itgmania_library.library_images import ImageCache
        return ImageCache(ImageTk.PhotoImage)

    @staticmethod
    def _song(title="One", charts=None):
        return {"title": title, "artist": f"Artist {title}", "pack": "P",
                "charts": charts if charts is not None else [
                    {"Type": "dance-single", "Difficulty": "Hard",
                     "Meter": 10.0, "BPM": "150", "Score": 985000.0},
                    {"Type": "dance-single", "Difficulty": "Challenge",
                     "Meter": 13.0, "BPM": "150-180", "Score": ""}]}

    @staticmethod
    def _media(**overrides):
        values = {"banner": None, "background": None, "jacket": None,
                  "cd_title": None, "music": None, "music_length": None,
                  "sample_start": None, "sample_length": None, "folder": None}
        values.update(overrides)
        return library_media.SongMedia(**values)

    def test_png_and_jpeg_banners_are_shown(self):
        # Proposal 0025, stage 3: the song page loads through the
        # shared image layer, so a JPEG banner displays instead of
        # taking the placeholder (the old PNG-only gap is closed).
        root = self.make_root()
        fixtures = Path(__file__).parent / "fixtures"
        page = self._page(root, image_cache=self._image_cache())
        page.show(self._song(), self._media(banner=fixtures / "song_banner.png"))
        root.update()
        self.assertNotEqual(page._banner_label["image"], "")
        self.assertEqual(page._banner_label["text"], "")
        # Showing another song refills the same window.
        window = page.window
        page.show(self._song("Two"), self._media(banner=fixtures / "song_banner.jpg"))
        root.update()
        self.assertIs(page.window, window)
        self.assertEqual(page._title_label["text"], "Two")
        self.assertNotEqual(page._banner_label["image"], "")
        self.assertEqual(page._banner_label["text"], "")

    def test_a_jpeg_takes_the_placeholder_without_an_image_cache(self):
        # The bare-instance fallback (no cache): the old PNG-only
        # path, so a JPEG still takes the placeholder.
        root = self.make_root()
        fixtures = Path(__file__).parent / "fixtures"
        page = self._page(root)
        page.show(self._song(), self._media(banner=fixtures / "song_banner.jpg"))
        root.update()
        self.assertEqual(page._banner_label["text"], "No banner")
        self.assertEqual(page._banner_label["image"], "")

    def test_corrupt_png_takes_the_placeholder(self):
        root = self.make_root()
        fixtures = Path(__file__).parent / "fixtures"
        page = self._page(root)
        page.show(self._song(), self._media(
            banner=fixtures / "song_banner_corrupt.png"))
        root.update()
        self.assertEqual(page._banner_label["text"], "No banner")
        self.assertEqual(page._banner_label["image"], "")

    def test_wide_banner_is_subsampled_to_fit(self):
        root = self.make_root()
        fixtures = Path(__file__).parent / "fixtures"
        page = self._page(root)
        page.show(self._song(), self._media(
            banner=fixtures / "song_banner_wide.png"))
        root.update()
        self.assertNotEqual(page._banner_label["image"], "")
        image = page._images["banner"]
        self.assertLess(image.width(), 2000)
        self.assertLessEqual(image.width(), 700)

    def test_music_line_shows_the_length_and_preview_window(self):
        root = self.make_root()
        page = self._page(root)
        page.show(self._song(), self._media(
            music=Path("song.ogg"), music_length=93.987999,
            sample_start=64.58, sample_length=15.0))
        root.update()
        self.assertEqual(page._music_label["text"],
                         "Music: song.ogg · 1:34 · preview 1:05–1:20")

    def test_chart_override_music_shows_the_file_with_no_length_or_window(self):
        root = self.make_root()
        page = self._page(root)
        page.show(self._song(), self._media(music=Path("alt.ogg")))
        root.update()
        self.assertEqual(page._music_label["text"], "Music: alt.ogg")

    def test_no_music_file_shows_the_placeholder(self):
        root = self.make_root()
        page = self._page(root)
        page.show(self._song(), self._media())
        root.update()
        self.assertEqual(page._music_label["text"], "No music file")

    def test_playlists_line_names_membership_and_empties_without_it(self):
        # Proposal 0034: one label under the artist · pack line.
        # A song in no playlist (or a dict without the key) shows
        # no line at all — the label is unpacked, not merely
        # emptied, so it reserves no height on the page (an
        # always-packed empty label pushed the chart list into
        # scrolling on short windows; windows-ui CI caught it).
        root = self.make_root()
        page = self._page(root)
        song = self._song()
        song["playlists"] = ["Stamina", "Warmup"]
        page.show(song, self._media())
        root.update()
        self.assertEqual(page._playlists_label["text"],
                         "Playlists: Stamina, Warmup")
        self.assertTrue(page._playlists_label.winfo_ismapped())
        self.assertGreater(page._playlists_label.winfo_rooty(),
                           page._artist_label.winfo_rooty())
        self.assertGreater(int(page._playlists_label["wraplength"]), 0)

        page.show(self._song("Two"), self._media())
        root.update()
        self.assertEqual(page._playlists_label["text"], "")
        self.assertFalse(page._playlists_label.winfo_ismapped())

        song = self._song("Three")
        song["playlists"] = []
        page.show(song, self._media())
        root.update()
        self.assertEqual(page._playlists_label["text"], "")
        self.assertFalse(page._playlists_label.winfo_ismapped())

        # Membership returning (Previous/Next) packs it again.
        song = self._song("Four")
        song["playlists"] = ["Warmup"]
        page.show(song, self._media())
        root.update()
        self.assertEqual(page._playlists_label["text"],
                         "Playlists: Warmup")
        self.assertTrue(page._playlists_label.winfo_ismapped())

    def test_playlists_line_wraps_at_the_actual_window_width(self):
        # The wraplength follows the window's content width on
        # resize: at the 560px minimum a long membership list
        # wraps within 560 - 2*18 = 524px instead of clipping at
        # the default window's 724px wrap.
        root = self.make_root()
        page = self._page(root)
        song = self._song()
        song["playlists"] = [f"Playlist number {n}" for n in range(12)]
        page.show(song, self._media())
        root.update()
        page.window.geometry("560x700")
        root.update()
        self.assertEqual(page.window.winfo_width(), 560)
        self.assertEqual(int(page._playlists_label["wraplength"]), 524)
        self.assertLessEqual(page._playlists_label.winfo_reqwidth(), 524)
        # Widening back restores the wider wrap.
        page.window.geometry("760x700")
        root.update()
        self.assertEqual(int(page._playlists_label["wraplength"]), 724)

    def test_chart_grid_shows_type_difficulty_meter_bpm_and_grades(self):
        # Issue #259: the grid's columns, with the profile and machine
        # Grade and Best % — and no raw Score anywhere on the page.
        root = self.make_root()
        page = self._page(root)
        charts = [{"Type": "dance-single", "Difficulty": "Hard",
                   "Meter": 10.0, "BPM": "150", "Score": 985000.0,
                   "Grade": "★★★★", "Best %": 95.0,
                   "Machine Grade": "★★★★", "Machine Best %": 99.0},
                  {"Type": "dance-single", "Difficulty": "Challenge",
                   "Meter": 13.0, "BPM": "150-180", "Score": "",
                   "Grade": "", "Best %": "",
                   "Machine Grade": "", "Machine Best %": ""}]
        page.show(self._song(charts=charts), self._media())
        root.update()
        grid = _grid_texts(page)
        self.assertEqual(grid[0], {4: "Profile", 6: "Machine"})
        self.assertEqual(grid[1], {0: "Type", 1: "Difficulty", 2: "Meter",
                                   3: "BPM", 4: "Profile Grade",
                                   5: "Profile Best %", 6: "Machine Grade",
                                   7: "Machine Best %"})
        self.assertEqual(grid[2], {0: "Single", 1: "Hard", 2: "10",
                                   3: "150", 4: "★★★★", 5: "95%",
                                   6: "★★★★", 7: "99%"})
        self.assertEqual(grid[3], {0: "Single", 1: "Challenge", 2: "13",
                                   3: "150-180", 4: "", 5: "", 6: "", 7: ""})
        self.assertNotIn("985000", " ".join(
            text for row in grid for text in row.values()))

    def test_chart_grid_right_aligns_the_number_columns(self):
        # PR #360 review: the number columns (Meter, BPM, the Best %
        # columns) right-align; the mutation that empties the number
        # set survives without this assertion.
        root = self.make_root()
        page = self._page(root)
        charts = [{"Type": "dance-single", "Difficulty": "Hard",
                   "Meter": 10.0, "BPM": "150", "Score": "",
                   "Grade": "A", "Best %": 95.0,
                   "Machine Grade": "", "Machine Best %": ""}]
        page.show(self._song(charts=charts), self._media())
        root.update()
        for row in _chart_grid(page):
            for column, label in row.items():
                if column in (2, 3, 5, 7):
                    self.assertEqual(label.grid_info()["sticky"], "e")
                    self.assertEqual(label["anchor"], "e")
                else:
                    self.assertEqual(label.grid_info()["sticky"], "w")
                    self.assertEqual(label["anchor"], "w")

    def test_chart_grid_shows_the_rows_own_game_type_and_omits_a_missing_one(self):
        root = self.make_root()
        page = self._page(root)
        charts = [{"Type": "dance-double", "Difficulty": "Hard",
                   "Meter": 10.0, "BPM": "150", "Score": ""},
                  {"Difficulty": "Easy", "Meter": 3.0, "BPM": "135",
                   "Score": ""}]
        page.show(self._song(charts=charts), self._media())
        root.update()
        grid = _grid_texts(page)
        self.assertEqual(grid[2][0], "Double")
        self.assertEqual(grid[3][0], "")
        self.assertEqual(grid[3][1], "Easy")

    def test_chart_grid_shows_a_real_zero_best_percent(self):
        # A real 0.00% score counts as scored: it shows as 0%, not blank.
        root = self.make_root()
        page = self._page(root)
        charts = [{"Type": "dance-single", "Difficulty": "Hard",
                   "Meter": 10.0, "BPM": "150", "Score": 0.0,
                   "Grade": "D", "Best %": 0.0,
                   "Machine Grade": "", "Machine Best %": ""}]
        page.show(self._song(charts=charts), self._media())
        root.update()
        grid = _grid_texts(page)
        self.assertEqual(grid[2][5], "0%")
        self.assertEqual(grid[2][7], "")

    def test_opened_chart_row_is_bold(self):
        # Issue #259: the opened chart sits in its sorted place, bold,
        # so it is easy to find in the list.
        root = self.make_root()
        page = self._page(root)
        first = {"Type": "dance-single", "Difficulty": "Hard",
                 "Meter": 10.0, "BPM": "150"}
        second = {"Type": "dance-single", "Difficulty": "Challenge",
                  "Meter": 13.0, "BPM": "150-180"}
        song = self._song(charts=[first, second])
        song["opened"] = second
        page.show(song, self._media())
        root.update()
        plain = app.tk.Label(root, font=theme.FONT_BODY)
        bold = app.tk.Label(root, font=theme.FONT_BODY_BOLD)
        grid = _chart_grid(page)
        for cell in grid[2].values():
            self.assertEqual(cell["font"], plain["font"])
        for cell in grid[3].values():
            self.assertEqual(cell["font"], bold["font"])

    def test_navigation_buttons_are_disabled_without_a_callback(self):
        root = self.make_root()
        page = self._page(root)
        page.show(self._song(), self._media())
        root.update()
        self.assertEqual(page._previous_button["state"], "disabled")
        self.assertEqual(page._next_button["state"], "disabled")

    def test_navigation_buttons_ask_the_callback_for_state_and_move(self):
        # Issue #263: the buttons ask the table where this song sits,
        # and move through the callback.
        root = self.make_root()
        navigate = Mock(return_value=(True, False))
        page = self._page(root, on_navigate=navigate)
        page.show(self._song(), self._media())
        root.update()
        self.assertEqual(page._previous_button["state"], "normal")
        self.assertEqual(page._next_button["state"], "disabled")
        navigate.assert_any_call("state")
        page._previous_button.invoke()
        navigate.assert_any_call("previous")

    def test_folder_button_state_follows_the_callback_and_the_folder(self):
        root = self.make_root()
        opened = Mock()
        folder = Path("/tmp/Songs/P/One")
        page = self._page(root, on_open_folder=opened)
        page.show(self._song(), self._media(folder=folder))
        root.update()
        self.assertEqual(page._folder_button["state"], "normal")
        self.assertEqual(page._folder_label["text"], str(folder))
        page._folder_button.invoke()
        opened.assert_called_once_with(folder)

        page.show(self._song(), self._media())
        root.update()
        self.assertEqual(page._folder_button["state"], "disabled")
        self.assertEqual(page._folder_label["text"], "Not in the known song folders")

        page_no_callback = self._page(root)
        page_no_callback.show(self._song(), self._media(folder=folder))
        root.update()
        self.assertEqual(page_no_callback._folder_button["state"], "disabled")

    def test_play_and_stop_are_disabled_without_a_player(self):
        # Without a player callback both stay disabled, even when the
        # song has music.
        root = self.make_root()
        page = self._page(root)
        page.show(self._song(), self._media(music=Path("song.ogg")))
        root.update()
        self.assertEqual(page._play_button["state"], "disabled")
        self.assertEqual(page._stop_button["state"], "disabled")

    @staticmethod
    def _pump(root, seconds=0.3):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            root.update()
            time.sleep(0.01)

    def test_play_starts_the_preview_and_stop_ends_it(self):
        root = self.make_root()
        on_play = Mock(return_value=15.0)
        on_stop = Mock()
        music = Path("song.ogg")
        page = self._page(root, on_play=on_play, on_stop=on_stop)
        page.show(self._song(), self._media(
            music=music, music_length=93.988,
            sample_start=64.58, sample_length=15.0))
        root.update()
        self.assertEqual(page._play_button["state"], "normal")
        page._play_button.invoke()
        on_play.assert_called_once_with(music, 64.58, 15.0)
        self.assertEqual(page._stop_button["state"], "normal")
        self.assertIsNotNone(page._stop_after_id)
        page._stop_button.invoke()
        on_stop.assert_called_once_with()
        self.assertEqual(page._stop_button["state"], "disabled")
        self.assertIsNone(page._stop_after_id)

    def test_play_that_cannot_start_leaves_stop_disabled(self):
        root = self.make_root()
        on_play = Mock(return_value=None)
        on_stop = Mock()
        page = self._page(root, on_play=on_play, on_stop=on_stop)
        page.show(self._song(), self._media(music=Path("song.ogg")))
        root.update()
        page._play_button.invoke()
        on_play.assert_called_once()
        on_stop.assert_not_called()
        self.assertEqual(page._stop_button["state"], "disabled")
        self.assertIsNone(page._stop_after_id)

    def test_play_without_music_stays_disabled(self):
        root = self.make_root()
        on_play = Mock(return_value=15.0)
        page = self._page(root, on_play=on_play, on_stop=Mock())
        page.show(self._song(), self._media())
        root.update()
        self.assertEqual(page._play_button["state"], "disabled")
        page._play_button.invoke()
        on_play.assert_not_called()

    def test_timer_stops_the_preview_when_the_window_elapses(self):
        root = self.make_root()
        on_play = Mock(return_value=0.05)
        on_stop = Mock()
        page = self._page(root, on_play=on_play, on_stop=on_stop)
        page.show(self._song(), self._media(music=Path("song.ogg")))
        root.update()
        page._play_button.invoke()
        self._pump(root)
        on_stop.assert_called_once_with()
        self.assertEqual(page._stop_button["state"], "disabled")
        self.assertIsNone(page._stop_after_id)

    def test_show_on_another_song_stops_the_playing_preview(self):
        # The old timer is cancelled, not just the audio: after the
        # show, pumping long enough for it to fire must not stop
        # anything a second time.
        root = self.make_root()
        on_play = Mock(return_value=0.05)
        on_stop = Mock()
        page = self._page(root, on_play=on_play, on_stop=on_stop)
        page.show(self._song(), self._media(music=Path("song.ogg")))
        root.update()
        page._play_button.invoke()
        page.show(self._song("Two"), self._media(music=Path("two.ogg")))
        root.update()
        self._pump(root)
        on_stop.assert_called_once_with()
        self.assertEqual(page._stop_button["state"], "disabled")
        self.assertIsNone(page._stop_after_id)

    def test_play_stop_play_again_runs_the_full_window(self):
        root = self.make_root()
        on_play = Mock(return_value=15.0)
        on_stop = Mock()
        page = self._page(root, on_play=on_play, on_stop=on_stop)
        page.show(self._song(), self._media(music=Path("song.ogg")))
        root.update()
        page._play_button.invoke()
        page._stop_button.invoke()
        page._play_button.invoke()
        self.assertEqual(on_play.call_count, 2)
        self.assertEqual(on_stop.call_count, 1)
        self.assertEqual(page._stop_button["state"], "normal")
        self.assertIsNotNone(page._stop_after_id)

    def test_close_stops_the_playing_preview(self):
        root = self.make_root()
        on_play = Mock(return_value=30.0)
        on_stop = Mock()
        page = self._page(root, on_play=on_play, on_stop=on_stop)
        page.show(self._song(), self._media(music=Path("song.ogg")))
        root.update()
        page._play_button.invoke()
        page.close()
        on_stop.assert_called_once_with()

    def test_show_refills_the_same_window_and_close_destroys_it(self):
        root = self.make_root()
        page = self._page(root)
        page.show(self._song(), self._media())
        root.update()
        window = page.window
        page.show(self._song("Two"), self._media())
        root.update()
        self.assertIs(page.window, window)
        self.assertEqual(page._title_label["text"], "Two")
        page.close()
        self.assertIsNone(page.window)
        # A plain close records nothing (Proposal 0013, the refinement):
        # the window was never moved or resized, so there is no geometry
        # to remember for the next open.
        self.assertIsNone(page._placement.saved_geometry)
        page.show(self._song(), self._media())
        root.update()
        self.assertIsNotNone(page.window)
        self.assertIsNot(page.window, window)

    # Proposal 0013: the window opens at the height its song needs, and
    # the chart list scrolls when the song has more charts than fit.
    # Content sizing only runs on a first open (no saved geometry), so
    # each measurement below uses a fresh page.

    @staticmethod
    def _many_charts(n):
        return [{"Type": "dance-single", "Difficulty": "Hard",
                 "Meter": 10.0, "BPM": "150", "Score": ""}
                for _ in range(n)]

    def _assert_buttons_visible(self, page):
        # winfo_y() is relative to the button row, not the window, so it
        # cannot tell whether the row is inside the window (issue #220);
        # root coordinates can. A button that pack gave no space to is
        # unmapped, so that is asserted first.
        window = page.window
        window_top = window.winfo_rooty()
        window_height = window.winfo_height()
        for button in (page._play_button, page._stop_button,
                       page._folder_button):
            self.assertTrue(button.winfo_ismapped())
            self.assertLessEqual(
                button.winfo_rooty() - window_top
                + button.winfo_height(),
                window_height)

    def test_a_one_chart_song_opens_shorter_than_a_sixteen_chart_song(self):
        root = self.make_root()
        one = self._page(root)
        one.show(self._song(charts=self._many_charts(1)), self._media())
        root.update()
        short = one.window.winfo_height()
        self.assertLess(short, 1000)
        self._assert_buttons_visible(one)
        one.close()
        many = self._page(root)
        many.show(self._song(charts=self._many_charts(16)), self._media())
        root.update()
        tall = many.window.winfo_height()
        self.assertGreater(tall, short)
        self.assertLessEqual(tall, root.winfo_screenheight())
        self._assert_buttons_visible(many)

    def test_a_fitting_list_shows_no_scrollbar(self):
        root = self.make_root()
        page = self._page(root)
        page.show(self._song(), self._media())
        root.update()
        self.assertFalse(page._charts_scrollbar.winfo_ismapped())
        self.assertEqual(page._charts_canvas.yview(), (0.0, 1.0))

    def test_a_fifty_chart_song_opens_no_taller_than_the_screen_and_scrolls(self):
        root = self.make_root()
        page = self._page(root)
        page.show(self._song(charts=self._many_charts(50)), self._media())
        root.update()
        self.assertLessEqual(page.window.winfo_height(),
                             root.winfo_screenheight())
        self.assertTrue(page._charts_scrollbar.winfo_ismapped())
        self.assertLess(page._charts_canvas.yview()[1], 1.0)
        region = page._charts_canvas.cget("scrollregion")
        self.assertGreater(int(region.split()[3]),
                           page._charts_canvas.winfo_height())
        self._assert_buttons_visible(page)

    def test_the_mousewheel_scrolls_an_overflowing_list(self):
        # Two hundred charts (issue #344): rows can be as short as
        # 17 px, so fifty charts leave only 119 px of overflow and
        # the two wheel events already reach the bottom before the
        # Button-5 event runs.
        root = self.make_root()
        page = self._page(root)
        page.show(self._song(charts=self._many_charts(200)), self._media())
        root.update()
        self.assertNotEqual(page._charts_canvas.bind("<MouseWheel>"), "")
        page._charts_canvas.event_generate("<MouseWheel>", delta=-120,
                                           when="now")
        root.update()
        self.assertGreater(page._charts_canvas.yview()[0], 0.0)
        before = page._charts_canvas.yview()[0]
        page._charts_canvas.event_generate("<MouseWheel>", delta=-120,
                                           when="now")
        root.update()
        self.assertGreater(page._charts_canvas.yview()[0], before)
        # The X11 wheel events are bound too, for older Tk on X11,
        # where a real wheel sends Button-4/Button-5 instead of
        # MouseWheel; those buttons do not exist on Windows, so the
        # event is only generated there. Under Tk 9 a generated
        # <Button-5> is renumbered to button 9, which nothing is
        # bound to (issue #344), and a real wheel notch reaches the
        # app as <MouseWheel>, so the event is only generated below
        # Tk 9. The bindings stay: they are for older Tk on X11.
        if (sys.platform != "win32"
                and float(root.tk.call("info", "tclversion")) < 9):
            before = page._charts_canvas.yview()[0]
            page._charts_canvas.event_generate("<Button-5>", when="now")
            root.update()
            self.assertGreater(page._charts_canvas.yview()[0], before)

    def test_a_first_open_is_centered_and_placed_on_screen(self):
        # The first open has no saved place, so the placement centers the
        # window over the main window (Proposal 0016) and clamps it onto
        # the screen; the window manager does not choose the position.
        root = self.make_root()
        page = self._page(root)
        page.show(self._song(), self._media())
        root.update()
        self.assertTrue(page.window.winfo_ismapped())
        self.assertGreaterEqual(page.window.winfo_x(), 0)
        self.assertGreaterEqual(page.window.winfo_y(), 0)
        self.assertLessEqual(
            page.window.winfo_y() + page.window.winfo_height(),
            root.winfo_screenheight())

    def test_a_resize_in_the_session_is_remembered_for_the_next_open(self):
        # Once the owner resizes the window, the saved geometry wins for
        # later opens (Proposal 0013, the refinement), and the scrollbar
        # covers a taller song. Sixty charts need more height than the
        # resized window even without images, so the list must scroll:
        # rows can be as short as 17 px (issue #344), where thirty
        # charts fit inside the window and no scrollbar appears.
        root = self.make_root()
        page = self._page(root)
        page.show(self._song(charts=self._many_charts(1)), self._media())
        root.update()
        page.window.geometry("760x800")
        root.update()
        # The window manager may clamp the resize to the screen (on the
        # Windows runner the screen is 768 tall, so 800 becomes 749), so
        # the test records the height the window actually reached and
        # asserts the reopen matches that, not the requested 800.
        resized = page.window.winfo_height()
        page.close()
        page.show(self._song(charts=self._many_charts(60)), self._media())
        root.update()
        # A saved height taller than the usable screen is capped at the work
        # area less the window frame (Proposal 0016, rule 1), so on a small
        # screen, such as the Windows runner's 768 px one, the reopen is
        # shorter than the resized window the window manager allowed.
        work = (geometry.work_area_of(root.winfo_id())
                or (0, 0, root.winfo_screenwidth(), root.winfo_screenheight()))
        cap = (work[3] - work[1]) - geometry.scale_pixels(geometry.WINDOW_FRAME[1], 1.0)
        self.assertEqual(page.window.winfo_height(), min(resized, cap))
        self.assertTrue(page._charts_scrollbar.winfo_ismapped())
        self.assertEqual(len(_chart_grid(page)), 62)

    def test_buttons_stay_visible_after_a_short_resize(self):
        # Issue #220: after a manual resize to a short height, a song
        # with more charts reopened at the saved height with the buttons
        # cut off — pack gave the button row (packed last) no space. The
        # row is now packed first at the bottom, so it keeps its space
        # and the chart list absorbs the shortfall. The large images make
        # the fixed top part taller than the window's minimum height, so
        # the short resize reproduces the bug; without them the minimum
        # size alone would keep the buttons in view.
        root = self.make_root()
        fixtures = Path(__file__).parent / "fixtures"
        media = self._media(
            banner=fixtures / "song_banner_large.png",
            background=fixtures / "song_background_large.png",
            jacket=fixtures / "song_jacket_large.png")
        page = self._page(root)
        page.show(self._song(charts=self._many_charts(1)), media)
        root.update()
        page.window.geometry("760x420")
        root.update()
        # The window manager may clamp the resize, so the test records
        # the height the window actually reached, as the resize test
        # above does.
        resized = page.window.winfo_height()
        page.close()
        page.show(self._song(charts=self._many_charts(16)), media)
        root.update()
        self.assertEqual(page.window.winfo_height(), resized)
        self._assert_buttons_visible(page)

    def test_a_plain_close_does_not_pin_the_size(self):
        # The refinement (Proposal 0013): closing the page without
        # moving or resizing it records nothing, so the next song sizes
        # to itself instead of reusing the first song's height.
        root = self.make_root()
        page = self._page(root)
        page.show(self._song(charts=self._many_charts(1)), self._media())
        root.update()
        short = page.window.winfo_height()
        page.close()
        self.assertIsNone(page._placement.saved_geometry)
        page.show(self._song(charts=self._many_charts(16)), self._media())
        root.update()
        self.assertGreater(page.window.winfo_height(), short)
        self.assertFalse(page._charts_scrollbar.winfo_ismapped())

    def test_a_drag_is_remembered_as_a_position_for_the_next_open(self):
        # A move without a resize is a deliberate change, but only of the
        # position (Proposal 0016, D4 B): the next song still sizes itself.
        root = self.make_root()
        page = self._page(root)
        page.show(self._song(charts=self._many_charts(1)), self._media())
        root.update()
        short = page.window.winfo_height()
        page.window.geometry(f"760x{short}+100+100")
        root.update()
        page.close()
        self.assertEqual(page._placement.saved_geometry, "+100+100")
        page.show(self._song(charts=self._many_charts(16)), self._media())
        root.update()
        self.assertEqual(page.window.winfo_x(), 100)
        self.assertGreater(page.window.winfo_height(), short)
        # A taller song is shifted up if it would run past the work area, as
        # on a short screen such as the Windows runner's 768 px one.
        work = (geometry.work_area_of(root.winfo_id())
                or (0, 0, root.winfo_screenwidth(), root.winfo_screenheight()))
        frame = geometry.scale_pixels(geometry.WINDOW_FRAME[1], 1.0)
        self.assertEqual(
            page.window.winfo_y(),
            max(work[1], min(100, work[3] - (page.window.winfo_height() + frame))))
        self.assertFalse(page._charts_scrollbar.winfo_ismapped())
        # Closing that shifted page untouched keeps the place the owner chose.
        page.close()
        self.assertEqual(page._placement.saved_geometry, "+100+100")


if __name__ == "__main__":
    unittest.main()


class LiveProfileSelectorTests(unittest.TestCase):
    """The profile selector, live (proposal 0027, D3 and §6): a real
    window, a real two-profile library, real loads and switches."""

    STATS_A = (
        "<Stats><SongScores><Song Dir='Songs/Pack/Song'>"
        "<Steps StepsType='dance-single' Difficulty='Hard'>"
        "<HighScoreList><NumTimesPlayed>7</NumTimesPlayed><LastPlayed>2026-02-01</LastPlayed>"
        "<HighScore><PercentDP>0.95</PercentDP><Score>900000</Score>"
        "<Grade>Tier01</Grade></HighScore>"
        "</HighScoreList></Steps>"
        "</Song></SongScores></Stats>")
    STATS_B = (
        "<Stats><SongScores><Song Dir='Songs/Pack/Song'>"
        "<Steps StepsType='dance-single' Difficulty='Hard'>"
        "<HighScoreList><NumTimesPlayed>8</NumTimesPlayed><LastPlayed>2026-02-02</LastPlayed>"
        "<HighScore><PercentDP>0.975</PercentDP><Score>975000</Score>"
        "<Grade>Tier02</Grade></HighScore>"
        "</HighScoreList></Steps>"
        "</Song></SongScores></Stats>")

    def make_root(self):
        if app.tk is None:
            self.skipTest("Tkinter is not installed")
        try:
            root = app.tk.Tk()
        except app.tk.TclError:
            self.skipTest("No display available for Tk")
        self.addCleanup(root.destroy)
        return root

    def make_library(self, directory):
        """A Cache with one song and three profiles under one Save tree:
        Alice and Alicia share a DisplayName (so the selector must
        disambiguate), Bob is the switch target."""
        root = Path(directory)
        save = root / "Save"
        self.profile_a = save / "LocalProfiles" / "Alice"
        self.profile_b = save / "LocalProfiles" / "Bob"
        self.profile_c = save / "LocalProfiles" / "Alicia"
        for profile in (self.profile_a, self.profile_b, self.profile_c):
            profile.mkdir(parents=True)
        self.stats_a = self.profile_a / "Stats.xml"
        self.stats_b = self.profile_b / "Stats.xml"
        self.stats_c = self.profile_c / "Stats.xml"
        self.stats_a.write_text(self.STATS_A, encoding="utf-8")
        self.stats_b.write_text(self.STATS_B, encoding="utf-8")
        self.stats_c.write_text(self.STATS_A, encoding="utf-8")
        (self.profile_a / "Editable.ini").write_text(
            "[Editable]\nDisplayName=Alice\n", encoding="utf-8")
        (self.profile_b / "Editable.ini").write_text(
            "[Editable]\nDisplayName=Bob\n", encoding="utf-8")
        (self.profile_c / "Editable.ini").write_text(
            "[Editable]\nDisplayName=Alice\n", encoding="utf-8")
        (self.profile_a / "favorites.txt").write_text("Pack/Song\n", encoding="utf-8")
        (self.profile_b / "favorites.txt").write_text("Pack/Song\n", encoding="utf-8")
        self.cache_dir = root / "Cache"
        self.cache_dir.mkdir()
        (self.cache_dir / "song.cache").write_text(
            "#TITLE:Song;\n"
            "#SONGFILENAME:Songs/Pack/Song/audio.ogg;\n"
            "#NOTEDATA:;\n"
            "#STEPSTYPE:dance-single;\n"
            "#DIFFICULTY:Hard;\n"
            "#METER:10;\n",
            encoding="utf-8")
        return self.cache_dir, self.stats_a

    def make_app(self, root, directory, stats_file=None):
        cache_dir, default_stats = self.make_library(directory)
        settings_path = Path(directory) / "settings.json"
        settings_path.write_text(json.dumps({
            "cache_dir": str(cache_dir),
            "stats_file": str(stats_file or default_stats)}), encoding="utf-8")
        patcher = patch.object(
            app.LibraryApp, "_settings_file_path", staticmethod(lambda: settings_path))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.settings_path = settings_path
        return app.LibraryApp(root)

    def pump_until(self, root, predicate, timeout=10):
        deadline = time.monotonic() + timeout
        while not predicate() and time.monotonic() < deadline:
            root.update()
            time.sleep(0.02)
        self.assertTrue(predicate(), "timed out waiting for the app to settle")

    def load_library(self, root, application):
        application.load_data()
        self.pump_until(
            root, lambda: len(application._table.tree.get_children()) >= 1)

    def test_selector_is_in_the_top_row_not_the_filter_bar(self):
        root = self.make_root()
        with tempfile.TemporaryDirectory() as directory:
            application = self.make_app(root, directory)
            combo = application._profile_combo
            # Not one of the filter dropdowns, and not in their frame.
            self.assertIsNot(combo, application.pack_filter.button)
            self.assertIsNot(combo, application.type_filter.button)
            self.assertIsNot(combo, application.diff_filter.button)
            self.assertNotEqual(combo.master,
                               application.pack_filter.button.master)
            # Pack order in the top row: title, then the selector, then
            # the status label.
            kids = list(combo.master.winfo_children())
            title = next(kid for kid in kids
                         if kid.winfo_class() == "Label"
                         and kid.cget("text") == app.APP_NAME)
            status = next(kid for kid in kids
                          if kid.winfo_class() == "Label"
                          and str(kid.cget("textvariable")) == str(application.status))
            self.assertLess(kids.index(title), kids.index(combo))
            self.assertLess(kids.index(combo), kids.index(status))

    def test_selector_shows_the_loaded_profile_after_a_load(self):
        root = self.make_root()
        with tempfile.TemporaryDirectory() as directory:
            application = self.make_app(root, directory)
            self.load_library(root, application)
            # Alicia shares Alice's DisplayName, so the selector
            # disambiguates the two by folder.
            self.assertEqual(list(application._profile_combo.cget("values")),
                             ["Alice (Alice)", "Alice (Alicia)", "Bob"])
            self.assertEqual(application.profile_var.get(), "Alice (Alice)")
            self.assertEqual(application._loader.rows[0]["Best %"], 95.0)

    def test_set_choices_does_not_reset_the_selector_on_a_load(self):
        root = self.make_root()
        with tempfile.TemporaryDirectory() as directory:
            application = self.make_app(root, directory)
            self.load_library(root, application)
            self.assertEqual(application.profile_var.get(), "Alice (Alice)")
            # A second load (fresh rows, fresh choices) still shows Alice.
            application.load_data()
            self.pump_until(
                root, lambda: "Snapshot refreshed" in application.status.get())
            self.assertEqual(application.profile_var.get(), "Alice (Alice)")

    def test_open_time_refresh_shows_a_profile_created_after_startup(self):
        root = self.make_root()
        with tempfile.TemporaryDirectory() as directory:
            application = self.make_app(root, directory)
            self.load_library(root, application)
            dave = Path(directory) / "Save" / "LocalProfiles" / "Dave"
            dave.mkdir(parents=True)
            (dave / "Stats.xml").write_text(self.STATS_B, encoding="utf-8")
            (dave / "Editable.ini").write_text(
                "[Editable]\nDisplayName=Dave\n", encoding="utf-8")
            # The postcommand runs when the dropdown opens: invoke it
            # the way Tk does, through its registered command.
            postcommand = application._profile_combo.cget("postcommand")
            self.assertTrue(postcommand)
            root.tk.call(postcommand)
            self.assertIn("Dave", application._profile_combo.cget("values"))
            # ...and the active selection is preserved, not reset.
            self.assertEqual(application.profile_var.get(), "Alice (Alice)")

    def test_outside_save_case_keeps_the_current_stats_file_displayed(self):
        root = self.make_root()
        with tempfile.TemporaryDirectory() as directory:
            outside = Path(directory) / "Elsewhere" / "Stats.xml"
            outside.parent.mkdir()
            outside.write_text(self.STATS_A, encoding="utf-8")
            application = self.make_app(root, directory, stats_file=outside)
            self.load_library(root, application)
            # The stats file sits outside Save: its own display (the
            # parent folder's name) is shown, though it is not a choice,
            # and discovery manufactures no selectable path for it.
            self.assertEqual(application.profile_var.get(), "Elsewhere")
            self.assertEqual(list(application._profile_combo.cget("values")), [])
            self.assertNotIn(
                "Elsewhere", application._profile_combo.cget("values"))

    def test_selecting_a_profile_starts_a_switch_not_a_settings_save(self):
        root = self.make_root()
        with tempfile.TemporaryDirectory() as directory:
            application = self.make_app(root, directory)
            self.load_library(root, application)
            application.profile_var.set("Bob")
            application._profile_combo.event_generate("<<ComboboxSelected>>")
            self.pump_until(
                root, lambda: application.stats_var.get() == str(self.stats_b))
            self.assertEqual(application._loader.rows[0]["Best %"], 97.5)
            self.assertEqual(application.profile_var.get(), "Bob")
            self.assertIn("Scores synced", application.status.get())
            saved = json.loads(self.settings_path.read_text(encoding="utf-8"))
            self.assertEqual(saved["stats_file"], str(self.stats_b))

    def test_a_failed_settings_save_stays_visible_after_a_switch(self):
        # The real failing settings callback (not the mocked one the
        # loader tests use): the settings store cannot write, so the
        # switch completes but settings.json still points at the old
        # profile — the next start would discard the new snapshot.
        # The final status must still carry the settings error, since
        # the delivery's success message would otherwise overwrite it.
        root = self.make_root()
        with tempfile.TemporaryDirectory() as directory:
            application = self.make_app(root, directory)
            self.load_library(root, application)
            with patch.object(application._settings_store, "save",
                              side_effect=OSError("disk full")):
                application.profile_var.set("Bob")
                application._profile_combo.event_generate("<<ComboboxSelected>>")
                self.pump_until(
                    root, lambda: "Could not save settings" in application.status.get())
            self.assertEqual(application.profile_var.get(), "Bob")
            self.assertEqual(application.stats_var.get(), str(self.stats_b))
            self.assertEqual(application._loader.rows[0]["Best %"], 97.5)
            self.assertIn("Scores synced", application.status.get())
            self.assertIn("Could not save settings: disk full",
                          application.status.get())
            self.assertIn("The next start will need a Load / refresh, "
                          "and will use the previous profile.",
                          application.status.get())
            # The final line ends with exactly one period: the appended
            # sentences carry none of their own, and the delivery adds
            # the one that terminates the line (Claude's re-review).
            self.assertTrue(application.status.get().endswith(
                "previous profile."))
            self.assertFalse(application.status.get().endswith(".."))

    def test_a_failed_settings_save_leaves_a_snapshot_the_next_start_will_not_restore(self):
        # The failed save's consequence, end to end: the snapshot
        # names the new profile while settings.json still points at
        # the old one, so a fresh start cannot restore it — the
        # snapshot read returns paths_mismatch, the table stays
        # empty, and only a Load / refresh loads the previous
        # profile (GPT-6's re-review of PR #358).
        root = self.make_root()
        with tempfile.TemporaryDirectory() as directory:
            application = self.make_app(root, directory)
            self.load_library(root, application)
            with patch.object(application._settings_store, "save",
                              side_effect=OSError("disk full")):
                application.profile_var.set("Bob")
                application._profile_combo.event_generate("<<ComboboxSelected>>")
                self.pump_until(
                    root, lambda: "Could not save settings" in application.status.get())
            # settings.json on disk still points at the old profile ...
            saved = json.loads(self.settings_path.read_text(encoding="utf-8"))
            self.assertEqual(saved["stats_file"], str(self.stats_a))

            # ... while the snapshot names the new one.
            result = application._snapshot_store.read(
                str(self.cache_dir), str(self.stats_a))
            self.assertFalse(result.loaded)
            self.assertEqual(result.reason, "paths_mismatch")
            # A fresh start on the same directory cannot restore it:
            # the deferred startup restore leaves the table empty and
            # asks for a Load / refresh. Build the fresh app directly
            # — make_app would rebuild the fixture (and fail on the
            # existing profile folders), and must not rewrite
            # settings.json, since the on-disk file is the point: the
            # first make_app's _settings_file_path patch is still
            # active, so this reads the same settings file.
            root2 = self.make_root()
            fresh = app.LibraryApp(root2)
            self.pump_until(
                root2, lambda: "different data paths" in fresh.status.get())
            self.assertEqual(len(fresh._table.tree.get_children()), 0)
            self.assertIn("Click Load / refresh to rebuild it",
                          fresh.status.get())
            # ... and a Load / refresh loads the previous profile.
            fresh.load_data()
            self.pump_until(
                root2, lambda: len(fresh._table.tree.get_children()) >= 1)
            self.assertEqual(fresh._loader.rows[0]["Best %"], 95.0)
            self.assertEqual(fresh.profile_var.get(), "Alice (Alice)")

    def test_mouse_wheel_over_the_selector_does_not_start_a_switch(self):
        root = self.make_root()
        with tempfile.TemporaryDirectory() as directory:
            application = self.make_app(root, directory)
            self.load_library(root, application)
            application._profile_combo.focus_set()
            root.update()
            for delta in (120, -120):
                application._profile_combo.event_generate(
                    "<MouseWheel>", delta=delta)
                root.update()
            self.assertEqual(application.profile_var.get(), "Alice (Alice)")
            self.assertEqual(application.stats_var.get(), str(self.stats_a))
            self.assertFalse(application._loader._switch_in_flight)
            self.assertNotIn("Scores synced", application.status.get())

    def test_reselecting_the_loaded_profile_is_a_no_op(self):
        root = self.make_root()
        with tempfile.TemporaryDirectory() as directory:
            application = self.make_app(root, directory)
            self.load_library(root, application)
            status_before = application.status.get()
            application.profile_var.set("Alice (Alice)")
            application._profile_combo.event_generate("<<ComboboxSelected>>")
            root.update()
            time.sleep(0.2)
            root.update()
            self.assertEqual(application.stats_var.get(), str(self.stats_a))
            self.assertFalse(application._loader._switch_in_flight)
            self.assertEqual(application.status.get(), status_before)
            self.assertEqual(application.profile_var.get(), "Alice (Alice)")

    def test_data_paths_edited_without_load_leaves_the_selector_on_the_loaded_profile(self):
        root = self.make_root()
        with tempfile.TemporaryDirectory() as directory:
            application = self.make_app(root, directory)
            self.load_library(root, application)
            # The Data paths dialog changed the selected file, but no
            # Load followed: the selector is anchored to the loaded
            # profile, not the selected path.
            application.stats_var.set(str(self.stats_b))
            application._refresh_profile_selector()
            self.assertEqual(application.profile_var.get(), "Alice (Alice)")
            self.assertEqual(list(application._profile_combo.cget("values")),
                             ["Alice (Alice)", "Alice (Alicia)", "Bob"])

    def test_data_paths_at_a_second_save_tree_leaves_the_selector_on_the_loaded_profile(self):
        # §6's A-loaded/B-browsed case: A is loaded under Save tree A,
        # Data paths are pointed at a Stats.xml under a second Save
        # tree B without Load, and the selector still lists only A's
        # profiles — discovering from the browsed path would list B's
        # instead. This lives here, not in test_library_sources.py:
        # pure sources cannot see loaded_source_paths, so only a live
        # selector can pin the anchor.
        root = self.make_root()
        with tempfile.TemporaryDirectory() as directory:
            application = self.make_app(root, directory)
            self.load_library(root, application)
            # A second install's Save tree, with its own profile.
            other_save = Path(directory) / "OtherInstall" / "Save"
            zed = other_save / "LocalProfiles" / "Zed"
            zed.mkdir(parents=True)
            (zed / "Stats.xml").write_text(self.STATS_B, encoding="utf-8")
            (zed / "Editable.ini").write_text(
                "[Editable]\nDisplayName=Zed\n", encoding="utf-8")
            application.stats_var.set(str(zed / "Stats.xml"))
            application._refresh_profile_selector()
            self.assertEqual(application.profile_var.get(), "Alice (Alice)")
            self.assertEqual(list(application._profile_combo.cget("values")),
                             ["Alice (Alice)", "Alice (Alicia)", "Bob"])
            # Resolving a chosen folder still builds under A's Save.
            self.assertEqual(
                sources.profile_stats_path(application._profile_anchor(), "Bob"),
                self.stats_b)

    def test_selector_follows_the_loaded_profile_after_an_ordinary_load(self):
        root = self.make_root()
        with tempfile.TemporaryDirectory() as directory:
            application = self.make_app(root, directory)
            self.load_library(root, application)
            application.stats_var.set(str(self.stats_b))
            application.load_data()
            self.pump_until(
                root, lambda: application.profile_var.get() == "Bob")
            self.assertEqual(application._loader.rows[0]["Best %"], 97.5)

    def test_worker_failure_reverts_the_selector_to_the_loaded_profile(self):
        root = self.make_root()
        with tempfile.TemporaryDirectory() as directory:
            application = self.make_app(root, directory)
            self.load_library(root, application)
            # Bob's file is malformed: the switch fails in the worker,
            # and the delivery reverts the selector to the loaded profile.
            self.stats_b.write_text("<Stats><SongScores>", encoding="utf-8")
            with patch("itgmania_library.library_loader.messagebox"):
                application.profile_var.set("Bob")
                application._profile_combo.event_generate("<<ComboboxSelected>>")
                self.pump_until(
                    root, lambda: "Could not sync scores." in application.status.get())
            self.assertEqual(application.profile_var.get(), "Alice (Alice)")
            self.assertEqual(application.stats_var.get(), str(self.stats_a))
            self.assertEqual(application._loader.rows[0]["Best %"], 95.0)

    def test_deleted_target_opens_the_dialog_and_the_selector_is_unchanged(self):
        root = self.make_root()
        with tempfile.TemporaryDirectory() as directory:
            application = self.make_app(root, directory)
            self.load_library(root, application)
            self.stats_b.unlink()
            with patch.object(application._data_paths_dialog, "open") as mock_open:
                application.profile_var.set("Bob")
                application._profile_combo.event_generate("<<ComboboxSelected>>")
                root.update()
            mock_open.assert_called_once()
            self.assertEqual(application.profile_var.get(), "Alice (Alice)")
            self.assertEqual(application.stats_var.get(), str(self.stats_a))
            self.assertFalse(application._loader._switch_in_flight)
            saved = json.loads(self.settings_path.read_text(encoding="utf-8"))
            self.assertEqual(saved["stats_file"], str(self.stats_a))
class CoursesDirShellTests(unittest.TestCase):
    """Proposal 0040 stage 1: the courses_dir setting's seeding,
    saving, and the shell's provider wiring."""

    def make_instance(self, courses="", cache="", install=""):
        instance = object.__new__(app.LibraryApp)
        instance.courses_var = Mock(get=Mock(return_value=courses))
        instance.cache_var = Mock(get=Mock(return_value=cache))
        instance.install_songs_var = Mock(
            get=Mock(return_value=install))
        return instance

    def test_courses_var_seeded_from_settings(self):
        for saved, expected in (
                ({"courses_dir": "/my/courses"}, "/my/courses"),
                ({}, "")):
            with self.subTest(saved=saved):
                instance = object.__new__(app.LibraryApp)
                instance.saved_settings = saved
                fake_tk = Mock()
                fake_tk.StringVar.side_effect = (
                    lambda value="": Mock(
                        get=Mock(return_value=value)))
                fake_tk.BooleanVar.side_effect = (
                    lambda value=False: Mock(
                        get=Mock(return_value=value)))
                with patch.object(app, "tk", fake_tk):
                    instance._init_variables()
                self.assertEqual(
                    instance.courses_var.get(), expected)

    def test_save_settings_writes_courses_dir(self):
        with tempfile.TemporaryDirectory() as directory:
            settings_path = Path(directory) / "settings.json"
            instance = self.make_instance(courses="/my/courses")
            instance.stats_var = Mock(
                get=Mock(return_value="/stats.xml"))
            instance.column_visibility = {
                col: Mock(get=Mock(return_value=True))
                for col in app.HEADERS}
            instance._table = _mock_table()
            instance.show_distribution_panel = Mock(
                get=Mock(return_value=False))
            instance.distribution_metric = Mock(
                get=Mock(return_value="Meter"))
            instance._filter = Mock(
                pack_picks=Mock(return_value=frozenset()),
                type_picks=Mock(return_value=frozenset()),
                difficulty_picks=Mock(return_value=frozenset()),
                playlist_picks=Mock(return_value=frozenset()))
            instance.course_geometry = None
            instance.advanced_search_geometry = None
            instance.song_page_geometry = None
            instance._settings_store = stores.SettingsStore(
                settings_path)
            instance._settings_store.load()
            instance._save_settings()
            saved = json.loads(
                settings_path.read_text(encoding="utf-8"))
        self.assertEqual(saved["courses_dir"], "/my/courses")

    def test_provider_derives_from_cache_before_install(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            cache_dir = base / "user" / "Cache" / "Songs"
            cache_dir.mkdir(parents=True)
            user_courses = base / "user" / "Courses"
            user_courses.mkdir()
            install_root = base / "install"
            (install_root / "Courses").mkdir(parents=True)
            instance = self.make_instance(cache=str(cache_dir))
            with patch.object(
                    app, "find_install_songs_dir",
                    return_value=(install_root / "Songs",
                                  install_root)):
                self.assertEqual(
                    instance._courses_dir_provider(),
                    (str(user_courses), "cache"))

    def test_provider_uses_the_provenance_install_root(self):
        with tempfile.TemporaryDirectory() as directory:
            install_root = Path(directory) / "install"
            (install_root / "Courses").mkdir(parents=True)
            instance = self.make_instance(
                install=str(install_root / "Songs"))
            with patch.object(
                    app, "find_install_songs_dir",
                    return_value=(install_root / "Songs",
                                  install_root)) as find:
                self.assertEqual(
                    instance._courses_dir_provider(),
                    (str(install_root / "Courses"), "install"))
            find.assert_called_once_with(
                str(install_root / "Songs"))

    def test_provider_setting_wins_and_nothing_found(self):
        instance = self.make_instance(courses="/chosen/courses")
        with patch.object(
                app, "find_install_songs_dir",
                return_value=(None, None)):
            self.assertEqual(
                instance._courses_dir_provider(),
                ("/chosen/courses", "setting"))
            instance.courses_var.get.return_value = ""
            self.assertEqual(
                instance._courses_dir_provider(), (None, None))
