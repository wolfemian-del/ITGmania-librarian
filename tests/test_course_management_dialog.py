"""Tests for the Manage courses dialog (Proposal 0040).

The header and confirmation wording is pinned headlessly; the
list, Open, Rename, Duplicate, Delete, Refresh, and
"Set folder…" behaviour runs live under Tk and skips without a
display, so this file is in the windows-ui CI job (added by the
owner, since the app bot has no Workflows permission) or those
tests would run nowhere in CI.
"""

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from itgmania_library import course_management_dialog as dialog_module
from itgmania_library import library_course_management as management
from itgmania_library import theme
from itgmania_library.course_management_dialog import (
    CourseManagementDialog,
)
from itgmania_library.library_course_management import (
    CourseFile,
    delete_confirmation as _delete_confirmation,
    rename_confirmation as _rename_confirmation,
)
from tests.test_library_course_management import write_course


class HeaderTextTests(unittest.TestCase):
    """The header names the folder and its source, and says the
    list is that folder only."""

    def test_setting_source(self):
        text = CourseManagementDialog._header_text(
            "/courses", "setting")
        self.assertIn("Courses folder: /courses", text)
        self.assertIn("set in Data paths", text)
        self.assertIn("that folder only", text)

    def test_cache_source(self):
        text = CourseManagementDialog._header_text(
            "/courses", "cache")
        self.assertIn("from your Cache / Songs path", text)
        self.assertIn("that folder only", text)

    def test_install_source_says_mutations_are_off(self):
        text = CourseManagementDialog._header_text(
            "/courses", "install")
        self.assertIn("install folder", text)
        self.assertIn("that folder only", text)
        self.assertIn(
            "Rename, Duplicate, and Delete are off", text)
        self.assertIn("set explicitly in Data paths", text)

    def test_no_folder(self):
        text = CourseManagementDialog._header_text(None, None)
        self.assertIn("No courses folder was found", text)
        self.assertIn("Data paths", text)


class DialogLiveBase:
    """Shared live-Tk setup for the dialog test classes."""

    def setUp(self):
        if dialog_module.tk is None:
            self.skipTest("Tkinter is not installed")
        try:
            self.root = dialog_module.tk.Tk()
        except dialog_module.tk.TclError:
            self.skipTest("No display available for Tk")
        self.addCleanup(self.root.destroy)
        style = dialog_module.ttk.Style(self.root)
        style.configure(
            "Treeview", rowheight=theme.TABLE_ROW_HEIGHT,
            font=theme.FONT_BODY)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.courses = Path(self.tmp.name) / "Courses"
        self.courses.mkdir()
        self.provider_result = [(str(self.courses), "cache")]
        self.opened = []
        self.data_paths_opened = []
        self.current = [None]
        self.renamed = []

    def make_dialog(self, with_data_paths=True):
        tk = dialog_module.tk

        def factory(parent, text, command, primary=False):
            return tk.Button(
                parent, text=text, command=command,
                bg=theme.ACCENT_BG if primary else theme.BG_BUTTON,
                fg=theme.TEXT_ON_ACCENT, relief="flat",
                padx=theme.BUTTON_PADX, pady=theme.BUTTON_PADY,
                font=theme.FONT_BODY_BOLD, cursor="hand2")

        dialog = CourseManagementDialog(
            parent=self.root, button_factory=factory, dpi_scale=1.0,
            courses_dir_provider=lambda: self.provider_result[0],
            open_course=self.opened.append,
            current_path=lambda: self.current[0],
            on_renamed=lambda old, new: self.renamed.append(
                (old, new)),
            open_data_paths=(lambda: self.data_paths_opened.append(
                dialog._window is None))
            if with_data_paths else None)
        return dialog

    def open_dialog(self, with_data_paths=True):
        dialog = self.make_dialog(with_data_paths)
        dialog.open()
        self.root.update_idletasks()
        self.root.update()
        return dialog

    def rows(self, dialog):
        return [dialog._tree.item(iid, "values")
                for iid in dialog._tree.get_children()]

