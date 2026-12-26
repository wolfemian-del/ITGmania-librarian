"""Tests for the courses-folder helpers (Proposal 0040).

Headless: derivation, scanning, and the stage 2 rename,
duplicate, and delete operations are Tk-free and run on
temporary directory trees.
"""

import builtins
import os
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from itgmania_library import library_course_management as management
from itgmania_library import library_recycle_bin as recycle_bin
from itgmania_library.library_course_management import (
    resolve_courses_dir,
    scan_courses,
)


def write_course(path, title, entries=1):
    lines = [f"#COURSE:{title};"]
    lines += ["#SONG:Pack/Song:Hard:;"] * entries
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


class ResolveCoursesDirTests(unittest.TestCase):
    """resolve_courses_dir: setting wins, then the user-data
    folder from the cache path, then the install folder."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.user_data = self.base / "user-data"
        self.cache_dir = self.user_data / "Cache" / "Songs"
        self.cache_dir.mkdir(parents=True)
        self.install_root = self.base / "install"
        self.install_root.mkdir()

    def test_explicit_setting_wins_over_both_derivations(self):
        (self.user_data / "Courses").mkdir()
        (self.install_root / "Courses").mkdir()
        chosen = self.base / "elsewhere"
        chosen.mkdir()
        self.assertEqual(
            resolve_courses_dir(
                str(chosen), str(self.cache_dir),
                str(self.install_root)),
            (str(chosen), "setting"))

    def test_missing_setting_is_returned_not_derived_over(self):
        (self.user_data / "Courses").mkdir()
        missing = self.base / "gone"
        self.assertEqual(
            resolve_courses_dir(
                str(missing), str(self.cache_dir),
                str(self.install_root)),
            (str(missing), "setting"))

    def test_cache_derivation_with_the_standard_tail(self):
        courses = self.user_data / "Courses"
        courses.mkdir()
        self.assertEqual(
            resolve_courses_dir("", str(self.cache_dir), None),
            (str(courses), "cache"))

    def test_cache_tail_is_case_insensitive(self):
        courses = self.user_data / "Courses"
        courses.mkdir()
        cache_dir = self.user_data / "cache" / "SONGS"
        self.assertEqual(
            resolve_courses_dir(None, str(cache_dir), None),
            (str(courses), "cache"))

    def test_cache_derivation_refused_without_the_tail(self):
        # A Courses folder two levels up must not be manufactured
        # from an arbitrary cache path.
        courses = self.user_data / "Courses"
        courses.mkdir()
        for cache_dir in (self.user_data / "Songs",
                          self.user_data / "Cache" / "Other",
                          self.user_data / "Other" / "Songs"):
            with self.subTest(cache_dir=cache_dir):
                self.assertEqual(
                    resolve_courses_dir(
                        "", str(cache_dir), None),
                    (None, None))

    def test_cache_candidate_must_exist(self):
        self.assertEqual(
            resolve_courses_dir("", str(self.cache_dir), None),
            (None, None))

    def test_install_derivation_with_a_provenance_root(self):
        courses = self.install_root / "Courses"
        courses.mkdir()
        self.assertEqual(
            resolve_courses_dir(
                "", str(self.cache_dir), str(self.install_root)),
            (str(courses), "install"))

    def test_no_install_root_no_install_derivation(self):
        (self.install_root / "Courses").mkdir()
        self.assertEqual(
            resolve_courses_dir("", "", None), (None, None))

    def test_user_data_preferred_over_install(self):
        user_courses = self.user_data / "Courses"
        user_courses.mkdir()
        (self.install_root / "Courses").mkdir()
        self.assertEqual(
            resolve_courses_dir(
                "", str(self.cache_dir), str(self.install_root)),
            (str(user_courses), "cache"))

    def test_nothing_found_returns_none_none(self):
        self.assertEqual(
            resolve_courses_dir("", "", ""), (None, None))
        self.assertEqual(
            resolve_courses_dir(None, None, None), (None, None))

    def test_blank_setting_derives(self):
        courses = self.user_data / "Courses"
        courses.mkdir()
        self.assertEqual(
            resolve_courses_dir(
                "   ", str(self.cache_dir), None),
            (str(courses), "cache"))


class ScanCoursesTests(unittest.TestCase):
    """scan_courses: root plus one group level, honest statuses."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "Courses"
        self.root.mkdir()

    def test_root_and_one_group_level_listed_deeper_excluded(self):
        write_course(self.root / "root.crs", "Root")
        write_course(self.root / "Group" / "grouped.crs", "Grouped")
        write_course(
            self.root / "Group" / "Deep" / "deep.crs", "Deep")
        scan = scan_courses(str(self.root))
        self.assertIsNone(scan.reason)
        self.assertEqual(
            [(course.group, course.filename)
             for course in scan.files],
            [("", "root.crs"), ("Group", "grouped.crs")])

    def test_extension_is_case_insensitive(self):
        write_course(self.root / "upper.CRS", "Upper")
        write_course(self.root / "mixed.CrS", "Mixed")
        (self.root / "not-a-course.txt").write_text(
            "#COURSE:Nope;\n", encoding="utf-8")
        scan = scan_courses(str(self.root))
        self.assertEqual(
            [course.filename for course in scan.files],
            ["mixed.CrS", "upper.CRS"])

    def test_sorting_group_then_title_then_filename(self):
        write_course(self.root / "b.crs", "beta")
        write_course(self.root / "a.crs", "Alpha")
        write_course(self.root / "z.crs", "alpha")
        write_course(self.root / "GroupB" / "x.crs", "Aardvark")
        write_course(self.root / "groupa" / "y.crs", "Zebra")
        scan = scan_courses(str(self.root))
        self.assertEqual(
            [(course.group, course.filename)
             for course in scan.files],
            [("", "a.crs"), ("", "z.crs"), ("", "b.crs"),
             ("groupa", "y.crs"), ("GroupB", "x.crs")])

    def test_title_and_entry_count(self):
        write_course(self.root / "mine.crs", "My Course", entries=3)
        scan = scan_courses(str(self.root))
        course = scan.files[0]
        self.assertEqual(course.title, "My Course")
        self.assertEqual(course.entry_count, 3)
        self.assertEqual(course.status, "ok")
        self.assertEqual(course.path, str(self.root / "mine.crs"))

    def test_blank_title_falls_back_to_filename_stem(self):
        write_course(self.root / "stem-name.crs", "  ")
        scan = scan_courses(str(self.root))
        self.assertEqual(scan.files[0].title, "stem-name")
        self.assertEqual(scan.files[0].status, "ok")

    def test_not_a_course_listed_with_status(self):
        (self.root / "notes.crs").write_text(
            "just some notes\n", encoding="utf-8")
        scan = scan_courses(str(self.root))
        course = scan.files[0]
        self.assertEqual(course.status, "not-a-course")
        self.assertEqual(course.title, "notes.crs")
        self.assertIsNone(course.entry_count)

    def test_non_utf8_listed_with_status(self):
        (self.root / "legacy.crs").write_bytes(
            b"#COURSE:Caf\xe9;\n#SONG:Pack/Song:Hard:;\n")
        scan = scan_courses(str(self.root))
        course = scan.files[0]
        self.assertEqual(course.status, "not-utf8")
        self.assertEqual(course.title, "legacy.crs")
        self.assertIsNone(course.entry_count)

    def test_unreadable_file_listed_with_status(self):
        write_course(self.root / "locked.crs", "Locked")
        write_course(self.root / "open.crs", "Open")
        real_open = builtins.open

        def guarded_open(path, *args, **kwargs):
            if str(path).endswith("locked.crs"):
                raise PermissionError("denied")
            return real_open(path, *args, **kwargs)

        with mock.patch.object(builtins, "open", guarded_open):
            scan = scan_courses(str(self.root))
        by_name = {course.filename: course
                   for course in scan.files}
        self.assertEqual(by_name["locked.crs"].status, "unreadable")
        self.assertEqual(by_name["locked.crs"].title, "locked.crs")
        self.assertIsNone(by_name["locked.crs"].entry_count)
        self.assertEqual(by_name["open.crs"].status, "ok")

    def test_missing_root_reports_a_reason(self):
        scan = scan_courses(str(self.root / "gone"))
        self.assertEqual(scan.files, ())
        self.assertIn("does not exist", scan.reason)

    def test_non_directory_root_reports_a_reason(self):
        a_file = self.root / "a-file"
        a_file.write_text("x", encoding="utf-8")
        scan = scan_courses(str(a_file))
        self.assertEqual(scan.files, ())
        self.assertIn("not a folder", scan.reason)

    def test_unreadable_group_skipped_rest_still_listed(self):
        write_course(self.root / "root.crs", "Root")
        write_course(self.root / "Locked" / "hidden.crs", "Hidden")
        write_course(self.root / "Open" / "shown.crs", "Shown")
        real_scandir = os.scandir

        def guarded_scandir(path):
            if str(path).endswith("Locked"):
                raise PermissionError("denied")
            return real_scandir(path)

        with mock.patch.object(
                management.os, "scandir", guarded_scandir):
            scan = scan_courses(str(self.root))
        self.assertEqual(
            [course.filename for course in scan.files],
            ["root.crs", "shown.crs"])
        self.assertEqual(scan.skipped_groups, ("Locked",))
        self.assertIsNone(scan.reason)

    def test_empty_folder_scans_empty_without_reason(self):
        scan = scan_courses(str(self.root))
        self.assertEqual(scan.files, ())
        self.assertIsNone(scan.reason)
        self.assertEqual(scan.skipped_groups, ())


