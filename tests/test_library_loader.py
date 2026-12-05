"""Tests for the LibraryLoader component (proposal 0009 Step 4).

The load/sync engine moved out of LibraryApp into library_loader.py; the
tests that call the engine's methods directly live here (headless). The live
load-progress tests stay in tests/test_library_librarian.py.
"""
import json
import os
import queue
import shutil
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures.process import BrokenProcessPool
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

from itgmania_library import library_sources as sources
from itgmania_library import library_stores as stores
from itgmania_library import library_loader as loader
from itgmania_library import library_table as table_module
from itgmania_library import library_librarian as app
from itgmania_library.library_table import LibraryTable
from itgmania_library import data_paths_dialog as dialog


class _StubStatus:
    """A status line without a window: a str behind get/set, like StringVar."""

    def __init__(self, value=""):
        self._value = value

    def get(self):
        return self._value

    def set(self, value):
        self._value = value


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


def _mock_table(column_width=100):
    """A Mock table whose layout_state reports the given layout.

    The table owns column order, widths, and sort keys now, so the
    save tests use this instead of setting them on the app; the
    returned dict is mutable, so a test can mutate it in place and
    the next save must carry the change.
    """
    table = Mock()
    table.layout_state.return_value = {
        "column_order": list(app.HEADERS),
        "column_widths": {col: column_width for col in app.HEADERS},
        "sort_keys": [["Pack", False]]}
    return table


