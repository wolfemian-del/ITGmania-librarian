"""Tests for the pack and series data module (Proposal 0025, stage 1b)."""

import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from itgmania_library import library_packs as packs


def _pack_ini(**fields):
    lines = ["[Group]", "Version=2"]
    for key, value in fields.items():
        lines.append(f"{key}={value}")
    return "\n".join(lines) + "\n"


class CollapseBannerValueTests(unittest.TestCase):
    """The Banner= collapse helper on its own."""

    def test_an_empty_value_collapses_to_the_pack_folder_listing(self):
        # Revision 2 (CoPilot): the empty-input branch is
        # unreachable through the caller (which guards on the
        # value), but the helper must not fail on it — it is the
        # pack folder with the `*` mask.
        self.assertEqual(packs._collapse_banner_value("", "P"),
                         (["Songs", "P"], "*"))

    def test_one_leading_dot_dot_lands_in_the_songs_folder(self):
        # Issue #334: the collapse starts from /Songs/P, so one
        # `..` cancels the pack folder.
        self.assertEqual(packs._collapse_banner_value("../x.png", "P"),
                         (["Songs"], "x.png"))

    def test_two_leading_dot_dots_land_at_the_virtual_root(self):
        # Issue #334: two `..` cancel the pack folder and the
        # Songs folder, leaving the value at the root.
        self.assertEqual(packs._collapse_banner_value("../../x.png", "P"),
                         ([], "x.png"))

    def test_three_leading_dot_dots_escape(self):
        # Issue #334: three `..` would go below the root, so the
        # value lists nothing.
        self.assertIsNone(
            packs._collapse_banner_value("../../../x.png", "P"))

    def test_a_dot_dot_prefixed_name_lists_nothing(self):
        # Revision 2 (Claude): GetDirListing rejects any path
        # containing the substring `/..`, so a segment merely
        # starting with `..` lists nothing — not just a literal
        # `..` segment.
        self.assertIsNone(
            packs._collapse_banner_value("art/..b.png", "P"))

    def test_a_leading_dot_dot_prefixed_name_lists_nothing(self):
        # Revision 2 (Claude): the same `/..` rule covers the
        # first segment too — `..a.png` at the top of the pack
        # folder lists nothing.
        self.assertIsNone(
            packs._collapse_banner_value("..a.png", "P"))

    def test_dot_dots_that_return_to_the_pack_folder(self):
        # Issue #334: ../../Songs/P/b.png cancels back to the
        # pack folder it started from.
        self.assertEqual(
            packs._collapse_banner_value("../../Songs/P/b.png", "P"),
            (["Songs", "P"], "b.png"))


class ParsePackIniTests(unittest.TestCase):
    """The Pack.ini parser against the engine's IniFile rules."""

    def test_basic_fields(self):
        self.assertEqual(
            packs.parse_pack_ini(_pack_ini(
                Series="ITL Online", DisplayTitle="ITL",
                SortTitle="ITL", Banner="banner.png",
                SeriesBanner="series.png", Year="2020")),
            {"DisplayTitle": "ITL", "SortTitle": "ITL",
             "Series": "ITL Online", "Banner": "banner.png",
             "SeriesBanner": "series.png", "Year": "2020",
             "Version": "2"})

    def test_no_group_section(self):
        self.assertEqual(packs.parse_pack_ini("[Other]\nSeries=X\n"), {})
        self.assertEqual(packs.parse_pack_ini("Series=X\n"), {})
        self.assertEqual(packs.parse_pack_ini(""), {})

    def test_section_name_is_case_sensitive(self):
        self.assertEqual(
            packs.parse_pack_ini("[group]\nVersion=2\nSeries=X\n"), {})
        self.assertEqual(
            packs.parse_pack_ini("[GROUP]\nVersion=2\nSeries=X\n"), {})

    def test_key_names_are_case_sensitive(self):
        parsed = packs.parse_pack_ini(
            "[Group]\nVersion=2\nseries=lower\nSERIES=upper\n")
        self.assertEqual(parsed, {"Version": "2"})

    def test_values_are_trimmed_of_cr_lf_tab_space_only(self):
        parsed = packs.parse_pack_ini(
            "[Group]\nVersion=2\nSeries=\t ITL Online \r\n")
        self.assertEqual(parsed["Series"], "ITL Online")

    def test_first_equals_splits(self):
        parsed = packs.parse_pack_ini(
            "[Group]\nVersion=2\nSeries=A=B=C\n")
        self.assertEqual(parsed["Series"], "A=B=C")

    def test_last_duplicate_wins(self):
        parsed = packs.parse_pack_ini(
            "[Group]\nVersion=2\nSeries=Alpha\nSeries=Beta\n")
        self.assertEqual(parsed["Series"], "Beta")

    def test_comments(self):
        parsed = packs.parse_pack_ini(
            "[Group]\nVersion=2\n; a comment\n# another\n// third\n"
            "-- fourth\nSeries=X\n")
        self.assertEqual(parsed["Series"], "X")

    def test_line_continuation(self):
        parsed = packs.parse_pack_ini(
            "[Group]\nVersion=2\nSeries=ITL \\\nOnline\n")
        self.assertEqual(parsed["Series"], "ITL Online")

    def test_a_double_backslash_is_still_a_continuation(self):
        # The engine continues on any trailing backslash, erasing
        # one — a line ending in \\ joins with the next, so the
        # DisplayTitle line is swallowed into the Series value.
        parsed = packs.parse_pack_ini(
            "[Group]\nVersion=2\nSeries=Foo\\\\\nDisplayTitle=Bar\n")
        self.assertEqual(parsed["Series"], "Foo\\DisplayTitle=Bar")
        self.assertNotIn("DisplayTitle", parsed)

    def test_a_continuation_pending_at_end_of_file_is_dropped(self):
        # The engine drops a pending continuation at end of file
        # rather than keeping the partial line.
        parsed = packs.parse_pack_ini(
            "[Group]\nVersion=2\nSeries=Foo\\")
        self.assertNotIn("Series", parsed)

    def test_only_a_newline_splits_a_line(self):
        # str.splitlines() also splits on a form feed and other
        # control characters; the engine splits only at \n, so a
        # form feed inside a value stays part of the value.
        parsed = packs.parse_pack_ini(
            "[Group]\nVersion=2\nSeries=Foo\x0cBar\n")
        self.assertEqual(parsed["Series"], "Foo\x0cBar")

    def test_repeated_group_section_merges(self):
        parsed = packs.parse_pack_ini(
            "[Group]\nVersion=2\nSeries=X\n[Group]\nDisplayTitle=Y\n")
        self.assertEqual(parsed["Series"], "X")
        self.assertEqual(parsed["DisplayTitle"], "Y")

    def test_key_before_any_section_is_ignored(self):
        parsed = packs.parse_pack_ini("Series=X\n[Group]\nVersion=2\n")
        self.assertNotIn("Series", parsed)

    def test_line_without_equals_is_skipped(self):
        parsed = packs.parse_pack_ini(
            "[Group]\nVersion=2\nSeries\nDisplayTitle=Y\n")
        self.assertEqual(parsed, {"Version": "2", "DisplayTitle": "Y"})

    def test_leading_whitespace_breaks_the_section_header(self):
        # The engine tests line[0] == '[' on the raw line.
        self.assertEqual(
            packs.parse_pack_ini("  [Group]\nVersion=2\nSeries=X\n"), {})

    def test_trailing_whitespace_breaks_the_section_header(self):
        self.assertEqual(
            packs.parse_pack_ini("[Group] \nVersion=2\nSeries=X\n"), {})

    def test_version_with_any_nonempty_text_counts(self):
        parsed = packs.parse_pack_ini("[Group]\nVersion=abc\nSeries=X\n")
        self.assertEqual(parsed["Version"], "abc")


class MakeSortStringTests(unittest.TestCase):
    """MakeSortString (SongUtil.cpp:450-463)."""

    def test_upper_cases(self):
        self.assertEqual(packs.make_sort_string("abc"), "ABC")

    def test_sharp_s_stays_one_character(self):
        # Issue #308: the game's sort key upper-cases ASCII letters
        # only, so ß stays ß — Python's str.upper() would turn it
        # into SS.
        self.assertEqual(packs.make_sort_string("straße"), "STRAßE")

    def test_only_ascii_letters_upper_case(self):
        # Issue #308, Revision 2: MakeSortString calls the
        # std::string overload of MakeUpper (StdString.h:38-43),
        # which is toupper per byte in the "C" locale — ASCII only.
        # é stays é, ø stays ø, ÿ stays ÿ, and so do ÷ and µ.
        self.assertEqual(packs.make_sort_string("café"), "CAFé")
        self.assertEqual(packs.make_sort_string("øya"), "~øYA")
        self.assertEqual(packs.make_sort_string("ÿ"), "~ÿ")
        self.assertEqual(packs.make_sort_string("÷"), "~÷")
        self.assertEqual(packs.make_sort_string("µ"), "~µ")

    def test_the_letter_z_upper_cases(self):
        # The a-z range must reach z: a mutation stopping at y
        # would leave "zebra" starting with a lowercase z.
        self.assertEqual(packs.make_sort_string("zebra"), "ZEBRA")

    def test_accented_case_orders_by_the_accent_itself(self):
        # The game keeps É (U+00C9) and é (U+00E9) apart: a title
        # starting with É sorts before one starting with é.
        keys = [packs.make_sort_string(title) for title in
                ["Éclair", "éa", "Eclair", "école", "Zebra"]]
        self.assertEqual(
            sorted(keys),
            ["ECLAIR", "ZEBRA", "~ÉCLAIR", "~éA", "~éCOLE"])

    def test_characters_above_latin_1_are_left_alone(self):
        # The game's sort key upper-cases ASCII letters only, so
        # Greek stays lowercase — and, not being A-Z or 0-9, sorts
        # last.
        self.assertEqual(packs.make_sort_string("αβγ"), "~αβγ")

    def test_drops_one_leading_dot(self):
        self.assertEqual(packs.make_sort_string(".hidden"), "HIDDEN")
        self.assertEqual(packs.make_sort_string("..two"), "~.TWO")

    def test_symbol_first_sorts_last(self):
        self.assertEqual(packs.make_sort_string("!bang"), "~!BANG")
        self.assertEqual(packs.make_sort_string("1st"), "1ST")
        self.assertEqual(packs.make_sort_string(""), "")

    def test_pack_sort_key(self):
        with_series = packs.PackInfo(
            pack="P", series="Foo", sort_title="Bar")
        without = packs.PackInfo(pack="P", series="", sort_title="Bar")
        self.assertEqual(packs.pack_sort_key(with_series), "1FOO\x01BAR")
        self.assertEqual(packs.pack_sort_key(without), "1BAR")