class Revision1PanelTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)

    def test_inaccessible_candidate_does_not_raise(self):
        cache = self.base / "Cache" / "Songs"
        cache.mkdir(parents=True)
        with mock.patch.object(
                Path, "is_dir",
                side_effect=PermissionError("denied")):
            self.assertEqual(
                resolve_courses_dir("", str(cache), None),
                (None, None))

    def test_inaccessible_root_reports_unreadable(self):
        with mock.patch.object(
                management.os, "stat",
                side_effect=PermissionError("denied")):
            scan = scan_courses(str(self.base))
        self.assertIn("could not be read", scan.reason)

    def test_game_hidden_files_and_groups_not_listed(self):
        write_course(self.base / "x.crs", "X")
        write_course(self.base / "ignore-x.crs", "Marker")
        write_course(self.base / "._y.crs", "Fork")
        write_course(self.base / "keep.crs", "Keep")
        write_course(self.base / "._Group" / "g.crs", "G")
        write_course(self.base / "GroupCVS" / "a.crs", "A")
        write_course(self.base / "Group.svn" / "b.crs", "B")
        write_course(self.base / "Group.hg" / "d.crs", "D")
        write_course(self.base / "Other.HG" / "e.crs", "E")
        expected = ["._y.crs", "g.crs", "keep.crs"]
        if not (self.base / "Group.SVN").exists():
            # .SVN is kept (case-exact). Where Group.SVN already
            # exists it is the same folder as Group.svn — a
            # case-insensitive volume (Windows, default macOS) —
            # so the two cannot coexist there.
            write_course(self.base / "Group.SVN" / "c.crs", "C")
            expected.append("c.crs")
        names = sorted(c.filename for c in scan_courses(
            str(self.base)).files)
        # ._* kept; .svn case-exact; .hg/.HG hidden.
        self.assertEqual(names, sorted(expected))

    @unittest.skipIf(os.name == "nt",
                     "Windows collapses trailing-space names")
    def test_trailing_space_folder_name_preserved(self):
        spaced = self.base / "Courses "
        spaced.mkdir()
        self.assertEqual(
            resolve_courses_dir(str(spaced), None, None),
            (str(spaced), "setting"))
        with mock.patch.object(management.os, "name", "nt"):
            self.assertEqual(
                resolve_courses_dir(str(spaced), None, None),
                (str(spaced).strip(), "setting"))


