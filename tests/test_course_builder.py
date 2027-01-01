"""Tests for the course builder component (course_builder.py)."""
import os
import tempfile
from collections import namedtuple
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from itgmania_library import course_builder
from itgmania_library import library_course
from itgmania_library import row_tints
from itgmania_library import theme
from itgmania_library.course_builder import CourseBuilder
from itgmania_library.library_fonts import load_fonts
from itgmania_library.window_placement import WindowPlacement
from tests.window_fakes import main_window_fake, no_work_area, settle_opening


_work_area_patch = None


def setUpModule():
    global _work_area_patch
    _work_area_patch = no_work_area()


def tearDownModule():
    _work_area_patch.stop()


def make_builder(entries=(), library_rows=()):
    """A CourseBuilder with fake state and no real window (the object.__new__ idiom)."""
    builder = object.__new__(CourseBuilder)
    builder.window = Mock()
    builder.entries = list(entries)
    builder._last_removal = None
    builder._placement = WindowPlacement(Mock(), 1.0)
    builder.title_var = None
    builder._tint = row_tints.SelectedRowTint(None)  # as __init__ leaves it (issue #92)
    builder._status = Mock()
    builder._library_rows = lambda: list(library_rows)
    builder._filtered_rows = None
    builder._playlist_names = None
    builder._playlist_records = None
    builder._chart_picks = None
    builder._chart_choices = None
    builder._display_order_rows = None
    builder._courses_dir_provider = None
    builder._open_data_paths = None
    builder.parent = Mock()
    builder._saved_queue = None
    builder._report_queue = None
    builder._library_loaded_cb = None
    builder._queue_last_persisted = None
    builder._queue_pending = None
    builder._queue_pending_error = ""
    builder._queue_seam_baseline = None
    builder._queue_held = False
    builder._queue_persistence_disabled = False
    builder._queue_mutation_report = False
    builder._queue_status_note = None
    builder._suppress_title_report = False
    builder._title_report_due = False
    builder._title_debounce_id = None
    builder._management_dialog = None
    builder._dialog_status_var = Mock()
    builder._status_text = None
    builder._status_scroll = None
    builder._status_width = None
    builder._preview_labels = []
    builder._buttons = {}
    builder._move_menu = None
    builder._course_menu = None
    builder._save_button = None
    builder._heading_var = None
    builder._document = None
    builder._current_path = None
    builder._baseline_bytes = None
    builder._baseline_hash = None
    builder._baseline_identities = ()
    builder._effect_baseline = None
    builder._effect_baseline_rows = None
    builder._effect_baseline_details = None
    builder._effect_baseline_applies = []
    builder._next_identity = 0
    builder._details = library_course.CourseDetails()
    builder._details_dialog = None
    builder._details_vars = {}
    builder._details_browse_buttons = {}
    builder._details_buttons = {}
    builder._details_gain_entry = None
    builder._entry_dialog = None
    builder._entry_vars = {}
    builder._entry_widgets = {}
    builder._entry_buttons = {}
    builder._entry_index = None
    builder._special_menu = None
    builder._special_dialog = None
    builder._special_kind = None
    builder._special_vars = {}
    builder._special_widgets = {}
    builder._special_buttons = {}
    builder.count_var = None
    builder.tree = None
    return builder


class SelectorMisreadBuilderTests(unittest.TestCase):
    """Issue #424: the builder preview and save refuse."""

    def test_hash_pack_chart_blocks_preview_and_save(self):
        row = {"Pack": "#Pack", "Title": "Song",
               "Type": "dance-single", "Difficulty": "Medium",
               "Meter": "9", "Time": 100,
               "Course path": "#Pack/Song", "Chart": ""}
        builder = make_builder([row], [row])
        builder._preview_labels = [Mock(), Mock(), Mock()]
        builder._refresh_preview()
        lines = [label.configure.call_args.kwargs["text"]
                 for label in builder._preview_labels]
        self.assertTrue(any("starts with '#'" in line
                            for line in lines))
        mock_mb = Mock()
        with patch.object(course_builder, "messagebox",
                          mock_mb):
            self.assertFalse(builder.validate())
        mock_mb.showerror.assert_called_once()
        self.assertIn(
            "starts with '#'",
            mock_mb.showerror.call_args[0][1])
        # Removing the row clears the block.
        builder.entries = [{
            **row, "Pack": "Pack",
            "Course path": "Pack/Song"}]
        with patch.object(course_builder, "messagebox",
                          Mock()):
            self.assertTrue(builder.validate())


    def test_open_report_counts_malformed_entries(self):
        builder = make_queue_builder([])
        builder.title_var = _TitleVar()
        builder._confirm_discard = Mock(return_value=True)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "mine.crs"
            path.write_bytes(
                b"#COURSE:Mine;\n"
                b"#SONG:#Pack/Song:Medium:;\n"
                b"#SONG:#Other/Song:Hard:;\n")
            builder._open_course_path(str(path))
        self.assertIn(
            "2 malformed entries are dropped by the game.",
            builder._dialog_status_var.set.call_args[0][0])


class CourseBuilderValidationTests(unittest.TestCase):
    def test_validate_course_entries_delegates_and_rejects_unsafe_comments(self):
        builder = make_builder([{"Course path": "Pack/Song", "Difficulty": "Hard", "Type": "dance-single"}])

        mock_mb = Mock()
        with patch.object(course_builder, "messagebox", mock_mb):
            valid = builder.validate("Bad // Title")
            self.assertFalse(valid)
            mock_mb.showerror.assert_called_once()
            self.assertIn("//", mock_mb.showerror.call_args[0][1])

    def test_validate_course_entries_accepts_clean_entries(self):
        builder = make_builder([{"Course path": "Pack/Song", "Difficulty": "Hard", "Type": "dance-single"}])

        mock_mb = Mock()
        with patch.object(course_builder, "messagebox", mock_mb):
            valid = builder.validate("Clean Title")
            self.assertTrue(valid)
            mock_mb.showerror.assert_not_called()

    def _validate(self, entries, *title_argument):
        """Run validate with a fake message box; return (result, mock message box)."""
        builder = make_builder(entries)
        mock_mb = Mock()
        with patch.object(course_builder, "messagebox", mock_mb):
            return builder.validate(*title_argument), mock_mb

    def test_append_flow_validates_without_a_title(self):
        # Appending to an existing course calls validate() with no title, so a missing title
        # must not be reported as an error.
        entry = {"Course path": "Pack/Song", "Difficulty": "Hard", "Type": "dance-single"}
        valid, mock_mb = self._validate([entry])
        self.assertTrue(valid)
        mock_mb.showerror.assert_not_called()

        valid, mock_mb = self._validate([])
        self.assertFalse(valid)
        self.assertEqual(mock_mb.showerror.call_args[0][1], "Add at least one chart to the course.")

        valid, mock_mb = self._validate([{**entry, "Course path": "Pack//Song"}])
        self.assertFalse(valid)
        self.assertIn("//", mock_mb.showerror.call_args[0][1])

    def _validate_with_library(self, entries, library_rows, answer=True):
        """Run validate against a library; return (result, mock message box)."""
        builder = make_builder(entries, library_rows)
        mock_mb = Mock()
        mock_mb.askyesno.return_value = answer
        with patch.object(course_builder, "messagebox", mock_mb):
            return builder.validate("Title"), mock_mb

    def test_validate_warns_about_an_entry_matched_by_another_chart_type(self):
        entry = {"Course path": "Pack/Song", "Title": "Song", "Difficulty": "Hard", "Type": "dance-single"}
        library = [entry, {"Course path": "Pack/Song", "Title": "Song",
                           "Difficulty": "Hard", "Type": "dance-double"}]

        valid, mock_mb = self._validate_with_library([entry], library, answer=False)
        self.assertFalse(valid)  # the user said no: nothing is saved
        mock_mb.askyesno.assert_called_once()
        title, description = mock_mb.askyesno.call_args[0][:2]
        self.assertEqual(title, "Ambiguous chart entries")
        self.assertIn("Song — Hard", description)

        valid, _ = self._validate_with_library([entry], library, answer=True)
        self.assertTrue(valid)

    def test_validate_warns_about_an_edit_matched_by_a_second_edit(self):
        entry = {"Course path": "Pack/Song", "Title": "Song", "Difficulty": "Edit", "Type": "dance-single"}
        library = [entry, {"Course path": "Pack/Song", "Title": "Song",
                           "Difficulty": "Edit", "Type": "dance-single"}]
        valid, mock_mb = self._validate_with_library([entry], library, answer=False)
        self.assertFalse(valid)
        self.assertEqual(mock_mb.askyesno.call_args[0][0], "Ambiguous chart entries")
        self.assertIn("Song — Edit", mock_mb.askyesno.call_args[0][1])

    def test_validate_offers_no_ambiguity_notice_for_unique_charts(self):
        entry = {"Course path": "Pack/Song", "Title": "Song", "Difficulty": "Hard", "Type": "dance-single"}
        library = [entry, {"Course path": "Pack/Song", "Title": "Song",
                           "Difficulty": "Challenge", "Type": "dance-single"}]
        valid, mock_mb = self._validate_with_library([entry], library)
        self.assertTrue(valid)
        mock_mb.askyesno.assert_not_called()

    def test_validate_mixed_type_confirmation_still_fires_without_ambiguity(self):
        entries = [
            {"Course path": "Pack/One", "Title": "One", "Difficulty": "Hard", "Type": "dance-single"},
            {"Course path": "Pack/Two", "Title": "Two", "Difficulty": "Hard", "Type": "dance-double"},
        ]
        valid, mock_mb = self._validate_with_library(entries, entries, answer=False)
        self.assertFalse(valid)
        mock_mb.askyesno.assert_called_once()
        self.assertEqual(mock_mb.askyesno.call_args[0][0], "Mixed chart types")

    def test_save_new_stops_before_the_file_dialog_when_the_warning_is_declined(self):
        entry = {"Course path": "Pack/Song", "Title": "Song", "Difficulty": "Hard", "Type": "dance-single"}
        library = [entry, {"Course path": "Pack/Song", "Title": "Song",
                           "Difficulty": "Hard", "Type": "dance-double"}]
        builder = make_builder([entry], library)
        builder.title_var = Mock(get=Mock(return_value="My Course"))
        mock_fd = Mock()
        mock_mb = Mock()
        mock_mb.askyesno.return_value = False
        with patch.object(course_builder, "filedialog", mock_fd), patch.object(course_builder, "messagebox", mock_mb):
            builder.save_new()
        mock_fd.asksaveasfilename.assert_not_called()

    def test_every_validation_error_uses_the_same_dialog_title(self):
        entry = {"Course path": "Pack/Song", "Difficulty": "Hard", "Type": "dance-single"}
        cases = (
            ([entry], "Bad // Title"),
            ([entry], "Bad: Title"),
            ([], "Title"),
            ([{**entry, "Difficulty": ""}], "Title"),
            ([{**entry, "Course path": "Pack;Song"}], "Title"),
        )
        titles = set()
        for entries, title in cases:
            with self.subTest(title=title, entries=entries):
                valid, mock_mb = self._validate(entries, title)
                self.assertFalse(valid)
                mock_mb.showerror.assert_called_once()
                titles.add(mock_mb.showerror.call_args[0][0])
        self.assertEqual(len(titles), 1)

    def test_export_course_writes_formatted_new_course(self):
        with tempfile.TemporaryDirectory() as directory:
            out_file = Path(directory) / "test_course.crs"
            builder = make_builder([
                {"Course path": "Pack/SongA", "Difficulty": "Hard", "Type": "dance-single"},
                {"Course path": "Pack/SongB", "Difficulty": "Challenge", "Type": "dance-single"},
            ])
            builder.title_var = Mock(get=Mock(return_value="My Epic Course"))

            mock_fd = Mock(asksaveasfilename=Mock(return_value=str(out_file)))
            mock_mb = Mock()

            with patch.object(course_builder, "filedialog", mock_fd), patch.object(course_builder, "messagebox", mock_mb):
                builder.save_new()

            mock_mb.showerror.assert_not_called()
            mock_mb.showinfo.assert_called_once()
            self.assertTrue(out_file.is_file())
            written_content = out_file.read_text(encoding="utf-8")
            expected_body = library_course.format_new_course(
                "My Epic Course",
                library_course.course_song_lines(builder.entries)
            )
            self.assertEqual(written_content, expected_body)
            self.assertIn("Saved course with 2 charts", builder._status.set.call_args[0][0])

    def test_export_course_blank_title_shows_validation_error(self):
        builder = make_builder([{"Course path": "Pack/SongA", "Difficulty": "Hard", "Type": "dance-single"}])
        builder.title_var = Mock(get=Mock(return_value="   "))

        mock_fd = Mock()
        mock_mb = Mock()

        with patch.object(course_builder, "filedialog", mock_fd), patch.object(course_builder, "messagebox", mock_mb):
            builder.save_new()

        mock_mb.showerror.assert_called_once_with(
            "Course problem", "Enter a title for this course.", parent=builder.window
        )
        mock_fd.asksaveasfilename.assert_not_called()

    def test_append_course_appends_course_song_lines(self):
        with tempfile.TemporaryDirectory() as directory:
            crs_file = Path(directory) / "existing.crs"
            crs_file.write_text("#COURSE:Existing;\n#SONG:Pack/SongA:Hard:;\n", encoding="utf-8")

            builder = make_builder([
                {"Course path": "Pack/SongB", "Difficulty": "Challenge", "Type": "dance-single"},
            ])

            mock_fd = Mock(askopenfilename=Mock(return_value=str(crs_file)))
            mock_mb = Mock()

            with patch.object(course_builder, "filedialog", mock_fd), patch.object(course_builder, "messagebox", mock_mb):
                builder.append_to_existing()

            mock_mb.showerror.assert_not_called()
            mock_mb.showinfo.assert_called_once()
            content = crs_file.read_text(encoding="utf-8")
            self.assertEqual(
                content,
                "#COURSE:Existing;\n#SONG:Pack/SongA:Hard:;\n#SONG:Pack/SongB:Challenge:;\n"
            )
            self.assertIn("Appended 1 charts", builder._status.set.call_args[0][0])


class CourseBuilderDialogTests(unittest.TestCase):
    def test_open_dialog_binds_escape(self):
        builder = CourseBuilder(
            parent=main_window_fake(),
            status=Mock(),
            button_factory=Mock(return_value=Mock()),
            selected_rows=lambda: [],
            library_rows=lambda: [],
        )

        mock_window = Mock()
        bindings = {}
        def mock_bind(seq, func):
            bindings[seq] = func
        mock_window.bind.side_effect = mock_bind
        mock_tk = Mock()
        mock_tk.Toplevel.return_value = mock_window
        mock_ttk = Mock()

        with patch.object(course_builder, "tk", mock_tk), patch.object(course_builder, "ttk", mock_ttk):
            builder.open_dialog()

        self.assertIn("<Escape>", bindings)
        # The window takes keyboard focus itself, so Escape reaches it without a click first.
        mock_window.focus_force.assert_called_once()
        mock_messagebox = Mock()
        with patch.object(course_builder, "messagebox", mock_messagebox):
            # Empty queue: closes at once, no question.
            res_esc = bindings["<Escape>"]()
            self.assertEqual(res_esc, "break")
            mock_window.destroy.assert_called_once()
            mock_messagebox.askyesno.assert_not_called()

            # Queued charts, user answers No: the window stays open.
            mock_window.destroy.reset_mock()
            builder.entries = [{"Title": "A"}, {"Title": "B"}]
            mock_messagebox.askyesno.return_value = False
            self.assertEqual(bindings["<Escape>"](), "break")
            mock_messagebox.askyesno.assert_called_once()
            mock_window.destroy.assert_not_called()

            # Queued charts, user answers Yes: the window closes.
            mock_messagebox.askyesno.return_value = True
            self.assertEqual(bindings["<Escape>"](), "break")
            mock_window.destroy.assert_called_once()

    def test_open_dialog_prepopulates_the_queue_from_selected_rows(self):
        rows = [
            {"Pack": "PackA", "Title": "Song A", "Type": "dance-single", "Difficulty": "Hard",
             "Meter": "10", "Time": 120, "Course path": "PackA/Song A"},
            {"Pack": "PackA", "Title": "Song B", "Type": "dance-single", "Difficulty": "Expert",
             "Meter": "12", "Time": 150, "Course path": "PackA/Song B"},
        ]
        builder = CourseBuilder(
            parent=main_window_fake(),
            status=Mock(),
            button_factory=Mock(return_value=Mock()),
            selected_rows=lambda: rows,
            library_rows=lambda: [],
        )
        mock_window = Mock()
        mock_tk = Mock()
        mock_tk.Toplevel.return_value = mock_window
        mock_ttk = Mock()
        # refresh_queue unpacks the tree's children with *, so a bare Mock is not enough.
        mock_ttk.Treeview.return_value.get_children.return_value = ()

        with patch.object(course_builder, "tk", mock_tk), patch.object(course_builder, "ttk", mock_ttk):
            builder.open_dialog()

        self.assertEqual(builder.entries, rows)
        self.assertEqual(builder.tree.insert.call_count, 2)

    def test_open_dialog_configures_tints_and_delete_keys(self):
        builder = CourseBuilder(
            parent=main_window_fake(),
            status=Mock(),
            button_factory=Mock(return_value=Mock()),
            selected_rows=lambda: [],
            library_rows=lambda: [],
        )
        mock_window = Mock()
        mock_tk = Mock()
        mock_tk.Toplevel.return_value = mock_window
        mock_ttk = Mock()
        mock_tree = mock_ttk.Treeview.return_value
        mock_tree.get_children.return_value = ()

        with patch.object(course_builder, "tk", mock_tk), patch.object(course_builder, "ttk", mock_ttk):
            builder.open_dialog()

        configured = {call.args[0]: call.kwargs.get("foreground")
                      for call in mock_tree.tag_configure.call_args_list}
        for name, color in theme.DIFFICULTY_COLORS.items():
            self.assertEqual(configured.get(f"diff_{name}"), color)
        self.assertEqual(configured.get("diff_unknown"), theme.DIFFICULTY_COLOR_UNKNOWN)
        self.assertEqual(configured.get("selected_row"), theme.TEXT_ON_ACCENT)

        bindings = {call.args[0]: call.args[1] for call in mock_tree.bind.call_args_list}
        self.assertIn("<Delete>", bindings)
        self.assertIn("<BackSpace>", bindings)
        self.assertIn("<<TreeviewSelect>>", bindings)

        # The Delete handler removes the selected entry and keeps a selection (issue #39).
        builder.entries = [queue_row("A"), queue_row("B")]
        mock_tree.selection.return_value = ("0",)
        self.assertEqual(bindings["<Delete>"](), "break")
        self.assertEqual([row["Title"] for row in builder.entries], ["B"])
        mock_tree.selection_set.assert_called_once_with("0")

    def test_open_dialog_wires_the_x_button_to_the_same_close_prompt(self):
        builder = CourseBuilder(
            parent=main_window_fake(),
            status=Mock(),
            button_factory=Mock(return_value=Mock()),
            selected_rows=lambda: [],
            library_rows=lambda: [],
        )
        mock_window = Mock()
        bindings = {}
        mock_window.bind.side_effect = lambda seq, func: bindings.__setitem__(seq, func)
        protocols = {}
        mock_window.protocol.side_effect = lambda name, func: protocols.__setitem__(name, func)
        mock_tk = Mock()
        mock_tk.Toplevel.return_value = mock_window
        mock_ttk = Mock()
        mock_ttk.Treeview.return_value.get_children.return_value = ()

        with patch.object(course_builder, "tk", mock_tk), patch.object(course_builder, "ttk", mock_ttk):
            builder.open_dialog()

        self.assertIn("WM_DELETE_WINDOW", protocols)
        self.assertIs(protocols["WM_DELETE_WINDOW"], bindings["<Escape>"])
        mock_messagebox = Mock()
        with patch.object(course_builder, "messagebox", mock_messagebox):
            # Empty queue: the X closes at once, no question, exactly like Escape.
            self.assertEqual(protocols["WM_DELETE_WINDOW"](), "break")
            mock_window.destroy.assert_called_once()
            mock_messagebox.askyesno.assert_not_called()

            # Queued charts, user answers No: the window stays open.
            mock_window.destroy.reset_mock()
            builder.entries = [{"Title": "A"}]
            mock_messagebox.askyesno.return_value = False
            protocols["WM_DELETE_WINDOW"]()
            mock_messagebox.askyesno.assert_called_once()
            mock_window.destroy.assert_not_called()

    def test_opening_the_course_builder_when_already_open_raises_it_and_gives_it_focus(self):
        builder = CourseBuilder(
            parent=main_window_fake(),
            status=Mock(),
            button_factory=Mock(return_value=Mock()),
            selected_rows=lambda: [],
            library_rows=lambda: [],
        )
        existing = Mock()
        existing.winfo_exists.return_value = True
        builder.window = existing
        mock_tk = Mock()
        with patch.object(course_builder, "tk", mock_tk):
            builder.open_dialog()
        existing.lift.assert_called_once()
        existing.focus_force.assert_called_once()
        mock_tk.Toplevel.assert_not_called()  # no second window

    def test_a_new_builder_has_working_tint_state_before_any_dialog_opens(self):
        builder = make_builder()
        builder._tint.reset(["0", "2"])
        builder._tint.note_selected("3")
        builder._tint.on_select()  # no tree yet: nothing to read, and it must not raise
        self.assertEqual(builder._tint.items, {"0", "2", "3"})

    def test_reopening_the_dialog_forgets_which_rows_were_selected_last_time(self):
        builder = CourseBuilder(
            parent=main_window_fake(),
            status=Mock(),
            button_factory=Mock(return_value=Mock()),
            selected_rows=lambda: [],
            library_rows=lambda: [],
        )
        builder._tint.items = {"1", "3"}  # left over from a dialog that was closed with rows selected
        mock_tk = Mock()
        mock_ttk = Mock()
        mock_ttk.Treeview.return_value.get_children.return_value = ()

        with patch.object(course_builder, "tk", mock_tk), patch.object(course_builder, "ttk", mock_ttk):
            builder.open_dialog()

        self.assertEqual(builder._tint.items, set())


def queue_row(title, difficulty="Hard"):
    return {"Pack": "PackA", "Title": title, "Type": "dance-single", "Difficulty": difficulty,
            "Meter": "10", "Time": 60, "Course path": f"PackA/{title}"}


def make_queue_builder(titles):
    """A builder holding one entry per title, with a fake queue tree (refresh unpacks
    the tree's children with *, so get_children returns a real empty tuple)."""
    builder = make_builder([queue_row(title) for title in titles])
    builder.tree = Mock()
    builder.tree.get_children.return_value = ()
    builder.tree.selection.return_value = ()
    builder.count_var = Mock()
    return builder


class CourseQueueTests(unittest.TestCase):
    def test_remove_entries_keeps_selection_at_the_removed_position(self):
        builder = make_queue_builder(["A", "B", "C", "D", "E"])
        builder.tree.selection.return_value = ("1",)

        builder.remove_entries()

        self.assertEqual([row["Title"] for row in builder.entries], ["A", "C", "D", "E"])
        builder.tree.selection_set.assert_called_once_with("1")  # C slid into B's slot

    def test_remove_entries_selects_the_new_last_entry_when_the_tail_is_removed(self):
        builder = make_queue_builder(["A", "B", "C", "D", "E"])
        builder.tree.selection.return_value = ("4",)

        builder.remove_entries()

        self.assertEqual([row["Title"] for row in builder.entries], ["A", "B", "C", "D"])
        builder.tree.selection_set.assert_called_once_with("3")

    def test_remove_entries_with_several_selected_keeps_the_first_gap_selected(self):
        builder = make_queue_builder(["A", "B", "C", "D", "E"])
        builder.tree.selection.return_value = ("1", "2")

        builder.remove_entries()

        self.assertEqual([row["Title"] for row in builder.entries], ["A", "D", "E"])
        builder.tree.selection_set.assert_called_once_with("1")

    def test_remove_entries_emptying_the_queue_selects_nothing(self):
        builder = make_queue_builder(["A", "B"])
        builder.tree.selection.return_value = ("0", "1")

        builder.remove_entries()

        self.assertEqual(builder.entries, [])
        builder.tree.selection_set.assert_not_called()

    def test_refresh_queue_tints_each_row_by_difficulty(self):
        builder = make_queue_builder([])
        builder.entries = [queue_row("A", "Hard"), queue_row("B", "Edit"), queue_row("C", "Unlisted")]

        builder.refresh_queue()

        tags = [call.kwargs["tags"] for call in builder.tree.insert.call_args_list]
        self.assertEqual(tags, [("diff_Hard",), ("diff_Edit",), ("diff_unknown",)])

    def test_refresh_queue_borns_a_kept_selection_with_the_white_tag(self):
        builder = make_queue_builder(["A", "B", "C"])

        builder.refresh_queue([1])

        tags = [call.kwargs["tags"] for call in builder.tree.insert.call_args_list]
        self.assertEqual(tags, [("diff_Hard",), ("diff_Hard", "selected_row"), ("diff_Hard",)])
        self.assertEqual(builder._tint.items, {"1"})



class CourseReloadTests(unittest.TestCase):
    def _builder(self, titles, window_exists=True):
        builder = make_queue_builder(titles)
        builder.window = Mock()
        builder.window.winfo_exists.return_value = window_exists
        return builder

    def test_reload_without_an_open_dialog_does_nothing(self):
        builder = self._builder(["A"])
        builder.window = None
        mock_mb = Mock()
        with patch.object(course_builder, "messagebox", mock_mb):
            builder.on_library_reloaded()
        mock_mb.askyesno.assert_not_called()
        self.assertEqual(len(builder.entries), 1)

    def test_reload_with_a_closed_window_or_empty_queue_does_nothing(self):
        mock_mb = Mock()
        with patch.object(course_builder, "messagebox", mock_mb):
            closed = self._builder(["A"], window_exists=False)
            closed.on_library_reloaded()
            empty = self._builder([])
            empty.on_library_reloaded()
        mock_mb.askyesno.assert_not_called()

    def test_reload_keeps_the_queue_when_the_user_says_no(self):
        builder = self._builder(["A", "B"])
        mock_mb = Mock()
        mock_mb.askyesno.return_value = False
        with patch.object(course_builder, "messagebox", mock_mb):
            builder.on_library_reloaded()
        mock_mb.askyesno.assert_called_once()
        self.assertEqual([row["Title"] for row in builder.entries], ["A", "B"])

    def test_reload_clears_the_queue_when_the_user_says_yes(self):
        builder = self._builder(["A", "B"])
        mock_mb = Mock()
        mock_mb.askyesno.return_value = True
        with patch.object(course_builder, "messagebox", mock_mb):
            builder.on_library_reloaded()
        self.assertEqual(builder.entries, [])
        builder.count_var.set.assert_called_once_with("0 charts · 0:00 total")


class CourseAppExitTests(unittest.TestCase):
    def _builder(self, titles, window_exists=True):
        builder = make_queue_builder(titles)
        builder.window = Mock()
        builder.window.winfo_exists.return_value = window_exists
        return builder

    def test_exit_without_an_open_dialog_needs_no_prompt(self):
        builder = self._builder(["A"])
        builder.window = None
        mock_mb = Mock()
        with patch.object(course_builder, "messagebox", mock_mb):
            self.assertTrue(builder.confirm_discard_for_app_exit())
        mock_mb.askyesno.assert_not_called()
        self.assertEqual(len(builder.entries), 1)

    def test_exit_with_a_closed_window_or_empty_queue_needs_no_prompt(self):
        mock_mb = Mock()
        with patch.object(course_builder, "messagebox", mock_mb):
            closed = self._builder(["A"], window_exists=False)
            self.assertTrue(closed.confirm_discard_for_app_exit())
            empty = self._builder([])
            self.assertTrue(empty.confirm_discard_for_app_exit())
        mock_mb.askyesno.assert_not_called()

    def test_exit_is_cancelled_when_the_user_says_no(self):
        builder = self._builder(["A", "B"])
        mock_mb = Mock()
        mock_mb.askyesno.return_value = False
        with patch.object(course_builder, "messagebox", mock_mb):
            self.assertFalse(builder.confirm_discard_for_app_exit())
        mock_mb.askyesno.assert_called_once()
        title, description = mock_mb.askyesno.call_args[0][:2]
        self.assertEqual(title, "Discard course queue?")
        self.assertIn("2 queued chart(s)", description)
        self.assertIs(mock_mb.askyesno.call_args.kwargs["parent"], builder.window)
        self.assertEqual([row["Title"] for row in builder.entries], ["A", "B"])

    def test_exit_proceeds_when_the_user_says_yes(self):
        builder = self._builder(["A"])
        mock_mb = Mock()
        mock_mb.askyesno.return_value = True
        with patch.object(course_builder, "messagebox", mock_mb):
            self.assertTrue(builder.confirm_discard_for_app_exit())
        mock_mb.askyesno.assert_called_once()


class CourseUndoRemoveTests(unittest.TestCase):
    """Issue #85, option A: single-step undo for queue removals."""

    def _builder(self, titles):
        builder = make_queue_builder(titles)
        builder.window = Mock()
        builder.window.winfo_exists.return_value = True
        return builder

    @staticmethod
    def _titles(builder):
        return [row["Title"] for row in builder.entries]

    def test_undo_restores_a_single_removal_at_its_position(self):
        builder = self._builder(["A", "B", "C"])
        builder.tree.selection.return_value = ("1",)
        builder.remove_entries()
        self.assertEqual(self._titles(builder), ["A", "C"])
        builder.tree.selection_set.reset_mock()

        builder.undo_remove()

        self.assertEqual(self._titles(builder), ["A", "B", "C"])
        builder.tree.selection_set.assert_called_once_with("1")

    def test_undo_restores_a_nonadjacent_multiselection(self):
        builder = self._builder(["A", "B", "C", "D"])
        builder.tree.selection.return_value = ("0", "2")
        builder.remove_entries()
        self.assertEqual(self._titles(builder), ["B", "D"])
        builder.tree.selection_set.reset_mock()

        builder.undo_remove()

        self.assertEqual(self._titles(builder), ["A", "B", "C", "D"])
        builder.tree.selection_set.assert_called_once_with("0", "2")

    def test_a_second_removal_replaces_the_remembered_one(self):
        builder = self._builder(["A", "B", "C"])
        builder.tree.selection.return_value = ("1",)
        builder.remove_entries()
        builder.tree.selection.return_value = ("1",)
        builder.remove_entries()
        self.assertEqual(self._titles(builder), ["A"])

        builder.undo_remove()
        self.assertEqual(self._titles(builder), ["A", "C"])
        builder.undo_remove()
        self.assertEqual(self._titles(builder), ["A", "C"])

    def test_undo_with_nothing_remembered_is_a_noop(self):
        builder = self._builder(["A", "B"])
        builder.undo_remove()
        self.assertEqual(self._titles(builder), ["A", "B"])

    def test_adding_entries_forgets_the_removal(self):
        builder = self._builder(["A", "B"])
        builder._selected_rows = lambda: [queue_row("D")]
        builder.tree.selection.return_value = ("0",)
        builder.remove_entries()
        builder.add_selected()
        self.assertEqual(self._titles(builder), ["B", "D"])

        builder.undo_remove()
        self.assertEqual(self._titles(builder), ["B", "D"])

    def test_moving_an_entry_forgets_the_removal(self):
        builder = self._builder(["A", "B", "C"])
        builder.tree.selection.return_value = ("0",)
        builder.remove_entries()
        builder.tree.selection.return_value = ("0",)
        builder.move_entry(1)
        self.assertEqual(self._titles(builder), ["C", "B"])

        builder.undo_remove()
        self.assertEqual(self._titles(builder), ["C", "B"])

    def test_a_reload_clear_forgets_the_removal(self):
        builder = self._builder(["A", "B"])
        builder.tree.selection.return_value = ("0",)
        builder.remove_entries()
        mock_mb = Mock()
        mock_mb.askyesno.return_value = True
        with patch.object(course_builder, "messagebox", mock_mb):
            builder.on_library_reloaded()
        self.assertEqual(builder.entries, [])

        builder.undo_remove()
        self.assertEqual(builder.entries, [])

    def test_a_reload_with_an_emptied_queue_forgets_the_removal(self):
        builder = self._builder(["A", "B"])
        builder.tree.selection.return_value = ("0", "1")
        builder.remove_entries()
        self.assertEqual(builder.entries, [])
        mock_mb = Mock()
        with patch.object(course_builder, "messagebox", mock_mb):
            builder.on_library_reloaded()
        mock_mb.askyesno.assert_not_called()  # nothing queued, so nothing to ask

        builder.undo_remove()
        self.assertEqual(builder.entries, [])

    def test_keeping_the_queue_at_reload_keeps_the_removal_undoable(self):
        builder = self._builder(["A", "B"])
        builder.tree.selection.return_value = ("0",)
        builder.remove_entries()
        mock_mb = Mock()
        mock_mb.askyesno.return_value = False
        with patch.object(course_builder, "messagebox", mock_mb):
            builder.on_library_reloaded()
        self.assertEqual(self._titles(builder), ["B"])

        builder.undo_remove()
        self.assertEqual(self._titles(builder), ["A", "B"])

    def test_open_dialog_binds_ctrl_z_and_offers_an_undo_button(self):
        button_factory = Mock(return_value=Mock())
        builder = CourseBuilder(
            parent=main_window_fake(),
            status=Mock(),
            button_factory=button_factory,
            selected_rows=lambda: [],
            library_rows=lambda: [],
        )
        mock_tk = Mock()
        mock_tk.Toplevel.return_value = Mock()
        mock_ttk = Mock()
        mock_tree = mock_ttk.Treeview.return_value
        mock_tree.get_children.return_value = ()

        with patch.object(course_builder, "tk", mock_tk), patch.object(course_builder, "ttk", mock_ttk):
            builder.open_dialog()

        self.assertIn("Undo remove", [call.args[1] for call in button_factory.call_args_list])
        bindings = {call.args[0]: call.args[1] for call in mock_tree.bind.call_args_list}
        self.assertIn("<Control-z>", bindings)
        # Caps Lock makes Tk report the key as "Z", so the capital must be bound too.
        self.assertIn("<Control-Z>", bindings)

        for undo_binding in ("<Control-z>", "<Control-Z>"):
            builder.entries = [queue_row("A"), queue_row("B")]
            mock_tree.selection.return_value = ("0",)
            bindings["<Delete>"]()
            self.assertEqual(self._titles(builder), ["B"])
            self.assertEqual(bindings[undo_binding](), "break")
            self.assertEqual(self._titles(builder), ["A", "B"])