class ReadPackDataTests(unittest.TestCase):
    """The pack → PackInfo mapping, from real folders."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.root = self.base / "Songs"
        self.root.mkdir()

    def _pack(self, name, ini=None, banner=None):
        folder = self.root / name
        folder.mkdir(exist_ok=True)
        if ini is not None:
            (folder / "Pack.ini").write_text(ini)
        if banner is not None:
            (folder / banner).write_bytes(b"\x89PNG")
        return folder

    def test_pack_with_a_series(self):
        self._pack("ITL", _pack_ini(Series="ITL Online",
                                     DisplayTitle="ITL Pack"))
        info = packs.read_pack_data(["ITL"], [self.root])["ITL"]
        self.assertEqual(info.series, "ITL Online")
        self.assertEqual(info.display_title, "ITL Pack")
        self.assertEqual(info.sort_title, "ITL")
        self.assertTrue(info.pack_ini_found)
        self.assertFalse(info.pack_ini_ignored)
        self.assertEqual(info.folder, self.root / "ITL")

    def test_pack_without_a_pack_ini_has_no_series(self):
        self._pack("Bare")
        info = packs.read_pack_data(["Bare"], [self.root])["Bare"]
        self.assertEqual(info.series, "")
        self.assertEqual(info.display_title, "Bare")
        self.assertFalse(info.pack_ini_found)
        self.assertFalse(info.pack_ini_ignored)

    def test_pack_ini_without_version_is_ignored_whole(self):
        self._pack("NoVersion", "[Group]\nSeries=ShouldNotApply\n")
        info = packs.read_pack_data(["NoVersion"], [self.root])["NoVersion"]
        self.assertEqual(info.series, "")
        self.assertTrue(info.pack_ini_found)
        self.assertTrue(info.pack_ini_ignored)

    def test_a_pack_ini_with_an_empty_version_is_ignored(self):
        # The literal line `Version=` with nothing after it counts
        # as no Version at all — the whole Pack.ini is ignored.
        self._pack("Empty", "[Group]\nVersion=\nSeries=X\n")
        info = packs.read_pack_data(["Empty"], [self.root])["Empty"]
        self.assertEqual(info.series, "")
        self.assertTrue(info.pack_ini_found)
        self.assertTrue(info.pack_ini_ignored)

    def test_pack_ini_with_any_nonempty_version_counts(self):
        self._pack("Abc", "[Group]\nVersion=abc\nSeries=X\n")
        info = packs.read_pack_data(["Abc"], [self.root])["Abc"]
        self.assertEqual(info.series, "X")
        self.assertFalse(info.pack_ini_ignored)

    def test_a_pack_ini_saved_in_windows_1252_still_reads(self):
        # The engine reads bytes and never decodes, so a Pack.ini
        # saved in an older Windows encoding (Notepad's "ANSI")
        # still reads, including Series= — it is not thrown away
        # whole for one non-UTF-8 byte.
        folder = self.root / "Cafe"
        folder.mkdir()
        (folder / "Pack.ini").write_bytes(
            b"[Group]\nVersion=2\nDisplayTitle=Caf\xe9\nSeries=Foo\n")
        info = packs.read_pack_data(["Cafe"], [self.root])["Cafe"]
        self.assertEqual(info.series, "Foo")
        self.assertEqual(info.display_title, "Café")
        self.assertTrue(info.pack_ini_found)
        self.assertFalse(info.pack_ini_ignored)

    def test_display_and_sort_titles_fall_back_to_the_folder_name(self):
        self._pack("Plain", _pack_ini(Series="S"))
        info = packs.read_pack_data(["Plain"], [self.root])["Plain"]
        self.assertEqual(info.display_title, "Plain")
        self.assertEqual(info.sort_title, "Plain")

    def test_pack_in_no_known_root_is_series_unknown(self):
        info = packs.read_pack_data(["Ghost"], [self.root])["Ghost"]
        self.assertIsNone(info.folder)
        self.assertEqual(info.series, "")
        self.assertFalse(info.pack_ini_found)

    def test_pack_split_across_roots_takes_the_first_roots_pack_ini(self):
        # G6: the later mount wins, and song_roots order is highest
        # first — so the first root holding the pack folder wins.
        second = self.base / "Second"
        second.mkdir()
        self._pack("Split", _pack_ini(Series="First"))
        folder2 = second / "Split"
        folder2.mkdir()
        (folder2 / "Pack.ini").write_text(_pack_ini(Series="Second"))
        info = packs.read_pack_data(
            ["Split"], [self.root, second])["Split"]
        self.assertEqual(info.series, "First")
        self.assertEqual(info.folder, self.root / "Split")

    def test_pack_ini_in_a_later_root_is_used_when_the_first_has_none(self):
        second = self.base / "Second"
        second.mkdir()
        self._pack("Split")
        folder2 = second / "Split"
        folder2.mkdir()
        (folder2 / "Pack.ini").write_text(_pack_ini(Series="Second"))
        info = packs.read_pack_data(
            ["Split"], [self.root, second])["Split"]
        self.assertEqual(info.series, "Second")

    def test_lowercase_pack_ini_is_found(self):
        # The engine matches names case-insensitively, so on a
        # case-sensitive filesystem a lowercase pack.ini still
        # counts.
        folder = self.root / "Lower"
        folder.mkdir()
        (folder / "pack.ini").write_text(_pack_ini(Series="S"))
        info = packs.read_pack_data(["Lower"], [self.root])["Lower"]
        self.assertEqual(info.series, "S")
        self.assertTrue(info.pack_ini_found)
        self.assertFalse(info.pack_ini_ignored)


class ListDirCacheTests(unittest.TestCase):
    """The per-read directory-listing cache (issue #339)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.root = self.base / "Songs"
        self.root.mkdir()

    def test_a_shared_listings_dict_lists_a_directory_once(self):
        # The cache is the mechanism: two lookups in the same
        # directory with the same dict list it once, and the
        # second lookup still matches case-insensitively.
        folder = self.root / "P"
        folder.mkdir()
        (folder / "banner.png").write_bytes(b"x")
        listings = {}
        first = packs._find_in_dir(folder, "banner.png", listings)
        second = packs._find_in_dir(folder, "BANNER.PNG", listings)
        self.assertEqual(first, folder / "banner.png")
        self.assertEqual(second, folder / "banner.png")
        self.assertEqual(list(listings), [os.fspath(folder)])

    def test_read_pack_data_lists_each_songs_root_once(self):
        # The point of the cache: with two banner-less packs in
        # one root, the root is listed once, not once per pack
        # per extension (ten times). The two pack folders are
        # listed once each, for three listings in total.
        for name in ("P", "Q"):
            (self.root / name).mkdir()
        calls = []
        real_listdir = os.listdir

        def counting(path):
            calls.append(os.fspath(path))
            return real_listdir(path)

        with mock.patch("os.listdir", side_effect=counting):
            packs.read_pack_data(["P", "Q"], [self.root])
        self.assertEqual(calls.count(os.fspath(self.root)), 1)
        self.assertEqual(len(calls), 3)

    def test_a_failed_listing_is_cached_for_the_read(self):
        # Revision 2 (Greptile): a root that cannot be listed is
        # still listed once per read, not once per extension —
        # otherwise an unavailable Songs root is re-tried five
        # times per banner-less pack.
        missing = self.base / "Missing"
        (self.root / "P").mkdir()
        calls = []
        real_listdir = os.listdir

        def counting(path):
            calls.append(os.fspath(path))
            return real_listdir(path)

        with mock.patch("os.listdir", side_effect=counting):
            packs.read_pack_data(["P"], [self.root, missing])
        self.assertEqual(calls.count(os.fspath(missing)), 1)
        self.assertEqual(len(calls), 3)


class PackBannerTests(unittest.TestCase):
    """The pack banner resolution (Proposal 0025 §4)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.root = self.base / "Songs"
        self.root.mkdir()

    def _pack(self, name, ini=None, files=()):
        folder = self.root / name
        folder.mkdir(exist_ok=True)
        if ini is not None:
            (folder / "Pack.ini").write_text(ini)
        for filename in files:
            (folder / filename).write_bytes(b"x")
        return folder

    def _info(self, name):
        return packs.read_pack_data([name], [self.root])[name]

    def test_explicit_banner_wins(self):
        self._pack("P", _pack_ini(Banner="custom.png"),
                   files=["custom.png", "banner.png"])
        self.assertEqual(self._info("P").banner_path,
                         self.root / "P" / "custom.png")

    def test_explicit_banner_that_does_not_exist_falls_through(self):
        self._pack("P", _pack_ini(Banner="missing.png"),
                   files=["banner.png"])
        self.assertEqual(self._info("P").banner_path,
                         self.root / "P" / "banner.png")

    def test_extension_order_in_the_pack_folder(self):
        self._pack("P", files=["banner.jpg", "banner.png"])
        self.assertEqual(self._info("P").banner_path,
                         self.root / "P" / "banner.png")
        self._pack("Q", files=["banner.bmp", "banner.jpg"])
        self.assertEqual(self._info("Q").banner_path,
                         self.root / "Q" / "banner.jpg")

    def test_any_image_in_the_pack_folder_counts_not_just_banner(self):
        # The engine lists *.png, not banner.png (SongManager.cpp:643).
        self._pack("P", files=["other.png"])
        self.assertEqual(self._info("P").banner_path,
                         self.root / "P" / "other.png")

    def test_mixed_case_names_sort_case_insensitively(self):
        # The engine's file set is ordered by lower-cased name, so
        # apple.png comes before Banner.png even though capitals sort
        # first in a case-sensitive listing.
        self._pack("P", files=["Banner.png", "apple.png"])
        self.assertEqual(self._info("P").banner_path,
                         self.root / "P" / "apple.png")

    def test_a_folder_matching_an_extension_is_a_placeholder(self):
        # The engine takes the first listing match even when it is a
        # folder, and the image load then fails (SongManager.cpp:654).
        folder = self._pack("P")
        (folder / "art.png").mkdir()
        (folder / "real.jpg").write_bytes(b"x")
        self.assertIsNone(self._info("P").banner_path)

    def test_an_explicit_banner_that_is_a_folder_blocks_the_search(self):
        # A folder match for the explicit value counts as resolved
        # and blocks the extension search, so the pack has no banner
        # even though a .png sits in the folder.
        folder = self._pack("P", _pack_ini(Banner="art"),
                            files=["other.png"])
        (folder / "art").mkdir()
        self.assertIsNone(self._info("P").banner_path)

    def test_an_explicit_banner_in_a_subfolder_shows_no_banner(self):
        # Issue #306, restated by #315: the listing in art finds
        # b.png, but no b.png sits in the pack folder, so the
        # recorded leaf blocks the extension search — the pack shows
        # no banner even though a .png sits in the folder.
        folder = self._pack("P", _pack_ini(Banner="art/b.png"),
                            files=["banner.png"])
        (folder / "art").mkdir()
        (folder / "art" / "b.png").write_bytes(b"x")
        self.assertIsNone(self._info("P").banner_path)

    def test_an_explicit_banner_in_a_subfolder_with_a_backslash(self):
        # The same rule with a Windows-style separator: the value
        # names a file in a subfolder, so the pack shows no banner.
        folder = self._pack("P", _pack_ini(Banner="art\\b.png"),
                            files=["banner.png"])
        (folder / "art").mkdir()
        (folder / "art" / "b.png").write_bytes(b"x")
        self.assertIsNone(self._info("P").banner_path)

    def test_an_explicit_banner_in_a_subfolder_that_is_missing_falls_through(self):
        # The broken-leaf rule only bites when the subfolder file
        # exists: when it does not, the game's listing is empty and
        # the extension search runs, as it does for a missing plain
        # value.
        folder = self._pack("P", _pack_ini(Banner="art/missing.png"),
                            files=["banner.png"])
        (folder / "art").mkdir()
        self.assertEqual(self._info("P").banner_path,
                         self.root / "P" / "banner.png")

    def test_an_explicit_banner_in_a_subfolder_shows_the_pack_folders_copy(self):
        # Issue #315, case 1: the leaf of the subfolder match is
        # looked up in the pack folder, and a file of that name
        # there shows. a.png is there so the test only passes if
        # the explicit step resolves — the extension search would
        # pick a.png first.
        folder = self._pack("P", _pack_ini(Banner="art/b.png"),
                            files=["a.png", "b.png"])
        (folder / "art").mkdir()
        (folder / "art" / "b.png").write_bytes(b"x")
        self.assertEqual(self._info("P").banner_path,
                         self.root / "P" / "b.png")

    def test_an_explicit_banner_with_a_trailing_slash_lists_the_folder(self):
        # Issue #315, case 2: a trailing slash lists the folder it
        # names, so the first entry's leaf is recorded — x.png is
        # not in the pack folder, so no banner, even though
        # banner.png sits there.
        folder = self._pack("P", _pack_ini(Banner="art/"),
                            files=["banner.png"])
        (folder / "art").mkdir()
        (folder / "art" / "x.png").write_bytes(b"x")
        self.assertIsNone(self._info("P").banner_path)

    def test_an_explicit_banner_above_the_pack_folder_lists_the_parent(self):
        # Issue #315, case 3: ../x.png lists the Songs root, finds
        # x.png there, and the leaf is not in the pack folder, so
        # no banner — the extension search does not run.
        self._pack("P", _pack_ini(Banner="../x.png"),
                   files=["banner.png"])
        (self.root / "x.png").write_bytes(b"x")
        self.assertIsNone(self._info("P").banner_path)

    def test_an_explicit_banner_at_the_virtual_root_blocks_the_search(self):
        # Issue #334: ../../x.png collapses to the virtual root,
        # lists the song roots' parents, and finds x.png there —
        # but the leaf is recorded under the pack folder, where no
        # x.png sits, so the pack shows no banner and the
        # extension search does not run.
        self._pack("P", _pack_ini(Banner="../../x.png"),
                   files=["banner.png"])
        (self.base / "x.png").write_bytes(b"x")
        self.assertIsNone(self._info("P").banner_path)

    def test_an_explicit_banner_that_escapes_too_far_falls_through(self):
        # Issue #334: ../../../x.png still escapes after the
        # whole-path collapse, so the explicit step yields nothing
        # and the extension search runs.
        self._pack("P", _pack_ini(Banner="../../../x.png"),
                   files=["banner.png"])
        (self.base / "x.png").write_bytes(b"x")
        self.assertEqual(self._info("P").banner_path,
                         self.root / "P" / "banner.png")

    def test_an_explicit_banner_above_the_pack_folder_in_another_root_blocks(self):
        # Issue #334: ../x.png lists the Songs folder merged
        # across all roots, finds x.png in a root that lacks the
        # pack, and the leaf is not in the pack folder, so the
        # pack shows no banner.
        self._pack("P", _pack_ini(Banner="../x.png"),
                   files=["banner.png"])
        other = self.base / "Songs2"
        other.mkdir()
        (other / "x.png").write_bytes(b"x")
        info = packs.read_pack_data(["P"], [self.root, other])["P"]
        self.assertIsNone(info.banner_path)

    def test_an_explicit_banner_wildcard_above_the_pack_uses_the_merged_roots(self):
        # Issue #334: ../*.png lists the Songs folder merged
        # across all roots, so the lowest name wins even when it
        # lives in another root — a.png from the second root beats
        # z.png from the pack's own root.
        self._pack("P", _pack_ini(Banner="../*.png"),
                   files=["a.png", "z.png"])
        (self.root / "z.png").write_bytes(b"z")
        other = self.base / "Songs2"
        other.mkdir()
        (other / "a.png").write_bytes(b"a")
        info = packs.read_pack_data(["P"], [self.root, other])["P"]
        self.assertEqual(info.banner_path, self.root / "P" / "a.png")

    def test_an_explicit_banner_that_returns_to_the_pack_folder_resolves(self):
        # Issue #334: ../../Songs/P/b.png collapses back to the
        # pack folder, so b.png wins over the extension search's
        # a.png.
        self._pack("P", _pack_ini(Banner="../../Songs/P/b.png"),
                   files=["a.png", "b.png"])
        self.assertEqual(self._info("P").banner_path,
                         self.root / "P" / "b.png")

    def test_a_lowercase_songs_folder_uses_the_merged_roots(self):
        # Issue #334: the collapsed path's Songs part matches
        # case-insensitively when choosing the start set, so a
        # lowercase `songs` still lists every root merged — the
        # second root is named Tunes, so only the merged listing
        # finds its a.png.
        self._pack("P", _pack_ini(Banner="../../songs/*.png"),
                   files=["a.png", "z.png"])
        (self.root / "z.png").write_bytes(b"z")
        other = self.base / "Tunes"
        other.mkdir()
        (other / "a.png").write_bytes(b"a")
        info = packs.read_pack_data(["P"], [self.root, other])["P"]
        self.assertEqual(info.banner_path, self.root / "P" / "a.png")

    def test_an_explicit_banner_with_a_lowercase_songs_prefix_resolves(self):
        # Issue #334: the collapsed path's Songs and pack parts
        # match case-insensitively, so a lowercase prefix still
        # resolves in the pack folder.
        self._pack("P", _pack_ini(Banner="../../songs/p/b.png"),
                   files=["a.png", "b.png"])
        self.assertEqual(self._info("P").banner_path,
                         self.root / "P" / "b.png")

    def test_an_explicit_banner_in_a_sibling_pack_folder_resolves(self):
        # Issue #334: ../Q/b.png lists the sibling pack's folder
        # and the leaf is looked up under this pack, as the game
        # records it — P's own b.png shows. The old parent walk
        # already handled this one; the refactor must keep it.
        self._pack("P", _pack_ini(Banner="../Q/b.png"),
                   files=["a.png", "b.png"])
        self._pack("Q", files=["b.png"])
        self.assertEqual(self._info("P").banner_path,
                         self.root / "P" / "b.png")

    def test_an_explicit_banner_with_a_dot_dot_prefixed_name_falls_through(self):
        # Revision 2 (Claude): a segment starting with `..`
        # lists nothing in the game, so art/..b.png falls through
        # to the extension search even though the file exists.
        folder = self._pack("P", _pack_ini(Banner="art/..b.png"),
                            files=["fallback.png"])
        (folder / "art").mkdir()
        (folder / "art" / "..b.png").write_bytes(b"x")
        self.assertEqual(self._info("P").banner_path,
                         self.root / "P" / "fallback.png")

    def test_an_appledouble_file_at_the_virtual_root_is_skipped(self):
        # Revision 2 (CoPilot): the root listing skips `._`
        # entries like every other listing, so a lone `._x.png`
        # at the virtual root does not block the extension search.
        self._pack("P", _pack_ini(Banner="../../x.png"),
                   files=["banner.png"])
        (self.base / "._x.png").write_bytes(b"x")
        self.assertEqual(self._info("P").banner_path,
                         self.root / "P" / "banner.png")

    def test_two_roots_sharing_a_parent_still_find_the_file(self):
        # Revision 2 (CoPilot): two roots under the same parent
        # still find the file there.
        self._pack("P", _pack_ini(Banner="../../x.png"),
                   files=["banner.png"])
        other = self.base / "Songs2"
        other.mkdir()
        (self.base / "x.png").write_bytes(b"x")
        info = packs.read_pack_data(["P"], [self.root, other])["P"]
        self.assertIsNone(info.banner_path)

    def test_empty_root_dirs_does_not_fall_back_to_parents(self):
        # Revision 3 (CoPilot): an explicit empty mount list is
        # not the same as no mount data — the root listing is
        # empty, so the explicit step yields nothing and the
        # extension search runs.
        self._pack("P", _pack_ini(Banner="../../x.png"),
                   files=["banner.png"])
        (self.base / "x.png").write_bytes(b"x")
        info = packs.read_pack_data(["P"], [self.root],
                                    root_dirs=[])["P"]
        self.assertEqual(info.banner_path,
                         self.root / "P" / "banner.png")

    def test_the_virtual_root_excludes_the_user_data_folder(self):
        # Revision 2 (Claude, Option A): the user-data folder is
        # never mounted at `/`, so with the mount dirs given, a
        # file beside the user Songs folder does not count — the
        # explicit step yields nothing and the extension search
        # runs.
        self._pack("P", _pack_ini(Banner="../../x.png"),
                   files=["banner.png"])
        install_songs = self.base / "Install" / "Songs"
        install_songs.mkdir(parents=True)
        (self.base / "x.png").write_bytes(b"x")
        info = packs.read_pack_data(
            ["P"], [self.root, install_songs],
            root_dirs=[self.base / "Install"])["P"]
        self.assertEqual(info.banner_path,
                         self.root / "P" / "banner.png")

    def test_the_virtual_root_uses_the_install_root(self):
        # Revision 2 (Claude, Option A): the install folder is
        # mounted at `/`, so a file there is found and its leaf
        # blocks the extension search.
        self._pack("P", _pack_ini(Banner="../../x.png"),
                   files=["banner.png"])
        install_songs = self.base / "Install" / "Songs"
        install_songs.mkdir(parents=True)
        (self.base / "Install" / "x.png").write_bytes(b"x")
        info = packs.read_pack_data(
            ["P"], [self.root, install_songs],
            root_dirs=[self.base / "Install"])["P"]
        self.assertIsNone(info.banner_path)

    def test_the_virtual_root_excludes_an_additional_song_folder_parent(self):
        # Revision 2 (ChatGPT-6, Option A): an additional song
        # folder mounts at `/Songs`, not `/`, so a file beside it
        # does not count — the explicit step yields nothing.
        self._pack("P", _pack_ini(Banner="../../x.png"),
                   files=["banner.png"])
        additional = self.base / "SharedSongs"
        additional.mkdir()
        install_parent = self.base / "Install"
        install_parent.mkdir()
        (self.base / "x.png").write_bytes(b"x")
        info = packs.read_pack_data(
            ["P"], [self.root, additional],
            root_dirs=[install_parent])["P"]
        self.assertEqual(info.banner_path,
                         self.root / "P" / "banner.png")

    def test_an_explicit_banner_ending_in_a_dot_falls_through(self):
        # Revision 2 (Claude): a terminal `.` is not collapsible —
        # CollapsePath only treats `./` specially, with the slash —
        # so the value lists nothing and the extension search runs.
        folder = self._pack("P", _pack_ini(Banner="art/."),
                            files=["banner.png"])
        (folder / "art").mkdir()
        self.assertEqual(self._info("P").banner_path,
                         self.root / "P" / "banner.png")

    def test_an_explicit_banner_ending_in_dot_dot_falls_through(self):
        # Revision 3 (Claude): the `..` half of the terminal guard
        # — `art/..` collapses to nothing in the game, so the
        # extension search runs. The `..`-alone test cannot catch a
        # narrowed guard; this one can.
        folder = self._pack("P", _pack_ini(Banner="art/.."),
                            files=["banner.png"])
        (folder / "art").mkdir()
        self.assertEqual(self._info("P").banner_path,
                         self.root / "P" / "banner.png")

    def test_a_dot_value_alone_falls_through(self):
        # Revision 2 (Claude): `.` alone is a mask that matches
        # nothing in the game, not a request to list the pack
        # folder — the extension search runs.
        self._pack("P", _pack_ini(Banner="."), files=["zz.png"])
        self.assertEqual(self._info("P").banner_path,
                         self.root / "P" / "zz.png")

    def test_a_dot_dot_value_alone_falls_through(self):
        # Revision 2 (CoPilot): `..` alone is a terminal `..`,
        # which the engine rejects, so the extension search runs.
        self._pack("P", _pack_ini(Banner=".."), files=["banner.png"])
        self.assertEqual(self._info("P").banner_path,
                         self.root / "P" / "banner.png")

    def test_a_trailing_slash_picks_the_first_entry(self):
        # Revision 2 (ChatGPT-6): a trailing slash lists the
        # folder, and the first entry wins — b.png is the leaf even
        # though x.png is also there. a.png is there so the test
        # only passes if the explicit step resolves — the extension
        # search would pick a.png first.
        folder = self._pack("P", _pack_ini(Banner="art/"),
                            files=["a.png", "b.png"])
        (folder / "art").mkdir()
        (folder / "art" / "b.png").write_bytes(b"x")
        (folder / "art" / "x.png").write_bytes(b"x")
        self.assertEqual(self._info("P").banner_path,
                         self.root / "P" / "b.png")

    def test_a_trailing_slash_whose_first_entry_is_a_folder_blocks(self):
        # Revision 2 (ChatGPT-6): the first entry of the listed
        # folder wins even when it is a folder — 0dir sorts before
        # x.png, so the leaf is a folder and no banner shows, even
        # though x.png sits in the pack folder.
        folder = self._pack("P", _pack_ini(Banner="art/"),
                            files=["x.png", "banner.png"])
        (folder / "art").mkdir()
        (folder / "art" / "0dir").mkdir()
        (folder / "art" / "x.png").write_bytes(b"x")
        self.assertIsNone(self._info("P").banner_path)

    def test_a_named_subfolder_in_only_one_root_still_resolves(self):
        # Revision 2 (CoPilot): the named folder need only exist
        # in one root — roots where a path component is absent are
        # dropped, and the surviving root's listing wins. a.png is
        # there so the test only passes if the explicit step
        # resolves — the extension search would pick a.png first.
        second = self.base / "Second"
        second.mkdir()
        self._pack("P", _pack_ini(Banner="art/b.png"), files=["a.png"])
        folder2 = second / "P"
        folder2.mkdir()
        (folder2 / "art").mkdir()
        (folder2 / "art" / "b.png").write_bytes(b"x")
        (folder2 / "b.png").write_bytes(b"x")
        info = packs.read_pack_data(["P"], [self.root, second])["P"]
        self.assertEqual(info.banner_path, second / "P" / "b.png")

    def test_a_case_variant_leaf_across_roots_uses_the_file(self):
        # Revision 2 (CoPilot): the leaf lookup is case-insensitive
        # across roots — art/B.PNG in the first root resolves to
        # the second root's b.png. a.png is there so the test only
        # passes if the explicit step resolves — the extension
        # search would pick a.png first.
        second = self.base / "Second"
        second.mkdir()
        folder = self._pack("P", _pack_ini(Banner="art/b.png"),
                            files=["a.png"])
        (folder / "art").mkdir()
        (folder / "art" / "B.PNG").write_bytes(b"x")
        folder2 = second / "P"
        folder2.mkdir()
        (folder2 / "b.png").write_bytes(b"x")
        info = packs.read_pack_data(["P"], [self.root, second])["P"]
        self.assertEqual(info.banner_path, second / "P" / "b.png")

    def test_an_explicit_banner_with_a_dot_dot_pair_collapses(self):
        # Issue #315, case 4: art/../b.png collapses to b.png, so
        # the pack folder's b.png shows. a.png is there so the test
        # only passes if the collapsed value resolves — the
        # extension search would pick a.png first.
        self._pack("P", _pack_ini(Banner="art/../b.png"),
                   files=["a.png", "b.png"])
        self.assertEqual(self._info("P").banner_path,
                         self.root / "P" / "b.png")

    def test_a_dot_slash_value_alone_lists_the_pack_folder(self):
        # Issue #315, case 5: ./ alone lists the pack folder, and
        # the first entry is the 0Song folder — a folder is a
        # placeholder, not a banner, so no banner shows.
        folder = self._pack("P", _pack_ini(Banner="./"),
                            files=["a.png"])
        (folder / "0Song").mkdir()
        self.assertIsNone(self._info("P").banner_path)

    def test_a_slash_value_alone_uses_the_first_entry(self):
        # Issue #315, case 6: / alone lists the pack folder, and
        # the first entry is Pack.ini — the game uses it, and it is
        # not an image, so the strip shows the placeholder. The
        # banner path is still Pack.ini: the image cache fails the
        # open gracefully.
        self._pack("P", _pack_ini(Banner="/"), files=["zz.png"])
        self.assertEqual(self._info("P").banner_path,
                         self.root / "P" / "Pack.ini")

    def test_an_explicit_banner_leaf_that_is_a_folder_in_one_root_uses_the_file(self):
        # Issue #315: the leaf lookup takes the first root where
        # the leaf is a file — the game opens the banner path
        # through the mounts, moving on when an open fails, though
        # whether the Windows runtime fails to open a directory
        # this way is unverified. (Issue #316 covers the same
        # question for the extension and beside-the-folder steps.)
        second = self.base / "Second"
        second.mkdir()
        folder = self._pack("P", _pack_ini(Banner="b.png"))
        (folder / "b.png").mkdir()
        folder2 = second / "P"
        folder2.mkdir()
        (folder2 / "b.png").write_bytes(b"x")
        info = packs.read_pack_data(["P"], [self.root, second])["P"]
        self.assertEqual(info.banner_path, second / "P" / "b.png")

    def test_an_explicit_banner_with_a_dot_folder_resolves(self):
        # A leading ./ is not a folder in the rule's sense: the
        # game's normalized path is the pack folder itself, so the
        # file resolves and shows. a.png is there so the test only
        # passes if the explicit value resolves — the extension
        # search would pick a.png first.
        self._pack("P", _pack_ini(Banner="./b.png"),
                   files=["a.png", "b.png"])
        self.assertEqual(self._info("P").banner_path,
                         self.root / "P" / "b.png")

    def test_a_split_pack_banner_uses_the_merged_listing(self):
        # Issue #307: the extension steps run over one merged
        # listing across the roots, sorted by lower-cased name — so
        # the second root's aaa.png wins over the first root's
        # zzz.png, not root order.
        second = self.base / "Second"
        second.mkdir()
        self._pack("P", files=["zzz.png"])
        folder2 = second / "P"
        folder2.mkdir()
        (folder2 / "aaa.png").write_bytes(b"x")
        info = packs.read_pack_data(["P"], [self.root, second])["P"]
        self.assertEqual(info.banner_path, second / "P" / "aaa.png")

    def test_extension_order_still_wins_across_roots(self):
        # The merged listing keeps the extension order: the second
        # root's .png beats the first root's .jpg.
        second = self.base / "Second"
        second.mkdir()
        self._pack("P", files=["banner.jpg"])
        folder2 = second / "P"
        folder2.mkdir()
        (folder2 / "banner.png").write_bytes(b"x")
        info = packs.read_pack_data(["P"], [self.root, second])["P"]
        self.assertEqual(info.banner_path, second / "P" / "banner.png")

    def test_a_beside_file_in_the_first_root_wins_over_a_folder_in_the_second(self):
        # Revision 3 (CoPilot, ChatGPT-6): the beside-the-folder step
        # takes the first root where P.png is a file. Both roots hold
        # a P.png file here, so the first root's file must win —
        # reversing the traversal would return the second root's.
        second = self.base / "Second"
        second.mkdir()
        self._pack("P")
        (self.root / "P.png").write_bytes(b"x")
        folder2 = second / "P"
        folder2.mkdir()
        (second / "P.png").write_bytes(b"y")
        info = packs.read_pack_data(["P"], [self.root, second])["P"]
        self.assertEqual(info.banner_path, self.root / "P.png")

    def test_a_folder_in_one_root_still_blocks_when_the_other_root_has_no_entry(self):
        # Revision 3 (CoPilot): the extension step blocks when no
        # root holds the name as a file — the second root having no
        # banner.png at all does not lift the block, so the search
        # does not fall through to other.jpg.
        second = self.base / "Second"
        second.mkdir()
        folder = self._pack("P")
        (folder / "banner.png").mkdir()
        folder2 = second / "P"
        folder2.mkdir()
        (folder2 / "other.jpg").write_bytes(b"x")
        info = packs.read_pack_data(["P"], [self.root, second])["P"]
        self.assertIsNone(info.banner_path)

    def test_a_folder_beside_the_pack_blocks_when_the_other_root_has_no_entry(self):
        # Revision 3 (CoPilot): the beside-the-folder step blocks
        # when no root holds P.png as a file — the second root having
        # no P.png at all does not lift the block, so the search does
        # not fall through to P.jpg.
        second = self.base / "Second"
        second.mkdir()
        self._pack("P")
        (self.root / "P.png").mkdir()
        folder2 = second / "P"
        folder2.mkdir()
        (second / "P.jpg").write_bytes(b"x")
        info = packs.read_pack_data(["P"], [self.root, second])["P"]
        self.assertIsNone(info.banner_path)

    def test_a_folder_in_one_root_does_not_block_a_file_in_another(self):
        # Issue #316: the merged listing gives one name, and the
        # first root where that name is a file wins — the first
        # root's banner.png folder does not block the second root's
        # banner.png file. other.jpg is there so the test only
        # passes if the .png file is found, not by falling through.
        second = self.base / "Second"
        second.mkdir()
        folder = self._pack("P")
        (folder / "banner.png").mkdir()
        folder2 = second / "P"
        folder2.mkdir()
        (folder2 / "banner.png").write_bytes(b"x")
        (folder2 / "other.jpg").write_bytes(b"x")
        info = packs.read_pack_data(["P"], [self.root, second])["P"]
        self.assertEqual(info.banner_path, second / "P" / "banner.png")

    def test_a_folder_in_every_root_still_blocks_the_search(self):
        # Issue #316: a folder with no file anywhere still blocks —
        # the name is a folder in both roots, so no banner shows
        # and the search does not fall through to other.jpg.
        second = self.base / "Second"
        second.mkdir()
        folder = self._pack("P")
        (folder / "banner.png").mkdir()
        folder2 = second / "P"
        folder2.mkdir()
        (folder2 / "banner.png").mkdir()
        (folder2 / "other.jpg").write_bytes(b"x")
        info = packs.read_pack_data(["P"], [self.root, second])["P"]
        self.assertIsNone(info.banner_path)

    def test_a_file_in_the_first_root_still_wins_over_a_folder_in_the_second(self):
        # Issue #316: the lookup is in root order — the first root's
        # banner.png file wins over the second root's folder of the
        # same name.
        second = self.base / "Second"
        second.mkdir()
        folder = self._pack("P")
        (folder / "banner.png").write_bytes(b"x")
        folder2 = second / "P"
        folder2.mkdir()
        (folder2 / "banner.png").mkdir()
        info = packs.read_pack_data(["P"], [self.root, second])["P"]
        self.assertEqual(info.banner_path, self.root / "P" / "banner.png")

    def test_a_folder_beside_the_pack_does_not_block_a_file_in_another(self):
        # Issue #316: the beside-the-folder step takes the first root
        # where P.png is a file — the first root's P.png folder does
        # not block the second root's P.png file.
        second = self.base / "Second"
        second.mkdir()
        self._pack("P")
        (self.root / "P.png").mkdir()
        folder2 = second / "P"
        folder2.mkdir()
        (second / "P.png").write_bytes(b"x")
        info = packs.read_pack_data(["P"], [self.root, second])["P"]
        self.assertEqual(info.banner_path, second / "P.png")

    def test_a_folder_beside_the_pack_in_every_root_still_blocks(self):
        # Issue #316: a P.png folder beside the pack in both roots
        # blocks — the search does not fall through to the P.jpg
        # file, matching the game's element-0 rule.
        second = self.base / "Second"
        second.mkdir()
        self._pack("P")
        (self.root / "P.png").mkdir()
        folder2 = second / "P"
        folder2.mkdir()
        (second / "P.png").mkdir()
        (second / "P.jpg").write_bytes(b"x")
        info = packs.read_pack_data(["P"], [self.root, second])["P"]
        self.assertIsNone(info.banner_path)

    def test_a_file_beside_the_pack_is_found_in_a_root_without_the_pack_folder(self):
        # Issue #337: the beside step looks in every root, so a
        # P.png file beside the pack in a root with no P/ folder
        # is found — the old code never visited that root.
        second = self.base / "Second"
        second.mkdir()
        self._pack("P")
        (second / "P.png").write_bytes(b"x")
        info = packs.read_pack_data(["P"], [self.root, second])["P"]
        self.assertEqual(info.banner_path, second / "P.png")

    def test_a_beside_folder_does_not_block_a_file_in_a_root_without_the_pack(self):
        # Issue #337: the first root's P.png folder beside the pack
        # does not block the second root's P.png file, even though
        # the second root holds no P/ folder.
        second = self.base / "Second"
        second.mkdir()
        self._pack("P")
        (self.root / "P.png").mkdir()
        (second / "P.png").write_bytes(b"x")
        info = packs.read_pack_data(["P"], [self.root, second])["P"]
        self.assertEqual(info.banner_path, second / "P.png")

    def test_first_root_beside_file_beats_a_file_in_a_root_without_the_pack(self):
        # Issue #337: both roots hold a P.png file beside the pack,
        # so the first root's wins — reversing the beside traversal
        # would return the second root's.
        second = self.base / "Second"
        second.mkdir()
        self._pack("P")
        (self.root / "P.png").write_bytes(b"x")
        (second / "P.png").write_bytes(b"y")
        info = packs.read_pack_data(["P"], [self.root, second])["P"]
        self.assertEqual(info.banner_path, self.root / "P.png")

    def test_a_beside_file_beats_a_folder_in_a_root_without_the_pack_folder(self):
        # Issue #337: the first root's P.png file beside the pack
        # beats the second root's P.png folder, even though the
        # second root holds no P/ folder.
        second = self.base / "Second"
        second.mkdir()
        self._pack("P")
        (self.root / "P.png").write_bytes(b"x")
        (second / "P.png").mkdir()
        info = packs.read_pack_data(["P"], [self.root, second])["P"]
        self.assertEqual(info.banner_path, self.root / "P.png")

    def test_a_folder_in_a_root_without_the_pack_folder_still_blocks(self):
        # Issue #337: a P.png folder beside the pack in a root with
        # no P/ folder still blocks — the search does not fall
        # through to the P.jpg file beside the pack in the first
        # root, matching the game's element-0 rule.
        second = self.base / "Second"
        second.mkdir()
        self._pack("P")
        (self.root / "P.jpg").write_bytes(b"x")
        (second / "P.png").mkdir()
        info = packs.read_pack_data(["P"], [self.root, second])["P"]
        self.assertIsNone(info.banner_path)

    def test_a_jpg_beside_the_pack_is_found_in_a_root_without_the_pack_folder(self):
        # Revision 2 (CoPilot): the all-roots beside search is not
        # just for .png — a P.jpg file beside the pack in a root
        # with no P/ folder is found too.
        second = self.base / "Second"
        second.mkdir()
        self._pack("P")
        (second / "P.jpg").write_bytes(b"x")
        info = packs.read_pack_data(["P"], [self.root, second])["P"]
        self.assertEqual(info.banner_path, second / "P.jpg")

    def test_a_beside_file_without_the_pack_folder_matches_case_insensitively(self):
        # Revision 2 (CoPilot): the beside lookup in a root with
        # no P/ folder is case-insensitive like the in-pack one —
        # an exact-case check would miss p.PNG.
        second = self.base / "Second"
        second.mkdir()
        self._pack("P")
        (second / "p.PNG").write_bytes(b"x")
        info = packs.read_pack_data(["P"], [self.root, second])["P"]
        self.assertEqual(info.banner_path, second / "p.PNG")

    def test_a_beside_file_in_a_root_without_the_pack_folder_wins_by_root_order(self):
        # Revision 2 (CoPilot): root order is global, not
        # pack-holding roots first — the first root's P.png file
        # wins even though the first root holds no P/ folder.
        second = self.base / "Second"
        second.mkdir()
        (self.root / "P.png").write_bytes(b"x")
        folder2 = second / "P"
        folder2.mkdir()
        (second / "P.png").write_bytes(b"y")
        info = packs.read_pack_data(["P"], [self.root, second])["P"]
        self.assertEqual(info.banner_path, self.root / "P.png")

    def test_an_explicit_banner_with_a_leading_slash_resolves(self):
        # Revision 4 (Claude's re-review): a leading / is stripped
        # like a leading ./, so /b.png resolves — and a.png is there
        # so the test only passes if the explicit value resolves.
        self._pack("P", _pack_ini(Banner="/b.png"),
                   files=["a.png", "b.png"])
        self.assertEqual(self._info("P").banner_path,
                         self.root / "P" / "b.png")

    def test_an_explicit_banner_with_a_backslash_dot_folder_resolves(self):
        # Revision 4 (Claude's re-review): a leading .\ is stripped
        # like a leading ./, so .\b.png resolves — and a.png is there
        # so the test only passes if the explicit value resolves.
        self._pack("P", _pack_ini(Banner=".\\b.png"),
                   files=["a.png", "b.png"])
        self.assertEqual(self._info("P").banner_path,
                         self.root / "P" / "b.png")

    def test_an_explicit_banner_in_upper_case_resolves(self):
        # Revision 4 (Claude's re-review): the explicit value is
        # matched lower-cased, so B.PNG resolves — and a.png is there
        # so the test only passes if the explicit value matches.
        self._pack("P", _pack_ini(Banner="B.PNG"),
                   files=["a.png", "b.png"])
        self.assertEqual(self._info("P").banner_path,
                         self.root / "P" / "b.png")

    def test_an_explicit_wildcard_uses_the_merged_listing(self):
        # Issue #307, Revision 2: an explicit wildcard value is
        # matched against the merged listing, so the second root's
        # ba.png wins over the first root's bz.png — the per-folder
        # loop would take the first root's match. aa.png is there so
        # the test only passes if the wildcard matches: without it
        # the extension search would pick aa.png first (Revision 4,
        # Claude's re-review — the old layout passed with the
        # wildcard step removed).
        second = self.base / "Second"
        second.mkdir()
        self._pack("P", _pack_ini(Banner="b*.png"), files=["bz.png"])
        folder2 = second / "P"
        folder2.mkdir()
        (folder2 / "ba.png").write_bytes(b"x")
        (folder2 / "aa.png").write_bytes(b"x")
        info = packs.read_pack_data(["P"], [self.root, second])["P"]
        self.assertEqual(info.banner_path, second / "P" / "ba.png")

    def test_a_same_name_file_in_both_roots_keeps_the_first(self):
        # De-duplication is first root's copy wins, pinned for a
        # file-vs-file collision rather than only via a folder:
        # root1's banner.png is the banner even though root2 holds
        # the same name.
        second = self.base / "Second"
        second.mkdir()
        self._pack("P", files=["banner.png"])
        folder2 = second / "P"
        folder2.mkdir()
        (folder2 / "banner.png").write_bytes(b"y")
        info = packs.read_pack_data(["P"], [self.root, second])["P"]
        self.assertEqual(info.banner_path, self.root / "P" / "banner.png")

    def test_a_case_variant_name_in_the_second_root_does_not_win(self):
        # De-duplication is case-insensitive: root2's Banner.png is
        # the same name as root1's banner.png, so the first root's
        # copy wins.
        second = self.base / "Second"
        second.mkdir()
        self._pack("P", files=["banner.png"])
        folder2 = second / "P"
        folder2.mkdir()
        (folder2 / "Banner.png").write_bytes(b"y")
        info = packs.read_pack_data(["P"], [self.root, second])["P"]
        self.assertEqual(info.banner_path, self.root / "P" / "banner.png")

    def test_a_split_pack_banner_sorts_case_insensitively_across_roots(self):
        # Zebra.png in the first root and apple.png in the second:
        # the merged listing sorts case-insensitively, so apple.png
        # wins.
        second = self.base / "Second"
        second.mkdir()
        self._pack("P", files=["Zebra.png"])
        folder2 = second / "P"
        folder2.mkdir()
        (folder2 / "apple.png").write_bytes(b"x")
        info = packs.read_pack_data(["P"], [self.root, second])["P"]
        self.assertEqual(info.banner_path, second / "P" / "apple.png")

    def test_a_banner_only_in_the_second_root_is_found(self):
        # The banner search takes the merged view of a pack split
        # across roots, not just the first root's folder.
        second = self.base / "Second"
        second.mkdir()
        self._pack("P")
        folder2 = second / "P"
        folder2.mkdir()
        (folder2 / "banner.png").write_bytes(b"x")
        info = packs.read_pack_data(["P"], [self.root, second])["P"]
        self.assertEqual(info.banner_path, second / "P" / "banner.png")

    def test_banner_beside_the_pack_folder(self):
        self._pack("P")
        (self.root / "P.png").write_bytes(b"x")
        self.assertEqual(self._info("P").banner_path, self.root / "P.png")

    def test_no_banner_anywhere(self):
        self._pack("P")
        self.assertIsNone(self._info("P").banner_path)

    def test_banner_match_is_case_insensitive(self):
        self._pack("P", files=["BANNER.PNG"])
        self.assertEqual(self._info("P").banner_path,
                         self.root / "P" / "BANNER.PNG")

    def test_macos_companion_file_does_not_win(self):
        # A macOS `._banner.png` sorts before `banner.png` but is an
        # AppleDouble companion, not an image.
        self._pack("P", files=["._banner.png", "banner.png"])
        self.assertEqual(self._info("P").banner_path,
                         self.root / "P" / "banner.png")


class SeriesBannerTests(unittest.TestCase):
    """The series banner resolution (SongManager.cpp:399-413,834-857)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.root = self.base / "Songs"
        self.root.mkdir()

    def _pack(self, name, series, series_banner=None, banner_file=None):
        folder = self.root / name
        folder.mkdir(exist_ok=True)
        fields = {"Series": series}
        if series_banner is not None:
            fields["SeriesBanner"] = series_banner
        (folder / "Pack.ini").write_text(_pack_ini(**fields))
        if banner_file is not None:
            (folder / banner_file).write_bytes(b"x")
        return folder

    def _infos(self, *names):
        data = packs.read_pack_data(list(names), [self.root])
        return [data[name] for name in names]

    def test_first_pack_in_byte_order_whose_value_resolves_wins(self):
        # "Zeta" sorts before "alpha" in byte order ('Z' < 'a'), but
        # after it case-insensitively — so both packs must resolve, and
        # Zeta's banner must win.
        self._pack("alpha", "S", series_banner="series.png")
        self._pack("Zeta", "S", series_banner="series.png")
        (self.root / "alpha" / "series.png").write_bytes(b"x")
        (self.root / "Zeta" / "series.png").write_bytes(b"x")
        infos = self._infos("alpha", "Zeta")
        self.assertEqual(packs.resolve_series_banner("S", infos),
                         self.root / "Zeta" / "series.png")

    def test_a_value_that_resolves_to_nothing_is_skipped(self):
        self._pack("A", "S", series_banner="missing.png")
        self._pack("B", "S", series_banner="series.png")
        (self.root / "B" / "series.png").write_bytes(b"x")
        infos = self._infos("A", "B")
        self.assertEqual(packs.resolve_series_banner("S", infos),
                         self.root / "B" / "series.png")

    def test_a_trailing_slash_value_lists_the_folder(self):
        # Issue #315: a trailing slash lists the folder it names
        # (RageUtil_FileDB.cpp:597), so the folder's first entry
        # resolves — here a .png, which shows. z.png is there so
        # the test pins the first entry winning, not just any entry.
        folder = self._pack("A", "S", series_banner="art/")
        (folder / "art").mkdir()
        (folder / "art" / "series.png").write_bytes(b"x")
        (folder / "art" / "z.png").write_bytes(b"x")
        infos = self._infos("A")
        self.assertEqual(packs.resolve_series_banner("S", infos),
                         self.root / "A" / "art" / "series.png")

    def test_a_trailing_slash_whose_first_entry_is_a_folder_blocks(self):
        # Revision 2 (ChatGPT-6): the first entry of the listed
        # folder wins even when it is a folder — 0dir sorts before
        # series.png, so the value resolves to a folder and the
        # series has no banner.
        folder = self._pack("A", "S", series_banner="art/")
        (folder / "art").mkdir()
        (folder / "art" / "0dir").mkdir()
        (folder / "art" / "series.png").write_bytes(b"x")
        infos = self._infos("A")
        self.assertIsNone(packs.resolve_series_banner("S", infos))

    def test_fallback_is_the_first_packs_banner_without_skipping(self):
        # No SeriesBanner anywhere: the alphabetically-first pack's
        # ordinary banner, even when that pack has none.
        self._pack("A", "S")
        self._pack("B", "S", banner_file="banner.png")
        infos = self._infos("A", "B")
        self.assertIsNone(packs.resolve_series_banner("S", infos))

    def test_fallback_uses_the_first_packs_banner_when_it_has_one(self):
        self._pack("A", "S", banner_file="banner.png")
        self._pack("B", "S", banner_file="banner.jpg")
        infos = self._infos("A", "B")
        self.assertEqual(packs.resolve_series_banner("S", infos),
                         self.root / "A" / "banner.png")

    def test_a_folder_counts_as_resolved_but_shows_a_placeholder(self):
        self._pack("A", "S", series_banner="art")
        (self.root / "A" / "art").mkdir()
        self._pack("B", "S", series_banner="series.png")
        (self.root / "B" / "series.png").write_bytes(b"x")
        infos = self._infos("A", "B")
        # A's folder blocks B, and the folder is a placeholder.
        self.assertIsNone(packs.resolve_series_banner("S", infos))

    def test_a_wildcard_value_resolves(self):
        self._pack("A", "S", series_banner="series-banner.*")
        (self.root / "A" / "series-banner.png").write_bytes(b"x")
        infos = self._infos("A")
        self.assertEqual(packs.resolve_series_banner("S", infos),
                         self.root / "A" / "series-banner.png")

    def test_a_wildcard_value_skips_a_macos_companion_file(self):
        self._pack("A", "S", series_banner="*.png")
        (self.root / "A" / "._banner.png").write_bytes(b"x")
        (self.root / "A" / "banner.png").write_bytes(b"x")
        infos = self._infos("A")
        self.assertEqual(packs.resolve_series_banner("S", infos),
                         self.root / "A" / "banner.png")

    def test_brackets_in_a_wildcard_pattern_are_literal(self):
        # The engine's wildcard is `*` only: `series[1]*.png` must
        # match `series[1]-banner.png` and must NOT match
        # `series1-banner.png` (fnmatch would treat [1] as a class
        # matching "1", and the shorter name sorts first).
        self._pack("A", "S", series_banner="series[1]*.png")
        (self.root / "A" / "series1-banner.png").write_bytes(b"x")
        (self.root / "A" / "series[1]-banner.png").write_bytes(b"x")
        infos = self._infos("A")
        self.assertEqual(packs.resolve_series_banner("S", infos),
                         self.root / "A" / "series[1]-banner.png")

    def test_a_trailing_slash_value_merges_the_folder_across_roots(self):
        # Issue #335: with art/ in both roots, the merged listing's
        # first entry wins — a.png from the second root beats z.png
        # from the first, where the old first-root-with-a-match
        # search returned z.png.
        second = self.base / "Second"
        second.mkdir()
        self._pack("A", "S", series_banner="art/")
        (self.root / "A" / "art").mkdir()
        (self.root / "A" / "art" / "z.png").write_bytes(b"x")
        (second / "A").mkdir()
        (second / "A" / "art").mkdir()
        (second / "A" / "art" / "a.png").write_bytes(b"x")
        data = packs.read_pack_data(["A"], [self.root, second])
        self.assertEqual(packs.resolve_series_banner("S", [data["A"]]),
                         second / "A" / "art" / "a.png")

    def test_a_wildcard_value_merges_the_folder_across_roots(self):
        # Issue #335: the same merged ordering for a wildcard —
        # a.png from the second root beats z.png from the first.
        second = self.base / "Second"
        second.mkdir()
        self._pack("A", "S", series_banner="art/*.png")
        (self.root / "A" / "art").mkdir()
        (self.root / "A" / "art" / "z.png").write_bytes(b"x")
        (second / "A").mkdir()
        (second / "A" / "art").mkdir()
        (second / "A" / "art" / "a.png").write_bytes(b"x")
        data = packs.read_pack_data(["A"], [self.root, second])
        self.assertEqual(packs.resolve_series_banner("S", [data["A"]]),
                         second / "A" / "art" / "a.png")

    def test_a_plain_value_merges_the_folder_across_roots(self):
        # Issue #335: a plain value too — the first root's art/
        # has no a.png, so the merged listing finds the second
        # root's. This pins the dir-part walk surviving a root
        # that lacks the named file.
        second = self.base / "Second"
        second.mkdir()
        self._pack("A", "S", series_banner="art/a.png")
        (self.root / "A" / "art").mkdir()
        (self.root / "A" / "art" / "z.png").write_bytes(b"x")
        (second / "A").mkdir()
        (second / "A" / "art").mkdir()
        (second / "A" / "art" / "a.png").write_bytes(b"x")
        data = packs.read_pack_data(["A"], [self.root, second])
        self.assertEqual(packs.resolve_series_banner("S", [data["A"]]),
                         second / "A" / "art" / "a.png")

    def test_a_folder_in_the_first_root_blocks_a_file_in_the_second(self):
        # Issue #335: the merged listing de-duplicates
        # case-insensitively keeping the first root's copy, so a
        # folder named a.png in the first root blocks the file of
        # the same name in the second root. Series banner paths
        # are not pre-cached, so the game's IsAFile check sees the
        # first root's folder and shows the fallback (unlike pack
        # banners) — the test pins the right outcome (Claude,
        # executed correctness).
        second = self.base / "Second"
        second.mkdir()
        self._pack("A", "S", series_banner="art/")
        (self.root / "A" / "art").mkdir()
        (self.root / "A" / "art" / "a.png").mkdir()
        (second / "A").mkdir()
        (second / "A" / "art").mkdir()
        (second / "A" / "art" / "a.png").write_bytes(b"x")
        data = packs.read_pack_data(["A"], [self.root, second])
        self.assertIsNone(
            packs.resolve_series_banner("S", [data["A"]]))

    def test_a_dir_part_that_is_a_file_in_one_root_is_dropped(self):
        # CoPilot (static test-adequacy): the walk drops a parent
        # where the dir part is a file, keeping the root where it
        # is a directory — so the second root's file resolves.
        second = self.base / "Second"
        second.mkdir()
        self._pack("A", "S", series_banner="art/a.png")
        (self.root / "A" / "art").write_bytes(b"x")
        (second / "A").mkdir()
        (second / "A" / "art").mkdir()
        (second / "A" / "art" / "a.png").write_bytes(b"x")
        data = packs.read_pack_data(["A"], [self.root, second])
        self.assertEqual(packs.resolve_series_banner("S", [data["A"]]),
                         second / "A" / "art" / "a.png")

    def test_a_file_dir_part_is_dropped_for_a_trailing_slash_value(self):
        # CoPilot: the same walk rule for a trailing slash — the
        # first root's `art` file drops out, so the second root's
        # folder lists its first entry.
        second = self.base / "Second"
        second.mkdir()
        self._pack("A", "S", series_banner="art/")
        (self.root / "A" / "art").write_bytes(b"x")
        (second / "A").mkdir()
        (second / "A" / "art").mkdir()
        (second / "A" / "art" / "a.png").write_bytes(b"x")
        data = packs.read_pack_data(["A"], [self.root, second])
        self.assertEqual(packs.resolve_series_banner("S", [data["A"]]),
                         second / "A" / "art" / "a.png")

    def test_a_folder_blocks_a_file_in_the_second_for_a_plain_value(self):
        # Issue #335, Claude (executed correctness): the plain-value
        # analogue of the trailing-slash folder-blocks case. Series
        # banner paths are not pre-cached, so the game's IsAFile
        # check sees the first root's folder and shows the fallback
        # (unlike pack banners) — the merged listing keeps the
        # first root's folder, so the series has no banner.
        second = self.base / "Second"
        second.mkdir()
        self._pack("A", "S", series_banner="art/a.png")
        (self.root / "A" / "art").mkdir()
        (self.root / "A" / "art" / "a.png").mkdir()
        (second / "A").mkdir()
        (second / "A" / "art").mkdir()
        (second / "A" / "art" / "a.png").write_bytes(b"x")
        data = packs.read_pack_data(["A"], [self.root, second])
        self.assertIsNone(
            packs.resolve_series_banner("S", [data["A"]]))

    def test_a_dir_part_matches_case_insensitively_across_roots(self):
        # CoPilot: the dir-part walk matches case-insensitively —
        # `art` finds `Art` in both roots, and the merged listing
        # orders a.png before z.png.
        second = self.base / "Second"
        second.mkdir()
        self._pack("A", "S", series_banner="art/")
        (self.root / "A" / "Art").mkdir()
        (self.root / "A" / "Art" / "z.png").write_bytes(b"x")
        (second / "A").mkdir()
        (second / "A" / "Art").mkdir()
        (second / "A" / "Art" / "a.png").write_bytes(b"x")
        data = packs.read_pack_data(["A"], [self.root, second])
        self.assertEqual(packs.resolve_series_banner("S", [data["A"]]),
                         second / "A" / "Art" / "a.png")

    def test_a_mask_matches_case_insensitively_across_roots(self):
        # CoPilot: the mask matches case-insensitively too —
        # `A.PNG` finds `a.png`.
        second = self.base / "Second"
        second.mkdir()
        self._pack("A", "S", series_banner="art/A.PNG")
        (self.root / "A" / "art").mkdir()
        (second / "A").mkdir()
        (second / "A" / "art").mkdir()
        (second / "A" / "art" / "a.png").write_bytes(b"x")
        data = packs.read_pack_data(["A"], [self.root, second])
        self.assertEqual(packs.resolve_series_banner("S", [data["A"]]),
                         second / "A" / "art" / "a.png")

    def test_a_dot_part_is_skipped(self):
        # CoPilot: a `.` part is skipped by the walk, so
        # `art/./a.png` resolves like `art/a.png`.
        self._pack("A", "S", series_banner="art/./a.png")
        (self.root / "A" / "art").mkdir()
        (self.root / "A" / "art" / "a.png").write_bytes(b"x")
        infos = self._infos("A")
        self.assertEqual(packs.resolve_series_banner("S", infos),
                         self.root / "A" / "art" / "a.png")

    def test_a_dotdot_part_does_not_resolve(self):
        # CoPilot: `..` is not collapsed (unlike the game) and is
        # not a real directory name, so the walk finds no parent
        # and the value resolves to nothing.
        self._pack("A", "S", series_banner="art/../a.png")
        (self.root / "A" / "art").mkdir()
        (self.root / "A" / "art" / "a.png").write_bytes(b"x")
        infos = self._infos("A")
        self.assertIsNone(packs.resolve_series_banner("S", infos))

    def test_a_series_with_no_packs_has_no_banner(self):
        self.assertIsNone(packs.resolve_series_banner("S", []))


class GroupPacksTests(unittest.TestCase):
    """Sort-then-group-by-runs (D9, G2)."""

    def _info(self, pack, series, folder=True, sort_title=None):
        return packs.PackInfo(
            pack=pack, series=series,
            sort_title=sort_title if sort_title is not None else pack,
            folder=Path("/Songs") / pack if folder else None)

    def test_case_variant_series_give_repeated_parent_rows(self):
        infos = [
            self._info("A", "ITL Online", sort_title="A"),
            self._info("B", "ITL online", sort_title="B"),
            self._info("C", "ITL Online", sort_title="C"),
        ]
        groups = packs.group_packs(infos)
        self.assertEqual([g.series for g in groups],
                         ["ITL Online", "ITL online", "ITL Online"])
        self.assertEqual([[p.pack for p in g.packs] for g in groups],
                         [["A"], ["B"], ["C"]])

    def test_packs_inside_a_series_sort_by_sort_title(self):
        infos = [
            self._info("Zebra", "S", sort_title="Zebra"),
            self._info("Alpha", "S", sort_title="Alpha"),
        ]
        groups = packs.group_packs(infos)
        self.assertEqual(len(groups), 1)
        self.assertEqual([p.pack for p in groups[0].packs],
                         ["Alpha", "Zebra"])

    def test_no_series_packs_sit_under_one_group(self):
        infos = [
            self._info("B", "S"),
            self._info("No1", ""),
            self._info("A", "S"),
            self._info("No2", ""),
        ]
        groups = packs.group_packs(infos)
        self.assertEqual([g.series for g in groups], ["S", ""])
        self.assertEqual([p.pack for p in groups[1].packs],
                         ["No1", "No2"])

    def test_unknown_packs_sit_under_one_group_last(self):
        infos = [
            self._info("Ghost", "", folder=False),
            self._info("A", "S"),
        ]
        groups = packs.group_packs(infos)
        self.assertEqual([g.series for g in groups], ["S", None])
        self.assertEqual([p.pack for p in groups[1].packs], ["Ghost"])


class OrderedSongsTests(unittest.TestCase):
    """The ordered-songs seam for Previous/Next (issue #263)."""

    def _row(self, pack, folder, title, subtitle=""):
        # "Course path" is the song directory, as the cache reader
        # stores it — not the .sm file path.
        return {"Pack": pack, "Course path": f"{pack}/{folder}",
                "Title": title, "Subtitle": subtitle}

    def test_songs_inside_a_pack_sort_by_the_title_rule(self):
        data = {
            "P": packs.PackInfo(pack="P", series="S", sort_title="P",
                                folder=Path("/Songs/P")),
        }
        rows = [
            self._row("P", "Zebra", "Zebra"),
            self._row("P", "Alpha", "Alpha"),
            self._row("P", "Beta", "Beta", subtitle="Zed"),
            self._row("P", "Beta2", "Beta", subtitle="Alpha"),
        ]
        entries = packs.ordered_songs(rows, data)
        self.assertEqual([e.song_folder for e in entries],
                         ["P/Alpha", "P/Beta2", "P/Beta", "P/Zebra"])

    def test_a_song_with_no_subtitle_sorts_before_the_same_title_with_one(self):
        # The engine's MakeSortString returns "" for an empty string,
        # so a song with no subtitle sorts before the same title with
        # one (a "Butterfly" before a "Butterfly (Remix)").
        data = {
            "P": packs.PackInfo(pack="P", series="S", sort_title="P",
                                folder=Path("/Songs/P")),
        }
        rows = [self._row("P", "Remix", "Butterfly", subtitle="Remix"),
                self._row("P", "Plain", "Butterfly")]
        entries = packs.ordered_songs(rows, data)
        self.assertEqual([e.song_folder for e in entries],
                         ["P/Plain", "P/Remix"])

    def test_a_symbol_first_title_sorts_last(self):
        data = {
            "P": packs.PackInfo(pack="P", series="S", sort_title="P",
                                folder=Path("/Songs/P")),
        }
        rows = [self._row("P", "Sym", "!Bang"),
                self._row("P", "Plain", "Apple")]
        entries = packs.ordered_songs(rows, data)
        self.assertEqual([e.song_folder for e in entries],
                         ["P/Plain", "P/Sym"])

    def test_songs_group_by_folder_not_by_chart(self):
        data = {
            "P": packs.PackInfo(pack="P", series="S", sort_title="P",
                                folder=Path("/Songs/P")),
        }
        rows = [self._row("P", "One", "One"),
                dict(self._row("P", "One", "One"), Difficulty="Hard")]
        entries = packs.ordered_songs(rows, data)
        self.assertEqual(len(entries), 1)
        self.assertEqual(len(entries[0].rows), 2)

    def test_three_songs_in_one_pack_stay_separate(self):
        # Real-shape directory paths: three songs in one pack are
        # three entries, not one merged entry.
        data = {
            "P": packs.PackInfo(pack="P", series="S", sort_title="P",
                                folder=Path("/Songs/P")),
        }
        rows = [self._row("P", "Alpha", "Alpha"),
                self._row("P", "Beta", "Beta"),
                self._row("P", "Gamma", "Gamma")]
        entries = packs.ordered_songs(rows, data)
        self.assertEqual(len(entries), 3)
        self.assertEqual([e.song_folder for e in entries],
                         ["P/Alpha", "P/Beta", "P/Gamma"])

    def test_packs_follow_the_group_order(self):
        data = {
            "B": packs.PackInfo(pack="B", series="S", sort_title="B",
                                folder=Path("/Songs/B")),
            "A": packs.PackInfo(pack="A", series="S", sort_title="A",
                                folder=Path("/Songs/A")),
        }
        rows = [self._row("B", "Song", "Song"),
                self._row("A", "Song", "Song")]
        entries = packs.ordered_songs(rows, data)
        self.assertEqual([e.pack for e in entries], ["A", "B"])

    def test_unknown_packs_keep_their_rows_after_the_grouped_packs(self):
        data = {
            "A": packs.PackInfo(pack="A", series="S", sort_title="A",
                                folder=Path("/Songs/A")),
        }
        rows = [self._row("Zed", "Song", "Song"),
                self._row("A", "Song", "Song")]
        entries = packs.ordered_songs(rows, data)
        self.assertEqual([e.pack for e in entries], ["A", "Zed"])


class CorpusShapeTests(unittest.TestCase):
    """The corpus numbers from Proposal 0025 §2 as acceptance data.

    207 packs, 185 with a Series, 10 distinct series, 1 one-pack
    series, 0 SeriesBanner= values — reproduced synthetically, so the
    module's counts match the shape of the owner's library.
    """

    def test_corpus_shape_counts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "Songs"
            root.mkdir()
            # 10 series; 9 with many packs, 1 with a single pack.
            series_packs = {}
            for i in range(8):
                series_packs[f"Series {i}"] = 20
            series_packs["Series 8"] = 24
            series_packs["Solo Series"] = 1
            # 185 packs with a series, 22 without.
            pack_names = []
            for series, count in series_packs.items():
                for j in range(count):
                    name = f"{series} Pack {j}"
                    folder = root / name
                    folder.mkdir()
                    (folder / "Pack.ini").write_text(
                        _pack_ini(Series=series))
                    pack_names.append(name)
            for j in range(22):
                name = f"No Series Pack {j}"
                folder = root / name
                folder.mkdir()
                (folder / "Pack.ini").write_text(_pack_ini())
                pack_names.append(name)
            data = packs.read_pack_data(pack_names, [root])
            with_series = [i for i in data.values() if i.series]
            self.assertEqual(len(with_series), 185)
            self.assertEqual(len({i.series for i in with_series}), 10)
            groups = packs.group_packs(list(data.values()))
            solo = [g for g in groups if g.series == "Solo Series"]
            self.assertEqual(len(solo), 1)
            self.assertEqual(len(solo[0].packs), 1)
            self.assertEqual(
                sum(1 for i in data.values() if i.series_banner), 0)



class ArchiveBannerTests(unittest.TestCase):
    """Packages archive names in the explicit step (Proposal 0033)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.root = self.base / "Songs"
        self.root.mkdir()
        self.packages = self.base / "Packages"
        self.packages.mkdir()

    def _pack(self, banner, files=("banner.png",)):
        folder = self.root / "P"
        folder.mkdir(exist_ok=True)
        (folder / "Pack.ini").write_text(_pack_ini(Banner=banner))
        for filename in files:
            (folder / filename).write_bytes(b"x")
        return folder

    def _archive(self, entries, name="foo.zip", packages=None):
        path = (packages or self.packages) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(path, "w") as bundle:
            for entry in entries:
                bundle.writestr(entry, b"x")
        return path

    def _info(self, packages_dirs=None):
        return packs.read_pack_data(
            ["P"], [self.root], root_dirs=[self.base],
            packages_dirs=(packages_dirs if packages_dirs is not None
                           else [self.packages]))["P"]

    def test_archive_root_match_blocks_the_pack_banner(self):
        # The issue #343 reproduction.
        self._pack("../../x.png")
        self._archive(["x.png"])
        self.assertIsNone(self._info().banner_path)

    def test_archive_leaf_with_pack_folder_copy_displays_it(self):
        self._pack("../../x.png", files=("banner.png", "x.png"))
        self._archive(["x.png"])
        self.assertEqual(self._info().banner_path,
                         self.root / "P" / "x.png")

    def test_wildcard_merges_filesystem_and_archive_names(self):
        # The archive name sorts first in the one merged listing,
        # so its leaf wins and blocks; the ._* companion in the
        # archive is stripped by the same merge.
        self._pack("../../*.png")
        (self.base / "zebra.png").write_bytes(b"x")
        self._archive(["._apple.png", "apple.png"])
        self.assertIsNone(self._info().banner_path)

    def test_songs_tree_entry_joins_a_plain_value_listing(self):
        self._pack("*.png")
        self._archive(["Songs/P/aaa.png"])
        self.assertIsNone(self._info().banner_path)

    def test_subfolder_value_lists_archive_entries(self):
        self._pack("../../art/*.png")
        (self.base / "art").mkdir()
        self._archive(["art/x.png"])
        self.assertIsNone(self._info().banner_path)

    def test_archive_only_directory_blocks_the_fallback(self):
        # No physical art/ anywhere: the early return is gone.
        self._pack("../../art/*.png")
        self._archive(["art/x.png"])
        self.assertIsNone(self._info().banner_path)

    def test_archive_only_pack_directory(self):
        # Songs/Q exists only inside the archive; a value naming
        # it still lists and blocks.
        self._pack("../../Songs/Q/*.png")
        self._archive(["Songs/Q/aaa.png"])
        self.assertIsNone(self._info().banner_path)

    def test_no_archives_keeps_todays_behaviour(self):
        self._pack("../../x.png")
        self.assertEqual(self._info().banner_path,
                         self.root / "P" / "banner.png")
        self.assertEqual(self._info(packages_dirs=[]).banner_path,
                         self.root / "P" / "banner.png")

    def test_corrupt_archive_beside_a_good_one(self):
        self._pack("../../x.png")
        (self.packages / "broken.zip").write_bytes(b"junk")
        self._archive(["x.png"], name="good.zip")
        self.assertIsNone(self._info().banner_path)

    def test_shadowed_archive_name_does_not_block(self):
        self._pack("../../x.png")
        high = self.base / "high"
        low = self.base / "low"
        self._archive(["other.png"], packages=high)
        self._archive(["x.png"], packages=low)
        info = self._info(packages_dirs=[high, low])
        self.assertEqual(info.banner_path,
                         self.root / "P" / "banner.png")

    def test_filesystem_spelling_beats_archive_case_variant(self):
        # The filesystem X.png and archive x.png are one merged
        # name; the filesystem spelling is the leaf, and the pack
        # folder copy under that spelling displays.
        self._pack("../../*.png", files=("banner.png", "X.png"))
        (self.base / "X.png").write_bytes(b"x")
        self._archive(["x.png"])
        self.assertEqual(self._info().banner_path,
                         self.root / "P" / "X.png")


if __name__ == "__main__":
    unittest.main()
