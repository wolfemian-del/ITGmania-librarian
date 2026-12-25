"""Tests for the courses-folder helpers (Proposal 0040 stage 1).

Headless: derivation and scanning are Tk-free and run on
temporary directory trees.
"""

import builtins
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from itgmania_library import library_course_management as management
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


if __name__ == "__main__":
    unittest.main()
