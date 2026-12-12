"""Tests for the Packages archive seam (Proposal 0033)."""

import os
import tempfile
import unittest
import warnings
import zipfile
from pathlib import Path
from unittest import mock

from itgmania_library import library_archives as archives


def _make_archive(path, entries):
    """A zip at path from (name, data) or (ZipInfo, data) entries."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as bundle:
        for name, data in entries:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                bundle.writestr(name, data)
    return path


def _patch_central_flags(path, record, bits):
    """Set flag bits on one central-directory record in place."""
    data = bytearray(path.read_bytes())
    offset = 0
    for _ in range(record + 1):
        offset = data.index(b"PK\x01\x02", offset)
        if _ < record:
            offset += 4
    data[offset + 8] |= bits
    path.write_bytes(bytes(data))


def _patch_name_bytes(path, placeholder, raw):
    """Replace a placeholder entry name with raw name bytes."""
    assert len(placeholder) == len(raw)
    data = path.read_bytes().replace(placeholder, raw)
    path.write_bytes(data)


class ArchiveTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.packages = self.base / "Packages"
        self.packages.mkdir()

    def listing(self, dir_parts=(), packages_dirs=None):
        seam = archives.PackageArchives(
            packages_dirs if packages_dirs is not None
            else [self.packages])
        return {entry.name: entry for entry in seam.listing(dir_parts)}


class DiscoveryTests(ArchiveTestCase):
    def test_recursive_discovery_and_suffix_case(self):
        _make_archive(self.packages / "a.ZIP", [("x.png", b"x")])
        _make_archive(self.packages / "sub" / "b.SMZIP",
                      [("y.png", b"x")])
        (self.packages / "notes.txt").write_text("not an archive")
        found = archives.find_package_archives([self.packages])
        self.assertEqual({path.name for path in found},
                         {"a.ZIP", "b.SMZIP"})

    def test_a_directory_named_zip_is_walked_not_collected(self):
        _make_archive(self.packages / "something.zip" / "inner.zip",
                      [("x.png", b"x")])
        found = archives.find_package_archives([self.packages])
        self.assertEqual([path.name for path in found], ["inner.zip"])

    def test_missing_packages_dir_is_absence(self):
        self.assertEqual(
            archives.find_package_archives([self.base / "nope"]), ())

    def test_a_linked_packages_root_is_walked(self):
        real = self.base / "real-packages"
        _make_archive(real / "a.zip", [("x.png", b"x")])
        link = self.base / "link-packages"
        try:
            link.symlink_to(real, target_is_directory=True)
        except OSError:
            self.skipTest("symlinks unavailable")
        self.assertEqual(
            [path.name for path in
             archives.find_package_archives([link])], ["a.zip"])

    def test_a_link_cycle_below_the_root_is_guarded(self):
        _make_archive(self.packages / "a.zip", [("x.png", b"x")])
        try:
            (self.packages / "loop").symlink_to(
                self.packages, target_is_directory=True)
        except OSError:
            self.skipTest("symlinks unavailable")
        self.assertEqual(
            [path.name for path in
             archives.find_package_archives([self.packages])],
            ["a.zip"])

    def test_a_link_below_the_root_is_followed(self):
        elsewhere = self.base / "elsewhere"
        _make_archive(elsewhere / "a.zip", [("x.png", b"x")])
        try:
            (self.packages / "ext").symlink_to(
                elsewhere, target_is_directory=True)
        except OSError:
            self.skipTest("symlinks unavailable")
        self.assertEqual(
            [path.name for path in
             archives.find_package_archives([self.packages])],
            ["a.zip"])

    def test_two_links_to_one_folder_both_list(self):
        # Cycle-only guard: alias and real are separate virtual
        # paths, so both list, and the first root's real/foo.zip
        # shadows the second root's copy of that relative path.
        _make_archive(self.packages / "real" / "foo.zip",
                      [("x.png", b"x")])
        other = self.base / "other-packages"
        _make_archive(other / "real" / "foo.zip",
                      [("y.png", b"x")])
        try:
            (self.packages / "alias").symlink_to(
                self.packages / "real", target_is_directory=True)
        except OSError:
            self.skipTest("symlinks unavailable")
        found = archives.find_package_archives(
            [self.packages, other])
        self.assertEqual(
            set(found),
            {self.packages / "alias" / "foo.zip",
             self.packages / "real" / "foo.zip"})

    def test_an_unreadable_directory_is_skipped(self):
        _make_archive(self.packages / "a.zip", [("x.png", b"x")])
        locked = self.packages / "locked"
        _make_archive(locked / "b.zip", [("y.png", b"x")])
        real_scandir = os.scandir

        def guarded(path):
            if Path(path) == locked:
                raise PermissionError("locked")
            return real_scandir(path)

        with mock.patch.object(archives.os, "scandir", guarded):
            found = archives.find_package_archives([self.packages])
        self.assertEqual([path.name for path in found], ["a.zip"])


class OverlayTests(ArchiveTestCase):
    def test_same_relative_path_only_the_winner_lists(self):
        high = self.base / "high"
        low = self.base / "low"
        _make_archive(high / "theme" / "foo.zip", [("high.png", b"x")])
        _make_archive(low / "theme" / "foo.zip", [("low.png", b"x")])
        names = self.listing(packages_dirs=[high, low])
        self.assertEqual(set(names), {"high.png"})

    def test_a_directory_named_zip_hides_a_lower_archive(self):
        # The engine's IsAFile stops at the first mount with the
        # path: a higher root's foo.zip/ directory means the
        # lower root's foo.zip file never mounts, while an
        # archive nested in that directory still does.
        high = self.base / "high"
        low = self.base / "low"
        _make_archive(high / "foo.zip" / "inner.zip",
                      [("inner.png", b"x")])
        _make_archive(low / "foo.zip", [("low.png", b"x")])
        names = self.listing(packages_dirs=[high, low])
        self.assertEqual(set(names), {"inner.png"})

    def test_an_archive_file_hides_a_lower_directory(self):
        # The converse: IsADirectory stops at the first mount
        # with the path, so a higher root's foo.zip file means
        # the walk never descends the lower root's foo.zip/
        # directory and its inner archive never mounts.
        high = self.base / "high"
        low = self.base / "low"
        _make_archive(high / "foo.zip", [("high.png", b"x")])
        _make_archive(low / "foo.zip" / "inner.zip",
                      [("inner.png", b"x")])
        names = self.listing(packages_dirs=[high, low])
        self.assertEqual(set(names), {"high.png"})
        self.assertEqual(
            archives.find_package_archives([high, low]),
            (high / "foo.zip",))

    def test_a_plain_file_hides_a_lower_directory(self):
        # Any higher-root file blocks descent, not only an
        # archive: a plain file named Packs hides the lower
        # root's Packs/ folder, while its other archives mount.
        high = self.base / "high"
        low = self.base / "low"
        high.mkdir(parents=True)
        (high / "Packs").write_bytes(b"plain")
        _make_archive(low / "Packs" / "a.zip", [("hidden.png", b"x")])
        _make_archive(low / "b.zip", [("low.png", b"x")])
        names = self.listing(packages_dirs=[high, low])
        self.assertEqual(set(names), {"low.png"})

    def test_a_shadowed_file_does_not_block_a_lower_directory(self):
        # Three roots, one path: the highest root's foo.zip/
        # directory wins the type, so the middle root's foo.zip
        # file is shadowed and must not block descent into the
        # lowest root's foo.zip/ directory.
        high = self.base / "high"
        middle = self.base / "middle"
        low = self.base / "low"
        _make_archive(high / "foo.zip" / "top.zip",
                      [("top.png", b"x")])
        _make_archive(middle / "foo.zip", [("middle.png", b"x")])
        _make_archive(low / "foo.zip" / "inner.zip",
                      [("inner.png", b"x")])
        names = self.listing(packages_dirs=[high, middle, low])
        self.assertEqual(set(names), {"top.png", "inner.png"})
        self.assertEqual(
            set(archives.find_package_archives(
                [high, middle, low])),
            {high / "foo.zip" / "top.zip",
             low / "foo.zip" / "inner.zip"})

    def test_a_shadowed_directory_does_not_resurrect(self):
        # The mirror: the highest root's foo.zip file wins the
        # type, so the middle root's foo.zip/ directory is
        # shadowed and the lowest root's foo.zip/ directory
        # stays hidden behind the file.
        high = self.base / "high"
        middle = self.base / "middle"
        low = self.base / "low"
        _make_archive(high / "foo.zip", [("high.png", b"x")])
        _make_archive(middle / "foo.zip" / "inner.zip",
                      [("middle.png", b"x")])
        _make_archive(low / "foo.zip" / "inner.zip",
                      [("low.png", b"x")])
        names = self.listing(packages_dirs=[high, middle, low])
        self.assertEqual(set(names), {"high.png"})
        self.assertEqual(
            archives.find_package_archives([high, middle, low]),
            (high / "foo.zip",))

    def test_differently_named_archives_both_list(self):
        high = self.base / "high"
        low = self.base / "low"
        _make_archive(high / "theme" / "foo.zip", [("high.png", b"x")])
        _make_archive(low / "theme" / "bar.zip", [("low.png", b"x")])
        names = self.listing(packages_dirs=[high, low])
        self.assertEqual(set(names), {"high.png", "low.png"})


class MountOrderTests(ArchiveTestCase):
    def _sources(self, packages_dirs):
        seam = archives.PackageArchives(packages_dirs)
        (entry,) = seam.listing(())
        return [source.archive for source in entry.sources]

    def test_same_folder_higher_root_sorts_first(self):
        # The discriminating layout (Proposal 0033, R1): virtual
        # order mounts a/y then a/z, so a/z wins; a per-root walk
        # would give a/y first.
        root_a = self.base / "a-root"
        root_b = self.base / "b-root"
        _make_archive(root_a / "a" / "y.zip", [("x.png", b"x")])
        _make_archive(root_b / "a" / "z.zip", [("x.png", b"x")])
        self.assertEqual(
            self._sources([root_a, root_b]),
            [root_b / "a" / "z.zip", root_a / "a" / "y.zip"])

    def test_subfolders_higher_root_holds_the_later_one(self):
        root_a = self.base / "a-root"
        root_b = self.base / "b-root"
        _make_archive(root_a / "b" / "x.zip", [("x.png", b"x")])
        _make_archive(root_b / "a" / "y.zip", [("x.png", b"x")])
        self.assertEqual(
            self._sources([root_a, root_b]),
            [root_b / "a" / "y.zip", root_a / "b" / "x.zip"])

    def test_zip_mounts_before_smzip_in_one_folder(self):
        _make_archive(self.packages / "a.smzip", [("x.png", b"x")])
        _make_archive(self.packages / "z.zip", [("x.png", b"x")])
        # Mount sequence z.zip then a.smzip; last mounted wins.
        self.assertEqual(
            self._sources([self.packages]),
            [self.packages / "a.smzip", self.packages / "z.zip"])


class IndexFilterTests(ArchiveTestCase):
    def test_stored_and_deflated_list_bzip2_is_skipped(self):
        path = self.packages / "a.zip"
        with zipfile.ZipFile(path, "w") as bundle:
            bundle.writestr("stored.png", b"x",
                            compress_type=zipfile.ZIP_STORED)
            bundle.writestr("deflated.png", b"x",
                            compress_type=zipfile.ZIP_DEFLATED)
            bundle.writestr("bzip2.png", b"x",
                            compress_type=zipfile.ZIP_BZIP2)
        entries = archives.read_archive_index(path)
        self.assertEqual([e.name for e in entries],
                         ["stored.png", "deflated.png"])

    def test_directory_bit_skipped_folders_synthesized(self):
        bit_only = zipfile.ZipInfo("art")
        bit_only.external_attr = 0x10
        _make_archive(self.packages / "a.zip", [
            (bit_only, b""),
            ("songs/pack/banner.png", b"x"),
        ])
        root = self.listing(())
        self.assertNotIn("art", root)
        self.assertTrue(root["songs"].is_dir)
        self.assertEqual(root["songs"].sources, ())
        self.assertTrue(self.listing(("songs",))["pack"].is_dir)
        leaf = self.listing(("songs", "pack"))["banner.png"]
        self.assertFalse(leaf.is_dir)
        self.assertEqual(len(leaf.sources), 1)

    def test_encrypted_entry_is_skipped(self):
        path = _make_archive(self.packages / "a.zip", [
            ("open.png", b"x"), ("secret.png", b"x")])
        _patch_central_flags(path, 1, 0x1)
        entries = archives.read_archive_index(path)
        self.assertEqual([e.name for e in entries], ["open.png"])

    def test_filter_then_collapse_and_raw_record(self):
        # A skipped entry precedes the winner and a skipped
        # duplicate follows it: record is the raw central index.
        path = _make_archive(self.packages / "a.zip", [
            ("skip.png", b"x"), ("a.png", b"x"), ("a.png", b"y")])
        _patch_central_flags(path, 0, 0x1)
        _patch_central_flags(path, 2, 0x1)
        entries = archives.read_archive_index(path)
        self.assertEqual([(e.name, e.record) for e in entries],
                         [("a.png", 1)])

    def test_corrupt_archive_is_absence(self):
        path = self.packages / "a.zip"
        path.write_bytes(b"not a zip at all")
        self.assertIsNone(archives.read_archive_index(path))
        self.assertEqual(self.listing(()), {})

    def test_missing_archive_is_absence(self):
        self.assertIsNone(
            archives.read_archive_index(self.packages / "nope.zip"))


class NameDecodingTests(ArchiveTestCase):
    def test_flagless_utf8_name_is_recovered(self):
        path = _make_archive(self.packages / "a.zip",
                             [("cafXX.png", b"x")])
        _patch_name_bytes(path, b"cafXX.png", b"caf\xc3\xa9.png")
        self.assertEqual(set(self.listing(())), {"café.png"})

    def test_genuine_cp437_name_keeps_its_reading(self):
        path = _make_archive(self.packages / "a.zip",
                             [("caf?.png", b"x")])
        _patch_name_bytes(path, b"caf?.png", b"caf\x82.png")
        self.assertEqual(set(self.listing(())), {"café.png"})

    def test_the_cp437_collision_is_pinned(self):
        # Bytes C3 A9 are cp437 "├⌐" and UTF-8 "é"; the accepted
        # concession reads them as the game does.
        path = _make_archive(self.packages / "a.zip",
                             [("XX.png", b"x")])
        _patch_name_bytes(path, b"XX.png", b"\xc3\xa9.png")
        self.assertEqual(set(self.listing(())), {"é.png"})

    def test_a_flagged_name_is_never_round_tripped(self):
        _make_archive(self.packages / "a.zip", [("┬Ç.png", b"x")])
        self.assertEqual(set(self.listing(())), {"┬Ç.png"})


class NormalizationTests(ArchiveTestCase):
    def test_separators_and_escapes(self):
        _make_archive(self.packages / "a.zip", [
            ("art\\x.png", b"x"),
            ("/root.png", b"x"),
            ("./dot.png", b"x"),
            ("../evil.png", b"x"),
            ("a/../../evil2.png", b"x"),
        ])
        self.assertEqual(set(self.listing(())),
                         {"art", "root.png", "dot.png"})
        self.assertEqual(set(self.listing(("art",))), {"x.png"})


class ListingSemanticsTests(ArchiveTestCase):
    def test_sources_in_mount_priority_order(self):
        _make_archive(self.packages / "a.zip", [("x.png", b"x")])
        _make_archive(self.packages / "b.zip", [("x.png", b"x")])
        entry = self.listing(())["x.png"]
        self.assertEqual(
            [s.archive.name for s in entry.sources],
            ["b.zip", "a.zip"])

    def test_case_only_duplicate_spelling_policy(self):
        _make_archive(self.packages / "a.zip", [("banner.png", b"x")])
        _make_archive(self.packages / "b.zip", [("Banner.png", b"x")])
        # b.zip is higher priority; its spelling survives.
        self.assertEqual(set(self.listing(())), {"Banner.png"})

    def test_within_archive_first_spelling_last_record(self):
        _make_archive(self.packages / "a.zip", [
            ("Banner.png", b"x"), ("banner.png", b"y")])
        entry = self.listing(())["Banner.png"]
        self.assertEqual(entry.sources[0].name, "Banner.png")
        self.assertEqual(entry.sources[0].record, 1)

    def test_dir_parts_match_case_insensitively(self):
        _make_archive(self.packages / "a.zip",
                      [("Songs/Alpha/x.png", b"x")])
        self.assertEqual(set(self.listing(("songs", "ALPHA"))),
                         {"x.png"})

    def test_names_returned_unsorted(self):
        _make_archive(self.packages / "a.zip", [
            ("z.png", b"x"), ("a.png", b"x")])
        seam = archives.PackageArchives([self.packages])
        self.assertEqual([e.name for e in seam.listing(())],
                         ["z.png", "a.png"])


class CollisionTests(ArchiveTestCase):
    def test_synthesized_directory_over_lower_file(self):
        _make_archive(self.packages / "a.zip",
                      [("art/banner.png", b"x")])
        _make_archive(self.packages / "b.zip",
                      [("art/banner.png/child.txt", b"x")])
        entry = self.listing(("art",))["banner.png"]
        self.assertTrue(entry.is_dir)
        self.assertEqual([s.archive.name for s in entry.sources],
                         ["a.zip"])

    def test_file_over_lower_synthesized_directory(self):
        _make_archive(self.packages / "a.zip",
                      [("art/banner.png/child.txt", b"x")])
        _make_archive(self.packages / "b.zip",
                      [("art/banner.png", b"x")])
        entry = self.listing(("art",))["banner.png"]
        self.assertFalse(entry.is_dir)
        self.assertEqual(entry.sources[0].archive.name, "b.zip")

    def test_within_archive_file_then_child(self):
        _make_archive(self.packages / "a.zip", [
            ("art/banner.png", b"x"),
            ("art/banner.png/child.txt", b"x")])
        entry = self.listing(("art",))["banner.png"]
        self.assertTrue(entry.is_dir)
        self.assertEqual(entry.sources[0].record, 0)
        self.assertEqual(set(self.listing(("art", "banner.png"))),
                         {"child.txt"})

    def test_within_archive_child_then_file(self):
        _make_archive(self.packages / "a.zip", [
            ("art/banner.png/child.txt", b"x"),
            ("art/banner.png", b"x")])
        entry = self.listing(("art",))["banner.png"]
        self.assertFalse(entry.is_dir)
        self.assertEqual(entry.sources[0].record, 1)

    def test_trailing_slash_without_bit_is_a_directory_touch(self):
        touch = zipfile.ZipInfo("art/")
        touch.external_attr = 0
        _make_archive(self.packages / "a.zip", [
            ("art", b"x"), (touch, b"")])
        entry = self.listing(())["art"]
        self.assertTrue(entry.is_dir)
        self.assertEqual(entry.sources[0].record, 0)


class LazinessTests(ArchiveTestCase):
    def test_no_work_until_first_listing_and_indexed_once(self):
        _make_archive(self.packages / "a.zip", [("x.png", b"x")])
        seam = archives.PackageArchives([self.packages])
        with mock.patch.object(
                archives.zipfile, "ZipFile",
                wraps=zipfile.ZipFile) as opener:
            self.assertEqual(opener.call_count, 0)
            seam.listing(())
            seam.listing(("Songs",))
            self.assertEqual(opener.call_count, 1)

    def test_failures_are_cached(self):
        (self.packages / "a.zip").write_bytes(b"junk")
        seam = archives.PackageArchives([self.packages])
        with mock.patch.object(
                archives.zipfile, "ZipFile",
                wraps=zipfile.ZipFile) as opener:
            self.assertEqual(seam.listing(()), ())
            self.assertEqual(seam.listing(()), ())
            self.assertEqual(opener.call_count, 1)

    def test_empty_packages_dirs(self):
        seam = archives.PackageArchives([])
        self.assertEqual(seam.listing(()), ())


if __name__ == "__main__":
    unittest.main()
