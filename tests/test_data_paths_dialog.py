"""Tests for the Data paths dialog component (proposal 0009 Step 3).

Headless: the dialog is built bare or with Mock widgets, so these run
without a display. The live dialog tests stay in
tests/test_library_librarian.py, which the windows-ui job runs; this
file is covered by the ubuntu jobs, which run the whole suite.
"""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from unittest.mock import Mock

from itgmania_library.data_paths_dialog import DataPathsDialog


class DataPathsPopupTests(unittest.TestCase):
    """The first-run Data paths popup (UI redesign): maybe_show_first_run
    opens it once at startup only when no snapshot is loaded and the paths
    are not both usable, with the note naming the situation."""

    @staticmethod
    def make_dialog(cache_dir, stats_file):
        dialog = DataPathsDialog(
            parent=Mock(), cache_var=Mock(), stats_var=Mock(),
            install_songs_var=Mock(), courses_var=Mock(),
            load_callback=Mock(), save_settings=Mock(),
            button_factory=Mock(), entry_factory=Mock(), dpi_scale=1.0,
            paths_match_loaded=Mock(return_value=True))
        dialog.cache_var.get.return_value = str(cache_dir)
        dialog.stats_var.get.return_value = str(stats_file)
        dialog.open = Mock()
        return dialog

    def test_first_run_opens_with_the_first_run_note(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            dialog = self.make_dialog(root / "Cache" / "Songs", root / "Stats.xml")
            dialog.maybe_show_first_run(snapshot_loaded=False, had_saved_paths=False)
        dialog.open.assert_called_once_with(
            note=DataPathsDialog._DATA_PATHS_FIRST_RUN_NOTE)

    def test_dead_saved_paths_get_the_dead_note(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            dialog = self.make_dialog(root / "Cache" / "Songs", root / "Stats.xml")
            dialog.maybe_show_first_run(snapshot_loaded=False, had_saved_paths=True)
        dialog.open.assert_called_once_with(
            note=DataPathsDialog._DATA_PATHS_DEAD_NOTE)

    def test_no_popup_when_a_snapshot_is_loaded(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            dialog = self.make_dialog(root / "Cache" / "Songs", root / "Stats.xml")
            dialog.maybe_show_first_run(snapshot_loaded=True, had_saved_paths=True)
        dialog.open.assert_not_called()

    def test_no_popup_when_both_paths_are_usable(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cache_dir = root / "Cache" / "Songs"
            cache_dir.mkdir(parents=True)
            stats_file = root / "Stats.xml"
            stats_file.write_text("<Stats/>")
            dialog = self.make_dialog(cache_dir, stats_file)
            dialog.maybe_show_first_run(snapshot_loaded=False, had_saved_paths=False)
        dialog.open.assert_not_called()

    def test_popup_shows_only_once_per_session(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            dialog = self.make_dialog(root / "Cache" / "Songs", root / "Stats.xml")
            dialog.maybe_show_first_run(snapshot_loaded=False, had_saved_paths=False)
            dialog.maybe_show_first_run(snapshot_loaded=False, had_saved_paths=False)
        dialog.open.assert_called_once()


class DataPathsNoteTests(unittest.TestCase):
    """The Data paths dialog's note line (set_note): it shows the note above
    the path rows when there is one, hides the label when there is not, and
    does nothing when the dialog is closed."""

    @staticmethod
    def make_dialog(note=None, form=None):
        dialog = object.__new__(DataPathsDialog)
        dialog.dpi_scale = 1.0
        if note is not None:
            dialog._data_paths_note = note
        if form is not None:
            dialog._data_paths_form = form
        return dialog

    def test_no_dialog_open_is_a_no_op(self):
        dialog = self.make_dialog()
        dialog.set_note("anything")  # no error, no label

    def test_non_empty_note_is_shown_above_the_form(self):
        note, form = Mock(), Mock()
        dialog = self.make_dialog(note, form)

        dialog.set_note("The cache folder was not found.")

        note.configure.assert_called_once_with(
            text="The cache folder was not found.")
        note.pack.assert_called_once()
        self.assertIs(note.pack.call_args.kwargs["before"], form)
        note.pack_forget.assert_not_called()

    def test_empty_note_hides_the_label(self):
        note = Mock()
        dialog = self.make_dialog(note, Mock())

        dialog.set_note("")

        note.configure.assert_called_once_with(text="")
        note.pack_forget.assert_called_once()
        note.pack.assert_not_called()


class PathsChangedTests(unittest.TestCase):
    """paths_changed: the note the dialog should show when the paths may
    have moved — empty when they match the loaded snapshot, the differ note
    when they have moved away from it."""

    @staticmethod
    def make_dialog(match):
        dialog = object.__new__(DataPathsDialog)
        dialog.paths_match_loaded = Mock(return_value=match)
        return dialog

    def test_matching_paths_have_no_note(self):
        dialog = self.make_dialog(match=True)
        self.assertEqual(dialog.paths_changed(), "")

    def test_differing_paths_get_the_differ_note(self):
        dialog = self.make_dialog(match=False)
        self.assertEqual(
            dialog.paths_changed(), DataPathsDialog._DATA_PATHS_DIFFER_NOTE)


class ChooseInstallSongsTests(unittest.TestCase):
    """choose_install_songs (Proposal 0025, D6): the stored value is
    always a Songs folder — picking the exe stores <install>/Songs,
    picking the install root stores its Songs folder, picking a Songs
    folder stores it — and a pick that is neither gets a note instead
    of being stored; cancelling changes nothing."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)

    @staticmethod
    def make_dialog():
        dialog = object.__new__(DataPathsDialog)
        dialog.install_songs_var = Mock()
        dialog.save_settings = Mock()
        dialog.set_note = Mock()
        return dialog

    def test_picking_a_songs_folder_stores_it(self):
        songs = self.base / "Songs"
        songs.mkdir()
        dialog = self.make_dialog()
        with mock.patch(
                "itgmania_library.data_paths_dialog.filedialog") as fd:
            fd.askopenfilename.return_value = ""
            fd.askdirectory.return_value = str(songs)
            dialog.choose_install_songs()
        dialog.install_songs_var.set.assert_called_once_with(str(songs))
        dialog.save_settings.assert_called_once_with()
        dialog.set_note.assert_not_called()

    def test_picking_an_install_root_stores_its_songs_folder(self):
        root = self.base / "install"
        (root / "Songs").mkdir(parents=True)
        dialog = self.make_dialog()
        with mock.patch(
                "itgmania_library.data_paths_dialog.filedialog") as fd:
            fd.askopenfilename.return_value = ""
            fd.askdirectory.return_value = str(root)
            dialog.choose_install_songs()
        dialog.install_songs_var.set.assert_called_once_with(
            str(root / "Songs"))
        dialog.save_settings.assert_called_once_with()
        dialog.set_note.assert_not_called()

    def test_picking_the_exe_stores_its_songs_folder(self):
        root = self.base / "install"
        (root / "Songs").mkdir(parents=True)
        exe = root / "Program" / "ITGmania.exe"
        exe.parent.mkdir(parents=True)
        exe.write_text("fake exe")
        dialog = self.make_dialog()
        with mock.patch(
                "itgmania_library.data_paths_dialog.filedialog") as fd:
            fd.askopenfilename.return_value = str(exe)
            dialog.choose_install_songs()
        dialog.install_songs_var.set.assert_called_once_with(
            str(root / "Songs"))
        dialog.save_settings.assert_called_once_with()
        fd.askdirectory.assert_not_called()
        dialog.set_note.assert_not_called()

    def test_picking_an_exe_without_a_songs_folder_shows_a_note(self):
        root = self.base / "bare-install"
        exe = root / "Program" / "ITGmania.exe"
        exe.parent.mkdir(parents=True)
        exe.write_text("fake exe")
        dialog = self.make_dialog()
        with mock.patch(
                "itgmania_library.data_paths_dialog.filedialog") as fd:
            fd.askopenfilename.return_value = str(exe)
            dialog.choose_install_songs()
        dialog.set_note.assert_called_once_with(
            DataPathsDialog._INSTALL_SONGS_INVALID_EXE_NOTE)
        dialog.install_songs_var.set.assert_not_called()
        dialog.save_settings.assert_not_called()
        fd.askdirectory.assert_not_called()

    def test_picking_a_folder_that_is_neither_shows_a_note(self):
        bare = self.base / "bare"
        bare.mkdir()
        dialog = self.make_dialog()
        with mock.patch(
                "itgmania_library.data_paths_dialog.filedialog") as fd:
            fd.askopenfilename.return_value = ""
            fd.askdirectory.return_value = str(bare)
            dialog.choose_install_songs()
        dialog.set_note.assert_called_once_with(
            DataPathsDialog._INSTALL_SONGS_INVALID_FOLDER_NOTE)
        dialog.install_songs_var.set.assert_not_called()
        dialog.save_settings.assert_not_called()

    def test_cancelling_changes_nothing(self):
        dialog = self.make_dialog()
        with mock.patch(
                "itgmania_library.data_paths_dialog.filedialog") as fd:
            fd.askopenfilename.return_value = ""
            fd.askdirectory.return_value = ""
            dialog.choose_install_songs()
        dialog.install_songs_var.set.assert_not_called()
        dialog.save_settings.assert_not_called()
        dialog.set_note.assert_not_called()


class ChooseCoursesTests(unittest.TestCase):
    """choose_courses (Proposal 0040): Browse stores the pick and
    starts in the currently resolved folder when one exists;
    cancelling changes nothing; Load never requires the row."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)

    @staticmethod
    def make_dialog(provider_result=(None, None)):
        dialog = object.__new__(DataPathsDialog)
        dialog.courses_var = Mock()
        dialog.save_settings = Mock()
        dialog._courses_dir_provider = Mock(
            return_value=provider_result)
        return dialog

    def test_picking_a_folder_stores_it_and_saves(self):
        courses = self.base / "Courses"
        courses.mkdir()
        dialog = self.make_dialog()
        with mock.patch(
                "itgmania_library.data_paths_dialog.filedialog") as fd:
            fd.askdirectory.return_value = str(courses)
            dialog.choose_courses()
        dialog.courses_var.set.assert_called_once_with(str(courses))
        dialog.save_settings.assert_called_once_with()
        # No resolved folder: no initialdir is passed.
        self.assertNotIn(
            "initialdir", fd.askdirectory.call_args.kwargs)

    def test_browse_starts_in_the_resolved_folder(self):
        resolved = self.base / "Derived"
        resolved.mkdir()
        dialog = self.make_dialog((str(resolved), "cache"))
        with mock.patch(
                "itgmania_library.data_paths_dialog.filedialog") as fd:
            fd.askdirectory.return_value = ""
            dialog.choose_courses()
        self.assertEqual(
            fd.askdirectory.call_args.kwargs["initialdir"],
            str(resolved))
        dialog.courses_var.set.assert_not_called()
        dialog.save_settings.assert_not_called()

    def test_browse_ignores_a_resolved_folder_that_is_gone(self):
        dialog = self.make_dialog(
            (str(self.base / "gone"), "setting"))
        with mock.patch(
                "itgmania_library.data_paths_dialog.filedialog") as fd:
            fd.askdirectory.return_value = ""
            dialog.choose_courses()
        self.assertNotIn(
            "initialdir", fd.askdirectory.call_args.kwargs)

    def test_load_succeeds_with_courses_empty_or_nowhere(self):
        cache_dir = self.base / "Cache" / "Songs"
        cache_dir.mkdir(parents=True)
        stats_file = self.base / "Stats.xml"
        stats_file.write_text("<Stats/>")
        for courses in ("", str(self.base / "gone")):
            with self.subTest(courses=courses):
                dialog = object.__new__(DataPathsDialog)
                dialog.cache_var = Mock(
                    get=Mock(return_value=str(cache_dir)))
                dialog.stats_var = Mock(
                    get=Mock(return_value=str(stats_file)))
                dialog.courses_var = Mock(
                    get=Mock(return_value=courses))
                dialog.load_callback = Mock()
                dialog._data_paths_window = None
                dialog._load()
                dialog.load_callback.assert_called_once_with()



class _Var:
    def __init__(self, value=""):
        self.value = value
        self.set_calls = 0

    def get(self):
        return self.value

    def set(self, value):
        self.set_calls += 1
        self.value = value


class DataPathsCloseTests(unittest.TestCase):
    def make(self, opened):
        dialog = object.__new__(DataPathsDialog)
        dialog.cache_var = _Var(opened[0])
        dialog.stats_var = _Var(opened[1])
        dialog.install_songs_var = _Var(opened[2])
        dialog.courses_var = _Var(opened[3])
        dialog.save_settings = Mock()
        dialog._opened_paths = opened
        dialog._data_paths_window = None
        return dialog

    def test_cancel_restores_required_keeps_optional(self):
        dialog = self.make(("good-cache", "good-stats", "", ""))
        dialog.cache_var.set("bad")
        dialog.stats_var.set("")
        dialog.courses_var.set("my-courses")
        dialog.close()
        self.assertEqual(dialog.cache_var.get(), "good-cache")
        self.assertEqual(dialog.stats_var.get(), "good-stats")
        self.assertEqual(dialog.courses_var.get(), "my-courses")
        dialog.save_settings.assert_called_once()

    def test_cancel_unchanged_saves_nothing(self):
        dialog = self.make(("", "", "", ""))
        dialog.close()
        dialog.save_settings.assert_not_called()

    def test_browse_then_cancel_restores_saved_required(self):
        dialog = self.make(("good-cache", "good-stats", "", ""))
        dialog._saved_while_open = False
        with mock.patch(
                "itgmania_library.data_paths_dialog.filedialog") as fd:
            fd.askopenfilename.return_value = "picked-stats"
            dialog.choose_stats()
        dialog.save_settings.reset_mock()
        dialog.close()
        self.assertEqual(dialog.stats_var.get(), "good-stats")
        # Saved again after restoring, so the picked path does
        # not survive in the settings file.
        dialog.save_settings.assert_called_once()

    def test_browse_then_cancel_keeps_originals_in_settings_file(self):
        # End to end through a real settings file, for both
        # required pickers: Browse saves the pick at once, so
        # Cancel must save again after restoring, or the picked
        # path survives on disk (Claude/ChatGPT-6, Revision 3).
        for picker, dialog_method, key in (
                ("askdirectory", "choose_cache", "cache_dir"),
                ("askopenfilename", "choose_stats", "stats_file")):
            with self.subTest(picker=picker), \
                    tempfile.TemporaryDirectory() as tmp:
                settings = Path(tmp) / "settings.json"
                dialog = self.make(
                    ("good-cache", "good-stats", "", ""))
                dialog._saved_while_open = False

                def save():
                    settings.write_text(json.dumps({
                        "cache_dir": dialog.cache_var.get(),
                        "stats_file": dialog.stats_var.get(),
                    }))

                dialog.save_settings = save
                save()
                with mock.patch(
                        "itgmania_library.data_paths_dialog.filedialog"
                ) as fd:
                    getattr(fd, picker).return_value = "picked"
                    getattr(dialog, dialog_method)()
                self.assertEqual(
                    json.loads(settings.read_text())[key], "picked")
                dialog.close()
                saved = json.loads(settings.read_text())
                self.assertEqual(saved["cache_dir"], "good-cache")
                self.assertEqual(saved["stats_file"], "good-stats")

    def test_load_close_keeps_required(self):
        dialog = self.make(("old", "old", "", ""))
        dialog.cache_var.set("new")
        dialog.close(keep_required=True)
        self.assertEqual(dialog.cache_var.get(), "new")
        dialog.save_settings.assert_called_once()


    def test_cancel_unchanged_does_not_set_required_vars(self):
        # A same-value set fires the loader's write trace and
        # replaces the status line, so a no-edit Cancel must
        # not set the required vars at all (Greptile, Rev 5).
        dialog = self.make(("good-cache", "good-stats", "", ""))
        dialog.close()
        self.assertEqual(dialog.cache_var.set_calls, 0)
        self.assertEqual(dialog.stats_var.set_calls, 0)
        dialog.save_settings.assert_not_called()

    def test_optional_browse_then_cancel_discards_typed_required(self):
        # An optional-path Browse saves all four live values,
        # so picking the already-configured Courses folder
        # after typing a bad Cache must not leave the typed
        # path on disk when Cancel restores it (Greptile).
        dialog = self.make(
            ("good-cache", "good-stats", "", "my-courses"))
        dialog._saved_while_open = False
        dialog.cache_var.set("typed-bad")
        with mock.patch(
                "itgmania_library.data_paths_dialog.filedialog") as fd:
            fd.askdirectory.return_value = "my-courses"
            dialog.choose_courses()
        dialog.save_settings.reset_mock()
        dialog.close()
        self.assertEqual(dialog.cache_var.get(), "good-cache")
        dialog.save_settings.assert_called_once()

    def test_install_browse_then_cancel_discards_typed_required(self):
        # Same rule through the Install Songs folder picker.
        with tempfile.TemporaryDirectory() as tmp:
            songs = Path(tmp) / "Songs"
            songs.mkdir()
            dialog = self.make(
                ("good-cache", "good-stats", str(songs), ""))
            dialog._saved_while_open = False
            dialog.stats_var.set("typed-bad")
            with mock.patch(
                    "itgmania_library.data_paths_dialog.filedialog"
            ) as fd:
                fd.askopenfilename.return_value = ""
                fd.askdirectory.return_value = tmp
                dialog.choose_install_songs()
            dialog.save_settings.reset_mock()
            dialog.close()
            self.assertEqual(dialog.stats_var.get(), "good-stats")
            dialog.save_settings.assert_called_once()


    def test_install_exe_browse_then_cancel_discards_typed(self):
        # The exe branch of the Install Songs picker saves the
        # same way, so it carries the same Cancel rule.
        dialog = self.make(
            ("good-cache", "good-stats", "install-songs", ""))
        dialog._saved_while_open = False
        dialog.cache_var.set("typed-bad")
        with mock.patch(
                "itgmania_library.data_paths_dialog.filedialog") as fd, \
                mock.patch(
                    "itgmania_library.data_paths_dialog"
                    ".install_songs_dir_for_exe",
                    return_value=Path("install-songs")):
            fd.askopenfilename.return_value = "ITGmania.exe"
            dialog.choose_install_songs()
        dialog.save_settings.reset_mock()
        dialog.close()
        self.assertEqual(dialog.cache_var.get(), "good-cache")
        dialog.save_settings.assert_called_once()

    def test_switch_delivery_then_cancel_keeps_new_stats(self):
        # #416 plain: the dialog opened during a switch, the
        # delivery set the new Stats and saved; Cancel must keep
        # the new profile's path and save once, not restore the
        # old Stats in the box over the new one in the file.
        dialog = self.make(("good-cache", "old-stats", "", ""))
        dialog.note_external_stats("new-stats")
        dialog.stats_var.set("new-stats")
        dialog.close()
        self.assertEqual(dialog.cache_var.get(), "good-cache")
        self.assertEqual(dialog.stats_var.get(), "new-stats")
        dialog.save_settings.assert_called_once()

    def test_switch_delivery_then_cancel_discards_typed_cache_in_file(self):
        # #416 typed-Cache variant, end to end through a real
        # settings file: the delivery's save captures the typed
        # bad Cache, so Cancel must save again after restoring
        # or the bad path survives on disk.
        with tempfile.TemporaryDirectory() as tmp:
            settings = Path(tmp) / "settings.json"
            dialog = self.make(("good-cache", "old-stats", "", ""))

            def save():
                settings.write_text(json.dumps({
                    "cache_dir": dialog.cache_var.get(),
                    "stats_file": dialog.stats_var.get(),
                }))

            dialog.save_settings = save
            save()
            dialog.cache_var.set("typed-bad")
            dialog.note_external_stats("new-stats")
            dialog.stats_var.set("new-stats")
            save()  # the delivery's save, typed Cache included
            self.assertEqual(
                json.loads(settings.read_text())["cache_dir"],
                "typed-bad")
            dialog.close()
            saved = json.loads(settings.read_text())
            self.assertEqual(saved["cache_dir"], "good-cache")
            self.assertEqual(saved["stats_file"], "new-stats")
            self.assertEqual(dialog.cache_var.get(), "good-cache")
            self.assertEqual(dialog.stats_var.get(), "new-stats")

    def test_switch_delivery_then_cancel_keeps_optional_and_new_stats(self):
        # #416 optional variant: Cancel's kept-difference save
        # must write the new Stats, not silently undo the
        # switch's persistence.
        dialog = self.make(("good-cache", "old-stats", "", ""))
        dialog.courses_var.set("my-courses")
        dialog.note_external_stats("new-stats")
        dialog.stats_var.set("new-stats")
        dialog.close()
        self.assertEqual(dialog.stats_var.get(), "new-stats")
        self.assertEqual(dialog.courses_var.get(), "my-courses")
        dialog.save_settings.assert_called_once()

    def test_external_stats_note_while_closed_is_a_no_op(self):
        dialog = self.make(("good-cache", "old-stats", "", ""))
        dialog._opened_paths = None
        dialog.note_external_stats("new-stats")
        self.assertIsNone(dialog._opened_paths)
        dialog.close()
        self.assertEqual(dialog.stats_var.get(), "old-stats")
        dialog.save_settings.assert_not_called()

    def test_cancel_after_external_save_discards_typed_required(self):
        # A save the dialog does not know about — a moved song
        # page, Advanced Search, or course builder window
        # saving its geometry while the dialog is open —
        # captures a typed required path into the settings
        # file. Cancel restores the box, so it must save
        # again or the mistyped path survives on disk and the
        # next start uses it (Claude, PR #420 Revision 1).
        for var_name, key in (("cache_var", "cache_dir"),
                              ("stats_var", "stats_file")):
            with self.subTest(var=var_name), \
                    tempfile.TemporaryDirectory() as tmp:
                settings = Path(tmp) / "settings.json"
                dialog = self.make(
                    ("good-cache", "good-stats", "", ""))

                def save():
                    settings.write_text(json.dumps({
                        "cache_dir": dialog.cache_var.get(),
                        "stats_file": dialog.stats_var.get(),
                    }))

                dialog.save_settings = save
                save()
                getattr(dialog, var_name).set("typed-bad")
                save()  # the external geometry save
                self.assertEqual(
                    json.loads(settings.read_text())[key],
                    "typed-bad")
                dialog.close()
                saved = json.loads(settings.read_text())
                self.assertEqual(saved["cache_dir"], "good-cache")
                self.assertEqual(saved["stats_file"], "good-stats")
                self.assertEqual(dialog.cache_var.get(), "good-cache")
                self.assertEqual(dialog.stats_var.get(), "good-stats")

    def test_first_run_cancel_typed_saves_nothing(self):
        # Restoring to all-empty opened values must not write
        # empty path keys: a first-run Cancel still saves
        # nothing, even after typing.
        dialog = self.make(("", "", "", ""))
        dialog.cache_var.set("typed")
        dialog.close()
        self.assertEqual(dialog.cache_var.get(), "")
        dialog.save_settings.assert_not_called()

    def test_first_run_detected_cache_cancel_typed_saves_nothing(self):
        # The usual first run: setup pre-fills the cache row
        # from auto-detection but finds no Stats.xml, so the
        # opened values are (cache, "", "", ""). Restoring a
        # typed Stats row must not save, or the next start
        # reports saved paths that no longer exist although
        # the user never saved any.
        dialog = self.make(("detected-cache", "", "", ""))
        dialog.stats_var.set("typed")
        dialog.close()
        self.assertEqual(dialog.cache_var.get(), "detected-cache")
        self.assertEqual(dialog.stats_var.get(), "")
        dialog.save_settings.assert_not_called()

    def test_settings_saved_note_makes_first_run_cancel_save(self):
        # Proposal 0042: a course queue report saving while the
        # dialog is open captures the typed Stats path; the
        # note marks it saved-while-open, so Cancel saves once
        # after restoring even though Stats opened empty (the
        # first-run case the restored-row rule does not cover).
        dialog = self.make(("detected-cache", "", "", ""))
        dialog.stats_var.set("typed")
        dialog.note_settings_saved()
        dialog.close()
        self.assertEqual(dialog.cache_var.get(), "detected-cache")
        self.assertEqual(dialog.stats_var.get(), "")
        dialog.save_settings.assert_called_once()

    def test_settings_saved_note_while_closed_is_a_no_op(self):
        dialog = self.make(("good-cache", "good-stats", "", ""))
        dialog._opened_paths = None
        dialog.note_settings_saved()
        dialog.close()
        self.assertEqual(dialog.stats_var.get(), "good-stats")
        dialog.save_settings.assert_not_called()

    def test_load_close_after_switch_delivery_keeps_required(self):
        dialog = self.make(("good-cache", "old-stats", "", ""))
        dialog.cache_var.set("typed-cache")
        dialog.note_external_stats("new-stats")
        dialog.stats_var.set("new-stats")
        dialog.close(keep_required=True)
        self.assertEqual(dialog.cache_var.get(), "typed-cache")
        self.assertEqual(dialog.stats_var.get(), "new-stats")
        dialog.save_settings.assert_called_once()


if __name__ == "__main__":
    unittest.main()