class CourseManagementDialogLiveTests(
        DialogLiveBase, unittest.TestCase):
    """Live Tk: list, Open, Refresh, and "Set folder…"."""

    def test_list_shows_title_group_file_and_entries(self):
        write_course(self.courses / "root.crs", "Root Course", 2)
        write_course(
            self.courses / "Group" / "grouped.crs", "Grouped", 1)
        (self.courses / "broken.crs").write_text(
            "notes\n", encoding="utf-8")
        dialog = self.open_dialog()
        self.assertEqual(self.rows(dialog), [
            ("broken.crs (not a course)", "", "broken.crs", "—"),
            ("Root Course", "", "root.crs", "2"),
            ("Grouped", "Group", "grouped.crs", "1"),
        ])
        self.assertIn("3 courses", dialog._status_var.get())
        self.assertIn(
            "from your Cache / Songs path",
            dialog._header_var.get())
        # No selection: Open is disabled, Set folder… not offered
        # for a cache-derived folder.
        self.assertEqual(
            str(dialog._buttons["Open"].cget("state")), "disabled")
        self.assertFalse(
            dialog._buttons["Set folder…"].winfo_ismapped())

    def test_double_click_heading_does_not_open(self):
        write_course(self.courses / "mine.crs", "Mine")
        dialog = self.open_dialog()
        dialog._tree.selection_set("0")
        self.root.update()
        event = type("E", (), {"y": 5})()
        self.assertTrue(dialog._tree.bind("<Double-Button-1>"))
        dialog._open_double_clicked(event)
        self.assertEqual(self.opened, [])
        self.assertTrue(dialog._window.winfo_exists())

    def test_open_closes_first_then_hands_over_the_path(self):
        path = write_course(self.courses / "mine.crs", "Mine")
        dialog = self.open_dialog()
        dialog._tree.selection_set("0")
        self.root.update()
        self.assertEqual(
            str(dialog._buttons["Open"].cget("state")), "normal")
        window_at_open = []
        dialog._open_course = lambda handed: window_at_open.append(
            (handed, dialog._window))
        dialog._buttons["Open"].invoke()
        self.root.update()
        self.assertEqual(window_at_open, [(str(path), None)])

    def test_refresh_picks_up_a_file_added_after_open(self):
        write_course(self.courses / "first.crs", "First")
        dialog = self.open_dialog()
        dialog._tree.selection_set("0")
        write_course(self.courses / "second.crs", "Second")
        dialog._buttons["Refresh"].invoke()
        self.root.update()
        self.assertEqual(
            [row[2] for row in self.rows(dialog)],
            ["first.crs", "second.crs"])
        # The selection stays on the same file across the refresh.
        self.assertEqual(
            dialog._selected_path(),
            str(self.courses / "first.crs"))

    def test_no_folder_offers_set_folder_closing_first(self):
        self.provider_result[0] = (None, None)
        dialog = self.open_dialog()
        self.assertIn(
            "No courses folder was found",
            dialog._header_var.get())
        self.assertEqual(self.rows(dialog), [])
        self.assertTrue(
            dialog._buttons["Set folder…"].winfo_ismapped())
        dialog._buttons["Set folder…"].invoke()
        self.root.update()
        # Data paths opened only after Manage courses closed.
        self.assertEqual(self.data_paths_opened, [True])
        self.assertIsNone(dialog._window)

    def test_no_folder_without_the_callback_offers_nothing(self):
        self.provider_result[0] = (None, None)
        dialog = self.open_dialog(with_data_paths=False)
        self.assertIn(
            "No courses folder was found",
            dialog._header_var.get())
        self.assertFalse(
            dialog._buttons["Set folder…"].winfo_ismapped())

    def test_install_derived_offers_set_folder(self):
        write_course(self.courses / "bundled.crs", "Bundled")
        self.provider_result[0] = (str(self.courses), "install")
        dialog = self.open_dialog()
        self.assertIn(
            "Rename, Duplicate, and Delete are off",
            dialog._header_var.get())
        self.assertTrue(
            dialog._buttons["Set folder…"].winfo_ismapped())
        # Once set explicitly, the same folder is an ordinary
        # chosen folder and the affordance goes away.
        self.provider_result[0] = (str(self.courses), "setting")
        dialog.refresh()
        self.root.update()
        self.assertNotIn(
            "are off", dialog._header_var.get())
        self.assertFalse(
            dialog._buttons["Set folder…"].winfo_ismapped())

    def test_missing_chosen_folder_reports_the_reason(self):
        missing = str(self.courses / "gone")
        self.provider_result[0] = (missing, "setting")
        dialog = self.open_dialog()
        self.assertEqual(self.rows(dialog), [])
        self.assertIn("does not exist", dialog._status_var.get())
        self.assertEqual(
            str(dialog._buttons["Open"].cget("state")), "disabled")
        self.assertTrue(
            dialog._buttons["Set folder…"].winfo_ismapped())

    def test_unreadable_group_and_file_are_distinguished(self):
        (self.courses / "broken.crs").write_text(
            "notes\n", encoding="utf-8")
        write_course(
            self.courses / "Locked" / "hidden.crs", "Hidden")
        real_scandir = os.scandir

        def guarded_scandir(path):
            if str(path).endswith("Locked"):
                raise PermissionError("denied")
            return real_scandir(path)

        with mock.patch.object(
                management.os, "scandir", guarded_scandir):
            dialog = self.open_dialog()
        # The broken file is a row with its status; the unreadable
        # group is named in the status line, not as a row.
        self.assertEqual(self.rows(dialog), [
            ("broken.crs (not a course)", "", "broken.crs", "—")])
        self.assertIn(
            "Could not read group folder(s): Locked.",
            dialog._status_var.get())

    def test_everything_fits_at_the_minimum_size_live(self):
        write_course(
            self.courses / "a-course-with-a-long-name.crs",
            "A Course With A Long Title")
        self.provider_result[0] = (str(self.courses), "install")
        dialog = self.open_dialog()
        dialog._window.geometry("680x360+0+0")
        self.root.update_idletasks()
        self.root.update()
        window = dialog._window
        self.assertEqual(
            (window.winfo_width(), window.winfo_height()),
            (680, 360))
        for text in ("Open", "Rename…", "Duplicate", "Delete…",
                     "Refresh", "Close", "Set folder…"):
            self.assertTrue(
                dialog._buttons[text].winfo_ismapped(), text)
        for text, button in dialog._buttons.items():
            if not button.winfo_ismapped():
                continue
            self.assertGreaterEqual(
                button.winfo_width(), button.winfo_reqwidth(), text)
            self.assertLessEqual(
                button.winfo_rootx() - window.winfo_rootx()
                + button.winfo_width(), 680, text)
            self.assertLessEqual(
                button.winfo_rooty() - window.winfo_rooty()
                + button.winfo_height(), 360, text)
        right = 0
        for column in dialog._tree["columns"]:
            right += dialog._tree.column(column, "width")
            self.assertLessEqual(
                right, dialog._tree.winfo_width(), column)
        self.assertGreater(dialog._header_label.winfo_height(), 0)