class CourseOperationTests(unittest.TestCase):
    """Proposal 0040 stage 2: rename/duplicate/delete in the
    Tk-free module, boundary revalidated before mutating."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "Courses"
        self.root.mkdir()

    def test_rename_keeps_extension_spelling_and_bytes(self):
        path = write_course(self.root / "mine.CRS", "Mine")
        before = path.read_bytes()
        new = management.rename_course(
            str(self.root), str(path), "yours")
        self.assertEqual(new, str(self.root / "yours.CRS"))
        self.assertFalse(path.exists())
        self.assertEqual(Path(new).read_bytes(), before)

    def test_rename_in_group_folder(self):
        path = write_course(
            self.root / "Group" / "mine.crs", "Mine")
        new = management.rename_course(
            str(self.root), str(path), "yours")
        self.assertEqual(
            new, str(self.root / "Group" / "yours.crs"))

    def test_rename_validation_table(self):
        path = write_course(self.root / "mine.crs", "Mine")
        bad = ["", "   ", "a<b", "a>b", "a:b", 'a"b', "a/b",
               "a\\b", "a|b", "a?b", "a*b", "a\tb", "name.",
               "name ", "CON", "con.old", "PRN", "AUX", "NUL",
               "COM1", "lpt9.txt", "._hidden", "ignore-mine",
               "IGNORE-mine", "COM\u00b9", "LPT\u00b2",
               "COM0", "LPT0", "NUL .old", "conin$"]
        for stem in bad:
            with self.subTest(stem=stem):
                with self.assertRaises(
                        management.CourseManagementError):
                    management.rename_course(
                        str(self.root), str(path), stem)
        self.assertTrue(path.exists())

    def test_rename_collision_refused_bytes_unchanged(self):
        path = write_course(self.root / "mine.crs", "Mine")
        other = write_course(self.root / "yours.crs", "Yours")
        before = other.read_bytes()
        with self.assertRaises(management.CourseManagementError):
            management.rename_course(
                str(self.root), str(path), "yours")
        self.assertTrue(path.exists())
        self.assertEqual(other.read_bytes(), before)

    @unittest.skipIf(os.name == "nt",
                     "POSIX link primitive")
    def test_rename_collision_created_after_validation(self):
        # The destination appears between the pre-check and the
        # primitive; os.link must refuse and keep its bytes.
        path = write_course(self.root / "mine.crs", "Mine")
        destination = self.root / "yours.crs"
        real_link = os.link

        def racing_link(source, dest):
            Path(dest).write_bytes(b"racer")
            return real_link(source, dest)

        with mock.patch.object(
                management.os, "link", racing_link):
            with self.assertRaises(
                    management.CourseManagementError):
                management.rename_course(
                    str(self.root), str(path), "yours")
        self.assertTrue(path.exists())
        self.assertEqual(destination.read_bytes(), b"racer")

    def test_case_only_rename_changes_spelling(self):
        path = write_course(self.root / "mine.crs", "Mine")
        new = management.rename_course(
            str(self.root), str(path), "Mine")
        self.assertEqual(new, str(self.root / "Mine.crs"))
        names = [entry.name for entry in os.scandir(self.root)]
        self.assertEqual(names, ["Mine.crs"])

    def test_rename_same_name_is_a_no_op(self):
        path = write_course(self.root / "mine.crs", "Mine")
        self.assertEqual(
            management.rename_course(
                str(self.root), str(path), "mine"),
            str(path))
        self.assertTrue(path.exists())

    def test_vanished_source_reported(self):
        path = write_course(self.root / "mine.crs", "Mine")
        path.unlink()
        for operation in (
                lambda: management.rename_course(
                    str(self.root), str(path), "yours"),
                lambda: management.duplicate_course(
                    str(self.root), str(path)),
                lambda: management.delete_course(
                    str(self.root), str(path))):
            with self.assertRaises(
                    management.CourseManagementError) as caught:
                operation()
            self.assertIn("no longer exists", str(caught.exception))

    def test_outside_and_deep_targets_refused(self):
        outside = write_course(
            Path(self.tmp.name) / "outside.crs", "Outside")
        deep = write_course(
            self.root / "Group" / "Deep" / "deep.crs", "Deep")
        not_course = self.root / "notes.txt"
        not_course.write_text("x", encoding="utf-8")
        for target in (outside, deep, not_course,
                       self.root / ".." / "outside.crs"):
            with self.subTest(target=target):
                with self.assertRaises(
                        management.CourseManagementError):
                    management.duplicate_course(
                        str(self.root), str(target))

    def test_duplicate_naming_sequence_and_bytes(self):
        path = write_course(self.root / "mine.crs", "Mine", 3)
        first = management.duplicate_course(
            str(self.root), str(path))
        second = management.duplicate_course(
            str(self.root), str(path))
        self.assertEqual(
            first, str(self.root / "mine (copy).crs"))
        self.assertEqual(
            second, str(self.root / "mine (copy 2).crs"))
        self.assertEqual(
            Path(first).read_bytes(), path.read_bytes())
        self.assertEqual(
            Path(second).read_bytes(), path.read_bytes())

    def test_duplicate_in_group_stays_in_group(self):
        path = write_course(
            self.root / "Group" / "mine.crs", "Mine")
        new = management.duplicate_course(
            str(self.root), str(path))
        self.assertEqual(
            new, str(self.root / "Group" / "mine (copy).crs"))

    def test_delete_sends_exactly_the_selected_file(self):
        path = write_course(self.root / "mine.crs", "Mine")
        other = write_course(self.root / "other.crs", "Other")
        sent = []

        def fake_recycle(target):
            sent.append(target)
            Path(target).unlink()
            return recycle_bin.RecycleResult(
                "recycled", False, 0, True, False, False)

        with mock.patch.object(
                management.library_recycle_bin, "recycle_delete",
                fake_recycle), \
                mock.patch.object(
                    management, "_load_send2trash",
                    return_value=lambda target: (
                        sent.append(target),
                        Path(target).unlink())):
            outcome = management.delete_course(
                str(self.root), str(path))
        self.assertEqual(outcome, "recycled")
        self.assertEqual(sent, [str(path)])
        self.assertTrue(other.exists())

    def test_delete_permanent_outcome_returned_not_success(self):
        path = write_course(self.root / "mine.crs", "Mine")
        result = recycle_bin.RecycleResult(
            "permanently-deleted", False, 0, False, False, False)
        with mock.patch.object(management.os, "name", "nt"), \
                mock.patch.object(
                    management.library_recycle_bin,
                    "recycle_delete", return_value=result):
            outcome = management.delete_course(
                str(self.root), str(path))
        self.assertEqual(outcome, "permanently-deleted")

    def test_delete_refused_outcome_raises_its_wording(self):
        path = write_course(self.root / "mine.crs", "Mine")
        result = recycle_bin.RecycleResult(
            "refused", True, None, False, None, True)
        with mock.patch.object(management.os, "name", "nt"), \
                mock.patch.object(
                    management.library_recycle_bin,
                    "recycle_delete", return_value=result):
            with self.assertRaises(
                    management.CourseManagementError) as caught:
                management.delete_course(
                    str(self.root), str(path))
        self.assertIn("was not deleted", str(caught.exception))
        self.assertTrue(path.exists())
    def test_delete_failure_reports_and_never_unlinks(self):
        path = write_course(self.root / "mine.crs", "Mine")

        def failing_trash(target):
            raise OSError("no recycle bin on this volume")

        failed = recycle_bin.RecycleResult(
            "failed", False, None, False, None, True)
        with mock.patch.object(
                management.library_recycle_bin, "recycle_delete",
                return_value=failed), \
                mock.patch.object(
                    management, "_load_send2trash",
                    return_value=failing_trash), \
                mock.patch.object(os, "unlink") as unlink, \
                mock.patch.object(os, "remove") as remove:
            with self.assertRaises(
                    management.CourseManagementError) as caught:
                management.delete_course(
                    str(self.root), str(path))
        self.assertIn("Could not delete mine.crs",
                      str(caught.exception))
        self.assertIn("still there", str(caught.exception))
        unlink.assert_not_called()
        remove.assert_not_called()
        self.assertTrue(path.exists())
    def test_delete_unavailable_when_backend_missing(self):
        # pywin32 missing on Windows: Delete refuses with the
        # reason, and send2trash is never reached there.
        path = write_course(self.root / "mine.crs", "Mine")
        with mock.patch.object(management.os, "name", "nt"), \
                mock.patch.object(
                    management.library_recycle_bin,
                    "unavailable_reason",
                    return_value="no pywin32"), \
                mock.patch.object(
                    management.library_recycle_bin,
                    "recycle_delete",
                    side_effect=recycle_bin.RecycleUnavailable(
                        "no pywin32")):
            reason = management.trash_unavailable_reason()
            with self.assertRaises(
                    management.CourseManagementError):
                management.delete_course(
                    str(self.root), str(path))
        self.assertIn("Delete is unavailable", reason)
        self.assertIn("pywin32", reason)
        self.assertTrue(path.exists())

    @unittest.skipIf(os.name == "nt",
                     "symlink creation needs privilege there")
    def test_symlinked_file_and_group_refused_but_listed(self):
        real = write_course(
            Path(self.tmp.name) / "real.crs", "Real")
        link = self.root / "link.crs"
        link.symlink_to(real)
        outside_group = Path(self.tmp.name) / "OutsideGroup"
        write_course(outside_group / "grouped.crs", "Grouped")
        (self.root / "LinkedGroup").symlink_to(
            outside_group, target_is_directory=True)
        grouped = self.root / "LinkedGroup" / "grouped.crs"
        names = [course.filename for course in scan_courses(
            str(self.root)).files]
        self.assertIn("link.crs", names)
        self.assertIn("grouped.crs", names)
        for target in (link, grouped):
            for operation in (
                    lambda t=target: management.rename_course(
                        str(self.root), str(t), "yours"),
                    lambda t=target: management.duplicate_course(
                        str(self.root), str(t)),
                    lambda t=target: management.delete_course(
                        str(self.root), str(t))):
                with self.assertRaises(
                        management.CourseManagementError):
                    operation()
        self.assertTrue(real.exists())
        self.assertTrue(
            (outside_group / "grouped.crs").exists())

    @unittest.skipIf(os.name == "nt",
                     "symlink creation needs privilege there")
    def test_group_linked_to_sibling_or_root_refused(self):
        write_course(self.root / "Sibling" / "a.crs", "A")
        (self.root / "Alias").symlink_to(
            self.root / "Sibling", target_is_directory=True)
        write_course(self.root / "root.crs", "Root")
        (self.root / "RootAlias").symlink_to(
            self.root, target_is_directory=True)
        for target in (self.root / "Alias" / "a.crs",
                       self.root / "RootAlias" / "root.crs"):
            with self.subTest(target=target):
                with self.assertRaises(
                        management.CourseManagementError):
                    management.duplicate_course(
                        str(self.root), str(target))

    @unittest.skipIf(os.name == "nt",
                     "symlink creation needs privilege there")
    def test_symlinked_root_allowed(self):
        path = write_course(self.root / "mine.crs", "Mine")
        linked_root = Path(self.tmp.name) / "LinkedCourses"
        linked_root.symlink_to(
            self.root, target_is_directory=True)
        new = management.rename_course(
            str(linked_root), str(linked_root / "mine.crs"),
            "yours")
        self.assertTrue(Path(new).exists())
        self.assertFalse(path.exists())

    @unittest.skipIf(os.name == "nt",
                     "symlink creation needs privilege there")
    def test_group_loop_refused_through_symlinked_root(self):
        # Courses/Loop -> Courses, with the root itself set
        # through a link: renaming Loop/mine.crs would rename
        # the root copy, which section 4.3 refuses, however
        # the path is spelled.
        path = write_course(self.root / "mine.crs", "Mine")
        (self.root / "Loop").symlink_to(
            self.root, target_is_directory=True)
        linked_root = Path(self.tmp.name) / "LinkedCourses"
        linked_root.symlink_to(
            self.root, target_is_directory=True)
        scan = scan_courses(str(linked_root))
        listed = [course.path for course in scan.files
                  if course.group == "Loop"]
        self.assertEqual(
            listed, [str(linked_root / "Loop" / "mine.crs")])
        for target in (listed[0],
                       str(self.root / "Loop" / "mine.crs")):
            with self.subTest(target=target):
                with self.assertRaises(
                        management.CourseManagementError):
                    management.rename_course(
                        str(linked_root), target, "yours")
        self.assertTrue(path.exists())
        self.assertFalse((self.root / "yours.crs").exists())

    def test_redirected_group_refused_by_containment(self):
        # A junction lstats as a plain directory, so only the
        # realpath containment formula refuses it; simulate the
        # redirect where no junction can be made.
        path = write_course(
            self.root / "Group" / "mine.crs", "Mine")
        real_realpath = os.path.realpath

        def redirected(candidate):
            if str(candidate).endswith("Group"):
                return str(self.root / "Elsewhere")
            return real_realpath(candidate)

        with mock.patch.object(
                management.os.path, "realpath", redirected):
            with self.assertRaises(
                    management.CourseManagementError):
                management.duplicate_course(
                    str(self.root), str(path))
        self.assertFalse(
            (self.root / "Group" / "mine (copy).crs").exists())

    def test_root_relative_parts_at_filesystem_root(self):
        # A courses folder at the filesystem root: the
        # prefix is the separator itself, not separator
        # plus one more character of the filename.
        parts, spelled = management._root_relative_parts(
            os.sep, os.sep + "mine.crs")
        self.assertEqual(parts, ["mine.crs"])
        self.assertTrue(spelled)
        # A drive root keeps its separator too: without
        # the guard the prefix gains a second separator
        # and the textual match misses.
        drive_root = "C:" + os.sep
        parts, spelled = management._root_relative_parts(
            drive_root, drive_root + "mine.crs")
        self.assertEqual(parts, ["mine.crs"])
        self.assertTrue(spelled)

    def test_redirected_group_refused_root_spelling_rewritten(
            self):
        # Browse stores forward slashes on Windows, so the
        # configured root's spelling differs from the listed
        # paths Path(root) produces; the boundary must apply
        # the same rewrite or the realpath fallback names the
        # junction's target group and containment passes.
        # "/." is the portable spelling Path rewrites away.
        path = write_course(
            self.root / "Group" / "mine.crs", "Mine")
        write_course(self.root / "Sibling" / "mine.crs", "Sib")
        real_realpath = os.path.realpath
        for target in (self.root / "Sibling", self.root):
            def redirected(candidate, target=target):
                if str(candidate).endswith("Group"):
                    return str(target)
                return real_realpath(candidate)

            with self.subTest(target=target), mock.patch.object(
                    management.os.path, "realpath", redirected):
                with self.assertRaises(
                        management.CourseManagementError):
                    management.rename_course(
                        str(self.root) + os.sep + ".",
                        str(path), "yours")
            self.assertTrue(path.exists())
            self.assertFalse(
                (self.root / "Group" / "yours.crs").exists())

    @unittest.skipUnless(os.name == "nt", "Windows junction")
    def test_junctioned_group_refused(self):
        import subprocess
        outside = Path(self.tmp.name) / "OutsideGroup"
        write_course(outside / "grouped.crs", "Grouped")
        junction = self.root / "JunctionGroup"
        subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(junction),
             str(outside)],
            check=True, capture_output=True)
        with self.assertRaises(management.CourseManagementError):
            management.duplicate_course(
                str(self.root),
                str(junction / "grouped.crs"))
        self.assertTrue((outside / "grouped.crs").exists())

    @unittest.skipUnless(os.name == "nt", "Windows rename")
    def test_rename_collision_created_after_validation_windows(
            self):
        # The destination appears after the pre-check;
        # os.rename itself must refuse and keep its bytes.
        path = write_course(self.root / "mine.crs", "Mine")
        other = write_course(self.root / "yours.crs", "Yours")
        before = other.read_bytes()
        with mock.patch.object(
                management.os.path, "lexists",
                return_value=False):
            with self.assertRaises(
                    management.CourseManagementError):
                management.rename_course(
                    str(self.root), str(path), "yours")
        self.assertTrue(path.exists())
        self.assertEqual(other.read_bytes(), before)

    def test_rename_into_ignore_marker_refused(self):
        path = write_course(self.root / "mine.crs", "Mine")
        (self.root / "ignore-yours.crs").write_text(
            "marker", encoding="utf-8")
        with self.assertRaises(management.CourseManagementError):
            management.rename_course(
                str(self.root), str(path), "yours")
        self.assertTrue(path.exists())
        self.assertFalse((self.root / "yours.crs").exists())

    def test_duplicate_skips_ignore_marker_name(self):
        path = write_course(self.root / "mine.crs", "Mine")
        (self.root / "ignore-mine (copy).crs").write_text(
            "marker", encoding="utf-8")
        new = management.duplicate_course(
            str(self.root), str(path))
        self.assertEqual(
            new, str(self.root / "mine (copy 2).crs"))

    def test_case_variant_collision_refused(self):
        # On a case-sensitive folder Mine.crs is a different
        # course from mine.crs and must not be replaced; on a
        # case-insensitive one the two cannot coexist.
        path = write_course(self.root / "mine.crs", "Mine")
        other = write_course(self.root / "Mine.crs", "Other")
        names = [entry.name for entry in os.scandir(self.root)]
        if len(names) < 2:
            self.skipTest("case-insensitive volume")
        before = other.read_bytes()
        with self.assertRaises(management.CourseManagementError):
            management.rename_course(
                str(self.root), str(path), "Mine")
        self.assertEqual(other.read_bytes(), before)
        self.assertTrue(path.exists())

    def test_case_only_rename_on_case_insensitive_volume(self):
        # Simulate default macOS/Windows volumes: the new
        # spelling already resolves to the same file, so it
        # is a spelling change, not a collision.
        path = write_course(self.root / "mine.crs", "Mine")
        renamed = []
        with mock.patch.object(
                management.os.path, "lexists",
                return_value=True), \
                mock.patch.object(
                    management.os.path, "samefile",
                    return_value=True), \
                mock.patch.object(
                    management.os, "rename",
                    lambda src, dst: renamed.append((src, dst))):
            new = management.rename_course(
                str(self.root), str(path), "Mine")
        self.assertEqual(new, str(self.root / "Mine.crs"))
        self.assertEqual(
            renamed, [(str(path), str(self.root / "Mine.crs"))])

    def test_case_variant_hard_link_refused(self):
        # Both spellings are real entries (one file, two
        # names) on a case-sensitive volume; that is a
        # collision, not a spelling change.
        path = write_course(self.root / "mine.crs", "Mine")
        alias = self.root / "Mine.crs"
        if alias.exists():
            # The other spelling already resolves to this
            # file; linking it would raise FileExistsError
            # before any skip could run (windows-ui).
            self.skipTest("case-insensitive volume")
        os.link(path, alias)
        with self.assertRaises(management.CourseManagementError):
            management.rename_course(
                str(self.root), str(path), "Mine")
        self.assertTrue(path.exists())
        self.assertTrue(alias.exists())

    @unittest.skipIf(os.name == "nt",
                     "symlink creation needs privilege there")
    def test_root_through_link_and_dotdot_agrees_with_scan(self):
        # base/link -> other/child, so base/link/../Courses is
        # other/Courses to the OS; textual ".." removal would
        # name base/Courses, a different folder whose
        # same-named file must not be touched.
        base = Path(self.tmp.name) / "base"
        other = Path(self.tmp.name) / "other"
        listed = write_course(
            other / "Courses" / "mine.crs", "Listed")
        decoy = write_course(
            base / "Courses" / "mine.crs", "Decoy")
        (other / "child").mkdir(parents=True)
        base.mkdir(parents=True, exist_ok=True)
        (base / "link").symlink_to(
            other / "child", target_is_directory=True)
        spelled_root = str(base / "link" / ".." / "Courses")
        scan = scan_courses(spelled_root)
        # Listed and returned paths keep the configured
        # spelling; only containment resolves it.
        self.assertEqual(
            [course.path for course in scan.files],
            [os.path.join(spelled_root, "mine.crs")])
        new = management.rename_course(
            spelled_root, scan.files[0].path, "yours")
        self.assertEqual(
            new, os.path.join(spelled_root, "yours.crs"))
        self.assertTrue(Path(new).exists())
        self.assertFalse(listed.exists())
        self.assertTrue(decoy.exists())


class RecycleOutcomeTests(unittest.TestCase):
    """Proposal 0040 section 4.3 outcome table, stubbed sink."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "mine.crs"
        self.path.write_bytes(b"course")

    def run_delete(self, stub, **kwargs):
        return recycle_bin.recycle_delete(
            str(self.path), _operation=stub, **kwargs)

    def test_recycled_row(self):
        def stub(sink, path):
            sink.PreDeleteItem(0x80, None)
            sink.PostDeleteItem(0x80, None, 0, object())
            Path(path).unlink()
            return False
        result = self.run_delete(stub)
        self.assertEqual(result.outcome, "recycled")

    def test_recycled_evidence_but_file_present_is_failed(self):
        def stub(sink, path):
            sink.PostDeleteItem(0x80, None, 0, object())
            return False
        self.assertEqual(self.run_delete(stub).outcome, "failed")

    def test_veto_refuses_and_records(self):
        def stub(sink, path):
            sink.PreDeleteItem(0, None)
            return False
        result = self.run_delete(stub)
        self.assertEqual(result.outcome, "refused")
        self.assertTrue(result.vetoed)
        self.assertTrue(self.path.exists())

    def test_sink_veto_raises_not_just_records(self):
        # Returning an error code is the send2trash bug: the
        # veto must raise so pywin32 turns it into a failure.
        sink = recycle_bin._RecycleSink()
        with self.assertRaises(RuntimeError):
            sink.PreDeleteItem(0, None)
        self.assertTrue(sink.vetoed)
        sink.PreDeleteItem(0x80, None)

    def test_veto_then_perform_error_still_refused(self):
        def stub(sink, path):
            try:
                sink.PreDeleteItem(0, None)
            except RuntimeError:
                raise OSError("PerformOperations failed")
            return False
        self.assertEqual(self.run_delete(stub).outcome, "refused")

    def test_veto_but_file_gone_is_no_confirmed_result(self):
        def stub(sink, path):
            try:
                sink.PreDeleteItem(0, None)
            except RuntimeError:
                Path(path).unlink()
                raise
            return False
        self.assertEqual(
            self.run_delete(stub).outcome,
            "no-confirmed-result")

    def test_permanent_row(self):
        def stub(sink, path):
            sink.PreDeleteItem(0x282, None)
            sink.PostDeleteItem(0x282, None, 0x270008, None)
            Path(path).unlink()
            return False
        self.assertEqual(
            self.run_delete(stub).outcome,
            "permanently-deleted")

    def test_permissive_sink_reports_permanent(self):
        def stub(sink, path):
            sink.PreDeleteItem(0, None)
            sink.PostDeleteItem(0, None, 0, None)
            Path(path).unlink()
            return False
        result = self.run_delete(stub, _veto=False)
        self.assertEqual(
            result.outcome, "permanently-deleted")
        self.assertFalse(result.vetoed)

    def test_gone_without_confirmation_rows(self):
        cases = {
            "no callback": lambda sink, path: False,
            "failed hrDelete": lambda sink, path: (
                sink.PostDeleteItem(0, None, -2147467259, None),
                False)[1],
            "aborted": lambda sink, path: (
                sink.PostDeleteItem(0x80, None, 0, object()),
                True)[1],
            "unknown abort": lambda sink, path: (
                sink.PostDeleteItem(0, None, 0, None), None)[1],
            "unknown abort, recycled item": lambda sink, path: (
                sink.PostDeleteItem(0x80, None, 0, object()),
                None)[1],
        }
        for name, behaviour in cases.items():
            with self.subTest(case=name):
                self.path.write_bytes(b"course")

                def stub(sink, path, behaviour=behaviour):
                    aborted = behaviour(sink, path)
                    Path(path).unlink()
                    return aborted
                self.assertEqual(
                    self.run_delete(stub).outcome,
                    "no-confirmed-result")

    def test_present_without_confirmation_is_failed(self):
        cases = {
            "no callback": lambda sink, path: False,
            "failed hrDelete": lambda sink, path: (
                sink.PostDeleteItem(0, None, -2147467259, None),
                False)[1],
            "aborted": lambda sink, path: True,
        }
        for name, behaviour in cases.items():
            with self.subTest(case=name):
                self.assertEqual(
                    self.run_delete(behaviour).outcome, "failed")
                self.assertTrue(self.path.exists())

    def test_error_before_perform(self):
        def failing(sink, path):
            raise OSError("setup failed")
        self.assertEqual(
            self.run_delete(failing).outcome, "failed")

        def failing_gone(sink, path):
            Path(path).unlink()
            raise OSError("setup failed")
        self.assertEqual(
            self.run_delete(failing_gone).outcome,
            "no-confirmed-result")

    def test_unknown_existence_is_failed_not_gone(self):
        def stub(sink, path):
            sink.PostDeleteItem(0x80, None, 0, object())
            return False
        with mock.patch.object(
                recycle_bin, "_file_exists", return_value=None):
            result = self.run_delete(stub)
        self.assertEqual(result.outcome, "failed")
        message = recycle_bin.delete_outcome_message(
            result.outcome, "mine.crs", result.exists)
        self.assertIn("could not be told", message)

    def test_windows_operation_wraps_sink_in_policy(self):
        # Cross _windows_operation itself with fake pywin32
        # modules whose gateway looks up _InvokeEx_, as the
        # real one does: the plain sink has none, so passing
        # it unwrapped fails every callback on Windows
        # (PR #418 Revision 1). The flags and the parsing
        # name's intact ".." are pinned on the same run.
        calls = {}

        class ComError(Exception):
            pass

        class Policy:
            def __init__(self, sink):
                self.sink = sink

            def _InvokeEx_(self, name, *args):
                return getattr(self.sink, name)(*args)

        class FileOp:
            def SetOperationFlags(self, flags):
                calls["flags"] = flags

            def DeleteItem(self, item, wrapped):
                calls["item"] = item
                calls["wrapped"] = wrapped

            def PerformOperations(self):
                gateway = calls["wrapped"]
                gateway._InvokeEx_("StartOperations")
                gateway._InvokeEx_("PreDeleteItem", 0x80, None)
                gateway._InvokeEx_(
                    "PostDeleteItem", 0x80, None, 0, object())
                gateway._InvokeEx_("FinishOperations", 0)
                Path(calls["parsing_name"]).unlink()

            def GetAnyOperationsAborted(self):
                return False

        def wrap_object(obj, iid):
            if not hasattr(obj, "_InvokeEx_"):
                raise AttributeError("_InvokeEx_")
            calls["iid"] = iid
            return obj

        def parsing_name(name, _bind, iid):
            calls["parsing_name"] = name
            return ("item", name)

        pythoncom = types.SimpleNamespace(
            CLSCTX_ALL=23, CoInitialize=lambda: None,
            CoUninitialize=lambda: None,
            CoCreateInstance=lambda *args: FileOp(),
            WrapObject=wrap_object)
        pywintypes = types.SimpleNamespace(com_error=ComError)
        shell = types.SimpleNamespace(
            CLSID_FileOperation="clsid",
            IID_IFileOperation="iid-op",
            IID_IFileOperationProgressSink="iid-sink",
            IID_IShellItem="iid-item",
            SHCreateItemFromParsingName=parsing_name)
        shellcon = types.SimpleNamespace(
            FOF_NOCONFIRMATION=0x10, FOF_NOERRORUI=0x400,
            FOF_SILENT=0x4, FOFX_EARLYFAILURE=0x100000)
        policy = types.SimpleNamespace(DefaultPolicy=Policy)
        spelled = os.path.join(
            self.tmp.name, "link", "..", "mine.crs")
        Path(self.tmp.name, "link").mkdir()
        Path(self.tmp.name, "mine.crs").write_bytes(b"course")
        with mock.patch.object(
                recycle_bin, "_load_pywin32",
                return_value=(pythoncom, pywintypes, shell,
                              shellcon, policy)):
            result = recycle_bin.recycle_delete(spelled)
        self.assertEqual(result.outcome, "recycled")
        self.assertEqual(calls["iid"], "iid-sink")
        self.assertEqual(
            calls["flags"],
            0x10 | 0x400 | 0x4 | 0x100000
            | recycle_bin._FOFX_RECYCLEONDELETE
            | recycle_bin._FOFX_ADDUNDORECORD)
        self.assertEqual(calls["parsing_name"], spelled)

    def test_outcome_wordings(self):
        cases = [
            ("recycled", False,
             "Sent mine.crs to the Recycle Bin."),
            ("refused", True, "was not deleted"),
            ("permanently-deleted", False,
             "deleted permanently"),
            ("no-confirmed-result", False, "no longer there"),
            ("failed", True, "still there"),
        ]
        for outcome, exists, fragment in cases:
            with self.subTest(outcome=outcome):
                self.assertIn(
                    fragment,
                    recycle_bin.delete_outcome_message(
                        outcome, "mine.crs", exists))