class LibrarySnapshotTests(unittest.TestCase):
    @staticmethod
    def make_app(settings_path, cache_dir, stats_file):
        instance = object.__new__(loader.LibraryLoader)
        instance.settings_path = settings_path
        instance.cache_var = Mock()
        instance.cache_var.get.return_value = str(cache_dir)
        instance.stats_var = Mock()
        instance.stats_var.get.return_value = str(stats_file)
        instance.status = Mock()
        instance.on_nothing_loaded = Mock()
        instance._loaded = Mock()
        # The snapshot store the delegate reads through (proposal 0008):
        # the path is derived from the settings path, as in __init__
        # (library_cache_path was a LibraryApp property; here it is a
        # plain attribute on the loader instance).
        instance.library_cache_path = settings_path.with_name("library_cache.json")
        instance.snapshot_store = stores.SnapshotStore(
            instance.library_cache_path, app.HEADERS, stores.LIBRARY_CACHE_SCHEMA_VERSION)
        return instance

    @staticmethod
    def sample_row():
        return {key: "" for key in (*app.HEADERS, "Course path")}

    def test_snapshot_round_trip_preserves_loaded_fields(self):
        # One delegate test pins the complete positional mapping from the
        # snapshot into _loaded: every field gets a distinct value, so a
        # swap in the delegate's argument order fails.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cache_dir = root / "Cache" / "Songs"
            stats_file = root / "Stats.xml"
            instance = self.make_app(root / "settings.json", cache_dir, stats_file)
            rows = [self.sample_row()]
            instance.snapshot_store.write(cache_dir, stats_file, rows, 2, 1, 3, True, skipped_blocks=4)

            instance.load_cached_data()

        instance._loaded.assert_called_once()
        args, kwargs = instance._loaded.call_args
        # _loaded's positional args: rows, files, skipped_files,
        # files_without_charts, skipped_blocks, nested_song_tree.
        self.assertEqual(args, (rows, 2, 1, 3, 4, True))

    def test_snapshot_restores_when_source_paths_match(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cache_dir = root / "Cache" / "Songs"
            stats_file = root / "Stats.xml"
            instance = self.make_app(root / "settings.json", cache_dir, stats_file)
            rows = [self.sample_row()]
            instance.snapshot_store.write(cache_dir, stats_file, rows, 1, 0, 0, False)

            instance.load_cached_data()

        instance._loaded.assert_called_once()
        args, kwargs = instance._loaded.call_args
        self.assertEqual(args[0], rows)
        self.assertTrue(kwargs["from_cache"])
        self.assertEqual(kwargs["source_paths"], (str(cache_dir), str(stats_file)))

    def test_snapshot_restores_but_notes_a_moved_cache_folder(self):
        # The snapshot restores on a string match only, so a moved folder is
        # invisible until the next refresh fails; the status line must say so.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cache_dir = root / "Cache" / "Songs"
            stats_file = root / "Stats.xml"
            stats_file.write_text("<Stats/>")
            cache_dir.mkdir(parents=True)
            instance = self.make_app(root / "settings.json", cache_dir, stats_file)
            instance.snapshot_store.write(cache_dir, stats_file, [self.sample_row()], 1, 0, 0, False)
            shutil.rmtree(root / "Cache")
            instance.status = _StubStatus(
                "Showing saved library snapshot · 1 charts · last refreshed 2026-11-10 08:00.")

            instance.load_cached_data()
            instance.load_cached_data()  # a second restore must not duplicate the note

            instance._loaded.assert_called()
            self.assertTrue(instance.status.get().startswith("Showing saved library snapshot"))
            self.assertEqual(instance.status.get().count("no longer exists"), 1)
            self.assertIn("The saved cache folder no longer exists.", instance.status.get())
            self.assertIn("Choose File → Data paths…, then Load / refresh.", instance.status.get())

    def test_snapshot_restores_but_notes_a_moved_stats_file(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cache_dir = root / "Cache" / "Songs"
            stats_file = root / "Stats.xml"
            cache_dir.mkdir(parents=True)
            stats_file.write_text("<Stats/>")
            instance = self.make_app(root / "settings.json", cache_dir, stats_file)
            instance.snapshot_store.write(cache_dir, stats_file, [self.sample_row()], 1, 0, 0, False)
            stats_file.unlink()
            instance.status = _StubStatus(
                "Showing saved library snapshot · 1 charts · last refreshed 2026-11-10 08:00.")

            instance.load_cached_data()

            self.assertIn("The saved Stats.xml no longer exists.", instance.status.get())
            self.assertIn("Choose File → Data paths…, then Load / refresh.", instance.status.get())

    def test_snapshot_restores_but_notes_both_paths_moved(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cache_dir = root / "Cache" / "Songs"
            stats_file = root / "Stats.xml"
            instance = self.make_app(root / "settings.json", cache_dir, stats_file)
            instance.snapshot_store.write(cache_dir, stats_file, [self.sample_row()], 1, 0, 0, False)
            # Neither path was ever created on disk.
            instance.status = _StubStatus(
                "Showing saved library snapshot · 1 charts · last refreshed 2026-11-10 08:00.")

            instance.load_cached_data()

            self.assertIn("The saved cache folder and Stats.xml no longer exist.", instance.status.get())
            self.assertIn("Choose File → Data paths…, then Load / refresh.", instance.status.get())

    def test_snapshot_restores_quietly_when_both_paths_exist(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cache_dir = root / "Cache" / "Songs"
            stats_file = root / "Stats.xml"
            cache_dir.mkdir(parents=True)
            stats_file.write_text("<Stats/>")
            instance = self.make_app(root / "settings.json", cache_dir, stats_file)
            instance.snapshot_store.write(cache_dir, stats_file, [self.sample_row()], 1, 0, 0, False)
            success = "Showing saved library snapshot · 1 charts · last refreshed 2026-11-10 08:00."
            instance.status = _StubStatus(success)

            instance.load_cached_data()

            self.assertEqual(instance.status.get(), success)

    def test_snapshot_is_not_restored_for_different_source_paths(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            instance = self.make_app(root / "settings.json", root / "CacheB", root / "Stats.xml")
            instance.snapshot_store.write(
                root / "CacheA", root / "Stats.xml", [self.sample_row()], 1, 0, 0, False)

            instance.load_cached_data()

        instance._loaded.assert_not_called()
        instance.on_nothing_loaded.assert_called_once()
        self.assertIn("different data paths", instance.status.set.call_args.args[0])

    def test_snapshot_with_deeply_nested_json_reports_could_not_be_read(self):
        # Issue #122: a snapshot nested far past the recursion limit raises
        # RecursionError out of json.load; it must be reported like any
        # other unreadable snapshot instead of escaping the callback.
        # The depth is 1,000,000 because the limit is version-dependent:
        # 10,000 levels raise on 3.12 but parse on 3.14 (whose C recursion
        # limit is higher), so the depth must exceed every supported
        # version's limit. json.load fails fast at the limit.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            instance = self.make_app(root / "settings.json", root / "Cache" / "Songs", root / "Stats.xml")
            instance.library_cache_path.write_text("[" * 1000000 + "]" * 1000000, encoding="utf-8")

            instance.load_cached_data()

        instance._loaded.assert_not_called()
        instance.on_nothing_loaded.assert_called_once()
        self.assertIn("could not be read", instance.status.set.call_args.args[0])
        # The detail pin (proposal 0008, Revision 3): the status text
        # carries the exception, not just the reason kind. Python 3.14's
        # JSON scanner reports the overflow as "Stack overflow ..."; earlier
        # versions raise RecursionError ("maximum recursion depth exceeded").
        if sys.version_info >= (3, 14):
            self.assertIn("Stack overflow", instance.status.set.call_args.args[0])
        else:
            self.assertIn("recursion", instance.status.set.call_args.args[0])

    @unittest.skipIf(sys.version_info < (3, 11),
                     "the int-string conversion limit is 3.11+")
    def test_snapshot_with_oversized_integer_reports_could_not_be_read(self):
        # Issue #122: an integer past the 4,300-digit conversion limit
        # raises ValueError out of json.load; same handling as above.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            instance = self.make_app(root / "settings.json", root / "Cache" / "Songs", root / "Stats.xml")
            instance.library_cache_path.write_text("[" + "9" * 5000 + "]", encoding="utf-8")

            instance.load_cached_data()

        instance._loaded.assert_not_called()
        instance.on_nothing_loaded.assert_called_once()
        self.assertIn("could not be read", instance.status.set.call_args.args[0])
        # The detail pin (proposal 0008, Revision 3): the status text
        # carries the exception, not just the reason kind.
        self.assertIn("integer string conversion", instance.status.set.call_args.args[0])

    def test_snapshot_with_invalid_utf8_reports_could_not_be_read(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            instance = self.make_app(root / "settings.json", root / "Cache" / "Songs", root / "Stats.xml")
            instance.library_cache_path.write_bytes(b"\xff\xfe not utf-8")

            instance.load_cached_data()

        instance._loaded.assert_not_called()
        instance.on_nothing_loaded.assert_called_once()
        self.assertIn("could not be read", instance.status.set.call_args.args[0])
        # The detail pin (proposal 0008, Revision 3): the status text
        # carries the exception, not just the reason kind.
        self.assertIn("codec can't decode", instance.status.set.call_args.args[0])

    def test_snapshot_is_not_restored_with_an_unsupported_schema(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cache_dir, stats_file = root / "Cache", root / "Stats.xml"
            instance = self.make_app(root / "settings.json", cache_dir, stats_file)
            instance.snapshot_store.write(cache_dir, stats_file, [self.sample_row()], 1, 0, 0, False)
            with instance.library_cache_path.open("r+", encoding="utf-8") as handle:
                payload = json.load(handle)
                payload["schema_version"] = stores.LIBRARY_CACHE_SCHEMA_VERSION + 1
                handle.seek(0)
                json.dump(payload, handle)
                handle.truncate()

            instance.load_cached_data()

        instance._loaded.assert_not_called()
        instance.on_nothing_loaded.assert_called_once()
        self.assertIn("invalid or outdated", instance.status.set.call_args.args[0])

    def test_snapshot_schema_version_2_is_rejected_as_outdated(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cache_dir, stats_file = root / "Cache", root / "Stats.xml"
            instance = self.make_app(root / "settings.json", cache_dir, stats_file)
            instance.snapshot_store.write(cache_dir, stats_file, [self.sample_row()], 1, 0, 0, False)
            with instance.library_cache_path.open("r+", encoding="utf-8") as handle:
                payload = json.load(handle)
                payload["schema_version"] = 2
                handle.seek(0)
                json.dump(payload, handle)
                handle.truncate()

            instance.load_cached_data()

        instance._loaded.assert_not_called()
        self.assertIn("invalid or outdated", instance.status.set.call_args.args[0])

    def test_snapshot_schema_version_5_is_rejected_as_outdated(self):
        # Issue #193: the schema bumped 5 to 6 for the SongMusic key, so
        # a snapshot written under schema 5 rebuilds instead of loading
        # silently with no SongMusic on any row.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cache_dir, stats_file = root / "Cache", root / "Stats.xml"
            instance = self.make_app(root / "settings.json", cache_dir, stats_file)
            instance.snapshot_store.write(
                cache_dir, stats_file, [self.sample_row()], 1, 0, 0, False)
            with instance.library_cache_path.open("r+", encoding="utf-8") as handle:
                payload = json.load(handle)
                payload["schema_version"] = 5
                handle.seek(0)
                json.dump(payload, handle)
                handle.truncate()

            instance.load_cached_data()

        instance._loaded.assert_not_called()
        self.assertIn("invalid or outdated", instance.status.set.call_args.args[0])

    def test_snapshot_row_missing_a_column_is_rejected_as_outdated(self):
        # Issue #49: the HEADERS check independently invalidates a snapshot
        # whose rows predate a new column, even at the current schema version.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cache_dir, stats_file = root / "Cache", root / "Stats.xml"
            instance = self.make_app(root / "settings.json", cache_dir, stats_file)
            instance.snapshot_store.write(cache_dir, stats_file, [self.sample_row()], 1, 0, 0, False)
            with instance.library_cache_path.open("r+", encoding="utf-8") as handle:
                payload = json.load(handle)
                del payload["rows"][0]["Subtitle"]
                handle.seek(0)
                json.dump(payload, handle)
                handle.truncate()

            instance.load_cached_data()

        instance._loaded.assert_not_called()
        self.assertIn("invalid or outdated", instance.status.set.call_args.args[0])



def make_loader(app=None, **overrides):
    """A real LibraryLoader built through its keyword constructor (proposal 0014).

    Every input defaults to a Mock; pass any of them as a keyword to replace it.
    With app= (a bare LibraryApp instance), the loader shares the app's status,
    progress and Load button, and its on_library_changed is the app's real
    handler, so a load exercises the loader -> app handoff end to end; the loader
    is also attached as app._loader, the way the shell's __init__ does."""
    parts = dict(
        snapshot_store=Mock(), manifest_store=Mock(),
        cache_var=Mock(), stats_var=Mock(),
        status=Mock(), progress=Mock(), load_button=Mock(),
        set_sync_menu_state=Mock(), on_library_changed=Mock(),
        on_nothing_loaded=Mock(), report_discarded_settings=Mock(),
        save_settings=Mock(), dialog=Mock(), had_saved_paths=False,
        root=Mock())
    if app is not None:
        parts.update(status=app.status, progress=app.progress,
                     load_button=app.load_button,
                     on_library_changed=app._on_library_changed)
    parts.update(overrides)
    instance = loader.LibraryLoader(**parts)
    if app is not None:
        app._loader = instance
    return instance


class LoaderConstructionTests(unittest.TestCase):
    """The loader's constructor contract (proposal 0014): keyword-only inputs,
    every input kept, and the snapshot summary declared from the start."""

    INPUTS = ("snapshot_store", "manifest_store", "cache_var", "stats_var", "status", "progress",
              "load_button", "set_sync_menu_state", "on_library_changed",
              "on_nothing_loaded", "report_discarded_settings", "save_settings",
              "dialog", "had_saved_paths", "root")

    def test_every_input_is_kept_under_its_own_name(self):
        parts = {name: Mock() for name in self.INPUTS}
        instance = loader.LibraryLoader(**parts)
        for name, value in parts.items():
            self.assertIs(getattr(instance, name), value, name)

    def test_inputs_are_keyword_only(self):
        with self.assertRaises(TypeError):
            loader.LibraryLoader(*[Mock() for _ in self.INPUTS])

    def test_the_snapshot_summary_is_declared_in_the_constructor(self):
        instance = make_loader()
        self.assertEqual(
            (instance._snapshot_files, instance._snapshot_skipped_files,
             instance._snapshot_files_without_charts,
             instance._snapshot_nested_song_tree,
             instance._snapshot_skipped_blocks),
            (0, 0, 0, False, 0))


class LoaderStartTests(unittest.TestCase):
    """LibraryLoader.start() runs the startup the shell used to do inline, in
    the same order: the two path traces, the 75 ms result poll, the loading
    status and progress when a snapshot file exists, then the 50 ms initial
    snapshot load (proposal 0014)."""

    @staticmethod
    def make_started(snapshot_exists):
        events = []
        cache_var, stats_var = Mock(), Mock()
        cache_var.trace_add.side_effect = lambda *a: events.append(("trace", "cache"))
        stats_var.trace_add.side_effect = lambda *a: events.append(("trace", "stats"))
        root = Mock()
        root.after.side_effect = lambda delay, cb: events.append(("after", delay, cb))
        status, progress = Mock(), Mock()
        status.set.side_effect = lambda text: events.append(("status", text))
        progress.start.side_effect = lambda ms: events.append(("progress", ms))
        store = Mock()
        store.snapshot_path.is_file.return_value = snapshot_exists
        instance = make_loader(snapshot_store=store, cache_var=cache_var,
                               stats_var=stats_var, root=root, status=status,
                               progress=progress)
        instance.start()
        return instance, events, cache_var, stats_var

    def test_start_runs_the_steps_in_order_when_a_snapshot_exists(self):
        instance, events, _, _ = self.make_started(snapshot_exists=True)
        self.assertEqual(events, [
            ("trace", "cache"), ("trace", "stats"),
            ("after", 75, instance._poll_load_results),
            ("status", "Loading saved library…"), ("progress", 12),
            ("after", 50, instance._load_initial_snapshot)])

    def test_start_skips_the_loading_status_when_there_is_no_snapshot(self):
        instance, events, _, _ = self.make_started(snapshot_exists=False)
        self.assertEqual(events, [
            ("trace", "cache"), ("trace", "stats"),
            ("after", 75, instance._poll_load_results),
            ("after", 50, instance._load_initial_snapshot)])

    def test_the_traces_are_write_traces_that_check_the_paths(self):
        instance, _, cache_var, stats_var = self.make_started(snapshot_exists=False)
        instance._source_paths_changed = Mock()
        for var in (cache_var, stats_var):
            mode, callback = var.trace_add.call_args[0]
            self.assertEqual(mode, "write")
            callback("name", "", "write")
        self.assertEqual(instance._source_paths_changed.call_count, 2)


class InitialSnapshotTests(unittest.TestCase):
    """The deferred startup load (startup polish): _load_initial_snapshot is
    the after() callback start() schedules so the window paints first."""

    @staticmethod
    def make_instance():
        instance = make_loader()
        instance.load_cached_data = Mock()
        return instance

    def test_it_loads_and_stops_the_progress_bar(self):
        instance = self.make_instance()
        instance._load_initial_snapshot()
        instance.load_cached_data.assert_called_once_with()
        instance.progress.stop.assert_called_once_with()
        instance.report_discarded_settings.assert_called_once_with()
        instance.dialog.maybe_show_first_run.assert_called_once_with(False, False)

    def test_it_does_nothing_when_a_user_scan_has_already_started(self):
        instance = self.make_instance()
        instance._load_generation = 1
        instance._load_initial_snapshot()
        instance.load_cached_data.assert_not_called()
        instance.progress.stop.assert_not_called()
        instance.report_discarded_settings.assert_not_called()
        instance.dialog.maybe_show_first_run.assert_not_called()

    def test_it_stops_the_progress_bar_even_when_loading_fails(self):
        instance = self.make_instance()
        instance.load_cached_data.side_effect = RuntimeError("boom")
        with self.assertRaises(RuntimeError):
            instance._load_initial_snapshot()
        instance.progress.stop.assert_called_once_with()


class SourcePathsChangedTests(unittest.TestCase):
    """The loader's paths_match_loaded and _source_paths_changed:
    whether the selected paths match the loaded snapshot's sources, and the
    status line and dialog note that report the answer."""

    @staticmethod
    def make_instance(cache, stats, loaded=None, rows=(), refreshed_at=""):
        cache_var = Mock()
        cache_var.get.return_value = cache
        stats_var = Mock()
        stats_var.get.return_value = stats
        holder = []
        # A real dialog so paths_changed() computes the note from the loader's
        # paths_match_loaded; set_note is mocked to record the call (the dialog
        # was never opened, so a real set_note would be a no-op).
        real_dialog = dialog.DataPathsDialog(
            parent=Mock(), cache_var=cache_var, stats_var=stats_var,
            install_songs_var=Mock(),
            load_callback=Mock(), save_settings=Mock(), button_factory=Mock(),
            entry_factory=Mock(), dpi_scale=1.0,
            paths_match_loaded=lambda: holder[0].paths_match_loaded())
        real_dialog.set_note = Mock()
        instance = make_loader(cache_var=cache_var, stats_var=stats_var,
                               dialog=real_dialog)
        holder.append(instance)
        instance.loaded_source_paths = loaded
        instance.rows = list(rows)
        instance.last_refreshed_at = refreshed_at
        return instance

    def test_no_loaded_snapshot_reports_match(self):
        instance = self.make_instance("/cache", "/stats.xml")
        self.assertTrue(instance.paths_match_loaded())

    def test_matching_paths_report_match(self):
        instance = self.make_instance(
            "/cache", "/stats.xml", loaded=("/cache", "/stats.xml"))
        self.assertTrue(instance.paths_match_loaded())

    def test_spelling_difference_still_matches(self):
        # _normalized_source_path runs abspath: a "." component in the
        # selected path is the same folder as the saved one. [CODE]
        instance = self.make_instance(
            "/cache/.", "/stats.xml", loaded=("/cache", "/stats.xml"))
        self.assertTrue(instance.paths_match_loaded())

    def test_different_cache_path_reports_mismatch(self):
        instance = self.make_instance(
            "/other", "/stats.xml", loaded=("/cache", "/stats.xml"))
        self.assertFalse(instance.paths_match_loaded())

    def test_different_stats_path_reports_mismatch(self):
        instance = self.make_instance(
            "/cache", "/other.xml", loaded=("/cache", "/stats.xml"))
        self.assertFalse(instance.paths_match_loaded())

    def test_missing_path_variables_report_match(self):
        # A bare instance without path state reports True the same way.
        instance = object.__new__(loader.LibraryLoader)
        instance.loaded_source_paths = ("/cache", "/stats.xml")
        self.assertTrue(instance.paths_match_loaded())

    def test_no_loaded_snapshot_leaves_status_and_note_alone(self):
        instance = self.make_instance("/cache", "/stats.xml")

        instance._source_paths_changed()

        instance.status.set.assert_not_called()
        instance.dialog.set_note.assert_not_called()

    def test_matching_paths_show_the_snapshot_line_and_clear_the_note(self):
        instance = self.make_instance(
            "/cache", "/stats.xml", loaded=("/cache", "/stats.xml"),
            rows=[{}, {}, {}])

        instance._source_paths_changed()

        instance.status.set.assert_called_once_with(
            "Showing saved library snapshot · 3 charts · "
            "last refreshed unknown.")
        instance.dialog.set_note.assert_called_once_with("")

    def test_differing_paths_show_the_moved_paths_line_and_the_differ_note(self):
        instance = self.make_instance(
            "/other", "/stats.xml", loaded=("/cache", "/stats.xml"),
            rows=[{}])

        instance._source_paths_changed()

        instance.status.set.assert_called_once_with(
            "Displayed library uses different data paths. Click Load / "
            "refresh to show the selected sources.")
        instance.dialog.set_note.assert_called_once_with(
            dialog.DataPathsDialog._DATA_PATHS_DIFFER_NOTE)


class DiscardedSettingsStatusTests(unittest.TestCase):
    """A settings file that exists but cannot be read is discarded for
    defaults, and the status line must say so once the window is built —
    including after the deferred snapshot load rewrites the status line."""

    def test_deferred_load_reports_discarded_settings_after_the_snapshot_status(self):
        instance = object.__new__(loader.LibraryLoader)
        instance.progress = Mock()
        instance._load_generation = 0
        instance.loaded_source_paths = None
        instance.dialog = Mock()
        instance.had_saved_paths = False
        instance.status = _StubStatus()
        # The callback is the app's real _report_discarded_settings,
        # bound to a bare app instance sharing this status line and
        # settings store (the settings store stays in the shell).
        fake_app = object.__new__(app.LibraryApp)
        fake_app._settings_store = stores.SettingsStore(Path("settings.json"))
        fake_app._settings_store.last_read_error = "Expecting value: line 1 column 1 (char 0)"
        fake_app.status = instance.status
        instance.report_discarded_settings = (
            app.LibraryApp._report_discarded_settings.__get__(fake_app))

        def load():
            instance.status.set("No saved library snapshot yet. Choose your paths, then click Load / refresh.")

        instance.load_cached_data = load

        instance._load_initial_snapshot()

        self.assertIn("No saved library snapshot yet.", instance.status.get())
        self.assertIn("Settings file could not be read", instance.status.get())
        instance.progress.stop.assert_called_once_with()

    def test_deferred_load_does_not_report_when_a_user_scan_supersedes_it(self):
        # A Load / refresh pressed inside the deferral window owns the
        # status line; the startup notice must not scribble over its scan.
        instance = object.__new__(loader.LibraryLoader)
        instance.progress = Mock()
        instance.load_cached_data = Mock()
        instance._load_generation = 1
        instance._settings_store = stores.SettingsStore(Path("settings.json"))
        instance._settings_store.last_read_error = "Expecting value: line 1 column 1 (char 0)"
        instance.status = _StubStatus("Loading…")

        instance._load_initial_snapshot()

        self.assertEqual(instance.status.get(), "Loading…")
        instance.progress.stop.assert_not_called()


class RefreshGenerationTests(unittest.TestCase):
    def test_load_worker_ignores_superseded_generation(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cache_dir = root / "Cache"
            cache_dir.mkdir()
            (cache_dir / "test.cache").write_text("#SONGFILENAME:Songs/P/S/a.ogg;\n#NOTEDATA:;\n#STEPSTYPE:dance-single;\n#DIFFICULTY:Hard;\n", encoding="utf-8")
            stats_file = root / "Stats.xml"
            stats_file.write_text("<Stats/>", encoding="utf-8")

            instance = object.__new__(loader.LibraryLoader)
            instance._load_generation = 2
            instance._load_results = queue.Queue()
            instance.snapshot_store = Mock()
            instance.root = Mock()

            # Run worker with stale generation 1
            instance._load_worker(cache_dir, stats_file, generation=1)

            instance.snapshot_store.write.assert_not_called()
            instance.root.after.assert_not_called()
            # Superseded before the first file: nothing is queued at all,
            # not even the progress report.
            self.assertTrue(instance._load_results.empty())

    def test_load_worker_superseded_after_scan_does_not_save(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cache_dir = root / "Cache"
            cache_dir.mkdir()
            (cache_dir / "test.cache").write_text("#SONGFILENAME:Songs/P/S/a.ogg;\n", encoding="utf-8")
            stats_file = root / "Stats.xml"
            stats_file.write_text("<Stats/>", encoding="utf-8")

            instance = object.__new__(loader.LibraryLoader)
            instance._load_generation = 1
            instance._snapshot_lock = threading.Lock()
            instance._load_results = queue.Queue()
            instance.snapshot_store = Mock()
            instance.root = Mock()

            def newer_refresh_starts_while_parsing(path, scores, edit_index=None,
                                                   machine_scores=None,
                                                   machine_edit_index=None):
                instance._load_generation = 2  # the only file is parsed, so the scan loop will not notice
                return [], 0

            with patch.object(loader, "parse_cache_file", newer_refresh_starts_while_parsing):
                instance._load_worker(cache_dir, stats_file, generation=1)

            instance.snapshot_store.write.assert_not_called()
            instance.root.after.assert_not_called()
            # A scan superseded mid-loop queues no delivery. The (0, 1)
            # progress report sent before the generation moved is dropped
            # by the poller's own generation check.
            kinds = []
            while not instance._load_results.empty():
                kinds.append(instance._load_results.get_nowait()[0])
            self.assertNotIn("loaded", kinds)
            self.assertNotIn("failed", kinds)

    def test_older_scan_cannot_overwrite_newer_snapshot(self):
        sample = "#SONGFILENAME:Songs/P/S/a.ogg;\n#NOTEDATA:;\n#STEPSTYPE:dance-single;\n#DIFFICULTY:Hard;\n"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            old_folder, new_folder = root / "old_folder", root / "new_folder"
            for folder in (old_folder, new_folder):
                folder.mkdir()
                (folder / "a.cache").write_text(sample, encoding="utf-8")
            stats_file = root / "Stats.xml"
            stats_file.write_text("<Stats/>", encoding="utf-8")

            instance = object.__new__(loader.LibraryLoader)
            instance.settings_path = root / "settings.json"
            instance.library_cache_path = instance.settings_path.with_name("library_cache.json")
            instance._load_generation = 1
            instance._snapshot_lock = threading.Lock()
            instance._load_results = queue.Queue()
            instance.root = Mock()

            # The slow-write seam re-anchors on the store's write (proposal
            # 0008, Revision 3): the worker calls store.write, so the test
            # wraps that method on the instance's own store.
            store = stores.SnapshotStore(
                instance.library_cache_path, app.HEADERS, stores.LIBRARY_CACHE_SCHEMA_VERSION)
            real_write = store.write
            old_is_saving, new_has_saved = threading.Event(), threading.Event()

            def slow_write_for_old_folder(cache_dir, *args):
                if Path(cache_dir) == old_folder:
                    old_is_saving.set()
                    new_has_saved.wait(0.3)  # long enough for an unlocked newer scan to finish first
                refreshed_at = real_write(cache_dir, *args)
                if Path(cache_dir) == new_folder:
                    new_has_saved.set()
                return refreshed_at

            store.write = slow_write_for_old_folder
            instance.snapshot_store = store
            old_scan = threading.Thread(target=instance._load_worker, args=(old_folder, stats_file, 1))
            old_scan.start()
            self.assertTrue(old_is_saving.wait(5))
            instance._load_generation = 2  # a newer Load / refresh is requested during the old save
            new_scan = threading.Thread(target=instance._load_worker, args=(new_folder, stats_file, 2))
            new_scan.start()
            old_scan.join(5)
            new_scan.join(5)

            snapshot = json.loads((root / "library_cache.json").read_text(encoding="utf-8"))
            self.assertEqual(Path(snapshot["cache_dir"]), new_folder)

            # Both scans queued their results for the main thread (the older
            # one's delivery is dropped by _loaded's generation check).
            # Progress and phase reports share the queue; only the
            # deliveries are collected here.
            queued = []
            while not instance._load_results.empty():
                item = instance._load_results.get_nowait()
                if item[0] == "loaded":
                    queued.append((item[0], item[2]["generation"]))
            self.assertEqual(queued, [("loaded", 1), ("loaded", 2)])

    def test_loaded_and_load_failed_ignore_stale_generation(self):
        instance = object.__new__(loader.LibraryLoader)
        instance._load_generation = 5
        instance.rows = []
        instance.progress = Mock()
        instance.status = Mock()
        instance.on_library_changed = Mock()
        instance.load_button = Mock()
        instance.set_sync_menu_state = Mock()
        mock_mb = Mock()

        with patch.object(loader, "messagebox", mock_mb):
            # Stale _loaded call (generation 4 < 5)
            instance._loaded([], 0, generation=4)
            instance.progress.stop.assert_not_called()
            instance.on_library_changed.assert_not_called()

            # Stale _load_failed call: a superseded scan must not stop the
            # progress bar or re-enable the Load button the newer scan owns.
            instance._load_failed("Some error", generation=4)
            instance.progress.stop.assert_not_called()
            instance.load_button.configure.assert_not_called()
            mock_mb.showerror.assert_not_called()
            instance.on_library_changed.assert_not_called()

            # Current generation works
            instance._load_failed("Real error", generation=5)
            instance.progress.stop.assert_called_once()
            instance.load_button.configure.assert_called_once_with(state="normal")
            mock_mb.showerror.assert_called_once_with("Could not load library", "Real error")
            # A dropped sync's merge may already have rewritten the rows
            # in place: the table rebuilds everything.
            instance.on_library_changed.assert_called_once_with(
                [], preserve_selection=True, changed_keys=None)

    def test_load_worker_queues_results_instead_of_calling_tk(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cache_dir = root / "Cache"
            cache_dir.mkdir()
            (cache_dir / "test.cache").write_text("#SONGFILENAME:Songs/P/S/a.ogg;\n#NOTEDATA:;\n#STEPSTYPE:dance-single;\n#DIFFICULTY:Hard;\n", encoding="utf-8")
            stats_file = root / "Stats.xml"
            stats_file.write_text("<Stats/>", encoding="utf-8")

            instance = object.__new__(loader.LibraryLoader)
            instance._load_generation = 1
            instance._snapshot_lock = threading.Lock()
            instance._load_results = queue.Queue()
            instance.snapshot_store = Mock()
            instance.snapshot_store.write.return_value = "2026-01-01T00:00:00"
            instance.root = Mock()

            instance._load_worker(cache_dir, stats_file, generation=1)

            # The worker thread hands results over through the queue; it never
            # calls root.after (Tk) from its own thread. Progress reports
            # share the queue, so the delivery is found by kind.
            instance.root.after.assert_not_called()
            queued = []
            while not instance._load_results.empty():
                queued.append(instance._load_results.get_nowait())
            loaded = [item for item in queued if item[0] == "loaded"]
            self.assertEqual(len(loaded), 1)
            kind, args, kwargs = loaded[0]
            self.assertEqual(args[1], 1)  # one cache file scanned
            self.assertEqual(kwargs["generation"], 1)

            # A malformed Stats.xml queues a failure the same way.
            stats_file.write_text("<Stats><SongScores>", encoding="utf-8")
            instance._load_worker(cache_dir, stats_file, generation=1)
            kind, message, generation = instance._load_results.get_nowait()
            self.assertEqual((kind, generation), ("failed", 1))
            self.assertIn("malformed", message)

    def test_load_worker_passes_scan_results_to_store_write_in_order(self):
        # The worker calls store.write with eight positional arguments; the
        # store's own field-order pin calls write directly, so this test pins
        # the call site. skipped_blocks=3 and nested_song_tree=False are
        # distinguishable only by identity (0 == False), so the bool is
        # asserted with assertIs: a swap of the last two arguments fails.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cache_dir = root / "Cache"
            cache_dir.mkdir()
            (cache_dir / "test.cache").write_text("#SONGFILENAME:Songs/P/S/a.ogg;\n#NOTEDATA:;\n#STEPSTYPE:dance-single;\n#DIFFICULTY:Hard;\n", encoding="utf-8")
            stats_file = root / "Stats.xml"
            stats_file.write_text("<Stats/>", encoding="utf-8")

            instance = object.__new__(loader.LibraryLoader)
            instance._load_generation = 1
            instance._snapshot_lock = threading.Lock()
            instance._load_results = queue.Queue()
            instance.snapshot_store = Mock()
            instance.snapshot_store.write.return_value = "2026-01-01T00:00:00"
            instance.root = Mock()

            row = {"Title": "a", "Course path": "P/S",
                   "Type": "dance-single", "Difficulty": "Hard",
                   "Chart": "a"}
            with patch.object(loader, "parse_cache_file", return_value=([row], 3)):
                instance._load_worker(cache_dir, stats_file, generation=1)

            args = instance.snapshot_store.write.call_args.args
            self.assertEqual(args[0], cache_dir)
            self.assertEqual(args[1], stats_file)
            self.assertEqual(args[2], [row])
            self.assertEqual(args[3], 1)  # one cache file scanned
            self.assertEqual(args[4], 0)  # skipped_files
            self.assertEqual(args[5], 0)  # files_without_charts
            self.assertIs(args[6], False)  # nested_song_tree
            self.assertEqual(args[7], 3)  # skipped_blocks

    def test_load_worker_skips_a_file_whose_parse_raises(self):
        # Issue #205: a parse failure other than OSError/UnicodeError
        # used to kill the whole load. Now the file is skipped and
        # counted, and the load carries on with the good files.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cache_dir = root / "Cache"
            cache_dir.mkdir()
            (cache_dir / "good.cache").write_text("good", encoding="utf-8")
            (cache_dir / "bad.cache").write_text("bad", encoding="utf-8")
            stats_file = root / "Stats.xml"
            stats_file.write_text("<Stats/>", encoding="utf-8")

            instance = object.__new__(loader.LibraryLoader)
            instance._load_generation = 1
            instance._snapshot_lock = threading.Lock()
            instance._load_results = queue.Queue()
            instance.snapshot_store = Mock()
            instance.snapshot_store.write.return_value = "2026-01-01T00:00:00"
            instance.root = Mock()

            row = {"Title": "a", "Course path": "P/S",
                   "Type": "dance-single", "Difficulty": "Hard",
                   "Chart": "a"}

            def parse_side_effect(path, scores, edit_index=None, machine_scores=None,
                                  machine_edit_index=None):
                if path.name == "bad.cache":
                    raise ValueError("boom")
                return [row], 0

            with patch.object(loader, "parse_cache_file", side_effect=parse_side_effect):
                instance._load_worker(cache_dir, stats_file, generation=1)

            queued = []
            while not instance._load_results.empty():
                queued.append(instance._load_results.get_nowait())
            loaded = [item for item in queued if item[0] == "loaded"]
            failed = [item for item in queued if item[0] == "failed"]
            self.assertEqual(len(loaded), 1)
            self.assertEqual(failed, [])
            kind, args, kwargs = loaded[0]
            self.assertEqual(args[0], [row])
            self.assertEqual(args[1], 2)  # two cache files scanned
            self.assertEqual(kwargs["skipped_files"], 1)
            self.assertEqual(instance.snapshot_store.write.call_args.args[4], 1)

    def test_poll_load_results_delivers_queued_results_and_reschedules(self):
        instance = object.__new__(loader.LibraryLoader)
        instance._load_results = queue.Queue()
        instance._loaded = Mock()
        instance._load_failed = Mock()
        instance.root = Mock()
        instance._load_results.put(("loaded", ([], 3), {"generation": 2}))
        instance._load_results.put(("failed", "boom", 2))

        instance._poll_load_results()

        instance._loaded.assert_called_once_with([], 3, generation=2)
        instance._load_failed.assert_called_once_with("boom", generation=2)
        instance.root.after.assert_called_once()
        delay, callback = instance.root.after.call_args[0]
        self.assertEqual(delay, 75)
        self.assertEqual(callback, instance._poll_load_results)

    def test_load_data_disables_the_load_button_and_starts_the_worker(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cache_dir = root / "Cache"
            cache_dir.mkdir()
            stats_file = root / "Stats.xml"
            stats_file.write_text("<Stats/>", encoding="utf-8")

            instance = object.__new__(loader.LibraryLoader)
            instance.cache_var = Mock()
            instance.cache_var.get.return_value = str(cache_dir)
            instance.stats_var = Mock()
            instance.stats_var.get.return_value = str(stats_file)
            instance.save_settings = Mock()
            instance.progress = Mock()
            instance.status = Mock()
            instance.load_button = Mock()
            instance.set_sync_menu_state = Mock()
            instance._load_generation = 0

            with patch.object(loader.threading, "Thread") as mock_thread:
                instance.load_data()

            instance.load_button.configure.assert_called_once_with(state="disabled")
            self.assertEqual(instance._load_generation, 1)
            mock_thread.assert_called_once()
            self.assertEqual(mock_thread.call_args.kwargs["args"][2], 1)


class WorkerWiringTests(unittest.TestCase):
    """load_data and sync_scores hand off to the app's own workers, with the
    current generation captured on the main thread: the wiring the
    LibraryLoader move must preserve."""

    def test_load_data_hands_the_scan_to_the_apps_load_worker(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cache_dir = root / "Cache"
            cache_dir.mkdir()
            stats_file = root / "Stats.xml"
            stats_file.write_text("<Stats/>", encoding="utf-8")

            instance = object.__new__(loader.LibraryLoader)
            instance.cache_var = Mock()
            instance.cache_var.get.return_value = str(cache_dir)
            instance.stats_var = Mock()
            instance.stats_var.get.return_value = str(stats_file)
            instance.save_settings = Mock()
            instance.progress = Mock()
            instance.status = Mock()
            instance.load_button = Mock()
            instance.set_sync_menu_state = Mock()
            instance._load_generation = 0

            with patch.object(loader.threading, "Thread") as mock_thread:
                instance.load_data()

            self.assertEqual(instance._load_generation, 1)
            mock_thread.assert_called_once()
            target = mock_thread.call_args.kwargs["target"]
            self.assertIs(target.__self__, instance)
            self.assertIs(target.__func__,
                          loader.LibraryLoader._load_worker)
            self.assertEqual(mock_thread.call_args.kwargs["args"],
                             (cache_dir, stats_file, 1))

    def test_sync_scores_hands_the_sync_to_the_apps_sync_worker(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cache_dir = root / "Cache"
            cache_dir.mkdir()
            stats_file = root / "Stats.xml"
            stats_file.write_text("<Stats/>", encoding="utf-8")

            instance = object.__new__(loader.LibraryLoader)
            instance._scan_in_flight = False
            instance._sync_in_flight = False
            instance._load_generation = 1
            instance.rows = [{"Title": "Song"}]
            instance.cache_var = Mock()
            instance.cache_var.get.return_value = str(cache_dir)
            instance.stats_var = Mock()
            instance.stats_var.get.return_value = str(stats_file)
            instance.progress = Mock()
            instance.status = Mock()
            instance.set_sync_menu_state = Mock()

            with patch.object(loader.threading, "Thread") as mock_thread:
                instance.sync_scores()

            self.assertTrue(instance._sync_in_flight)
            mock_thread.assert_called_once()
            target = mock_thread.call_args.kwargs["target"]
            self.assertIs(target.__self__, instance)
            self.assertIs(target.__func__,
                          loader.LibraryLoader._sync_scores_worker)
            self.assertEqual(mock_thread.call_args.kwargs["args"],
                             (cache_dir, stats_file, instance.rows, 1))


class ScoresSyncTests(unittest.TestCase):
    """The scores-only sync (issue #147): re-read Stats.xml, no cache re-parse."""

    def _write_song(self, root):
        cache_dir = root / "Cache"
        cache_dir.mkdir()
        (cache_dir / "song.cache").write_text(
            "#TITLE:Song;\n"
            "#SONGFILENAME:Songs/Pack/Song/audio.ogg;\n"
            "#NOTEDATA:;\n"
            "#STEPSTYPE:dance-single;\n"
            "#DIFFICULTY:Hard;\n"
            "#METER:10;\n",
            encoding="utf-8")
        stats_file = root / "Stats.xml"
        stats_file.write_text(
            "<Stats><SongScores><Song Dir='Songs/Pack/Song'>"
            "<Steps StepsType='dance-single' Difficulty='Hard'>"
            "<HighScoreList><NumTimesPlayed>7</NumTimesPlayed><LastPlayed>2026-02-01</LastPlayed>"
            "<HighScore><PercentDP>0.95</PercentDP><Score>900000</Score><Grade>Tier01</Grade></HighScore>"
            "</HighScoreList></Steps>"
            "</Song></SongScores></Stats>",
            encoding="utf-8")
        return cache_dir, stats_file

    def _fresh_stats(self, stats_file):
        stats_file.write_text(
            "<Stats><SongScores><Song Dir='Songs/Pack/Song'>"
            "<Steps StepsType='dance-single' Difficulty='Hard'>"
            "<HighScoreList><NumTimesPlayed>8</NumTimesPlayed><LastPlayed>2026-02-02</LastPlayed>"
            "<HighScore><PercentDP>0.975</PercentDP><Score>975000</Score><Grade>Tier02</Grade></HighScore>"
            "</HighScoreList></Steps>"
            "</Song></SongScores></Stats>",
            encoding="utf-8")

    def _sync_instance(self, root, rows):
        instance = object.__new__(loader.LibraryLoader)
        instance._load_generation = 1
        instance._snapshot_lock = threading.Lock()
        instance._load_results = queue.Queue()
        instance.snapshot_store = stores.SnapshotStore(
            root / "library_cache.json", app.HEADERS,
            stores.LIBRARY_CACHE_SCHEMA_VERSION)
        instance.root = Mock()
        instance.rows = rows
        return instance

    def test_sync_worker_merges_scores_saves_snapshot_and_delivers(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cache_dir, stats_file = self._write_song(root)
            rows, _ = sources.parse_cache_file(
                cache_dir / "song.cache", sources.stats_index(stats_file))
            self.assertEqual(rows[0]["Score"], 900000)
            self._fresh_stats(stats_file)
            instance = self._sync_instance(root, rows)
            instance._sync_scores_worker(cache_dir, stats_file, rows, generation=1)

            # The rows carry the fresh scores, the snapshot on disk does too,
            # and the delivery reports one changed chart.
            self.assertEqual(rows[0]["Score"], 975000)
            self.assertEqual(rows[0]["Best %"], 97.5)
            snapshot = json.loads((root / "library_cache.json").read_text(encoding="utf-8"))
            self.assertEqual(snapshot["rows"][0]["Score"], 975000)
            queued = []
            while not instance._load_results.empty():
                queued.append(instance._load_results.get_nowait())
            synced = [item for item in queued if item[0] == "scores_synced"]
            self.assertEqual(len(synced), 1)
            kind, args, kwargs = synced[0]
            self.assertEqual(args[1], 1)  # one chart changed
            # The delivery carries the exact changed set, not just the
            # count: one changed row, one chart key (Lane D pin 2).
            row = rows[0]
            self.assertEqual(args[2], {(row.get("Course path", ""),
                                        row.get("Type", ""),
                                        row.get("Difficulty", ""),
                                        row.get("Chart", ""))})
            self.assertEqual(kwargs["generation"], 1)
            self.assertTrue(kwargs["refreshed_at"])

    def test_sync_worker_merges_machine_scores_and_counts_a_row_changed_in_both_once(self):
        # Issue #262: the sync re-reads the machine file alongside the
        # player file, so a new machine best shows up after a sync. The
        # chart's player and machine scores both improved here, so the
        # delivery reports one chart updated, not two.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            save = root / "Save"
            player_dir = save / "LocalProfiles" / "Ian_Pad"
            player_dir.mkdir(parents=True)
            machine_dir = save / "MachineProfile"
            machine_dir.mkdir()
            cache_dir = root / "Cache"
            cache_dir.mkdir()
            (cache_dir / "song.cache").write_text(
                "#TITLE:Song;\n"
                "#SONGFILENAME:Songs/Pack/Song/audio.ogg;\n"
                "#NOTEDATA:;\n"
                "#STEPSTYPE:dance-single;\n"
                "#DIFFICULTY:Hard;\n"
                "#METER:10;\n",
                encoding="utf-8")
            stats_file = player_dir / "Stats.xml"
            stats_file.write_text(
                "<Stats><SongScores><Song Dir='Songs/Pack/Song'>"
                "<Steps StepsType='dance-single' Difficulty='Hard'>"
                "<HighScoreList>"
                "<HighScore><PercentDP>0.95</PercentDP><Score>900000</Score>"
                "<Grade>Tier01</Grade></HighScore>"
                "</HighScoreList></Steps>"
                "</Song></SongScores></Stats>",
                encoding="utf-8")
            machine_file = machine_dir / "Stats.xml"
            machine_file.write_text(
                "<Stats><SongScores><Song Dir='Songs/Pack/Song'>"
                "<Steps StepsType='dance-single' Difficulty='Hard'>"
                "<HighScoreList>"
                "<HighScore><PercentDP>0.96</PercentDP><Score>960000</Score>"
                "<Grade>Tier02</Grade></HighScore>"
                "</HighScoreList></Steps>"
                "</Song></SongScores></Stats>",
                encoding="utf-8")
            rows, _ = sources.parse_cache_file(
                cache_dir / "song.cache", sources.stats_index(stats_file),
                machine_scores=sources.machine_stats_index(stats_file))
            self.assertEqual(rows[0]["Best %"], 95.0)
            self.assertEqual(rows[0]["Machine Best %"], 96.0)
            # A new play session improves both bests.
            stats_file.write_text(
                "<Stats><SongScores><Song Dir='Songs/Pack/Song'>"
                "<Steps StepsType='dance-single' Difficulty='Hard'>"
                "<HighScoreList>"
                "<HighScore><PercentDP>0.97</PercentDP><Score>970000</Score>"
                "<Grade>Tier02</Grade></HighScore>"
                "</HighScoreList></Steps>"
                "</Song></SongScores></Stats>",
                encoding="utf-8")
            machine_file.write_text(
                "<Stats><SongScores><Song Dir='Songs/Pack/Song'>"
                "<Steps StepsType='dance-single' Difficulty='Hard'>"
                "<HighScoreList>"
                "<HighScore><PercentDP>0.99</PercentDP><Score>990000</Score>"
                "<Grade>Tier01</Grade></HighScore>"
                "</HighScoreList></Steps>"
                "</Song></SongScores></Stats>",
                encoding="utf-8")
            instance = self._sync_instance(root, rows)
            instance._sync_scores_worker(cache_dir, stats_file, rows, generation=1)
            self.assertEqual(rows[0]["Best %"], 97.0)
            self.assertEqual(rows[0]["Machine Best %"], 99.0)
            self.assertEqual(rows[0]["Machine Grade"], "★★★★")
            queued = []
            while not instance._load_results.empty():
                queued.append(instance._load_results.get_nowait())
            synced = [item for item in queued if item[0] == "scores_synced"]
            self.assertEqual(len(synced), 1)
            _kind, args, _kwargs = synced[0]
            self.assertEqual(args[1], 1)  # one chart changed, not two

    def test_sync_keeps_the_filter_on_the_loaders_rows(self):
        """Claude, PR #167 review, finding 1 (option A): the sync path
        relies on the filter and the loader holding the same rows list
        (Resolution 3). A real merge_scores plus the real
        _on_library_changed(rows, True) must leave the filter's rows
        identical to the loader's, and the scored-only filter must see
        the chart the sync just scored."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cache_dir, stats_file = self._write_song(root)
            # No scores yet: the chart parses unscored.
            stats_file.write_text("<Stats/>", encoding="utf-8")
            rows, _ = sources.parse_cache_file(
                cache_dir / "song.cache",
                sources.stats_index(stats_file))
            self.assertEqual(rows[0]["Grade"], "")
            self._fresh_stats(stats_file)
            # A bare app with a real filter, wired to a loader holding
            # the same rows — the load path's set_rows put them there.
            instance = LoadDeliversRowsTests.make_instance()
            instance.load_button = Mock()
            instance.progress = Mock()
            instance.pack_filter = Mock()
            instance.type_filter = Mock()
            instance.diff_filter = Mock()
            instance.search_entry = Mock()
            instance.status = Mock()
            instance.course_builder = None
            instance._table.tree.selection.return_value = []
            # Re-seed the filter with this test's rows (the table reads
            # its count total through the filter).
            instance._filter.set_rows(rows)
            loaded = make_loader(app=instance)
            loaded.rows = rows
            # Scored-only shows nothing before the sync: the chart has
            # no grade yet.
            instance.scored_var.set(True)
            self.assertEqual(instance._filter.filter_rows(), [])
            # The real merge, then the real sync branch of the handoff.
            changed, _ = sources.merge_scores(
                rows, sources.stats_index(stats_file))
            self.assertEqual(changed, 1)
            instance._on_library_changed(rows, True)
            # The filter still holds the loader's list, and the
            # scored-only filter now sees the chart the sync scored.
            self.assertIs(instance._filter._rows, loaded.rows)
            self.assertEqual(instance._filter.filter_rows(), rows)

    def test_sync_worker_superseded_does_not_save_but_delivers_for_the_flag(self):
        # Issue #279: a Load superseding the sync used to leave the
        # worker returning silently, so _sync_in_flight stayed set and
        # every later sync was refused until the app restarted. The
        # worker now queues a stale scores_synced delivery, and the
        # stale branch of _scores_synced clears the flag.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cache_dir, stats_file = self._write_song(root)
            rows, _ = sources.parse_cache_file(
                cache_dir / "song.cache", sources.stats_index(stats_file))
            self._fresh_stats(stats_file)
            instance = self._sync_instance(root, rows)
            instance._load_generation = 2  # a newer Load / refresh exists
            instance._sync_in_flight = True
            instance.rows = rows
            instance._scan_in_flight = False
            instance.cache_var = Mock()
            instance.cache_var.get.return_value = str(cache_dir)
            instance.stats_var = Mock()
            instance.stats_var.get.return_value = str(stats_file)
            instance.on_library_changed = Mock()
            instance.set_sync_menu_state = Mock()
            instance.progress = Mock()
            instance.status = Mock()
            # A snapshot already on disk (a real Load -> Sync session):
            # the superseded sync must not overwrite it.
            snapshot_path = root / "library_cache.json"
            instance.snapshot_store.write(
                cache_dir, stats_file, rows, 0, 0, 0, False, 0)
            seeded = snapshot_path.read_bytes()
            instance._sync_scores_worker(cache_dir, stats_file, rows, generation=1)

            # No snapshot is written for a superseded sync — the seeded
            # file is untouched, not just absent.
            self.assertEqual(snapshot_path.read_bytes(), seeded)
            # The worker delivers, so the flag can be cleared.
            queued = []
            while not instance._load_results.empty():
                queued.append(instance._load_results.get_nowait())
            self.assertEqual(len(queued), 1)
            kind, args, kwargs = queued[0]
            self.assertEqual(kind, "scores_synced")
            self.assertEqual(kwargs["generation"], 1)
            self.assertEqual(kwargs["refreshed_at"], "")
            self.assertEqual(kwargs["cache_error"], "")
            # The poll loop dispatches the delivery to the real handler
            # (not a direct call): re-queue it and let
            # _poll_load_results deliver it.
            instance._load_results.put(queued[0])
            # A Load that already delivered replaced the rows: the stale
            # branch must refresh from the current rows, not the stale
            # delivered ones.
            new_rows = [{"Title": "Replacement"}]
            instance.rows = new_rows
            instance._poll_load_results()
            self.assertFalse(instance._sync_in_flight)
            instance.on_library_changed.assert_called_once_with(
                new_rows, preserve_selection=True, changed_keys=None)
            instance.set_sync_menu_state.assert_not_called()
            instance.progress.stop.assert_not_called()
            instance.status.set.assert_not_called()
            # And a later sync is no longer refused: it starts.
            with patch.object(loader.threading, "Thread") as mock_thread:
                instance.sync_scores()
            self.assertTrue(instance._sync_in_flight)
            mock_thread.assert_called_once()

    def test_sync_worker_malformed_stats_fails_without_changes_or_save(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cache_dir, stats_file = self._write_song(root)
            rows, _ = sources.parse_cache_file(
                cache_dir / "song.cache", sources.stats_index(stats_file))
            stats_file.write_text("<Stats><SongScores>", encoding="utf-8")
            instance = self._sync_instance(root, rows)
            instance._sync_scores_worker(cache_dir, stats_file, rows, generation=1)

            self.assertEqual(rows[0]["Score"], 900000)  # unchanged
            self.assertFalse((root / "library_cache.json").exists())
            kind, message, generation = instance._load_results.get_nowait()
            self.assertEqual((kind, generation), ("scores_sync_failed", 1))
            self.assertIn("malformed", message)
            self.assertTrue(instance._load_results.empty())

    def test_scores_synced_handler_reports_count_and_refreshes_preserving_selection(self):
        instance = object.__new__(loader.LibraryLoader)
        instance._load_generation = 1
        instance.progress = Mock()
        instance.status = Mock()
        instance.on_library_changed = Mock()
        instance.set_sync_menu_state = Mock()
        rows = [{"Title": "Song"}]
        instance._scores_synced(rows, 2, refreshed_at="2026-02-02T10:00:00+00:00", generation=1)

        self.assertIs(instance.rows, rows)
        self.assertEqual(instance.last_refreshed_at, "2026-02-02T10:00:00+00:00")
        status = instance.status.set.call_args.args[0]
        self.assertIn("Scores synced · 2 charts updated", status)
        instance.on_library_changed.assert_called_once_with(
            rows, preserve_selection=True, changed_keys=None)

    def test_scores_synced_handler_passes_the_changed_set_through(self):
        # Proposal 0022: the set merge_scores reports travels with the
        # sync, so the table rebuilds only the changed tuples.
        instance = object.__new__(loader.LibraryLoader)
        instance._load_generation = 1
        instance.progress = Mock()
        instance.status = Mock()
        instance.on_library_changed = Mock()
        instance.set_sync_menu_state = Mock()
        rows = [{"Title": "Song"}]
        key = ("A/1", "dance-single", "Hard", "")
        instance._scores_synced(
            rows, 1, {key}, refreshed_at="2026-02-02T10:00:00+00:00",
            generation=1)

        instance.on_library_changed.assert_called_once_with(
            rows, preserve_selection=True, changed_keys={key})

    def test_scores_synced_handler_reports_up_to_date_when_nothing_changed(self):
        instance = object.__new__(loader.LibraryLoader)
        instance._load_generation = 1
        instance.progress = Mock()
        instance.status = Mock()
        instance.on_library_changed = Mock()
        instance.set_sync_menu_state = Mock()
        instance._scores_synced([], 0, refreshed_at="2026-02-02T10:00:00+00:00", generation=1)
        status = instance.status.set.call_args.args[0]
        self.assertIn("Scores are already up to date", status)
        instance.on_library_changed.assert_called_once_with(
            [], preserve_selection=True, changed_keys=None)

    def test_scores_synced_handler_with_cache_error_keeps_old_refresh_stamp(self):
        # A sync whose snapshot was skipped (Stats.xml changed mid-sync)
        # still refreshes the table, but the stamp does not move, so the
        # startup hint fires, and the status says the snapshot was not saved
        # and to sync again for current scores.
        instance = object.__new__(loader.LibraryLoader)
        instance._load_generation = 1
        instance.progress = Mock()
        instance.status = Mock()
        instance.status.get.return_value = "Scores synced · 1 chart updated."
        instance.on_library_changed = Mock()
        instance.set_sync_menu_state = Mock()
        instance.last_refreshed_at = "2026-01-01T00:00:00+00:00"
        instance._scores_synced(
            [{"Title": "Song"}], 1, refreshed_at="",
            cache_error="Stats.xml changed during the sync. "
            "Sync again for current scores.", generation=1)
        self.assertEqual(instance.last_refreshed_at, "2026-01-01T00:00:00+00:00")
        status = instance.status.set.call_args.args[0]
        self.assertIn(
            "Local snapshot not saved: Stats.xml changed during the sync", status)
        self.assertIn("Sync again for current scores", status)
        instance.on_library_changed.assert_called_once_with(
            [{"Title": "Song"}], preserve_selection=True, changed_keys=None)

    def test_scores_synced_handler_drops_stale_generation_but_rebuilds_the_table(self):
        instance = object.__new__(loader.LibraryLoader)
        instance._load_generation = 5
        instance.rows = []
        instance.progress = Mock()
        instance.status = Mock()
        instance.on_library_changed = Mock()
        instance._scores_synced([], 1, generation=4)
        instance.progress.stop.assert_not_called()
        instance.status.set.assert_not_called()
        # The dropped result's merge already rewrote the rows in place
        # (Greptile P1 on PR #277): the table rebuilds everything, but
        # the Load still owns the progress bar and status line.
        instance.on_library_changed.assert_called_once_with(
            [], preserve_selection=True, changed_keys=None)

    def test_sync_scores_refuses_while_a_scan_is_in_flight(self):
        instance = object.__new__(loader.LibraryLoader)
        instance._scan_in_flight = True
        instance.rows = [{"Title": "Song"}]
        instance.status = Mock()
        instance.sync_scores()
        instance.status.set.assert_called_once_with(
            "A library load is in progress. Wait for it to finish, then sync scores.")

    def test_sync_scores_refuses_with_no_library_loaded(self):
        instance = object.__new__(loader.LibraryLoader)
        instance._scan_in_flight = False
        instance.rows = []
        instance.status = Mock()
        instance.sync_scores()
        instance.status.set.assert_called_once_with(
            "No library loaded. Load / refresh first, then sync scores.")

    def test_sync_scores_refuses_when_the_selected_paths_differ(self):
        instance = object.__new__(loader.LibraryLoader)
        instance._scan_in_flight = False
        instance.rows = [{"Title": "Song"}]
        instance.status = Mock()
        instance.loaded_source_paths = ("/old/cache", "/old/Stats.xml")
        instance.cache_var = Mock()
        instance.cache_var.get.return_value = "/new/cache"
        instance.stats_var = Mock()
        instance.stats_var.get.return_value = "/new/Stats.xml"
        instance.sync_scores()
        instance.status.set.assert_called_once_with(
            "The selected data paths differ from the loaded library. Load / refresh first, then sync scores.")

    def test_sync_scores_refuses_while_a_sync_is_in_flight(self):
        instance = object.__new__(loader.LibraryLoader)
        instance._scan_in_flight = False
        instance._sync_in_flight = True
        instance.rows = [{"Title": "Song"}]
        instance.status = Mock()
        instance.sync_scores()
        instance.status.set.assert_called_once_with(
            "A scores sync is already in progress. Wait for it to finish, then sync again.")

    def test_sync_scores_sets_the_flag_and_disables_the_menu(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cache_dir, stats_file = self._write_song(root)
            instance = object.__new__(loader.LibraryLoader)
            instance._scan_in_flight = False
            instance._sync_in_flight = False
            instance._load_generation = 1
            instance.rows = [{"Title": "Song"}]
            instance.cache_var = Mock()
            instance.cache_var.get.return_value = str(cache_dir)
            instance.stats_var = Mock()
            instance.stats_var.get.return_value = str(stats_file)
            instance.progress = Mock()
            instance.status = Mock()
            instance.set_sync_menu_state = Mock()
            with patch.object(loader.threading, "Thread") as mock_thread:
                instance.sync_scores()
            self.assertTrue(instance._sync_in_flight)
            instance.set_sync_menu_state.assert_called_once_with("disabled")
            mock_thread.assert_called_once()

    def test_scores_synced_handler_clears_the_sync_flag_and_re_enables_the_menu(self):
        instance = object.__new__(loader.LibraryLoader)
        instance._load_generation = 1
        instance._sync_in_flight = True
        instance.progress = Mock()
        instance.status = Mock()
        instance.on_library_changed = Mock()
        instance.set_sync_menu_state = Mock()
        instance._scores_synced([{"Title": "Song"}], 1, refreshed_at="2026-02-02T10:00:00+00:00", generation=1)
        self.assertFalse(instance._sync_in_flight)
        instance.set_sync_menu_state.assert_called_once_with("normal")

    def test_scores_sync_failed_handler_clears_the_sync_flag_and_re_enables_the_menu(self):
        instance = object.__new__(loader.LibraryLoader)
        instance._load_generation = 1
        instance._sync_in_flight = True
        instance.rows = [{"Title": "Song"}]
        instance.progress = Mock()
        instance.status = Mock()
        instance.on_library_changed = Mock()
        instance.set_sync_menu_state = Mock()
        with patch.object(loader, "messagebox"):
            instance._scores_sync_failed("boom", generation=1)
        self.assertFalse(instance._sync_in_flight)
        instance.set_sync_menu_state.assert_called_once_with("normal")
        # A merge that raised partway may already have rewritten some
        # rows in place: the table rebuilds everything.
        instance.on_library_changed.assert_called_once_with(
            instance.rows, preserve_selection=True, changed_keys=None)

    def test_stale_scores_sync_failed_refreshes_the_table_but_leaves_the_menu_to_the_scan(self):
        instance = object.__new__(loader.LibraryLoader)
        instance._load_generation = 5
        instance._sync_in_flight = True
        instance.rows = [{"Title": "Song"}]
        instance.progress = Mock()
        instance.status = Mock()
        instance.on_library_changed = Mock()
        instance.set_sync_menu_state = Mock()
        instance._scores_sync_failed("boom", generation=4)
        self.assertFalse(instance._sync_in_flight)
        instance.set_sync_menu_state.assert_not_called()
        instance.progress.stop.assert_not_called()
        instance.status.set.assert_not_called()
        instance.on_library_changed.assert_called_once_with(
            instance.rows, preserve_selection=True, changed_keys=None)

    def test_stale_scores_synced_clears_the_flag_but_leaves_the_menu_to_the_scan(self):
        instance = object.__new__(loader.LibraryLoader)
        instance._load_generation = 5
        instance._sync_in_flight = True
        instance.rows = []
        instance.progress = Mock()
        instance.status = Mock()
        instance.on_library_changed = Mock()
        instance.set_sync_menu_state = Mock()
        instance._scores_synced([], 1, generation=4)
        self.assertFalse(instance._sync_in_flight)
        instance.set_sync_menu_state.assert_not_called()
        instance.progress.stop.assert_not_called()
        instance.status.set.assert_not_called()
        instance.on_library_changed.assert_called_once_with(
            [], preserve_selection=True, changed_keys=None)

    def test_sync_worker_unexpected_stats_error_fails_without_changes_or_save(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cache_dir, stats_file = self._write_song(root)
            rows, _ = sources.parse_cache_file(
                cache_dir / "song.cache", sources.stats_index(stats_file))
            # A bogus encoding in the XML declaration raises LookupError,
            # which is neither ParseError nor OSError.
            stats_file.write_bytes(b'<?xml version="1.0" encoding="not-a-real-codec"?><Stats/>')
            instance = self._sync_instance(root, rows)
            instance._sync_scores_worker(cache_dir, stats_file, rows, generation=1)

            self.assertEqual(rows[0]["Score"], 900000)  # unchanged
            self.assertFalse((root / "library_cache.json").exists())
            kind, message, generation = instance._load_results.get_nowait()
            self.assertEqual((kind, generation), ("scores_sync_failed", 1))
            self.assertIn("Could not sync scores", message)
            self.assertTrue(instance._load_results.empty())

    def test_sync_worker_missing_stats_file_fails_without_changes_or_save(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cache_dir, stats_file = self._write_song(root)
            rows, _ = sources.parse_cache_file(
                cache_dir / "song.cache", sources.stats_index(stats_file))
            missing = root / "Stats-gone.xml"
            instance = self._sync_instance(root, rows)
            instance._sync_scores_worker(cache_dir, missing, rows, generation=1)

            self.assertEqual(rows[0]["Score"], 900000)  # unchanged
            self.assertFalse((root / "library_cache.json").exists())
            kind, message, generation = instance._load_results.get_nowait()
            self.assertEqual((kind, generation), ("scores_sync_failed", 1))
            self.assertIn("Could not read", message)
            self.assertTrue(instance._load_results.empty())

    def test_sync_worker_empty_stats_fails_without_blanking_or_save(self):
        # A Stats.xml with no scores at all would blank every score and
        # report success. The sync refuses it instead, so nothing changes.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cache_dir, stats_file = self._write_song(root)
            rows, _ = sources.parse_cache_file(
                cache_dir / "song.cache", sources.stats_index(stats_file))
            self.assertEqual(rows[0]["Score"], 900000)
            stats_file.write_text("<Stats/>", encoding="utf-8")
            instance = self._sync_instance(root, rows)
            instance._sync_scores_worker(cache_dir, stats_file, rows, generation=1)

            self.assertEqual(rows[0]["Score"], 900000)  # unchanged, not blanked
            self.assertFalse((root / "library_cache.json").exists())
            kind, message, generation = instance._load_results.get_nowait()
            self.assertEqual((kind, generation), ("scores_sync_failed", 1))
            self.assertIn("contains no scores", message)
            self.assertTrue(instance._load_results.empty())

    def test_sync_worker_empty_song_scores_fails_without_blanking_or_save(self):
        # An empty <SongScores> element is the same shape: no scores.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cache_dir, stats_file = self._write_song(root)
            rows, _ = sources.parse_cache_file(
                cache_dir / "song.cache", sources.stats_index(stats_file))
            stats_file.write_text("<Stats><SongScores/></Stats>", encoding="utf-8")
            instance = self._sync_instance(root, rows)
            instance._sync_scores_worker(cache_dir, stats_file, rows, generation=1)

            self.assertEqual(rows[0]["Score"], 900000)  # unchanged, not blanked
            self.assertFalse((root / "library_cache.json").exists())
            kind, message, generation = instance._load_results.get_nowait()
            self.assertEqual((kind, generation), ("scores_sync_failed", 1))
            self.assertIn("contains no scores", message)
            self.assertTrue(instance._load_results.empty())

    def test_sync_worker_empty_high_score_list_fails_without_blanking_or_save(self):
        # A HighScoreList with no HighScore entries still lands in the
        # index (plays/last_played only), so the refusal must look for
        # actual score records, not just a non-empty index.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cache_dir, stats_file = self._write_song(root)
            rows, _ = sources.parse_cache_file(
                cache_dir / "song.cache", sources.stats_index(stats_file))
            self.assertEqual(rows[0]["Score"], 900000)
            stats_file.write_text(
                "<Stats><SongScores><Song Dir='Songs/Pack/Song'>"
                "<Steps StepsType='dance-single' Difficulty='Challenge'>"
                "<HighScoreList><NumTimesPlayed>0</NumTimesPlayed>"
                "<LastPlayed>2026-01-01</LastPlayed>"
                "</HighScoreList></Steps>"
                "</Song></SongScores></Stats>",
                encoding="utf-8",
            )
            instance = self._sync_instance(root, rows)
            instance._sync_scores_worker(cache_dir, stats_file, rows, generation=1)

            self.assertEqual(rows[0]["Score"], 900000)  # unchanged, not blanked
            self.assertFalse((root / "library_cache.json").exists())
            kind, message, generation = instance._load_results.get_nowait()
            self.assertEqual((kind, generation), ("scores_sync_failed", 1))
            self.assertIn("contains no scores", message)
            self.assertTrue(instance._load_results.empty())

    def test_sync_worker_grade_only_high_score_fails_without_blanking_or_save(self):
        # Issue #331: a HighScore with a Grade but no PercentDP tag
        # still carries the key (stats_index fills it with ""), so
        # the no-scores refusal counted it as a score and let the
        # sync through to the second gate. Only a non-empty
        # PercentDP record counts, so the sync refuses here.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cache_dir, stats_file = self._write_song(root)
            rows, _ = sources.parse_cache_file(
                cache_dir / "song.cache", sources.stats_index(stats_file))
            self.assertEqual(rows[0]["Score"], 900000)
            stats_file.write_text(
                "<Stats><SongScores><Song Dir='Songs/Pack/Song'>"
                "<Steps StepsType='dance-single' Difficulty='Challenge'>"
                "<HighScoreList><NumTimesPlayed>7</NumTimesPlayed>"
                "<LastPlayed>2026-02-01</LastPlayed>"
                "<HighScore><Grade>Tier01</Grade><Score>900000</Score></HighScore>"
                "</HighScoreList></Steps>"
                "</Song></SongScores></Stats>",
                encoding="utf-8",
            )
            instance = self._sync_instance(root, rows)
            instance._sync_scores_worker(cache_dir, stats_file, rows, generation=1)

            self.assertEqual(rows[0]["Score"], 900000)  # unchanged, not blanked
            self.assertFalse((root / "library_cache.json").exists())
            kind, message, generation = instance._load_results.get_nowait()
            self.assertEqual((kind, generation), ("scores_sync_failed", 1))
            self.assertIn("contains no scores", message)
            self.assertTrue(instance._load_results.empty())

    def test_sync_worker_stats_with_no_matching_scores_fails_without_blanking_or_save(self):
        # A Stats.xml with real scores, but none for the songs in this
        # library (for example a profile from another install), would
        # blank every score and report success. The sync refuses it
        # instead, so nothing changes.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cache_dir, stats_file = self._write_song(root)
            rows, _ = sources.parse_cache_file(
                cache_dir / "song.cache", sources.stats_index(stats_file))
            self.assertEqual(rows[0]["Score"], 900000)
            stats_file.write_text(
                "<Stats><SongScores><Song Dir='Songs/OtherPack/OtherSong'>"
                "<Steps StepsType='dance-single' Difficulty='Challenge'>"
                "<HighScoreList><NumTimesPlayed>5</NumTimesPlayed>"
                "<LastPlayed>2026-02-01</LastPlayed>"
                "<HighScore><PercentDP>0.95</PercentDP><Score>950000</Score></HighScore>"
                "</HighScoreList></Steps>"
                "</Song></SongScores></Stats>",
                encoding="utf-8",
            )
            instance = self._sync_instance(root, rows)
            instance._sync_scores_worker(cache_dir, stats_file, rows, generation=1)

            self.assertEqual(rows[0]["Score"], 900000)  # unchanged, not blanked
            self.assertFalse((root / "library_cache.json").exists())
            kind, message, generation = instance._load_results.get_nowait()
            self.assertEqual((kind, generation), ("scores_sync_failed", 1))
            self.assertIn("no scores for the songs in this library", message)
            self.assertTrue(instance._load_results.empty())

    def test_sync_worker_stats_changed_mid_sync_skips_snapshot_but_keeps_rows(self):
        # Stats.xml rewritten between the worker's read and the snapshot
        # write: the merged scores are stale, so the snapshot is not
        # saved (its stamp stays put, so the startup hint fires), but the
        # rows in memory still carry the scores from the read.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cache_dir, stats_file = self._write_song(root)
            rows, _ = sources.parse_cache_file(
                cache_dir / "song.cache", sources.stats_index(stats_file))
            self.assertEqual(rows[0]["Score"], 900000)

            real_stats_index = sources.stats_index

            def stats_index_then_rewrite(stats_path):
                scores = real_stats_index(stats_path)
                self._fresh_stats(stats_path)
                # Force a distinct mtime: the rewrite alone might land in
                # the same filesystem timestamp.
                new_mtime = Path(stats_path).stat().st_mtime + 10
                os.utime(stats_path, (new_mtime, new_mtime))
                return scores

            instance = self._sync_instance(root, rows)
            with patch.object(loader, "stats_index", side_effect=stats_index_then_rewrite):
                instance._sync_scores_worker(cache_dir, stats_file, rows, generation=1)

            self.assertEqual(rows[0]["Score"], 900000)  # the pre-change score
            self.assertFalse((root / "library_cache.json").exists())
            kind, args, kwargs = instance._load_results.get_nowait()
            self.assertEqual(kind, "scores_synced")
            self.assertEqual(args[1], 0)  # nothing changed: the read saw the old scores
            self.assertEqual(kwargs["refreshed_at"], "")
            self.assertIn("changed during the sync", kwargs["cache_error"])
            self.assertTrue(instance._load_results.empty())

    def test_sync_worker_stats_vanished_mid_sync_skips_snapshot_but_keeps_rows(self):
        # Stats.xml deleted between the worker's read and the snapshot
        # write: the re-check stat fails, so the snapshot is not saved
        # (its stamp stays put, so the startup hint fires), but the rows
        # in memory still carry the scores from the read.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cache_dir, stats_file = self._write_song(root)
            rows, _ = sources.parse_cache_file(
                cache_dir / "song.cache", sources.stats_index(stats_file))
            self.assertEqual(rows[0]["Score"], 900000)

            real_stats_index = sources.stats_index

            def stats_index_then_delete(stats_path):
                scores = real_stats_index(stats_path)
                Path(stats_path).unlink()
                return scores

            instance = self._sync_instance(root, rows)
            with patch.object(loader, "stats_index", side_effect=stats_index_then_delete):
                instance._sync_scores_worker(cache_dir, stats_file, rows, generation=1)

            self.assertEqual(rows[0]["Score"], 900000)  # the read score
            self.assertFalse((root / "library_cache.json").exists())
            kind, args, kwargs = instance._load_results.get_nowait()
            self.assertEqual(kind, "scores_synced")
            self.assertEqual(args[1], 0)  # nothing changed: the read saw the old scores
            self.assertEqual(kwargs["refreshed_at"], "")
            self.assertIn("changed during the sync", kwargs["cache_error"])
            self.assertTrue(instance._load_results.empty())

    def test_report_newer_stats_file_hints_when_stats_is_newer(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            stats_file = root / "Stats.xml"
            stats_file.write_text("<Stats/>", encoding="utf-8")
            instance = object.__new__(loader.LibraryLoader)
            instance.last_refreshed_at = "2026-01-01T00:00:00+00:00"
            instance.stats_var = Mock()
            instance.stats_var.get.return_value = str(stats_file)
            instance.status = Mock()
            instance.status.get.return_value = "Showing saved library snapshot."
            instance._report_newer_stats_file()
            status = instance.status.set.call_args.args[0]
            self.assertIn("Stats.xml is newer than the saved library", status)
            self.assertIn("Sync scores from Stats.xml", status)

    def test_report_newer_stats_file_stays_quiet_when_stats_is_older(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            stats_file = root / "Stats.xml"
            stats_file.write_text("<Stats/>", encoding="utf-8")
            instance = object.__new__(loader.LibraryLoader)
            instance.last_refreshed_at = "2999-01-01T00:00:00+00:00"
            instance.stats_var = Mock()
            instance.stats_var.get.return_value = str(stats_file)
            instance.status = Mock()
            instance._report_newer_stats_file()
            instance.status.set.assert_not_called()

    def test_load_data_marks_a_scan_in_flight_and_disables_the_sync_entry(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cache_dir = root / "Cache"
            cache_dir.mkdir()
            stats_file = root / "Stats.xml"
            stats_file.write_text("<Stats/>", encoding="utf-8")
            instance = object.__new__(loader.LibraryLoader)
            instance.cache_var = Mock()
            instance.cache_var.get.return_value = str(cache_dir)
            instance.stats_var = Mock()
            instance.stats_var.get.return_value = str(stats_file)
            instance.save_settings = Mock()
            instance.progress = Mock()
            instance.status = Mock()
            instance.load_button = Mock()
            instance.set_sync_menu_state = Mock()
            instance._load_generation = 0
            instance._scan_in_flight = False
            with patch.object(loader.threading, "Thread") as mock_thread:
                instance.load_data()
            self.assertTrue(instance._scan_in_flight)
            instance.set_sync_menu_state.assert_called_once_with("disabled")
            mock_thread.assert_called_once()

    def test_load_failed_clears_the_scan_flag_and_re_enables_the_sync_entry(self):
        instance = object.__new__(loader.LibraryLoader)
        instance._load_generation = 1
        instance.rows = [{"Title": "Song"}]
        instance.load_button = Mock()
        instance.set_sync_menu_state = Mock()
        instance.progress = Mock()
        instance.status = Mock()
        instance.on_library_changed = Mock()
        instance._scan_in_flight = True
        with patch.object(loader, "messagebox"):
            instance._load_failed("Some error", generation=1)
        self.assertFalse(instance._scan_in_flight)
        instance.set_sync_menu_state.assert_called_once_with("normal")
        instance.on_library_changed.assert_called_once_with(
            instance.rows, preserve_selection=True, changed_keys=None)

    def test_poll_load_results_delivers_scores_synced_and_failed(self):
        instance = object.__new__(loader.LibraryLoader)
        instance._load_results = queue.Queue()
        instance._scores_synced = Mock()
        instance._scores_sync_failed = Mock()
        instance.root = Mock()
        # The worker's delivery carries the three-element args
        # (rows, changed, changed_keys), not the legacy two-element
        # form (Lane D pin 3): the changed set must arrive intact.
        instance._load_results.put(
            ("scores_synced", ([], 2, {"K"}),
             {"refreshed_at": "2026-02-02T10:00:00+00:00",
              "generation": 1}))
        instance._load_results.put(("scores_sync_failed", "boom", 1))
        instance._poll_load_results()
        instance._scores_synced.assert_called_once_with(
            [], 2, {"K"}, refreshed_at="2026-02-02T10:00:00+00:00", generation=1)
        instance._scores_sync_failed.assert_called_once_with("boom", generation=1)
        instance.root.after.assert_called_once()


class LoadProgressTests(unittest.TestCase):
    """The scan's progress readout: determinate bar, files done, ETA."""

    def make_progress_app(self):
        instance = object.__new__(loader.LibraryLoader)
        instance._load_generation = 1
        instance._load_started_at = None
        instance.status = _StubStatus()
        instance.progress = MagicMock()
        instance.progress.__getitem__.return_value = "indeterminate"
        return instance

    def test_first_progress_switches_the_bar_to_determinate_and_counts_files(self):
        instance = self.make_progress_app()

        instance._show_load_progress(0, 7000, 1)

        instance.progress.stop.assert_called_once()
        instance.progress.configure.assert_called_once_with(
            mode="determinate", maximum=7000, value=0)
        instance.progress.__setitem__.assert_called_once_with("value", 0)
        self.assertEqual(instance.status.get(), "Reading chart cache… 0 / 7,000 files")

    def test_later_progress_does_not_reconfigure_the_bar(self):
        instance = self.make_progress_app()
        instance.progress.__getitem__.return_value = "determinate"

        instance._show_load_progress(25, 7000, 1)

        instance.progress.stop.assert_not_called()
        instance.progress.configure.assert_not_called()
        instance.progress.__setitem__.assert_called_once_with("value", 25)
        self.assertEqual(instance.status.get(), "Reading chart cache… 25 / 7,000 files")

    def test_eta_appears_once_fifty_files_are_done(self):
        instance = self.make_progress_app()
        instance._load_started_at = time.monotonic() - 10

        instance._show_load_progress(100, 1000, 1)

        # Ten seconds for 100 of 1,000 files: 90 seconds left.
        self.assertEqual(
            instance.status.get(),
            "Reading chart cache… 100 / 1,000 files · about 90 s left")

    def test_no_eta_before_fifty_files_or_at_the_total(self):
        instance = self.make_progress_app()
        instance._load_started_at = time.monotonic() - 10

        instance._show_load_progress(25, 1000, 1)
        self.assertNotIn("s left", instance.status.get())

        instance._show_load_progress(1000, 1000, 1)
        self.assertNotIn("s left", instance.status.get())

    def test_stale_progress_and_phase_are_ignored(self):
        instance = self.make_progress_app()
        instance._load_generation = 2

        instance._show_load_progress(25, 100, 1)
        instance._show_load_phase("Saving snapshot…", 1)

        instance.progress.stop.assert_not_called()
        instance.progress.configure.assert_not_called()
        self.assertEqual(instance.status.get(), "")

    def test_phase_sets_the_status_line(self):
        instance = self.make_progress_app()

        instance._show_load_phase("Saving snapshot…", 1)

        self.assertEqual(instance.status.get(), "Saving snapshot…")

    def test_poll_load_results_routes_progress_and_phase(self):
        instance = object.__new__(loader.LibraryLoader)
        instance._load_results = queue.Queue()
        instance._show_load_progress = Mock()
        instance._show_load_phase = Mock()
        instance._loaded = Mock()
        instance._load_failed = Mock()
        instance.root = Mock()
        instance._load_results.put(("progress", 25, 100, 1))
        instance._load_results.put(("phase", "Saving snapshot…", 1))

        instance._poll_load_results()

        instance._show_load_progress.assert_called_once_with(25, 100, 1)
        instance._show_load_phase.assert_called_once_with("Saving snapshot…", 1)
        instance._loaded.assert_not_called()
        instance._load_failed.assert_not_called()
        instance.root.after.assert_called_once()
        delay, callback = instance.root.after.call_args[0]
        self.assertEqual(delay, 75)
        self.assertEqual(callback, instance._poll_load_results)


class LoaderFilterPersistenceTests(unittest.TestCase):
    """The load handoff (proposal 0009 Step 4): the loader's _loaded sets
    the status and counters, and the app's on_library_changed resets the
    Pack/Type/Difficulty dropdowns (proposal 0006's restore rule)."""

    @staticmethod
    def make_loaded_instance(pack="All packs", type_="All types", difficulty="All difficulties"):
        instance = object.__new__(app.LibraryApp)
        instance.load_button = Mock()
        instance.progress = Mock()
        instance.status = Mock()
        instance.refresh_table = Mock()
        instance._table = Mock()
        instance._table.refresh_table = instance.refresh_table
        instance.pack_filter = Mock()
        instance.type_filter = Mock()
        instance.diff_filter = Mock()
        instance.search_entry = Mock()
        instance.root = Mock()
        instance.search_var = _ValueVar("")
        instance.pack_var = _ValueVar(pack)
        instance.type_var = _ValueVar(type_)
        instance.diff_var = _ValueVar(difficulty)
        instance.scored_var = _ValueVar(False)
        # The real filter, built from the app's variables the way _build
        # builds it; it installs the variable traces itself.
        instance._filter = app.LibraryFilter(
            instance.search_var, instance.pack_var, instance.type_var,
            instance.diff_var, instance.scored_var,
            instance.search_entry, instance.pack_filter,
            instance.type_filter, instance.diff_filter, instance.root)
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

    def test_loaded_keeps_values_that_are_in_the_new_library(self):
        instance = self.make_loaded_instance(pack="Pack2", type_="dance-single", difficulty="Challenge")
        rows = self.rows(("Pack1", "dance-single", "Hard"), ("Pack2", "dance-double", "Challenge"))
        loaded = make_loader(app=instance)

        loaded._loaded(rows, len(rows), from_cache=True, refreshed_at="2026-01-01T00:00:00")

        self.assertEqual(instance.pack_var.get(), "Pack2")
        self.assertEqual(instance.type_var.get(), "dance-single")
        self.assertEqual(instance.diff_var.get(), "Challenge")
        instance.refresh_table.assert_called_once()

    def test_loaded_reports_skipped_chart_blocks_in_the_summary(self):
        instance = self.make_loaded_instance()
        rows = self.rows(("Pack1", "dance-single", "Hard"), ("Pack2", "dance-single", "Hard"))
        loaded = make_loader(app=instance)

        loaded._loaded(rows, len(rows), skipped_blocks=2)

        status = instance.status.set.call_args.args[0]
        self.assertTrue(status.startswith("Scanned 2 files · parsed 2 charts"))
        self.assertIn(" · 2 chart blocks skipped (missing metadata)", status)

    def test_loaded_omits_the_skipped_blocks_fragment_when_zero(self):
        instance = self.make_loaded_instance()
        rows = self.rows(("Pack1", "dance-single", "Hard"))
        loaded = make_loader(app=instance)

        loaded._loaded(rows, len(rows))

        self.assertNotIn("chart blocks skipped", instance.status.set.call_args.args[0])

    def test_loaded_falls_back_for_values_missing_from_the_new_library(self):
        instance = self.make_loaded_instance(pack="Gone", type_="gone-type", difficulty="Gone")
        rows = self.rows(("Pack1", "dance-single", "Hard"))
        loaded = make_loader(app=instance)

        loaded._loaded(rows, len(rows), from_cache=True, refreshed_at="2026-01-01T00:00:00")

        self.assertEqual(instance.pack_var.get(), "All packs")
        self.assertEqual(instance.type_var.get(), "All types")
        self.assertEqual(instance.diff_var.get(), "All difficulties")
        instance.refresh_table.assert_called_once()

    def test_successive_loads_keep_a_selection_then_fall_back(self):
        """ChatGPT-6, PR #167 follow-up: a successor load that skipped
        the filter's row handoff (while still resetting the dropdown
        choices) passed this test, because it only checked dropdown
        persistence. Each load must put its own rows in the filter."""
        instance = self.make_loaded_instance()
        loaded = make_loader(app=instance)
        first = self.rows(("Pack1", "dance-single", "Hard"), ("Pack2", "dance-single", "Hard"))
        loaded._loaded(first, len(first), from_cache=True, refreshed_at="2026-01-01T00:00:00")
        instance.pack_var.set("Pack2")

        second = self.rows(("Pack2", "dance-single", "Hard"), ("Pack3", "dance-single", "Hard"))
        loaded._loaded(second, len(second), from_cache=True, refreshed_at="2026-01-01T00:00:00")
        self.assertEqual(instance.pack_var.get(), "Pack2")
        self.assertIs(instance._filter._rows, second)

        third = self.rows(("Pack3", "dance-single", "Hard"))
        loaded._loaded(third, len(third), from_cache=True, refreshed_at="2026-01-01T00:00:00")
        self.assertEqual(instance.pack_var.get(), "All packs")
        self.assertIs(instance._filter._rows, third)

    def test_fallback_replaces_the_stored_value_on_the_next_save(self):
        with tempfile.TemporaryDirectory() as directory:
            settings_path = Path(directory) / "settings.json"
            settings_path.write_text(json.dumps({"filter_pack": "Gone Pack"}), encoding="utf-8")
            instance = self.make_loaded_instance()
            # Seed the variable from the real settings file through the
            # real reader, the way __init__ seeds it at startup.
            instance.settings_path = settings_path
            instance._settings_store = stores.SettingsStore(settings_path)
            seeded = instance._settings_store.load()
            instance.pack_var.set(seeded.get("filter_pack", "All packs"))
            rows = self.rows(("Pack1", "dance-single", "Hard"))
            loaded = make_loader(app=instance)
            loaded._loaded(rows, len(rows), from_cache=True, refreshed_at="2026-01-01T00:00:00")
            self.assertEqual(instance.pack_var.get(), "All packs")
            self.add_save_machinery(instance, settings_path)

            instance._save_settings()

            saved = json.loads(settings_path.read_text(encoding="utf-8"))
        self.assertEqual(saved["filter_pack"], "All packs")

    def test_seeded_value_survives_a_startup_that_never_loads(self):
        with tempfile.TemporaryDirectory() as directory:
            instance = self.make_loaded_instance(type_="dance-double")
            instance.settings_path = Path(directory) / "settings.json"
            loaded = make_loader(app=instance)
            # The empty-table repaint arrives through on_nothing_loaded, wired
            # to the app's real handler, which calls the (mocked) refresh.
            loaded.on_nothing_loaded = instance._on_nothing_loaded
            # load_cached_data reads through the snapshot store (proposal
            # 0008); the missing file returns before the paths are compared,
            # so the variables can stay empty.
            loaded.cache_var = Mock()
            loaded.cache_var.get.return_value = ""
            loaded.stats_var = Mock()
            loaded.stats_var.get.return_value = ""
            loaded.snapshot_store = stores.SnapshotStore(
                instance.settings_path.with_name("library_cache.json"),
                app.HEADERS, stores.LIBRARY_CACHE_SCHEMA_VERSION)
            loaded._loaded = Mock()

            loaded.load_cached_data()

            loaded._loaded.assert_not_called()
            self.assertEqual(instance.type_var.get(), "dance-double")
            instance.refresh_table.assert_called_once()


class LoadDeliversRowsTests(unittest.TestCase):
    """The load handoff delivers the rows to the table and the panel through
    the real refresh (Codex, PR #163 review): the direct refresh_table pin
    would still pass if the load completion path stopped refreshing."""

    @staticmethod
    def make_instance():
        instance = object.__new__(app.LibraryApp)
        instance.root = Mock()
        instance.search_var = _ValueVar("")
        instance.pack_var = _ValueVar("All packs")
        instance.type_var = _ValueVar("All types")
        instance.diff_var = _ValueVar("All difficulties")
        instance.scored_var = _ValueVar(False)
        instance.search_entry = Mock()
        instance.pack_filter = Mock()
        instance.type_filter = Mock()
        instance.diff_filter = Mock()
        instance._filter = app.LibraryFilter(
            instance.search_var, instance.pack_var, instance.type_var,
            instance.diff_var, instance.scored_var,
            instance.search_entry, instance.pack_filter,
            instance.type_filter, instance.diff_filter, instance.root)
        instance.distribution_panel = Mock()
        instance.rows = [
            {"Title": "Song A", "Pack": "Pack1", "Type": "dance-single",
             "Difficulty": "Hard", "Grade": "AAA", "Meter": 10, "Time": 60},
            {"Title": "Song B", "Pack": "Pack2", "Type": "dance-double",
             "Difficulty": "Challenge", "Grade": "", "Meter": 12,
             "Time": 90},
        ]
        # A real table on a Mock tree, wired the way _build wires it:
        # the table takes the filter and the panel's show_rows, and its
        # refresh is subscribed to the filter. The seed carries no sort
        # keys, so the rows land in filter order.
        parent = Mock()
        tree = Mock()
        tree.insert.side_effect = ["item0", "item1"]
        tree.get_children.return_value = []
        tree.column.return_value = 100
        column_visibility = {col: _ValueVar(True) for col in app.HEADERS}
        group_visibility = {group: _ValueVar(False)
                          for group in app.COLUMN_GROUPS}
        seed = {"column_order": list(app.HEADERS), "column_widths": {},
                "sort_keys": []}
        # The table calls only ttk.Treeview and ttk.Scrollbar, so a stand-in with just
        # those needs no Tkinter; see make_table in tests/test_library_table.py.
        fake_ttk = SimpleNamespace(Treeview=Mock(return_value=tree),
                                   Scrollbar=Mock(return_value=Mock()))
        with patch.object(table_module, "ttk", fake_ttk):
            table = LibraryTable(
                parent, instance._filter, 1.0, column_visibility,
                group_visibility, seed, Mock(), Mock(),
                instance.distribution_panel.show_rows)
        instance._table = table
        # The rows are set before subscribing, so the setup itself does
        # not refresh; the load's batch exit is the refresh the test pins.
        instance._filter.set_rows(instance.rows)
        instance._filter.subscribe(table.refresh_table)
        return instance

    def test_loaded_delivers_the_rows_through_the_real_refresh(self):
        instance = self.make_instance()
        instance.load_button = Mock()
        instance.progress = Mock()
        instance.status = Mock()
        instance.course_builder = None
        loaded = make_loader(app=instance)

        # Deliver fresh copies, not the list the setup seeded: only a real
        # set_rows in the load path puts these rows in the filter (GLM,
        # PR #167 review). The identity assertion below is the pin — the
        # titles and counts are the same either way.
        delivered = [dict(row) for row in instance.rows]
        with patch.object(table_module, "ROW_INSERT_BUDGET_SECONDS", 60):
            loaded._loaded(delivered, 2)

        self.assertIs(instance._filter._rows, delivered)
        # The table reads the rows through the filter (option C): the
        # table's library_rows is what the Course Builder reads back, so
        # a load that skipped the filter's set_rows would open the
        # builder on stale rows.
        self.assertIs(instance._table.library_rows(), delivered)
        self.assertEqual(instance._table.tree.insert.call_count, 2)
        title_index = list(app.HEADERS).index("Title")
        inserted = [kwargs["values"][title_index]
                    for _args, kwargs in instance._table.tree.insert.call_args_list]
        self.assertEqual(inserted, ["Song A", "Song B"])
        instance.distribution_panel.show_rows.assert_called_once_with(
            delivered)
        instance._table.count_label.set.assert_called_once_with(
            "2 charts shown · 2 total")


class LoadBatchesFilterChangesTests(unittest.TestCase):
    """_loaded batches the filter changes so the table refreshes exactly
    once, even though three dropdowns change (Step 1 pin, re-pointed at
    the loader)."""

    def test_loaded_batches_filter_changes_and_refreshes_once(self):
        instance = object.__new__(app.LibraryApp)
        instance.load_button = Mock()
        instance.progress = Mock()
        instance.status = Mock()
        instance.refresh_table = Mock()
        instance._table = Mock()
        instance.pack_filter = Mock()
        instance.type_filter = Mock()
        instance.diff_filter = Mock()
        instance.pack_var = Mock()
        instance.type_var = Mock()
        instance.diff_var = Mock()
        instance.search_var = Mock()
        instance.scored_var = Mock()
        instance.search_entry = Mock()
        instance.root = Mock()
        instance._filter = app.LibraryFilter(
            instance.search_var, instance.pack_var, instance.type_var,
            instance.diff_var, instance.scored_var,
            instance.search_entry, instance.pack_filter,
            instance.type_filter, instance.diff_filter, instance.root)
        instance._filter.subscribe(instance.refresh_table)
        instance.course_builder = None  # declared in __init__ since the split; this fake predates it
        # Tk would run the write traces on each set; simulate them the way
        # the long-standing _loaded pinning test does.
        refresh = instance._filter._refresh_unless_batching
        instance.diff_var.set.side_effect = lambda *args: refresh()
        instance.pack_var.set.side_effect = lambda *args: refresh()
        instance.type_var.set.side_effect = lambda *args: refresh()
        loaded = make_loader(app=instance)

        rows = [
            {"Title": "Song A", "Pack": "Pack1", "Type": "dance-single", "Difficulty": "Hard"},
            {"Title": "Song B", "Pack": "Pack2", "Type": "dance-double", "Difficulty": "Challenge"},
        ]
        loaded._loaded(rows, len(rows), from_cache=True, refreshed_at="2026-01-01T00:00:00")

        instance.load_button.configure.assert_called_once_with(state="normal")
        instance.refresh_table.assert_called_once()
        instance.pack_var.set.assert_called_with("All packs")
        instance.type_var.set.assert_called_with("All types")
        instance.diff_var.set.assert_called_with("All difficulties")


class _FakeFuture:
    """A done future that runs its task in-process when result() is called.

    cancel() mirrors concurrent.futures.Future: it succeeds only while
    the task has not run yet, and records the call so tests can assert
    which futures a cancellation reached (Revision 1).
    """

    def __init__(self, fn, args, error=None):
        self._fn = fn
        self._args = args
        self._error = error
        self.ran = False
        self.cancelled = False

    def result(self):
        if self._error is not None:
            raise self._error
        self.ran = True
        return self._fn(*self._args)

    def cancel(self):
        if self.ran or self.cancelled:
            return False
        self.cancelled = True
        return True


class _FakeExecutor:
    """A ProcessPoolExecutor stand-in that runs tasks in-process.

    submit returns a future whose result() runs the task on the calling
    thread, so the pool path is exercised without spawning workers. The
    initializer runs in __init__, the way the real pool runs it once per
    worker — which sets the sources globals in-process, so tests using
    this fake must restore them afterwards.
    """

    instances = []

    def __init__(self, *args, **kwargs):
        self.shutdown_calls = []
        self.submitted = []
        self.__class__.instances.append(self)
        initializer = kwargs.get("initializer")
        if initializer is not None:
            initializer(*kwargs.get("initargs", ()))

    def submit(self, fn, *args):
        future = _FakeFuture(fn, args)
        self.submitted.append(future)
        return future

    def shutdown(self, wait=True, cancel_futures=False):
        self.shutdown_calls.append((wait, cancel_futures))


class PoolParsingTests(unittest.TestCase):
    """The process-pool parse (proposal 0020, §4): pool engagement,
    differential delivery, staleness, and the serial fallback.

    The differential test runs the REAL pool (spawn context, the same
    start method Windows uses) against a fixture library and compares
    its delivery with the serial path's, on delivered rows and counts —
    never on parse call counts, because a parent-side patch of
    parse_cache_file does not reach the workers. The orchestration
    tests (staleness, BrokenProcessPool) run against the in-process
    executor stand-in above, so they are deterministic instead of
    timing dependent.
    """

    def setUp(self):
        _FakeExecutor.instances.clear()

    @staticmethod
    def _cache_text(song, title=None, difficulty="Hard", charts=1):
        """One cache file: the given song, one chart block per chart."""
        text = (f"#SONGFILENAME:Songs/{song}/audio.ogg;\n"
                f"#TITLE:{title or song.split('/')[-1]};\n")
        for _ in range(charts):
            text += ("#NOTEDATA:;\n#STEPSTYPE:dance-single;\n"
                     f"#DIFFICULTY:{difficulty};\n")
        return text

    def _fresh_library(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        cache_dir = root / "Cache"
        cache_dir.mkdir()
        stats_file = root / "Stats.xml"
        stats_file.write_text("<Stats/>", encoding="utf-8")
        return SimpleNamespace(root=root, cache_dir=cache_dir,
                               stats_file=stats_file)

    def _write(self, lib, name, song, **kwargs):
        (lib.cache_dir / name).write_text(
            self._cache_text(song, **kwargs), encoding="utf-8")

    def _write_library(self, lib):
        self._write(lib, "a.cache", "Pack/A")
        self._write(lib, "b.cache", "Pack/B")
        self._write(lib, "c.cache", "Pack/Dup")
        self._write(lib, "d.cache", "Pack/Dup", difficulty="Challenge")
        self._write(lib, "e.cache", "Pack/E", charts=2)

    def _make_instance(self, lib):
        instance = object.__new__(loader.LibraryLoader)
        instance._load_generation = 1
        instance._snapshot_lock = threading.Lock()
        instance._load_results = queue.Queue()
        instance.root = Mock()
        instance.snapshot_store = stores.SnapshotStore(
            lib.root / "library_cache.json", app.HEADERS)
        instance.manifest_store = stores.ManifestStore(
            lib.root / "library_cache_manifest.json")
        return instance

    def _drain(self, instance):
        items = []
        while not instance._load_results.empty():
            items.append(instance._load_results.get_nowait())
        failed = [item for item in items if item[0] == "failed"]
        self.assertEqual(failed, [], f"worker failed: {failed}")
        loaded = [item for item in items if item[0] == "loaded"]
        self.assertEqual(len(loaded), 1)
        _kind, args, kwargs = loaded[0]
        return args, kwargs

    def _run_worker(self, lib, pool=False):
        instance = self._make_instance(lib)
        if pool:
            with patch.object(loader, "POOL_MIN_FILES", 1):
                instance._load_worker(lib.cache_dir, lib.stats_file,
                                      generation=1)
        else:
            instance._load_worker(lib.cache_dir, lib.stats_file, generation=1)
        return self._drain(instance)

    @staticmethod
    def _manifest_summary(lib):
        """The manifest's per-file records, minus mtime and size.

        The two libraries live in different temp dirs, so their files'
        mtimes differ; the song directory, row count and skipped-blocks
        count are what the differential test compares.
        """
        store = stores.ManifestStore(lib.root / "library_cache_manifest.json")
        result = store.read(lib.cache_dir, lib.stats_file)
        assert result.loaded, result.reason
        return {name: (entry["song_dir"], entry["rows"],
                       entry["skipped_blocks"])
                for name, entry in result.entries.items()}

    def _assert_same_delivery(self, pool, serial):
        pool_args, pool_kwargs = pool
        serial_args, serial_kwargs = serial
        self.assertEqual(pool_args, serial_args)
        for key in ("skipped_files", "files_without_charts",
                    "skipped_blocks"):
            self.assertEqual(pool_kwargs[key], serial_kwargs[key], key)

    def _save_worker_globals(self):
        """Restore the pool worker globals after a test that sets them
        in-process (the fake executor runs the initializer here)."""
        saved_scores = sources._worker_scores
        saved_index = sources._worker_edit_index

        def restore():
            sources._worker_scores = saved_scores
            sources._worker_edit_index = saved_index

        self.addCleanup(restore)

    def test_pool_and_serial_deliver_identical_rows_counts_and_manifest(self):
        serial_lib, pool_lib = self._fresh_library(), self._fresh_library()
        for lib in (serial_lib, pool_lib):
            self._write_library(lib)
        # The pool side must not fall back to serial: a pool that
        # always failed would still deliver identical rows, so the
        # comparison alone cannot tell the workers did the work
        # (Greptile finding 4, Revision 1). The spy records any
        # serial call during the pool runs and the test fails on it.
        serial_calls = []
        real_serial = loader.LibraryLoader._parse_files_serial

        def recording_serial(self, *args, **kwargs):
            serial_calls.append(1)
            return real_serial(self, *args, **kwargs)

        with patch.object(loader.LibraryLoader, "_parse_files_serial",
                          recording_serial):
            # Round 1: a full parse over identical libraries.
            pool = self._run_worker(pool_lib, pool=True)
        self.assertEqual(serial_calls, [])
        self._assert_same_delivery(pool, self._run_worker(serial_lib))
        self.assertEqual(self._manifest_summary(pool_lib),
                         self._manifest_summary(serial_lib))
        # Round 2: change one file, add one, delete one — the pool now
        # engages on the incremental parse list, which also carries the
        # duplicate-song pair (both files claim Pack/Dup, so neither is
        # reused and both are re-parsed).
        for lib in (serial_lib, pool_lib):
            (lib.cache_dir / "b.cache").write_text(
                self._cache_text("Pack/B", difficulty="Challenge"),
                encoding="utf-8")
            self._write(lib, "f.cache", "Pack/F")
            (lib.cache_dir / "e.cache").unlink()
        with patch.object(loader.LibraryLoader, "_parse_files_serial",
                          recording_serial):
            pool = self._run_worker(pool_lib, pool=True)
        self.assertEqual(serial_calls, [])
        serial = self._run_worker(serial_lib)
        self._assert_same_delivery(pool, serial)
        self.assertEqual(pool[1]["reparsed_files"],
                         serial[1]["reparsed_files"])
        self.assertEqual(pool[1]["reparsed_files"], 4)
        self.assertEqual(self._manifest_summary(pool_lib),
                         self._manifest_summary(serial_lib))

    def test_small_parse_list_never_creates_a_pool(self):
        lib = self._fresh_library()
        self._write_library(lib)
        instance = self._make_instance(lib)
        created = []

        class RecordingExecutor:
            """Records construction; any use fails loudly.

            A raising constructor would not pin anything: the worker
            treats a pool that cannot start as a pool failure and falls
            back to serial, so the load would still deliver. Recording
            construction is the seam that tells "never created" apart
            from "created and fell back".
            """

            def __init__(self, *args, **kwargs):
                created.append(1)

            def submit(self, *args, **kwargs):
                raise AssertionError("the pool must not submit below T")

            def shutdown(self, *args, **kwargs):
                raise AssertionError("the pool must not shut down below T")

        with patch.object(loader, "ProcessPoolExecutor", RecordingExecutor):
            instance._load_worker(lib.cache_dir, lib.stats_file, generation=1)
        self.assertEqual(created, [])
        args, kwargs = self._drain(instance)
        self.assertEqual(len(args[0]), 6)  # a, b, c, d, plus e's two charts
        self.assertEqual(kwargs["skipped_files"], 0)

    def test_parse_list_at_the_threshold_creates_a_pool(self):
        lib = self._fresh_library()
        self._write_library(lib)
        instance = self._make_instance(lib)
        created = []
        real_executor = loader.ProcessPoolExecutor

        class RecordingExecutor(real_executor):
            def __init__(self, *args, **kwargs):
                created.append(kwargs.get("max_workers"))
                super().__init__(*args, **kwargs)

        with patch.object(loader, "POOL_MIN_FILES", 1), \
                patch.object(loader, "ProcessPoolExecutor", RecordingExecutor):
            instance._load_worker(lib.cache_dir, lib.stats_file, generation=1)
        self.assertEqual(len(created), 1)
        args, _kwargs = self._drain(instance)
        self.assertEqual(len(args[0]), 6)

    def test_superseded_pool_scan_delivers_nothing_and_shuts_the_pool_down(self):
        lib = self._fresh_library()
        self._write_library(lib)
        instance = self._make_instance(lib)
        self._save_worker_globals()

        def bumping_as_completed(futures):
            futures = list(futures)
            yield futures[0]
            instance._load_generation = 2  # a newer Load starts mid-parse
            yield from futures[1:]

        with patch.object(loader, "POOL_MIN_FILES", 1), \
                patch.object(loader, "ProcessPoolExecutor", _FakeExecutor), \
                patch.object(loader, "as_completed", bumping_as_completed):
            instance._load_worker(lib.cache_dir, lib.stats_file, generation=1)
        kinds = []
        while not instance._load_results.empty():
            kinds.append(instance._load_results.get_nowait()[0])
        self.assertNotIn("loaded", kinds)
        self.assertNotIn("failed", kinds)
        self.assertEqual(len(_FakeExecutor.instances), 1)
        # Stale: the pending futures are cancelled explicitly and the
        # pool is shut down without waiting (Revision 1). The first
        # future ran before the bump; the rest never did.
        executor = _FakeExecutor.instances[0]
        self.assertEqual(executor.shutdown_calls, [(False, False)])
        self.assertFalse(executor.submitted[0].cancelled)
        self.assertTrue(all(f.cancelled for f in executor.submitted[1:]))

    def test_cancel_scan_during_a_pool_parse_cancels_the_futures(self):
        # cancel_scan() (Revision 1, Claude option A): the main thread
        # closing the app mid-parse bumps the generation and cancels
        # the live pool's futures, so the workers stop instead of
        # draining the queued list. The scan delivers nothing.
        lib = self._fresh_library()
        self._write_library(lib)
        instance = self._make_instance(lib)
        self._save_worker_globals()

        def cancelling_as_completed(futures):
            futures = list(futures)
            yield futures[0]
            instance.cancel_scan()
            yield from futures[1:]

        with patch.object(loader, "POOL_MIN_FILES", 1), \
                patch.object(loader, "ProcessPoolExecutor", _FakeExecutor), \
                patch.object(loader, "as_completed", cancelling_as_completed):
            instance._load_worker(lib.cache_dir, lib.stats_file, generation=1)
        kinds = []
        while not instance._load_results.empty():
            kinds.append(instance._load_results.get_nowait()[0])
        self.assertNotIn("loaded", kinds)
        self.assertNotIn("failed", kinds)
        executor = _FakeExecutor.instances[0]
        self.assertFalse(executor.submitted[0].cancelled)
        self.assertTrue(all(f.cancelled for f in executor.submitted[1:]))
        # Two shutdowns, both without waiting (Revision 4):
        # cancel_scan() closes the pool, and the stale finally closes
        # its own pool again because it cannot know cancel_scan
        # already did — shutdown is idempotent.
        self.assertEqual(executor.shutdown_calls,
                         [(False, False), (False, False)])

    def test_cancel_scan_with_no_scan_running_is_a_no_op(self):
        instance = self._make_instance(self._fresh_library())
        instance.cancel_scan()  # must not raise, and leaves no pool behind
        self.assertIsNone(instance._live_pool)
        self.assertIsNone(instance._live_futures)

    def test_stale_scan_never_cancels_the_newer_scans_pool(self):
        # Greptile re-run P1 (Revision 4): the File menu starts a
        # newer refresh while one is running, and the newer scan
        # supersedes by generation. The stale scan's finally must
        # close its OWN pool and leave the newer scan's pool alone:
        # the old code cancelled whatever the shared live refs named.
        lib = self._fresh_library()
        self._write_library(lib)
        instance = self._make_instance(lib)
        self._save_worker_globals()
        newer = []

        def superseding_as_completed(futures):
            futures = list(futures)
            yield futures[0]
            # A newer Load starts mid-parse and stores its pool in
            # the shared refs before the older scan notices it is
            # stale.
            newer_executor = _FakeExecutor()
            newer_futures = [_FakeFuture(lambda: None, ())
                             for _ in range(2)]
            newer.append((newer_executor, newer_futures))
            instance._live_pool = newer_executor
            instance._live_futures = newer_futures
            instance._load_generation = 2
            yield from futures[1:]

        with patch.object(loader, "POOL_MIN_FILES", 1), \
                patch.object(loader, "ProcessPoolExecutor", _FakeExecutor), \
                patch.object(loader, "as_completed",
                             superseding_as_completed):
            instance._load_worker(lib.cache_dir, lib.stats_file, generation=1)
        kinds = []
        while not instance._load_results.empty():
            kinds.append(instance._load_results.get_nowait()[0])
        self.assertNotIn("loaded", kinds)
        self.assertNotIn("failed", kinds)
        older = _FakeExecutor.instances[0]
        newer_executor, newer_futures = newer[0]
        # The stale scan cancelled its own pending futures and shut
        # its own pool down without waiting.
        self.assertFalse(older.submitted[0].cancelled)
        self.assertTrue(all(f.cancelled for f in older.submitted[1:]))
        self.assertEqual(older.shutdown_calls, [(False, False)])
        # The newer scan's pool was never touched, and the shared
        # refs still name it.
        self.assertEqual(newer_executor.shutdown_calls, [])
        self.assertFalse(any(f.cancelled for f in newer_futures))
        self.assertIs(instance._live_pool, newer_executor)
        self.assertIs(instance._live_futures, newer_futures)

    def test_pool_failure_cancels_the_remaining_futures_instead_of_draining_them(self):
        # Claude finding 1 (Revision 4): a future that fails for an
        # infrastructure reason must not make the pool drain the whole
        # queued list before the serial fallback re-parses it — the
        # failed path cancels this scan's remaining futures and shuts
        # the pool down without waiting.
        lib = self._fresh_library()
        self._write_library(lib)
        instance = self._make_instance(lib)
        self._save_worker_globals()

        class FailingFutureExecutor(_FakeExecutor):
            def submit(self, fn, *args):
                if str(args[1]).endswith("b.cache"):
                    return _FakeFuture(
                        fn, args, error=RuntimeError("transport failed"))
                return super().submit(fn, args)

        with patch.object(loader, "POOL_MIN_FILES", 1), \
                patch.object(loader, "ProcessPoolExecutor",
                             FailingFutureExecutor), \
                patch.object(loader, "as_completed",
                             lambda fs: iter(list(fs))):
            instance._load_worker(lib.cache_dir, lib.stats_file, generation=1)
        args, kwargs = self._drain(instance)
        self.assertEqual(len(args[0]), 6)  # b.cache's row is present
        self.assertEqual(kwargs["skipped_files"], 0)
        executor = _FakeExecutor.instances[0]
        # The first future ran; the failing one and the rest were
        # cancelled instead of draining.
        self.assertFalse(executor.submitted[0].cancelled)
        self.assertTrue(all(f.cancelled for f in executor.submitted[1:]))
        self.assertEqual(executor.shutdown_calls, [(False, False)])

    def test_cancel_scan_during_submission_cancels_the_queued_futures(self):
        # Claude finding 3 (Revision 4): _live_futures is shared
        # with cancel_scan() before the first submit and grows as
        # futures are submitted, so a close mid-submission cancels
        # what is already queued. The old code assigned the list
        # only after the whole submit loop, so cancel_scan() found
        # nothing to cancel.
        lib = self._fresh_library()
        self._write_library(lib)
        instance = self._make_instance(lib)
        self._save_worker_globals()
        seen = []

        class CancellingSubmitExecutor(_FakeExecutor):
            def submit(self, fn, *args):
                future = super().submit(fn, args)
                if len(self.submitted) == 2:
                    # The main thread closes the app mid-submission.
                    visible = list(
                        getattr(instance, "_live_futures", None) or [])
                    instance.cancel_scan()
                    seen.append((visible, self.submitted[0].cancelled))
                return future

        with patch.object(loader, "POOL_MIN_FILES", 1), \
                patch.object(loader, "ProcessPoolExecutor",
                             CancellingSubmitExecutor), \
                patch.object(loader, "as_completed",
                             lambda fs: iter(list(fs))):
            instance._load_worker(lib.cache_dir, lib.stats_file, generation=1)
        kinds = []
        while not instance._load_results.empty():
            kinds.append(instance._load_results.get_nowait()[0])
        self.assertNotIn("loaded", kinds)
        self.assertNotIn("failed", kinds)
        # At the moment cancel_scan() ran, the first future was
        # already visible in the live list and already cancelled.
        self.assertEqual(len(seen), 1)
        visible, first_cancelled = seen[0]
        executor = _FakeExecutor.instances[0]
        self.assertEqual(visible, [executor.submitted[0]])
        self.assertTrue(first_cancelled)

    def test_pool_retries_a_file_whose_future_fails_outside_the_parse(self):
        # A future that raises for an infrastructure reason — not a
        # parse failure — must be retried serially, not counted as an
        # unreadable file (Lane D P1, Revision 1): only the dedicated
        # PoolParseError means the file itself is bad.
        lib = self._fresh_library()
        self._write_library(lib)
        instance = self._make_instance(lib)
        self._save_worker_globals()

        class FailingFutureExecutor(_FakeExecutor):
            def submit(self, fn, *args):
                if str(args[1]).endswith("b.cache"):
                    return _FakeFuture(
                        fn, args, error=RuntimeError("transport failed"))
                return super().submit(fn, args)

        with patch.object(loader, "POOL_MIN_FILES", 1), \
                patch.object(loader, "ProcessPoolExecutor",
                             FailingFutureExecutor), \
                patch.object(loader, "as_completed",
                             lambda fs: iter(list(fs))):
            instance._load_worker(lib.cache_dir, lib.stats_file, generation=1)
        args, kwargs = self._drain(instance)
        self.assertEqual(len(args[0]), 6)  # b.cache's row is present
        self.assertEqual(kwargs["skipped_files"], 0)
        self.assertIn("b.cache", self._manifest_summary(lib))

    def test_parse_files_does_not_spawn_a_pool_for_a_stale_scan(self):
        # Superseded during phase 1: _parse_files must not pay the
        # spawn cost for a scan that will deliver nothing (Revision 1).
        lib = self._fresh_library()
        self._write_library(lib)
        instance = self._make_instance(lib)
        created = []

        class RecordingExecutor:
            def __init__(self, *args, **kwargs):
                created.append(1)

            def submit(self, *args, **kwargs):
                raise AssertionError("a stale scan must not submit")

            def shutdown(self, *args, **kwargs):
                raise AssertionError("a stale scan must not shut down")

        instance._load_generation = 2  # a newer Load superseded this scan
        with patch.object(loader, "POOL_MIN_FILES", 1), \
                patch.object(loader, "ProcessPoolExecutor", RecordingExecutor):
            result = instance._parse_files(
                [(1, "a.cache", None)], lib.cache_dir, {}, {}, {}, {},
                generation=1, done_base=0, total=1)
        self.assertIsNone(result)
        self.assertEqual(created, [])

    def test_all_reused_refresh_reports_the_final_total(self):
        # An all-reused refresh parses nothing, so no parse report
        # ever covers total — the bar would sit at the initial zero
        # until the snapshot phase (Greptile finding 5 / Claude
        # finding 3, Revision 1). The final total is reported here.
        lib = self._fresh_library()
        self._write(lib, "a.cache", "Pack/A")
        self._write(lib, "b.cache", "Pack/B")
        self._write(lib, "e.cache", "Pack/E", charts=2)
        self._run_worker(lib)  # first load builds snapshot + manifest
        instance = self._make_instance(lib)
        instance._load_worker(lib.cache_dir, lib.stats_file, generation=1)
        kinds = []
        while not instance._load_results.empty():
            kinds.append(instance._load_results.get_nowait())
        progress = [item for item in kinds if item[0] == "progress"]
        self.assertEqual(progress, [("progress", 0, 3, 1),
                                    ("progress", 3, 3, 1)])
        loaded = [item for item in kinds if item[0] == "loaded"]
        self.assertEqual(len(loaded), 1)
        self.assertEqual(len(loaded[0][1][0]), 4)  # a, b, plus e's two charts
        self.assertEqual(loaded[0][2]["skipped_files"], 0)

    def test_pool_creation_failure_falls_back_to_serial(self):
        lib = self._fresh_library()
        self._write_library(lib)
        instance = self._make_instance(lib)

        def no_pool(*args, **kwargs):
            raise RuntimeError("spawn unavailable")

        with patch.object(loader, "POOL_MIN_FILES", 1), \
                patch.object(loader, "ProcessPoolExecutor", no_pool):
            instance._load_worker(lib.cache_dir, lib.stats_file, generation=1)
        args, kwargs = self._drain(instance)
        self.assertEqual(len(args[0]), 6)
        self.assertEqual(kwargs["skipped_files"], 0)

    def test_broken_process_pool_falls_back_to_serial_for_the_rest(self):
        lib = self._fresh_library()
        self._write_library(lib)
        instance = self._make_instance(lib)
        self._save_worker_globals()

        class CrashingExecutor(_FakeExecutor):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                self._count = 0

            def submit(self, fn, *args):
                self._count += 1
                if self._count == 1:
                    return _FakeFuture(
                        fn, args, error=BrokenProcessPool("worker died"))
                return super().submit(fn, args)

        with patch.object(loader, "POOL_MIN_FILES", 1), \
                patch.object(loader, "ProcessPoolExecutor", CrashingExecutor), \
                patch.object(loader, "as_completed",
                             lambda fs: iter(list(fs))):
            instance._load_worker(lib.cache_dir, lib.stats_file, generation=1)
        args, kwargs = self._drain(instance)
        self.assertEqual(len(args[0]), 6)
        self.assertEqual(kwargs["skipped_files"], 0)
        self.assertEqual(len(_FakeExecutor.instances), 1)
        self.assertEqual(len(_FakeExecutor.instances[0].shutdown_calls), 1)

    def test_pool_path_counts_a_failed_file_and_skips_it(self):
        lib = self._fresh_library()
        self._write_library(lib)
        instance = self._make_instance(lib)
        self._save_worker_globals()
        real_parse = sources.parse_cache_file

        def failing_parse(path, scores, edit_index=None, machine_scores=None,
                          machine_edit_index=None):
            if path.name == "b.cache":
                raise ValueError("boom")
            return real_parse(path, scores, edit_index, machine_scores,
                              machine_edit_index)

        with patch.object(loader, "POOL_MIN_FILES", 1), \
                patch.object(loader, "ProcessPoolExecutor", _FakeExecutor), \
                patch.object(loader, "as_completed",
                             lambda fs: iter(list(fs))), \
                patch.object(sources, "parse_cache_file", failing_parse):
            instance._load_worker(lib.cache_dir, lib.stats_file, generation=1)
        args, kwargs = self._drain(instance)
        rows = args[0]
        self.assertEqual(len(rows), 5)  # b.cache's row is missing
        self.assertEqual(kwargs["skipped_files"], 1)
        # A failed file is not recorded in the manifest, so the next
        # refresh re-parses it.
        self.assertNotIn("b.cache", self._manifest_summary(lib))
        calls = []

        def counting_parse(path, scores, edit_index=None, machine_scores=None,
                           machine_edit_index=None):
            calls.append(path.name)
            return sources.parse_cache_file(path, scores, edit_index,
                                            machine_scores, machine_edit_index)

        instance2 = self._make_instance(lib)
        with patch.object(loader, "parse_cache_file", counting_parse):
            instance2._load_worker(lib.cache_dir, lib.stats_file, generation=1)
        # b.cache (failed, no manifest entry) plus the duplicate pair
        # c/d.cache, which the duplicate rule re-parses on every refresh.
        self.assertEqual(sorted(calls), ["b.cache", "c.cache", "d.cache"])

    def test_pool_constants_exist_and_the_threshold_is_honoured(self):
        self.assertIsInstance(loader.POOL_WORKERS, int)
        self.assertGreaterEqual(loader.POOL_WORKERS, 1)
        # Capped at 8: warm pass 4 favoured 4 workers, but cold pass 4
        # (Revision 3) reversed it — 37.32 s at 4, 23.63 s at 8 and
        # 25.33 s at 16, against a 124.93 s cold serial parse — and 8
        # costs only ~0.3 s warm, so 8 is the cap.
        self.assertLessEqual(loader.POOL_WORKERS, 8)
        self.assertIsInstance(loader.POOL_MIN_FILES, int)
        self.assertGreater(loader.POOL_MIN_FILES, 1)
        # The constants are module level, not settings or constructor
        # inputs: the loader's constructor takes no pool inputs
        # (proposal 0020, §4.4), and the existing construction tests pin
        # that input list.
        self.assertNotIn("pool_workers", LoaderConstructionTests.INPUTS)
        self.assertNotIn("pool_min_files", LoaderConstructionTests.INPUTS)
        # No chunksize constant: D3's submit-plus-as_completed submits
        # one future per file, so the 32-file chunks §4.2 sketches have
        # no role (see the constants' comment in library_loader.py).
        self.assertFalse(hasattr(loader, "POOL_CHUNK_SIZE"))
