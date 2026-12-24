"""Tests for the Manage courses dialog (Proposal 0040 stage 1).

The header wording is pinned headlessly; the list, Open, Refresh,
and "Set folder…" behaviour runs live under Tk and skips without
a display, so this file must be in the windows-ui CI job or those
tests run nowhere in CI — the workflow edit is the owner's manual
step, named in the implementation PR.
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
            "Rename, Duplicate, and Delete are not", text)
        self.assertIn("set explicitly in Data paths", text)

    def test_no_folder(self):
        text = CourseManagementDialog._header_text(None, None)
        self.assertIn("No courses folder was found", text)
        self.assertIn("Data paths", text)


class CourseManagementDialogLiveTests(unittest.TestCase):
    """Live Tk: list, Open, Refresh, and "Set folder…"."""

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
            "Rename, Duplicate, and Delete are not",
            dialog._header_var.get())
        self.assertTrue(
            dialog._buttons["Set folder…"].winfo_ismapped())
        # Once set explicitly, the same folder is an ordinary
        # chosen folder and the affordance goes away.
        self.provider_result[0] = (str(self.courses), "setting")
        dialog.refresh()
        self.root.update()
        self.assertNotIn(
            "not available yet", dialog._header_var.get())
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
        dialog._window.geometry("560x360+0+0")
        self.root.update_idletasks()
        self.root.update()
        window = dialog._window
        self.assertEqual(
            (window.winfo_width(), window.winfo_height()),
            (560, 360))
        for text in ("Open", "Refresh", "Close", "Set folder…"):
            self.assertTrue(
                dialog._buttons[text].winfo_ismapped(), text)
        for text, button in dialog._buttons.items():
            if not button.winfo_ismapped():
                continue
            self.assertGreaterEqual(
                button.winfo_width(), button.winfo_reqwidth(), text)
            self.assertLessEqual(
                button.winfo_rootx() - window.winfo_rootx()
                + button.winfo_width(), 560, text)
            self.assertLessEqual(
                button.winfo_rooty() - window.winfo_rooty()
                + button.winfo_height(), 360, text)
        right = 0
        for column in dialog._tree["columns"]:
            right += dialog._tree.column(column, "width")
            self.assertLessEqual(
                right, dialog._tree.winfo_width(), column)
        self.assertGreater(dialog._header_label.winfo_height(), 0)


if __name__ == "__main__":
    unittest.main()