def course_file(path, filename):
    return CourseFile(path, "", filename, filename, 1, "ok")


class ConfirmationTextTests(unittest.TestCase):
    """Proposal 0040 §4.4/§6: the score consequence wording."""

    def setUp(self):
        self.mine = course_file("/Courses/Stamina.crs",
                                "Stamina.crs")

    def test_delete_states_score_consequence_and_path(self):
        text = _delete_confirmation(self.mine, [self.mine])
        self.assertIn("/Courses/Stamina.crs", text)
        self.assertIn("Recycle Bin", text)
        self.assertIn("filed under the file's path", text)
        self.assertIn("later file given the old name", text)
        self.assertNotIn("can be lost", text)

    def test_delete_names_suffix_neighbour(self):
        neighbour = course_file("/Courses/Hard Stamina.crs",
                                "Hard Stamina.crs")
        text = _delete_confirmation(
            self.mine, [self.mine, neighbour])
        self.assertIn("Hard Stamina.crs is also listed", text)
        self.assertIn(
            "one of the two score lists for the same "
            "difficulty can be lost", text)

    def test_rename_suffix_new_name_may_carry_scores(self):
        text = _rename_confirmation(
            self.mine, "Best Stamina.crs", [self.mine])
        self.assertIn("may carry over", text)
        self.assertNotIn("no longer show", text)

    def test_rename_other_new_name_no_carry_over_claim(self):
        text = _rename_confirmation(
            self.mine, "Endurance.crs", [self.mine])
        self.assertIn("no longer show", text)
        self.assertNotIn("carry over", text)

    def test_case_only_rename_no_score_warning_at_all(self):
        neighbour = course_file("/Courses/Hard Stamina.crs",
                                "Hard Stamina.crs")
        text = _rename_confirmation(
            self.mine, "stamina.crs", [self.mine, neighbour])
        self.assertNotIn("scores", text)
        self.assertNotIn("Hard Stamina", text)