class CourseGeometryTests(unittest.TestCase):
    """Window geometry memory (issue #25, proposal 0003): restore on open, report on close."""

    def open_builder(self, saved_geometry=None, report_geometry=None,
                     vroot=(0, 0, 1920, 1080), dpi_scale=1.0):
        parent = main_window_fake(vroot=vroot)
        builder = CourseBuilder(
            parent=parent,
            status=Mock(),
            button_factory=Mock(return_value=Mock()),
            selected_rows=lambda: [],
            library_rows=lambda: [],
            saved_geometry=saved_geometry,
            report_geometry=report_geometry,
            dpi_scale=dpi_scale,
        )
        mock_window = Mock()
        bindings = {}
        mock_window.bind.side_effect = lambda seq, func: bindings.__setitem__(seq, func)
        mock_tk = Mock()
        mock_tk.Toplevel.return_value = mock_window
        with patch.object(course_builder, "tk", mock_tk), \
                patch.object(course_builder, "ttk", Mock()):
            builder.open_dialog()
        return builder, mock_window, bindings

    def test_the_builder_hands_its_minimum_size_to_the_placement(self):
        # Issue #244: the opening rule floors the size at the window's
        # minimum, so the placement must know it.
        builder = CourseBuilder(
            parent=main_window_fake(),
            status=Mock(),
            button_factory=Mock(return_value=Mock()),
            selected_rows=lambda: [],
            library_rows=lambda: [],
        )
        self.assertEqual(builder._placement._min_size, theme.COURSE_BUILDER_MIN_SIZE)

    def test_open_restores_the_saved_geometry_when_its_position_is_visible(self):
        _builder, mock_window, _bindings = self.open_builder(saved_geometry="900x620+30+40")
        mock_window.geometry.assert_called_once_with("900x620+30+40")

    def test_open_scales_the_saved_geometry_at_150_percent(self):
        _builder, mock_window, _bindings = self.open_builder(saved_geometry="900x620+30+40", dpi_scale=1.5)
        mock_window.geometry.assert_called_once_with("1350x930+45+60")

    def test_open_scales_the_theme_default_without_a_saved_geometry(self):
        _builder, mock_window, _bindings = self.open_builder(dpi_scale=1.5)
        mock_window.geometry.assert_called_once_with("1500x930+100+10")

    def test_open_scales_the_minimum_size(self):
        _builder, mock_window, _bindings = self.open_builder(dpi_scale=1.5)
        mock_window.minsize.assert_called_once_with(1080, 660)

    def test_open_uses_the_scaled_threshold_for_a_narrow_sliver(self):
        # 120 physical pixels would show at the unscaled 100 px threshold
        # but not at the scaled 150 px one, so the position is dropped.
        _builder, mock_window, _bindings = self.open_builder(
            saved_geometry="900x620+-820+40", dpi_scale=1.5)
        mock_window.geometry.assert_called_once_with("1350x930+175+10")

    def test_save_window_geometry_reports_canonical_units(self):
        report = Mock()
        builder, mock_window, _bindings = self.open_builder(report_geometry=report,
                                                            dpi_scale=1.5)
        settle_opening(mock_window, "1500x930+100+10")
        mock_window.geometry.return_value = "1350x930+45+60"
        builder.save_window_geometry()
        report.assert_called_once_with("900x620+30+40")
        self.assertEqual(builder._placement.saved_geometry, "900x620+30+40")

    def test_open_uses_the_theme_default_without_a_saved_geometry(self):
        _builder, mock_window, _bindings = self.open_builder()
        mock_window.geometry.assert_called_once_with("1000x620+350+165")

    def test_open_falls_back_to_the_saved_size_centered_when_the_saved_position_is_off_screen(self):
        # The remembered monitor is gone: the position falls outside the virtual desktop.
        _builder, mock_window, _bindings = self.open_builder(saved_geometry="900x620+5000+40")
        mock_window.geometry.assert_called_once_with("900x620+400+165")

    def test_open_falls_back_to_the_saved_size_centered_when_only_a_sliver_would_show(self):
        # Top-left technically on the desktop, but almost the whole window beyond the edge.
        _builder, mock_window, _bindings = self.open_builder(saved_geometry="900x620+1919+40")
        mock_window.geometry.assert_called_once_with("900x620+400+165")
        _builder, mock_window, _bindings = self.open_builder(saved_geometry="900x620+40+1070")
        mock_window.geometry.assert_called_once_with("900x620+400+165")

    def test_open_restores_a_window_hanging_slightly_off_an_edge(self):
        # Mostly visible, just overhanging: it comes back exactly as it was left.
        _builder, mock_window, _bindings = self.open_builder(saved_geometry="900x620+-30+40")
        mock_window.geometry.assert_called_once_with("900x620+-30+40")

    def test_open_falls_back_when_the_title_bar_would_be_above_the_screen(self):
        # Plenty of the body would show, but with the title bar above every
        # monitor there is nothing to grab, so the position is not restored.
        _builder, mock_window, _bindings = self.open_builder(saved_geometry="900x620+100+-500")
        mock_window.geometry.assert_called_once_with("900x620+400+165")
        # A top edge within a few pixels of the desktop's top still counts as grabbable.
        _builder, mock_window, _bindings = self.open_builder(saved_geometry="900x620+100+-16")
        mock_window.geometry.assert_called_once_with("900x620+100+-16")

    def test_open_restores_a_negative_position_on_a_monitor_left_of_the_primary(self):
        # Virtual desktop starts at x=-1920; Tk's "+-" spelling must survive the round trip.
        _builder, mock_window, _bindings = self.open_builder(
            saved_geometry="900x620+-1500+40", vroot=(-1920, 0, 3840, 1080))
        mock_window.geometry.assert_called_once_with("900x620+-1500+40")

    def test_close_reports_the_geometry_before_destroying_the_window(self):
        report = Mock()
        builder, mock_window, bindings = self.open_builder(report_geometry=report)
        settle_opening(mock_window, "1000x620+350+165")
        mock_window.geometry.return_value = "1000x620+10+10"
        manager = Mock()
        manager.attach_mock(report, "report")
        manager.attach_mock(mock_window, "window")
        with patch.object(course_builder, "messagebox", Mock()):
            self.assertEqual(bindings["<Escape>"](), "break")
        names = [call[0] for call in manager.mock_calls]
        self.assertIn("report", names)
        self.assertLess(names.index("report"), names.index("window.destroy"))
        report.assert_called_once_with("1000x620+10+10")
        self.assertEqual(builder._placement.saved_geometry, "1000x620+10+10")

    def test_a_close_where_it_opened_remembers_nothing_and_still_destroys(self):
        # Proposal 0016 D3: a dialog never moved re-centers next time, so
        # the centered place it opened at must not be saved as the owner's.
        report = Mock()
        builder, mock_window, bindings = self.open_builder(report_geometry=report)
        settle_opening(mock_window, "1000x620+350+165")
        with patch.object(course_builder, "messagebox", Mock()):
            bindings["<Escape>"]()
        report.assert_not_called()
        self.assertIsNone(builder._placement.saved_geometry)
        mock_window.destroy.assert_called_once()

    def test_a_close_before_the_opening_was_captured_remembers_nothing(self):
        report = Mock()
        _builder, mock_window, bindings = self.open_builder(report_geometry=report)
        mock_window.state.return_value = "normal"
        mock_window.geometry.return_value = "1000x620+10+10"  # the idle capture never ran
        with patch.object(course_builder, "messagebox", Mock()):
            bindings["<Escape>"]()
        report.assert_not_called()
        mock_window.destroy.assert_called_once()

    def test_a_dialog_dragged_back_to_where_it_opened_remembers_nothing(self):
        report = Mock()
        _builder, mock_window, bindings = self.open_builder(report_geometry=report)
        settle_opening(mock_window, "1000x620+350+165")
        mock_window.geometry.return_value = "1000x620+60+60"  # dragged away ...
        mock_window.geometry.return_value = "1000x620+350+165"  # ... and back, before closing
        with patch.object(course_builder, "messagebox", Mock()):
            bindings["<Escape>"]()
        report.assert_not_called()

    def test_a_moved_dialog_is_restored_by_the_next_open_in_the_session(self):
        # The placement owns the saved value, so the in-session memory does
        # not depend on anyone listening to report_geometry.
        builder, mock_window, bindings = self.open_builder()
        settle_opening(mock_window, "1000x620+350+165")
        mock_window.geometry.return_value = "900x620+30+40"
        with patch.object(course_builder, "messagebox", Mock()):
            bindings["<Escape>"]()
        self.assertEqual(builder._placement.geometry_for_open("1000x620"), "900x620+30+40")

    def test_cancelled_discard_saves_no_geometry(self):
        report = Mock()
        builder, mock_window, bindings = self.open_builder(report_geometry=report)
        builder.entries = [{"Title": "A"}]
        mock_messagebox = Mock()
        mock_messagebox.askyesno.return_value = False
        with patch.object(course_builder, "messagebox", mock_messagebox):
            self.assertEqual(bindings["<Escape>"](), "break")
        report.assert_not_called()
        mock_window.destroy.assert_not_called()

    def test_save_window_geometry_reports_and_updates_the_saved_value(self):
        report = Mock()
        builder = make_builder()
        builder._placement = WindowPlacement(Mock(), 1.0, None, report)
        builder._placement.record_opening(builder.window)
        settle_opening(builder.window, "1000x620+350+165")
        builder.window.geometry.return_value = "900x620+5+5"
        builder.save_window_geometry()
        report.assert_called_once_with("900x620+5+5")
        self.assertEqual(builder._placement.saved_geometry, "900x620+5+5")

    def test_save_window_geometry_noops_without_a_normal_open_window(self):
        report = Mock()
        builder = make_builder()
        builder._placement = WindowPlacement(Mock(), 1.0, None, report)
        builder._placement.record_opening(builder.window)
        settle_opening(builder.window, "1000x620+350+165")
        builder.window.geometry.return_value = "900x620+5+5"
        # Minimized: the reported geometry would be the parked position, not the user's place.
        builder.window.state.return_value = "iconic"
        builder.save_window_geometry()
        report.assert_not_called()
        self.assertIsNone(builder._placement.saved_geometry)
        # No dialog at all.
        builder.window = None
        builder.save_window_geometry()
        report.assert_not_called()


if __name__ == "__main__":
    unittest.main()


Record = namedtuple("Record", "kind raw derived")


def playlist_record(pack, title):
    raw = f"{pack}/{title}"
    return Record("song", raw, raw.casefold())


class CourseQueueHelperTests(unittest.TestCase):
    """Proposal 0035: Clear, Duplicate, Move to top/bottom."""

    def _builder(self, titles):
        builder = make_queue_builder(titles)
        builder.window = Mock()
        builder.window.winfo_exists.return_value = True
        return builder

    @staticmethod
    def _titles(builder):
        return [row["Title"] for row in builder.entries]

    def _remove_first(self, builder):
        builder.tree.selection.return_value = ("0",)
        builder.remove_entries()

    def test_duplicate_inserts_copies_after_originals_selected(self):
        builder = self._builder(["A", "B", "C"])
        builder.tree.selection.return_value = ("0", "2")
        builder.duplicate_entries()
        self.assertEqual(self._titles(builder),
                         ["A", "A", "B", "C", "C"])
        builder.tree.selection_set.assert_called_once_with("1", "4")

    def test_duplicate_copy_is_equal_but_not_the_same_object(self):
        builder = self._builder(["A"])
        builder.tree.selection.return_value = ("0",)
        builder.duplicate_entries()
        self.assertEqual(builder.entries[0], builder.entries[1])
        self.assertIsNot(builder.entries[0], builder.entries[1])
        builder.entries[1]["Title"] = "Changed"
        self.assertEqual(builder.entries[0]["Title"], "A")

    def test_duplicate_without_selection_keeps_undo_memory(self):
        builder = self._builder(["A", "B"])
        self._remove_first(builder)
        builder.tree.selection.return_value = ()
        builder.duplicate_entries()
        builder.undo_remove()
        self.assertEqual(self._titles(builder), ["A", "B"])

    def test_move_to_top_and_bottom_block_order_and_selection(self):
        builder = self._builder(["A", "B", "C", "D"])
        builder.tree.selection.return_value = ("1", "3")
        builder.move_to_end(True)
        self.assertEqual(self._titles(builder), ["B", "D", "A", "C"])
        builder.tree.selection_set.assert_called_once_with("0", "1")
        builder.tree.selection.return_value = ("0", "1")
        builder.move_to_end(False)
        self.assertEqual(self._titles(builder), ["A", "C", "B", "D"])
        builder.tree.selection_set.assert_called_with("2", "3")

    def test_move_to_end_noop_at_the_end_keeps_undo_memory(self):
        builder = self._builder(["A", "B", "C"])
        self._remove_first(builder)  # queue B, C; removal remembered
        builder.tree.selection.return_value = ("0",)
        builder.move_to_end(True)  # B already at the top: no-op
        builder.undo_remove()
        self.assertEqual(self._titles(builder), ["A", "B", "C"])

    def test_helpers_forget_the_remembered_removal(self):
        for act in (
                lambda b: b.duplicate_entries(),
                lambda b: b.move_to_end(False)):
            builder = self._builder(["A", "B", "C"])
            self._remove_first(builder)
            builder.tree.selection.return_value = ("0",)
            act(builder)
            titles = self._titles(builder)
            builder.undo_remove()
            self.assertEqual(self._titles(builder), titles)

    def test_clear_confirms_and_cancels(self):
        builder = self._builder(["A", "B"])
        mock_mb = Mock()
        mock_mb.askyesno.return_value = False
        with patch.object(course_builder, "messagebox", mock_mb):
            builder.clear_queue()
        self.assertEqual(self._titles(builder), ["A", "B"])
        self.assertIn("2 queued", mock_mb.askyesno.call_args[0][1])
        mock_mb.askyesno.return_value = True
        with patch.object(course_builder, "messagebox", mock_mb):
            builder.clear_queue()
        self.assertEqual(builder.entries, [])

    def test_clear_forgets_the_remembered_removal(self):
        builder = self._builder(["A", "B"])
        self._remove_first(builder)
        mock_mb = Mock()
        mock_mb.askyesno.return_value = True
        with patch.object(course_builder, "messagebox", mock_mb):
            builder.clear_queue()
        builder.undo_remove()
        self.assertEqual(builder.entries, [])


class CourseBulkAddTests(unittest.TestCase):
    """Proposal 0035: Add filtered and Add playlist…."""

    def _builder(self, titles=(), library=()):
        builder = make_queue_builder(list(titles))
        builder.window = Mock()
        builder.window.winfo_exists.return_value = True
        builder._library_rows = lambda: list(library)
        builder._display_order_rows = lambda: list(library)
        return builder

    @staticmethod
    def _status(builder):
        return builder._dialog_status_var.set.call_args[0][0]

    def test_add_filtered_appends_in_order_with_duplicates(self):
        rows = [queue_row("B"), queue_row("A"), queue_row("B")]
        builder = self._builder(library=rows)
        builder._filtered_rows = lambda: list(rows)
        builder.add_filtered()
        self.assertEqual([r["Title"] for r in builder.entries],
                         ["B", "A", "B"])
        self.assertIn("Added 3", self._status(builder))

    def test_add_filtered_empty_says_so_on_status_line(self):
        builder = self._builder()
        builder._filtered_rows = lambda: []
        builder.add_filtered()
        self.assertEqual(builder.entries, [])
        self.assertIn("Added 0", self._status(builder))

    def test_add_filtered_threshold_boundary(self):
        for count, prompts in ((100, False), (101, True)):
            builder = self._builder()
            rows = [queue_row(f"S{i}") for i in range(count)]
            builder._filtered_rows = lambda rows=rows: list(rows)
            mock_mb = Mock()
            mock_mb.askyesno.return_value = False
            with patch.object(course_builder, "messagebox", mock_mb):
                builder.add_filtered()
            self.assertEqual(mock_mb.askyesno.called, prompts)
            self.assertEqual(len(builder.entries),
                             count if not prompts else 0)

    def _playlist_builder(self, records, library, picks):
        builder = self._builder(library=library)
        builder._playlist_names = lambda: ["Mine"]
        builder._playlist_records = lambda name: records
        builder._chart_picks = lambda: picks
        builder._chart_choices = lambda: (["dance-single"], ["Hard"])
        return builder

    def test_playlist_add_with_picks_set_does_not_ask(self):
        library = [queue_row("A"), queue_row("B")]
        records = [playlist_record("PackA", "B"),
                   playlist_record("PackA", "A")]
        builder = self._playlist_builder(
            records, library,
            (frozenset({"dance-single"}), frozenset({"Hard"})))
        builder._ask_chart_choice = Mock()
        builder._pick_playlist = lambda names, on_pick: on_pick("Mine")
        builder.add_playlist()
        builder._ask_chart_choice.assert_not_called()
        self.assertEqual([r["Title"] for r in builder.entries],
                         ["B", "A"])
        self.assertEqual(self._status(builder),
                         "Added 2 charts from Mine.")

    def test_playlist_add_asks_only_for_empty_dimensions(self):
        library = [queue_row("A")]
        builder = self._playlist_builder(
            [playlist_record("PackA", "A")], library,
            (frozenset({"dance-single"}), frozenset()))
        asked = {}

        def ask(type_picks, difficulty_picks, on_choice):
            asked["types"] = type_picks
            asked["difficulties"] = difficulty_picks
            on_choice(type_picks, frozenset({"Hard"}))

        builder._ask_chart_choice = ask
        builder._add_playlist_named("Mine")
        self.assertEqual(asked["types"], frozenset({"dance-single"}))
        self.assertEqual(asked["difficulties"], frozenset())
        self.assertEqual(len(builder.entries), 1)

    def test_playlist_add_any_and_cancel(self):
        library = [queue_row("A", "Easy"), queue_row("A", "Hard")]
        builder = self._playlist_builder(
            [playlist_record("PackA", "A")], library,
            (frozenset(), frozenset()))
        builder._ask_chart_choice = (
            lambda types, difficulties, on_choice:
            on_choice(frozenset(), frozenset()))
        builder._add_playlist_named("Mine")
        self.assertEqual(len(builder.entries), 2)  # Any/Any: every chart

        builder = self._playlist_builder(
            [playlist_record("PackA", "A")], library,
            (frozenset(), frozenset()))
        builder._ask_chart_choice = lambda *args: None  # cancelled
        builder._add_playlist_named("Mine")
        self.assertEqual(builder.entries, [])

    def test_playlist_reports_unresolved_capped(self):
        records = [playlist_record("PackA", f"Missing{i}")
                   for i in range(25)]
        builder = self._playlist_builder(
            records, [], (frozenset({"dance-single"}),
                          frozenset({"Hard"})))
        builder._add_playlist_named("Mine")
        status = self._status(builder)
        self.assertIn("Added 0 charts from Mine.", status)
        self.assertIn("PackA/Missing19", status)
        self.assertNotIn("Missing20", status)
        self.assertIn("and 5 more", status)

    def test_playlist_zero_and_unreadable_reports(self):
        picks = (frozenset({"dance-single"}), frozenset({"Hard"}))
        for records, fragment in (
                ((), "Added 0 charts from Mine."),
                ([Record("section", "---Warmup", "Warmup")],
                 "Added 0 charts from Mine."),
                (None, "could not be read")):
            builder = self._playlist_builder(records, [], picks)
            builder._add_playlist_named("Mine")
            self.assertEqual(builder.entries, [])
            self.assertIn(fragment, self._status(builder))

    def test_no_playlists_reports_on_status_line(self):
        builder = self._playlist_builder(
            (), [], (frozenset(), frozenset()))
        builder._playlist_names = lambda: []
        builder.add_playlist()
        self.assertIn("no playlists", self._status(builder))

    def test_large_playlist_confirmation_names_unresolved(self):
        library = [queue_row(f"S{i}") for i in range(101)]
        records = [playlist_record("PackA", f"S{i}") for i in range(101)]
        records.append(playlist_record("PackA", "Missing"))
        builder = self._playlist_builder(
            records, library,
            (frozenset({"dance-single"}), frozenset({"Hard"})))
        mock_mb = Mock()
        mock_mb.askyesno.return_value = False
        with patch.object(course_builder, "messagebox", mock_mb):
            builder._add_playlist_named("Mine")
        self.assertEqual(builder.entries, [])  # cancel appends nothing
        description = mock_mb.askyesno.call_args[0][1]
        self.assertIn("101 charts from Mine", description)
        self.assertIn("1 playlist entry", description)

    def test_callback_liveness_all_six(self):
        # Every callback is read at click time, not captured at
        # construction (Proposal 0035): change each source after
        # the builder exists and the next add sees the new values.
        state = {
            "filtered": [queue_row("Old")],
            "names": ["Old list"],
            "records": [playlist_record("PackA", "Old")],
            "picks": (frozenset({"dance-single"}), frozenset({"Easy"})),
            "choices": (["dance-single"], ["Easy"]),
            "library": [queue_row("Old", "Easy")],
            "display": [queue_row("Old", "Easy")],
        }
        builder = self._builder()
        builder._filtered_rows = lambda: list(state["filtered"])
        builder._playlist_names = lambda: list(state["names"])
        builder._playlist_records = lambda name: state["records"]
        builder._chart_picks = lambda: state["picks"]
        builder._chart_choices = lambda: state["choices"]
        builder._library_rows = lambda: list(state["library"])
        builder._display_order_rows = lambda: list(state["display"])

        state["filtered"] = [queue_row("New")]
        builder.add_filtered()
        self.assertEqual(builder.entries[-1]["Title"], "New")

        state["names"] = ["New list"]
        state["records"] = [playlist_record("PackA", "New")]
        state["picks"] = (frozenset({"dance-single"}),
                          frozenset({"Hard"}))
        state["library"] = [queue_row("New", "Hard")]
        state["display"] = [queue_row("New", "Hard")]
        seen_names = []
        builder._pick_playlist = (
            lambda names, on_pick: (seen_names.extend(names),
                                    on_pick(names[0])))
        builder.add_playlist()
        self.assertEqual(seen_names, ["New list"])
        self.assertEqual(builder.entries[-1]["Title"], "New")
        self.assertIn("from New list", self._status(builder))

        # Display order is observable: a wildcard add follows the
        # current table sort, and reversing it reverses the add.
        state["records"] = [Record("wildcard", "PackA/*", "PackA")]
        state["picks"] = (frozenset({"dance-single"}),
                          frozenset({"Hard"}))
        state["library"] = [queue_row("A"), queue_row("B")]
        state["display"] = [queue_row("B"), queue_row("A")]
        builder._add_playlist_named("New list")
        self.assertEqual(
            [row["Title"] for row in builder.entries[-2:]], ["B", "A"])
        state["display"] = [queue_row("A"), queue_row("B")]
        builder._add_playlist_named("New list")
        self.assertEqual(
            [row["Title"] for row in builder.entries[-2:]], ["A", "B"])
        # Chart choices liveness through the real ask dialog is
        # pinned live in CourseBuilderLayoutTests.


class CoursePreviewTests(unittest.TestCase):
    """Proposal 0035: the live validation preview."""

    def _builder(self, titles, library=()):
        builder = make_queue_builder(list(titles))
        builder.window = Mock()
        builder.window.winfo_exists.return_value = True
        builder._library_rows = lambda: list(library)
        builder._preview_labels = [Mock(), Mock(), Mock()]
        return builder

    @staticmethod
    def _lines(builder):
        return [label.configure.call_args.kwargs["text"]
                for label in builder._preview_labels]

    def test_summary_includes_meter_range(self):
        builder = self._builder(["A", "B"])
        builder.entries[0]["Meter"] = "9"
        builder.entries[1]["Meter"] = "13"
        builder.refresh_queue()
        self.assertEqual(
            builder.count_var.set.call_args[0][0],
            "2 charts · 2:00 total · meters 9–13")

    def test_summary_without_meters(self):
        builder = self._builder(["A"])
        builder.entries[0]["Meter"] = ""
        builder.refresh_queue()
        self.assertEqual(builder.count_var.set.call_args[0][0],
                         "1 charts · 1:00 total")

    def test_preview_shows_issues_capped_at_four_lines(self):
        library = [queue_row("A"), queue_row("B", "Hard")]
        library[1]["Type"] = "dance-double"
        builder = self._builder(["A", "A"], library=library)
        builder.entries.append(dict(library[1]))
        builder.entries.append(queue_row("Gone"))
        builder.refresh_queue()
        lines = self._lines(builder)
        self.assertEqual(len(lines), 3)  # + summary = 4 reserved lines
        self.assertIn("Mixed chart types", lines[0])
        self.assertEqual(lines[2], "and 1 more issues")
        colors = [label.configure.call_args.kwargs["fg"]
                  for label in builder._preview_labels]
        self.assertEqual(colors[0], theme.TEXT_MUTED)  # confirm, not blocking
        builder.entries[0]["Course path"] = "PackA/A // unsafe"
        builder.refresh_queue()
        colors = [label.configure.call_args.kwargs["fg"]
                  for label in builder._preview_labels]
        self.assertEqual(colors[0], theme.TEXT_ERROR)  # blocking first

    def test_preview_recomputes_on_helper_and_reload_keep(self):
        library = [queue_row("A"), queue_row("B")]
        builder = self._builder(["A", "B"], library=library)
        builder.tree.selection.return_value = ("0",)
        builder.duplicate_entries()
        self.assertTrue(any("duplicate" in line
                            for line in self._lines(builder)))
        # Reload-keep: the library loses B, stale shows at once and
        # the selection is preserved.
        builder._library_rows = lambda: [queue_row("A")]
        builder.tree.selection.return_value = ("1",)
        builder.tree.selection_set.reset_mock()
        mock_mb = Mock()
        mock_mb.askyesno.return_value = False
        with patch.object(course_builder, "messagebox", mock_mb):
            builder.on_library_reloaded()
        self.assertTrue(any("no longer in the library" in line
                            for line in self._lines(builder)))
        builder.tree.selection_set.assert_called_once_with("1")

    def test_ambiguity_save_listing_capped_at_twenty(self):
        entries = []
        library = []
        for i in range(25):
            entry = queue_row(f"S{i}")
            entries.append(entry)
            library.append(entry)
            library.append({**entry, "Type": "dance-double"})
        builder = make_builder(entries, library)
        mock_mb = Mock()
        mock_mb.askyesno.return_value = True
        with patch.object(course_builder, "messagebox", mock_mb):
            self.assertTrue(builder.validate("Title"))
        # Mixed types asks first only if entries mix; here all are
        # dance-single, so the one ask is the ambiguity listing.
        description = mock_mb.askyesno.call_args[0][1]
        self.assertIn("S19 — Hard", description)
        self.assertNotIn("S20 — Hard", description)
        self.assertIn("and 5 more", description)


class CourseBuilderLayoutTests(unittest.TestCase):
    """Proposal 0035: every control fits at the 720x440 minimum."""

    def _open_with_mock_tk(self, **callbacks):
        buttons = {}

        def factory(parent, text, command, primary=False):
            button = Mock()
            buttons[text] = button
            return button

        builder = CourseBuilder(
            parent=main_window_fake(), status=Mock(),
            button_factory=factory, selected_rows=lambda: [],
            library_rows=lambda: [], **callbacks)
        mock_tk = Mock()
        mock_tk.Toplevel.return_value = Mock()
        mock_ttk = Mock()
        mock_ttk.Treeview.return_value.get_children.return_value = ()
        with patch.object(course_builder, "tk", mock_tk), \
                patch.object(course_builder, "ttk", mock_ttk):
            builder.open_dialog()
        return builder, buttons

    def test_bare_builder_disables_new_add_buttons(self):
        _, buttons = self._open_with_mock_tk()
        for text in ("Add filtered", "Add playlist…"):
            buttons[text].configure.assert_called_once_with(
                state="disabled")
        for text in ("Add selected charts", "Remove", "Duplicate",
                     "Move to ▾", "Clear", "Course ▾", "Add special ▾",
                     "Save new .CRS…"):
            buttons[text].configure.assert_not_called()

    def test_playlist_button_disabled_if_any_callback_missing(self):
        callbacks = {
            "filtered_rows": lambda: [],
            "playlist_names": lambda: [],
            "playlist_records": lambda name: (),
            "chart_picks": lambda: (frozenset(), frozenset()),
            "chart_choices": lambda: ([], []),
            # display_order_rows missing
        }
        _, buttons = self._open_with_mock_tk(**callbacks)
        buttons["Add filtered"].configure.assert_not_called()
        buttons["Add playlist…"].configure.assert_called_once_with(
            state="disabled")

    def test_every_control_fits_at_minimum_size_live(self):
        """Live Tk: requested size, no overlap, 3 queue rows at 720x440.

        Loads the bundled-font theme names before measuring and
        restores them afterwards, since the theme otherwise keeps
        Segoe metrics the owner never sees (Proposal 0035). This
        file must be in the windows-ui CI job or the test runs
        nowhere in CI — the workflow edit is the owner's manual
        step, named in the implementation PR.
        """
        if course_builder.tk is None:
            self.skipTest("Tkinter is not installed")
        try:
            root = course_builder.tk.Tk()
        except course_builder.tk.TclError:
            self.skipTest("No display available for Tk")
        loaded = load_fonts()
        theme.apply_fonts(barlow=loaded.barlow, wendy=loaded.wendy)
        self.addCleanup(theme.apply_fonts, barlow=False, wendy=False)
        style = course_builder.ttk.Style(root)
        style.configure("Treeview", rowheight=theme.TABLE_ROW_HEIGHT,
                        font=theme.FONT_BODY)
        self.addCleanup(root.destroy)
        tk = course_builder.tk

        def factory(parent, text, command, primary=False):
            return tk.Button(
                parent, text=text, command=command,
                bg=theme.ACCENT_BG if primary else theme.BG_BUTTON,
                fg=theme.TEXT_ON_ACCENT, relief="flat",
                padx=theme.BUTTON_PADX, pady=theme.BUTTON_PADY,
                font=theme.FONT_BODY_BOLD, cursor="hand2")

        entries = [queue_row(f"S{i}") for i in range(6)]
        builder = CourseBuilder(
            parent=root, status=tk.StringVar(), button_factory=factory,
            selected_rows=lambda: list(entries),
            library_rows=lambda: list(entries),
            filtered_rows=lambda: list(entries),
            playlist_names=lambda: ["Mine"],
            playlist_records=lambda name: (),
            chart_picks=lambda: (frozenset(), frozenset()),
            chart_choices=lambda: (["dance-single"], ["Hard"]),
            display_order_rows=lambda: list(entries))
        builder.open_dialog()
        builder._set_dialog_status("Added 6 charts from Mine.")
        builder.window.geometry("720x440+0+0")
        root.update_idletasks()
        root.update()

        window = builder.window
        self.assertEqual((window.winfo_width(), window.winfo_height()),
                         (720, 440))
        # The one-line report is shown in full inside its frame,
        # with no scrollbar: the Revision 1 box clipped it to a
        # sliver and hid a second line entirely.
        def assert_status(lines, logical=None):
            root.update_idletasks()
            root.update()
            text = builder._status_text
            self.assertEqual(int(text.cget("height")), lines)
            for index in range(logical or lines):
                self.assertTrue(text.dlineinfo(f"{index + 1}.0"),
                                f"status line {index + 1} not visible")
            # The last character's display line is visible too
            # (a wrapped report has one logical line).
            self.assertTrue(text.dlineinfo("end-1c"))
            self.assertGreaterEqual(text.winfo_y(), 0)
            self.assertLessEqual(
                text.winfo_y() + text.winfo_height(),
                builder._status_frame.winfo_height())
            self.assertGreaterEqual(text.winfo_height(),
                                    text.winfo_reqheight())

        assert_status(1)
        self.assertFalse(builder._status_scroll.winfo_ismapped())
        builder._set_dialog_status(
            "Added 1 charts from Mine.\n"
            "Not matched: PackA/Missing Song")
        assert_status(2)
        self.assertFalse(builder._status_scroll.winfo_ismapped())
        # A wrapped report refits when the window width changes:
        # two lines at the minimum, one when widened, two again
        # when narrowed back.
        builder._set_dialog_status(
            "Added 6 charts from Mine. " + "word " * 25)
        assert_status(2, logical=1)
        builder.window.geometry("1100x440+0+0")
        assert_status(1)
        builder.window.geometry("720x440+0+0")
        assert_status(2, logical=1)
        builder._set_dialog_status("Added 6 charts from Mine.")
        assert_status(1)
        rects = {}
        for text, button in builder._buttons.items():
            self.assertTrue(button.winfo_ismapped(), text)
            self.assertGreaterEqual(button.winfo_width(),
                                    button.winfo_reqwidth(), text)
            self.assertGreaterEqual(button.winfo_height(),
                                    button.winfo_reqheight(), text)
            x = button.winfo_rootx() - window.winfo_rootx()
            y = button.winfo_rooty() - window.winfo_rooty()
            self.assertGreaterEqual(x, 0, text)
            self.assertGreaterEqual(y, 0, text)
            self.assertLessEqual(x + button.winfo_width(), 720, text)
            self.assertLessEqual(y + button.winfo_height(), 440, text)
            rects[text] = (x, y, x + button.winfo_width(),
                           y + button.winfo_height())
        texts = sorted(rects)
        for i, first in enumerate(texts):
            for second in texts[i + 1:]:
                a, b = rects[first], rects[second]
                overlap = (a[0] < b[2] and b[0] < a[2]
                           and a[1] < b[3] and b[1] < a[3])
                self.assertFalse(overlap, f"{first} overlaps {second}")
        # At least three whole queue rows visible under the full
        # reserved preview and a one-line status.
        for label in builder._preview_labels:
            self.assertGreater(label.winfo_height(), 0)
        bbox = builder.tree.bbox("2")
        self.assertTrue(bbox, "third queue row is not visible")
        self.assertLessEqual(bbox[1] + bbox[3],
                             builder.tree.winfo_height())
        # A long Not matched report scrolls in its capped box and
        # must not push any button off the minimum-size window.
        long_lines = ", ".join(
            f"Some Long Pack Name {i}/Some Long Song Title {i}"
            for i in range(20))
        builder._set_dialog_status(
            f"Added 0 charts from Mine.\nNot matched: {long_lines}")
        root.update_idletasks()
        root.update()
        self.assertEqual(int(builder._status_text.cget("height")), 3)
        self.assertTrue(builder._status_scroll.winfo_ismapped())
        for text, button in builder._buttons.items():
            self.assertTrue(button.winfo_ismapped(), text)
            self.assertGreaterEqual(button.winfo_width(),
                                    button.winfo_reqwidth(), text)
            self.assertGreaterEqual(button.winfo_height(),
                                    button.winfo_reqheight(), text)


    def test_real_picker_ask_dialog_and_move_menu_live(self):
        """Live Tk: picker picks the chosen playlist (not always the
        first), the ask dialog offers the current chart choices and
        Any resolves to no restriction, Move to menu entries move to
        the named ends, and the picker holds a grab while open."""
        if course_builder.tk is None:
            self.skipTest("Tkinter is not installed")
        try:
            root = course_builder.tk.Tk()
        except course_builder.tk.TclError:
            self.skipTest("No display available for Tk")
        self.addCleanup(root.destroy)
        tk = course_builder.tk
        ttk = course_builder.ttk

        def factory(parent, text, command, primary=False):
            return tk.Button(parent, text=text, command=command,
                             font=theme.FONT_BODY_BOLD)

        library = [queue_row("A"), queue_row("B")]
        library[1]["Type"] = "dance-double"
        records = {"First": [playlist_record("PackA", "A")],
                   "Second": [playlist_record("PackA", "B")]}
        choices = {"value": (["dance-single"], ["Hard"])}
        builder = CourseBuilder(
            parent=root, status=tk.StringVar(), button_factory=factory,
            selected_rows=lambda: [], library_rows=lambda: list(library),
            filtered_rows=lambda: list(library),
            playlist_names=lambda: ["First", "Second"],
            playlist_records=lambda name: records[name],
            chart_picks=lambda: (frozenset({"dance-double"}),
                                 frozenset({"Hard"})),
            chart_choices=lambda: choices["value"],
            display_order_rows=lambda: list(library))
        builder.open_dialog()
        root.update()

        def descendants(widget):
            found = []
            for child in widget.winfo_children():
                found.append(child)
                found.extend(descendants(child))
            return found

        def dialog_widgets():
            tops = [w for w in descendants(root)
                    if isinstance(w, tk.Toplevel) and w is not builder.window]
            self.assertEqual(len(tops), 1)
            return tops[0], descendants(tops[0])

        # Picker: choose the second playlist; grab is held.
        builder.add_playlist()
        root.update()
        picker, widgets = dialog_widgets()
        self.assertEqual(str(picker.grab_current()), str(picker))
        listbox = next(w for w in widgets if isinstance(w, tk.Listbox))
        listbox.selection_clear(0, "end")
        listbox.selection_set(1)
        next(w for w in widgets
             if isinstance(w, tk.Button) and w.cget("text") == "Add").invoke()
        root.update()
        self.assertEqual([r["Title"] for r in builder.entries], ["B"])

        # Ask dialog: choices changed after construction are offered;
        # Any adds every type, a named choice restricts to it.
        choices["value"] = (["dance-single", "dance-double"], ["Hard"])
        builder._chart_picks = lambda: (frozenset(), frozenset({"Hard"}))
        records["Second"] = [playlist_record("PackA", "A"),
                             playlist_record("PackA", "B")]
        builder._add_playlist_named("Second")
        root.update()
        ask, widgets = dialog_widgets()
        # The ask dialog holds a grab while open, like the picker.
        self.assertEqual(str(ask.grab_current()), str(ask))
        combo = next(w for w in widgets if isinstance(w, ttk.Combobox))
        self.assertEqual(list(combo.cget("values")),
                         ["Any", "dance-single", "dance-double"])
        combo.set("dance-single")
        next(w for w in widgets
             if isinstance(w, tk.Button) and w.cget("text") == "Add").invoke()
        root.update()
        self.assertEqual(builder.entries[-1]["Title"], "A")
        self.assertEqual(len(builder.entries), 2)  # B (double) not added

        # Any resolves to no restriction, not a literal "Any" type.
        builder._add_playlist_named("Second")
        root.update()
        _ask, widgets = dialog_widgets()
        combo = next(w for w in widgets if isinstance(w, ttk.Combobox))
        combo.set("Any")
        next(w for w in widgets
             if isinstance(w, tk.Button) and w.cget("text") == "Add").invoke()
        root.update()
        self.assertEqual([r["Title"] for r in builder.entries[-2:]],
                         ["A", "B"])
        builder.entries = builder.entries[:2]
        builder.refresh_queue()

        # A dimension already picked is not asked about and is
        # not overridden: Type stays dance-double, only the
        # empty Difficulty dimension is asked.
        builder._chart_picks = lambda: (frozenset({"dance-double"}),
                                        frozenset())
        builder._add_playlist_named("Second")
        root.update()
        ask, widgets = dialog_widgets()
        self.assertEqual(str(ask.grab_current()), str(ask))
        combos = [w for w in widgets if isinstance(w, ttk.Combobox)]
        self.assertEqual(len(combos), 1)
        self.assertEqual(list(combos[0].cget("values")),
                         ["Any", "Hard"])
        combos[0].set("Hard")
        next(w for w in widgets
             if isinstance(w, tk.Button) and w.cget("text") == "Add").invoke()
        root.update()
        # Only B (the double) was added; A (single) stayed out.
        self.assertEqual([r["Title"] for r in builder.entries],
                         ["B", "A", "B"])
        builder.entries = builder.entries[:2]
        builder.refresh_queue()

        # Move to menu: top and bottom are not swapped.
        builder.tree.selection_set("1")
        builder._move_menu.invoke(0)  # Move to top
        root.update()
        self.assertEqual([r["Title"] for r in builder.entries],
                         ["A", "B"])
        builder.tree.selection_set("0")
        builder._move_menu.invoke(1)  # Move to bottom
        root.update()
        self.assertEqual([r["Title"] for r in builder.entries],
                         ["B", "A"])