@unittest.skipUnless(os.name == "nt", "Windows recycle pin")
class WindowsRecyclePinTests(unittest.TestCase):
    """Proposal 0040 section 6: the strict Windows pin.

    Runs in windows-ui through this file. The UNC control
    fails, never skips, if the share is unreachable.
    """

    def test_pywin32_loads_recycles_local_refuses_unc(self):
        self.assertIsNone(management.trash_unavailable_reason())
        with tempfile.TemporaryDirectory() as tmp:
            local = Path(tmp) / "throwaway.crs"
            local.write_bytes(b"local")
            result = recycle_bin.recycle_delete(str(local))
            self.assertEqual(result.outcome, "recycled")
            self.assertTrue(result.recycled_item)
            self.assertFalse(local.exists())

            drive, rest = os.path.splitdrive(tmp)
            if not drive.endswith(":"):
                self.fail(f"no drive letter for {tmp}")
            unc_dir = "\\\\localhost\\" + drive[0] + "$" + rest
            refused = Path(unc_dir) / "refused.crs"
            # Writing through the share is the reachability
            # check: an unreachable share errors here, which
            # fails the test rather than skipping it.
            refused.write_bytes(b"refused-bytes")
            try:
                result = recycle_bin.recycle_delete(
                    str(refused))
                self.assertEqual(result.outcome, "refused")
                self.assertTrue(result.vetoed)
                self.assertEqual(
                    refused.read_bytes(), b"refused-bytes")
            finally:
                if refused.exists():
                    refused.unlink()

            permissive = Path(unc_dir) / "permissive.crs"
            permissive.write_bytes(b"permissive")
            result = recycle_bin.recycle_delete(
                str(permissive), _veto=False)
            self.assertEqual(
                result.outcome, "permanently-deleted")
            self.assertFalse(permissive.exists())

if __name__ == "__main__":
    unittest.main()