class CourseManagementOperationLiveTests(
        DialogLiveBase, unittest.TestCase):
    """Live Tk: Rename/Duplicate/Delete and their refusals."""

    def setUp(self):
        super().setUp()
        # The sandbox may not have send2trash installed; the
        # missing-backend state has its own test below.
        patcher = mock.patch.object(
            dialog_module, "trash_unavailable_reason",
            return_value=None)
        patcher.start()
        self.addCleanup(patcher.stop)

    def select(self, dialog, filename):
        for iid in dialog._tree.get_children():
            if dialog._tree.item(iid, "values")[2] == filename:
                dialog._tree.selection_set(iid)
                self.root.update()
                return
        self.fail(f"{filename} not listed")

    def test_rename_flow_updates_list_and_status(self):
        path = write_course(self.courses / "mine.crs", "Mine")
        dialog = self.open_dialog()
        self.select(dialog, "mine.crs")
        self.assertEqual(
            str(dialog._buttons["Rename…"].cget("state")),
            "normal")
        dialog._prompt_new_stem = lambda course: "yours"
        with mock.patch.object(
                dialog_module.messagebox, "askyesno",
                return_value=True) as confirm:
            dialog._buttons["Rename…"].invoke()
        self.root.update()
        self.assertIn("filed under the file's path",
                      confirm.call_args.args[1])
        self.assertFalse(path.exists())
        self.assertTrue((self.courses / "yours.crs").exists())
        self.assertEqual(
            dialog._selected_path(),
            str(self.courses / "yours.crs"))
        self.assertIn("Renamed to yours.crs",
                      dialog._status_var.get())
        self.assertIn("Reload Songs/Courses",
                      dialog._status_var.get())
        self.assertEqual(self.renamed, [])

    def test_rename_declined_writes_nothing(self):
        path = write_course(self.courses / "mine.crs", "Mine")
        dialog = self.open_dialog()
        self.select(dialog, "mine.crs")
        dialog._prompt_new_stem = lambda course: "yours"
        with mock.patch.object(
                dialog_module.messagebox, "askyesno",
                return_value=False):
            dialog._buttons["Rename…"].invoke()
        self.assertTrue(path.exists())
        self.assertFalse((self.courses / "yours.crs").exists())

    def test_rename_open_course_reports_through_callback(self):
        path = write_course(self.courses / "mine.crs", "Mine")
        self.current[0] = str(path)
        dialog = self.open_dialog()
        self.select(dialog, "mine.crs")
        dialog._prompt_new_stem = lambda course: "yours"
        with mock.patch.object(
                dialog_module.messagebox, "askyesno",
                return_value=True):
            dialog._buttons["Rename…"].invoke()
        self.assertEqual(
            self.renamed,
            [(str(path), str(self.courses / "yours.crs"))])

    def test_duplicate_flow_and_open_course_note(self):
        path = write_course(self.courses / "mine.crs", "Mine")
        self.current[0] = str(path)
        dialog = self.open_dialog()
        self.select(dialog, "mine.crs")
        dialog._buttons["Duplicate"].invoke()
        self.root.update()
        copy = self.courses / "mine (copy).crs"
        self.assertEqual(copy.read_bytes(), path.read_bytes())
        self.assertEqual(dialog._selected_path(), str(copy))
        self.assertIn("saved file, not unsaved edits",
                      dialog._status_var.get())
        self.assertIn("Reload Songs/Courses",
                      dialog._status_var.get())

    def test_delete_flow_trashes_exactly_the_selected(self):
        path = write_course(self.courses / "mine.crs", "Mine")
        other = write_course(self.courses / "other.crs", "Other")
        dialog = self.open_dialog()
        self.select(dialog, "mine.crs")
        trashed = []

        def fake_trash(root, target):
            trashed.append((root, target))
            Path(target).unlink()
            return "recycled"

        with mock.patch.object(
                dialog_module, "delete_course", fake_trash), \
                mock.patch.object(
                    dialog_module.messagebox, "askyesno",
                    return_value=True) as confirm:
            dialog._buttons["Delete…"].invoke()
        self.root.update()
        self.assertIn(str(path), confirm.call_args.args[1])
        self.assertEqual(
            trashed, [(str(self.courses), str(path))])
        self.assertTrue(other.exists())
        self.assertIsNone(dialog._selected_path())
        self.assertIn("Recycle Bin", dialog._status_var.get())

    def test_delete_declined_writes_nothing(self):
        path = write_course(self.courses / "mine.crs", "Mine")
        dialog = self.open_dialog()
        self.select(dialog, "mine.crs")
        with mock.patch.object(
                dialog_module, "delete_course") as delete, \
                mock.patch.object(
                    dialog_module.messagebox, "askyesno",
                    return_value=False):
            dialog._buttons["Delete…"].invoke()
        delete.assert_not_called()
        self.assertTrue(path.exists())

    def test_delete_open_course_refused(self):
        path = write_course(self.courses / "mine.crs", "Mine")
        self.current[0] = str(path)
        dialog = self.open_dialog()
        self.select(dialog, "mine.crs")
        with mock.patch.object(
                dialog_module, "delete_course") as delete, \
                mock.patch.object(
                    dialog_module.messagebox, "askyesno",
                    return_value=False), \
                mock.patch.object(
                    dialog_module.messagebox, "showwarning"
                ) as warning:
            dialog._buttons["Delete…"].invoke()
        delete.assert_not_called()
        self.assertIn("Close it first",
                      warning.call_args.args[1])
        self.assertTrue(path.exists())

    @unittest.skipIf(os.name == "nt",
                     "symlink creation needs privilege there")
    def test_delete_open_course_through_symlinked_root(self):
        path = write_course(self.courses / "mine.crs", "Mine")
        linked = Path(self.tmp.name) / "LinkedCourses"
        linked.symlink_to(self.courses, target_is_directory=True)
        self.provider_result[0] = (str(linked), "setting")
        self.current[0] = str(path)
        dialog = self.open_dialog()
        self.select(dialog, "mine.crs")
        # The listed path keeps the linked root's spelling
        # while the builder holds the real one, so a text
        # comparison in place of samefile would miss it.
        self.assertEqual(
            dialog._selected_path(), str(linked / "mine.crs"))
        # Answering Yes matters: with No, delete would not be
        # called even if the open-course check were broken.
        with mock.patch.object(
                dialog_module, "delete_course") as delete, \
                mock.patch.object(
                    dialog_module.messagebox, "askyesno",
                    return_value=True), \
                mock.patch.object(
                    dialog_module.messagebox, "showwarning"
                ) as warning:
            dialog._buttons["Delete…"].invoke()
        delete.assert_not_called()
        self.assertIn("Close it first",
                      warning.call_args.args[1])
        self.assertTrue(path.exists())

    def test_hard_link_alias_is_not_the_open_course(self):
        path = write_course(self.courses / "mine.crs", "Mine")
        alias = self.courses / "alias.crs"
        os.link(path, alias)
        self.current[0] = str(path)
        dialog = self.open_dialog()
        self.select(dialog, "alias.crs")
        dialog._prompt_new_stem = lambda course: "renamed"
        with mock.patch.object(
                dialog_module.messagebox, "askyesno",
                return_value=True):
            dialog._buttons["Rename…"].invoke()
        self.root.update()
        # The builder still points at mine.crs; only the alias
        # name moved.
        self.assertEqual(self.renamed, [])
        self.assertTrue(path.exists())
        self.assertTrue(
            (self.courses / "renamed.crs").exists())
        self.select(dialog, "renamed.crs")
        with mock.patch.object(
                dialog_module, "delete_course",
                return_value="recycled") as delete, \
                mock.patch.object(
                    dialog_module.messagebox, "askyesno",
                    return_value=True), \
                mock.patch.object(
                    dialog_module.messagebox, "showwarning"
                ) as warning:
            dialog._buttons["Delete…"].invoke()
        delete.assert_called_once()
        warning.assert_not_called()

    def test_delete_permanent_outcome_reported_as_itself(self):
        path = write_course(self.courses / "mine.crs", "Mine")
        dialog = self.open_dialog()
        self.select(dialog, "mine.crs")
        with mock.patch.object(
                dialog_module, "delete_course",
                return_value="permanently-deleted"), \
                mock.patch.object(
                    dialog_module.messagebox, "askyesno",
                    return_value=True):
            dialog._buttons["Delete…"].invoke()
        self.root.update()
        self.assertIn("deleted permanently",
                      dialog._status_var.get())
        self.assertNotIn("Sent mine.crs to the Recycle Bin",
                         dialog._status_var.get())

    def test_rename_typed_extension_not_doubled(self):
        write_course(self.courses / "mine.crs", "Mine")
        dialog = self.open_dialog()
        self.select(dialog, "mine.crs")
        dialog._prompt_new_stem = lambda course: "yours.crs"
        with mock.patch.object(
                dialog_module.messagebox, "askyesno",
                return_value=True):
            dialog._buttons["Rename…"].invoke()
        self.root.update()
        self.assertTrue((self.courses / "yours.crs").exists())
        self.assertFalse(
            (self.courses / "yours.crs.crs").exists())

    def test_refresh_selects_exact_case_variant(self):
        write_course(self.courses / "Mine.crs", "Aardvark")
        lower = write_course(self.courses / "mine.crs", "Zebra")
        names = [entry.name
                 for entry in os.scandir(self.courses)]
        if len(names) < 2:
            self.skipTest("case-insensitive volume")
        dialog = self.open_dialog()
        dialog.refresh(select_path=str(lower))
        self.root.update()
        self.assertEqual(dialog._selected_path(), str(lower))

    def test_close_manager_during_rename_prompt(self):
        path = write_course(self.courses / "mine.crs", "Mine")
        dialog = self.open_dialog()
        self.select(dialog, "mine.crs")
        course = dialog._selected_course()
        self.root.after(50, dialog.close)
        result = dialog._prompt_new_stem(course)
        self.root.update()
        self.assertIsNone(result)
        self.assertIsNone(dialog._window)
        self.assertTrue(path.exists())

    def test_install_derived_mutations_disabled_and_refused(self):
        path = write_course(self.courses / "bundled.crs", "B")
        self.provider_result[0] = (str(self.courses), "install")
        dialog = self.open_dialog()
        self.select(dialog, "bundled.crs")
        for text in ("Rename…", "Duplicate", "Delete…"):
            self.assertEqual(
                str(dialog._buttons[text].cget("state")),
                "disabled", text)
        dialog._prompt_new_stem = lambda course: "yours"
        dialog._rename_selected()
        dialog._duplicate_selected()
        dialog._delete_selected()
        self.assertTrue(path.exists())
        self.assertFalse(
            (self.courses / "bundled (copy).crs").exists())
        self.assertIn("are off", dialog._status_var.get())
        # Set explicitly, the same folder becomes mutable.
        self.provider_result[0] = (str(self.courses), "setting")
        dialog.refresh()
        self.root.update()
        self.select(dialog, "bundled.crs")
        self.assertEqual(
            str(dialog._buttons["Rename…"].cget("state")),
            "normal")

    def test_delete_disabled_with_reason_when_trash_missing(self):
        write_course(self.courses / "mine.crs", "Mine")
        with mock.patch.object(
                dialog_module, "trash_unavailable_reason",
                return_value="Delete is unavailable: no backend."):
            dialog = self.open_dialog()
            self.select(dialog, "mine.crs")
            self.assertEqual(
                str(dialog._buttons["Delete…"].cget("state")),
                "disabled")
            self.assertIn("Delete is unavailable",
                          dialog._status_var.get())
            self.assertEqual(
                str(dialog._buttons["Rename…"].cget("state")),
                "normal")


if __name__ == "__main__":
    unittest.main()