class _TitleVar:
    """A title variable with Tk's write trace, for typing tests."""

    def __init__(self, value=""):
        self.value = value
        self._traces = []

    def get(self):
        return self.value

    def set(self, value):
        self.value = value
        for callback in list(self._traces):
            callback()

    def trace_add(self, _mode, callback):
        self._traces.append(callback)


def _open_library():
    return [
        {"Pack": "Pack", "Title": "Alpha", "Type": "dance-single",
         "Difficulty": "Hard", "Meter": "9", "Time": 100,
         "Course path": "Pack/Alpha", "Chart": ""},
        {"Pack": "Pack", "Title": "Beta", "Type": "dance-single",
         "Difficulty": "Medium", "Meter": "7", "Time": 110,
         "Course path": "Pack/Beta", "Chart": ""},
    ]


class CourseBuilderOpenEditTests(unittest.TestCase):
    """Proposal 0036: open, dirty, save, detach, append refusals."""

    def _builder(self, entries=()):
        builder = make_builder(entries, _open_library())
        builder.title_var = _TitleVar()
        return builder

    def _open(self, builder, path, answer=True):
        mock_fd = Mock(askopenfilename=Mock(return_value=str(path)))
        mock_mb = Mock()
        mock_mb.askyesno.return_value = answer
        with patch.object(course_builder, "filedialog", mock_fd), \
                patch.object(course_builder, "messagebox", mock_mb):
            builder.open_course()
        return mock_mb

    def test_open_loads_entries_title_and_clean_state(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "mine.crs"
            path.write_bytes(
                b"#COURSE:Mine;\n#SONG:Pack/Alpha:Hard:;\n"
                b"#SONG:Pack/Missing:Hard:;\n")
            builder = self._builder()
            self._open(builder, path)
            self.assertEqual(len(builder.entries), 2)
            self.assertEqual(builder.title_var.get(), "Mine")
            self.assertEqual(builder._current_path, str(path))
            self.assertFalse(builder._is_dirty())
            self.assertTrue(builder.confirm_discard_for_app_exit())

    def test_edit_then_save_overwrites_and_rebaselines(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "mine.crs"
            original = (b"#COURSE:Mine;\n// about Alpha\n"
                        b"#SONG:Pack/Alpha:Hard:;\n"
                        b"#SONG:Pack/Beta:Medium:;\n")
            path.write_bytes(original)
            builder = self._builder()
            self._open(builder, path)
            builder.entries = list(reversed(builder.entries))
            self.assertTrue(builder._is_dirty())
            mock_mb = Mock()
            mock_mb.askyesno.return_value = True
            with patch.object(course_builder, "messagebox", mock_mb):
                builder.save_course()
            self.assertEqual(
                path.read_bytes(),
                b"#COURSE:Mine;\n#SONG:Pack/Beta:Medium:;\n"
                b"// about Alpha\n#SONG:Pack/Alpha:Hard:;\n")
            self.assertFalse(builder._is_dirty())

    def test_title_only_save_prompts_about_nothing(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "mine.crs"
            # Mixed types already in the file: a title fix must not
            # interrogate the user about them.
            path.write_bytes(
                b"#COURSE:Mine;\n#SONG:Pack/Alpha:Hard:;\n"
                b"#SONG:Pack/Beta:Medium:;\n")
            builder = self._builder()
            self._open(builder, path)
            builder.entries[1]["Type"] = "dance-double"
            builder.title_var.set("Renamed")
            mock_mb = Mock()
            with patch.object(course_builder, "messagebox", mock_mb):
                builder.save_course()
            mock_mb.askyesno.assert_not_called()
            self.assertIn(b"#COURSE:Renamed;", path.read_bytes())

    def test_external_change_prompts_and_cancel_writes_nothing(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "mine.crs"
            path.write_bytes(
                b"#COURSE:Mine;\n#SONG:Pack/Alpha:Hard:;\n")
            builder = self._builder()
            self._open(builder, path)
            builder.title_var.set("Renamed")
            path.write_bytes(
                b"#COURSE:Edited Elsewhere;\n"
                b"#SONG:Pack/Alpha:Hard:;\n")
            mock_mb = Mock()
            mock_mb.askyesno.return_value = False
            with patch.object(course_builder, "messagebox", mock_mb):
                builder.save_course()
            self.assertIn(b"Edited Elsewhere", path.read_bytes())
            self.assertTrue(builder._is_dirty())

    def test_deleted_file_confirms_before_recreating(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "mine.crs"
            path.write_bytes(
                b"#COURSE:Mine;\n#SONG:Pack/Alpha:Hard:;\n")
            builder = self._builder()
            self._open(builder, path)
            path.unlink()
            mock_mb = Mock()
            mock_mb.askyesno.return_value = False
            with patch.object(course_builder, "messagebox", mock_mb):
                builder.save_course()
            self.assertFalse(path.exists())
            mock_mb.askyesno.return_value = True
            with patch.object(course_builder, "messagebox", mock_mb):
                builder.save_course()
            self.assertTrue(path.exists())

    def test_failed_open_preserves_current_state(self):
        with tempfile.TemporaryDirectory() as directory:
            good = Path(directory) / "good.crs"
            good.write_bytes(
                b"#COURSE:Good;\n#SONG:Pack/Alpha:Hard:;\n")
            bad = Path(directory) / "bad.crs"
            bad.write_bytes(b"not a course at all")
            builder = self._builder()
            self._open(builder, good)
            entries_before = list(builder.entries)
            mock_mb = self._open(builder, bad)
            mock_mb.showwarning.assert_called_once()
            self.assertEqual(builder.entries, entries_before)
            self.assertEqual(builder._current_path, str(good))
            self.assertEqual(builder.title_var.get(), "Good")
            self.assertFalse(builder._is_dirty())

    def test_open_prompts_to_discard_a_fresh_queue(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "mine.crs"
            path.write_bytes(
                b"#COURSE:Mine;\n#SONG:Pack/Alpha:Hard:;\n")
            builder = self._builder([dict(_open_library()[0])])
            mock_mb = self._open(builder, path, answer=False)
            mock_mb.askyesno.assert_called_once()
            self.assertIsNone(builder._current_path)
            self.assertEqual(len(builder.entries), 1)

    def test_new_course_detaches(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "mine.crs"
            path.write_bytes(
                b"#COURSE:Mine;\n#SONG:Pack/Alpha:Hard:;\n")
            builder = self._builder()
            self._open(builder, path)
            mock_mb = Mock()
            mock_mb.askyesno.return_value = True
            with patch.object(course_builder, "messagebox", mock_mb):
                builder.new_course()
            self.assertEqual(builder.entries, [])
            self.assertEqual(builder.title_var.get(), "")
            self.assertIsNone(builder._document)
            self.assertIsNone(builder._current_path)
            self.assertFalse(builder._is_dirty())

    def test_clear_with_document_detaches(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "mine.crs"
            path.write_bytes(
                b"#COURSE:Mine;\n#SONG:Pack/Alpha:Hard:;\n")
            builder = self._builder()
            self._open(builder, path)
            mock_mb = Mock()
            mock_mb.askyesno.return_value = True
            with patch.object(course_builder, "messagebox", mock_mb):
                builder.clear_queue()
            question = mock_mb.askyesno.call_args[0][1]
            self.assertIn("mine.crs", question)
            self.assertEqual(builder.entries, [])
            self.assertIsNone(builder._document)
            self.assertIsNone(builder._current_path)

    def test_clear_on_empty_queue_does_not_detach(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "mine.crs"
            path.write_bytes(b"#COURSE:Mine;\n")
            builder = self._builder()
            self._open(builder, path)
            builder.clear_queue()
            self.assertIsNotNone(builder._document)
            self.assertEqual(builder._current_path, str(path))

    def test_save_new_makes_path_current_without_nodes(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "new.crs"
            builder = self._builder([dict(_open_library()[0])])
            builder.title_var.set("Fresh")
            mock_fd = Mock(
                asksaveasfilename=Mock(return_value=str(path)))
            mock_mb = Mock()
            with patch.object(course_builder, "filedialog", mock_fd), \
                    patch.object(course_builder, "messagebox", mock_mb):
                builder.save_new()
            self.assertEqual(builder._current_path, str(path))
            self.assertIsNotNone(builder._document)
            self.assertNotIn("_course_entry", builder.entries[0])
            self.assertIn("_queue_id", builder.entries[0])
            self.assertFalse(builder._is_dirty())
            # Append of the saved queue to another course still works.
            other = Path(directory) / "other.crs"
            other.write_bytes(
                b"#COURSE:Other;\n#SONG:Pack/Beta:Medium:;\n")
            mock_fd = Mock(
                askopenfilename=Mock(return_value=str(other)))
            with patch.object(course_builder, "filedialog", mock_fd), \
                    patch.object(course_builder, "messagebox", mock_mb):
                builder.append_to_existing()
            self.assertIn(b"#SONG:Pack/Alpha:Hard:;",
                          other.read_bytes())

    def test_append_refuses_opened_entries(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "mine.crs"
            path.write_bytes(
                b"#COURSE:Mine;\n#SONG:Pack/Alpha:Hard:;\n")
            builder = self._builder()
            self._open(builder, path)
            mock_fd = Mock()
            mock_mb = Mock()
            with patch.object(course_builder, "filedialog", mock_fd), \
                    patch.object(course_builder, "messagebox", mock_mb):
                builder.append_to_existing()
            mock_mb.showwarning.assert_called_once()
            mock_fd.askopenfilename.assert_not_called()

    def test_append_into_open_file_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "mine.crs"
            path.write_bytes(
                b"#COURSE:Mine;\n#SONG:Pack/Alpha:Hard:;\n")
            builder = self._builder()
            self._open(builder, path)
            builder.entries = [dict(_open_library()[1])]
            mock_fd = Mock(
                askopenfilename=Mock(return_value=str(path)))
            mock_mb = Mock()
            with patch.object(course_builder, "filedialog", mock_fd), \
                    patch.object(course_builder, "messagebox", mock_mb):
                builder.append_to_existing()
            mock_mb.showwarning.assert_called_once()
            self.assertEqual(
                path.read_bytes(),
                b"#COURSE:Mine;\n#SONG:Pack/Alpha:Hard:;\n")

    def test_emptying_an_opened_course_blocks_save(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "mine.crs"
            path.write_bytes(
                b"#COURSE:Mine;\n#SONG:Pack/Alpha:Hard:;\n")
            builder = self._builder()
            self._open(builder, path)
            builder.entries = []
            mock_mb = Mock()
            with patch.object(course_builder, "messagebox", mock_mb):
                builder.save_course()
            mock_mb.showerror.assert_called_once()
            self.assertIn(b"#SONG:Pack/Alpha", path.read_bytes())

    def test_duplicate_opened_entry_gets_fresh_identity(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "mine.crs"
            path.write_bytes(
                b"#COURSE:Mine;\n// about Alpha\n"
                b"#SONG:Pack/Alpha:Hard:showcourse;\n"
                b"#SONG:Pack/Alpha:Hard:noshowcourse;\n")
            builder = self._builder()
            self._open(builder, path)
            builder.tree = Mock()
            builder.tree.get_children.return_value = ()
            builder.tree.selection.return_value = ("1",)
            builder.duplicate_entries()
            self.assertEqual(len(builder.entries), 3)
            ids = [row["_course_entry"].entry_id
                   for row in builder.entries]
            self.assertEqual(len(set(ids)), 3)
            # The two identical-looking rows move independently:
            # moving the second to the top really reorders the file.
            builder.tree.selection.return_value = ("1",)
            builder.move_to_end(True)
            out = library_course.serialize_course_document(
                builder._document, builder.entries,
                builder.title_var.get())
            self.assertLess(out.index(b"noshowcourse"),
                            out.index(b"showcourse"))

    def test_duplicate_unterminated_criteria_keeps_eof_reading(self):
        # Proposal 0039 stage 1 as revised by Proposal 0043
        # stage 1 Revision 2: an end-of-file unterminated
        # criteria entry loads as opened (no trim at EOF),
        # and its duplicate is terminated after the trailing
        # line break, preserving the exact parameter, so the
        # copy keeps the opened classification -- neither
        # moves on reload. A hash-closed original's copy
        # recovery-trims like the original and classifies
        # with the trim.
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "mine.crs"
            path.write_bytes(
                b"#COURSE:Mine;\n#SONG:Pack/Alpha:Hard:;\n"
                b"#SONGSELECT:GROUP=,\n")
            builder = self._builder()
            self._open(builder, path)
            self.assertEqual(
                builder.entries[1]["_course_entry"].classification,
                "criteria")
            builder.tree = Mock()
            builder.tree.get_children.return_value = ()
            builder.tree.selection.return_value = ("1",)
            builder.duplicate_entries()
            self.assertEqual(
                [row["_course_entry"].classification
                 for row in builder.entries],
                ["resolved", "criteria", "criteria"])
            out = library_course.serialize_course_document(
                builder._document, builder.entries,
                builder.title_var.get())
            self.assertEqual(
                out,
                b"#COURSE:Mine;\n#SONG:Pack/Alpha:Hard:;\n"
                b"#SONGSELECT:GROUP=,\n;"
                b"#SONGSELECT:GROUP=,\n")
            builder.tree.selection.return_value = ()
            with patch.object(course_builder, "messagebox", Mock()):
                builder.on_library_reloaded()
            self.assertEqual(
                [row["_course_entry"].classification
                 for row in builder.entries],
                ["resolved", "criteria", "criteria"])
            status_calls = [
                call.args[0] for call in
                builder._dialog_status_var.set.call_args_list
                if call.args]
            self.assertFalse(any(
                "newly unresolved" in text
                for text in status_calls))
            # Hash-closed: the copy trims like the original.
            path.write_bytes(
                b"#COURSE:Mine;\n#SONGSELECT:GROUP=,\n"
                b"#SONG:Pack/Alpha:Hard:;\n")
            builder = self._builder()
            self._open(builder, path)
            self.assertEqual(
                builder.entries[0]["_course_entry"].classification,
                "invalid-criteria")
            builder.tree = Mock()
            builder.tree.get_children.return_value = ()
            builder.tree.selection.return_value = ("0",)
            builder.duplicate_entries()
            self.assertEqual(
                [row["_course_entry"].classification
                 for row in builder.entries],
                ["invalid-criteria", "invalid-criteria",
                 "resolved"])

    def test_reload_with_document_asks_about_node_less_rows_only(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "mine.crs"
            path.write_bytes(
                b"#COURSE:Mine;\n#SONG:Pack/Alpha:Hard:;\n")
            builder = self._builder()
            self._open(builder, path)
            added = dict(_open_library()[1])
            builder._append_rows([added])
            self.assertEqual(len(builder.entries), 2)
            self.assertIn("_queue_id", builder.entries[1])
            self.assertNotIn("_queue_id", added)
            mock_mb = Mock()
            mock_mb.askyesno.return_value = True
            with patch.object(course_builder, "messagebox", mock_mb):
                builder.on_library_reloaded()
            self.assertEqual(len(builder.entries), 1)
            self.assertIsNotNone(
                builder.entries[0].get("_course_entry"))
            self.assertIsNone(builder._last_removal)

    def test_reload_reresolves_silently_keeping_entry_ids(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "mine.crs"
            path.write_bytes(
                b"#COURSE:Mine;\n#SONG:Pack/Alpha:Hard:;\n")
            builder = self._builder()
            self._open(builder, path)
            entry_id = builder.entries[0]["_course_entry"].entry_id
            builder._library_rows = lambda: []
            mock_mb = Mock()
            with patch.object(course_builder, "messagebox", mock_mb):
                builder.on_library_reloaded()
            mock_mb.askyesno.assert_not_called()
            node = builder.entries[0]["_course_entry"]
            self.assertEqual(node.entry_id, entry_id)
            self.assertEqual(node.classification, "unresolved")
            self.assertFalse(builder._entries_changed())
            self.assertFalse(builder._is_dirty())

    def test_fresh_queue_dirty_rules(self):
        builder = self._builder()
        builder.title_var.set("Typed title only")
        self.assertFalse(builder._is_dirty())
        builder.entries = [dict(_open_library()[0])]
        self.assertTrue(builder._is_dirty())

    def test_row_node_association_survives_every_mutation(self):
        # Ordered row/node pairs plus serialized text after add,
        # remove, undo, duplicate, move, move-to-end, clear, open,
        # and New (ChatGPT-6, PR #392) — equal lengths alone would
        # not catch a node swapped onto the wrong row.
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "mine.crs"
            path.write_bytes(
                b"#COURSE:Mine;\n// about Alpha\n"
                b"#SONG:Pack/Alpha:Hard:; // opener\n"
                b"#MODS:TIME=1:LEN=2:MODS=reverse;\n"
                b"#SONG:Pack/Beta:Medium:;\n"
                b"// about Missing\n"
                b"#SONG:Pack/Missing:Hard:;\n")
            builder = self._builder()
            builder.tree = Mock()
            builder.tree.get_children.return_value = ()
            builder.tree.selection.return_value = ()

            def pairs():
                return [(row["Title"],
                         row["_course_entry"].entry_id
                         if row.get("_course_entry") else None)
                        for row in builder.entries]

            def serialized_pairs_match():
                out = library_course.serialize_course_document(
                    builder._document, builder.entries,
                    builder.title_var.get())
                for row in builder.entries:
                    node = row.get("_course_entry")
                    if node is not None:
                        self.assertIn(node.raw.encode(), out)
                return out

            self._open(builder, path)
            self.assertEqual(pairs(), [("Alpha", 0), ("Beta", 1),
                                       ("Pack/Missing", 2)])
            out = serialized_pairs_match()
            self.assertLess(out.index(b"// about Alpha"),
                            out.index(b"Pack/Alpha"))
            # Node-swap mutation proof: swapping nodes between rows
            # keeps lengths equal but moves the prefixes — the
            # serialized text must change, which is what the pair
            # assertions above would catch.
            swapped = [dict(row) for row in builder.entries]
            (swapped[0]["_course_entry"],
             swapped[1]["_course_entry"]) = (
                swapped[1]["_course_entry"],
                swapped[0]["_course_entry"])
            self.assertNotEqual(
                library_course.serialize_course_document(
                    builder._document, swapped,
                    builder.title_var.get()),
                out)
            # Add a chart: node-less, existing pairs untouched.
            builder._append_rows([dict(_open_library()[0])])
            self.assertEqual(pairs()[:3], [("Alpha", 0), ("Beta", 1),
                                           ("Pack/Missing", 2)])
            self.assertIsNone(pairs()[3][1])
            # Remove Beta, then undo: the same node returns.
            builder.tree.selection.return_value = ("1",)
            builder.remove_entries()
            self.assertEqual([title for title, _id in pairs()],
                             ["Alpha", "Pack/Missing", "Alpha"])
            builder.undo_remove()
            self.assertEqual(pairs()[1], ("Beta", 1))
            # Duplicate Alpha: fresh id, same raw text.
            builder.tree.selection.return_value = ("0",)
            builder.duplicate_entries()
            self.assertEqual(pairs()[0], ("Alpha", 0))
            self.assertEqual(pairs()[1][0], "Alpha")
            self.assertNotIn(pairs()[1][1], (0, 1, 2))
            serialized_pairs_match()
            # Move down and move-to-end keep each node with its row.
            builder.tree.selection.return_value = ("0",)
            builder.move_entry(1)
            self.assertEqual(pairs()[1], ("Alpha", 0))
            builder.tree.selection.return_value = ("3",)
            builder.move_to_end(True)
            self.assertEqual(pairs()[0], ("Pack/Missing", 2))
            out = serialized_pairs_match()
            self.assertLess(out.index(b"// about Missing"),
                            out.index(b"Pack/Missing"))
            builder.tree.selection.return_value = ("0",)
            builder.move_to_end(False)
            self.assertEqual(pairs()[-1], ("Pack/Missing", 2))
            # Clear detaches; reopening reseeds the original pairs;
            # New empties and detaches.
            mock_mb = Mock()
            mock_mb.askyesno.return_value = True
            with patch.object(course_builder, "messagebox", mock_mb):
                builder.clear_queue()
            self.assertEqual(builder.entries, [])
            self.assertIsNone(builder._document)
            self._open(builder, path)
            self.assertEqual(pairs(), [("Alpha", 0), ("Beta", 1),
                                       ("Pack/Missing", 2)])
            with patch.object(course_builder, "messagebox", mock_mb):
                builder.new_course()
            self.assertEqual(builder.entries, [])
            self.assertIsNone(builder._document)

    def test_dirty_opened_document_close_and_exit_prompt(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "mine.crs"
            path.write_bytes(
                b"#COURSE:Mine;\n#SONG:Pack/Alpha:Hard:;\n"
                b"#SONG:Pack/Beta:Medium:;\n")
            builder = self._builder()
            self._open(builder, path)
            # Clean opened document: exit needs no prompt.
            mock_mb = Mock()
            with patch.object(course_builder, "messagebox", mock_mb):
                self.assertTrue(
                    builder.confirm_discard_for_app_exit())
            mock_mb.askyesno.assert_not_called()
            # Dirty: No keeps the app, Yes lets it quit.
            builder.entries = list(reversed(builder.entries))
            self.assertTrue(builder._is_dirty())
            mock_mb.askyesno.return_value = False
            with patch.object(course_builder, "messagebox", mock_mb):
                self.assertFalse(
                    builder.confirm_discard_for_app_exit())
            mock_mb.askyesno.return_value = True
            with patch.object(course_builder, "messagebox", mock_mb):
                self.assertTrue(
                    builder.confirm_discard_for_app_exit())
            self.assertIn("mine.crs",
                          mock_mb.askyesno.call_args[0][1])

    def test_dirty_opened_document_window_close_prompts(self):
        builder = CourseBuilder(
            parent=main_window_fake(), status=Mock(),
            button_factory=Mock(return_value=Mock()),
            selected_rows=lambda: [],
            library_rows=lambda: _open_library())
        mock_window = Mock()
        bindings = {}
        mock_window.bind.side_effect = (
            lambda seq, func: bindings.__setitem__(seq, func))
        mock_tk = Mock()
        mock_tk.Toplevel.return_value = mock_window
        mock_ttk = Mock()
        mock_ttk.Treeview.return_value.get_children.return_value = ()
        with patch.object(course_builder, "tk", mock_tk), \
                patch.object(course_builder, "ttk", mock_ttk):
            builder.open_dialog()
        raw = (b"#COURSE:Mine;\n#SONG:Pack/Alpha:Hard:;\n"
               b"#SONG:Pack/Beta:Medium:;\n")
        document, nodes = library_course.parse_course_document(raw)
        builder._document = document
        builder.entries = library_course.resolve_course_entries(
            nodes, _open_library())
        builder.title_var = _TitleVar("Mine")
        builder._rebaseline(raw, "/courses/mine.crs")
        mock_mb = Mock()
        with patch.object(course_builder, "messagebox", mock_mb):
            # Clean opened document closes silently.
            bindings["<Escape>"]()
            mock_mb.askyesno.assert_not_called()
            mock_window.destroy.assert_called_once()
            # Dirty: No keeps it open, Yes closes.
            mock_window.destroy.reset_mock()
            builder.entries = list(reversed(builder.entries))
            mock_mb.askyesno.return_value = False
            bindings["<Escape>"]()
            mock_window.destroy.assert_not_called()
            mock_mb.askyesno.return_value = True
            bindings["<Escape>"]()
            mock_window.destroy.assert_called_once()
            self.assertIn("mine.crs",
                          mock_mb.askyesno.call_args[0][1])

    def test_reload_rebaselines_effect_and_forgets_removal(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "mine.crs"
            path.write_bytes(
                b"#COURSE:Mine;\n"
                b"#MODS:TIME=10:LEN=5:MODS=reverse;\n"
                b"#SONG:Pack/Missing:Hard:;\n"
                b"#SONG:Pack/Beta:Medium:;\n")
            builder = self._builder()
            self._open(builder, path)
            builder._last_removal = [(0, builder.entries[0])]
            # The missing song appears in the reloaded library: the
            # mods now land on it, but that is the library changing,
            # not an edit — no effect warning, not dirty.
            builder._library_rows = lambda: _open_library() + [
                {"Pack": "Pack", "Title": "Missing",
                 "Type": "dance-single", "Difficulty": "Hard",
                 "Meter": "9", "Time": 100,
                 "Course path": "Pack/Missing", "Chart": ""}]
            mock_mb = Mock()
            with patch.object(course_builder, "messagebox", mock_mb):
                builder.on_library_reloaded()
            mock_mb.askyesno.assert_not_called()
            self.assertIsNone(builder._last_removal)
            self.assertFalse(builder._is_dirty())
            self.assertIsNone(library_course.effect_warning(
                builder._document, builder.entries,
                builder._effect_baseline))

    def test_reload_keeps_earned_effect_warning(self):
        # Issue #395: reordering earns the warning; a library
        # reload afterwards must not forgive it in the preview
        # or at save.
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "mine.crs"
            original = (b"#COURSE:Mine;\n"
                        b"#SONG:Pack/Alpha:Hard:;\n"
                        b"#GAINSECONDS:60;\n"
                        b"#SONG:Pack/Beta:Medium:;\n")
            path.write_bytes(original)
            builder = self._builder()
            self._open(builder, path)
            builder.entries = list(reversed(builder.entries))
            warning = library_course.effect_warning(
                builder._document, builder.entries,
                builder._effect_baseline)
            self.assertIsNotNone(warning)
            self.assertIn("Nonstop to Survival", warning.message)
            mock_mb = Mock()
            with patch.object(course_builder, "messagebox", mock_mb):
                builder.on_library_reloaded()
            mock_mb.askyesno.assert_not_called()
            warning = library_course.effect_warning(
                builder._document, builder.entries,
                builder._effect_baseline)
            self.assertIsNotNone(warning)
            self.assertIn("Nonstop to Survival", warning.message)
            labels = [Mock() for _ in range(3)]
            builder._preview_labels = labels
            builder._refresh_preview()
            shown = [label.configure.call_args[1]["text"]
                     for label in labels]
            self.assertTrue(
                any("Nonstop to Survival" in text
                    for text in shown), shown)
            # Save still asks, and declining writes nothing.
            mock_mb.askyesno.return_value = False
            with patch.object(course_builder, "messagebox", mock_mb):
                builder.save_course()
            self.assertIn(
                "Nonstop to Survival",
                mock_mb.askyesno.call_args[0][1])
            self.assertEqual(path.read_bytes(), original)

    def test_reload_mods_warning_neutralized_by_song_appearing(self):
        # Proposal 0039 stage 2 changes this expectation (was
        # test_reload_keeps_earned_mods_warning under #395): the
        # reorder earns a timed-mods warning while Missing is
        # unresolved, but once Missing appears the reorder no
        # longer changes which song receives the mods, so the
        # warning is genuinely neutral and stops.
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "mine.crs"
            path.write_bytes(
                b"#COURSE:Mine;\n"
                b"#MODS:TIME=10:LEN=5:MODS=reverse;\n"
                b"#SONG:Pack/Missing:Hard:;\n"
                b"#SONG:Pack/Beta:Medium:;\n")
            builder = self._builder()
            self._open(builder, path)
            builder.entries = list(reversed(builder.entries))
            warning = library_course.effect_warning(
                builder._document, builder.entries,
                builder._effect_baseline)
            self.assertIsNotNone(warning)
            self.assertIn("Timed mods changed", warning.message)
            builder._library_rows = lambda: _open_library() + [
                {"Pack": "Pack", "Title": "Missing",
                 "Type": "dance-single", "Difficulty": "Hard",
                 "Meter": "9", "Time": 100,
                 "Course path": "Pack/Missing", "Chart": ""}]
            mock_mb = Mock()
            with patch.object(course_builder, "messagebox", mock_mb):
                builder.on_library_reloaded()
            self.assertIsNone(library_course.effect_warning(
                builder._document, builder.entries,
                builder._effect_baseline))

    def test_reload_song_disappearing_warns_about_nothing(self):
        # The reverse re-resolution: Alpha stops resolving, so
        # the pending mods land on Beta instead. That is the
        # library changing, not an edit (#395).
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "mine.crs"
            path.write_bytes(
                b"#COURSE:Mine;\n"
                b"#MODS:TIME=10:LEN=5:MODS=reverse;\n"
                b"#SONG:Pack/Alpha:Hard:;\n"
                b"#SONG:Pack/Beta:Medium:;\n")
            builder = self._builder()
            self._open(builder, path)
            builder._library_rows = lambda: []
            mock_mb = Mock()
            with patch.object(course_builder, "messagebox", mock_mb):
                builder.on_library_reloaded()
            mock_mb.askyesno.assert_not_called()
            self.assertEqual(
                builder.entries[0]["_course_entry"].classification,
                "unresolved")
            self.assertFalse(builder._is_dirty())
            self.assertIsNone(library_course.effect_warning(
                builder._document, builder.entries,
                builder._effect_baseline))

    def test_reload_criteria_reorder_warning_survives(self):
        # Issues #395 + #397 together: moving the criteria
        # entry with its own gain away from the top loses
        # Survival, and the reload keeps that warning.
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "mine.crs"
            path.write_bytes(
                b"#COURSE:Mine;\n"
                b"#SONGSELECT:GAINSECONDS=30;\n"
                b"#SONG:Pack/Alpha:Hard:;\n")
            builder = self._builder()
            self._open(builder, path)
            self.assertEqual(builder._effect_baseline[1],
                             "Survival")
            builder.entries = list(reversed(builder.entries))
            mock_mb = Mock()
            with patch.object(course_builder, "messagebox", mock_mb):
                builder.on_library_reloaded()
            warning = library_course.effect_warning(
                builder._document, builder.entries,
                builder._effect_baseline)
            self.assertIsNotNone(warning)
            self.assertIn("no longer Survival", warning.message)

    def test_reload_node_less_removal_still_an_edit(self):
        # The delta re-baseline runs before the node-less
        # prompt, so agreeing to remove saved-new rows still
        # compares as an edit against the saved file (#395).
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "new.crs"
            builder = self._builder([dict(_open_library()[0])])
            builder.title_var.set("Fresh")
            mock_fd = Mock(
                asksaveasfilename=Mock(return_value=str(path)))
            mock_mb = Mock()
            mock_mb.askyesno.return_value = True
            with patch.object(course_builder, "filedialog", mock_fd), \
                    patch.object(course_builder, "messagebox", mock_mb):
                builder.save_new()
            self.assertFalse(builder._entries_changed())
            with patch.object(course_builder, "messagebox", mock_mb):
                builder.on_library_reloaded()
            self.assertEqual(builder.entries, [])
            self.assertTrue(builder._entries_changed())
            self.assertTrue(builder._is_dirty())

    def test_save_as_starts_in_open_files_folder(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "mine.crs"
            path.write_bytes(
                b"#COURSE:Mine;\n#SONG:Pack/Alpha:Hard:;\n")
            builder = self._builder()
            self._open(builder, path)
            target = Path(directory) / "copy.crs"
            mock_fd = Mock(
                asksaveasfilename=Mock(return_value=str(target)))
            mock_mb = Mock()
            with patch.object(course_builder, "filedialog", mock_fd), \
                    patch.object(course_builder, "messagebox", mock_mb):
                builder.save_as()
            kwargs = mock_fd.asksaveasfilename.call_args[1]
            self.assertEqual(kwargs["initialdir"], directory)
            self.assertEqual(kwargs["initialfile"], "mine.crs")

    def test_reload_wording_when_no_opened_entries(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "new.crs"
            builder = self._builder([dict(_open_library()[0])])
            builder.title_var.set("Fresh")
            mock_fd = Mock(
                asksaveasfilename=Mock(return_value=str(path)))
            mock_mb = Mock()
            with patch.object(course_builder, "filedialog", mock_fd), \
                    patch.object(course_builder, "messagebox", mock_mb):
                builder.save_new()
            mock_mb.askyesno.return_value = True
            with patch.object(course_builder, "messagebox", mock_mb):
                builder.on_library_reloaded()
            question = mock_mb.askyesno.call_args[0][1]
            self.assertNotIn("keeping the opened course", question)
            self.assertIn("saved file stays attached", question)
            self.assertEqual(builder.entries, [])
            self.assertEqual(builder._current_path, str(path))


class CourseBuilderReloadBaselineTests(unittest.TestCase):
    """Proposal 0039 stage 2: saved queue plus replayed Applies."""

    def _open_raw(self, directory, raw, library=None):
        path = Path(directory) / "mine.crs"
        path.write_bytes(raw)
        builder = make_builder(
            [], _open_library() if library is None else library)
        builder.title_var = _TitleVar()
        mock_fd = Mock(askopenfilename=Mock(return_value=str(path)))
        mock_mb = Mock()
        mock_mb.askyesno.return_value = True
        with patch.object(course_builder, "filedialog", mock_fd), \
                patch.object(course_builder, "messagebox", mock_mb):
            builder.open_course()
        return builder, path

    def _reload(self, builder, library=None, answer=True):
        if library is not None:
            builder._library_rows = lambda: list(library)
        mock_mb = Mock()
        mock_mb.askyesno.return_value = answer
        with patch.object(course_builder, "messagebox", mock_mb):
            builder.on_library_reloaded()
        return mock_mb

    def _warning(self, builder):
        return library_course.effect_warning(
            builder._document, builder.entries,
            builder._effect_baseline, builder._details)

    def _missing_library(self):
        return _open_library() + [{
            "Pack": "Pack", "Title": "Missing",
            "Type": "dance-single", "Difficulty": "Hard",
            "Meter": "9", "Time": 100,
            "Course path": "Pack/Missing", "Chart": ""}]

    def test_hidden_edit_warns_after_song_appears_on_reload(self):
        # Issue #407 minimal case: removing the first Missing
        # changes nothing while Missing is unresolved; once it
        # appears, the course is Survival where the saved queue
        # is Nonstop, and the warning must fire.
        raw = (b"#COURSE:Mine;\n"
               b"#SONG:Pack/Missing:Hard:;\n"
               b"#GAINSECONDS:30;\n"
               b"#SONG:Pack/Missing:Hard:;\n")
        with tempfile.TemporaryDirectory() as directory:
            builder, path = self._open_raw(directory, raw)
            builder.entries = builder.entries[1:]
            self.assertIsNone(self._warning(builder))
            self._reload(builder, self._missing_library())
            warning = self._warning(builder)
            self.assertIsNotNone(warning)
            self.assertIn("Nonstop to Survival", warning.message)
            labels = [Mock() for _ in range(3)]
            builder._preview_labels = labels
            builder._refresh_preview()
            shown = [label.configure.call_args[1]["text"]
                     for label in labels]
            self.assertTrue(
                any("Nonstop to Survival" in text
                    for text in shown), shown)
            # Save asks, and declining writes nothing.
            mock_mb = Mock()
            mock_mb.askyesno.return_value = False
            with patch.object(course_builder, "messagebox", mock_mb):
                builder.save_course()
            self.assertIn(
                "Nonstop to Survival",
                mock_mb.askyesno.call_args[0][1])
            self.assertEqual(path.read_bytes(), raw)
            # A second reload keeps the same warning state.
            self._reload(builder)
            warning = self._warning(builder)
            self.assertIsNotNone(warning)
            self.assertIn("Nonstop to Survival", warning.message)

    def test_still_real_warning_survives_apply_and_reload(self):
        raw = (b"#COURSE:Mine;\n"
               b"#SONG:Pack/Alpha:Hard:;\n"
               b"#GAINSECONDS:60;\n"
               b"#SONG:Pack/Beta:Medium:;\n")
        with tempfile.TemporaryDirectory() as directory:
            builder, _path = self._open_raw(directory, raw)
            builder.entries = list(reversed(builder.entries))
            self.assertIsNotNone(self._warning(builder))
            builder._apply_details(
                library_course.CourseDetails(description="Hi"))
            self.assertIsNotNone(self._warning(builder))
            self._reload(builder)
            warning = self._warning(builder)
            self.assertIsNotNone(warning)
            self.assertIn("Nonstop to Survival", warning.message)

    def test_reorder_remove_then_entry_apply_stays_silent(self):
        # The Revision 0 counterexample, entry-settings family:
        # applying gain after a reorder or removal must not
        # accuse a neighbour, before or after reload.
        raw = (b"#COURSE:Mine;\n"
               b"#SONG:Pack/Alpha:Hard:;\n"
               b"#SONG:Pack/Beta:Medium:;\n")
        for edit in ("reorder", "remove"):
            with self.subTest(edit=edit), \
                    tempfile.TemporaryDirectory() as directory:
                builder, _path = self._open_raw(directory, raw)
                if edit == "reorder":
                    builder.entries = list(
                        reversed(builder.entries))
                    index = 1  # Alpha, now second
                else:
                    builder.entries = builder.entries[1:]
                    index = 0  # Beta, now first
                builder._apply_entry_settings(
                    index, library_course.EntrySettings(gain=30.0))
                self.assertIsNone(self._warning(builder))
                self._reload(builder)
                self.assertIsNone(self._warning(builder))

    def test_reorder_remove_then_details_apply_stays_silent(self):
        # The same matrix for the details family, whose delta
        # arithmetic differs from the entry replace rule.
        raw = (b"#COURSE:Mine;\n"
               b"#SONG:Pack/Alpha:Hard:;\n"
               b"#SONG:Pack/Beta:Medium:;\n")
        for edit in ("reorder", "remove"):
            with self.subTest(edit=edit), \
                    tempfile.TemporaryDirectory() as directory:
                builder, _path = self._open_raw(directory, raw)
                if edit == "reorder":
                    builder.entries = list(
                        reversed(builder.entries))
                else:
                    builder.entries = builder.entries[1:]
                builder._apply_details(
                    library_course.CourseDetails(gain=30.0))
                self.assertIsNone(self._warning(builder))
                self._reload(builder)
                self.assertIsNone(self._warning(builder))

    def test_added_and_duplicated_row_applies_stay_silent(self):
        # Added and duplicated rows have no baseline counterpart;
        # the same record-and-replay rule covers them.
        raw = (b"#COURSE:Mine;\n"
               b"#SONG:Pack/Alpha:Hard:;\n"
               b"#SONG:Pack/Beta:Medium:;\n")
        with tempfile.TemporaryDirectory() as directory:
            builder, _path = self._open_raw(directory, raw)
            added = builder._prepare_added_rows(
                [dict(_open_library()[0])])[0]
            builder.entries.insert(0, added)
            builder._apply_entry_settings(
                0, library_course.EntrySettings(gain=30.0))
            self.assertIsNone(self._warning(builder))
            # Keep the node-less row at the reload prompt.
            self._reload(builder, answer=False)
            self.assertEqual(len(builder.entries), 3)
            self.assertIsNone(self._warning(builder))
        with tempfile.TemporaryDirectory() as directory:
            builder, _path = self._open_raw(directory, raw)
            added = builder._prepare_added_rows(
                [dict(_open_library()[0])])[0]
            builder.entries.insert(0, added)
            builder._apply_details(
                library_course.CourseDetails(gain=30.0))
            self.assertIsNone(self._warning(builder))
            self._reload(builder, answer=False)
            self.assertIsNone(self._warning(builder))
        with tempfile.TemporaryDirectory() as directory:
            builder, _path = self._open_raw(directory, raw)
            builder.tree = Mock()
            builder.tree.get_children.return_value = ()
            builder.tree.selection.return_value = ("0",)
            builder.duplicate_entries()
            builder._apply_entry_settings(
                1, library_course.EntrySettings(gain=30.0))
            self.assertIsNone(self._warning(builder))
            self._reload(builder)
            self.assertIsNone(self._warning(builder))

    def test_mixed_applies_replay_in_order_index_built_once(self):
        raw = (b"#COURSE:Mine;\n"
               b"#SONG:Pack/Alpha:Hard:;\n"
               b"#SONG:Pack/Beta:Medium:;\n")
        with tempfile.TemporaryDirectory() as directory:
            builder, _path = self._open_raw(directory, raw)
            builder._apply_details(
                library_course.CourseDetails(gain=10.0))
            builder._apply_entry_settings(
                0, library_course.EntrySettings(gain=30.0))
            self.assertIsNone(self._warning(builder))
            real_index = course_builder.course_library_index
            real_resolve = course_builder.resolve_course_entries
            counts = {"index": 0, "resolve": 0}

            def counting_index(rows):
                counts["index"] += 1
                return real_index(rows)

            def counting_resolve(*args, **kwargs):
                counts["resolve"] += 1
                return real_resolve(*args, **kwargs)

            with patch.object(course_builder,
                              "course_library_index",
                              counting_index), \
                    patch.object(course_builder,
                                 "resolve_course_entries",
                                 counting_resolve):
                self._reload(builder)
            # Current + saved + two queues per record, one index.
            self.assertEqual(counts, {"index": 1, "resolve": 6})
            self.assertIsNone(self._warning(builder))
            # A second reload replays the same records silently.
            self._reload(builder)
            self.assertIsNone(self._warning(builder))

    def test_applies_after_reload_stay_silent(self):
        raw = (b"#COURSE:Mine;\n"
               b"#SONG:Pack/Alpha:Hard:;\n"
               b"#SONG:Pack/Beta:Medium:;\n")
        with tempfile.TemporaryDirectory() as directory:
            builder, _path = self._open_raw(directory, raw)
            self._reload(builder)
            builder._apply_details(
                library_course.CourseDetails(gain=10.0))
            self.assertIsNone(self._warning(builder))
            builder._apply_entry_settings(
                1, library_course.EntrySettings(gain=45.0))
            self.assertIsNone(self._warning(builder))
            self._reload(builder)
            self.assertIsNone(self._warning(builder))

    def test_undo_remove_does_not_retract_apply_record(self):
        raw = (b"#COURSE:Mine;\n"
               b"#SONG:Pack/Alpha:Hard:;\n"
               b"#SONG:Pack/Beta:Medium:;\n")
        with tempfile.TemporaryDirectory() as directory:
            builder, _path = self._open_raw(directory, raw)
            builder._apply_details(
                library_course.CourseDetails(gain=10.0))
            builder.tree = Mock()
            builder.tree.get_children.return_value = ()
            builder.tree.selection.return_value = ("1",)
            builder.remove_entries()
            builder.undo_remove()
            self.assertEqual(
                len(builder._effect_baseline_applies), 1)
            self.assertIsNone(self._warning(builder))
            self._reload(builder)
            self.assertIsNone(self._warning(builder))

    def test_baseline_after_save_is_the_saved_queue(self):
        # Save a reordered queue, reload, then remove the first
        # entry: the warning is judged against the saved queue
        # (Survival), not the opened file (Nonstop).
        raw = (b"#COURSE:Mine;\n"
               b"#SONG:Pack/Alpha:Hard:;\n"
               b"#GAINSECONDS:30;\n"
               b"#SONG:Pack/Beta:Medium:;\n")
        with tempfile.TemporaryDirectory() as directory:
            builder, _path = self._open_raw(directory, raw)
            builder.entries = list(reversed(builder.entries))
            mock_mb = Mock()
            mock_mb.askyesno.return_value = True
            with patch.object(course_builder, "messagebox", mock_mb):
                builder.save_course()
            self.assertIsNone(self._warning(builder))
            self.assertEqual(builder._effect_baseline_applies, [])
            self._reload(builder)
            builder.entries = builder.entries[1:]
            self._reload(builder)
            warning = self._warning(builder)
            self.assertIsNotNone(warning)
            self.assertIn("no longer Survival", warning.message)

    def test_entry_apply_replays_with_entry_rule(self):
        # Replay must use the entry replace rule, not the
        # details delta rule: moving Beta above the sticky gain
        # and then applying gain 0 to it warns about nothing,
        # before or after a reload.
        raw = (b"#COURSE:Mine;\n"
               b"#SONG:Pack/Alpha:Hard:;\n"
               b"#GAINSECONDS:60;\n"
               b"#SONG:Pack/Beta:Medium:;\n")
        with tempfile.TemporaryDirectory() as directory:
            builder, _path = self._open_raw(directory, raw)
            builder.entries = list(reversed(builder.entries))
            builder._apply_entry_settings(
                0, library_course.EntrySettings(gain=0.0))
            self.assertIsNone(self._warning(builder))
            self._reload(builder)
            self.assertIsNone(self._warning(builder))

    def test_save_empties_apply_records(self):
        # Saving establishes a new baseline, so the Apply list
        # empties; replaying the pre-save Apply after a reload
        # would manufacture a warning about both songs.
        raw = (b"#COURSE:Mine;\n"
               b"#SONG:Pack/Alpha:Hard:;\n"
               b"#SONG:Pack/Beta:Medium:;\n")
        with tempfile.TemporaryDirectory() as directory:
            builder, _path = self._open_raw(directory, raw)
            builder._apply_details(
                library_course.CourseDetails(gain=30.0))
            self.assertEqual(
                len(builder._effect_baseline_applies), 1)
            mock_mb = Mock()
            mock_mb.askyesno.return_value = True
            with patch.object(course_builder, "messagebox", mock_mb):
                builder.save_course()
            self.assertEqual(builder._effect_baseline_applies, [])
            self.assertIsNone(self._warning(builder))
            self._reload(builder)
            self.assertIsNone(self._warning(builder))

    def test_invalid_criteria_first_survives_reload(self):
        # Stage 1 classification composes with the re-resolved
        # baseline: the malformed entry is not loaded, so the
        # gain after it makes the course Survival.
        raw = (b"#COURSE:Mine;\n"
               b"#SONGSELECT:GROUP=,;\n"
               b"#GAINSECONDS:30;\n"
               b"#SONG:Pack/Alpha:Hard:;\n")
        with tempfile.TemporaryDirectory() as directory:
            builder, _path = self._open_raw(directory, raw)
            self.assertEqual(builder._effect_baseline[1],
                             "Survival")
            self._reload(builder)
            self.assertEqual(builder._effect_baseline[1],
                             "Survival")
            self.assertIsNone(self._warning(builder))

    def test_failed_details_apply_leaves_baseline_and_records(self):
        raw = (b"#COURSE:Mine;\n"
               b"#SONG:Pack/Alpha:Hard:;\n")
        with tempfile.TemporaryDirectory() as directory:
            builder, _path = self._open_raw(directory, raw)
            baseline = builder._effect_baseline
            real = course_builder.effect_snapshot
            calls = []

            def flaky(*args):
                calls.append(1)
                if len(calls) > 1:
                    raise AssertionError("boom")
                return real(*args)

            with patch.object(
                    course_builder, "effect_snapshot", flaky):
                with self.assertRaises(AssertionError):
                    builder._apply_details(
                        library_course.CourseDetails(lives=4))
            self.assertEqual(builder._details,
                             library_course.CourseDetails())
            self.assertIs(builder._effect_baseline, baseline)
            self.assertEqual(builder._effect_baseline_applies, [])

    def test_detach_clears_retained_baseline_state(self):
        raw = (b"#COURSE:Mine;\n"
               b"#SONG:Pack/Alpha:Hard:;\n")
        with tempfile.TemporaryDirectory() as directory:
            builder, _path = self._open_raw(directory, raw)
            builder._apply_details(
                library_course.CourseDetails(lives=4))
            self.assertEqual(
                len(builder._effect_baseline_applies), 1)
            mock_mb = Mock()
            mock_mb.askyesno.return_value = True
            with patch.object(course_builder, "messagebox", mock_mb):
                builder.clear_queue()
            self.assertIsNone(builder._effect_baseline)
            self.assertIsNone(builder._effect_baseline_rows)
            self.assertIsNone(builder._effect_baseline_details)
            self.assertEqual(builder._effect_baseline_applies, [])

    def test_reload_establishes_baseline_when_none_existed(self):
        raw = (b"#COURSE:Mine;\n"
               b"#SONG:Pack/Alpha:Hard:;\n"
               b"#GAINSECONDS:30;\n"
               b"#SONG:Pack/Beta:Medium:;\n")
        with tempfile.TemporaryDirectory() as directory:
            builder, _path = self._open_raw(directory, raw)
            builder._clear_effect_baseline()
            self._reload(builder)
            self.assertIsNotNone(builder._effect_baseline)
            self.assertEqual(
                [row["Title"]
                 for row in builder._effect_baseline_rows],
                ["Alpha", "Beta"])
            self.assertEqual(builder._effect_baseline_applies, [])
            self.assertIsNone(self._warning(builder))
            builder.entries = list(reversed(builder.entries))
            self.assertIsNotNone(self._warning(builder))


class CourseBuilderEffectPreviewTests(unittest.TestCase):
    def test_effect_warning_first_among_confirms_in_preview(self):
        builder = make_builder([], _open_library())
        builder.title_var = _TitleVar()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "mine.crs"
            path.write_bytes(
                b"#COURSE:Mine;\n#SONG:Pack/Alpha:Hard:;\n"
                b"#MODS:X=1;\n#SONG:Pack/Missing:Hard:;\n"
                b"#SONG:Pack/Beta:Medium:;\n")
            mock_fd = Mock(askopenfilename=Mock(return_value=str(path)))
            mock_mb = Mock()
            mock_mb.askyesno.return_value = True
            with patch.object(course_builder, "filedialog", mock_fd), \
                    patch.object(course_builder, "messagebox", mock_mb):
                builder.open_course()
            builder.entries = [builder.entries[0], builder.entries[2]]
            builder.entries[1]["Type"] = "dance-double"
            labels = [Mock() for _ in range(3)]
            builder._preview_labels = labels
            builder._refresh_preview()
            shown = [label.configure.call_args[1]["text"]
                     for label in labels]
            self.assertIn("Timed mods changed", shown[0])

    def test_heading_and_save_label_follow_current_path(self):
        builder = make_builder([], _open_library())
        builder._heading_var = Mock()
        builder._save_button = Mock()
        builder._current_path = "/courses/mine.crs"
        builder._update_heading_and_save_button()
        builder._heading_var.set.assert_called_with("mine.crs")
        builder._save_button.configure.assert_called_with(text="Save")
        self.assertIn("Save", builder._buttons)
        builder._current_path = None
        builder._update_heading_and_save_button()
        builder._heading_var.set.assert_called_with("Build a new course")
        builder._save_button.configure.assert_called_with(
            text="Save new .CRS…")


class CourseBuilderDetailsTests(unittest.TestCase):
    """Proposal 0037: details state, validation, and save flows."""

    def _builder(self, entries=()):
        builder = make_builder(entries, _open_library())
        builder.title_var = _TitleVar()
        builder.tree = Mock()
        builder.tree.get_children.return_value = ()
        builder.tree.selection.return_value = ()
        builder.count_var = Mock()
        return builder

    def _open(self, builder, path, answer=True):
        mock_fd = Mock(askopenfilename=Mock(return_value=str(path)))
        mock_mb = Mock()
        mock_mb.askyesno.return_value = answer
        with patch.object(course_builder, "filedialog", mock_fd), \
                patch.object(course_builder, "messagebox", mock_mb):
            builder.open_course()
        return mock_mb

    def test_details_input_trims_and_validates_changed_fields(self):
        builder = self._builder()
        details, error = builder._details_from_input({
            "description": "  padded  ", "lives": "4",
            "meter": "0", "gain": "0.1", "repeat": True})
        self.assertIsNone(error)
        self.assertEqual(details.description, "padded")
        self.assertEqual(details.meter, 0)
        for raw in ({"description": "a:b"}, {"description": "a\\ "},
                    {"lives": "-1"}, {"lives": "1.5"},
                    {"lives": "2147483648"}, {"meter": "-2"},
                    {"gain": "nan"}, {"gain": "-5"},
                    {"gain": "1e999"}):
            with self.subTest(raw=raw):
                _details, error = builder._details_from_input(raw)
                self.assertIsNotNone(error)
        # An unchanged unsafe existing value is exempt.
        builder._details = library_course.CourseDetails(
            description="a:b")
        details, error = builder._details_from_input(
            {"description": "a:b", "lives": "2"})
        self.assertIsNone(error)
        self.assertEqual(details.lives, 2)

    @unittest.skipIf(os.name == "nt",
                     "symlink creation needs privilege there")
    def test_browse_details_image_through_linked_folder(self):
        # The course folder is reached through a link and
        # the image is picked under that spelling: the field
        # gets the plain filename, not a path back out
        # through the link's target.
        with tempfile.TemporaryDirectory() as directory:
            real = Path(directory) / "real"
            real.mkdir()
            (real / "mine.crs").write_bytes(
                b"#COURSE:Mine;\n#SONG:Pack/Alpha:Hard:;\n")
            (real / "banner.png").write_bytes(b"png")
            linked = Path(directory) / "linked"
            linked.symlink_to(real, target_is_directory=True)
            builder = self._builder()
            builder._current_path = str(linked / "mine.crs")
            builder._details_vars = {"banner": _TitleVar()}
            mock_fd = Mock(askopenfilename=Mock(
                return_value=str(linked / "banner.png")))
            with patch.object(course_builder, "filedialog",
                              mock_fd):
                builder._browse_details_image("banner")
            self.assertEqual(
                builder._details_vars["banner"].get(),
                "banner.png")

    @unittest.skipIf(os.name == "nt",
                     "symlink creation needs privilege there")
    def test_browse_details_image_through_linked_subfolder(self):
        # The image subfolder is a link to elsewhere:
        # Browse keeps the spelled remainder the game
        # will traverse, not the link target's location.
        with tempfile.TemporaryDirectory() as directory:
            courses = Path(directory) / "Courses"
            courses.mkdir()
            (courses / "mine.crs").write_bytes(
                b"#COURSE:Mine;\n#SONG:Pack/Alpha:Hard:;\n")
            shared_art = Path(directory) / "shared" / "art"
            shared_art.mkdir(parents=True)
            (shared_art / "banner.png").write_bytes(b"png")
            (courses / "art").symlink_to(
                shared_art, target_is_directory=True)
            builder = self._builder()
            builder._current_path = str(courses / "mine.crs")
            builder._details_vars = {"banner": _TitleVar()}
            mock_fd = Mock(askopenfilename=Mock(
                return_value=str(
                    courses / "art" / "banner.png")))
            with patch.object(course_builder, "filedialog",
                              mock_fd):
                builder._browse_details_image("banner")
            self.assertEqual(
                builder._details_vars["banner"].get(),
                "art/banner.png")

    @unittest.skipIf(os.name == "nt",
                     "symlink creation needs privilege there")
    def test_browse_details_image_dotdot_names_real_folder(self):
        # The course path goes through a link then "..", so
        # the folder the OS resolves is not the one textual
        # ".." removal names. An image picked from the
        # look-alike folder must not relativize to the plain
        # filename: that would name a different image.
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory) / "base"
            lookalike = base / "Courses"
            lookalike.mkdir(parents=True)
            (lookalike / "banner.png").write_bytes(b"png")
            real = Path(directory) / "elsewhere" / "Courses"
            real.mkdir(parents=True)
            (real / "mine.crs").write_bytes(
                b"#COURSE:Mine;\n#SONG:Pack/Alpha:Hard:;\n")
            inner = Path(directory) / "elsewhere" / "inner"
            inner.mkdir()
            (base / "link").symlink_to(
                inner, target_is_directory=True)
            builder = self._builder()
            builder._current_path = str(
                base / "link" / ".." / "Courses" / "mine.crs")
            builder._details_vars = {"banner": _TitleVar()}
            mock_fd = Mock(askopenfilename=Mock(
                return_value=str(lookalike / "banner.png")))
            with patch.object(course_builder, "filedialog",
                              mock_fd):
                builder._browse_details_image("banner")
            self.assertEqual(
                builder._details_vars["banner"].get(),
                "../../base/Courses/banner.png")

    @unittest.skipIf(os.name == "nt",
                     "symlink creation needs privilege there")
    def test_browse_details_image_mixed_link_spellings(self):
        # Course opened through a link, image picked by its
        # real path, and the reverse: both relativize to
        # the plain filename, which needs the image side
        # resolved as well as the course folder.
        with tempfile.TemporaryDirectory() as directory:
            real = Path(directory) / "real"
            real.mkdir()
            (real / "mine.crs").write_bytes(
                b"#COURSE:Mine;\n#SONG:Pack/Alpha:Hard:;\n")
            (real / "banner.png").write_bytes(b"png")
            linked = Path(directory) / "linked"
            linked.symlink_to(real, target_is_directory=True)
            for current, picked in (
                    (linked / "mine.crs", real / "banner.png"),
                    (real / "mine.crs", linked / "banner.png")):
                with self.subTest(current=str(current)):
                    builder = self._builder()
                    builder._current_path = str(current)
                    builder._details_vars = {
                        "banner": _TitleVar()}
                    mock_fd = Mock(askopenfilename=Mock(
                        return_value=str(picked)))
                    with patch.object(
                            course_builder, "filedialog",
                            mock_fd):
                        builder._browse_details_image("banner")
                    self.assertEqual(
                        builder._details_vars["banner"].get(),
                        "banner.png")

    @unittest.skipUnless(os.name == "nt", "Windows junction")
    def test_browse_details_image_through_junction_subfolder(
            self):
        # The Windows form of the linked-subfolder pin: a
        # junction needs no privilege, so this runs in
        # windows-ui where the symlink form skips.
        import subprocess
        with tempfile.TemporaryDirectory() as directory:
            courses = Path(directory) / "Courses"
            courses.mkdir()
            (courses / "mine.crs").write_bytes(
                b"#COURSE:Mine;\n#SONG:Pack/Alpha:Hard:;\n")
            shared_art = Path(directory) / "shared" / "art"
            shared_art.mkdir(parents=True)
            (shared_art / "banner.png").write_bytes(b"png")
            subprocess.run(
                ["cmd", "/c", "mklink", "/J",
                 str(courses / "art"), str(shared_art)],
                check=True, capture_output=True)
            builder = self._builder()
            builder._current_path = str(courses / "mine.crs")
            builder._details_vars = {"banner": _TitleVar()}
            mock_fd = Mock(askopenfilename=Mock(
                return_value=str(
                    courses / "art" / "banner.png")))
            with patch.object(course_builder, "filedialog",
                              mock_fd):
                builder._browse_details_image("banner")
            self.assertEqual(
                builder._details_vars["banner"].get(),
                "art/banner.png")

    def test_open_seeds_details_and_edit_dirties_then_cleans(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "mine.crs"
            path.write_bytes(
                b"#COURSE:Mine;\n#LIVES:4;\n"
                b"#SONG:Pack/Alpha:Hard:;\n")
            builder = self._builder()
            self._open(builder, path)
            self.assertEqual(builder._details.lives, 4)
            self.assertFalse(builder._is_dirty())
            builder._apply_details(
                library_course.CourseDetails(lives=2))
            self.assertTrue(builder._is_dirty())
            builder._apply_details(
                library_course.CourseDetails(lives=4))
            self.assertFalse(builder._is_dirty())

    def test_fresh_details_dirty_without_entries(self):
        builder = self._builder()
        self.assertFalse(builder._is_dirty())
        builder._details = library_course.CourseDetails(lives=4)
        self.assertTrue(builder._is_dirty())
        self.assertIn("details", builder._discard_message("Closing"))

    def test_clear_detach_resets_details_reload_clear_keeps(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "mine.crs"
            path.write_bytes(
                b"#COURSE:Mine;\n#LIVES:4;\n"
                b"#SONG:Pack/Alpha:Hard:;\n")
            builder = self._builder()
            self._open(builder, path)
            mock_mb = Mock()
            mock_mb.askyesno.return_value = True
            with patch.object(course_builder, "messagebox", mock_mb):
                builder.clear_queue()
            self.assertEqual(
                builder._details, library_course.CourseDetails())
            self.assertEqual(builder.title_var.get(), "Mine")
        # Fresh-queue reload-clear calls _detach_document and must
        # keep the details, as it keeps the title.
        builder = self._builder([dict(_open_library()[0])])
        builder._details = library_course.CourseDetails(lives=4)
        mock_mb = Mock()
        mock_mb.askyesno.return_value = True
        with patch.object(course_builder, "messagebox", mock_mb):
            builder.on_library_reloaded()
        self.assertEqual(builder.entries, [])
        self.assertEqual(builder._details.lives, 4)

    def test_save_new_with_details_then_clean(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "new.crs"
            builder = self._builder([dict(_open_library()[0])])
            builder.title_var.set("New")
            builder._details = library_course.CourseDetails(
                description="Hi", gain=0.1)
            mock_fd = Mock(
                asksaveasfilename=Mock(return_value=str(path)))
            mock_mb = Mock()
            with patch.object(course_builder, "filedialog", mock_fd), \
                    patch.object(course_builder, "messagebox", mock_mb):
                builder.save_new()
            self.assertIn(b"#DESCRIPTION:Hi;", path.read_bytes())
            self.assertIn(b"#GAINSECONDS:0.1;", path.read_bytes())
            self.assertFalse(builder._is_dirty())

    def test_append_details_confirmation_after_same_file_refusal(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "target.crs"
            target.write_bytes(
                b"#COURSE:Target;\n#SONG:Pack/Alpha:Hard:;\n")
            builder = self._builder([dict(_open_library()[1])])
            builder._details = library_course.CourseDetails(lives=4)
            mock_fd = Mock(
                askopenfilename=Mock(return_value=str(target)))
            mock_mb = Mock()
            mock_mb.askyesno.return_value = False
            with patch.object(course_builder, "filedialog", mock_fd), \
                    patch.object(course_builder, "messagebox", mock_mb):
                builder.append_to_existing()
            # Cancelled confirmation changed no file.
            self.assertNotIn(b"Beta", target.read_bytes())
            mock_mb.askyesno.return_value = True
            with patch.object(course_builder, "filedialog", mock_fd), \
                    patch.object(course_builder, "messagebox", mock_mb):
                builder.append_to_existing()
            self.assertIn(b"Pack/Beta", target.read_bytes())
            self.assertNotIn(b"#LIVES", target.read_bytes())
            self.assertEqual(builder._details.lives, 4)

    def test_save_as_different_folder_relative_banner_confirms(self):
        with tempfile.TemporaryDirectory() as directory:
            folder_a = Path(directory) / "a"
            folder_b = Path(directory) / "b"
            folder_a.mkdir()
            folder_b.mkdir()
            path = folder_a / "mine.crs"
            path.write_bytes(
                b"#COURSE:Mine;\n#BANNER:banner.png;\n"
                b"#SONG:Pack/Alpha:Hard:;\n")
            builder = self._builder()
            self._open(builder, path)
            destination = folder_b / "mine.crs"
            mock_fd = Mock(asksaveasfilename=Mock(
                return_value=str(destination)))
            mock_mb = Mock()
            mock_mb.askyesno.return_value = False
            with patch.object(course_builder, "filedialog", mock_fd), \
                    patch.object(course_builder, "messagebox", mock_mb):
                builder.save_as()
            self.assertFalse(destination.exists())
            self.assertEqual(builder._current_path, str(path))
            mock_mb.askyesno.return_value = True
            with patch.object(course_builder, "filedialog", mock_fd), \
                    patch.object(course_builder, "messagebox", mock_mb):
                builder.save_as()
            self.assertTrue(destination.exists())

    def test_details_modal_layout_live(self):
        """Live Tk: every modal control mapped at requested size,
        Browse disabled fresh and enabled with a current path."""
        if course_builder.tk is None:
            self.skipTest("Tkinter is not installed")
        try:
            root = course_builder.tk.Tk()
        except course_builder.tk.TclError:
            self.skipTest("No display available for Tk")
        loaded = load_fonts()
        theme.apply_fonts(barlow=loaded.barlow, wendy=loaded.wendy)
        self.addCleanup(theme.apply_fonts, barlow=False, wendy=False)
        self.addCleanup(root.destroy)
        tk = course_builder.tk

        def factory(parent, text, command, primary=False):
            return tk.Button(
                parent, text=text, command=command,
                bg=theme.ACCENT_BG if primary else theme.BG_BUTTON,
                fg=theme.TEXT_ON_ACCENT, relief="flat",
                padx=theme.BUTTON_PADX, pady=theme.BUTTON_PADY,
                font=theme.FONT_BODY_BOLD, cursor="hand2")

        entries = [queue_row("S0")]
        builder = CourseBuilder(
            parent=root, status=tk.StringVar(), button_factory=factory,
            selected_rows=lambda: list(entries),
            library_rows=lambda: list(entries))
        builder.open_dialog()
        builder.window.geometry("720x440+0+0")
        builder.open_course_details()
        root.update_idletasks()
        root.update()
        dialog = builder._details_dialog
        self.assertTrue(dialog.winfo_ismapped())
        for field, button in builder._details_browse_buttons.items():
            self.assertTrue(button.winfo_ismapped(), field)
            self.assertEqual(str(button.cget("state")), "disabled")
        for text, button in builder._details_buttons.items():
            self.assertTrue(button.winfo_ismapped(), text)
            self.assertGreaterEqual(
                button.winfo_width(), button.winfo_reqwidth(), text)
            self.assertGreaterEqual(
                button.winfo_height(), button.winfo_reqheight(), text)
        # Apply an unchanged dialog: byte-identical no-op state.
        builder._details_buttons["Apply"].invoke()
        root.update()
        self.assertEqual(
            builder._details, library_course.CourseDetails())
        builder._current_path = "/tmp/mine.crs"
        builder.open_course_details()
        root.update_idletasks()
        root.update()
        for button in builder._details_browse_buttons.values():
            self.assertNotEqual(str(button.cget("state")), "disabled")
        builder._details_buttons["Cancel"].invoke()
        # A reopened builder resets the details (PR #394 panel).
        builder._details = library_course.CourseDetails(lives=4)
        builder.window.destroy()
        builder.window = None
        builder.open_dialog()
        root.update_idletasks()
        self.assertEqual(
            builder._details, library_course.CourseDetails())


class CourseBuilderDetailsPinTests(unittest.TestCase):
    def test_new_course_resets_details(self):
        builder = make_builder()
        builder.title_var = _TitleVar()
        builder._details = library_course.CourseDetails(lives=4)
        builder.refresh_queue = Mock()
        builder._set_dialog_status = Mock()
        mock_mb = Mock()
        mock_mb.askyesno.return_value = True
        with patch.object(course_builder, "messagebox", mock_mb):
            builder.new_course()
        self.assertEqual(
            builder._details, library_course.CourseDetails())

    def test_empty_queue_details_save_block_sentence(self):
        builder = make_builder()
        builder._details = library_course.CourseDetails(lives=4)
        mock_mb = Mock()
        with patch.object(course_builder, "messagebox", mock_mb):
            self.assertFalse(builder.validate())
        self.assertIn(
            "details cannot be saved until a chart is added",
            mock_mb.showerror.call_args[0][1])

    def test_gain_input_normalised_through_float32(self):
        builder = make_builder()
        details, error = builder._details_from_input(
            {"gain": "0.333333333333"})
        self.assertIsNone(error)
        self.assertEqual(
            library_course.format_course_gain(details.gain),
            "0.33333334")
        import struct
        self.assertEqual(
            details.gain,
            struct.unpack("f", struct.pack("f", 0.333333333333))[0])

    def test_reload_after_apply_does_not_resurrect_warning(self):
        builder = make_builder([], _open_library())
        builder.title_var = _TitleVar()
        builder.tree = Mock()
        builder.tree.get_children.return_value = ()
        builder.tree.selection.return_value = ()
        builder.count_var = Mock()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "mine.crs"
            path.write_bytes(
                b"#COURSE:Mine;\n#GAINSECONDS:60;\n"
                b"#SONG:Pack/Alpha:Hard:;\n")
            mock_fd = Mock(askopenfilename=Mock(return_value=str(path)))
            mock_mb = Mock()
            mock_mb.askyesno.return_value = True
            with patch.object(course_builder, "filedialog", mock_fd), \
                    patch.object(course_builder, "messagebox", mock_mb):
                builder.open_course()
            builder._apply_details(library_course.CourseDetails())
            self.assertIsNone(library_course.effect_warning(
                builder._document, builder.entries,
                builder._effect_baseline, builder._details))
            builder.on_library_reloaded()
            self.assertIsNone(library_course.effect_warning(
                builder._document, builder.entries,
                builder._effect_baseline, builder._details))


class CourseBuilderEntrySettingsTests(unittest.TestCase):
    """Proposal 0038: modal input, apply, fold, append, attacks."""

    def _builder(self, entries=()):
        builder = make_builder(entries, _open_library())
        builder.title_var = _TitleVar()
        builder.tree = Mock()
        builder.tree.get_children.return_value = ()
        builder.tree.selection.return_value = ()
        builder.count_var = Mock()
        return builder

    def _open(self, builder, path):
        mock_fd = Mock(askopenfilename=Mock(return_value=str(path)))
        mock_mb = Mock()
        mock_mb.askyesno.return_value = True
        with patch.object(course_builder, "filedialog", mock_fd), \
                patch.object(course_builder, "messagebox", mock_mb):
            builder.open_course()
        return mock_mb

    def test_entry_input_validation_per_changed_field(self):
        builder = self._builder()
        current = library_course.EntrySettings(
            mods="a\\b", award=2,
            attacks=(library_course.TimedAttack(10.0, 5.0, "wave"),))
        raw = {"secret": "hide", "no_difficult": True,
               "award": "2", "mods": "a\\b", "gain": "30"}
        settings, error = builder._entry_from_input(
            raw, current, True)
        self.assertIsNone(error)
        self.assertEqual(settings.secret, "hide")
        self.assertEqual(settings.mods, "a\\b")  # unchanged exempt
        self.assertEqual(settings.attacks, current.attacks)
        for changed, needle in [
                ({"award": "2147483648"}, "larger"),
                ({"award": "-1"}, "Award lives"),
                ({"mods": "showcourse"}, "Show"),
                ({"mods": "award2"}, "Award lives"),
                ({"mods": "a;b"}, "semicolons"),
                ({"gain": "nan"}, "Time bonus"),
                ({"gain": "1e999"}, "larger")]:
            with self.subTest(changed=changed):
                attempt = dict(raw, **changed)
                _settings, error = builder._entry_from_input(
                    attempt, current, True)
                self.assertIn(needle, error)
        # Position-0 disabled gain keeps the current value.
        settings, error = builder._entry_from_input(
            dict(raw, gain="99"), current, False)
        self.assertIsNone(error)
        self.assertIsNone(settings.gain)

    def test_apply_preserves_selection_removal_and_library_row(self):
        library_row = dict(_open_library()[0])
        builder = self._builder([library_row])
        builder._last_removal = [(0, dict(_open_library()[1]))]
        builder._apply_entry_settings(
            0, library_course.EntrySettings(secret="hide"))
        self.assertNotIn("_entry_settings", library_row)
        self.assertEqual(
            builder.entries[0]["_entry_settings"].secret, "hide")
        self.assertIsNotNone(builder._last_removal)
        builder.tree.selection_set.assert_called_with("0")

    def test_apply_failure_leaves_row_unchanged(self):
        # The prospective snapshot is taken before assigning,
        # so a failure cannot half-apply (PR #398 panel).
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "mine.crs"
            path.write_bytes(
                b"#COURSE:Mine;\n"
                b"#SONG:Pack/Alpha:Hard:noshowcourse , ;\n")
            builder = self._builder()
            self._open(builder, path)
            before = builder.entries[0]["_entry_settings"]
            baseline = builder._effect_baseline
            real = course_builder.effect_snapshot
            calls = []

            def flaky(*args):
                calls.append(1)
                if len(calls) > 1:
                    raise AssertionError("boom")
                return real(*args)

            with patch.object(
                    course_builder, "effect_snapshot", flaky):
                with self.assertRaises(AssertionError):
                    builder._apply_entry_settings(
                        0, library_course.EntrySettings(award=1))
            self.assertIs(
                builder.entries[0]["_entry_settings"], before)
            # Baseline and Apply records are untouched too
            # (Proposal 0039 stage 2 failure atomicity).
            self.assertIs(builder._effect_baseline, baseline)
            self.assertEqual(builder._effect_baseline_applies, [])

    def test_save_new_fold_zero_and_append_confirmation(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "new.crs"
            target = Path(directory) / "target.crs"
            target.write_bytes(
                b"#COURSE:Target;\n#GAINSECONDS:45;\n"
                b"#SONG:Pack/Alpha:Hard:;\n")
            first = dict(_open_library()[0])
            first["_entry_settings"] = library_course.EntrySettings(
                gain=0.0)
            builder = self._builder(
                [first, dict(_open_library()[1])])
            builder.title_var.set("New")
            mock_fd = Mock(
                asksaveasfilename=Mock(return_value=str(path)),
                askopenfilename=Mock(return_value=str(target)))
            mock_mb = Mock()
            mock_mb.askyesno.return_value = False
            with patch.object(course_builder, "filedialog", mock_fd), \
                    patch.object(course_builder, "messagebox", mock_mb):
                builder.save_new()
                written = path.read_bytes()
                self.assertIn(b"#GAINSECONDS:0;", written)
                self.assertEqual(builder._details.gain, 0.0)
                self.assertIsNone(
                    builder.entries[0]["_entry_settings"].gain)
                self.assertFalse(builder._is_dirty())
                builder._dialog_status_var.set.assert_called_with(
                    "The first entry's time bonus is now the "
                    "course time bonus.")
                # Second save byte-identical.
                builder.save_course()
                self.assertEqual(path.read_bytes(), written)
                # Append asks despite details equalling default,
                # because anchored text carries the folded zero.
                builder.append_to_existing()
            self.assertTrue(mock_mb.askyesno.called)
            self.assertNotIn(b"Pack/Beta", target.read_bytes())

    def test_append_writes_settings_and_shadow_asks(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "target.crs"
            target.write_bytes(
                b"#COURSE:Target;\n#SONG:Pack/Alpha:Hard:;\n")
            row = dict(_open_library()[1])
            row["_entry_settings"] = library_course.EntrySettings(
                secret="hide", gain=30.0)
            builder = self._builder([row])
            builder._details = library_course.CourseDetails(gain=45.0)
            mock_fd = Mock(
                askopenfilename=Mock(return_value=str(target)))
            mock_mb = Mock()
            mock_mb.askyesno.return_value = True
            with patch.object(course_builder, "filedialog", mock_fd), \
                    patch.object(course_builder, "messagebox", mock_mb):
                builder.append_to_existing()
            self.assertTrue(mock_mb.askyesno.called)
            data = target.read_bytes()
            self.assertIn(b"#GAINSECONDS:30;", data)
            self.assertIn(b"noshowcourse", data)
            self.assertNotIn(b"#GAINSECONDS:45;", data)

    def test_attacks_written_on_append_and_save_new(self):
        # Stage 2: generated lines write the canonical #MODS
        # directive, so append/save-new/Save need no dropped-
        # attack confirmation.
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "target.crs"
            target.write_bytes(
                b"#COURSE:Target;\n#SONG:Pack/Alpha:Hard:;\n")
            path = Path(directory) / "new.crs"
            row = dict(_open_library()[1])
            row["_entry_settings"] = library_course.EntrySettings(
                attacks=(library_course.TimedAttack(
                    start=5.0, length=3.0, mods="wave"),))
            builder = self._builder([row])
            builder.title_var.set("New")
            mock_fd = Mock(
                askopenfilename=Mock(return_value=str(target)),
                asksaveasfilename=Mock(return_value=str(path)))
            mock_mb = Mock()
            with patch.object(course_builder, "filedialog", mock_fd), \
                    patch.object(course_builder, "messagebox", mock_mb):
                builder.append_to_existing()
                builder.save_new()
                written = path.read_bytes()
                builder.save_course()
            mock_mb.askyesno.assert_not_called()
            self.assertIn(
                b"#MODS:TIME=5:LEN=3:MODS=wave;\n"
                b"#SONG:Pack/Beta:Medium:;", target.read_bytes())
            self.assertIn(b"#MODS:TIME=5", written)
            # Second Save byte-identical with attacks present.
            self.assertEqual(path.read_bytes(), written)

    def test_reload_preserves_settings_across_classification(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "mine.crs"
            path.write_bytes(
                b"#COURSE:Mine;\n#SONG:Pack/Missing:Hard:;\n")
            builder = self._builder()
            self._open(builder, path)
            self.assertEqual(
                builder.entries[0]["_course_entry"].classification,
                "unresolved")
            builder._apply_entry_settings(
                0, library_course.EntrySettings(secret="show"))
            library = _open_library() + [{
                "Pack": "Pack", "Title": "Missing",
                "Type": "dance-single", "Difficulty": "Hard",
                "Meter": "9", "Time": 90,
                "Course path": "Pack/Missing", "Chart": ""}]
            builder._library_rows = lambda: list(library)
            mock_mb = Mock()
            mock_mb.askyesno.return_value = True
            with patch.object(course_builder, "messagebox", mock_mb):
                builder.on_library_reloaded()
            self.assertEqual(
                builder.entries[0]["_course_entry"].classification,
                "resolved")
            self.assertEqual(
                builder.entries[0]["_entry_settings"].secret,
                "show")

    def test_entry_modal_and_columns_live(self):
        """Live Tk: seven columns inside 720px, modal routes."""
        if course_builder.tk is None:
            self.skipTest("Tkinter is not installed")
        try:
            root = course_builder.tk.Tk()
        except course_builder.tk.TclError:
            self.skipTest("No display available for Tk")
        loaded = load_fonts()
        theme.apply_fonts(barlow=loaded.barlow, wendy=loaded.wendy)
        self.addCleanup(theme.apply_fonts, barlow=False, wendy=False)
        self.addCleanup(root.destroy)
        tk = course_builder.tk

        def factory(parent, text, command, primary=False):
            return tk.Button(
                parent, text=text, command=command,
                bg=theme.ACCENT_BG if primary else theme.BG_BUTTON,
                fg=theme.TEXT_ON_ACCENT, relief="flat",
                padx=theme.BUTTON_PADX, pady=theme.BUTTON_PADY,
                font=theme.FONT_BODY_BOLD, cursor="hand2")

        entries = [queue_row(f"S{i}") for i in range(4)]
        builder = CourseBuilder(
            parent=root, status=tk.StringVar(),
            button_factory=factory,
            selected_rows=lambda: list(entries),
            library_rows=lambda: list(entries))
        builder.open_dialog()
        builder.window.geometry("720x440+0+0")
        root.update_idletasks()
        root.update()
        # Visibility criterion: every column's right edge inside
        # the tree width, Meter/Time included.
        tree_width = builder.tree.winfo_width()
        right = 0
        for column in builder.tree["columns"]:
            width = builder.tree.column(column, "width")
            right += width
            self.assertLessEqual(right, tree_width, column)
        self.assertGreaterEqual(
            builder.tree.column("Settings", "width"), 110)
        # Menu enablement at popup time. Assert the refresh
        # without posting: tk_popup is modal on Windows and
        # would block CI until a human dismisses the menu.
        builder.tree.selection_set("1")
        builder._refresh_course_menu_state()
        self.assertEqual(
            str(builder._course_menu.entrycget(4, "state")),
            "normal")
        # No courses provider: Manage courses… is disabled, not
        # removed (Proposal 0040).
        self.assertEqual(
            str(builder._course_menu.entrycget(2, "state")),
            "disabled")
        self.assertEqual(
            builder._course_menu.entrycget(2, "label"),
            "Manage courses…")
        builder.tree.selection_remove("1")
        builder._refresh_course_menu_state()
        self.assertEqual(
            str(builder._course_menu.entrycget(4, "state")),
            "disabled")
        # Return with one selected opens; position-0 gain is
        # disabled with its pointer, later rows editable.
        builder.tree.selection_set("0")
        self.assertEqual(builder._entry_settings_on_return(), "break")
        root.update_idletasks()
        root.update()
        self.assertEqual(
            str(builder._entry_widgets["gain"].cget("state")),
            "disabled")
        for widget in builder._entry_widgets.values():
            self.assertTrue(widget.winfo_ismapped())
        builder._entry_buttons["Cancel"].invoke()
        root.update()
        builder.tree.selection_set("1")
        builder.open_entry_settings()
        root.update_idletasks()
        root.update()
        self.assertNotEqual(
            str(builder._entry_widgets["gain"].cget("state")),
            "disabled")
        builder._entry_vars["secret"].set("hide")
        builder._entry_vars["gain"].set("30")
        # Timed-attack list: add, update selected, add+remove.
        builder._entry_vars["attack_start"].set("10")
        builder._entry_vars["attack_length"].set("5")
        builder._entry_vars["attack_mods"].set("reverse, 2x")
        builder._entry_attack_buttons["Add"].invoke()
        root.update()
        self.assertEqual(
            builder._entry_widgets["attacks"].size(), 1)
        builder._entry_vars["attack_length"].set("3")
        builder._entry_attack_buttons["Update selected"].invoke()
        builder._entry_vars["attack_start"].set("20")
        builder._entry_vars["attack_mods"].set("wave")
        builder._entry_attack_buttons["Add"].invoke()
        builder._entry_attack_buttons["Remove selected"].invoke()
        root.update()
        self.assertEqual(
            builder._entry_widgets["attacks"].size(), 1)
        # Remove refills the fields from the survivor, so
        # Update cannot overwrite it with the removed
        # attack's values (PR #399 panel).
        self.assertEqual(
            builder._entry_vars["attack_start"].get(), "10")
        self.assertEqual(
            builder._entry_vars["attack_mods"].get(),
            "reverse, 2x")
        builder._entry_attack_buttons[
            "Update selected"].invoke()
        self.assertEqual(
            builder._entry_widgets["attacks"].get(0),
            "10s for 3s: reverse, 2x")
        # Typed-but-not-added values ask on Apply instead of
        # dropping silently; Yes adds them.
        builder._entry_widgets["attacks"].selection_clear(0, "end")
        builder._entry_vars["attack_start"].set("30")
        builder._entry_vars["attack_length"].set("2")
        builder._entry_vars["attack_mods"].set("dizzy")
        mock_mb = Mock()
        mock_mb.askyesnocancel.return_value = True
        with patch.object(course_builder, "messagebox", mock_mb):
            builder._entry_buttons["Apply"].invoke()
        root.update()
        mock_mb.askyesnocancel.assert_called_once()
        self.assertEqual(
            builder.entries[1]["_entry_settings"].secret, "hide")
        self.assertEqual(
            builder.entries[1]["_entry_settings"].attacks,
            (library_course.TimedAttack(
                10.0, 3.0, "reverse, 2x"),
             library_course.TimedAttack(30.0, 2.0, "dizzy")))
        self.assertEqual(
            builder.tree.item("1", "values")[4],
            "hidden · gain 30s from here · 2 timed attacks")
        # Double-click route selects the row alone and opens;
        # heading/empty space does nothing.
        bbox = builder.tree.bbox("2")
        event = Mock(x=bbox[0] + 5, y=bbox[1] + 2)
        self.assertEqual(
            builder._entry_settings_on_click(event), "break")
        root.update()
        self.assertEqual(builder._entry_index, 2)
        builder._entry_buttons["Cancel"].invoke()
        event = Mock(x=5, y=2)
        self.assertIsNone(builder._entry_settings_on_click(event))

    def test_criteria_modal_disabled_and_details_shadow_live(self):
        if course_builder.tk is None:
            self.skipTest("Tkinter is not installed")
        try:
            root = course_builder.tk.Tk()
        except course_builder.tk.TclError:
            self.skipTest("No display available for Tk")
        loaded = load_fonts()
        theme.apply_fonts(barlow=loaded.barlow, wendy=loaded.wendy)
        self.addCleanup(theme.apply_fonts, barlow=False, wendy=False)
        self.addCleanup(root.destroy)
        tk = course_builder.tk

        def factory(parent, text, command, primary=False):
            return tk.Button(
                parent, text=text, command=command,
                bg=theme.ACCENT_BG if primary else theme.BG_BUTTON,
                fg=theme.TEXT_ON_ACCENT, relief="flat",
                padx=theme.BUTTON_PADX, pady=theme.BUTTON_PADY,
                font=theme.FONT_BODY_BOLD, cursor="hand2")

        entries = [queue_row("S0"), queue_row("S1")]
        builder = CourseBuilder(
            parent=root, status=tk.StringVar(),
            button_factory=factory,
            selected_rows=lambda: list(entries),
            library_rows=lambda: list(entries))
        builder.open_dialog()
        builder.window.geometry("720x440+0+0")
        document, nodes = library_course.parse_course_document(
            b"#COURSE:T;\n#GAINSECONDS:30;\n"
            b"#SONGSELECT:METER=10;\n"
            b"#SONG:PackA/S0:Hard:;\n")
        builder._document = document
        builder._details = document.details
        builder.entries = library_course.resolve_course_entries(
            nodes, entries)
        builder.refresh_queue()
        root.update_idletasks()
        root.update()
        builder.open_entry_settings(0)
        root.update_idletasks()
        root.update()
        self.assertIn("Close", builder._entry_buttons)
        for widget in builder._entry_widgets.values():
            self.assertEqual(str(widget.cget("state")), "disabled")
        builder._entry_buttons["Close"].invoke()
        # Position-0 criteria prefix gain shadows details; the
        # anchored gain is details', so use an override row too.
        builder.entries[0]["_entry_settings"] = (
            library_course.EntrySettings(gain=0.0))
        # Criteria shadow derives from the node, not settings:
        # prefix gain is anchored here, so shadow is None until
        # an override sits on a song row at position 0.
        builder.entries = [builder.entries[1], builder.entries[0]]
        builder.entries[0]["_entry_settings"] = (
            library_course.EntrySettings(gain=0.0))
        builder.open_course_details()
        root.update_idletasks()
        root.update()
        self.assertEqual(
            str(builder._details_gain_entry.cget("state")),
            "disabled")
        builder._details_vars["description"].set("Hi")
        builder._details_buttons["Apply"].invoke()
        root.update()
        self.assertEqual(builder._details.gain, 30.0)
        self.assertEqual(builder._details.description, "Hi")
        # Clearing the override re-enables at next open.
        builder.entries[0]["_entry_settings"] = (
            library_course.EntrySettings())
        builder.open_course_details()
        root.update_idletasks()
        root.update()
        self.assertNotEqual(
            str(builder._details_gain_entry.cget("state")),
            "disabled")
        builder._details_buttons["Cancel"].invoke()


class CourseBuilderEntrySettingsPinTests(unittest.TestCase):
    """Proposal 0038 pins: warning restore, save routes, reload."""

    def _builder(self, entries=()):
        builder = make_builder(entries, _open_library())
        builder.title_var = _TitleVar()
        builder.tree = Mock()
        builder.tree.get_children.return_value = ()
        builder.tree.selection.return_value = ()
        builder.count_var = Mock()
        return builder

    def _open(self, builder, path):
        mock_fd = Mock(askopenfilename=Mock(return_value=str(path)))
        mock_mb = Mock()
        mock_mb.askyesno.return_value = True
        with patch.object(course_builder, "filedialog", mock_fd), \
                patch.object(course_builder, "messagebox", mock_mb):
            builder.open_course()
        return mock_mb

    def test_restore_original_gain_clears_warning(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "mine.crs"
            path.write_bytes(
                b"#COURSE:Mine;\n#SONG:Pack/Alpha:Hard:;\n"
                b"#GAINSECONDS:30;\n#SONG:Pack/Beta:Medium:;\n"
                b"#SONG:Pack/Alpha:Hard:;\n")
            builder = self._builder()
            self._open(builder, path)
            # Move the third entry above the second: it loses
            # the 30 bonus and the warning earns itself.
            builder.entries = [builder.entries[0],
                               builder.entries[2],
                               builder.entries[1]]
            warning = library_course.effect_warning(
                builder._document, builder.entries,
                builder._effect_baseline, builder._details)
            self.assertIsNotNone(warning)
            # Typing the original 30 back clears it (replace
            # rule, not delta arithmetic).
            current = builder.entries[1]["_entry_settings"]
            builder._apply_entry_settings(
                1, library_course.EntrySettings(
                    gain=30.0, attacks=current.attacks))
            self.assertIsNone(library_course.effect_warning(
                builder._document, builder.entries,
                builder._effect_baseline, builder._details))

    def test_save_as_opened_leaves_override_reopen_folds(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "mine.crs"
            destination = Path(directory) / "copy.crs"
            path.write_bytes(
                b"#COURSE:Mine;\n#SONG:Pack/Alpha:Hard:;\n"
                b"#GAINSECONDS:30;\n#SONG:Pack/Beta:Medium:;\n")
            builder = self._builder()
            self._open(builder, path)
            builder.entries = [builder.entries[1],
                               builder.entries[0]]
            mock_fd = Mock(asksaveasfilename=Mock(
                return_value=str(destination)))
            mock_mb = Mock()
            mock_mb.askyesno.return_value = True
            with patch.object(course_builder, "filedialog", mock_fd), \
                    patch.object(course_builder, "messagebox", mock_mb):
                builder.save_as()
            # No fold on this route: the override stays on the
            # row, and reopening folds it into details.
            self.assertEqual(
                builder.entries[0]["_entry_settings"].gain, 30.0)
            document, nodes = library_course.parse_course_document(
                destination.read_bytes())
            self.assertEqual(document.details.gain, 30.0)
            rows = library_course.resolve_course_entries(
                nodes, _open_library())
            self.assertIsNone(rows[0]["_entry_settings"].gain)

    def test_fresh_reload_keep_preserves_settings(self):
        row = dict(_open_library()[0])
        row["_entry_settings"] = library_course.EntrySettings(
            secret="hide")
        builder = self._builder([row])
        mock_mb = Mock()
        mock_mb.askyesno.return_value = False  # keep the queue
        with patch.object(course_builder, "messagebox", mock_mb):
            builder.on_library_reloaded()
        self.assertEqual(
            builder.entries[0]["_entry_settings"].secret, "hide")

class CourseBuilderEntryDeliberateEditTests(unittest.TestCase):
    def test_deliberate_gain_edit_warns_about_nothing(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "mine.crs"
            path.write_bytes(
                b"#COURSE:Mine;\n#SONG:Pack/Alpha:Hard:;\n"
                b"#GAINSECONDS:30;\n#SONG:Pack/Beta:Medium:;\n")
            builder = make_builder([], _open_library())
            builder.title_var = _TitleVar()
            builder.tree = Mock()
            builder.tree.get_children.return_value = ()
            builder.tree.selection.return_value = ()
            builder.count_var = Mock()
            mock_fd = Mock(askopenfilename=Mock(return_value=str(path)))
            mock_mb = Mock()
            mock_mb.askyesno.return_value = True
            with patch.object(course_builder, "filedialog", mock_fd), \
                    patch.object(course_builder, "messagebox", mock_mb):
                builder.open_course()
            builder._apply_entry_settings(
                1, library_course.EntrySettings(gain=45.0))
            self.assertIsNone(library_course.effect_warning(
                builder._document, builder.entries,
                builder._effect_baseline, builder._details))


class CourseBuilderManagementTests(unittest.TestCase):
    """Proposal 0040 stage 1: Manage courses wiring and the
    picker starting folders."""

    def _builder_with_courses(self, directory, entries=()):
        courses = Path(directory) / "Courses"
        courses.mkdir(exist_ok=True)
        builder = make_builder(entries, _open_library())
        builder.title_var = _TitleVar("Mine")
        builder._courses_dir_provider = (
            lambda: (str(courses), "cache"))
        return builder, courses

    def test_open_and_append_start_in_the_courses_folder(self):
        with tempfile.TemporaryDirectory() as directory:
            builder, courses = self._builder_with_courses(
                directory, [queue_row("Alpha")])
            mock_fd = Mock(askopenfilename=Mock(return_value=""))
            with patch.object(course_builder, "filedialog", mock_fd):
                builder.open_course()
                builder.append_to_existing()
            for call in mock_fd.askopenfilename.call_args_list:
                self.assertEqual(
                    call.kwargs["initialdir"], str(courses))

    def test_save_new_starts_in_the_courses_folder(self):
        with tempfile.TemporaryDirectory() as directory:
            builder, courses = self._builder_with_courses(
                directory, [queue_row("Alpha")])
            target = courses / "mine.crs"
            mock_fd = Mock(
                asksaveasfilename=Mock(return_value=str(target)))
            mock_mb = Mock()
            with patch.object(
                    course_builder, "filedialog", mock_fd), \
                    patch.object(
                        course_builder, "messagebox", mock_mb):
                builder.save_new()
            self.assertEqual(
                mock_fd.asksaveasfilename.call_args.kwargs[
                    "initialdir"],
                str(courses))

    def test_save_as_open_folder_wins_over_courses_folder(self):
        with tempfile.TemporaryDirectory() as directory:
            builder, courses = self._builder_with_courses(directory)
            open_dir = Path(directory) / "elsewhere"
            open_dir.mkdir()
            path = open_dir / "mine.crs"
            path.write_bytes(
                b"#COURSE:Mine;\n#SONG:Pack/Alpha:Hard:;\n")
            mock_fd = Mock(
                askopenfilename=Mock(return_value=str(path)),
                asksaveasfilename=Mock(
                    return_value=str(open_dir / "copy.crs")))
            mock_mb = Mock()
            mock_mb.askyesno.return_value = True
            with patch.object(
                    course_builder, "filedialog", mock_fd), \
                    patch.object(
                        course_builder, "messagebox", mock_mb):
                builder.open_course()
                builder.save_as()
            self.assertEqual(
                mock_fd.asksaveasfilename.call_args.kwargs[
                    "initialdir"],
                str(open_dir))

    def test_pickers_unchanged_without_a_provider(self):
        builder = make_builder([queue_row("Alpha")])
        builder.title_var = _TitleVar("Mine")
        mock_fd = Mock(askopenfilename=Mock(return_value=""),
                       asksaveasfilename=Mock(return_value=""))
        with patch.object(course_builder, "filedialog", mock_fd):
            builder.open_course()
            builder.append_to_existing()
            builder.save_new()
        for call in (mock_fd.askopenfilename.call_args_list
                     + mock_fd.asksaveasfilename.call_args_list):
            self.assertNotIn("initialdir", call.kwargs)

    def test_pickers_unchanged_when_folder_does_not_exist(self):
        with tempfile.TemporaryDirectory() as directory:
            builder = make_builder([queue_row("Alpha")])
            builder.title_var = _TitleVar("Mine")
            builder._courses_dir_provider = (
                lambda: (str(Path(directory) / "gone"), "setting"))
            mock_fd = Mock(askopenfilename=Mock(return_value=""))
            with patch.object(course_builder, "filedialog", mock_fd):
                builder.open_course()
            self.assertNotIn(
                "initialdir",
                mock_fd.askopenfilename.call_args.kwargs)

    def test_manage_menu_state_follows_the_provider(self):
        builder = make_builder()
        builder._course_menu = Mock()
        builder._refresh_course_menu_state()
        builder._course_menu.entryconfigure.assert_any_call(
            2, state="disabled")
        builder._courses_dir_provider = lambda: (None, None)
        builder._refresh_course_menu_state()
        builder._course_menu.entryconfigure.assert_any_call(
            2, state="normal")

    def test_manage_dialog_built_lazily_with_builder_callbacks(self):
        builder = make_builder()
        builder._button = Mock()
        provider = lambda: (None, None)
        builder._courses_dir_provider = provider
        builder._open_data_paths = Mock()
        with patch.object(
                course_builder, "CourseManagementDialog") as cls:
            builder.open_course_management()
            builder.open_course_management()
        cls.assert_called_once()
        kwargs = cls.call_args.kwargs
        self.assertIs(kwargs["courses_dir_provider"], provider)
        self.assertEqual(
            kwargs["open_course"], builder._open_course_path)
        builder._current_path = "/courses/mine.crs"
        self.assertEqual(
            kwargs["current_path"](), "/courses/mine.crs")
        self.assertEqual(
            kwargs["on_renamed"], builder._course_renamed)
        self.assertIs(
            kwargs["open_data_paths"], builder._open_data_paths)
        self.assertEqual(cls.return_value.open.call_count, 2)

    def test_manage_without_a_provider_does_nothing(self):
        builder = make_builder()
        with patch.object(
                course_builder, "CourseManagementDialog") as cls:
            builder.open_course_management()
        cls.assert_not_called()

    def test_manage_courses_opens_a_course_live(self):
        """Live Tk: Course ▾ → Manage courses… → Open loads the
        course into the builder. The menu entry is invoked, never
        posted: tk_popup is modal on Windows."""
        if course_builder.tk is None:
            self.skipTest("Tkinter is not installed")
        try:
            root = course_builder.tk.Tk()
        except course_builder.tk.TclError:
            self.skipTest("No display available for Tk")
        self.addCleanup(root.destroy)
        tk = course_builder.tk

        def factory(parent, text, command, primary=False):
            return tk.Button(
                parent, text=text, command=command,
                bg=theme.ACCENT_BG if primary else theme.BG_BUTTON,
                fg=theme.TEXT_ON_ACCENT, relief="flat",
                padx=theme.BUTTON_PADX, pady=theme.BUTTON_PADY,
                font=theme.FONT_BODY_BOLD, cursor="hand2")

        with tempfile.TemporaryDirectory() as directory:
            courses = Path(directory) / "Courses"
            courses.mkdir()
            path = courses / "mine.crs"
            path.write_bytes(
                b"#COURSE:Mine;\n#SONG:Pack/Alpha:Hard:;\n")
            builder = CourseBuilder(
                parent=root, status=tk.StringVar(),
                button_factory=factory,
                selected_rows=lambda: [],
                library_rows=lambda: list(_open_library()),
                courses_dir_provider=(
                    lambda: (str(courses), "cache")),
                open_data_paths=lambda: None)
            builder.open_dialog()
            root.update()
            builder._refresh_course_menu_state()
            self.assertEqual(
                str(builder._course_menu.entrycget(2, "state")),
                "normal")
            builder._course_menu.invoke(2)
            root.update()
            dialog = builder._management_dialog
            self.assertIsNotNone(dialog._window)
            self.assertEqual(
                len(dialog._tree.get_children()), 1)
            dialog._tree.selection_set("0")
            root.update()
            dialog._buttons["Open"].invoke()
            root.update()
            self.assertIsNone(dialog._window)
            self.assertEqual(builder._current_path, str(path))
            self.assertEqual(len(builder.entries), 1)
            self.assertEqual(builder.title_var.get(), "Mine")
    def test_renaming_open_course_moves_path_not_baselines(self):
        """Proposal 0040 stage 2: the open course follows a
        rename; baselines and dirty state are untouched, and
        the next Save writes to the new name."""
        with tempfile.TemporaryDirectory() as directory:
            builder, courses = self._builder_with_courses(directory)
            path = courses / "mine.crs"
            path.write_bytes(
                b"#COURSE:Mine;\n#SONG:Pack/Alpha:Hard:;\n")
            mock_mb = Mock()
            mock_mb.askyesno.return_value = True
            with patch.object(course_builder, "messagebox", mock_mb):
                builder._open_course_path(str(path))
            baseline = builder._baseline_bytes
            baseline_hash = builder._baseline_hash
            identities = builder._baseline_identities
            self.assertFalse(builder._is_dirty())
            new_path = courses / "yours.crs"
            path.rename(new_path)
            builder._course_renamed(str(path), str(new_path))
            self.assertEqual(builder._current_path, str(new_path))
            self.assertIs(builder._baseline_bytes, baseline)
            self.assertEqual(builder._baseline_hash, baseline_hash)
            self.assertEqual(
                builder._baseline_identities, identities)
            self.assertFalse(builder._is_dirty())
            # With no course open the callback does nothing.
            builder._detach_document()
            builder._course_renamed(str(new_path), str(path))
            self.assertIsNone(builder._current_path)


class CourseBuilderSpecialEntryTests(unittest.TestCase):
    """Proposal 0041: Add special menu, dialog, reload, validate."""

    def _special(self, kind="random", difficulty="Medium", **fields):
        return library_course.special_entry_row(
            library_course.SpecialEntry(kind, **fields), difficulty)

    def _builder(self, entries=(), library=()):
        builder = make_builder(entries, library)
        builder.window = Mock()
        builder.window.winfo_exists.return_value = True
        builder.tree = Mock()
        builder.tree.get_children.return_value = ()
        builder.tree.selection.return_value = ()
        builder.count_var = Mock()
        builder.title_var = _TitleVar()
        return builder

    def test_validate_special_no_ambiguous_but_backstop_blocks(self):
        library = _open_library() + [
            {**_open_library()[0], "Type": "dance-double"}]
        builder = self._builder(
            [self._special(), self._special(
                "pack-random", pack="Pack")], library)
        mock_mb = Mock()
        with patch.object(course_builder, "messagebox", mock_mb):
            self.assertTrue(builder.validate("Title"))
        mock_mb.askyesno.assert_not_called()
        bad = {
            "Pack": "", "Title": "x", "Type": "",
            "Difficulty": "Medium", "Meter": "", "Time": "",
            "Course path": "BEST0",
            "_special_entry": library_course.SpecialEntry(
                "most-played", rank=0)}
        builder = self._builder([bad], library)
        mock_mb = Mock()
        with patch.object(course_builder, "messagebox", mock_mb):
            self.assertFalse(builder.validate("Title"))
        mock_mb.showerror.assert_called_once()

    def test_reload_fresh_only_special_silent_and_heals_undo(self):
        builder = self._builder(
            [self._special("pack-random", pack="Gone")],
            _open_library())
        builder._last_removal = [(0, queue_row("A"))]
        builder.tree.selection.return_value = ("0",)
        builder._preview_labels = [Mock(), Mock(), Mock()]
        mock_mb = Mock()
        with patch.object(course_builder, "messagebox", mock_mb):
            builder.on_library_reloaded()
        mock_mb.askyesno.assert_not_called()
        # Proposal 0042: the no-prompt path heals the undo
        # snapshot instead of forgetting it; A is not in the
        # reloaded library, so it returns as it was.
        self.assertEqual(
            [row["Title"] for _i, row in builder._last_removal],
            ["A"])
        self.assertEqual(len(builder.entries), 1)
        self.assertEqual(
            builder.entries[0]["_special_entry"],
            library_course.SpecialEntry("pack-random", pack="Gone"))
        self.assertEqual(
            builder.entries[0]["Course path"], "Gone/*")
        # The special row keeps its selection across the reload.
        builder.tree.selection_set.assert_called_with("0")
        # The refresh ran and the pack-vanished note shows.
        builder.count_var.set.assert_called()
        shown = [call.kwargs.get("text", "")
                 for label in builder._preview_labels
                 for call in label.configure.call_args_list]
        self.assertTrue(any("pack not in the library" in text
                            for text in shown), shown)

    def test_reload_fresh_mixed_counts_and_keeps_special(self):
        special = self._special()
        builder = self._builder([queue_row("A"), special])
        builder.tree.selection.return_value = ("1",)
        mock_mb = Mock()
        mock_mb.askyesno.return_value = True
        with patch.object(course_builder, "messagebox", mock_mb):
            builder.on_library_reloaded()
        description = mock_mb.askyesno.call_args[0][1]
        self.assertIn("1 queued chart(s)", description)
        self.assertIn("Special entries are kept", description)
        self.assertEqual(builder.entries, [special])
        # Identity, not just count: the kept row is this pick.
        self.assertEqual(
            builder.entries[0]["_special_entry"],
            special["_special_entry"])
        self.assertEqual(
            builder.entries[0]["Course path"],
            special["Course path"])
        # Selected at index 1 before the clear, index 0 after.
        builder.tree.selection_set.assert_called_with("0")

    def test_reload_open_document_excludes_special(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "mine.crs"
            path.write_bytes(
                b"#COURSE:Mine;\n#SONG:Pack/Alpha:Hard:;\n")
            builder = self._builder((), _open_library())
            mock_fd = Mock(
                askopenfilename=Mock(return_value=str(path)))
            mock_mb = Mock()
            mock_mb.askyesno.return_value = True
            with patch.object(course_builder, "filedialog", mock_fd), \
                    patch.object(course_builder, "messagebox", mock_mb):
                builder.open_course()
                special = self._special(
                    "pack-random", pack="Gone")
                builder.entries.extend(
                    builder._prepare_added_rows(
                        [queue_row("Beta"), special]))
                builder.tree.selection.return_value = ("2",)
                mock_mb.askyesno.reset_mock()
                mock_mb.askyesno.return_value = True
                builder.on_library_reloaded()
            description = mock_mb.askyesno.call_args[0][1]
            self.assertIn("1 queued chart(s)", description)
            self.assertIn("special entries", description)
            titles = [row["Title"] for row in builder.entries]
            self.assertIn("Random pick — Gone/*", titles)
            self.assertNotIn("Beta", titles)
            kept = [row for row in builder.entries
                    if row.get("_special_entry") is not None]
            self.assertEqual(len(kept), 1)
            self.assertEqual(
                kept[0]["_special_entry"],
                library_course.SpecialEntry(
                    "pack-random", pack="Gone"))
            self.assertEqual(kept[0]["Course path"], "Gone/*")
            # The special row was selected at index 2 and the
            # removal shifts it to index 1, still selected.
            builder.tree.selection_set.assert_called_with("1")

    def test_duplicate_undo_move_special_row(self):
        builder = make_queue_builder(["A"])
        builder.window = Mock()
        builder.entries.append(self._special())
        builder.tree.selection.return_value = ("1",)
        builder.duplicate_entries()
        self.assertEqual(len(builder.entries), 3)
        self.assertEqual(
            builder.entries[2]["_special_entry"],
            builder.entries[1]["_special_entry"])
        builder.tree.selection.return_value = ("2",)
        builder.remove_entries()
        self.assertEqual(len(builder.entries), 2)
        builder.undo_remove()
        self.assertEqual(len(builder.entries), 3)
        builder.tree.selection.return_value = ("2",)
        builder.move_entry(-1)
        self.assertEqual(builder.entries[1]["Title"],
                         "Random pick — *")

    def test_append_mixed_and_save_new_twice_byte_identical(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "new.crs"
            target = Path(directory) / "target.crs"
            target.write_bytes(
                b"#COURSE:Target;\n#SONG:Pack/Alpha:Hard:;\n")
            builder = self._builder(
                [dict(_open_library()[0]),
                 self._special("most-played", rank=1)],
                _open_library())
            builder.title_var.set("New")
            mock_fd = Mock(
                asksaveasfilename=Mock(return_value=str(path)),
                askopenfilename=Mock(return_value=str(target)))
            mock_mb = Mock()
            mock_mb.askyesno.return_value = True
            with patch.object(course_builder, "filedialog", mock_fd), \
                    patch.object(course_builder, "messagebox", mock_mb):
                builder.append_to_existing()
                self.assertIn(b"#SONG:BEST1:Medium:;",
                              target.read_bytes())
                builder.save_new()
                written = path.read_bytes()
                self.assertIn(b"#SONG:BEST1:Medium:;", written)
                # Rows stay node-less and marked after save-new.
                self.assertIsNotNone(
                    builder.entries[1]["_special_entry"])
                self.assertIsNone(
                    builder.entries[1].get("_course_entry"))
                builder.save_course()
                self.assertEqual(path.read_bytes(), written)

    def test_effect_snapshot_special_row_always_loaded(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "mine.crs"
            path.write_bytes(
                b"#COURSE:Mine;\n#SONG:Pack/Alpha:Hard:;\n")
            builder = self._builder((), _open_library())
            mock_fd = Mock(
                askopenfilename=Mock(return_value=str(path)))
            mock_mb = Mock()
            mock_mb.askyesno.return_value = True
            with patch.object(course_builder, "filedialog", mock_fd), \
                    patch.object(course_builder, "messagebox", mock_mb):
                builder.open_course()
            special = self._special("pack-random", pack="Gone")
            special["_entry_settings"] = library_course.EntrySettings(
                gain=30.0,
                attacks=(library_course.TimedAttack(
                    5.0, 3.0, "wave"),))
            builder.entries.insert(
                0, builder._prepare_added_rows([special])[0])
            per_entry, course_type = library_course.effect_snapshot(
                builder._document, builder.entries, builder._details)
            identity = builder._row_identity(builder.entries[0])
            self.assertIn(identity, per_entry)
            # Always-loaded modelling: its gain sets Survival,
            # as an opened random pick's would.
            self.assertEqual(course_type, "Survival")

    def _live_builder(self, library):
        if course_builder.tk is None:
            self.skipTest("Tkinter is not installed")
        try:
            root = course_builder.tk.Tk()
        except course_builder.tk.TclError:
            self.skipTest("No display available for Tk")
        loaded = load_fonts()
        theme.apply_fonts(barlow=loaded.barlow, wendy=loaded.wendy)
        self.addCleanup(theme.apply_fonts, barlow=False, wendy=False)
        self.addCleanup(root.destroy)
        tk = course_builder.tk

        def factory(parent, text, command, primary=False):
            return tk.Button(
                parent, text=text, command=command,
                bg=theme.ACCENT_BG if primary else theme.BG_BUTTON,
                fg=theme.TEXT_ON_ACCENT, relief="flat",
                padx=theme.BUTTON_PADX, pady=theme.BUTTON_PADY,
                font=theme.FONT_BODY_BOLD, cursor="hand2")

        builder = CourseBuilder(
            parent=root, status=tk.StringVar(),
            button_factory=factory,
            selected_rows=lambda: [],
            library_rows=lambda: list(library))
        builder.open_dialog()
        root.update_idletasks()
        root.update()
        return root, builder

    def test_add_special_dialog_live_defaults_and_confirm(self):
        library = [
            {**queue_row("A"), "Pack": "Pack"},
            {**queue_row("B"), "Pack": "pack"},
            {**queue_row("C"), "Pack": "Pack"},
            {**queue_row("D"), "Pack": ""},
            {**queue_row("E"), "Pack": "BEST of 2020"},
        ]
        root, builder = self._live_builder(library)
        # Menu items open the dialog pre-set; never post the
        # menu itself (modal on Windows).
        labels = [
            "" if builder._special_menu.type(index) == "separator"
            else builder._special_menu.entrycget(index, "label")
            for index in range(7)]
        self.assertEqual(labels, [
            "Random song…", "Random from pack…", "",
            "Most played…", "Least played…",
            "Best grades…", "Worst grades…"])
        builder._special_menu.invoke(3)
        root.update()
        self.assertEqual(builder._special_kind, "most-played")
        self.assertEqual(builder._special_vars["rank"].get(), "1")
        self.assertEqual(
            builder._special_vars["difficulty_mode"].get(), "name")
        self.assertEqual(
            builder._special_vars["difficulty_name"].get(), "Medium")
        self.assertNotIn("meter_radio", builder._special_widgets)
        self.assertNotIn(
            "Edit",
            builder._special_widgets["difficulty_name"]["values"])
        self.assertIn(
            "machine profile",
            builder._special_widgets["description"].cget("text"))
        builder._last_removal = [(0, queue_row("A"))]
        builder._special_buttons["Add"].invoke()
        root.update()
        self.assertEqual(len(builder.entries), 1)
        self.assertEqual(builder.entries[0]["Course path"], "BEST1")
        self.assertIsNone(builder._last_removal)
        self.assertEqual(builder.tree.selection(), ("0",))
        self.assertEqual(builder._dialog_status_var.get(),
                         "Added most-played #1 (Medium).")
        # Pack dialog: contents, blank excluded, Add disabled
        # until chosen, unsafe pack refused inline.
        builder.open_add_special("pack-random")
        root.update()
        self.assertEqual(
            list(builder._special_widgets["pack"]["values"]),
            ["Pack", "pack", "BEST of 2020"])
        self.assertEqual(
            str(builder._special_buttons["Add"].cget("state")),
            "disabled")
        builder._special_vars["pack"].set("BEST of 2020")
        root.update()
        builder._special_buttons["Add"].invoke()
        root.update()
        self.assertEqual(len(builder.entries), 1)
        self.assertIn(
            "ranked-pick word",
            builder._special_widgets["error"].cget("text"))
        builder._special_vars["pack"].set("Pack")
        builder._special_vars["difficulty_mode"].set("meter")
        root.update()
        self.assertEqual(builder._special_vars["meter_low"].get(), "9")
        self.assertEqual(builder._special_vars["meter_high"].get(), "9")
        builder._special_buttons["Add"].invoke()
        root.update()
        self.assertEqual(builder.entries[1]["Course path"], "Pack/*")
        self.assertEqual(builder.entries[1]["Difficulty"], "9")
        # Cancel adds nothing.
        builder.open_add_special("random")
        root.update()
        builder._special_buttons["Cancel"].invoke()
        root.update()
        self.assertEqual(len(builder.entries), 2)
        # The dialog fits its content.
        builder.open_add_special("best-grades")
        root.update_idletasks()
        root.update()
        dialog = builder._special_dialog
        self.assertGreaterEqual(
            dialog.winfo_width(), dialog.winfo_reqwidth())
        self.assertGreaterEqual(
            dialog.winfo_height(), dialog.winfo_reqheight())
        builder._special_buttons["Cancel"].invoke()

    def test_add_special_rank_hint_and_no_packs_live(self):
        library = [queue_row("A"), {**queue_row("A"),
                                     "Difficulty": "Easy"},
                   queue_row("B")]
        root, builder = self._live_builder(library)
        builder.open_add_special("most-played")
        root.update()
        builder._special_vars["rank"].set("4")
        root.update()
        hint = builder._special_widgets["hint"].cget("text")
        self.assertIn("leaves this pick out", hint)
        self.assertIn("course cache", hint)
        builder._special_buttons["Cancel"].invoke()
        root.update()
        # No library: rank hint quiet, pack dialog cannot confirm.
        builder._library_rows = lambda: []
        builder.open_add_special("most-played")
        root.update()
        builder._special_vars["rank"].set("2")
        root.update()
        self.assertEqual(
            builder._special_widgets["hint"].cget("text"), "")
        builder._special_buttons["Cancel"].invoke()
        root.update()
        builder.open_add_special("pack-random")
        root.update()
        self.assertIn("no_packs", builder._special_widgets)
        self.assertEqual(
            str(builder._special_buttons["Add"].cget("state")),
            "disabled")
        builder._special_buttons["Cancel"].invoke()

    def test_add_special_dialog_refreshes_on_reload_live(self):
        library = [{**queue_row("A"), "Pack": "Pack A"}]
        root, builder = self._live_builder(library)
        builder.open_add_special("pack-random")
        root.update()
        builder._special_vars["pack"].set("Pack A")
        root.update()
        self.assertEqual(
            str(builder._special_buttons["Add"].cget("state")),
            "normal")
        # A reload replacing Pack A with Pack B reaches the
        # open picker: the vanished choice clears and Add
        # disables until Pack B is chosen.
        builder._library_rows = lambda: [
            {**queue_row("B"), "Pack": "Pack B"}]
        builder.on_library_reloaded()
        root.update()
        self.assertEqual(
            list(builder._special_widgets["pack"]["values"]),
            ["Pack B"])
        self.assertEqual(builder._special_vars["pack"].get(), "")
        self.assertEqual(
            str(builder._special_buttons["Add"].cget("state")),
            "disabled")
        self.assertEqual(
            builder._special_widgets["no_packs"].grid_info(), {})
        # Reloading to no packs shows the note; packs returning
        # hides it again.
        builder._library_rows = lambda: []
        builder.on_library_reloaded()
        root.update()
        self.assertEqual(
            list(builder._special_widgets["pack"]["values"]), [])
        self.assertNotEqual(
            builder._special_widgets["no_packs"].grid_info(), {})
        builder._library_rows = lambda: [
            {**queue_row("C"), "Pack": "Pack C"}]
        builder.on_library_reloaded()
        root.update()
        self.assertEqual(
            list(builder._special_widgets["pack"]["values"]),
            ["Pack C"])
        self.assertEqual(
            builder._special_widgets["no_packs"].grid_info(), {})
        builder._special_buttons["Cancel"].invoke()
        root.update()
        # The rank hint likewise follows the reloaded library.
        builder._library_rows = lambda: [
            queue_row("A"), queue_row("B")]
        builder.open_add_special("most-played")
        builder._special_vars["rank"].set("4")
        root.update()
        self.assertIn(
            "leaves this pick out",
            builder._special_widgets["hint"].cget("text"))
        builder._library_rows = lambda: [
            queue_row(f"S{index}") for index in range(10)]
        builder.on_library_reloaded()
        root.update()
        self.assertEqual(
            builder._special_widgets["hint"].cget("text"), "")
        builder._special_buttons["Cancel"].invoke()
        root.update()
        # A reversed-meter refusal clears when the mode
        # switches to a named difficulty.
        builder.open_add_special("random")
        builder._special_vars["difficulty_mode"].set("meter")
        builder._special_vars["meter_low"].set("6")
        builder._special_vars["meter_high"].set("3")
        root.update()
        builder._special_buttons["Add"].invoke()
        root.update()
        self.assertIn(
            "swap the two meters",
            builder._special_widgets["error"].cget("text"))
        builder._special_vars["difficulty_mode"].set("name")
        root.update()
        self.assertEqual(
            builder._special_widgets["error"].cget("text"), "")
        builder._special_buttons["Cancel"].invoke()

    def test_entry_settings_on_created_row_live(self):
        root, builder = self._live_builder(_open_library())
        builder.entries = [self._special(),
                           self._special("most-played", rank=1)]
        builder.refresh_queue()
        root.update()
        builder.open_entry_settings(0)
        root.update()
        labels = [
            builder._entry_widgets[f"secret_{value}"].cget("text")
            for value in ("default", "show", "hide")]
        self.assertIn("hidden for a random pick", labels[0])
        # Position 0 cannot create a gain override (0038).
        self.assertEqual(
            str(builder._entry_widgets["gain"].cget("state")),
            "disabled")
        builder._entry_vars["secret"].set("show")
        builder._entry_buttons["Apply"].invoke()
        root.update()
        self.assertEqual(
            library_course.course_song_lines(builder.entries)[0],
            "#SONG:*:Medium:showcourse;")
        builder.open_entry_settings(1)
        root.update()
        label = builder._entry_widgets["secret_default"].cget("text")
        self.assertEqual(label, "Default (shown)")
        builder._entry_buttons["Cancel"].invoke()


class _QueueReporter:
    """The shell's report seam, as a test double.

    Holds the settings value; a failing report leaves it
    untouched and returns the error, as the shell's
    transactional report does.
    """

    def __init__(self, value=None, error="disk full"):
        self.value = value
        self.error = error
        self.failing = False
        self.calls = []

    def __call__(self, record):
        self.calls.append(record)
        if self.failing:
            return self.error
        self.value = record
        return ""

    def paths(self, record=None):
        record = self.value if record is None else record
        if not record:
            return []
        return [entry.get("course_path")
                for entry in record["entries"]]


class CourseBuilderQueuePersistenceTests(unittest.TestCase):
    """Proposal 0042: the fresh queue survives close/restart."""

    def _record(self, title="", entries=(), details=None):
        return library_course.course_queue_record(
            title, details or library_course.CourseDetails(),
            list(entries))

    def _make(self, saved=None, selected=(), library=(),
              loaded=True, reporter=None):
        state = {"selected": list(selected),
                 "library": list(library), "loaded": loaded}
        reporter = reporter or _QueueReporter(saved)
        builder = CourseBuilder(
            parent=main_window_fake(), status=Mock(),
            button_factory=Mock(return_value=Mock()),
            selected_rows=lambda: list(state["selected"]),
            library_rows=lambda: list(state["library"]),
            saved_queue=saved, report_queue=reporter,
            library_loaded=(lambda: state["loaded"])
            if loaded is not None else None)
        builder._test_state = state
        builder._test_reporter = reporter
        return builder

    def _open(self, builder):
        if builder.window is not None:
            builder.window.winfo_exists.return_value = False
        window = Mock()
        window.winfo_exists.return_value = True
        bindings = {}
        protocols = {}
        window.bind.side_effect = (
            lambda seq, fn: bindings.__setitem__(seq, fn))
        window.protocol.side_effect = (
            lambda name, fn: protocols.__setitem__(name, fn))
        mock_tk = Mock()
        mock_tk.Toplevel.return_value = window
        mock_tk.StringVar.side_effect = (
            lambda value="": _TitleVar(value))
        mock_ttk = Mock()
        tree = mock_ttk.Treeview.return_value
        tree.get_children.return_value = ()
        tree.selection.return_value = ()
        with patch.object(course_builder, "tk", mock_tk), \
                patch.object(course_builder, "ttk", mock_ttk):
            builder.open_dialog()
        builder._test_bindings = bindings
        builder._test_protocols = protocols
        return window

    def _close(self, builder, answers=True):
        mock_mb = Mock()
        if isinstance(answers, list):
            mock_mb.askyesno.side_effect = answers
        else:
            mock_mb.askyesno.return_value = answers
        with patch.object(course_builder, "messagebox", mock_mb):
            builder._test_bindings["<Escape>"]()
        if builder.window.destroy.called:
            builder.window.winfo_exists.return_value = False
        return mock_mb

    def _status(self, builder):
        var = builder._dialog_status_var
        if isinstance(var, _TitleVar):
            return var.get()
        return var.set.call_args[0][0]

    @staticmethod
    def _titles(builder):
        return [row["Title"] for row in builder.entries]

    def _state_builder(self, entries, saved, reporter,
                       library=()):
        builder = make_builder(entries, library)
        builder.window = Mock()
        builder.window.winfo_exists.return_value = True
        builder.tree = Mock()
        builder.tree.get_children.return_value = ()
        builder.tree.selection.return_value = ()
        builder.count_var = Mock()
        builder.title_var = _TitleVar()
        builder.title_var.trace_add(
            "write", builder._title_var_written)
        builder._report_queue = reporter
        builder._queue_last_persisted = saved
        builder._queue_seam_baseline = saved
        return builder

    # --- Restore, pre-population, and the Q1 hold -----------

    def test_restore_renders_without_rewriting_the_record(self):
        alpha, beta = _open_library()
        settings = library_course.EntrySettings(award=0)
        alpha = {**alpha, "_entry_settings": settings}
        special = library_course.special_entry_row(
            library_course.SpecialEntry("random"), "Medium")
        details = library_course.CourseDetails(
            description="Friday", meter=0)
        saved = self._record("Mine", [alpha, special], details)
        builder = self._make(saved, selected=[beta],
                             library=_open_library())
        self._open(builder)
        self.assertEqual(builder.title_var.get(), "Mine")
        self.assertEqual(builder._details, details)
        self.assertEqual(len(builder.entries), 2)
        self.assertEqual(
            library_course.row_entry_settings(
                builder.entries[0]).award, 0)
        self.assertIsNotNone(
            library_course.row_special_entry(builder.entries[1]))
        self.assertEqual(builder._test_reporter.calls, [])
        self.assertIn(
            "Restored saved queue (2 entries); "
            "selection not added.", self._status(builder))
        self.assertEqual(builder.tree.insert.call_count, 2)
        # A no-op refresh still writes nothing.
        builder.refresh_queue()
        self.assertEqual(builder._test_reporter.calls, [])

    def test_restore_placeholder_count_in_the_note(self):
        alpha, beta = _open_library()
        missing = {**queue_row("Missing"),
                   "Course path": "Pack/Missing"}
        saved = self._record("", [alpha, missing])
        builder = self._make(saved, selected=[beta],
                             library=[alpha])
        self._open(builder)
        self.assertTrue(
            builder.entries[1].get("_restored_placeholder"))
        status = self._status(builder)
        self.assertIn("selection not added", status)
        self.assertIn(
            "1 entry could not be matched to the library.",
            status)
        self.assertEqual(builder._test_reporter.calls, [])

    def test_unmatched_count_waits_for_the_library(self):
        alpha, beta = _open_library()
        saved = self._record("", [alpha, beta])
        builder = self._make(saved, library=[], loaded=False)
        self._open(builder)
        self.assertNotIn("could not be matched",
                         self._status(builder))
        # A loaded-empty reload surfaces the count restore
        # could not know; a partial heal updates it; the
        # full heal replaces it with the matched note.
        builder._test_state["loaded"] = True
        self._reload(builder, answer=True)
        self.assertIn("2 entries could not be matched",
                      self._status(builder))
        builder._test_state["library"] = [alpha]
        self._reload(builder, answer=True)
        self.assertIn("1 entry could not be matched",
                      self._status(builder))
        builder._test_state["library"] = _open_library()
        self._reload(builder, answer=True)
        self.assertFalse(any(
            row.get("_restored_placeholder")
            for row in builder.entries))
        self.assertIn("matched to the library",
                      self._status(builder))
        self.assertNotIn("could not be matched",
                         self._status(builder))

    def test_healing_note_keeps_a_pending_failure_visible(self):
        missing = {"Pack": "Pack", "Title": "Missing",
                   "Type": "dance-single", "Difficulty": "Hard",
                   "Meter": "11", "Time": 90,
                   "Course path": "Pack/Missing", "Chart": ""}
        saved = self._record("", [missing])
        builder = self._make(saved, library=[])
        self._open(builder)
        # A pending write whose record is exactly the queue
        # on screen: the reload seam sees no change and does
        # not retry, so the healing status must carry the
        # failure rather than replace it.
        builder._queue_pending = ("record", saved)
        builder._queue_pending_error = "disk full"
        builder._test_reporter.failing = True
        builder._test_state["library"] = [missing]
        self._reload(builder, answer=True)
        status = self._status(builder)
        self.assertIn("matched to the library", status)
        self.assertIn("Could not save the course queue yet",
                      status)
        self.assertIsNotNone(builder._queue_pending)

    def test_held_selection_close_reopen_different_selection(self):
        alpha, beta = _open_library()
        builder = self._make(selected=[alpha],
                             library=_open_library())
        self._open(builder)
        self.assertEqual(self._titles(builder), ["Alpha"])
        self.assertTrue(builder._queue_held)
        self.assertIn("saved when the queue is first changed",
                      self._status(builder))
        mock_mb = self._close(builder)
        mock_mb.askyesno.assert_not_called()
        self.assertEqual(builder._test_reporter.calls, [])
        self.assertIsNone(builder._test_reporter.value)
        # Exit with the window closed is silent too.
        with patch.object(course_builder, "messagebox", Mock()):
            self.assertTrue(
                builder.confirm_discard_for_app_exit())
        builder._test_state["selected"] = [beta]
        self._open(builder)
        self.assertEqual(self._titles(builder), ["Beta"])
        self.assertTrue(builder._queue_held)
        self.assertEqual(builder._test_reporter.calls, [])

    def test_held_rows_over_title_only_restore(self):
        alpha, _beta = _open_library()
        saved = self._record("Mine")
        builder = self._make(saved, selected=[alpha],
                             library=_open_library())
        self._open(builder)
        self.assertEqual(builder.title_var.get(), "Mine")
        self.assertEqual(self._titles(builder), ["Alpha"])
        self.assertTrue(builder._queue_held)
        self.assertEqual(builder._test_reporter.calls, [])
        self._close(builder)
        self.assertEqual(builder._test_reporter.value, saved)

    def test_first_change_add_persists_held_rows(self):
        alpha, beta = _open_library()
        builder = self._make(selected=[alpha],
                             library=_open_library())
        self._open(builder)
        builder._test_state["selected"] = [beta]
        builder.add_selected()
        reporter = builder._test_reporter
        self.assertFalse(builder._queue_held)
        self.assertEqual(
            reporter.paths(), ["Pack/Alpha", "Pack/Beta"])

    def test_first_change_remove_persists_the_rest(self):
        alpha, beta = _open_library()
        builder = self._make(selected=[alpha, beta],
                             library=_open_library())
        self._open(builder)
        builder.tree.selection.return_value = ("0",)
        builder.remove_entries()
        self.assertEqual(
            builder._test_reporter.paths(), ["Pack/Beta"])

    def test_first_change_title_typing_persists_held_rows(self):
        alpha, _beta = _open_library()
        builder = self._make(selected=[alpha],
                             library=_open_library())
        window = self._open(builder)
        builder.title_var.set("Mine")
        # Debounced, not written per keystroke.
        self.assertEqual(builder._test_reporter.calls, [])
        window.after.assert_called()
        builder._flush_title_report()
        reporter = builder._test_reporter
        self.assertEqual(reporter.value["title"], "Mine")
        self.assertEqual(reporter.paths(), ["Pack/Alpha"])

    def test_noop_refresh_and_cancelled_clear_keep_the_hold(self):
        alpha, _beta = _open_library()
        builder = self._make(selected=[alpha],
                             library=_open_library())
        self._open(builder)
        builder.refresh_queue()
        builder.refresh_queue([0])  # selection change only
        builder.tree.selection.return_value = ()
        builder.remove_entries()  # nothing selected
        builder.move_entry(-1)  # already at the top
        builder._test_state["selected"] = []
        builder.add_selected()  # nothing to add
        mock_mb = Mock()
        mock_mb.askyesno.return_value = False
        with patch.object(course_builder, "messagebox", mock_mb):
            builder.clear_queue()  # cancelled dialog
        self.assertTrue(builder._queue_held)
        self.assertEqual(builder._test_reporter.calls, [])

    def test_clearing_only_held_rows_writes_no_record(self):
        alpha, _beta = _open_library()
        for saved in (None, self._record("Mine")):
            with self.subTest(saved=saved):
                builder = self._make(
                    saved, selected=[alpha],
                    library=_open_library())
                self._open(builder)
                mock_mb = Mock()
                mock_mb.askyesno.return_value = True
                with patch.object(
                        course_builder, "messagebox", mock_mb):
                    builder.clear_queue()
                self.assertEqual(builder.entries, [])
                self.assertFalse(builder._queue_held)
                self.assertEqual(builder._test_reporter.calls, [])
                self.assertEqual(
                    builder._test_reporter.value, saved)

    def test_details_and_entry_apply_promote_held_rows(self):
        alpha, _beta = _open_library()
        builder = self._make(selected=[alpha],
                             library=_open_library())
        self._open(builder)
        # Even a same-value apply counts as the first change.
        builder._apply_details(library_course.CourseDetails())
        self.assertEqual(
            builder._test_reporter.paths(), ["Pack/Alpha"])
        builder = self._make(selected=[alpha],
                             library=_open_library())
        self._open(builder)
        builder._apply_entry_settings(
            0, library_course.EntrySettings())
        self.assertEqual(
            builder._test_reporter.paths(), ["Pack/Alpha"])

    def test_bare_builder_ignores_saved_queue(self):
        alpha, _beta = _open_library()
        saved = self._record("Mine", [_open_library()[1]])
        builder = CourseBuilder(
            parent=main_window_fake(), status=Mock(),
            button_factory=Mock(return_value=Mock()),
            selected_rows=lambda: [alpha],
            library_rows=lambda: _open_library(),
            saved_queue=saved)
        self._open(builder)
        self.assertEqual(self._titles(builder), ["Alpha"])
        self.assertEqual(builder.title_var.get(), "")

    # --- Every mutation reports ------------------------------

    def test_every_mutation_path_reports(self):
        alpha, beta = _open_library()

        def fresh(entries=(alpha,)):
            saved = self._record("", list(entries))
            reporter = _QueueReporter(saved)
            builder = self._state_builder(
                [dict(row) for row in entries], saved, reporter,
                library=_open_library())
            return builder, reporter

        def add_selected(builder):
            builder._selected_rows = lambda: [beta]
            builder.add_selected()

        def add_filtered(builder):
            builder._filtered_rows = lambda: [beta]
            builder.add_filtered()

        def add_playlist(builder):
            builder._display_order_rows = (
                lambda: _open_library())
            builder._expand_and_add(
                "List", [playlist_record("Pack", "Beta")],
                frozenset({"dance-single"}),
                frozenset({"Medium"}))

        def add_special(builder):
            builder._special_kind = "random"
            builder._special_vars = {
                "difficulty_mode": _TitleVar("name"),
                "difficulty_name": _TitleVar("Medium")}
            builder._special_dialog = None
            self.assertIsNone(builder._confirm_add_special())

        def remove(builder):
            builder.tree.selection.return_value = ("0",)
            builder.remove_entries()

        def duplicate(builder):
            builder.tree.selection.return_value = ("0",)
            builder.duplicate_entries()

        def details(builder):
            builder._apply_details(
                library_course.CourseDetails(description="Hi"))

        def entry_settings(builder):
            builder._apply_entry_settings(
                0, library_course.EntrySettings(award=2))

        def clear(builder):
            mock_mb = Mock()
            mock_mb.askyesno.return_value = True
            with patch.object(
                    course_builder, "messagebox", mock_mb):
                builder.clear_queue()

        cases = [
            ("add selected", add_selected,
             ["Pack/Alpha", "Pack/Beta"]),
            ("add filtered", add_filtered,
             ["Pack/Alpha", "Pack/Beta"]),
            ("add playlist", add_playlist,
             ["Pack/Alpha", "Pack/Beta"]),
            ("add special", add_special, ["Pack/Alpha", None]),
            ("remove", remove, []),
            ("duplicate", duplicate,
             ["Pack/Alpha", "Pack/Alpha"]),
            ("details", details, ["Pack/Alpha"]),
            ("entry settings", entry_settings, ["Pack/Alpha"]),
            ("clear", clear, []),
        ]
        for name, act, expected in cases:
            with self.subTest(path=name):
                builder, reporter = fresh()
                act(builder)
                self.assertTrue(reporter.calls, name)
                self.assertEqual(reporter.paths(), expected)
        # Move, move-to, and undo need two entries.
        builder, reporter = fresh((alpha, beta))
        builder.tree.selection.return_value = ("0",)
        builder.move_entry(1)
        self.assertEqual(
            reporter.paths(), ["Pack/Beta", "Pack/Alpha"])
        builder, reporter = fresh((alpha, beta))
        builder.tree.selection.return_value = ("1",)
        builder.move_to_end(True)
        self.assertEqual(
            reporter.paths(), ["Pack/Beta", "Pack/Alpha"])
        builder, reporter = fresh((alpha, beta))
        builder.tree.selection.return_value = ("0",)
        builder.remove_entries()
        reporter.calls.clear()
        builder.undo_remove()
        self.assertEqual(
            reporter.paths(), ["Pack/Alpha", "Pack/Beta"])

    def test_add_failure_note_survives_the_add_status(self):
        alpha, beta = _open_library()
        saved = self._record("", [alpha])
        reporter = _QueueReporter(saved)
        reporter.failing = True
        builder = self._state_builder(
            [dict(alpha)], saved, reporter,
            library=_open_library())
        builder._filtered_rows = lambda: [beta]
        builder.add_filtered()
        status = builder._dialog_status_var.set.call_args[0][0]
        self.assertIn("Added 1 filtered chart(s)", status)
        self.assertIn("Could not save the course queue", status)
        self.assertEqual(builder._queue_pending[0], "record")

    def test_save_failure_note_clears_when_saving_recovers(self):
        alpha, beta = _open_library()
        saved = self._record("", [alpha, beta])
        builder = self._make(saved, library=_open_library())
        self._open(builder)
        builder._test_reporter.failing = True
        builder.tree.selection.return_value = ("1",)
        builder.remove_entries()
        self.assertIn("Could not save the course queue yet",
                      self._status(builder))
        builder._test_reporter.failing = False
        # Duplicate reports a new record successfully; it
        # sets no status of its own, so the failure note
        # must clear rather than linger.
        builder.tree.selection.return_value = ("0",)
        builder.duplicate_entries()
        self.assertIsNone(builder._queue_pending)
        self.assertNotIn("Could not save", self._status(builder))
        # An add report ahead of the failure note survives
        # the clearing; only the note tail goes.
        builder = self._make(saved, library=_open_library())
        self._open(builder)
        builder._test_reporter.failing = True
        builder._test_state["selected"] = [beta]
        builder.add_selected()
        # add_selected sets no status; simulate the add
        # report the filtered/playlist paths set.
        builder._set_dialog_status(
            "Added 1 chart(s). "
            + builder._queue_failure_note(
                builder._queue_pending[1], "disk full"),
            _append_queue_note=False)
        builder._test_reporter.failing = False
        builder.tree.selection.return_value = ("0",)
        builder.duplicate_entries()
        self.assertEqual(self._status(builder),
                         "Added 1 chart(s).")
        # Undoing back to the persisted record drops the
        # pending write and its note without a write.
        builder = self._make(saved, library=_open_library())
        self._open(builder)
        builder._test_reporter.failing = True
        builder.tree.selection.return_value = ("1",)
        builder.remove_entries()
        self.assertIn("Could not save", self._status(builder))
        builder.undo_remove()
        self.assertIsNone(builder._queue_pending)
        self.assertNotIn("Could not save", self._status(builder))
        # A failed clear's note clears the same way, keeping
        # the transition report ahead of it.
        builder = self._make(saved, library=_open_library())
        self._open(builder)
        builder._test_reporter.failing = True
        mock_mb = Mock()
        mock_mb.askyesno.return_value = True
        with patch.object(course_builder, "messagebox", mock_mb):
            builder.new_course()
        self.assertIn("Could not remove", self._status(builder))
        builder._test_reporter.failing = False
        builder._test_state["selected"] = [alpha]
        builder.add_selected()
        self.assertIsNone(builder._queue_pending)
        self.assertEqual(self._status(builder), "New course.")

    def test_pending_failure_survives_no_save_statuses(self):
        alpha, beta = _open_library()
        saved = self._record("", [alpha])
        builder = self._make(saved, library=_open_library())
        self._open(builder)
        builder._test_reporter.failing = True
        builder._test_state["selected"] = [beta]
        builder.add_selected()
        self.assertEqual(builder._queue_pending[0], "record")
        # Later statuses that save nothing must not silently
        # replace the warning while the write is pending.
        for text in ("Added 0 charts (cancelled).",
                     "No charts match the filter."):
            builder._set_dialog_status(text)
            status = self._status(builder)
            self.assertIn(text, status)
            self.assertIn(
                "Could not save the course queue yet", status)
            self.assertIsNotNone(builder._queue_pending)
        # Once saving recovers, the warning clears and later
        # statuses stand alone again.
        builder._test_reporter.failing = False
        builder.tree.selection.return_value = ("0",)
        builder.duplicate_entries()
        self.assertIsNone(builder._queue_pending)
        self.assertNotIn("Could not save", self._status(builder))
        builder._set_dialog_status("Added 0 charts (cancelled).")
        self.assertEqual(self._status(builder),
                         "Added 0 charts (cancelled).")

    def test_not_saved_yet_clears_when_saving_recovers(self):
        # Entries variant: "It has not been saved yet."
        builder = self._pending_record_builder()
        reporter = builder._test_reporter
        self._close(builder, answers=True)
        self._open(builder)
        self.assertIn("It has not been saved yet.",
                      self._status(builder))
        reporter.failing = False
        builder.tree.selection.return_value = ("0",)
        builder.duplicate_entries()
        self.assertIsNone(builder._queue_pending)
        self.assertNotIn("not been saved yet",
                         self._status(builder))
        # Title-only variant under held rows: "The restored
        # queue has not been saved yet."
        alpha, beta = _open_library()
        builder = self._make(library=_open_library())
        self._open(builder)
        builder._test_reporter.failing = True
        builder.title_var.set("Mine")
        builder._flush_title_report()
        self._close(builder, answers=True)
        builder._test_state["selected"] = [alpha]
        self._open(builder)
        self.assertTrue(builder._queue_held)
        self.assertIn(
            "The restored queue has not been saved yet.",
            self._status(builder))
        builder._test_reporter.failing = False
        builder._test_state["selected"] = [beta]
        builder.add_selected()
        self.assertIsNone(builder._queue_pending)
        self.assertNotIn("not been saved yet",
                         self._status(builder))

    def test_large_meter_preview_does_not_block_the_save(self):
        alpha, _beta = _open_library()
        row = {**alpha, "Meter": 10 ** 400}
        saved = self._record("", [alpha])
        reporter = _QueueReporter(saved)
        builder = self._state_builder(
            [row], saved, reporter, library=_open_library())
        builder._note_queue_mutation()
        builder.refresh_queue()
        self.assertEqual(reporter.paths(), ["Pack/Alpha"])
        self.assertEqual(
            reporter.value["entries"][0]["meter"], "")

    # --- Append ----------------------------------------------

    def _append(self, builder, directory):
        path = Path(directory) / "other.crs"
        path.write_bytes(
            b"#COURSE:Other;\n#SONG:Pack/Beta:Medium:;\n")
        mock_fd = Mock(
            askopenfilename=Mock(return_value=str(path)))
        mock_mb = Mock()
        mock_mb.askyesno.return_value = True
        with patch.object(course_builder, "filedialog", mock_fd), \
                patch.object(course_builder, "messagebox", mock_mb):
            builder.append_to_existing()
        return path

    def test_append_of_held_queue_persists_it(self):
        alpha, _beta = _open_library()
        builder = self._make(selected=[alpha],
                             library=_open_library())
        self._open(builder)
        with tempfile.TemporaryDirectory() as directory:
            self._append(builder, directory)
        self.assertFalse(builder._queue_held)
        self.assertEqual(
            builder._test_reporter.paths(), ["Pack/Alpha"])

    def test_append_of_persisted_queue_reports_nothing(self):
        # The stored spelling heals on restore; append must
        # not rewrite the record with the healed fields.
        alpha, _beta = _open_library()
        stored = {**alpha, "Course path": "Pack/ALPHA",
                  "Difficulty": "hard", "Title": "ALPHA"}
        saved = self._record("", [stored])
        builder = self._make(saved, library=_open_library())
        self._open(builder)
        self.assertEqual(builder.entries[0]["Title"], "Alpha")
        with tempfile.TemporaryDirectory() as directory:
            self._append(builder, directory)
        self.assertEqual(builder._test_reporter.calls, [])
        self.assertEqual(builder._test_reporter.value, saved)

    def test_append_cancel_keeps_the_hold(self):
        alpha, _beta = _open_library()
        builder = self._make(selected=[alpha],
                             library=_open_library())
        self._open(builder)
        mock_fd = Mock(askopenfilename=Mock(return_value=""))
        with patch.object(course_builder, "filedialog", mock_fd), \
                patch.object(course_builder, "messagebox", Mock()):
            builder.append_to_existing()
        self.assertTrue(builder._queue_held)
        self.assertEqual(builder._test_reporter.calls, [])

    # --- New / Open / Save transitions -----------------------

    def _course_file(self, directory, raw=None):
        path = Path(directory) / "mine.crs"
        path.write_bytes(raw or (
            b"#COURSE:Mine;\n#SONG:Pack/Alpha:Hard:;\n"))
        return path

    def _open_course(self, builder, path, answer=True):
        mock_fd = Mock(
            askopenfilename=Mock(return_value=str(path)))
        mock_mb = Mock()
        mock_mb.askyesno.return_value = answer
        with patch.object(course_builder, "filedialog", mock_fd), \
                patch.object(course_builder, "messagebox", mock_mb):
            builder.open_course()
        return mock_mb

    def test_title_alone_confirms_new_and_open(self):
        saved = self._record("Mine")
        for action in ("new", "open"):
            with self.subTest(action=action), \
                    tempfile.TemporaryDirectory() as directory:
                builder = self._make(
                    saved, library=_open_library())
                self._open(builder)
                # Close/exit do not prompt on a persisted title.
                with patch.object(
                        course_builder, "messagebox", Mock()):
                    self.assertTrue(
                        builder.confirm_discard_for_app_exit())
                if action == "new":
                    mock_mb = Mock()
                    mock_mb.askyesno.return_value = False
                    with patch.object(
                            course_builder, "messagebox",
                            mock_mb):
                        builder.new_course()
                else:
                    mock_mb = self._open_course(
                        builder,
                        self._course_file(directory),
                        answer=False)
                mock_mb.askyesno.assert_called_once()
                message = mock_mb.askyesno.call_args[0][1]
                self.assertIn("the course title", message)
                self.assertNotIn("0 queued", message)
                self.assertEqual(builder.title_var.get(), "Mine")

    def test_title_only_held_new_leaves_no_record(self):
        alpha, _beta = _open_library()
        saved = self._record("Mine")
        builder = self._make(saved, selected=[alpha],
                             library=_open_library())
        self._open(builder)
        mock_mb = Mock()
        mock_mb.askyesno.return_value = True
        with patch.object(course_builder, "messagebox", mock_mb):
            builder.new_course()
        self.assertIsNone(builder._test_reporter.value)
        self.assertEqual(builder.entries, [])
        self.assertEqual(builder.title_var.get(), "")
        self._close(builder)
        builder._test_state["selected"] = []
        self._open(builder)
        self.assertEqual(builder.title_var.get(), "")
        self.assertEqual(builder.entries, [])

    def test_open_clears_before_attaching_the_document(self):
        alpha, _beta = _open_library()
        saved = self._record("", [alpha])
        reporter = _QueueReporter(saved)
        builder = self._make(saved, library=_open_library(),
                             reporter=reporter)
        self._open(builder)
        seen = []
        original = reporter.__call__

        def watching(record):
            seen.append((record, builder._document))
            return original(record)

        builder._report_queue = watching
        with tempfile.TemporaryDirectory() as directory:
            self._open_course(
                builder, self._course_file(directory))
        self.assertEqual(len(seen), 1)
        self.assertIsNone(seen[0][0])
        self.assertIsNone(seen[0][1])  # cleared pre-attach
        self.assertIsNotNone(builder._document)
        self.assertIsNone(reporter.value)
        # Reopen restores nothing beside the file.
        self._close(builder)
        builder._test_state["selected"] = []
        self._open(builder)
        self.assertEqual(builder.entries, [])

    def test_open_cancel_and_decline_clear_nothing(self):
        alpha, _beta = _open_library()
        saved = self._record("", [alpha])
        builder = self._make(saved, library=_open_library())
        self._open(builder)
        mock_fd = Mock(askopenfilename=Mock(return_value=""))
        with patch.object(course_builder, "filedialog", mock_fd):
            builder.open_course()
        self.assertEqual(builder._test_reporter.calls, [])
        with tempfile.TemporaryDirectory() as directory:
            self._open_course(
                builder, self._course_file(directory),
                answer=False)
        self.assertEqual(builder._test_reporter.calls, [])
        self.assertEqual(self._titles(builder), ["Alpha"])

    def test_failed_open_clear_is_pending_and_in_status(self):
        alpha, _beta = _open_library()
        saved = self._record("", [alpha])
        builder = self._make(saved, library=_open_library())
        self._open(builder)
        builder._test_reporter.failing = True
        with tempfile.TemporaryDirectory() as directory:
            self._open_course(
                builder, self._course_file(directory))
        self.assertIsNotNone(builder._document)
        self.assertEqual(builder._queue_pending, ("clear", None))
        self.assertIn("Could not remove the saved course queue",
                      self._status(builder))
        self.assertIn("Opened mine.crs", self._status(builder))

    def _save_new(self, builder, path):
        mock_fd = Mock(
            asksaveasfilename=Mock(return_value=str(path)))
        mock_mb = Mock()
        mock_mb.askyesno.return_value = True
        with patch.object(course_builder, "filedialog", mock_fd), \
                patch.object(course_builder, "messagebox", mock_mb):
            builder.save_new()
        return mock_mb

    def test_save_new_clears_before_attaching_the_shell(self):
        alpha, _beta = _open_library()
        saved = self._record("Mine", [alpha])
        reporter = _QueueReporter(saved)
        builder = self._make(saved, library=_open_library(),
                             reporter=reporter)
        self._open(builder)
        seen = []
        original = reporter.__call__

        def watching(record):
            seen.append((record, builder._document,
                         dict(builder.entries[0])))
            return original(record)

        builder._report_queue = watching
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "new.crs"
            self._save_new(builder, path)
            self.assertIn(b"#SONG:Pack/Alpha:Hard:;",
                          path.read_bytes())
        self.assertEqual(len(seen), 1)
        self.assertIsNone(seen[0][0])
        self.assertIsNone(seen[0][1])
        self.assertNotIn("_queue_id", seen[0][2])
        self.assertIsNone(reporter.value)
        self.assertIsNotNone(builder._document)

    def test_save_cancel_and_refusal_clear_nothing(self):
        alpha, _beta = _open_library()
        saved = self._record("Mine", [alpha])
        builder = self._make(saved, library=_open_library())
        self._open(builder)
        mock_fd = Mock(asksaveasfilename=Mock(return_value=""))
        with patch.object(course_builder, "filedialog", mock_fd), \
                patch.object(course_builder, "messagebox", Mock()):
            builder.save_new()
        self.assertEqual(builder._test_reporter.calls, [])
        self.assertTrue(builder._queue_held is False)
        # Validation refusal: an unsafe title blocks the save.
        builder.title_var.set("Bad // Title")
        builder._flush_title_report()
        builder._test_reporter.calls.clear()
        with tempfile.TemporaryDirectory() as directory:
            self._save_new(builder, Path(directory) / "x.crs")
        self.assertEqual(builder._test_reporter.calls, [])

    def test_save_as_from_document_clears_nothing(self):
        alpha, _beta = _open_library()
        saved = self._record("", [alpha])
        builder = self._make(saved, library=_open_library())
        self._open(builder)
        with tempfile.TemporaryDirectory() as directory:
            self._open_course(
                builder, self._course_file(directory))
            builder._test_reporter.calls.clear()
            self._save_new(builder, Path(directory) / "copy.crs")
        self.assertEqual(builder._test_reporter.calls, [])

    def test_clear_fresh_keeps_title_details_record(self):
        alpha, _beta = _open_library()
        details = library_course.CourseDetails(description="Hi")
        saved = self._record("Mine", [alpha], details)
        builder = self._make(saved, library=_open_library())
        self._open(builder)
        mock_mb = Mock()
        mock_mb.askyesno.return_value = True
        with patch.object(course_builder, "messagebox", mock_mb):
            builder.clear_queue()
        value = builder._test_reporter.value
        self.assertEqual(value["title"], "Mine")
        self.assertEqual(value["entries"], [])
        self.assertEqual(
            value["details"]["description"], "Hi")

    def test_clear_detach_records_the_kept_title(self):
        builder = self._make(library=_open_library())
        self._open(builder)
        with tempfile.TemporaryDirectory() as directory:
            self._open_course(
                builder, self._course_file(directory))
            mock_mb = Mock()
            mock_mb.askyesno.return_value = True
            with patch.object(
                    course_builder, "messagebox", mock_mb):
                builder.clear_queue()
        self.assertIsNone(builder._document)
        value = builder._test_reporter.value
        self.assertEqual(value["title"], "Mine")
        self.assertEqual(value["entries"], [])
        self._close(builder)
        self._open(builder)
        self.assertEqual(builder.title_var.get(), "Mine")

    # --- Pending writes, close, and app exit -----------------

    def test_persisted_fresh_close_and_exit_are_silent(self):
        alpha, _beta = _open_library()
        saved = self._record("Mine", [alpha])
        builder = self._make(saved, library=_open_library())
        self._open(builder)
        mock_mb = Mock()
        with patch.object(course_builder, "messagebox", mock_mb):
            self.assertTrue(
                builder.confirm_discard_for_app_exit())
        mock_mb.askyesno.assert_not_called()
        mock_mb = self._close(builder)
        mock_mb.askyesno.assert_not_called()
        self.assertEqual(builder._test_reporter.calls, [])

    def _pending_record_builder(self):
        """Held Alpha promoted by adding Beta, report failing."""
        alpha, beta = _open_library()
        builder = self._make(selected=[alpha],
                             library=_open_library())
        self._open(builder)
        builder._test_reporter.failing = True
        builder._test_state["selected"] = [beta]
        builder.add_selected()
        self.assertEqual(builder._queue_pending[0], "record")
        return builder

    def test_pending_record_close_keeps_and_reopen_restores(self):
        builder = self._pending_record_builder()
        reporter = builder._test_reporter
        # Refusing to close stays in the builder.
        mock_mb = self._close(builder, answers=False)
        self.assertIn("could not be saved yet",
                      mock_mb.askyesno.call_args[0][1])
        self.assertIn("reopening restores it",
                      mock_mb.askyesno.call_args[0][1])
        builder.window.destroy.assert_not_called()
        # Agreeing closes but keeps the pending write.
        self._close(builder, answers=True)
        self.assertIsNone(reporter.value)
        self.assertIsNotNone(builder._queue_pending)
        builder._test_state["selected"] = [queue_row("Gamma")]
        self._open(builder)
        self.assertEqual(self._titles(builder),
                         ["Alpha", "Beta"])
        self.assertIn("not been saved yet", self._status(builder))
        # Once saving works, close retries and is silent.
        reporter.failing = False
        mock_mb = self._close(builder)
        mock_mb.askyesno.assert_not_called()
        self.assertEqual(reporter.paths(),
                         ["Pack/Alpha", "Pack/Beta"])
        self.assertIsNone(builder._queue_pending)

    def test_exit_retry_saves_pending_record_without_prompt(self):
        builder = self._pending_record_builder()
        reporter = builder._test_reporter
        self._close(builder, answers=True)
        self.assertIsNotNone(builder._queue_pending)
        reporter.failing = False
        mock_mb = Mock()
        with patch.object(course_builder, "messagebox", mock_mb):
            self.assertTrue(
                builder.confirm_discard_for_app_exit())
        mock_mb.askyesno.assert_not_called()
        self.assertIsNone(builder._queue_pending)
        self.assertEqual(reporter.paths(),
                         ["Pack/Alpha", "Pack/Beta"])

    def test_pending_clear_close_keeps_and_reopen_stays_empty(self):
        alpha, beta = _open_library()
        saved = self._record("", [alpha])
        builder = self._make(saved, library=_open_library())
        self._open(builder)
        builder._test_reporter.failing = True
        mock_mb = Mock()
        mock_mb.askyesno.return_value = True
        with patch.object(course_builder, "messagebox", mock_mb):
            builder.new_course()
        self.assertEqual(builder._queue_pending, ("clear", None))
        self.assertIn("Could not remove", self._status(builder))
        mock_mb = self._close(builder, answers=True)
        self.assertIn("could not be removed yet",
                      mock_mb.askyesno.call_args[0][1])
        self.assertIn("will not bring the old saved queue back",
                      mock_mb.askyesno.call_args[0][1])
        builder._test_state["selected"] = [beta]
        self._open(builder)
        # Only the held selection; Alpha does not resurrect.
        self.assertEqual(self._titles(builder), ["Beta"])
        self.assertTrue(builder._queue_held)
        # The restore note already carries the pending-clear
        # warning; reopening must not append it a second time
        # in the failure-note words (PR #427 panel).
        status = self._status(builder)
        self.assertEqual(
            status.count("could not be removed yet"), 1)
        self.assertNotIn("Could not remove", status)
        # A later no-save status still carries the warning.
        builder._set_dialog_status("Added 0 charts (cancelled).")
        self.assertIn("Could not remove the saved course "
                      "queue yet", self._status(builder))

    def test_exit_closed_window_pending_record(self):
        builder = self._pending_record_builder()
        self._close(builder, answers=True)
        mock_mb = Mock()
        mock_mb.askyesno.return_value = False
        with patch.object(course_builder, "messagebox", mock_mb):
            self.assertFalse(
                builder.confirm_discard_for_app_exit())
        self.assertIs(mock_mb.askyesno.call_args.kwargs["parent"],
                      builder.parent)
        self.assertIn("discards it",
                      mock_mb.askyesno.call_args[0][1])
        self.assertIsNotNone(builder._queue_pending)
        mock_mb.askyesno.return_value = True
        with patch.object(course_builder, "messagebox", mock_mb):
            self.assertTrue(
                builder.confirm_discard_for_app_exit())
        self.assertIsNone(builder._queue_pending)
        # Reopening later lands on the last persisted record.
        builder._test_state["selected"] = []
        self._open(builder)
        self.assertEqual(builder.entries, [])

    def test_exit_closed_window_pending_clear_discloses(self):
        alpha, _beta = _open_library()
        saved = self._record("", [alpha])
        builder = self._make(saved, library=_open_library())
        self._open(builder)
        builder._test_reporter.failing = True
        with tempfile.TemporaryDirectory() as directory:
            self._open_course(
                builder, self._course_file(directory))
        self.assertEqual(builder._queue_pending, ("clear", None))
        # Discard the (clean) document at close; exit then
        # asks only the pending question, never dirty again.
        self._close(builder, answers=True)
        mock_mb = Mock()
        mock_mb.askyesno.return_value = True
        with patch.object(course_builder, "messagebox", mock_mb):
            self.assertTrue(
                builder.confirm_discard_for_app_exit())
        mock_mb.askyesno.assert_called_once()
        self.assertIn("will reappear at next open",
                      mock_mb.askyesno.call_args[0][1])
        self.assertIs(mock_mb.askyesno.call_args.kwargs["parent"],
                      builder.parent)

    def test_exit_both_questions_before_anything_dropped(self):
        alpha, _beta = _open_library()
        saved = self._record("", [alpha])
        builder = self._make(saved, library=_open_library())
        self._open(builder)
        builder._test_reporter.failing = True
        with tempfile.TemporaryDirectory() as directory:
            self._open_course(
                builder, self._course_file(directory))
        builder.title_var.set("Renamed")  # dirty document
        for answers, expected_asks in (
                ([False], 1), ([True, False], 2)):
            mock_mb = Mock()
            mock_mb.askyesno.side_effect = list(answers)
            with patch.object(
                    course_builder, "messagebox", mock_mb):
                self.assertFalse(
                    builder.confirm_discard_for_app_exit())
            self.assertEqual(mock_mb.askyesno.call_count,
                             expected_asks)
            self.assertEqual(builder._queue_pending,
                             ("clear", None))
            self.assertTrue(builder._is_dirty())
        mock_mb = Mock()
        mock_mb.askyesno.side_effect = [True, True]
        with patch.object(course_builder, "messagebox", mock_mb):
            self.assertTrue(
                builder.confirm_discard_for_app_exit())
        self.assertIsNone(builder._queue_pending)

    def test_failed_b_undone_back_to_a_drops_pending(self):
        alpha, beta = _open_library()
        saved = self._record("", [alpha])
        builder = self._make(saved, library=_open_library())
        self._open(builder)
        builder._test_reporter.failing = True
        builder._test_state["selected"] = [beta]
        builder.add_selected()
        self.assertEqual(builder._queue_pending[0], "record")
        calls = len(builder._test_reporter.calls)
        builder.tree.selection.return_value = ("1",)
        builder.remove_entries()
        # Back to A: no write, no pending write left.
        self.assertEqual(len(builder._test_reporter.calls), calls)
        self.assertIsNone(builder._queue_pending)
        mock_mb = self._close(builder)
        mock_mb.askyesno.assert_not_called()
        self._open(builder)
        self.assertEqual(self._titles(builder), ["Alpha"])

    def test_pending_only_queue_confirms_new_and_open(self):
        # First write failed: title only, nothing persisted.
        builder = self._make(library=_open_library())
        self._open(builder)
        builder._test_reporter.failing = True
        builder.title_var.set("Mine")
        builder._flush_title_report()
        self.assertEqual(builder._queue_pending[0], "record")
        mock_mb = Mock()
        mock_mb.askyesno.return_value = False
        with patch.object(course_builder, "messagebox", mock_mb):
            builder.new_course()
        mock_mb.askyesno.assert_called_once()
        self.assertIn("the course title",
                      mock_mb.askyesno.call_args[0][1])
        with tempfile.TemporaryDirectory() as directory:
            mock_mb = self._open_course(
                builder, self._course_file(directory),
                answer=False)
        mock_mb.askyesno.assert_called_once()
        self.assertEqual(builder.title_var.get(), "Mine")
        self.assertEqual(builder._queue_pending[0], "record")

    def test_held_promoting_failure_confirms_new(self):
        builder = self._pending_record_builder()
        mock_mb = Mock()
        mock_mb.askyesno.return_value = False
        with patch.object(course_builder, "messagebox", mock_mb):
            builder.new_course()
        mock_mb.askyesno.assert_called_once()
        self.assertEqual(self._titles(builder),
                         ["Alpha", "Beta"])

    def test_supersession_both_ways_success_and_failure(self):
        alpha, beta = _open_library()
        saved = self._record("", [alpha])
        # Pending clear, then a successful record report.
        builder = self._make(saved, library=_open_library())
        self._open(builder)
        builder._test_reporter.failing = True
        mock_mb = Mock()
        mock_mb.askyesno.return_value = True
        with patch.object(course_builder, "messagebox", mock_mb):
            builder.new_course()
        self.assertEqual(builder._queue_pending, ("clear", None))
        builder._test_reporter.failing = False
        builder._test_state["selected"] = [beta]
        builder.add_selected()
        self.assertIsNone(builder._queue_pending)
        self.assertEqual(builder._test_reporter.paths(),
                         ["Pack/Beta"])
        # Pending clear, then a failed record report: the
        # record is pending and authoritative on reopen.
        builder = self._make(saved, library=_open_library())
        self._open(builder)
        builder._test_reporter.failing = True
        with patch.object(course_builder, "messagebox", mock_mb):
            builder.new_course()
        builder._test_state["selected"] = [beta]
        builder.add_selected()
        self.assertEqual(builder._queue_pending[0], "record")
        self._close(builder, answers=True)
        builder._test_state["selected"] = []
        self._open(builder)
        self.assertEqual(self._titles(builder), ["Beta"])
        # Pending record, then a successful clear.
        builder = self._pending_record_builder()
        builder._test_reporter.failing = False
        with patch.object(course_builder, "messagebox", mock_mb):
            builder.new_course()
        self.assertIsNone(builder._queue_pending)
        self.assertIsNone(builder._test_reporter.value)
        # Pending record over a persisted A, then a failed
        # clear: the clear is pending and authoritative.
        builder = self._make(saved, library=_open_library())
        self._open(builder)
        builder._test_reporter.failing = True
        builder._test_state["selected"] = [beta]
        builder.add_selected()
        self.assertEqual(builder._queue_pending[0], "record")
        with patch.object(course_builder, "messagebox", mock_mb):
            builder.new_course()
        self.assertEqual(builder._queue_pending, ("clear", None))
        self._close(builder, answers=True)
        builder._test_state["selected"] = []
        self._open(builder)
        self.assertEqual(builder.entries, [])

    def test_title_flush_on_close_and_exit(self):
        builder = self._make(library=_open_library())
        self._open(builder)
        builder.title_var.set("Mine")
        mock_mb = self._close(builder)
        mock_mb.askyesno.assert_not_called()
        self.assertEqual(builder._test_reporter.value["title"],
                         "Mine")
        builder = self._make(library=_open_library())
        self._open(builder)
        builder.title_var.set("Mine")
        with patch.object(course_builder, "messagebox", Mock()):
            self.assertTrue(
                builder.confirm_discard_for_app_exit())
        self.assertEqual(builder._test_reporter.value["title"],
                         "Mine")

    def test_title_over_document_reports_nothing(self):
        builder = self._make(library=_open_library())
        self._open(builder)
        with tempfile.TemporaryDirectory() as directory:
            self._open_course(
                builder, self._course_file(directory))
        builder._test_reporter.calls.clear()
        builder.title_var.set("Renamed")
        builder._flush_title_report()
        self.assertEqual(builder._test_reporter.calls, [])
        self.assertTrue(builder._is_dirty())

    # --- Reload healing --------------------------------------

    def _placeholder(self, title="Missing", difficulty="Hard",
                     settings=None):
        row = {**queue_row(title, difficulty),
               "Pack": "Pack", "Course path": f"Pack/{title}",
               "_restored_placeholder": True}
        if settings is not None:
            row["_entry_settings"] = settings
        return row

    def _reload(self, builder, answer):
        mock_mb = Mock()
        mock_mb.askyesno.return_value = answer
        with patch.object(course_builder, "messagebox", mock_mb):
            builder.on_library_reloaded()
        return mock_mb

    def test_reload_heals_placeholder_and_prompt_excludes_it(self):
        alpha, _beta = _open_library()
        missing = {"Pack": "Pack", "Title": "Missing",
                   "Type": "dance-single", "Difficulty": "Hard",
                   "Meter": "11", "Time": 90,
                   "Course path": "Pack/Missing", "Chart": ""}
        settings = library_course.EntrySettings(award=3)
        saved = self._record("", [
            alpha, {**missing, "_entry_settings": settings}])
        builder = self._make(saved, library=[alpha])
        self._open(builder)
        self.assertTrue(
            builder.entries[1].get("_restored_placeholder"))
        builder.tree.selection.return_value = ("1",)
        builder._test_state["library"] = [alpha, missing]
        mock_mb = self._reload(builder, answer=True)
        message = mock_mb.askyesno.call_args[0][1]
        self.assertIn("1 queued chart(s)", message)
        self.assertIn("Restored placeholder entries are kept.",
                      message)
        # Ordinary Alpha cleared; healed Missing kept in place
        # with its settings, selection remapped to it.
        self.assertEqual(self._titles(builder), ["Missing"])
        self.assertFalse(
            builder.entries[0].get("_restored_placeholder"))
        self.assertEqual(
            library_course.row_entry_settings(
                builder.entries[0]).award, 3)
        builder.tree.selection_set.assert_called_with("0")
        self.assertEqual(builder._test_reporter.paths(),
                         ["Pack/Missing"])

    def test_reload_keep_heals_undo_snapshot(self):
        alpha, beta = _open_library()
        missing = {"Pack": "Pack", "Title": "Missing",
                   "Type": "dance-single", "Difficulty": "Hard",
                   "Meter": "11", "Time": 90,
                   "Course path": "Pack/Missing", "Chart": ""}
        saved = self._record("", [alpha, missing])
        builder = self._make(saved, library=[alpha, beta])
        self._open(builder)
        stale_beta = {**beta, "Meter": "1", "Title": "Beta old"}
        builder._last_removal = [(2, stale_beta)]
        builder._test_state["library"] = [alpha, beta, missing]
        self._reload(builder, answer=False)
        self.assertFalse(
            builder.entries[1].get("_restored_placeholder"))
        healed_undo = builder._last_removal[0][1]
        self.assertEqual(healed_undo["Title"], "Beta")
        self.assertEqual(healed_undo["Meter"], "7")
        builder.undo_remove()
        self.assertEqual(self._titles(builder),
                         ["Alpha", "Missing", "Beta"])

    def test_reload_no_prompt_only_placeholders_and_specials(self):
        missing = {"Pack": "Pack", "Title": "Missing",
                   "Type": "dance-single", "Difficulty": "Hard",
                   "Meter": "11", "Time": 90,
                   "Course path": "Pack/Missing", "Chart": ""}
        special = library_course.special_entry_row(
            library_course.SpecialEntry("random"), "Medium")
        saved = self._record("", [missing, special])
        builder = self._make(saved, library=[])
        self._open(builder)
        _alpha, beta = _open_library()
        stale_beta = {**beta, "Meter": "1", "Title": "Beta old"}
        builder._last_removal = [(2, stale_beta)]
        builder._test_state["library"] = [missing, beta]
        mock_mb = self._reload(builder, answer=True)
        mock_mb.askyesno.assert_not_called()
        self.assertFalse(
            builder.entries[0].get("_restored_placeholder"))
        # The undo snapshot heals on this path too, not only
        # on the prompt's Keep answer.
        healed_undo = builder._last_removal[0][1]
        self.assertEqual(healed_undo["Title"], "Beta")
        self.assertEqual(healed_undo["Meter"], "7")
        # The healed queue reports through the seam baseline.
        self.assertEqual(
            builder._test_reporter.paths()[0], "Pack/Missing")

    def test_reload_answer_over_held_rows_persists(self):
        alpha, _beta = _open_library()
        for answer, expected in ((False, ["Pack/Alpha"]),
                                 (True, [])):
            with self.subTest(answer=answer):
                builder = self._make(
                    selected=[alpha], library=_open_library())
                self._open(builder)
                self._reload(builder, answer=answer)
                self.assertFalse(builder._queue_held)
                if expected:
                    self.assertEqual(
                        builder._test_reporter.paths(), expected)
                else:
                    # Clearing held rows writes no record.
                    self.assertIsNone(
                        builder._test_reporter.value)

    def test_placeholder_duplicate_move_undo_settings_heal(self):
        alpha, _beta = _open_library()
        missing = {"Pack": "Pack", "Title": "Missing",
                   "Type": "dance-single", "Difficulty": "Hard",
                   "Meter": "11", "Time": 90,
                   "Course path": "Pack/Missing", "Chart": ""}
        saved = self._record("", [missing, alpha])
        builder = self._make(saved, library=[alpha])
        self._open(builder)
        builder.tree.selection.return_value = ("0",)
        builder.duplicate_entries()
        self.assertEqual(self._titles(builder),
                         ["Missing", "Missing", "Alpha"])
        builder.tree.selection.return_value = ("0",)
        builder.move_entry(1)
        builder.tree.selection.return_value = ("2",)
        builder.remove_entries()
        builder.undo_remove()
        self.assertEqual(len(builder.entries), 3)
        builder._apply_entry_settings(
            0, library_course.EntrySettings(award=5))
        builder._test_state["library"] = [alpha, missing]
        self._reload(builder, answer=False)
        healed = [row for row in builder.entries
                  if row["Title"] == "Missing"]
        self.assertEqual(len(healed), 2)
        self.assertFalse(any(
            row.get("_restored_placeholder") for row in healed))
        self.assertEqual(
            library_course.row_entry_settings(healed[0]).award,
            5)

    # --- Document placeholders -------------------------------

    def _saved_placeholder_builder(self, directory,
                                   difficulty="Hard"):
        missing = {"Pack": "Pack", "Title": "Missing",
                   "Type": "dance-single",
                   "Difficulty": difficulty,
                   "Meter": "11", "Time": 90,
                   "Course path": "Pack/Missing", "Chart": ""}
        saved = self._record("Mine", [missing])
        builder = self._make(saved, library=[])
        self._open(builder)
        self.assertTrue(
            builder.entries[0].get("_restored_placeholder"))
        path = Path(directory) / "new.crs"
        self._save_new(builder, path)
        self.assertIsNotNone(builder._document)
        self.assertTrue(
            builder.entries[0].get("_restored_placeholder"))
        return builder, path

    def test_document_placeholder_heal_spelling_marks_dirty(self):
        cases = [
            # (stored difficulty, library row, dirty, saved)
            ("Hard",
             {"Pack": "Pack", "Title": "Missing",
              "Type": "dance-single", "Difficulty": "Hard",
              "Meter": "11", "Time": 90,
              "Course path": "Pack/MISSING", "Chart": ""},
             True, b"#SONG:Pack/MISSING:Hard:;"),
            ("hard",
             {"Pack": "Pack", "Title": "Missing",
              "Type": "dance-single", "Difficulty": "Hard",
              "Meter": "11", "Time": 90,
              "Course path": "Pack/Missing", "Chart": ""},
             True, b"#SONG:Pack/Missing:Hard:;"),
            ("Hard",
             {"Pack": "Pack", "Title": "Missing",
              "Type": "dance-single", "Difficulty": "Hard",
              "Meter": "11", "Time": 90,
              "Course path": "Pack/Missing", "Chart": ""},
             False, b"#SONG:Pack/Missing:Hard:;"),
        ]
        for difficulty, library_row, dirty, line in cases:
            with self.subTest(difficulty=difficulty,
                              path=library_row["Course path"]), \
                    tempfile.TemporaryDirectory() as directory:
                builder, path = self._saved_placeholder_builder(
                    directory, difficulty)
                builder._test_state["library"] = [library_row]
                mock_mb = self._reload(builder, answer=True)
                # Excluded from the node-less prompt.
                mock_mb.askyesno.assert_not_called()
                self.assertFalse(builder.entries[0].get(
                    "_restored_placeholder"))
                # The retained baseline queue heals alike, so
                # a later reload starts from healed rows.
                baseline_row = builder._effect_baseline_rows[0]
                self.assertFalse(baseline_row.get(
                    "_restored_placeholder"))
                self.assertEqual(
                    baseline_row["Course path"],
                    library_row["Course path"])
                self.assertEqual(builder._is_dirty(), dirty)
                # No effect warning from the heal alone.
                self.assertIsNone(library_course.effect_warning(
                    builder._document, builder.entries,
                    builder._effect_baseline, builder._details))
                if dirty:
                    mock_mb = Mock()
                    mock_mb.askyesno.return_value = True
                    with patch.object(
                            course_builder, "messagebox",
                            mock_mb):
                        builder.save_course()
                    self.assertIn(line, path.read_bytes())
                    self.assertFalse(builder._is_dirty())

    def test_document_healing_note_keeps_its_capital(self):
        # A heal with no newly resolved/unresolved entries:
        # the healing note is the whole status, so it must
        # not be lowercased as if it followed "; ".
        missing = {"Pack": "Pack", "Title": "Missing",
                   "Type": "dance-single",
                   "Difficulty": "Hard", "Meter": "11",
                   "Time": 90,
                   "Course path": "Pack/Missing", "Chart": ""}
        with tempfile.TemporaryDirectory() as directory:
            builder, _path = self._saved_placeholder_builder(
                directory)
            builder._test_state["library"] = [missing]
            mock_mb = self._reload(builder, answer=True)
            mock_mb.askyesno.assert_not_called()
            self.assertFalse(builder.entries[0].get(
                "_restored_placeholder"))
            self.assertEqual(
                self._status(builder),
                "Restored entries matched to the library.")

    def test_document_reload_prompt_names_placeholders(self):
        _alpha, beta = _open_library()
        with tempfile.TemporaryDirectory() as directory:
            builder, _path = self._saved_placeholder_builder(
                directory)
            builder.entries.extend(
                builder._prepare_added_rows([dict(beta)]))
            missing = {"Pack": "Pack", "Title": "Missing",
                       "Type": "dance-single",
                       "Difficulty": "Hard", "Meter": "11",
                       "Time": 90,
                       "Course path": "Pack/Missing",
                       "Chart": ""}
            builder._test_state["library"] = [missing, beta]
            mock_mb = self._reload(builder, answer=True)
            message = mock_mb.askyesno.call_args[0][1]
            self.assertIn("1 queued chart(s)", message)
            self.assertIn("the restored placeholder entries",
                          message)
            self.assertEqual(self._titles(builder), ["Missing"])

    # --- Stale note, malformed, future -----------------------

    def test_stale_note_quiet_until_loaded(self):
        alpha, _beta = _open_library()
        saved = self._record("", [alpha])
        builder = self._make(saved, library=[], loaded=False)
        self._open(builder)
        builder._preview_labels = [Mock(), Mock(), Mock()]
        builder._refresh_preview()
        lines = [label.configure.call_args.kwargs["text"]
                 for label in builder._preview_labels]
        self.assertFalse(any("no longer" in line
                             for line in lines), lines)
        builder._test_state["loaded"] = True
        builder._refresh_preview()
        lines = [label.configure.call_args.kwargs["text"]
                 for label in builder._preview_labels]
        self.assertTrue(any("no longer" in line
                            for line in lines), lines)

    def test_stale_note_without_loaded_callable(self):
        alpha, _beta = _open_library()
        saved = self._record("", [alpha])
        builder = self._make(saved, library=[], loaded=None)
        self._open(builder)
        builder._preview_labels = [Mock(), Mock(), Mock()]
        builder._refresh_preview()
        lines = [label.configure.call_args.kwargs["text"]
                 for label in builder._preview_labels]
        self.assertFalse(any("no longer" in line
                             for line in lines), lines)

    def test_malformed_record_discarded_and_cleared(self):
        alpha, _beta = _open_library()
        saved = {"version": 1, "kind": "fresh",
                 "entries": "not a list"}
        builder = self._make(saved, selected=[alpha],
                             library=_open_library())
        self._open(builder)
        self.assertEqual(self._titles(builder), ["Alpha"])
        self.assertTrue(builder._queue_held)
        status = self._status(builder)
        self.assertIn("could not be read and was discarded",
                      status)
        self.assertIn("saved when the queue is first changed",
                      status)
        self.assertEqual(builder._test_reporter.calls, [None])
        self.assertIsNone(builder._test_reporter.value)
        # Persists normally from there.
        builder._apply_details(
            library_course.CourseDetails(description="Hi"))
        self.assertEqual(builder._test_reporter.paths(),
                         ["Pack/Alpha"])

    def test_failed_malformed_clear_does_not_resurrect(self):
        alpha, _beta = _open_library()
        saved = {"version": 1, "kind": "fresh", "title": 7}
        reporter = _QueueReporter(saved)
        reporter.failing = True
        builder = self._make(saved, selected=[alpha],
                             library=_open_library(),
                             reporter=reporter)
        self._open(builder)
        self.assertEqual(builder._queue_pending, ("clear", None))
        self.assertIn("could not be read", self._status(builder))
        self._close(builder, answers=True)
        builder._test_state["selected"] = []
        self._open(builder)
        self.assertEqual(builder.entries, [])
        self.assertNotIn("could not be read",
                         self._status(builder))

    def test_future_record_preserved_and_prompts(self):
        alpha, beta = _open_library()
        saved = {"version": 2, "kind": "fresh",
                 "title": "Newer", "entries": []}
        for action in ("new", "open"):
            with self.subTest(action=action), \
                    tempfile.TemporaryDirectory() as directory:
                reporter = _QueueReporter(saved)
                builder = self._make(
                    saved, selected=[alpha],
                    library=_open_library(), reporter=reporter)
                self._open(builder)
                self.assertIn("newer version",
                              self._status(builder))
                self.assertEqual(self._titles(builder), ["Alpha"])
                self.assertFalse(builder._queue_held)
                self.assertEqual(reporter.calls, [])
                # Adding a chart reports nothing either.
                builder._test_state["selected"] = [beta]
                builder.add_selected()
                self.assertEqual(reporter.calls, [])
                if action == "new":
                    mock_mb = Mock()
                    mock_mb.askyesno.return_value = False
                    with patch.object(
                            course_builder, "messagebox",
                            mock_mb):
                        builder.new_course()
                else:
                    mock_mb = self._open_course(
                        builder, self._course_file(directory),
                        answer=False)
                mock_mb.askyesno.assert_called_once()
                self.assertEqual(reporter.calls, [])
                self.assertEqual(reporter.value, saved)

    def test_future_record_survives_save_and_clear(self):
        alpha, _beta = _open_library()
        saved = {"version": 1, "kind": "document",
                 "title": "Newer"}
        reporter = _QueueReporter(saved)
        builder = self._make(saved, selected=[alpha],
                             library=_open_library(),
                             reporter=reporter)
        self._open(builder)
        builder.title_var.set("Mine")
        builder._flush_title_report()
        with tempfile.TemporaryDirectory() as directory:
            self._save_new(builder, Path(directory) / "n.crs")
        self.assertEqual(reporter.calls, [])
        self.assertEqual(reporter.value, saved)
        mock_mb = Mock()
        mock_mb.askyesno.return_value = True
        with patch.object(course_builder, "messagebox", mock_mb):
            builder.clear_queue()
        self.assertEqual(reporter.calls, [])
        self.assertEqual(reporter.value, saved)
        # The kept title is unsaved fresh content now.
        self.assertTrue(builder._is_dirty())

    def test_constructor_queue_inputs_are_keyword_only(self):
        import inspect
        parameters = inspect.signature(
            CourseBuilder.__init__).parameters
        for name in ("saved_queue", "report_queue",
                     "library_loaded"):
            self.assertEqual(
                parameters[name].kind,
                inspect.Parameter.KEYWORD_ONLY)

    # --- Edge cases from the audit ---------------------------

    def test_unknown_keys_survive_until_next_mutation(self):
        alpha, beta = _open_library()
        saved = self._record("", [alpha])
        saved["future_extra"] = {"x": 1}
        builder = self._make(saved, library=_open_library())
        self._open(builder)
        builder.refresh_queue()
        self.assertEqual(builder._test_reporter.calls, [])
        builder._test_state["selected"] = [beta]
        builder.add_selected()
        self.assertNotIn("future_extra",
                         builder._test_reporter.value)

    def test_pending_title_only_with_held_rows_close(self):
        alpha, _beta = _open_library()
        builder = self._make(library=_open_library())
        self._open(builder)
        builder._test_reporter.failing = True
        builder.title_var.set("Mine")
        builder._flush_title_report()
        self._close(builder, answers=True)
        builder._test_state["selected"] = [alpha]
        self._open(builder)
        self.assertEqual(builder.title_var.get(), "Mine")
        self.assertEqual(self._titles(builder), ["Alpha"])
        self.assertTrue(builder._queue_held)
        self.assertIn("not been saved yet", self._status(builder))
        # Closing untouched retries the title record only;
        # the held row is not persisted by the retry.
        builder._test_reporter.failing = False
        mock_mb = self._close(builder)
        mock_mb.askyesno.assert_not_called()
        value = builder._test_reporter.value
        self.assertEqual(value["title"], "Mine")
        self.assertEqual(value["entries"], [])

    def test_append_leaves_a_pending_write_pending(self):
        alpha, beta = _open_library()
        saved = self._record("", [alpha])
        builder = self._make(saved, library=_open_library())
        self._open(builder)
        builder._test_reporter.failing = True
        builder._test_state["selected"] = [beta]
        builder.add_selected()
        self.assertEqual(builder._queue_pending[0], "record")
        calls = len(builder._test_reporter.calls)
        with tempfile.TemporaryDirectory() as directory:
            self._append(builder, directory)
        self.assertEqual(len(builder._test_reporter.calls), calls)
        self.assertEqual(builder._queue_pending[0], "record")

    def test_append_held_failure_stays_pending_and_confirms(self):
        alpha, _beta = _open_library()
        builder = self._make(selected=[alpha],
                             library=_open_library())
        self._open(builder)
        builder._test_reporter.failing = True
        with tempfile.TemporaryDirectory() as directory:
            self._append(builder, directory)
        self.assertFalse(builder._queue_held)
        self.assertEqual(builder._queue_pending[0], "record")
        self.assertIn("Could not save", self._status(builder))
        mock_mb = Mock()
        mock_mb.askyesno.return_value = False
        with patch.object(course_builder, "messagebox", mock_mb):
            builder.new_course()
        mock_mb.askyesno.assert_called_once()

    def test_failed_save_clear_reopen_does_not_resurrect(self):
        alpha, _beta = _open_library()
        saved = self._record("Mine", [alpha])
        builder = self._make(saved, library=_open_library())
        self._open(builder)
        builder._test_reporter.failing = True
        with tempfile.TemporaryDirectory() as directory:
            self._save_new(builder, Path(directory) / "n.crs")
        self.assertEqual(builder._queue_pending, ("clear", None))
        self.assertIn("Could not remove", self._status(builder))
        self._close(builder, answers=True)
        builder._test_state["selected"] = []
        self._open(builder)
        self.assertEqual(builder.entries, [])
        self.assertEqual(builder.title_var.get(), "")

    def test_new_from_clean_document_retries_pending_clear(self):
        alpha, _beta = _open_library()
        saved = self._record("", [alpha])
        builder = self._make(saved, library=_open_library())
        self._open(builder)
        builder._test_reporter.failing = True
        with tempfile.TemporaryDirectory() as directory:
            self._open_course(
                builder, self._course_file(directory))
        self.assertEqual(builder._queue_pending, ("clear", None))
        builder._test_reporter.failing = False
        mock_mb = Mock()
        with patch.object(course_builder, "messagebox", mock_mb):
            builder.new_course()
        mock_mb.askyesno.assert_not_called()
        self.assertIsNone(builder._queue_pending)
        self.assertIsNone(builder._test_reporter.value)

    def test_close_dirty_document_and_pending_asks_both(self):
        alpha, _beta = _open_library()
        saved = self._record("", [alpha])
        builder = self._make(saved, library=_open_library())
        self._open(builder)
        builder._test_reporter.failing = True
        with tempfile.TemporaryDirectory() as directory:
            self._open_course(
                builder, self._course_file(directory))
        builder.title_var.set("Renamed")
        mock_mb = self._close(builder, answers=[True, False])
        self.assertEqual(mock_mb.askyesno.call_count, 2)
        builder.window.destroy.assert_not_called()
        self.assertEqual(builder._queue_pending, ("clear", None))
        mock_mb = self._close(builder, answers=[True, True])
        self.assertEqual(mock_mb.askyesno.call_count, 2)
        builder.window.destroy.assert_called()

    def test_reload_keep_retries_a_pending_write(self):
        alpha, beta = _open_library()
        saved = self._record("", [alpha])
        builder = self._make(saved, library=_open_library())
        self._open(builder)
        builder._test_reporter.failing = True
        builder._test_state["selected"] = [beta]
        builder.add_selected()
        self.assertEqual(builder._queue_pending[0], "record")
        builder._test_reporter.failing = False
        self._reload(builder, answer=False)
        self.assertIsNone(builder._queue_pending)
        self.assertEqual(builder._test_reporter.paths(),
                         ["Pack/Alpha", "Pack/Beta"])

    def test_document_apply_queue_placeholder_heals(self):
        with tempfile.TemporaryDirectory() as directory:
            builder, _path = self._saved_placeholder_builder(
                directory, difficulty="hard")
            builder._apply_entry_settings(
                0, library_course.EntrySettings(award=4))
            missing = {"Pack": "Pack", "Title": "Missing",
                       "Type": "dance-single",
                       "Difficulty": "Hard", "Meter": "11",
                       "Time": 90,
                       "Course path": "Pack/Missing",
                       "Chart": ""}
            builder._test_state["library"] = [missing]
            self._reload(builder, answer=True)
            self.assertFalse(builder.entries[0].get(
                "_restored_placeholder"))
            self.assertEqual(
                library_course.row_entry_settings(
                    builder.entries[0]).award, 4)
            # Baseline and recorded Apply queues heal too.
            self.assertTrue(builder._effect_baseline_applies)
            self.assertFalse(builder._effect_baseline_rows[0].get(
                "_restored_placeholder"))
            for _kind, before, _bd, after, _ad in \
                    builder._effect_baseline_applies:
                self.assertFalse(
                    before[0].get("_restored_placeholder"))
                self.assertFalse(
                    after[0].get("_restored_placeholder"))
            self.assertIsNone(library_course.effect_warning(
                builder._document, builder.entries,
                builder._effect_baseline, builder._details))
            # The Difficulty respelling alone marks it dirty.
            self.assertTrue(builder._is_dirty())

    def test_save_held_queue_consumes_the_title_record(self):
        alpha, _beta = _open_library()
        saved = self._record("Mine")
        builder = self._make(saved, selected=[alpha],
                             library=_open_library())
        self._open(builder)
        self.assertTrue(builder._queue_held)
        with tempfile.TemporaryDirectory() as directory:
            self._save_new(builder, Path(directory) / "n.crs")
        self.assertFalse(builder._queue_held)
        self.assertIsNone(builder._test_reporter.value)


class ScannerFidelityBuilderTests(unittest.TestCase):
    """Proposal 0043 stage 1 at the builder surface."""

    def _builder(self, entries=()):
        builder = make_builder(entries, _open_library())
        builder.title_var = _TitleVar()
        return builder

    def _open(self, builder, path):
        mock_fd = Mock(askopenfilename=Mock(return_value=str(path)))
        mock_mb = Mock()
        mock_mb.askyesno.return_value = True
        with patch.object(course_builder, "filedialog", mock_fd), \
                patch.object(course_builder, "messagebox", mock_mb):
            builder.open_course()
        return mock_mb

    def test_open_report_doubled_tag_malformed_count(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "mine.crs"
            path.write_bytes(
                b"#COURSE:Mine;\n"
                b"#SONG:#SONG:Pack/Alpha:Hard:;\n")
            builder = self._builder()
            self._open(builder, path)
            self.assertEqual(len(builder.entries), 2)
            report = builder._dialog_status_var.set.call_args[0][0]
            self.assertIn(
                "1 malformed entry is dropped by the game.",
                report)

    def test_preview_malformed_first_pack_vanished_second(self):
        document, nodes = library_course.parse_course_document(
            b"#COURSE:T;\n#SONG:#SONG:Pack/Alpha:Hard:;\n")
        rows = library_course.resolve_course_entries(
            nodes, _open_library())
        created = library_course.special_entry_row(
            library_course.SpecialEntry(
                "pack-random", pack="Gone"), "Medium")
        builder = self._builder(rows + [created])
        builder._preview_labels = [Mock(), Mock(), Mock()]
        builder._refresh_preview()
        lines = [label.configure.call_args.kwargs["text"]
                 for label in builder._preview_labels]
        self.assertIn("malformed entry", lines[0])
        self.assertIn("pack not in the library", lines[1])

    def test_details_dialog_leading_hash_refused(self):
        builder = self._builder()
        raw = {"translit": "", "scripter": "",
               "description": "#foo", "banner": "",
               "background": "", "lives": "", "meter": "",
               "gain": "", "repeat": False}
        details, error = builder._details_from_input(raw)
        self.assertIsNone(details)
        self.assertIn("Description cannot start with '#'", error)
        # A leading no-break space is stripped on storage,
        # so it cannot smuggle the '#' past the check.
        raw["description"] = "\u00a0#foo"
        details, error = builder._details_from_input(raw)
        self.assertIsNone(details)
        self.assertIn("Description cannot start with '#'", error)

    def test_restored_title_and_details_blocked_at_save(self):
        alpha = dict(_open_library()[0])
        builder = self._builder([alpha])
        builder._details = library_course.CourseDetails(
            description="#foo")
        mock_mb = Mock()
        with patch.object(course_builder, "messagebox", mock_mb):
            self.assertFalse(builder.validate("Mine"))
        self.assertIn(
            "Description cannot start with '#'",
            mock_mb.showerror.call_args[0][1])
        builder._details = library_course.CourseDetails()
        mock_mb = Mock()
        with patch.object(course_builder, "messagebox", mock_mb):
            self.assertFalse(builder.validate("#1 Hits"))
        self.assertIn(
            "start with '#'",
            mock_mb.showerror.call_args[0][1])
        # A no-break space before the '#' is stripped on
        # save, so the restored value blocks the same way.
        builder._details = library_course.CourseDetails(
            description="\u00a0#foo")
        mock_mb = Mock()
        with patch.object(course_builder, "messagebox", mock_mb):
            self.assertFalse(builder.validate("Mine"))
        self.assertIn(
            "Description cannot start with '#'",
            mock_mb.showerror.call_args[0][1])
        # Append never writes the details, so the same
        # restored value does not block append validation.
        mock_mb = Mock()
        mock_mb.askyesno.return_value = True
        with patch.object(course_builder, "messagebox", mock_mb):
            self.assertTrue(builder.validate(
                prompt_always=True, append=True))

    def test_backstop_refusal_writes_nothing(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "mine.crs"
            original = (b"#SONG:Pack/Alpha:Hard:;\n"
                        b"#COURSE:Title\\\n"
                        b"#SONG:Pack/Beta:Medium:;\n")
            path.write_bytes(original)
            builder = self._builder()
            self._open(builder, path)
            builder.entries = builder.entries[:1]
            # Stage 2 surfaces this difference for
            # confirmation instead of refusing it outright:
            # declining writes nothing.
            mock_mb = Mock()
            mock_mb.askyesno.return_value = False
            with patch.object(course_builder, "messagebox",
                              mock_mb):
                builder.save_course()
            self.assertEqual(path.read_bytes(), original)
            self.assertIn(
                "course title (#COURSE)",
                mock_mb.askyesno.call_args[0][1])

    def test_prospective_bytes_confirmed_are_bytes_written(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "mine.crs"
            original = (b"#COURSE:Mine;\n"
                        b"#SONG:Pack/Alpha:Hard:;\n"
                        b"#GAINSECONDS:30;\n"
                        b"#SONG:Pack/Beta:Medium:;\n")
            path.write_bytes(original)
            builder = self._builder()
            self._open(builder, path)
            builder.entries = list(reversed(builder.entries))
            prospective = builder._serialized_bytes(
                builder.title_var.get())
            # Declining the effect confirmation writes
            # nothing.
            mock_mb = Mock()
            mock_mb.askyesno.return_value = False
            with patch.object(course_builder, "messagebox",
                              mock_mb):
                builder.save_course()
            self.assertEqual(path.read_bytes(), original)
            # Confirming writes the prospective bytes exactly,
            # with no reserialization between confirmation
            # and write.
            mock_mb = Mock()
            mock_mb.askyesno.return_value = True
            with patch.object(course_builder, "messagebox",
                              mock_mb):
                builder.save_course()
            self.assertEqual(path.read_bytes(), prospective)


    def test_save_writes_prospective_bytes_not_reserialized(self):
        # Proposal 0043 section 4.5: confirmations are
        # computed against the prospective bytes and those
        # same bytes are written. Mutating the queue during
        # validation must not change what lands on disk --
        # a reserialize-after-confirmation implementation
        # would write the mutated queue instead.
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "mine.crs"
            original = (b"#COURSE:Mine;\n"
                        b"#SONG:Pack/Alpha:Hard:;\n"
                        b"#SONG:Pack/Beta:Medium:;\n")
            path.write_bytes(original)
            builder = self._builder()
            self._open(builder, path)
            builder.title_var.set("Renamed")
            builder._serialized_bytes("Renamed")

            def mutate_during_validate(title=None,
                                       prompt_always=False):
                builder.entries = list(
                    reversed(builder.entries))
                return True

            builder.validate = mutate_during_validate
            mock_mb = Mock()
            mock_mb.askyesno.return_value = True
            with patch.object(course_builder, "messagebox",
                              mock_mb):
                builder.save_course()
            # The backstop verifies the prospective bytes
            # against the queue as it now stands, so the
            # mutated queue refuses rather than writing
            # either version silently.
            self.assertEqual(path.read_bytes(), original)
            mock_mb.showerror.assert_called_once()


class ScannerFidelityStage2BuilderTests(unittest.TestCase):
    """Proposal 0043 stage 2 at the builder surface."""

    def _builder(self, entries=()):
        builder = make_builder(entries, _open_library())
        builder.title_var = _TitleVar()
        builder._confirmed_differences = ()
        return builder

    def _open(self, builder, path):
        mock_fd = Mock(askopenfilename=Mock(return_value=str(path)))
        mock_mb = Mock()
        mock_mb.askyesno.return_value = True
        with patch.object(course_builder, "filedialog", mock_fd), \
                patch.object(course_builder, "messagebox", mock_mb):
            builder.open_course()
        return mock_mb

    def _append(self, builder, path, answer):
        mock_fd = Mock(askopenfilename=Mock(return_value=str(path)))
        mock_mb = Mock()
        mock_mb.askyesno.return_value = answer
        with patch.object(course_builder, "filedialog", mock_fd), \
                patch.object(course_builder, "messagebox", mock_mb):
            builder.append_to_existing()
        return mock_mb

    def test_append_activation_confirm_and_decline(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "target.crs"
            original = (b"#COURSE:Target;\n#LIVES:4;\n"
                        b"#SONG:Pack/Alpha:Hard:;\n#LIVES\n")
            path.write_bytes(original)
            builder = self._builder([dict(_open_library()[0])])
            mock_mb = self._append(builder, path, False)
            self.assertEqual(path.read_bytes(), original)
            prompts = [call[0][1]
                       for call in mock_mb.askyesno.call_args_list]
            self.assertTrue(any(
                "reset lives to 0" in prompt
                and "Oni to Nonstop" in prompt
                for prompt in prompts))
            self._append(builder, path, True)
            self.assertEqual(
                path.read_bytes(),
                original + b"#SONG:Pack/Alpha:Hard:;\n")

    def test_append_writes_confirmed_candidate_not_rebuilt(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "target.crs"
            original = (b"#COURSE:Target;\n#LIVES:4;\n"
                        b"#SONG:Pack/Alpha:Hard:;\n#LIVES\n")
            path.write_bytes(original)
            builder = self._builder([dict(_open_library()[0])])
            mock_fd = Mock(
                askopenfilename=Mock(return_value=str(path)))
            mock_mb = Mock()

            def mutate_and_confirm(*_args, **_kwargs):
                builder.entries = [dict(_open_library()[1])]
                return True

            mock_mb.askyesno.side_effect = mutate_and_confirm
            with patch.object(course_builder, "filedialog",
                              mock_fd), \
                    patch.object(course_builder, "messagebox",
                                 mock_mb):
                builder.append_to_existing()
            # The confirmed candidate's addition (Alpha), not
            # a rebuild from the mutated queue (Beta).
            self.assertEqual(
                path.read_bytes(),
                original + b"#SONG:Pack/Alpha:Hard:;\n")

    def test_reorder_activation_confirm_and_decline(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "mine.crs"
            original = (b"#COURSE:Mine;\n"
                        b"#SONG:Pack/Alpha:Hard:;\n"
                        b"#SONG:Pack/Beta:Medium:; #SONGSELECT\n")
            path.write_bytes(original)
            builder = self._builder()
            self._open(builder, path)
            builder.entries = list(reversed(builder.entries))
            mock_mb = Mock()
            mock_mb.askyesno.return_value = False
            with patch.object(course_builder, "messagebox",
                              mock_mb):
                builder.save_course()
            self.assertEqual(path.read_bytes(), original)
            self.assertIn(
                "extra criteria entry",
                mock_mb.askyesno.call_args[0][1])
            mock_mb = Mock()
            mock_mb.askyesno.return_value = True
            with patch.object(course_builder, "messagebox",
                              mock_mb):
                builder.save_course()
            self.assertEqual(
                path.read_bytes(),
                b"#COURSE:Mine;\n"
                b"#SONG:Pack/Beta:Medium:; #SONGSELECT\n"
                b"#SONG:Pack/Alpha:Hard:;\n")

    def test_title_only_save_surfaces_prospective_comparison(self):
        # No known course file produces a differing
        # comparison through a title/details-only dialog
        # save, so inject one and test the gate directly
        # (Proposal 0043 section 6): it must prompt rather
        # than return behind the _entries_changed() early
        # return, and confirming stores the exact list.
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "mine.crs"
            path.write_bytes(
                b"#COURSE:Mine;\n#SONG:Pack/Alpha:Hard:;\n")
            builder = self._builder()
            self._open(builder, path)
            issue = library_course.QueueIssue(
                "effect", "confirm",
                "An extra criteria entry would appear.",
                (("extra", 2, "SONGSELECT", ()),))
            mock_mb = Mock()
            mock_mb.askyesno.return_value = True
            with patch.object(course_builder, "effect_warning",
                              return_value=issue) as warning, \
                    patch.object(course_builder, "messagebox",
                                 mock_mb):
                self.assertTrue(builder.validate("Renamed"))
            self.assertFalse(
                warning.call_args.kwargs["include_baseline"])
            self.assertEqual(
                builder._confirmed_differences, issue.confirmed)
            mock_mb = Mock()
            mock_mb.askyesno.return_value = False
            with patch.object(course_builder, "effect_warning",
                              return_value=issue), \
                    patch.object(course_builder, "messagebox",
                                 mock_mb):
                self.assertFalse(builder.validate("Renamed"))

    def test_duplicate_colon_less_criteria_classifies(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "mine.crs"
            path.write_bytes(
                b"#COURSE:Mine;\n#SONGSELECT //note\n"
                b"#SONG:Pack/Alpha:Hard:;\n")
            builder = self._builder()
            self._open(builder, path)
            self.assertEqual(
                builder.entries[0]["_course_entry"].classification,
                "criteria")
            builder.tree = Mock()
            builder.tree.get_children.return_value = ()
            builder.tree.selection.return_value = ("0",)
            builder.duplicate_entries()
            self.assertEqual(
                [row["_course_entry"].classification
                 for row in builder.entries],
                ["criteria", "criteria", "resolved"])

    def test_sole_colon_less_anchored_gain_append_asks(self):
        # A sole colon-less anchored gain (value 0, equal to
        # the default details) still asks before being left
        # unappended: the joined-output scan recognises it
        # by the entry '#' after it.
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "mine.crs"
            path.write_bytes(
                b"#COURSE:Mine;\n#GAINSECONDS\n"
                b"#SONG:Pack/Alpha:Hard:;\n")
            target = Path(directory) / "target.crs"
            target.write_bytes(
                b"#COURSE:Target;\n#SONG:Pack/Beta:Medium:;\n")
            builder = self._builder()
            self._open(builder, path)
            builder.entries = [dict(_open_library()[0])]
            mock_mb = self._append(builder, target, False)
            prompts = [call[0][0]
                       for call in mock_mb.askyesno.call_args_list]
            self.assertIn("Details will not be appended", prompts)
            self.assertEqual(
                target.read_bytes(),
                b"#COURSE:Target;\n#SONG:Pack/Beta:Medium:;\n")

    def test_confirmed_activation_rereads_queue(self):
        # PR #437 panel: after confirming an activation
        # and saving, the saved file is re-read into the
        # queue, so the activated entry is visible; moving
        # it back then keeps it a real entry instead of
        # silently making it inert again.
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "mine.crs"
            path.write_bytes(
                b"#COURSE:Mine;\n"
                b"#SONG:Pack/Alpha:Hard:;\n"
                b"#SONG:Pack/Beta:Medium:; #SONGSELECT\n")
            builder = self._builder()
            self._open(builder, path)
            builder.entries = list(reversed(builder.entries))
            mock_mb = Mock()
            mock_mb.askyesno.return_value = True
            with patch.object(course_builder, "messagebox",
                              mock_mb):
                builder.save_course()
            self.assertEqual(
                [row["_course_entry"].classification
                 for row in builder.entries],
                ["resolved", "criteria", "resolved"])
            # Move the criteria entry to the end and save
            # again: no prompt, and it stays an entry in
            # both the queue and the file.
            builder.entries = [builder.entries[0],
                               builder.entries[2],
                               builder.entries[1]]
            mock_mb = Mock()
            mock_mb.askyesno.return_value = False
            with patch.object(course_builder, "messagebox",
                              mock_mb):
                builder.save_course()
            mock_mb.askyesno.assert_not_called()
            self.assertEqual(
                [row["_course_entry"].classification
                 for row in builder.entries],
                ["resolved", "resolved", "criteria"])
            self.assertIn(b"#SONGSELECT", path.read_bytes())

    def test_unchanged_colon_less_save_byte_identical(self):
        # An unchanged save adds no ';' or anything else
        # (the Greptile P1 claim, verified false).
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "mine.crs"
            original = (b"#COURSE:Mine;\n#SONGSELECT\n"
                        b"#SONG:Pack/Alpha:Hard:;\n#LIVES\n"
                        b"#SONG:Pack/Beta:Medium:;\n")
            path.write_bytes(original)
            builder = self._builder()
            self._open(builder, path)
            mock_mb = Mock()
            mock_mb.askyesno.return_value = False
            with patch.object(course_builder, "messagebox",
                              mock_mb):
                builder.save_course()
            mock_mb.askyesno.assert_not_called()
            self.assertEqual(path.read_bytes(), original)

    def test_append_validate_ignores_open_document(self):
        # PR #437 panel: append validation must not prompt
        # about the open document's reading -- appending
        # does not write that file. A songless open course
        # ending in a bare #LIVES plus a queued chart
        # validates for append with no prompt, and the
        # append itself proceeds.
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "mine.crs"
            path.write_bytes(b"#COURSE:Src;\n#LIVES:4;\n#LIVES\n")
            builder = self._builder()
            self._open(builder, path)
            builder.entries = [dict(_open_library()[0])]
            mock_mb = Mock()
            mock_mb.askyesno.return_value = False
            with patch.object(course_builder, "messagebox",
                              mock_mb):
                self.assertTrue(builder.validate(
                    prompt_always=True, append=True))
            mock_mb.askyesno.assert_not_called()
            target = Path(directory) / "target.crs"
            target.write_bytes(
                b"#COURSE:Target;\n"
                b"#SONG:Pack/Beta:Medium:;\n")
            self._append(builder, target, True)
            self.assertEqual(
                target.read_bytes(),
                b"#COURSE:Target;\n"
                b"#SONG:Pack/Beta:Medium:;\n"
                b"#SONG:Pack/Alpha:Hard:;\n")

    def test_append_aborts_if_target_changed(self):
        # PR #437 panel: the candidate was confirmed
        # against the bytes read before the dialog; if
        # the target changes during confirmation, the
        # stale candidate must not be appended onto it.
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "target.crs"
            original = (b"#COURSE:Target;\n#LIVES:4;\n"
                        b"#SONG:Pack/Alpha:Hard:;\n#LIVES\n")
            path.write_bytes(original)
            changed = original + b"// edited meanwhile\n"
            builder = self._builder([dict(_open_library()[0])])
            mock_fd = Mock(
                askopenfilename=Mock(return_value=str(path)))
            mock_mb = Mock()

            def change_and_confirm(*_args, **_kwargs):
                path.write_bytes(changed)
                return True

            mock_mb.askyesno.side_effect = change_and_confirm
            with patch.object(course_builder, "filedialog",
                              mock_fd), \
                    patch.object(course_builder, "messagebox",
                                 mock_mb):
                builder.append_to_existing()
            self.assertEqual(path.read_bytes(), changed)
            warnings = [call[0][0] for call in
                        mock_mb.showwarning.call_args_list]
            self.assertIn("Course changed on disk", warnings)

    def test_append_final_check_and_write_share_one_handle(self):
        # PR #437 Revision 1 panel: the final changed-
        # target check and the append itself go through
        # one handle, so the path cannot resolve to a
        # different file between the comparison and the
        # write. A close-and-reopen implementation opens
        # the target three times (read, re-read, append)
        # and fails this pin.
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "target.crs"
            original = (b"#COURSE:Target;\n"
                        b"#SONG:Pack/Beta:Medium:;\n")
            path.write_bytes(original)
            builder = self._builder([dict(_open_library()[0])])
            mock_fd = Mock(
                askopenfilename=Mock(return_value=str(path)))
            mock_mb = Mock()
            mock_mb.askyesno.return_value = True
            modes = []
            real_open = open

            def recording_open(file, mode="r", *args, **kwargs):
                if str(file) == str(path):
                    modes.append(mode)
                return real_open(file, mode, *args, **kwargs)

            with patch.object(course_builder, "filedialog",
                              mock_fd), \
                    patch.object(course_builder, "messagebox",
                                 mock_mb), \
                    patch("builtins.open", recording_open):
                builder.append_to_existing()
            self.assertEqual(modes, ["rb", "r+b"])
            self.assertEqual(
                path.read_bytes(),
                original + b"#SONG:Pack/Alpha:Hard:;\n")

    def test_confirmed_activation_save_as_rereads_queue(self):
        # PR #437 Revision 1 panel: the confirmed-save
        # re-read also runs on the Save-as path, not
        # only on Save. The activated entry is visible
        # in the queue afterwards, the new path is
        # current, the original file is untouched, and
        # moving the entry and saving again keeps it a
        # real entry with no prompt.
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "mine.crs"
            original = (b"#COURSE:Mine;\n"
                        b"#SONG:Pack/Alpha:Hard:;\n"
                        b"#SONG:Pack/Beta:Medium:; #SONGSELECT\n")
            path.write_bytes(original)
            copy = Path(directory) / "copy.crs"
            builder = self._builder()
            self._open(builder, path)
            builder.entries = list(reversed(builder.entries))
            mock_fd = Mock(
                asksaveasfilename=Mock(
                    return_value=str(copy)))
            mock_mb = Mock()
            mock_mb.askyesno.return_value = True
            with patch.object(course_builder, "filedialog",
                              mock_fd), \
                    patch.object(course_builder, "messagebox",
                                 mock_mb):
                builder.save_as()
            self.assertEqual(path.read_bytes(), original)
            self.assertEqual(
                copy.read_bytes(),
                b"#COURSE:Mine;\n"
                b"#SONG:Pack/Beta:Medium:; #SONGSELECT\n"
                b"#SONG:Pack/Alpha:Hard:;\n")
            self.assertEqual(builder._current_path, str(copy))
            self.assertEqual(
                [row["_course_entry"].classification
                 for row in builder.entries],
                ["resolved", "criteria", "resolved"])
            builder.entries = [builder.entries[0],
                               builder.entries[2],
                               builder.entries[1]]
            mock_mb = Mock()
            mock_mb.askyesno.return_value = False
            with patch.object(course_builder, "messagebox",
                              mock_mb):
                builder.save_course()
            mock_mb.askyesno.assert_not_called()
            self.assertEqual(
                [row["_course_entry"].classification
                 for row in builder.entries],
                ["resolved", "resolved", "criteria"])
            self.assertIn(b"#SONGSELECT", copy.read_bytes())
            self.assertEqual(path.read_bytes(), original)
