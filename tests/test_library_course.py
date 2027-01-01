import copy
import dataclasses
import unittest
from collections import namedtuple

from itgmania_library import library_course as data


def _partition_text(document, nodes):
    """The partition pieces concatenated in file order.

    Anchored segments and prefix chunks carry their source
    offset; entry raw/suffix pieces fill the gaps between
    them in entry order. Asserting this equals the input
    pins the exact byte sequence, where a length sum
    alone would pass a partition that duplicated one
    piece and dropped another of the same length
    (PR #437 panel).
    """
    known = [(segment.order, segment.text)
             for segment in document.anchored]
    for node in nodes:
        known.extend(node.prefix)
    known.sort(key=lambda piece: piece[0])
    pieces = []
    cursor = 0
    entries = iter(nodes)
    for offset, text in known:
        while cursor < offset:
            node = next(entries)
            pieces.append(node.raw)
            pieces.append(node.suffix)
            cursor += len(node.raw) + len(node.suffix)
        pieces.append(text)
        cursor += len(text)
    for node in entries:
        pieces.append(node.raw)
        pieces.append(node.suffix)
    return "".join(pieces)


class CourseModelTests(unittest.TestCase):
    def test_course_song_line_formats_path_and_difficulty(self):
        self.assertEqual(
            data.course_song_line("Pack/Song", "Hard"),
            "#SONG:Pack/Song:Hard:;",
        )

    def test_course_song_lines_from_rows(self):
        rows = [
            {"Course path": "Pack/One", "Difficulty": "Hard"},
            {"Course path": "Pack/Two", "Difficulty": "Challenge"},
        ]
        self.assertEqual(
            data.course_song_lines(rows),
            ["#SONG:Pack/One:Hard:;", "#SONG:Pack/Two:Challenge:;"],
        )

    def test_format_new_course_includes_title_and_trailing_newline(self):
        body = data.format_new_course("My Course", ["#SONG:Pack/One:Hard:;"])
        self.assertEqual(body, "#COURSE:My Course;\n#SONG:Pack/One:Hard:;\n")

    def test_parse_course_text_reads_title_and_songs(self):
        text = (
            "#COURSE:Example;\n"
            "#SONG:Pack/One:Hard:;\n"
            "#SONG:Pack/Two:Challenge:;\n"
        )
        parsed = data.parse_course_text(text)
        self.assertTrue(parsed["has_course"])
        self.assertEqual(parsed["title"], "Example")
        self.assertEqual(
            [(song["path"], song["difficulty"]) for song in parsed["songs"]],
            [("Pack/One", "Hard"), ("Pack/Two", "Challenge")],
        )
        self.assertIsNone(parsed["trailing_risk"])

    def test_parse_course_text_reads_two_and_three_parameter_songs(self):
        text = (
            "#COURSE:Mixed Course;\n"
            "#SONG:Pack/One:Hard;\n"
            "#SONG:Pack/Two:Challenge:;\n"
            "#SONG:Pack/Three:Medium:failoff;\n"
        )
        parsed = data.parse_course_text(text)
        self.assertTrue(parsed["has_course"])
        self.assertEqual(parsed["title"], "Mixed Course")
        self.assertEqual(
            [(song["path"], song["difficulty"]) for song in parsed["songs"]],
            [("Pack/One", "Hard"), ("Pack/Two", "Challenge"), ("Pack/Three", "Medium")],
        )
        self.assertIsNone(parsed["trailing_risk"])

    def test_course_trailing_risk_detects_mods_after_last_song(self):
        text = "#COURSE:Example;\n#SONG:Pack/One:Hard:;\n#MODS:xmod;\n"
        self.assertEqual(data.course_trailing_risk(text), "MODS")
        self.assertEqual(data.parse_course_text(text)["trailing_risk"], "MODS")

    def test_course_trailing_risk_detects_modifiers_after_songselect(self):
        for directive, expected in (("#MODS:xmod;\n", "MODS"), ("#GAINSECONDS:15;\n", "GAINSECONDS")):
            with self.subTest(directive=directive):
                text = f"#COURSE:Example;\n#SONGSELECT:METER=10;\n{directive}"
                self.assertEqual(data.course_trailing_risk(text), expected)
                self.assertEqual(data.parse_course_text(text)["trailing_risk"], expected)

    def test_course_trailing_risk_ignores_directives_before_last_song(self):
        text = "#COURSE:Example;\n#MODS:xmod;\n#SONG:Pack/One:Hard:;\n"
        self.assertIsNone(data.course_trailing_risk(text))

    def test_course_trailing_risk_ignores_directives_before_last_songselect(self):
        text = "#COURSE:Example;\n#MODS:xmod;\n#SONGSELECT:METER=10;\n"
        self.assertIsNone(data.course_trailing_risk(text))

    def test_course_trailing_risk_ignores_commented_out_song(self):
        # A commented-out #SONG is not a real entry, so a #MODS before it
        # still trails the last real song (issue #56).
        text = (
            "#COURSE:Example;\n"
            "#SONG:Pack/One:Hard;\n"
            "#MODS:TIME=0:LEN=5:MODS=failoff;\n"
            "// #SONG:Pack/Old:Hard;\n"
        )
        self.assertEqual(data.course_trailing_risk(text), "MODS")
        self.assertEqual(data.parse_course_text(text)["trailing_risk"], "MODS")

    def test_course_trailing_risk_ignores_commented_out_directives(self):
        for commented in ("//#MODS:xmod;", "// #GAINSECONDS:10;"):
            with self.subTest(commented=commented):
                text = f"#COURSE:Example;\n#SONG:Pack/One:Hard:;\n{commented}\n"
                self.assertIsNone(data.course_trailing_risk(text))

    def test_parse_course_text_ignores_comments(self):
        text = (
            "#COURSE:Example; // title note\n"
            "// #SONG:Pack/Old:Hard:;\n"
            "#SONG:Pack/One:Hard:; // trailing note\n"
        )
        parsed = data.parse_course_text(text)
        self.assertEqual(parsed["title"], "Example")
        self.assertEqual(
            [(song["path"], song["difficulty"]) for song in parsed["songs"]],
            [("Pack/One", "Hard")],
        )
        self.assertIsNone(parsed["trailing_risk"])

    def test_course_scan_treats_escaped_slashes_as_not_a_comment(self):
        # \/\/ is an escaped slash pair, so the #MODS after it is real.
        text = "#COURSE:Example;\n#SONG:Pack/One:Hard:; \\/\\/ #MODS:xmod;\n"
        self.assertEqual(data.course_trailing_risk(text), "MODS")
        parsed = data.parse_course_text("#COURSE:My \\/\\/ Course;\n#SONG:Pack/One:Hard:;\n")
        self.assertEqual(parsed["title"], "My \\/\\/ Course")

    def test_validate_course_fields_rejects_empty_and_unsafe_text(self):
        self.assertEqual(data.validate_course_fields([]), "Add at least one chart to the course.")
        self.assertEqual(
            data.validate_course_fields(
                [{"Course path": "Pack/One", "Difficulty": "Hard"}],
                title="",
            ),
            "Enter a title for this course.",
        )
        self.assertEqual(
            data.validate_course_fields(
                [{"Course path": "Pack/One", "Difficulty": "Hard"}],
                title="   ",
            ),
            "Enter a title for this course.",
        )
        self.assertIn(
            "titles",
            data.validate_course_fields(
                [{"Course path": "Pack/One", "Difficulty": "Hard"}],
                title="Bad:Title",
            ).casefold(),
        )
        self.assertIn(
            "paths",
            data.validate_course_fields(
                [{"Course path": "Pack:One", "Difficulty": "Hard"}],
            ).casefold(),
        )
        self.assertIn(
            "difficulties",
            data.validate_course_fields(
                [{"Course path": "Pack/One", "Difficulty": "Hard:Extra"}],
            ).casefold(),
        )
        self.assertIsNone(
            data.validate_course_fields(
                [{"Course path": "Pack/One", "Difficulty": "Hard"}],
            )
        )
        self.assertIsNone(
            data.validate_course_fields(
                [{"Course path": "Pack/One", "Difficulty": "Hard"}],
                title="Safe Title",
            )
        )

    def test_validate_course_fields_rejects_double_slash_comments(self):
        self.assertIn(
            "//",
            data.validate_course_fields(
                [{"Course path": "Pack/One", "Difficulty": "Hard"}],
                title="Spring // Autumn",
            ),
        )
        self.assertIn(
            "//",
            data.validate_course_fields(
                [{"Course path": "Pack//One", "Difficulty": "Hard"}],
            ),
        )
        self.assertIn(
            "//",
            data.validate_course_fields(
                [{"Course path": "Pack/One", "Difficulty": "Hard//Edit"}],
            ),
        )

    def test_validate_course_fields_allows_single_slash(self):
        self.assertIsNone(
            data.validate_course_fields(
                [{"Course path": "Pack/Song/Title", "Difficulty": "Hard"}],
                title="Safe / Single / Slash",
            )
        )

    def test_find_ambiguous_course_entries_unique_charts_are_not_flagged(self):
        library = [
            {"Course path": "Pack/Song", "Difficulty": "Hard", "Type": "dance-single"},
            {"Course path": "Pack/Song", "Difficulty": "Challenge", "Type": "dance-single"},
            {"Course path": "Pack/Other", "Difficulty": "Hard", "Type": "dance-double"},
        ]
        self.assertEqual(data.find_ambiguous_course_entries([library[0]], library), [])

    def test_find_ambiguous_course_entries_flags_same_difficulty_in_another_type(self):
        single = {"Course path": "Pack/Song", "Difficulty": "Hard", "Type": "dance-single"}
        double = {"Course path": "Pack/Song", "Difficulty": "Hard", "Type": "dance-double"}
        easier_double = {"Course path": "Pack/Song", "Difficulty": "Easy", "Type": "dance-double"}
        self.assertEqual(data.find_ambiguous_course_entries([single], [single, double]), [single])
        # A different difficulty in the other type is a different .CRS line, not an ambiguity.
        self.assertEqual(data.find_ambiguous_course_entries([single], [single, easier_double]), [])

    def test_find_ambiguous_course_entries_flags_a_song_with_two_edits_of_one_type(self):
        edit_one = {"Course path": "Pack/Song", "Difficulty": "Edit", "Type": "dance-single"}
        edit_two = {"Course path": "Pack/Song", "Difficulty": "Edit", "Type": "dance-single"}
        chart = {"Course path": "Pack/Song", "Difficulty": "Hard", "Type": "dance-single"}
        self.assertEqual(
            data.find_ambiguous_course_entries([edit_one], [edit_one, edit_two, chart]), [edit_one])
        # A single Edit chart is the only chart its line can mean.
        self.assertEqual(data.find_ambiguous_course_entries([edit_one], [edit_one, chart]), [])
        # An Edit in another type is the cross-type case, flagged the same way.
        double_edit = {"Course path": "Pack/Song", "Difficulty": "Edit", "Type": "dance-double"}
        self.assertEqual(
            data.find_ambiguous_course_entries([edit_one], [edit_one, double_edit]), [edit_one])

    def test_find_ambiguous_course_entries_dedupes_and_ignores_songs_not_in_the_library(self):
        single = {"Course path": "Pack/Song", "Difficulty": "Hard", "Type": "dance-single"}
        double = {"Course path": "Pack/Song", "Difficulty": "Hard", "Type": "dance-double"}
        stale = {"Course path": "Pack/Gone", "Difficulty": "Hard", "Type": "dance-single"}
        flagged = data.find_ambiguous_course_entries([single, single, stale], [single, double])
        self.assertEqual(flagged, [single])


class CourseAppendTests(unittest.TestCase):
    def test_appends_to_crlf_file_without_rewriting_existing_bytes(self):
        existing = b"#COURSE:Existing;\r\n#SONG:Pack/One:Hard:;\r\n"
        addition = data.course_append_bytes(existing, ["#SONG:Pack/Two:Challenge:;"])
        self.assertEqual(addition, b"#SONG:Pack/Two:Challenge:;\r\n")
        self.assertEqual(existing + addition,
                         b"#COURSE:Existing;\r\n#SONG:Pack/One:Hard:;\r\n"
                         b"#SONG:Pack/Two:Challenge:;\r\n")

    def test_adds_separator_if_existing_file_has_no_final_newline(self):
        addition = data.course_append_bytes(
            b"#COURSE:Existing;\n#SONG:Pack/One:Hard:;",
            ["#SONG:Pack/Two:Challenge:;"],
        )
        self.assertEqual(addition, b"\n#SONG:Pack/Two:Challenge:;\n")

    def test_appends_to_course_with_songselect(self):
        existing = b"#COURSE:Existing;\n#SONGSELECT:METER=10;\n"
        addition = data.course_append_bytes(existing, ["#SONG:Pack/Two:Challenge:;"])
        self.assertEqual(addition, b"#SONG:Pack/Two:Challenge:;\n")
        self.assertEqual(
            existing + addition,
            b"#COURSE:Existing;\n#SONGSELECT:METER=10;\n#SONG:Pack/Two:Challenge:;\n",
        )

    def test_refuses_trailing_modifiers(self):
        for directive in ("#MODS:xmod;", "#GAINSECONDS:10;"):
            with self.subTest(directive=directive):
                existing = f"#COURSE:Existing;\n#SONG:Pack/One:Hard:;\n{directive}".encode()
                with self.assertRaisesRegex(ValueError, "ends with"):
                    data.course_append_bytes(existing, ["#SONG:Pack/Two:Challenge:;"])

    def test_refuses_trailing_modifiers_after_songselect(self):
        for directive in ("#MODS:xmod;", "#GAINSECONDS:10;"):
            with self.subTest(directive=directive):
                existing = f"#COURSE:Existing;\n#SONGSELECT:METER=10;\n{directive}".encode()
                with self.assertRaisesRegex(ValueError, "ends with"):
                    data.course_append_bytes(existing, ["#SONG:Pack/Two:Challenge:;"])

    def test_refuses_files_that_are_not_courses(self):
        with self.assertRaisesRegex(ValueError, "#COURSE"):
            data.course_append_bytes(b"#TITLE:Not a course;", ["#SONG:Pack/Two:Challenge:;"])

    def test_refuses_mods_hidden_by_commented_out_song(self):
        existing = (
            b"#COURSE:Existing;\n#SONG:Pack/One:Hard;\n"
            b"#MODS:TIME=0:LEN=5:MODS=failoff;\n// #SONG:Pack/Old:Hard;\n"
        )
        with self.assertRaisesRegex(ValueError, "ends with #MODS"):
            data.course_append_bytes(existing, ["#SONG:Pack/Two:Challenge:;"])

    def test_allows_commented_out_trailing_directives(self):
        existing = b"#COURSE:Existing;\n#SONG:Pack/One:Hard:;\n//#MODS:xmod;\n"
        addition = data.course_append_bytes(existing, ["#SONG:Pack/Two:Challenge:;"])
        self.assertEqual(addition, b"#SONG:Pack/Two:Challenge:;\n")

    def test_refuses_course_whose_only_entries_are_commented_out(self):
        existing = b"#COURSE:Existing;\n// #SONG:Pack/Old:Hard;\n"
        with self.assertRaisesRegex(ValueError, "at least one #SONG"):
            data.course_append_bytes(existing, ["#SONG:Pack/Two:Challenge:;"])


Record = namedtuple("Record", "kind raw derived")


def chart(pack, title, difficulty="Hard", chart_type="dance-single",
          meter="10", chart_name=""):
    return {"Pack": pack, "Title": title, "Type": chart_type,
            "Difficulty": difficulty, "Meter": meter, "Time": 60,
            "Chart": chart_name, "Course path": f"{pack}/{title}"}


def song_record(pack, title):
    raw = f"{pack}/{title}"
    return Record("song", raw, raw.casefold())


class ExpandPlaylistTests(unittest.TestCase):
    """Proposal 0035: playlist records expand in file order."""

    def expand(self, records, rows, display=None, types=(), difficulties=()):
        return data.expand_playlist(
            records, rows, rows if display is None else display,
            frozenset(types), frozenset(difficulties))

    def test_file_order_duplicates_and_sections(self):
        rows = [chart("P", "A"), chart("P", "B")]
        records = [Record("section", "---Warmup", "Warmup"),
                   song_record("P", "B"), song_record("P", "A"),
                   song_record("P", "B")]
        chosen, unresolved = self.expand(records, rows)
        self.assertEqual([row["Title"] for row in chosen], ["B", "A", "B"])
        self.assertEqual(unresolved, [])

    def test_song_match_casefolded_and_all_matching_charts(self):
        rows = [chart("P", "A", "Hard"), chart("P", "A", "Challenge"),
                chart("P", "A", "Hard", "dance-double")]
        record = Record("song", "p/a", "p/a")
        chosen, _ = self.expand([record], rows, types={"dance-single"})
        self.assertEqual([row["Difficulty"] for row in chosen],
                         ["Hard", "Challenge"])

    def test_type_exact_difficulty_folded_or_within_and_across(self):
        rows = [chart("P", "A", "hard"), chart("P", "A", "Challenge"),
                chart("P", "A", "Hard", "dance-double"),
                chart("P", "A", "Easy")]
        chosen, _ = self.expand(
            [song_record("P", "A")], rows,
            types={"dance-single"}, difficulties={"Hard", "challenge"})
        self.assertEqual([row["Difficulty"] for row in chosen],
                         ["hard", "Challenge"])
        # Type matching is exact: a differently-cased type pick
        # matches nothing, as in the filter.
        chosen, unresolved = self.expand(
            [song_record("P", "A")], rows, types={"Dance-Single"})
        self.assertEqual(chosen, [])
        self.assertEqual(unresolved, ["P/A"])

    def test_empty_pick_sets_mean_any(self):
        rows = [chart("P", "A", "Easy"), chart("P", "A", "Hard",
                                              "dance-double")]
        chosen, unresolved = self.expand([song_record("P", "A")], rows)
        self.assertEqual(len(chosen), 2)
        self.assertEqual(unresolved, [])

    def test_unresolved_kinds_in_record_order_with_raw_lines(self):
        rows = [chart("P", "A", "Easy")]
        records = [
            song_record("P", "Missing"),                 # absent song
            song_record("P", "A"),                       # no Hard chart
            Record("wildcard", "Nope/*", "Nope"),        # absent pack
            Record("wildcard", "P/*", "P"),              # pack, no match
            Record("song", "Just A Title", "just a title"),
            Record("song", " P/A", " p/a"),              # surrounding space
        ]
        chosen, unresolved = self.expand(
            records, rows, difficulties={"Hard"})
        self.assertEqual(chosen, [])
        self.assertEqual(unresolved, [
            "P/Missing", "P/A", "Nope/*", "P/*", "Just A Title", " P/A"])

    def test_wildcard_exact_case_pack_only(self):
        rows = [chart("Pack", "A")]
        chosen, unresolved = self.expand(
            [Record("wildcard", "pack/*", "pack")], rows)
        self.assertEqual(chosen, [])
        self.assertEqual(unresolved, ["pack/*"])
        chosen, unresolved = self.expand(
            [Record("wildcard", "Pack/*", "Pack")], rows)
        self.assertEqual([row["Title"] for row in chosen], ["A"])
        self.assertEqual(unresolved, [])

    def test_wildcard_at_its_position_and_repeated(self):
        rows = [chart("P", "A"), chart("Q", "X")]
        records = [song_record("Q", "X"), Record("wildcard", "P/*", "P"),
                   Record("wildcard", "P/*", "P")]
        chosen, _ = self.expand(records, rows)
        self.assertEqual([row["Title"] for row in chosen],
                         ["X", "A", "A"])

    def test_wildcard_songs_kept_together_over_interleaved_sort(self):
        # Display order interleaves the songs (sorted by Meter):
        # Alpha 9, Bravo 10, Bravo 11, Alpha 12. Song-together
        # order keeps Alpha's charts adjacent.
        alpha9 = chart("P", "Alpha", "Hard", meter="9")
        bravo10 = chart("P", "Bravo", "Hard", meter="10")
        bravo11 = chart("P", "Bravo", "Challenge", meter="11")
        alpha12 = chart("P", "Alpha", "Challenge", meter="12")
        display = [alpha9, bravo10, bravo11, alpha12]
        chosen, _ = self.expand(
            [Record("wildcard", "P/*", "P")],
            [alpha12, bravo11, alpha9, bravo10], display=display)
        self.assertEqual(
            [(row["Title"], row["Meter"]) for row in chosen],
            [("Alpha", "9"), ("Alpha", "12"),
             ("Bravo", "10"), ("Bravo", "11")])

    def test_wildcard_song_order_ignores_non_matching_charts(self):
        # Alpha's Easy 1 sorts first overall, but the choice is
        # Hard, where Bravo 10 precedes Alpha 12 — the queue must
        # not contradict the filtered table (Proposal 0035).
        alpha_easy = chart("P", "Alpha", "Easy", meter="1")
        bravo_hard = chart("P", "Bravo", "Hard", meter="10")
        alpha_hard = chart("P", "Alpha", "Hard", meter="12")
        display = [alpha_easy, bravo_hard, alpha_hard]
        chosen, _ = self.expand(
            [Record("wildcard", "P/*", "P")], display,
            display=display, difficulties={"Hard"})
        self.assertEqual([row["Title"] for row in chosen],
                         ["Bravo", "Alpha"])

    def test_song_charts_follow_display_order(self):
        hard = chart("P", "A", "Hard")
        easy = chart("P", "A", "Easy")
        chosen, _ = self.expand(
            [song_record("P", "A")], [hard, easy], display=[easy, hard])
        self.assertEqual([row["Difficulty"] for row in chosen],
                         ["Easy", "Hard"])

    def test_records_and_rows_unmutated(self):
        rows = [chart("P", "A"), chart("P", "B")]
        records = [song_record("P", "A"), Record("wildcard", "P/*", "P")]
        rows_before = copy.deepcopy(rows)
        records_before = list(records)
        self.expand(records, rows)
        self.assertEqual(rows, rows_before)
        self.assertEqual(records, records_before)


class ValidateQueueTests(unittest.TestCase):
    """Proposal 0035: issue kinds and the pinned severity mapping."""

    def kinds(self, entries, library):
        return [(issue.kind, issue.severity)
                for issue in data.validate_queue(entries, library)]

    def test_empty_queue_is_blocking(self):
        self.assertEqual(self.kinds([], []), [("empty", "blocking")])

    def test_unsafe_entry_is_blocking(self):
        entry = chart("P", "A")
        entry["Course path"] = "P//A"
        self.assertIn(("unsafe", "blocking"), self.kinds([entry], [entry]))

    def test_missing_difficulty_is_unsafe(self):
        entry = chart("P", "A", difficulty="")
        self.assertIn(("unsafe", "blocking"), self.kinds([entry], [entry]))

    def test_mixed_types_is_confirm(self):
        entries = [chart("P", "A"), chart("P", "B",
                                          chart_type="dance-double")]
        self.assertEqual(self.kinds(entries, entries),
                         [("mixed-types", "confirm")])

    def test_ambiguous_is_confirm(self):
        entry = chart("P", "A")
        library = [entry, chart("P", "A", chart_type="dance-double")]
        self.assertIn(("ambiguous", "confirm"),
                      self.kinds([entry], library))

    def test_duplicates_count_extra_occurrences_as_note(self):
        entry = chart("P", "A")
        issues = data.validate_queue([entry, entry, entry], [entry])
        self.assertEqual([(i.kind, i.severity) for i in issues],
                         [("duplicates", "note")])
        self.assertIn("2 duplicate", issues[0].message)

    def test_distinct_edits_are_not_duplicates(self):
        one = chart("P", "A", "Edit", chart_name="One")
        two = chart("P", "A", "Edit", chart_name="Two")
        kinds = self.kinds([one, two], [one, two])
        self.assertNotIn(("duplicates", "note"), kinds)
        # Their identical .CRS line is still ambiguous.
        self.assertIn(("ambiguous", "confirm"), kinds)

    def test_stale_when_one_edit_of_two_disappears(self):
        one = chart("P", "A", "Edit", chart_name="One")
        two = chart("P", "A", "Edit", chart_name="Two")
        issues = data.validate_queue([one, two], [one])
        stale = [i for i in issues if i.kind == "stale"]
        self.assertEqual(len(stale), 1)
        self.assertEqual(stale[0].severity, "note")
        self.assertIn("changed or no longer in the library",
                      stale[0].message)

    def test_clean_queue_has_no_issues(self):
        entry = chart("P", "A")
        self.assertEqual(data.validate_queue([entry], [entry]), ())

    def test_blocking_issues_come_first(self):
        entry = chart("P", "A")
        entry["Course path"] = "P//A"
        issues = data.validate_queue([entry, entry], [])
        self.assertEqual(issues[0].severity, "blocking")


def _library():
    return [
        {"Pack": "Pack", "Title": "Alpha", "Type": "dance-single",
         "Difficulty": "Hard", "Meter": "9", "Time": 100,
         "Course path": "Pack/Alpha", "Chart": ""},
        {"Pack": "Pack", "Title": "Beta", "Type": "dance-single",
         "Difficulty": "Medium", "Meter": "7", "Time": 110,
         "Course path": "Pack/Beta", "Chart": ""},
        {"Pack": "Pack", "Title": "Gamma", "Type": "dance-single",
         "Difficulty": "Hard", "Meter": "10", "Time": 120,
         "Course path": "Pack/Gamma", "Chart": ""},
    ]


def _open(data_bytes, library=None):
    document, nodes = data.parse_course_document(data_bytes)
    rows = data.resolve_course_entries(
        nodes, _library() if library is None else library)
    return document, rows


class CourseDocumentRoundTripTests(unittest.TestCase):
    """Proposal 0036: open + save unchanged is byte-identical."""

    def test_fixture_courses_round_trip_byte_identical(self):
        import pathlib
        fixtures = sorted(
            pathlib.Path("tests/fixtures").glob("course_*.crs"))
        self.assertGreaterEqual(len(fixtures), 8)
        for fixture in fixtures:
            with self.subTest(fixture=fixture.name):
                raw = fixture.read_bytes()
                document, rows = _open(raw)
                self.assertEqual(
                    data.serialize_course_document(
                        document, rows, document.title),
                    raw)

    def test_inline_cases_round_trip_byte_identical(self):
        cases = [
            b"#COURSE:T;\n\n// blank above\n\n#SONG:Pack/Alpha:Hard:;\n\n",
            b"#course:lower;\n#song:Pack/Alpha:Hard:;\n",
            b"#COURSE:T;\n#SONG :Pack/Alpha:Hard:;\n"
            b"#SONGFOO:x;\n#SONG:Pack/Beta:Medium:;\n",
            b"#COURSE:First;\n#SONG:Pack/Alpha:Hard:;\n"
            b"#COURSE:Second:Extra;\n",
            b"#SONG:Pack/Alpha:Hard:;\n#COURSE:Real;\n#COURSE :Fake;\n",
            b"#COURSE:T;\n#SONGSELECT:TITLE=A\\:B:DIFFICULTY=Hard;\n",
            b"#COURSE:T;\r\n#SONG:Pack/Alpha:Hard:;\n"
            b"#SONG:Pack/Beta:Medium:;\r\n",
            b"#COURSE:T;\n#SONG:Pack/Alpha:Hard:; // about Alpha\n"
            b"#SONG:Pack/Beta:Medium:;\n",
        ]
        for raw in cases:
            with self.subTest(raw=raw):
                document, rows = _open(raw)
                self.assertEqual(
                    data.serialize_course_document(
                        document, rows, document.title),
                    raw)

    def test_segments_partition_the_input(self):
        raw = (b"#COURSE:T;\n#BANNER:b.png;\n#MODS:X=1;\n"
               b"#GAINSECONDS:60;\n#SONG:Pack/Alpha:Hard:; // a\n"
               b"#LIVES:4;\n#SONG:Pack/Beta:Medium:;\n#UNKNOWN:z;\n")
        document, nodes = data.parse_course_document(raw)
        self.assertEqual(
            _partition_text(document, nodes),
            raw.decode("utf-8"))

    def test_non_utf8_and_missing_course_are_refused(self):
        with self.assertRaises(UnicodeDecodeError):
            data.parse_course_document(b"#COURSE:T;\n#SONG:P/A:Hard:;\xff")
        with self.assertRaises(ValueError):
            data.parse_course_document(b"#SONG:Pack/Alpha:Hard:;\n")

    def test_header_only_opens_empty(self):
        document, rows = _open(b"#COURSE:Only;\n#BANNER:b.png;\n")
        self.assertEqual(rows, [])
        self.assertEqual(document.title, "Only")

    def test_title_is_last_course_first_field(self):
        document, _rows = _open(
            b"#COURSE:First;\n#SONG:Pack/Alpha:Hard:;\n"
            b"#COURSE:Second:Extra;\n")
        self.assertEqual(document.title, "Second")

    def test_title_edit_rewrites_only_the_last_span(self):
        raw = (b"#COURSE:First;\n#SONG:Pack/Alpha:Hard:;\n"
               b"#course:Second:Extra; // keep\n")
        document, rows = _open(raw)
        self.assertEqual(
            data.serialize_course_document(document, rows, "Renamed"),
            b"#COURSE:First;\n#SONG:Pack/Alpha:Hard:;\n"
            b"#course:Renamed:Extra; // keep\n")

    def test_unchanged_unsafe_title_round_trips(self):
        raw = b"#COURSE:Has:Colon;\n#SONG:Pack/Alpha:Hard:;\n"
        document, rows = _open(raw)
        self.assertEqual(document.title, "Has")
        self.assertEqual(
            data.serialize_course_document(
                document, rows, document.title),
            raw)

    def test_space_before_colon_is_not_an_entry_or_title(self):
        # The game compares the name untrimmed (PR #392 panel): a
        # space before the colon makes the tag unknown, so it is
        # neither listed nor the title span, but round-trips.
        raw = (b"#COURSE:Real;\n#SONG :Pack/Alpha:Hard:;\n"
               b"#SONG:Pack/Beta:Medium:;\n#COURSE :Fake;\n")
        document, rows = _open(raw)
        self.assertEqual(document.title, "Real")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["Title"], "Beta")
        self.assertEqual(
            data.serialize_course_document(
                document, rows, document.title),
            raw)

    def test_cr_only_comment_swallows_the_rest_like_the_game(self):
        import pathlib
        raw = pathlib.Path(
            "tests/fixtures/course_cr_only.crs").read_bytes()
        document, rows = _open(raw)
        # A comment ends only at \n in the game, so the second
        # #SONG after the CR is inside the comment there and here.
        self.assertEqual(len(rows), 1)
        self.assertEqual(
            data.serialize_course_document(
                document, rows, document.title),
            raw)

    def test_cr_only_missing_semicolon_recovers_like_the_game(self):
        # The recovery line rule differs from the comment rule
        # (PR #392 Revision 1 panel): a '#' after a '\r' ends an
        # unterminated value in the game even though a comment
        # would run past that '\r'. The fixture's first entry
        # has no ';'; all three songs are entries, as there.
        import pathlib
        raw = pathlib.Path(
            "tests/fixtures/course_cr_missing_semicolon.crs"
        ).read_bytes()
        document, rows = _open(raw)
        self.assertEqual(
            [row["Title"] for row in rows],
            ["Alpha", "Beta", "Gamma"])
        self.assertTrue(rows[0]["_course_entry"].unterminated)
        self.assertEqual(
            data.serialize_course_document(
                document, rows, document.title),
            raw)
        # The two-song and CRLF forms recover the same way, and
        # a reorder repairs the ';' instead of dropping a song.
        for variant in (
                b"#COURSE:T;\r#SONG:Pack/Alpha:Hard\r"
                b"#SONG:Pack/Beta:Medium:;\r",
                b"#COURSE:T;\r\n#SONG:Pack/Alpha:Hard\r\n"
                b"#SONG:Pack/Beta:Medium:;\r\n"):
            with self.subTest(variant=variant):
                _document, variant_rows = _open(variant)
                self.assertEqual(len(variant_rows), 2)
        moved = data.serialize_course_document(
            document, list(reversed(rows)), document.title)
        self.assertIn(b"#SONG:Pack/Alpha:Hard;\r", moved)
        _reparsed, nodes = data.parse_course_document(moved)
        self.assertEqual(len(nodes), 3)

    def test_cr_only_comment_inside_a_value_swallows_the_rest(self):
        # A comment inside a directive's value also ends only at
        # \n in the game (PR #392 Revision 2 panel), so in a
        # CR-only file the second #SONG after the \r is still
        # inside the first entry's comment: one entry, and the
        # unchanged file round-trips byte-identically.
        raw = (b"#COURSE:T;\r#SONG:Pack/Alpha:Hard // note\r"
               b"#SONG:Pack/Beta:Medium:;\r")
        document, rows = _open(raw)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["Title"], "Alpha")
        self.assertEqual(
            data.serialize_course_document(
                document, rows, document.title),
            raw)

    def test_malformed_escapes_and_comments_inside_values(self):
        import pathlib
        raw = pathlib.Path(
            "tests/fixtures/course_malformed_escapes.crs").read_bytes()
        document, rows = _open(raw)
        self.assertEqual(len(rows), 2)
        criteria = rows[0]["_course_entry"].criteria
        for escaped in (r"\,", r"\=", r"\;", r"\#", r"\\", r"\:"):
            self.assertIn(escaped, criteria)
        self.assertNotIn("criteria note", criteria)
        self.assertEqual(rows[1]["_course_entry"].path, "Pack/Alpha")
        self.assertEqual(rows[1]["_course_entry"].difficulty, "Hard")
        self.assertEqual(
            data.serialize_course_document(
                document, rows, document.title),
            raw)


class CourseDocumentEditTests(unittest.TestCase):
    """Proposal 0036: moves, deletes, anchored tags, repairs."""

    def test_prefix_and_suffix_travel_with_the_entry(self):
        raw = (b"#COURSE:T;\n// about Alpha\n"
               b"#SONG:Pack/Alpha:Hard:; // opener\n"
               b"#SONG:Pack/Beta:Medium:;\n")
        document, rows = _open(raw)
        moved = data.serialize_course_document(
            document, list(reversed(rows)), document.title)
        self.assertEqual(
            moved,
            b"#COURSE:T;\n#SONG:Pack/Beta:Medium:;\n"
            b"// about Alpha\n#SONG:Pack/Alpha:Hard:; // opener\n")

    def test_first_entry_gain_stays_anchored(self):
        raw = (b"#COURSE:T;\n#MODS:X=1;\n#GAINSECONDS:60;\n"
               b"#SONG:Pack/Alpha:Hard:;\n#SONG:Pack/Beta:Medium:;\n")
        document, rows = _open(raw)
        baseline = data.effect_snapshot(document, rows)
        self.assertEqual(baseline[1], "Survival")
        for edited in (rows[1:], list(reversed(rows))):
            snapshot = data.effect_snapshot(document, edited)
            self.assertEqual(snapshot[1], "Survival")
            self.assertTrue(all(
                gain == 60 for gain, _mods in snapshot[0].values()))

    def test_course_tag_between_songs_survives_exactly_once(self):
        raw = (b"#COURSE:T;\n#SONG:Pack/Alpha:Hard:;\n"
               b"#LIVES:4; // lives\n#SONG:Pack/Beta:Medium:;\n"
               b"#SONG:Pack/Gamma:Hard:;\n")
        document, rows = _open(raw)
        for edited in (rows[:1] + rows[2:], rows[1:],
                       list(reversed(rows)), rows[:1]):
            out = data.serialize_course_document(
                document, edited, document.title)
            self.assertEqual(out.count(b"#LIVES"), 1, out)

    def test_anchored_tag_past_shortened_queue_still_emits_once(self):
        # Slot 2 anchored text with the queue cut to one row: the
        # slot > len(rows) clamp must still emit it exactly once
        # (a surviving mutation in the PR #392 panel).
        raw = (b"#COURSE:T;\n#SONG:Pack/Alpha:Hard:;\n"
               b"#SONG:Pack/Beta:Medium:;\n#LIVES:4;\n"
               b"#SONG:Pack/Gamma:Hard:;\n")
        document, rows = _open(raw)
        out = data.serialize_course_document(
            document, rows[:1], document.title)
        self.assertEqual(out.count(b"#LIVES"), 1, out)
        self.assertLess(out.index(b"Pack/Alpha"), out.index(b"#LIVES"))

    def test_missing_semicolon_is_two_entries_and_repairs_on_move(self):
        raw = (b"#COURSE:T;\n#SONG:Pack/Alpha:Hard // note\n"
               b"#SONG:Pack/Beta:Medium:;\n")
        document, rows = _open(raw)
        self.assertEqual(len(rows), 2)
        self.assertTrue(rows[0]["_course_entry"].unterminated)
        moved = data.serialize_course_document(
            document, list(reversed(rows)), document.title)
        self.assertIn(b"#SONG:Pack/Alpha:Hard; // note\n", moved)

    def test_last_line_comment_does_not_swallow_a_song(self):
        raw = (b"#COURSE:T;\n#SONG:Pack/Alpha:Hard:;\n"
               b"#SONG:Pack/Beta:Medium:; // finale")
        document, rows = _open(raw)
        moved = data.serialize_course_document(
            document, list(reversed(rows)), document.title)
        self.assertIn(b"// finale\n", moved)
        reparsed, nodes = data.parse_course_document(moved)
        self.assertEqual(len(nodes), 2)

    def test_comment_ending_in_cr_is_still_open_on_move(self):
        # A comment ends only at '\n', so a trailing '\r' does
        # not close it: moving that entry up must still insert
        # the joining newline or the next song lands inside
        # the comment (a surviving mutation in the PR #392
        # Revision 1 panel).
        raw = (b"#COURSE:T;\n#SONG:Pack/Alpha:Hard:;\n"
               b"#SONG:Pack/Beta:Medium:; // finale\r")
        document, rows = _open(raw)
        moved = data.serialize_course_document(
            document, list(reversed(rows)), document.title)
        self.assertIn(b"// finale\r\n", moved)
        reparsed, nodes = data.parse_course_document(moved)
        self.assertEqual(len(nodes), 2)

    def test_added_chart_emits_generated_line(self):
        raw = b"#COURSE:T;\n#SONG:Pack/Alpha:Hard:;\n"
        document, rows = _open(raw)
        added = dict(_library()[2])
        out = data.serialize_course_document(
            document, rows + [added], document.title)
        self.assertEqual(
            out, raw + b"#SONG:Pack/Gamma:Hard:;\n")


class CourseResolutionTests(unittest.TestCase):
    """Proposal 0036: resolver spelling rules and classifications."""

    def classify(self, entry_line, library=None):
        raw = b"#COURSE:T;\n" + entry_line + b"\n"
        _document, rows = _open(raw, library)
        return rows[0]

    def test_backslash_and_alias_resolve(self):
        row = self.classify(b"#SONG:Pack\\Beta:difficult:;")
        self.assertEqual(
            row["_course_entry"].classification, "resolved")
        self.assertEqual(row["Title"], "Beta")

    def test_casefolded_path_resolves(self):
        row = self.classify(b"#SONG:pack/alpha:HARD:;")
        self.assertEqual(
            row["_course_entry"].classification, "resolved")

    def test_bare_selector_resolves_by_title(self):
        row = self.classify(b"#SONG:Alpha:Hard:;")
        self.assertEqual(
            row["_course_entry"].classification, "resolved")

    def test_random_pick_selectors(self):
        for selector in (b"*", b"Pack/*", b"BEST3", b"WORST1",
                         b"GRADEBEST2", b"GRADEWORST4"):
            with self.subTest(selector=selector):
                row = self.classify(b"#SONG:" + selector + b":Hard:;")
                node = row["_course_entry"]
                self.assertEqual(node.classification, "random-pick")
                self.assertEqual(row["Pack"], "")
                self.assertTrue(
                    row["Title"].startswith("Random pick — "))

    def test_every_difficulty_alias_resolves(self):
        library = [
            {"Pack": "Pack", "Title": name, "Type": "dance-single",
             "Difficulty": name, "Meter": "9", "Time": 100,
             "Course path": f"Pack/{name}", "Chart": ""}
            for name in ("Beginner", "Easy", "Medium", "Hard",
                         "Challenge", "Edit")]
        aliases = {
            "beginner": "Beginner", "easy": "Easy", "basic": "Easy",
            "light": "Easy", "medium": "Medium", "another": "Medium",
            "trick": "Medium", "standard": "Medium",
            "difficult": "Medium", "hard": "Hard", "ssr": "Hard",
            "maniac": "Hard", "heavy": "Hard",
            "challenge": "Challenge", "smaniac": "Challenge",
            "expert": "Challenge", "oni": "Challenge", "edit": "Edit",
        }
        for alias, slot in aliases.items():
            with self.subTest(alias=alias):
                row = self.classify(
                    f"#SONG:Pack/{slot}:{alias}:;".encode(), library)
                self.assertEqual(
                    row["_course_entry"].classification, "resolved")
                self.assertEqual(row["Difficulty"], slot)

    def test_lowercase_best_is_not_a_random_pick(self):
        # ParseCourseSong compares BEST/WORST case-sensitively.
        for selector in (b"best3", b"worst1", b"gradebest2"):
            with self.subTest(selector=selector):
                row = self.classify(b"#SONG:" + selector + b":Hard:;")
                self.assertEqual(
                    row["_course_entry"].classification, "unresolved")

    def test_meter_selectors_are_not_random_picks(self):
        row = self.classify(b"#SONG:Pack/Alpha:9:;")
        self.assertEqual(
            row["_course_entry"].classification, "resolved")
        row = self.classify(b"#SONG:Pack/Alpha:8..10:;")
        self.assertEqual(
            row["_course_entry"].classification, "resolved")
        row = self.classify(b"#SONG:Pack/Missing:8..10:;")
        self.assertEqual(
            row["_course_entry"].classification, "unresolved")
        row = self.classify(b"#SONG:Pack/Alpha:3:;")
        self.assertEqual(
            row["_course_entry"].classification, "unresolved")

    def test_ambiguous_keeps_library_path_and_blanks_type(self):
        library = _library() + [
            {"Pack": "Pack", "Title": "Alpha", "Type": "dance-double",
             "Difficulty": "Hard", "Meter": "11", "Time": 100,
             "Course path": "Pack/Alpha", "Chart": ""}]
        row = self.classify(b"#SONG:pack\\alpha:Hard:;", library)
        self.assertEqual(
            row["_course_entry"].classification, "ambiguous")
        self.assertEqual(row["Course path"], "Pack/Alpha")
        self.assertEqual(row["Difficulty"], "Hard")
        self.assertEqual(row["Type"], "")
        self.assertEqual(row["Meter"], "")

    def test_unresolved_synthetic_row(self):
        row = self.classify(b"#SONG:Pack/Missing:Hard:;")
        self.assertEqual(row["Pack"], "Pack")
        self.assertEqual(row["Title"], "Pack/Missing")
        row = self.classify(b"#SONG:Missing:Hard:;")
        self.assertEqual(row["Pack"], "")

    def test_songselect_criteria_row(self):
        row = self.classify(b"#SONGSELECT:TITLE=Alpha:DIFFICULTY=Hard;")
        self.assertEqual(row["_course_entry"].classification, "criteria")
        self.assertIn("TITLE=Alpha", row["Title"])

    def test_library_rows_are_not_mutated(self):
        library = _library()
        self.classify(b"#SONG:Pack/Alpha:Hard:;", library)
        self.assertNotIn("_course_entry", library[0])


class CourseEffectWarningTests(unittest.TestCase):
    """Proposal 0036: effect comparison against the baseline."""

    def test_unchanged_and_title_only_warn_about_nothing(self):
        raw = (b"#COURSE:T;\n#GAINSECONDS:60;\n"
               b"#SONG:Pack/Alpha:Hard:;\n#SONG:Pack/Beta:Medium:;\n")
        document, rows = _open(raw)
        baseline = data.effect_snapshot(document, rows)
        self.assertIsNone(
            data.effect_warning(document, rows, baseline))

    def test_deleting_missing_row_with_mods_warns(self):
        raw = (b"#COURSE:T;\n#SONG:Pack/Alpha:Hard:;\n"
               b"#MODS:X=1;\n#SONG:Pack/Missing:Hard:;\n"
               b"#SONG:Pack/Beta:Medium:;\n")
        document, rows = _open(raw)
        baseline = data.effect_snapshot(document, rows)
        warning = data.effect_warning(
            document, [rows[0], rows[2]], baseline)
        self.assertIsNotNone(warning)
        self.assertEqual(warning.severity, "confirm")
        self.assertIn("Timed mods changed for 1 song", warning.message)

    def test_mid_course_gain_move_warns_and_type_follows_lives(self):
        raw = (b"#COURSE:T;\n#LIVES:4;\n#GAINSECONDS:60;\n"
               b"#SONG:Pack/Alpha:Hard:;\n#GAINSECONDS:0;\n"
               b"#SONG:Pack/Beta:Medium:;\n")
        document, rows = _open(raw)
        baseline = data.effect_snapshot(document, rows)
        self.assertEqual(baseline[1], "Oni")
        warning = data.effect_warning(
            document, list(reversed(rows)), baseline)
        self.assertIsNotNone(warning)
        self.assertIn("Time bonus changed", warning.message)
        self.assertNotIn("no longer Survival", warning.message)

    def test_losing_survival_is_named(self):
        raw = (b"#COURSE:T;\n#SONG:Pack/Alpha:Hard:;\n"
               b"#GAINSECONDS:60;\n#SONG:Pack/Beta:Medium:;\n")
        document, rows = _open(raw)
        baseline = data.effect_snapshot(document, rows)
        self.assertEqual(baseline[1], "Nonstop")
        warning = data.effect_warning(
            document, list(reversed(rows)), baseline)
        self.assertIsNotNone(warning)
        self.assertIn("course type changed from Nonstop to Survival",
                      warning.message)

    def test_songselect_moved_to_top_loses_survival(self):
        raw = (b"#COURSE:T;\n#GAINSECONDS:60;\n"
               b"#SONG:Pack/Alpha:Hard:;\n"
               b"#SONGSELECT:TITLE=Beta;\n")
        document, rows = _open(raw)
        baseline = data.effect_snapshot(document, rows)
        warning = data.effect_warning(
            document, list(reversed(rows)), baseline)
        self.assertIsNotNone(warning)
        self.assertIn("no longer Survival", warning.message)

    def test_criteria_own_gain_counts_for_type(self):
        # Issue #397: a criteria entry's own GAINSECONDS= is
        # its gain (StringToInt), the sticky prefix value is
        # not, and the sticky value still reaches later songs.
        cases = [
            # (criteria field, expected gain, expected type)
            ("GAINSECONDS=30", 30.0, "Survival"),
            ("gainseconds=30", 30.0, "Survival"),
            ("GAINSECONDS=30.9", 30.0, "Survival"),
            ("GAINSECONDS=0.5", 0.0, "Nonstop"),
            ("GAINSECONDS=9999999999", 0.0, "Nonstop"),
            ("GAINSECONDS=-5", -5.0, "Nonstop"),
            ("METER=10", 0.0, "Nonstop"),
            # Last well-formed copy wins.
            ("GAINSECONDS=30:GAINSECONDS=0", 0.0, "Nonstop"),
            ("GAINSECONDS=0:GAINSECONDS=30", 30.0, "Survival"),
            # Name compared untrimmed. Empty pieces vanish
            # before the game's two-part count, so doubled or
            # edge '=' spellings still read the gain.
            (" GAINSECONDS=30", 0.0, "Nonstop"),
            ("GAINSECONDS==30", 30.0, "Survival"),
            ("GAINSECONDS=30=", 30.0, "Survival"),
            ("=GAINSECONDS=30", 30.0, "Survival"),
            # Any malformed field makes the whole entry
            # invalid in the game (Proposal 0039 stage 1):
            # the row is absent from per_entry, in either
            # field order, and the song after it is first
            # loaded with no gain in force.
            ("GAINSECONDS=30=foo", None, "Nonstop"),
            ("METER=10=bad:GAINSECONDS=30", None, "Nonstop"),
            ("GAINSECONDS=30:METER=10=bad", None, "Nonstop"),
            ("GAINSECONDS=30:METER", None, "Nonstop"),
        ]
        for field, gain, course_type in cases:
            with self.subTest(field=field):
                raw = (f"#COURSE:T;\n#SONGSELECT:{field};\n"
                       "#SONG:Pack/Alpha:Hard:;\n").encode()
                document, rows = _open(raw)
                snapshot, snapshot_type = data.effect_snapshot(
                    document, rows)
                if gain is None:
                    self.assertNotIn(("entry", 0), snapshot)
                else:
                    self.assertEqual(
                        snapshot[("entry", 0)][0], gain)
                self.assertEqual(snapshot_type, course_type)
        # Zero/absent criteria gain first: a later positive
        # fixed gain does not make the course Survival.
        raw = (b"#COURSE:T;\n#SONGSELECT:METER=10;\n"
               b"#GAINSECONDS:60;\n#SONG:Pack/Alpha:Hard:;\n")
        document, rows = _open(raw)
        self.assertEqual(
            data.effect_snapshot(document, rows)[1], "Nonstop")
        # Prefix sticky gain skips the criteria entry itself
        # and still applies to the song after it.
        raw = (b"#COURSE:T;\n#GAINSECONDS:60;\n"
               b"#SONGSELECT:GAINSECONDS=30;\n"
               b"#SONG:Pack/Alpha:Hard:;\n")
        document, rows = _open(raw)
        snapshot, course_type = data.effect_snapshot(
            document, rows)
        self.assertEqual(snapshot[("entry", 0)][0], 30.0)
        self.assertEqual(snapshot[("entry", 1)][0], 60.0)
        self.assertEqual(course_type, "Survival")
        # Moving a criteria entry with gain to the top earns
        # the type warning, and moving it away loses Survival.
        raw = (b"#COURSE:T;\n#SONG:Pack/Alpha:Hard:;\n"
               b"#SONGSELECT:GAINSECONDS=30;\n")
        document, rows = _open(raw)
        baseline = data.effect_snapshot(document, rows)
        self.assertEqual(baseline[1], "Nonstop")
        warning = data.effect_warning(
            document, list(reversed(rows)), baseline)
        self.assertIsNotNone(warning)
        self.assertIn(
            "Course type changed from Nonstop to Survival",
            warning.message)
        raw = (b"#COURSE:T;\n#SONGSELECT:GAINSECONDS=30;\n"
               b"#SONG:Pack/Alpha:Hard:;\n")
        document, rows = _open(raw)
        baseline = data.effect_snapshot(document, rows)
        self.assertEqual(baseline[1], "Survival")
        warning = data.effect_warning(
            document, list(reversed(rows)), baseline)
        self.assertIsNotNone(warning)
        self.assertIn("no longer Survival", warning.message)

    def test_residual_selectors_count_as_loaded(self):
        # Issue #397: BESTfoo and written Pack\/foo* consume
        # pending mods and count as the first loaded entry,
        # instead of passing both to the next song.
        for selector in (b"BESTfoo", b"Pack\\/foo*",
                         b"Pack/foo/bar*"):
            with self.subTest(selector=selector):
                raw = (b"#COURSE:T;\n#GAINSECONDS:30;\n"
                       b"#MODS:TIME=10:LEN=5:MODS=reverse;\n"
                       b"#SONG:" + selector + b":Hard:;\n"
                       b"#SONG:Pack/Beta:Medium:;\n")
                document, rows = _open(raw)
                self.assertEqual(
                    rows[0]["_course_entry"].classification,
                    "random-pick")
                snapshot, course_type = data.effect_snapshot(
                    document, rows)
                self.assertEqual(course_type, "Survival")
                self.assertNotEqual(
                    snapshot[("entry", 0)][1], ())
                self.assertEqual(snapshot[("entry", 1)][1], ())
                kinds = [issue.kind for issue in
                         data.validate_queue(rows, _library())]
                self.assertIn("random-pick", kinds)
                self.assertNotIn("unresolved", kinds)

    def test_invalid_criteria_drop_families(self):
        # Proposal 0039 stage 1 (#406): every text-decidable
        # ParseCourseSongSelect drop rule classifies
        # invalid-criteria — not loaded for type (the sticky
        # gain reaches the song, so Survival), pending mods
        # pass through to that song, the row is absent from
        # per_entry, and validation names the real reason.
        fields = [
            "GROUP=,", "TITLE=,,", "ARTIST=,", "GENRE=,",
            "METER=12-8", "METER=-", "METER=1-2-3",
            "BPMRANGE=200-100", "BPMRANGE=1-2-3", "BPMRANGE=-",
            "DURATION=90-60", "DURATION=1-2-3", "DURATION=-",
            "SORT=BEST", "SORT=nope,1", "SORT=BEST,1,2",
            "SORT=,1",
        ]
        for field in fields:
            with self.subTest(field=field):
                raw = (b"#COURSE:T;\n#GAINSECONDS:30;\n"
                       b"#MODS:TIME=10:LEN=5:MODS=reverse;\n"
                       + f"#SONGSELECT:{field};\n".encode()
                       + b"#SONG:Pack/Alpha:Hard:;\n")
                document, rows = _open(raw)
                self.assertEqual(
                    rows[0]["_course_entry"].classification,
                    "invalid-criteria")
                snapshot, course_type = data.effect_snapshot(
                    document, rows)
                self.assertEqual(course_type, "Survival")
                self.assertNotIn(("entry", 0), snapshot)
                self.assertNotEqual(
                    snapshot[("entry", 1)][1], ())
                issues = data.validate_queue(rows, _library())
                kinds = [issue.kind for issue in issues]
                self.assertIn("malformed-entries", kinds)
                self.assertNotIn("criteria", kinds)
                message = next(
                    issue.message for issue in issues
                    if issue.kind == "malformed-entries")
                self.assertIn("malformed #SONGSELECT", message)
                self.assertIn("game drops", message)

    def test_invalid_criteria_note_leads_preview_notes(self):
        # Revision 1 review: duplicate and stale notes are
        # appended before classification notes, so without
        # explicit priority they fill the preview's two
        # lines and hide the malformed-entry note.
        raw = (b"#COURSE:T;\n#SONGSELECT:GROUP=,;\n"
               b"#SONG:Pack/Alpha:Hard:;\n"
               b"#SONG:Pack/Alpha:Hard:;\n")
        _document, rows = _open(raw)
        entry = chart("P", "A")
        issues = data.validate_queue(rows + [entry, entry], [])
        kinds = [issue.kind for issue in issues]
        self.assertIn("duplicates", kinds)
        self.assertIn("stale", kinds)
        self.assertIn("malformed-entries", kinds[:2])
        message = next(
            issue.message for issue in issues
            if issue.kind == "malformed-entries")
        self.assertEqual(
            message,
            "1 entry is a malformed #SONGSELECT entry "
            "the game drops.")
        # The plural form is pinned too: always-singular
        # wording must not pass (Claude, Revision 2).
        raw = (b"#COURSE:T;\n#SONGSELECT:GROUP=,;\n"
               b"#SONGSELECT:METER=12-8;\n"
               b"#SONG:Pack/Alpha:Hard:;\n")
        _document, rows = _open(raw)
        issues = data.validate_queue(rows, _library())
        message = next(
            issue.message for issue in issues
            if issue.kind == "malformed-entries")
        self.assertEqual(
            message,
            "2 entries are malformed #SONGSELECT entries "
            "the game drops.")
        # Priority is within notes only: a confirm-level
        # line still sorts above the malformed note.
        raw = (b"#COURSE:T;\n#SONGSELECT:GROUP=,;\n"
               b"#SONG:Pack/Alpha:Hard:;\n")
        _document, rows = _open(raw)
        double = chart("P", "B", chart_type="dance-double")
        issues = data.validate_queue(rows + [double], [])
        self.assertEqual(issues[0].kind, "mixed-types")
        self.assertEqual(issues[0].severity, "confirm")
        self.assertIn(
            "malformed-entries",
            [issue.kind for issue in issues[1:]])

    def test_valid_criteria_spellings_stay_criteria(self):
        # Unknown sub-parameters and invalid DIFFICULTY=
        # values only log in the game; SORT indexes are a
        # library-dependent bound (range-checked only for
        # MostPlays/FewestPlays, so BEST,99 still reads
        # criteria here, and Randomize/gradebest indexes are
        # never a drop reason).
        fields = [
            "FOO=bar", "DIFFICULTY=Nope", "METER=8-12",
            "METER=10", "GROUP=Pack", "TITLE=A\\,B",
            "SORT=Randomize,99", "SORT=gradebest,99",
            "SORT=BEST,99", "SORT=MostPlays,1",
            "GAINSECONDS==30", "TITLE=A\\=B", "METER=8-8",
            "SORT=gradeworst,1", "SORT=FewestPlays,1",
            "SORT=TopGrades,1",
        ]
        for field in fields:
            with self.subTest(field=field):
                raw = (f"#COURSE:T;\n#SONGSELECT:{field};\n"
                       "#SONG:Pack/Alpha:Hard:;\n").encode()
                _document, rows = _open(raw)
                self.assertEqual(
                    rows[0]["_course_entry"].classification,
                    "criteria")

    def test_colon_less_songselect_loads_empty_field_drops(self):
        raw = (b"#COURSE:T;\n#SONGSELECT;\n"
               b"#SONG:Pack/Alpha:Hard:;\n")
        _document, rows = _open(raw)
        self.assertEqual(
            rows[0]["_course_entry"].classification, "criteria")
        raw = (b"#COURSE:T;\n#SONGSELECT:;\n"
               b"#SONG:Pack/Alpha:Hard:;\n")
        _document, rows = _open(raw)
        self.assertEqual(
            rows[0]["_course_entry"].classification,
            "invalid-criteria")

    def test_missing_semicolon_trim_only_when_hash_closes(self):
        # A following '#' trims trailing whitespace from the
        # last field before validation; end of file does
        # not, so the same text loads there (named bound:
        # the original keeps that reading until reopened).
        for field in ("GROUP=,", "GROUP=", "METER=-",
                      "SORT=BEST,"):
            with self.subTest(field=field):
                raw = (f"#COURSE:T;\n#SONGSELECT:{field}\n"
                       "#SONG:Pack/Alpha:Hard:;\n").encode()
                _document, rows = _open(raw)
                self.assertEqual(
                    rows[0]["_course_entry"].classification,
                    "invalid-criteria")
                raw = f"#COURSE:T;\n#SONGSELECT:{field}\n".encode()
                _document, rows = _open(raw)
                self.assertEqual(
                    rows[0]["_course_entry"].classification,
                    "criteria")

    def test_missing_semicolon_trim_touches_last_field_only(self):
        # The trim applies to the last field only; an earlier
        # field keeping its newline still validates (the
        # GROUP=, list is not empty once the newline is part
        # of its value, as the game reads it).
        raw = (b"#COURSE:T;\n#SONGSELECT:GROUP=,\n"
               b":METER=10\n#SONG:Pack/Alpha:Hard:;\n")
        _document, rows = _open(raw)
        self.assertEqual(
            rows[0]["_course_entry"].classification, "criteria")

    def test_invalid_criteria_at_end_warns_about_nothing(self):
        # Pending mods before a dropped row at end of queue
        # are attributed to no song: removing the row is
        # not an effect change.
        raw = (b"#COURSE:T;\n#SONG:Pack/Alpha:Hard:;\n"
               b"#MODS:TIME=10:LEN=5:MODS=reverse;\n"
               b"#SONGSELECT:GROUP=,;\n")
        document, rows = _open(raw)
        baseline = data.effect_snapshot(document, rows)
        self.assertIsNone(data.effect_warning(
            document, rows[:1], baseline))

    def test_mods_differing_past_time_are_told_apart(self):
        # Directives sharing TIME but differing in LEN/MODS must
        # not compare identical (ChatGPT-6, PR #392): swapping the
        # two missing rows changes which directive lands on Alpha.
        raw = (b"#COURSE:T;\n"
               b"#MODS:TIME=10:LEN=5:MODS=reverse;\n"
               b"#SONG:Pack/Missing:Hard:;\n"
               b"#SONG:Pack/Alpha:Hard:;\n"
               b"#MODS:TIME=10:LEN=8:MODS=mirror;\n"
               b"#SONG:Pack/Gone:Hard:;\n"
               b"#SONG:Pack/Beta:Medium:;\n")
        document, rows = _open(raw)
        baseline = data.effect_snapshot(document, rows)
        edited = [rows[2], rows[1], rows[0], rows[3]]
        warning = data.effect_warning(document, edited, baseline)
        self.assertIsNotNone(warning)
        self.assertIn("Timed mods changed", warning.message)

    def test_repeat_makes_endless_and_beats_lives_and_gain(self):
        raw = (b"#COURSE:T;\n#REPEAT:yes;\n#LIVES:4;\n"
               b"#GAINSECONDS:60;\n#SONG:Pack/Alpha:Hard:;\n")
        document, rows = _open(raw)
        self.assertEqual(
            data.effect_snapshot(document, rows)[1], "Endless")
        raw = raw.replace(b"#REPEAT:yes;", b"#REPEAT:no;")
        document, rows = _open(raw)
        self.assertEqual(
            data.effect_snapshot(document, rows)[1], "Oni")


class CourseValidateOpenedTests(unittest.TestCase):
    """Proposal 0036: validate_queue learns the node key."""

    def test_opened_entries_exempt_from_unsafe_and_stale(self):
        raw = (b"#COURSE:T;\n#SONG:Pack/Missing:Hard:;\n"
               b"#SONG:Pack/*:Hard:;\n#SONGSELECT:TITLE=Alpha;\n")
        _document, rows = _open(raw)
        issues = data.validate_queue(rows, _library())
        kinds = [issue.kind for issue in issues]
        self.assertNotIn("unsafe", kinds)
        self.assertNotIn("stale", kinds)
        self.assertIn("unresolved", kinds)
        self.assertIn("random-pick", kinds)
        self.assertIn("criteria", kinds)

    def test_duplicates_among_opened_count_by_raw_text(self):
        raw = (b"#COURSE:T;\n#SONG:Pack/Alpha:Hard:showcourse;\n"
               b"#SONG:Pack/Alpha:Hard:noshowcourse;\n"
               b"#SONG:Pack/Alpha:Hard:showcourse;\n")
        _document, rows = _open(raw)
        issues = data.validate_queue(rows, _library())
        duplicates = [i for i in issues if i.kind == "duplicates"]
        self.assertEqual(len(duplicates), 1)
        self.assertIn("1 duplicate", duplicates[0].message)


class CourseBytesWriterTests(unittest.TestCase):
    """Proposal 0036: the layer-0 atomic bytes writer."""

    def test_write_replaces_and_preserves_permission_bits(self):
        import os
        import sys
        if sys.platform.startswith("win"):
            # Windows mode bits do not carry POSIX permissions
            # (Codex, PR #392); the write itself is covered below.
            self.skipTest("POSIX permission bits")
        import stat
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "course.crs"
            path.write_bytes(b"old")
            os.chmod(path, 0o640)
            data.write_course_bytes_atomically(b"new", str(path))
            self.assertEqual(path.read_bytes(), b"new")
            self.assertEqual(
                stat.S_IMODE(os.stat(path).st_mode), 0o640)
            self.assertEqual(
                [p.name for p in Path(directory).iterdir()],
                ["course.crs"])

    def test_new_file_gets_usual_mode_not_mkstemp_0600(self):
        import os
        import stat
        import sys
        import tempfile
        from pathlib import Path
        if sys.platform.startswith("win"):
            self.skipTest("POSIX permission bits")
        with tempfile.TemporaryDirectory() as directory:
            # 0666 masked by the umask, as a plain create gives:
            # 0644 under the usual 022, 0640 under 027.
            for umask, expected in ((0o022, 0o644), (0o027, 0o640)):
                with self.subTest(umask=oct(umask)):
                    previous = os.umask(umask)
                    try:
                        path = Path(directory) / f"new-{umask:o}.crs"
                        data.write_course_bytes_atomically(
                            b"new", str(path))
                        # Reading the umask must not change it:
                        # probing with the same value returns the
                        # current one (PR #392 Revision 2 panel).
                        self.assertEqual(os.umask(umask), umask)
                    finally:
                        os.umask(previous)
                    self.assertEqual(path.read_bytes(), b"new")
                    self.assertEqual(
                        stat.S_IMODE(os.stat(path).st_mode),
                        expected)

    def test_write_through_symlink_writes_the_target(self):
        import os
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "real.crs"
            target.write_bytes(b"old")
            link = Path(directory) / "link.crs"
            try:
                os.symlink(target, link)
            except (OSError, NotImplementedError):
                self.skipTest("symlinks unavailable")
            data.write_course_bytes_atomically(b"new", str(link))
            self.assertEqual(target.read_bytes(), b"new")
            self.assertTrue(link.is_symlink())

    def test_failed_write_leaves_original_and_no_temp(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "course.crs"
            path.write_bytes(b"old")
            with patch("os.replace", side_effect=OSError("boom")):
                with self.assertRaises(OSError):
                    data.write_course_bytes_atomically(
                        b"new", str(path))
            self.assertEqual(path.read_bytes(), b"old")
            self.assertEqual(
                [p.name for p in Path(directory).iterdir()],
                ["course.crs"])


class CourseEffectIdentityTests(unittest.TestCase):
    def test_exact_duplicate_entries_are_told_apart(self):
        raw = (b"#COURSE:T;\n#SONG:Pack/Alpha:Hard:;\n"
               b"#MODS:X=1;\n#SONG:Pack/Alpha:Hard:;\n")
        document, rows = _open(raw)
        baseline = data.effect_snapshot(document, rows)
        self.assertEqual(len(baseline[0]), 2)
        # Deleting the second duplicate leaves the first exactly as
        # it was; keying the baseline by raw text would conflate the
        # two and report a phantom mods change.
        self.assertIsNone(
            data.effect_warning(document, rows[:1], baseline))


class CourseDetailsTests(unittest.TestCase):
    """Proposal 0037: header occurrence parsing and span editing."""

    def parse(self, text):
        document, nodes = data.parse_course_document(text.encode())
        rows = data.resolve_course_entries(nodes, [])
        return document, rows

    def serialize(self, text, details=None, title=None):
        document, rows = self.parse(text)
        return data.serialize_course_document(
            document, rows, document.title if title is None else title,
            details).decode()

    def test_fixture_details_and_byte_identity(self):
        from pathlib import Path
        raw = Path("tests/fixtures/course_headers.crs").read_bytes()
        document, nodes = data.parse_course_document(raw)
        rows = data.resolve_course_entries(nodes, [])
        self.assertEqual(document.details, data.CourseDetails(
            translit="Headers Translit", scripter="Someone",
            description="A course", banner="banner.png",
            background="bg.png", lives=4, meter=12, gain=60.0))
        self.assertEqual(data.serialize_course_document(
            document, rows, document.title), raw)
        self.assertEqual(data.serialize_course_document(
            document, rows, document.title, document.details), raw)

    def test_last_occurrence_wins_and_only_it_rewrites(self):
        text = ("#COURSE:T;\n#LIVES:4; // shadowed\n"
                "#SONG:P/A:Hard:;\n#LIVES:2;\n")
        document, _rows = self.parse(text)
        self.assertEqual(document.details.lives, 2)
        out = self.serialize(text, data.CourseDetails(lives=3))
        self.assertIn("#LIVES:4; // shadowed", out)
        self.assertTrue(out.endswith("#LIVES:3;\n"))
        cleared = self.serialize(text, data.CourseDetails())
        self.assertEqual(cleared.count("#LIVES:0;"), 2)

    def test_repeat_any_yes_and_uncheck_rewrites_yes_only(self):
        text = ("#COURSE:T;\n#REPEAT:yes;\n#SONG:P/A:Hard:;\n"
                "#REPEAT:no;\n")
        document, _rows = self.parse(text)
        self.assertTrue(document.details.repeat)
        self.assertEqual(self.serialize(
            text, data.CourseDetails(repeat=True)), text)
        out = self.serialize(text, data.CourseDetails(repeat=False))
        self.assertNotIn("yes", out)
        self.assertEqual(out.count("#REPEAT:no;"), 2)

    def test_meter_strict_recognition(self):
        cases = [
            ("#METER:Regular:12;", 12),
            ("#METER:9;", 9),
            ("#METER:Regular:0;", 0),
            ("#METER:;", 0),
            ("#METER:Difficult;", 0),
            ("#METER:Difficult:14;", None),
            ("#METER: Regular:5;", None),
            ("#METER:Regular:5:x;", None),
            ("#METER;", None),
            ("#METER:Banana:5;", None),
        ]
        for directive, expected in cases:
            with self.subTest(directive=directive):
                document, _rows = self.parse(
                    f"#COURSE:T;\n{directive}\n#SONG:P/A:Hard:;\n")
                self.assertEqual(document.details.meter, expected)
        document, _rows = self.parse(
            "#COURSE:T;\n#METER:Regular:12;\n#METER;\n"
            "#SONG:P/A:Hard:;\n")
        self.assertEqual(document.details.meter, 12)

    def test_meter_clear_deletes_directives_not_values(self):
        text = ("#COURSE:T;\n#METER:Regular:12;\n"
                "#METER:Difficult:14;\n#SONG:P/A:Hard:;\n")
        out = self.serialize(text, data.CourseDetails())
        self.assertNotIn("Regular", out)
        self.assertIn("#METER:Difficult:14;", out)
        document, _rows = self.parse(out)
        self.assertIsNone(document.details.meter)
        # Explicit 0 is distinct and round-trips as 0.
        zero = self.serialize(text, data.CourseDetails(meter=0))
        self.assertIn("#METER:Regular:0;", zero)
        self.assertEqual(self.parse(zero)[0].details.meter, 0)

    def test_meter_delete_whitespace_edges(self):
        cases = [
            # Same-line comment preserved, indentation stays.
            ("#COURSE:T;\n  #METER:Regular:12; // keep\n"
             "#SONG:P/A:Hard:;\n",
             "#COURSE:T;\n   // keep\n#SONG:P/A:Hard:;\n"),
            # Sharing a line with a song keeps the line ending.
            ("#COURSE:T;\n#SONG:P/A:Hard:; #METER:Regular:12;\n"
             "#SONG:P/B:Hard:;\n",
             "#COURSE:T;\n#SONG:P/A:Hard:; \n#SONG:P/B:Hard:;\n"),
            # Two deleted directives alone take the whole line.
            ("#COURSE:T;\n#METER:Regular:12; #METER:9;\n"
             "#SONG:P/A:Hard:;\n",
             "#COURSE:T;\n#SONG:P/A:Hard:;\n"),
            # In-directive comment deleted with the span.
            ("#COURSE:T;\n#METER:Regular:12 // note\n;\n"
             "#SONG:P/A:Hard:;\n",
             "#COURSE:T;\n#SONG:P/A:Hard:;\n"),
            # Colon-less #METER; untouched.
            ("#COURSE:T;\n#METER;\n#METER:Regular:12;\n"
             "#SONG:P/A:Hard:;\n",
             "#COURSE:T;\n#METER;\n#SONG:P/A:Hard:;\n"),
        ]
        for text, expected in cases:
            with self.subTest(text=text):
                self.assertEqual(
                    self.serialize(text, data.CourseDetails()),
                    expected)

    def test_engine_numeric_spellings(self):
        self.assertEqual(data.engine_string_to_int("1e2"), 1)
        self.assertEqual(data.engine_string_to_int("3abc"), 3)
        self.assertEqual(data.engine_string_to_int("  -12x"), -12)
        self.assertEqual(data.engine_string_to_int("9999999999"), 0)
        self.assertEqual(data.engine_string_to_int(" 3"), 0)
        self.assertEqual(data.engine_string_to_int("٣"), 0)
        self.assertEqual(data.engine_string_to_float("60abc"), 60.0)
        self.assertEqual(data.engine_string_to_float("0x10"), 16.0)
        self.assertEqual(data.engine_string_to_float("nan"), 0.0)
        self.assertEqual(data.engine_string_to_float("inf"), 0.0)
        self.assertEqual(data.engine_string_to_float("1e999"), 0.0)
        document, _rows = self.parse(
            "#COURSE:T;\n#LIVES:1e2;\n#GAINSECONDS:nan;\n"
            "#SONG:P/A:Hard:;\n")
        self.assertEqual(document.details.lives, 1)
        self.assertEqual(document.details.gain, 0.0)

    def test_colon_less_rewrites_insert_colon(self):
        text = "#COURSE;\n#LIVES;\n#SONG:P/A:Hard:;\n"
        self.assertEqual(self.serialize(text), text)
        out = self.serialize(
            text, data.CourseDetails(lives=4), title="New")
        self.assertEqual(
            out, "#COURSE:New;\n#LIVES:4;\n#SONG:P/A:Hard:;\n")

    def test_insertion_positions_and_joining(self):
        details = data.CourseDetails(lives=2, gain=60.0)
        out = self.serialize(
            "#COURSE:T;\n#SONG:P/A:Hard:;\n", details)
        self.assertEqual(
            out, "#COURSE:T;\n#LIVES:2;\n#GAINSECONDS:60;\n"
                 "#SONG:P/A:Hard:;\n")
        # Header-only unterminated title does not fuse: the
        # inserted details terminate it at its exact end
        # (Proposal 0043 stage 1, Revision 2).
        self.assertEqual(
            self.serialize("#COURSE:T", data.CourseDetails(lives=2)),
            "#COURSE:T;\n#LIVES:2;\n")
        # Leading #MODS chunk: inserts land after it, before entry.
        out = self.serialize(
            "#MODS:TIME=1;\n#COURSE:T;\n#SONG:P/A:Hard:;\n",
            data.CourseDetails(gain=60.0))
        self.assertLess(out.index("#GAINSECONDS"),
                        out.index("#SONG"))
        self.assertGreater(out.index("#GAINSECONDS"),
                           out.index("#MODS"))

    def test_unchanged_odd_spellings_survive_other_edit(self):
        text = ("#COURSE:T;\n#LIVES:04;\n#GAINSECONDS:60.0;\n"
                "#SONG:P/A:Hard:;\n")
        document, _rows = self.parse(text)
        details = data.CourseDetails(
            lives=4, gain=60.0, description="Hi")
        out = self.serialize(text, details)
        self.assertIn("#LIVES:04;", out)
        self.assertIn("#GAINSECONDS:60.0;", out)
        self.assertEqual(document.details.lives, 4)

    def test_gain_scope_and_songselect_first(self):
        text = ("#COURSE:T;\n#GAINSECONDS:60;\n"
                "#SONGSELECT:METER=10;\n#SONG:P/A:Hard:;\n"
                "#GAINSECONDS:5;\n#SONG:P/B:Hard:;\n")
        document, rows = self.parse(text)
        self.assertEqual(document.details.gain, 60.0)
        snapshot, course_type = data.effect_snapshot(
            document, rows, document.details)
        self.assertEqual(course_type, "Nonstop")
        gains = [gain for gain, _mods in snapshot.values()]
        self.assertEqual(gains, [0.0, 60.0, 5.0])

    def test_format_new_course_details(self):
        body = data.format_new_course(
            "T", ["#SONG:P/A:Hard:;"],
            details=data.CourseDetails(
                description="Hi", meter=0, gain=0.1))
        self.assertEqual(
            body, "#COURSE:T;\n#DESCRIPTION:Hi;\n"
                  "#METER:Regular:0;\n#GAINSECONDS:0.1;\n"
                  "#SONG:P/A:Hard:;\n")
        self.assertEqual(
            data.format_new_course(
                "T", ["#SONG:P/A:Hard:;"],
                details=data.CourseDetails()),
            "#COURSE:T;\n#SONG:P/A:Hard:;\n")
        self.assertEqual(data.format_course_gain(1 / 3), "0.33333334")
        self.assertEqual(data.format_course_gain(60.0), "60")

    def test_effect_delta_rebaseline(self):
        text = ("#COURSE:T;\n#GAINSECONDS:60;\n"
                "#SONG:P/A:Hard:;\n#SONG:P/B:Hard:;\n")
        document, rows = self.parse(text)
        baseline = data.effect_snapshot(document, rows)
        # Delete-first style edit is simulated by dropping a row
        # after a mid-course change in the warning tests; here a
        # description-only apply must not move the baseline.
        old = data.effect_snapshot(document, rows, document.details)
        described = data.CourseDetails(
            gain=60.0, description="Hi")
        new = data.effect_snapshot(document, rows, described)
        self.assertEqual(
            data.adjust_effect_baseline(baseline, old, new), baseline)
        # Deliberate lives: baseline type moves with current.
        lived = data.CourseDetails(gain=60.0, lives=4)
        new = data.effect_snapshot(document, rows, lived)
        adjusted = data.adjust_effect_baseline(baseline, old, new)
        self.assertIsNone(data.effect_warning(
            document, rows, adjusted, lived))

    def test_meter_clear_overlapping_delete_ranges(self):
        # In-directive comment over a line break plus another
        # #METER: whole-line ranges overlap without being
        # identical; union, never half-delete (PR #394 panel).
        for text in (
                "#COURSE:T;\n#METER:Regular:7 // c\n;#METER:2;\n"
                "#SONG:P/A:Hard:;\n",
                "#COURSE:T;\n#METER:Regular:7 // c\n; #METER:;\n"
                "#SONG:P/A:Hard:;\n",
                "#COURSE:T;\n#METER:2; #METER:Regular:7 // c\n;\n"
                "#SONG:P/A:Hard:;\n"):
            with self.subTest(text=text):
                out = self.serialize(text, data.CourseDetails())
                self.assertEqual(
                    out, "#COURSE:T;\n#SONG:P/A:Hard:;\n")
                self.assertIsNone(self.parse(out)[0].details.meter)

    def test_overlapping_rewrites_assert_not_skip(self):
        with self.assertRaises(AssertionError):
            data._apply_rewrites(
                "abcdef", [(0, 3, "x"), (2, 5, "y")])

    def test_meter_clear_cr_only_line_boundaries(self):
        alone = ("#COURSE:T;\r#METER:Regular:12;\r"
                 "#SONG:P/A:Hard:;\r")
        self.assertEqual(
            self.serialize(alone, data.CourseDetails()),
            "#COURSE:T;\r#SONG:P/A:Hard:;\r")
        shared = ("#COURSE:T;\r#SONG:P/A:Hard:; "
                  "#METER:Regular:12;\r#SONG:P/B:Hard:;\r")
        self.assertEqual(
            self.serialize(shared, data.CourseDetails()),
            "#COURSE:T;\r#SONG:P/A:Hard:; \r"
            "#SONG:P/B:Hard:;\r")

    def test_meter_clear_crlf_line_boundaries(self):
        # CRLF is one break: clearing an alone meter line must not
        # leave a lone LF behind (PR #394 Revision 1 panel).
        alone = ("#COURSE:T;\r\n#METER:Regular:12;\r\n"
                 "#SONG:P/A:Hard:;\r\n")
        self.assertEqual(
            self.serialize(alone, data.CourseDetails()),
            "#COURSE:T;\r\n#SONG:P/A:Hard:;\r\n")
        shared = ("#COURSE:T;\r\n#SONG:P/A:Hard:; "
                  "#METER:Regular:12;\r\n#SONG:P/B:Hard:;\r\n")
        self.assertEqual(
            self.serialize(shared, data.CourseDetails()),
            "#COURSE:T;\r\n#SONG:P/A:Hard:; \r\n"
            "#SONG:P/B:Hard:;\r\n")
        indented = ("#COURSE:T;\r\n  #METER:Regular:12;  \r\n"
                    "#SONG:P/A:Hard:;\r\n")
        self.assertEqual(
            self.serialize(indented, data.CourseDetails()),
            "#COURSE:T;\r\n#SONG:P/A:Hard:;\r\n")
        # The CRLF consume must not eat a following blank line
        # when the meter line ends in a plain LF or CR
        # (PR #394 Revision 2 panel).
        for ending in ("\n", "\r"):
            blank_after = (
                "#COURSE:T;" + ending + "#METER:Regular:12;"
                + ending + ending + "#SONG:P/A:Hard:;" + ending)
            self.assertEqual(
                self.serialize(blank_after, data.CourseDetails()),
                "#COURSE:T;" + ending + ending
                + "#SONG:P/A:Hard:;" + ending)

    def test_numeric_leading_nbsp_reads_as_game(self):
        # Unicode strip must not skip a no-break space the
        # game's byte parser stops at (PR #394 panel).
        document, rows = self.parse(
            "#COURSE:T;\n#LIVES:\xa04;\n"
            "#METER:Regular:\xa012;\n#GAINSECONDS:\xa060;\n"
            "#SONG:P/A:Hard:;\n")
        self.assertEqual(document.details.lives, 0)
        self.assertEqual(document.details.meter, 0)
        self.assertEqual(document.details.gain, 0.0)
        _snapshot, course_type = data.effect_snapshot(
            document, rows, document.details)
        self.assertEqual(course_type, "Nonstop")

    def test_effect_snapshot_engine_numerics(self):
        cases = [
            ("#LIVES:3abc;", "Oni"),
            ("#LIVES:1e2;", "Oni"),
            ("#LIVES:\xa04;", "Nonstop"),
            ("#GAINSECONDS:60abc;", "Survival"),
            ("#GAINSECONDS:0x10;", "Survival"),
            ("#GAINSECONDS:inf;", "Nonstop"),
            ("#GAINSECONDS:nan;", "Nonstop"),
            ("#GAINSECONDS:\xa030;", "Nonstop"),
        ]
        for directive, expected in cases:
            with self.subTest(directive=directive):
                document, rows = _open(
                    f"#COURSE:T;\n{directive}\n"
                    "#SONG:Pack/Alpha:Hard:;\n".encode())
                _snapshot, course_type = data.effect_snapshot(
                    document, rows)
                self.assertEqual(course_type, expected)

    def test_title_trailing_backslash_refused_library_side(self):
        self.assertIsNotNone(data.validate_course_title("abc\\"))
        self.assertIsNotNone(data.validate_course_title("abc\\ "))

    def test_gain_float32_normalisation_preserves_spelling(self):
        text = ("#COURSE:T;\n#GAINSECONDS:0.100;\n"
                "#SONG:P/A:Hard:;\n")
        self.assertEqual(
            self.serialize(text, data.CourseDetails(gain=0.1)),
            text)
        self.assertEqual(data.format_course_gain(float("inf")), "0")
        self.assertEqual(data.format_course_gain(-5.0), "0")

    def test_relative_course_path(self):
        self.assertEqual(
            data.relative_course_path(
                "/courses/pack/banner.png", "/courses"),
            "pack/banner.png")


class CourseDetailsPinTests(unittest.TestCase):
    """Extra Proposal 0037 pins the mutation list names."""

    def parse(self, text):
        document, nodes = data.parse_course_document(text.encode())
        return document, data.resolve_course_entries(nodes, [])

    def test_inserted_fields_before_comment_prefix_chunk(self):
        text = "#COURSE:T;\n// about Alpha\n#SONG:P/A:Hard:;\n"
        document, rows = self.parse(text)
        out = data.serialize_course_document(
            document, rows, "T",
            data.CourseDetails(lives=2)).decode()
        self.assertLess(out.index("#LIVES"), out.index("// about"))

    def test_same_segment_rewrites_do_not_shift(self):
        text = ("#COURSE:Old;\n#DESCRIPTION:short;\n#LIVES:4;\n"
                "#SONG:P/A:Hard:;\n")
        document, rows = self.parse(text)
        out = data.serialize_course_document(
            document, rows, "A much longer title",
            data.CourseDetails(
                description="a much longer description",
                lives=0)).decode()
        self.assertIn("#COURSE:A much longer title;", out)
        self.assertIn("#DESCRIPTION:a much longer description;", out)
        self.assertIn("#LIVES:0;", out)

    def test_adjust_baseline_keeps_preexisting_type_warning(self):
        baseline = ({("entry", 0): (60.0, ())}, "Survival")
        old = ({("entry", 0): (0.0, ())}, "Nonstop")
        new = ({("entry", 0): (0.0, ())}, "Nonstop")
        adjusted = data.adjust_effect_baseline(baseline, old, new)
        self.assertEqual(adjusted[1], "Survival")


class EntrySettingsTests(unittest.TestCase):
    """Proposal 0038 stage 1: parsing, surgery, gain, summary."""

    def _settings(self, third):
        _doc, rows = _open(
            f"#COURSE:T;\n#SONG:Pack/Alpha:Hard:{third};\n".encode())
        return rows[0]["_entry_settings"]

    def _serialize_with(self, raw, index, settings, details=None):
        document, rows = _open(raw)
        rows[index]["_entry_settings"] = settings
        return data.serialize_course_document(
            document, rows, document.title, details)

    def test_third_field_parsing_engine_rules(self):
        cases = [
            ("showcourse, noshowcourse", "show"),
            ("noshowcourse, showcourse", "hide"),
            ("SHOWCOURSE", "show"),
            ("\tshowcourse ", "show"),
        ]
        for third, secret in cases:
            with self.subTest(third=third):
                self.assertEqual(self._settings(third).secret, secret)
        for third, award in [
                ("award2, award5", 2), ("award0", 0),
                ("awardx", 0), ("award2147483648", 0),
                ("award2x", 2), ("award-5", None), ("award", None)]:
            with self.subTest(third=third):
                self.assertEqual(self._settings(third).award, award)
        self.assertEqual(self._settings("award").mods, "award")
        self.assertTrue(self._settings("nodifficult").no_difficult)
        # Exact trim set and no backslash unescaping: these are mods.
        for third in ("\vshowcourse", "\fshowcourse",
                      "\u00a0showcourse", "showcours\\e"):
            with self.subTest(third=repr(third)):
                settings = self._settings(third)
                self.assertIsNone(settings.secret)
                self.assertEqual(settings.mods, third)

    def test_comment_aware_commas_and_comment_inside_token(self):
        settings = self._settings("2x // a, b")
        self.assertEqual(settings.mods, "2x")
        raw = (b"#COURSE:T;\n"
               b"#SONG:Pack/Alpha:Hard:2x // a, b;\n")
        out = self._serialize_with(
            raw, 0, data.EntrySettings(mods="wave"))
        self.assertIn(b"#SONG:Pack/Alpha:Hard:wave; // a, b;", out)
        out = self._serialize_with(raw, 0, data.EntrySettings())
        self.assertIn(b"#SONG:Pack/Alpha:Hard:; // a, b;", out)
        # Comment inside a token: reads award2, preserved when
        # unchanged, whole span spent when award changes.
        raw = (b"#COURSE:T;\n"
               b"#SONG:Pack/Alpha:Hard:award//c\n2;\n")
        document, rows = _open(raw)
        self.assertEqual(rows[0]["_entry_settings"].award, 2)
        self.assertEqual(
            data.serialize_course_document(
                document, rows, document.title), raw)
        out = self._serialize_with(
            raw, 0, data.EntrySettings(award=3))
        self.assertIn(b"#SONG:Pack/Alpha:Hard:award3;", out)
        self.assertNotIn(b"//c", out)
        # The newline ending a comment stays in the token, so a
        # comment splitting a word does not join it (PR #398).
        for third, check in [
                ("showcou//c\nrse", ("secret", None)),
                ("nodiff//c\nicult", ("no_difficult", False))]:
            settings = self._settings(third)
            self.assertEqual(getattr(settings, check[0]), check[1])
            self.assertEqual(settings.mods, third.replace("//c", ""))
        self.assertEqual(self._settings("2//c\nx").mods, "2\nx")
        self.assertEqual(self._settings("award1//c\n2").award, 1)

    def test_secret_defaults_and_normalize_mods(self):
        for path, expected in [
                ("Pack/Alpha", "shown"), ("*", "hidden"),
                ("Pack/*", "hidden"), ("Pack/foo*", "hidden"),
                ("BEST1", "shown"), ("BESTfoo", "shown"),
                ("WORST1", "shown"), ("GRADEBEST1", "shown"),
                ("GRADEWORST1", "shown"),
                ("best1", "shown")]:
            with self.subTest(path=path):
                self.assertEqual(
                    data.entry_secret_default(path), expected)
        canonical, error = data.normalize_entry_mods(
            " Reverse , ,2x ")
        self.assertEqual((canonical, error), ("Reverse, 2x", None))
        for text in ("\u00a0showcourse", "\vshowcourse"):
            canonical, error = data.normalize_entry_mods(text)
            self.assertIsNone(error)
            self.assertEqual(canonical, text)
        for text, needle in [
                ("showcourse", "Show"), ("noshowcourse", "Hide"),
                ("nodifficult", "locked-difficulty"),
                ("award2", "Award lives"), ("a;b", "semicolons"),
                ("a:b", "colons"), ("a#b", "'#'"),
                ("a//b", "comment"), ("a\\b", "backslashes")]:
            with self.subTest(text=text):
                canonical, error = data.normalize_entry_mods(text)
                self.assertIsNone(canonical)
                self.assertIn(needle, error)
        self.assertEqual(
            data.normalize_entry_mods("award"), ("award", None))
        _canonical, error = data.normalize_entry_mods(
            "wave=2", timed=True)
        self.assertIn("truncate", error)

    def test_absent_key_default_and_fresh_generation(self):
        row = {"Course path": "Pack/Alpha", "Difficulty": "Hard"}
        self.assertEqual(
            data.row_entry_settings(row), data.EntrySettings())
        self.assertEqual(
            data.course_song_lines([row]),
            ["#SONG:Pack/Alpha:Hard:;"])
        self.assertNotIn("_entry_settings", row)
        row["_entry_settings"] = data.EntrySettings(
            secret="hide", no_difficult=True, award=0,
            mods="reverse", gain=30.0)
        self.assertEqual(data.course_song_lines([row]), [
            "#GAINSECONDS:30;",
            "#SONG:Pack/Alpha:Hard:noshowcourse, nodifficult, "
            "award0, reverse;",
        ])
        # Node-less generated gain is visible to effect_snapshot.
        document, rows = _open(
            b"#COURSE:T;\n#SONG:Pack/Alpha:Hard:;\n")
        fresh = {"Pack": "Pack", "Title": "Beta",
                 "Course path": "Pack/Beta",
                 "Difficulty": "Medium", "_queue_id": 99,
                 "_entry_settings": data.EntrySettings(gain=45.0)}
        snapshot, course_type = data.effect_snapshot(
            document, rows + [fresh])
        self.assertEqual(snapshot[("queue", 99)][0], 45.0)
        # Append writes settings honestly.
        addition = data.course_append_bytes(
            b"#COURSE:T;\n#SONG:Pack/Alpha:Hard:;\n",
            data.course_song_lines([row]))
        self.assertIn(b"#GAINSECONDS:30;", addition)
        self.assertIn(b"noshowcourse", addition)

    def test_token_surgery_preserves_and_removes_shadowed(self):
        raw = (b"#COURSE:T;\n#SONG:Pack/Alpha:Hard:"
               b"showcourse, noshowcourse, reverse:extra;\n")
        out = self._serialize_with(raw, 0, data.EntrySettings(
            mods="reverse"))
        self.assertIn(
            b"#SONG:Pack/Alpha:Hard:reverse:extra;", out)
        # Append before a trailing comment; extra fields kept.
        raw = (b"#COURSE:T;\n#SONG:Pack/Alpha:Hard:"
               b"reverse // note:extra;\n")
        out = self._serialize_with(raw, 0, data.EntrySettings(
            secret="hide", mods="reverse"))
        self.assertIn(
            b"reverse, noshowcourse; // note:extra;", out)
        # Backslash spelling in an untouched token survives.
        raw = (b"#COURSE:T;\n#SONG:Pack/Alpha:Hard:"
               b"showcours\\e, reverse;\n")
        out = self._serialize_with(raw, 0, data.EntrySettings(
            mods="showcours\\e, wave"))
        self.assertIn(b"showcours\\e, wave;", out)

    def test_trailing_empty_token_removal_plus_append(self):
        # Removing the last significant token while appending
        # another setting, with a trailing ", " empty token,
        # must not overlap rewrites (PR #398 panel crash).
        cases = [
            ("noshowcourse , ", data.EntrySettings(award=1),
             b"#SONG:Pack/Alpha:Hard:award1 ;"),
            ("nodifficult, ", data.EntrySettings(award=1),
             b"#SONG:Pack/Alpha:Hard:award1 ;"),
            ("award2, ", data.EntrySettings(mods="x"),
             b"#SONG:Pack/Alpha:Hard:x ;"),
            ("2x, ", data.EntrySettings(award=1),
             b"#SONG:Pack/Alpha:Hard:award1 ;"),
            ("a,showcourse, ",
             data.EntrySettings(mods="a", award=1),
             b"#SONG:Pack/Alpha:Hard:a,award1 ;"),
        ]
        for third, settings, expected in cases:
            with self.subTest(third=third):
                raw = ("#COURSE:T;\n#SONG:Pack/Alpha:Hard:"
                       f"{third};\n").encode()
                document, rows = _open(raw)
                rows[0]["_entry_settings"] = settings
                out = data.serialize_course_document(
                    document, rows, document.title)
                self.assertIn(expected, out)
                # The effect snapshot derives the same pieces.
                data.effect_snapshot(document, rows)
                _doc, reparsed = _open(out)
                self.assertEqual(
                    reparsed[0]["_entry_settings"].award,
                    settings.award)
                self.assertEqual(
                    reparsed[0]["_entry_settings"].mods,
                    settings.mods)

    def test_append_reuses_trailing_comma_and_comment_surgery(self):
        # Retaining the last token while appending reuses the
        # trailing comma instead of doubling it (PR #398).
        cases = [
            ("noshowcourse , ",
             data.EntrySettings(secret="hide", award=1),
             b"#SONG:Pack/Alpha:Hard:noshowcourse , award1 ;"),
            ("2x,", data.EntrySettings(mods="2x", award=1),
             b"#SONG:Pack/Alpha:Hard:2x, award1;"),
            ("reverse, noshowcourse,",
             data.EntrySettings(mods="reverse", award=1),
             b"#SONG:Pack/Alpha:Hard:reverse, award1;"),
            ("reverse, noshowcourse",
             data.EntrySettings(mods="reverse", award=1),
             b"#SONG:Pack/Alpha:Hard:reverse, award1;"),
        ]
        for third, settings, expected in cases:
            with self.subTest(third=third):
                raw = ("#COURSE:T;\n#SONG:Pack/Alpha:Hard:"
                       f"{third};\n").encode()
                out = self._serialize_with(raw, 0, settings)
                self.assertIn(expected, out)
        # Comment-split tokens with several families changing
        # at once: no crash, no fused token, re-reads as the
        # target (PR #398 panel fuzz family).
        cases = [
            ("awar//c\nd2",
             data.EntrySettings(
                 secret="hide", award=1, mods="award")),
            ("sh//c\nowcourse", data.EntrySettings(award=5)),
            ("nodifficult//c\n", data.EntrySettings(award=1)),
            ("showcou//c\nrse, reverse",
             data.EntrySettings(
                 secret="show", mods="reverse", award=5)),
            ("award2//c\n, reverse",
             data.EntrySettings(
                 secret="hide", mods="reverse", award=5)),
            # Surgery cannot place these appends cleanly; the
            # verified fallback regenerates the third field.
            ("award2//c\n, award//c\n2",
             data.EntrySettings(
                 no_difficult=True, award=5, mods="award")),
        ]
        for third, settings in cases:
            with self.subTest(third=third):
                raw = ("#COURSE:T;\n#SONG:Pack/Alpha:Hard:"
                       f"{third};\n").encode()
                document, rows = _open(raw)
                rows[0]["_entry_settings"] = settings
                out = data.serialize_course_document(
                    document, rows, document.title)
                data.effect_snapshot(document, rows)
                _doc, reparsed = _open(out)
                got = reparsed[0]["_entry_settings"]
                self.assertEqual(
                    (got.secret, got.no_difficult, got.award,
                     got.mods),
                    (settings.secret, settings.no_difficult,
                     settings.award, settings.mods))
        # Unterminated, surgery cannot place the appends and
        # the verified fallback regenerates the third field.
        raw = (b"#COURSE:T;\n"
               b"#SONG:Pack/Alpha:Hard:award2//c\n, award//c\n2\n")
        out = self._serialize_with(
            raw, 0, data.EntrySettings(
                no_difficult=True, award=5, mods="award"))
        _doc, reparsed = _open(out)
        got = reparsed[0]["_entry_settings"]
        self.assertEqual(
            (got.no_difficult, got.award, got.mods),
            (True, 5, "award"))
        # The fallback rebuild preserves comments and
        # spelling outside changed tokens; only a changed
        # token's own comment is spent (PR #398 panel).
        raw = (b"#COURSE:T;\n#SONG:Pack/Alpha:Hard:"
               b"award2//c\n, // keep\n, Reverse;\n")
        document, rows = _open(raw)
        node = rows[0]["_course_entry"]
        rebuilt = data._rebuild_third_field(
            node, data.EntrySettings(
                award=5, mods="Reverse"))
        self.assertIn("// keep", rebuilt)
        self.assertIn("Reverse", rebuilt)
        self.assertIn("award5", rebuilt)
        # Adjacent removals across line breaks leave no
        # empty slot between commas (PR #398 panel nit).
        raw = (b"#COURSE:T;\n#SONG:Pack/Alpha:Hard:"
               b"reverse,\nshowcourse,\nnodifficult;\n")
        out = self._serialize_with(
            raw, 0, data.EntrySettings(
                mods="reverse", award=1))
        self.assertIn(b":reverse,\naward1;", out)
        self.assertNotIn(b",\n,", out)
        # The unterminated crash reproducer from the panel.
        raw = (b"#COURSE:T;\n"
               b"#SONG:Pack/Alpha:Hard:awar//c\nd2\n")
        out = self._serialize_with(
            raw, 0, data.EntrySettings(
                secret="hide", award=1, mods="award"))
        _doc, reparsed = _open(out)
        self.assertEqual(reparsed[0]["_entry_settings"].award, 1)
        self.assertEqual(
            reparsed[0]["_entry_settings"].secret, "hide")

    def test_insert_fields_into_short_entries(self):
        cases = [
            (b"#COURSE:T;\n#SONG:Pack/Alpha:Hard;\n",
             b"#SONG:Pack/Alpha:Hard:noshowcourse;"),
            (b"#COURSE:T;\n#SONG:Pack/Alpha;\n",
             b"#SONG:Pack/Alpha::noshowcourse;"),
            (b"#COURSE:T;\n#SONG;\n",
             b"#SONG:Pack/Alpha:Hard:noshowcourse;"),
            (b"#COURSE:T;\n#SONG:Pack/Alpha:Hard // note\n"
             b"#SONG:Pack/Beta:Medium:;\n",
             b"#SONG:Pack/Alpha:Hard:noshowcourse; // note"),
        ]
        for raw, expected in cases:
            with self.subTest(raw=raw):
                document, rows = _open(raw)
                # Colon-less regeneration uses node fields, which
                # are empty there; seed them as resolve would not.
                if b"#SONG;" in raw:
                    node = rows[0]["_course_entry"]
                    import dataclasses
                    rows[0]["_course_entry"] = dataclasses.replace(
                        node, path="Pack/Alpha", difficulty="Hard")
                rows[0]["_entry_settings"] = data.EntrySettings(
                    secret="hide")
                out = data.serialize_course_document(
                    document, rows, document.title)
                self.assertIn(expected, out)

    def test_gain_rewrite_clear_insert(self):
        raw = (b"#COURSE:T;\n#SONG:Pack/Alpha:Hard:;\n"
               b"#GAINSECONDS:10;\n#GAINSECONDS;\n"
               b"#SONG:Pack/Beta:Medium:;\n")
        document, rows = _open(raw)
        self.assertEqual(rows[1]["_entry_settings"].gain, 0.0)
        out = self._serialize_with(
            raw, 1, data.EntrySettings(gain=25.0))
        self.assertIn(b"#GAINSECONDS:10;\n#GAINSECONDS:25;", out)
        out = self._serialize_with(raw, 1, data.EntrySettings())
        self.assertNotIn(b"GAINSECONDS", out)
        # Negative/junk read as written 0.
        for spelling in (b"-5", b"junk"):
            raw2 = (b"#COURSE:T;\n#SONG:Pack/Alpha:Hard:;\n"
                    b"#GAINSECONDS:" + spelling + b";\n"
                    b"#SONG:Pack/Beta:Medium:;\n")
            _doc, rows2 = _open(raw2)
            self.assertEqual(rows2[1]["_entry_settings"].gain, 0.0)
        # Insertion after a comment directly above the song.
        raw = (b"#COURSE:T;\n#SONG:Pack/Alpha:Hard:;\n"
               b"// about Beta\n#SONG:Pack/Beta:Medium:;\n")
        out = self._serialize_with(
            raw, 1, data.EntrySettings(gain=30.0))
        self.assertIn(
            b"// about Beta\n#GAINSECONDS:30;\n"
            b"#SONG:Pack/Beta:Medium:;", out)
        # Clear ranges: shared line keeps the rest; CRLF/CR alone.
        raw = (b"#COURSE:T;\n#SONG:Pack/Alpha:Hard:;\n"
               b"#GAINSECONDS:30; #SONG:Pack/Beta:Medium:;\n")
        out = self._serialize_with(raw, 1, data.EntrySettings())
        self.assertIn(b" #SONG:Pack/Beta:Medium:;", out)
        self.assertNotIn(b"GAINSECONDS", out)
        for newline in (b"\r\n", b"\r", b"\n"):
            raw = newline.join([
                b"#COURSE:T;", b"#SONG:Pack/Alpha:Hard:;",
                b"#GAINSECONDS:30;", b"#SONG:Pack/Beta:Medium:;",
                b""])
            out = self._serialize_with(
                raw, 1, data.EntrySettings())
            self.assertNotIn(b"GAINSECONDS", out)
            self.assertNotIn(newline + newline, out)

    def test_duplicate_clear_and_cross_mechanism_union(self):
        raw = (b"#COURSE:T;\n#SONG:Pack/Alpha:Hard:;\n"
               b"#GAINSECONDS:30;\n#SONG:Pack/Beta:Medium:;\n")
        document, rows = _open(raw)
        import dataclasses
        copy = dict(rows[1])
        node = copy["_course_entry"]
        copy["_course_entry"] = dataclasses.replace(
            node, entry_id=99, following_hash=None, generated=True)
        copy["_entry_settings"] = data.EntrySettings()
        out = data.serialize_course_document(
            document, rows + [copy], document.title)
        self.assertEqual(out.count(b"#GAINSECONDS:30;"), 1)
        # Gain clear overlapping meter clear through a comment
        # crossing a line break serializes and snapshots.
        raw = (b"#COURSE:T;\n#SONG:Pack/Alpha:Hard:;\n"
               b"#METER:Regular:7 // c\n;\n"
               b"#GAINSECONDS:30;\n#SONG:Pack/Beta:Medium:;\n")
        document, rows = _open(raw)
        rows[1]["_entry_settings"] = data.EntrySettings()
        out = data.serialize_course_document(
            document, rows, document.title,
            data.CourseDetails(meter=None))
        self.assertNotIn(b"#METER", out)
        self.assertNotIn(b"GAINSECONDS", out)
        data.effect_snapshot(
            document, rows, data.CourseDetails(meter=None))

    def test_criteria_summary_and_no_rewrites(self):
        raw = (b"#COURSE:T;\n#SONG:Pack/Alpha:Hard:;\n"
               b"#GAINSECONDS:30;\n"
               b"#MODS:TIME=10:LEN=5:MODS=wave;\n"
               b"#SONGSELECT:METER=10;\n"
               b"#SONG:Pack/Beta:Medium:;\n")
        document, rows = _open(raw)
        self.assertEqual(
            data.entry_settings_summary(rows[1]),
            "gain 30s for later songs · 1 timed attack · "
            "preserved")
        self.assertNotIn("_entry_settings", rows[1])
        # Even a stray settings value derives no rewrites.
        rows[1]["_entry_settings"] = data.EntrySettings()
        self.assertEqual(
            data.serialize_course_document(
                document, rows, document.title), raw)
        raw = (b"#COURSE:T;\n#MODS:reverse;\n"
               b"#SONGSELECT:METER=10;\n")
        _doc, rows = _open(raw)
        self.assertEqual(
            data.entry_settings_summary(rows[0]),
            "preserved #MODS · preserved")
        raw = b"#COURSE:T;\n#SONGSELECT:METER=10;\n"
        _doc, rows = _open(raw)
        self.assertEqual(data.entry_settings_summary(rows[0]), "")

    def test_pack_foo_star_classification_and_bound(self):
        for path, classification in [
                ("Pack/foo*", "random-pick"),
                ("Pack/*", "random-pick"),
                ("foo*", "unresolved"), ("/foo*", "unresolved"),
                ("/*", "unresolved"), ("**", "unresolved"),
                # Two or more non-empty pieces load in the
                # game, group limit or not (#408).
                ("a/b/c*", "random-pick"),
                ("Pack/foo/*", "random-pick"),
                ("/Pack/foo*", "random-pick"),
                ("Pack\\/\\/foo*", "random-pick"),
                # Exact-case BEST kin: prefix only, any suffix
                # or none, as the game compares it (#397).
                ("BEST", "random-pick"),
                ("BESTfoo", "random-pick"),
                ("WORST", "random-pick"),
                ("GRADEBESTfoo", "random-pick"),
                ("GRADEWORST", "random-pick"),
                ("best", "unresolved"),
                ("bestfoo", "unresolved"),
                # Written Pack\/foo* normalizes to Pack//foo*,
                # whose empty middle component the game's
                # group-random branch still loads; written
                # Pack//foo* is a comment in both readers, so
                # its selector is just Pack (#397).
                ("Pack\\/foo*", "random-pick"),
                ("Pack//foo*", "unresolved"),
                ("Pack/foo/bar*", "random-pick")]:
            with self.subTest(path=path):
                _doc, rows = _open(
                    f"#COURSE:T;\n#SONG:{path}:Hard:;\n".encode())
                self.assertEqual(
                    rows[0]["_course_entry"].classification,
                    classification)

    def test_unchanged_and_edited_back_byte_identical(self):
        raw = (b"#COURSE:T;\n#SONG:Pack/Alpha:Hard:"
               b"showcourse, award2, reverse;\n"
               b"#GAINSECONDS:30;\n#SONG:Pack/Beta:Medium:;\n")
        document, rows = _open(raw)
        self.assertEqual(
            data.serialize_course_document(
                document, rows, document.title), raw)
        rows[1]["_entry_settings"] = data.EntrySettings(gain=45.0)
        self.assertNotEqual(
            data.serialize_course_document(
                document, rows, document.title), raw)
        rows[1]["_entry_settings"] = data.EntrySettings(gain=30.0)
        self.assertEqual(
            data.serialize_course_document(
                document, rows, document.title), raw)

    def test_position_zero_gain_ownership_and_inherited(self):
        # First file entry unresolved: anchored gain is details'.
        raw = (b"#COURSE:T;\n#GAINSECONDS:30;\n"
               b"#SONG:Pack/Missing:Hard:;\n"
               b"#SONG:Pack/Alpha:Hard:;\n")
        document, rows = _open(raw)
        self.assertEqual(document.details.gain, 30.0)
        self.assertIsNone(rows[0]["_entry_settings"].gain)
        self.assertEqual(
            data.entry_gain_inherited(
                document, rows, document.details, 1), 30.0)
        self.assertIsNone(data.first_entry_gain_shadow(rows))
        rows[0]["_entry_settings"] = data.EntrySettings(gain=0.0)
        self.assertIn(
            "first entry", data.first_entry_gain_shadow(rows))
        # Later unresolved entry's prefix gain is its own.
        raw = (b"#COURSE:T;\n#SONG:Pack/Alpha:Hard:;\n"
               b"#GAINSECONDS:30;\n#SONG:Pack/Missing:Hard:;\n"
               b"#SONG:Pack/Beta:Medium:;\n")
        document, rows = _open(raw)
        self.assertEqual(rows[1]["_entry_settings"].gain, 30.0)
        self.assertEqual(
            data.entry_gain_inherited(
                document, rows, document.details, 2), 30.0)
        # Criteria prefix sticky; own GAINSECONDS= is not.
        raw = (b"#COURSE:T;\n#SONG:Pack/Alpha:Hard:;\n"
               b"#GAINSECONDS:30;\n"
               b"#SONGSELECT:GAINSECONDS=99;\n"
               b"#SONG:Pack/Beta:Medium:;\n")
        document, rows = _open(raw)
        self.assertEqual(
            data.entry_gain_inherited(
                document, rows, document.details, 2), 30.0)
        # Pack/foo* counts as loaded in the snapshot.
        raw = (b"#COURSE:T;\n#GAINSECONDS:30;\n"
               b"#SONG:Pack/foo*:Hard:;\n")
        document, rows = _open(raw)
        _snapshot, course_type = data.effect_snapshot(
            document, rows)
        self.assertEqual(course_type, "Survival")

    def test_replace_rule_rebaseline(self):
        # Restore-original, different value, coincidental equality.
        baseline = ({1: (30.0, ()), 2: (30.0, ()), 3: (30.0, ())},
                    "Survival")
        old = ({1: (30.0, ()), 2: (30.0, ()), 3: (30.0, ())},
               "Survival")
        new = ({1: (30.0, ()), 2: (30.0, ()), 3: (0.0, ())},
               "Survival")
        adjusted = data.adjust_entry_effect_baseline(
            baseline, old, new)
        self.assertEqual(adjusted[0][1][0], 30.0)
        self.assertEqual(adjusted[0][2][0], 30.0)
        self.assertEqual(adjusted[0][3][0], 0.0)
        # Pre-existing warning survives: baseline != old.
        baseline = ({1: (30.0, ())}, "Survival")
        old = ({1: (0.0, ())}, "Nonstop")
        new = ({1: (60.0, ())}, "Survival")
        adjusted = data.adjust_entry_effect_baseline(
            baseline, old, new)
        self.assertEqual(adjusted[0][1][0], 30.0)
        # Course-type arm: moves only when it changed and the
        # baseline equalled the old type.
        adjusted = data.adjust_entry_effect_baseline(
            ({}, "Nonstop"), ({}, "Nonstop"), ({}, "Survival"))
        self.assertEqual(adjusted[1], "Survival")
        adjusted = data.adjust_entry_effect_baseline(
            ({}, "Oni"), ({}, "Nonstop"), ({}, "Survival"))
        self.assertEqual(adjusted[1], "Oni")
        # Downstream inheritor genuinely changed: re-baselines.
        baseline = ({1: (30.0, ()), 2: (30.0, ())}, "Survival")
        old = ({1: (30.0, ()), 2: (30.0, ())}, "Survival")
        new = ({1: (45.0, ()), 2: (45.0, ())}, "Survival")
        adjusted = data.adjust_entry_effect_baseline(
            baseline, old, new)
        self.assertEqual(adjusted[0][2][0], 45.0)

    def test_attacks_parsed_counted_preserved(self):
        raw = (b"#COURSE:T;\n#SONG:Pack/Alpha:Hard:;\n"
               b"#MODS:TIME=10:LEN=5:MODS=wave:"
               b"TIME=20:LEN=3:MODS=reverse;\n"
               b"#SONG:Pack/Beta:Medium:;\n")
        _doc, rows = _open(raw)
        self.assertEqual(len(rows[1]["_entry_settings"].attacks), 2)
        self.assertIn(
            "2 timed attacks", data.entry_settings_summary(rows[1]))
        # Colon-form: zero attacks, preserved note, not editable
        # settings, and serialization keeps it byte-identical.
        raw = (b"#COURSE:T;\n#SONG:Pack/Alpha:Hard:;\n"
               b"#MODS:reverse;\n#SONG:Pack/Beta:Medium:;\n")
        document, rows = _open(raw)
        node = rows[1]["_course_entry"]
        self.assertEqual(rows[1]["_entry_settings"].attacks, ())
        self.assertEqual(node.preserved_notes, ("#MODS:reverse;",))
        self.assertEqual(
            data.serialize_course_document(
                document, rows, document.title), raw)
        # END without TIME keeps the 10010-scale length.
        raw = (b"#COURSE:T;\n#SONG:Pack/Alpha:Hard:;\n"
               b"#MODS:END=10:MODS=wave;\n"
               b"#SONG:Pack/Beta:Medium:;\n")
        _doc, rows = _open(raw)
        attack = rows[1]["_entry_settings"].attacks[0]
        self.assertEqual(attack.start, 0.0)
        self.assertEqual(attack.length, 10010.0)
        # END converts into the persistent length; a later
        # group with no LEN/END inherits it (PR #398 panel).
        raw = (b"#COURSE:T;\n#SONG:Pack/Alpha:Hard:;\n"
               b"#MODS:TIME=10:END=15:MODS=a:"
               b"TIME=20:MODS=b;\n"
               b"#SONG:Pack/Beta:Medium:;\n")
        _doc, rows = _open(raw)
        self.assertEqual(
            [(a.start, a.length)
             for a in rows[1]["_entry_settings"].attacks],
            [(10.0, 5.0), (20.0, 5.0)])
        # END=-9999 is the unset sentinel: LEN stands.
        raw = (b"#COURSE:T;\n#SONG:Pack/Alpha:Hard:;\n"
               b"#MODS:TIME=5:LEN=7:END=-9999:MODS=a;\n"
               b"#SONG:Pack/Beta:Medium:;\n")
        _doc, rows = _open(raw)
        attack = rows[1]["_entry_settings"].attacks[0]
        self.assertEqual((attack.start, attack.length), (5.0, 7.0))
        # Stage 2 generates the canonical #MODS line for a
        # generated row carrying attacks.
        row = {"Course path": "Pack/Alpha", "Difficulty": "Hard",
               "_entry_settings": data.EntrySettings(
                   attacks=(data.TimedAttack(10.0, 5.0, "wave"),))}
        self.assertEqual(
            data.course_song_lines([row]),
            ["#MODS:TIME=10:LEN=5:MODS=wave;",
             "#SONG:Pack/Alpha:Hard:;"])
        document, rows = _open(
            b"#COURSE:T;\n#SONG:Pack/Alpha:Hard:;\n")
        fresh = {"Pack": "Pack", "Title": "Beta",
                 "Course path": "Pack/Beta",
                 "Difficulty": "Medium", "_queue_id": 98,
                 "_entry_settings": data.EntrySettings(
                     attacks=(data.TimedAttack(
                         10.0, 5.0, "wave"),))}
        out = data.serialize_course_document(
            document, rows + [fresh], document.title)
        self.assertIn(
            b"#MODS:TIME=10:LEN=5:MODS=wave;\n"
            b"#SONG:Pack/Beta:Medium:;", out)

    def test_timed_attack_editor_serialization(self):
        # Clean multi-directive prefix: unchanged byte-identical;
        # edited attacks regenerate one canonical directive in
        # order; clearing deletes whole lines.
        raw = (b"#COURSE:T;\n#SONG:Pack/Alpha:Hard:;\n"
               b"#MODS:TIME=10:LEN=5:MODS=reverse, 2x;\n"
               b"#MODS:TIME=20:MODS=wave;\n"
               b"#SONG:Pack/Beta:Medium:;\n")
        document, rows = _open(raw)
        self.assertEqual(
            data.serialize_course_document(
                document, rows, document.title), raw)
        settings = rows[1]["_entry_settings"]
        rows[1]["_entry_settings"] = data.EntrySettings(
            attacks=settings.attacks + (
                data.TimedAttack(30.0, 2.0, "dizzy"),))
        out = data.serialize_course_document(
            document, rows, document.title)
        self.assertIn(
            b"#MODS:TIME=10:LEN=5:MODS=reverse, 2x"
            b":TIME=20:LEN=0:MODS=wave"
            b":TIME=30:LEN=2:MODS=dizzy;\n"
            b"#SONG:Pack/Beta:Medium:;", out)
        self.assertEqual(out.count(b"#MODS"), 1)
        rows[1]["_entry_settings"] = data.EntrySettings()
        out = data.serialize_course_document(
            document, rows, document.title)
        self.assertNotIn(b"#MODS", out)
        self.assertNotIn(b"\n\n", out)
        # Duplicate copy cleared: twin keeps its attacks
        # (per-position deletion union).
        document, rows = _open(raw)
        twin = dict(rows[1])
        twin["_entry_settings"] = data.EntrySettings()
        out = data.serialize_course_document(
            document, rows + [twin], document.title)
        self.assertEqual(out.count(b"#MODS:TIME=10"), 1)
        # Preserved attacks are never regenerated; a
        # zero-attack preserved directive does not block
        # editing clean ones and stands.
        raw = (b"#COURSE:T;\n#SONG:Pack/Alpha:Hard:;\n"
               b"#MODS:reverse;\n"
               b"#MODS:TIME=5:LEN=3:MODS=wave;\n"
               b"#SONG:Pack/Beta:Medium:;\n")
        document, rows = _open(raw)
        rows[1]["_entry_settings"] = data.EntrySettings(
            attacks=(data.TimedAttack(5.0, 3.0, "dizzy"),))
        out = data.serialize_course_document(
            document, rows, document.title)
        self.assertIn(b"#MODS:reverse;\n", out)
        self.assertIn(b"#MODS:TIME=5:LEN=3:MODS=dizzy;", out)
        # Unclean with attacks: preserved, counted.
        raw = (b"#COURSE:T;\n#SONG:Pack/Alpha:Hard:;\n"
               b"#MODS:TIME=5:LEN=3:MODS=wave=foo;\n"
               b"#SONG:Pack/Beta:Medium:;\n")
        _doc, rows = _open(raw)
        node = rows[1]["_course_entry"]
        self.assertEqual(len(node.preserved_attacks), 1)
        self.assertEqual(rows[1]["_entry_settings"].attacks, ())
        # Same-line preserved sibling stands when the clean
        # directive beside it is replaced (PR #399 panel):
        # only clean directives are deletion siblings.
        raw = (b"#COURSE:T;\n#SONG:Pack/Alpha:Hard:;\n"
               b"#MODS:TIME=30:LEN=0:MODS=mirror"
               b":TIME=0:LEN=3:MODS=2x; #MODS:TIME=5;\n"
               b"#SONG:Pack/Beta:Medium:;\n")
        document, rows = _open(raw)
        rows[1]["_entry_settings"] = data.EntrySettings(
            attacks=(data.TimedAttack(1.0, 1.0, "wave"),))
        out = data.serialize_course_document(
            document, rows, document.title)
        self.assertIn(b"#MODS:TIME=5;\n", out)
        self.assertIn(b"#MODS:TIME=1:LEN=1:MODS=wave;\n", out)
        self.assertNotIn(b"mirror", out)
        # Meter clear sharing a line with a replaced #MODS
        # leaves no stray space (PR #399 panel).
        raw = (b"#COURSE:T;\n"
               b"#METER:Regular:10; "
               b"#MODS:TIME=5:LEN=3:MODS=wave;\n"
               b"#SONG:Pack/Alpha:Hard:;\n")
        document, rows = _open(raw)
        rows[0]["_entry_settings"] = data.EntrySettings(
            attacks=(data.TimedAttack(5.0, 3.0, "dizzy"),))
        out = data.serialize_course_document(
            document, rows, document.title,
            dataclasses.replace(document.details, meter=None))
        self.assertNotIn(b"#METER", out)
        self.assertNotIn(b" \n", out)
        self.assertIn(b"#MODS:TIME=5:LEN=3:MODS=dizzy;", out)
        # Whitespace nits (PR #399 panel, Revision 1
        # re-review): indentation after a wholly deleted line
        # is the next line's and stays, in one piece and
        # across the anchored/chunk boundary alike.
        for raw, clear in [
                (b"#COURSE:T;\n#METER:Regular:7;\n"
                 b"  #METER:Regular:7; #DESCRIPTION:d;\n"
                 b"#SONG:Pack/Alpha:Hard:;\n", False),
                (b"#COURSE:T;\n#METER:Regular:7;\n"
                 b"  #MODS:TIME=5:LEN=3:MODS=wave;"
                 b" #DESCRIPTION:d;\n"
                 b"#SONG:Pack/Alpha:Hard:;\n", True)]:
            document, rows = _open(raw)
            if clear:
                rows[0]["_entry_settings"] = data.EntrySettings()
            out = data.serialize_course_document(
                document, rows, document.title,
                dataclasses.replace(
                    document.details, meter=None))
            self.assertEqual(
                out,
                b"#COURSE:T;\n   #DESCRIPTION:d;\n"
                b"#SONG:Pack/Alpha:Hard:;\n")
        # A shared line whose directives are all deleted goes
        # whole, indentation and break included, instead of
        # leaving an empty line: header, indented CRLF, after
        # an entry, and gain beside attacks mid-course.
        for raw, index, meter in [
                (b"#COURSE:T;\n#METER:Regular:7;"
                 b" #MODS:TIME=5:LEN=3:MODS=wave;\n"
                 b"#SONG:Pack/Alpha:Hard:;\n", 0, True),
                (b"#COURSE:T;\n  #METER:Regular:7;"
                 b"  #MODS:TIME=5:LEN=3:MODS=wave;  \r\n"
                 b"#SONG:Pack/Alpha:Hard:;\n", 0, True),
                (b"#COURSE:T;\n#SONG:Pack/Alpha:Hard:;\n"
                 b"#METER:Regular:7;"
                 b" #MODS:TIME=5:LEN=3:MODS=wave;\n"
                 b"#SONG:Pack/Beta:Medium:;\n", 1, True),
                (b"#COURSE:T;\n#SONG:Pack/Alpha:Hard:;\n"
                 b"#GAINSECONDS:30;"
                 b" #MODS:TIME=5:LEN=3:MODS=wave;\n"
                 b"#SONG:Pack/Beta:Medium:;\n", 1, False)]:
            document, rows = _open(raw)
            rows[index]["_entry_settings"] = data.EntrySettings()
            details = dataclasses.replace(
                document.details, meter=None) if meter else None
            out = data.serialize_course_document(
                document, rows, document.title, details)
            self.assertNotIn(b"\n\n", out)
            self.assertNotIn(b"\r", out)
            self.assertNotIn(b"  #SONG", out)
        # A meter sharing an entry's line is not a whole line:
        # its break stays, so the next directive keeps its
        # line. A shared trailer line at EOF goes whole.
        document, rows = _open(
            b"#COURSE:T;\n#SONG:Pack/Alpha:Hard:;"
            b" #METER:Regular:7;\n#DESCRIPTION:d;\n")
        out = data.serialize_course_document(
            document, rows, document.title,
            dataclasses.replace(document.details, meter=None))
        self.assertEqual(
            out,
            b"#COURSE:T;\n#SONG:Pack/Alpha:Hard:; \n"
            b"#DESCRIPTION:d;\n")
        document, rows = _open(
            b"#COURSE:T;\n#SONG:Pack/Alpha:Hard:;\n"
            b"  #METER:Regular:7; #METER:Regular:8;")
        out = data.serialize_course_document(
            document, rows, document.title,
            dataclasses.replace(document.details, meter=None))
        self.assertEqual(
            out, b"#COURSE:T;\n#SONG:Pack/Alpha:Hard:;\n")
        # Validation: grammar, float32 cap, length, mods.
        attack, error = data.timed_attack_from_input(
            "10", "5", "reverse, 2x")
        self.assertIsNone(error)
        self.assertEqual(
            attack, data.TimedAttack(10.0, 5.0, "reverse, 2x"))
        for args, needle in [
                (("-1", "5", "wave"), "start"),
                (("1e999", "5", "wave"), "larger"),
                (("nan", "5", "wave"), "start"),
                (("0x10", "5", "wave"), "start"),
                (("10", "0", "wave"), "greater than zero"),
                (("10", "5", ""), "empty"),
                (("10", "5", "wave=foo"), "'='")]:
            with self.subTest(args=args):
                _attack, error = data.timed_attack_from_input(*args)
                self.assertIn(needle, error)
        # Canonical example shape.
        self.assertEqual(
            data.canonical_mods_line((
                data.TimedAttack(10.0, 5.0, "reverse, 2x"),
                data.TimedAttack(20.0, 3.0, "wave"))),
            "#MODS:TIME=10:LEN=5:MODS=reverse, 2x"
            ":TIME=20:LEN=3:MODS=wave;")

    def test_validate_backstop_concrete_only(self):
        row = {"Course path": "Pack/Alpha", "Difficulty": "Hard",
               "_entry_settings": data.EntrySettings(mods="a;b")}
        self.assertIn("semicolons", data.validate_course_fields([row]))
        _doc, rows = _open(
            b"#COURSE:T;\n#SONG:Pack/Alpha:Hard:;\n")
        opened = dict(rows[0])
        opened["_entry_settings"] = data.EntrySettings(mods="a;b")
        self.assertIsNone(data.validate_course_fields([opened]))


class EntrySettingsPinTests(unittest.TestCase):
    """Proposal 0038 pins: shadow, validate, award shadow."""

    def test_criteria_at_position_zero_shadows_details(self):
        raw = (b"#COURSE:T;\n#SONG:Pack/Alpha:Hard:;\n"
               b"#GAINSECONDS:30;\n#SONGSELECT:METER=10;\n")
        _doc, rows = _open(raw)
        self.assertIsNone(data.first_entry_gain_shadow(rows))
        moved = [rows[1], rows[0]]
        self.assertIn(
            "criteria", data.first_entry_gain_shadow(moved))
        self.assertEqual(
            data.entry_settings_summary(rows[1]),
            "gain 30s for later songs · preserved")

    def test_negative_award_shadow_removed_on_edit(self):
        raw = (b"#COURSE:T;\n#SONG:Pack/Alpha:Hard:"
               b"award-5, award2;\n")
        document, rows = _open(raw)
        self.assertIsNone(rows[0]["_entry_settings"].award)
        rows[0]["_entry_settings"] = data.EntrySettings(award=3)
        out = data.serialize_course_document(
            document, rows, document.title)
        self.assertIn(b"#SONG:Pack/Alpha:Hard:award3;", out)

    def test_validate_queue_settings_backstop(self):
        row = {"Pack": "Pack", "Title": "Alpha",
               "Type": "dance-single", "Difficulty": "Hard",
               "Meter": "9", "Time": 100,
               "Course path": "Pack/Alpha", "Chart": "",
               "_entry_settings": data.EntrySettings(mods="a;b")}
        issues = data.validate_queue([row], _library())
        self.assertTrue(any(
            issue.severity == "blocking" for issue in issues))

class EntryDeletionUnionTests(unittest.TestCase):
    def test_piece_text_unknown_line_start_not_whole(self):
        # With no line break in the known neighbours, a
        # deleted directive's line may extend past them, so
        # it is not treated as a whole line (PR #399 panel).
        out = data._piece_text(
            "#METER:Regular:7;\n#DESCRIPTION:d;\n", 50, None,
            {}, [(50, 67)], before=(("  ", None),))
        self.assertEqual(out, "\n#DESCRIPTION:d;\n")

    def test_piece_text_unions_overlapping_deletions(self):
        # Cross-mechanism ranges overlapping in one piece delete
        # once instead of asserting (Proposal 0038).
        text = "0123456789"
        out = data._piece_text(
            text, 100, None, {}, [(102, 107), (105, 109)])
        self.assertEqual(out, "019")


class SelectorMisreadTests(unittest.TestCase):
    """Issue #424: selectors the game reads as something else."""

    def test_writer_refuses_misread_concrete_paths(self):
        cases = [
            ("#Pack/Song", "starts with '#'"),
            (" #Pack/Song", "starts with '#'"),
            ("\t#Pack/Song", "starts with '#'"),
            ("BEST of 2020/Song", "ranked-pick word"),
            ("WORST/Song", "ranked-pick word"),
            ("GRADEBEST/Song", "ranked-pick word"),
            ("GRADEWORST/Song", "ranked-pick word"),
            ("Pack/Song*", "ends with '*'"),
            ("Pack/*", "ends with '*'"),
            ("*", "ends with '*'"),
        ]
        for path, needle in cases:
            with self.subTest(path=path):
                row = {"Course path": path, "Difficulty": "Medium"}
                error = data.validate_course_fields([row])
                self.assertIsNotNone(error)
                self.assertIn(needle, error)
                self.assertIn(path, error)
                # Renaming alone does not unblock a queued
                # row; the message must say remove/re-add.
                self.assertIn(
                    "remove this entry and add the chart "
                    "again", error)
                issues = data.validate_queue([row], [])
                self.assertEqual(
                    [(i.kind, i.severity) for i in issues
                     if i.severity == "blocking"],
                    [("unsafe", "blocking")])

    def test_writer_near_misses_and_exemptions_pass(self):
        for path in ("best of 2020/Song", "Pack/#Song",
                     "Pack/BEST Song", "Pack/Song * Mix",
                     "Worst/Song", "\u00a0#Pack/Song"):
            with self.subTest(path=path):
                self.assertIsNone(data.validate_course_fields(
                    [{"Course path": path,
                      "Difficulty": "Medium"}]))
        # A created ranked or random special carries one of
        # these shapes on purpose; its marker exempts it.
        for special, difficulty in (
                (data.SpecialEntry("most-played", rank=1),
                 "Medium"),
                (data.SpecialEntry("random"), "9"),
                (data.SpecialEntry("pack-random", pack="Pack"),
                 "Medium")):
            row = data.special_entry_row(special, difficulty)
            self.assertIsNone(
                data.validate_course_fields([row]))
        # An opened row keeps its raw text untouched. Since
        # Proposal 0043 stage 1 the opened #SONG:#Pack/Song
        # row is an exact-empty selector (invalid-entry), so
        # it carries no path/difficulty for
        # validate_course_fields to judge; the builder's
        # validate skips opened rows and passes only the
        # concrete ones, of which there are none here.
        _doc, rows = _open(
            b"#COURSE:T;\n#SONG:#Pack/Song:Medium:;\n")
        self.assertEqual(
            rows[0]["_course_entry"].classification,
            "invalid-entry")
        concrete = [row for row in rows
                    if row.get("_course_entry") is None]
        self.assertEqual(concrete, [])
        self.assertFalse(any(
            issue.severity == "blocking"
            for issue in data.validate_queue(rows, [])))
        # A failed marker is still blocked by the backstop,
        # not waved through by the exemption.
        row = data.special_entry_row(
            data.SpecialEntry("most-played", rank=1), "Medium")
        row["Course path"] = "BEST2"
        self.assertIsNotNone(data.validate_course_fields([row]))

    def test_hash_selector_classifies_invalid_entry(self):
        library = _library() + [{
            "Pack": "#Pack", "Title": "Song",
            "Type": "dance-single", "Difficulty": "Medium",
            "Meter": "9", "Time": 100,
            "Course path": "#Pack/Song", "Chart": ""}]
        for selector in (b"#Pack/Song", b" #Pack/Song",
                         b"\t#Pack/Song"):
            with self.subTest(selector=selector):
                raw = (b"#COURSE:T;\n#SONG:" + selector
                       + b":Medium:;\n")
                document, rows = _open(raw, library)
                self.assertEqual(
                    rows[0]["_course_entry"].classification,
                    "invalid-entry")
                # Raw text is preserved verbatim on save.
                self.assertEqual(
                    data.serialize_course_document(
                        document, rows, document.title),
                    raw)
                issues = data.validate_queue(rows, library)
                kinds = [issue.kind for issue in issues]
                self.assertIn("malformed-entries", kinds)
                self.assertNotIn("unresolved", kinds)
                message = next(
                    issue.message for issue in issues
                    if issue.kind == "malformed-entries")
                self.assertEqual(
                    message,
                    "1 entry is a malformed entry "
                    "the game drops.")

    def test_unicode_space_before_hash_is_not_invalid(self):
        # Only space/tab before # makes the game drop the
        # entry; a no-break space is part of the pack name
        # there, so the reader must not label it malformed
        # even though its field reader strips the space.
        raw = "#COURSE:T;\n#SONG:\u00a0#Pack/Song:Medium:;\n"
        _doc, rows = _open(raw.encode(), _library())
        self.assertNotEqual(
            rows[0]["_course_entry"].classification,
            "invalid-entry")

    def test_invalid_entry_effect_passes_through(self):
        # Like invalid-criteria: not effect-bearing, so the
        # sticky gain and pending mods reach the next song
        # and the row is absent from per_entry.
        raw = (b"#COURSE:T;\n#GAINSECONDS:30;\n"
               b"#MODS:TIME=10:LEN=5:MODS=reverse;\n"
               b"#SONG:#Pack/Song:Medium:;\n"
               b"#SONG:Pack/Alpha:Hard:;\n")
        document, rows = _open(raw)
        snapshot, course_type = data.effect_snapshot(
            document, rows)
        self.assertEqual(course_type, "Survival")
        self.assertNotIn(("entry", 0), snapshot)
        self.assertNotEqual(snapshot[("entry", 1)][1], ())

    def test_malformed_kinds_combine_and_pack_vanished_second(self):
        # Both malformed kinds share one preview note, so
        # pack-vanished stays second (Proposal 0041) instead
        # of falling behind "and N more issues".
        raw = (b"#COURSE:T;\n#SONG:#Pack/Song:Medium:;\n"
               b"#SONGSELECT:GROUP=,;\n"
               b"#SONG:Pack/Alpha:Hard:;\n")
        _document, rows = _open(raw)
        created = data.special_entry_row(
            data.SpecialEntry("pack-random", pack="Gone"),
            "Medium")
        issues = data.validate_queue(
            rows + [created], _library())
        kinds = [issue.kind for issue in issues]
        self.assertEqual(
            kinds[:2], ["malformed-entries", "pack-vanished"])
        self.assertEqual(
            issues[0].message,
            "2 entries are malformed entries the game "
            "drops (1 #SONG, 1 #SONGSELECT).")
        # The #SONG-only plural wording is pinned too.
        raw = (b"#COURSE:T;\n#SONG:#Pack/Song:Medium:;\n"
               b"#SONG:#Pack/Other:Hard:;\n")
        _document, rows = _open(raw)
        issues = data.validate_queue(rows, _library())
        message = next(
            issue.message for issue in issues
            if issue.kind == "malformed-entries")
        self.assertEqual(
            message,
            "2 entries are malformed entries "
            "the game drops.")


class SpecialEntryTests(unittest.TestCase):
    """Proposal 0041: created random and ranked picks."""

    def row(self, kind, difficulty="Medium", **fields):
        return data.special_entry_row(
            data.SpecialEntry(kind, **fields), difficulty)

    def kinds(self, entries, library=()):
        return [(issue.kind, issue.severity)
                for issue in data.validate_queue(entries, library)]

    def test_new_public_names_in_all(self):
        # Proposal 0041 section 6: the new public names are in
        # __all__ (the import-surface pin in
        # test_import_surface.py covers that they resolve).
        for name in (
                "SPECIAL_ENTRY_KINDS", "SpecialEntry",
                "parse_special_rank", "row_special_entry",
                "special_entry_error", "special_entry_report",
                "special_entry_row", "special_entry_selector",
                "special_meter_text", "special_pack_error",
                "special_pack_names", "special_rank_hint"):
            with self.subTest(name=name):
                self.assertIn(name, data.__all__)

    def test_selector_label_and_row_fields_for_all_kinds(self):
        cases = [
            (data.SpecialEntry("random"), "9", "*"),
            (data.SpecialEntry("pack-random", pack="Pack"),
             "Edit", "Pack/*"),
            (data.SpecialEntry("most-played", rank=1),
             "Medium", "BEST1"),
            (data.SpecialEntry("least-played", rank=501),
             "Easy", "WORST501"),
            (data.SpecialEntry("best-grades", rank=2),
             "Hard", "GRADEBEST2"),
            (data.SpecialEntry("worst-grades", rank=3),
             "Challenge", "GRADEWORST3"),
        ]
        for special, difficulty, selector in cases:
            with self.subTest(selector=selector):
                self.assertEqual(
                    data.special_entry_selector(special), selector)
                row = data.special_entry_row(special, difficulty)
                self.assertEqual(row, {
                    "Pack": "", "Title": f"Random pick — {selector}",
                    "Type": "", "Difficulty": difficulty,
                    "Meter": "", "Time": "",
                    "Course path": selector,
                    "_special_entry": special})
                self.assertEqual(
                    data.course_song_lines([row]),
                    [f"#SONG:{selector}:{difficulty}:;"])

    def test_rank_bounds_and_input_parsing(self):
        for rank in (0, 502, True, 1.5, "1", None):
            with self.subTest(rank=rank):
                with self.assertRaises(ValueError):
                    self.row("most-played", rank=rank)
        for text in ("0", "502", "abc", "1.5", "", "-1",
                     "9" * 5000):
            with self.subTest(text=text):
                rank, error = data.parse_special_rank(text)
                self.assertIsNone(rank)
                self.assertIn("1 to 501", error)
        self.assertEqual(data.parse_special_rank(" 501 "), (501, None))
        # Zero-padding past Python's int digit limit is still
        # rank 1, not a ValueError in the change callback.
        self.assertEqual(
            data.parse_special_rank("0" * 5000 + "1"), (1, None))

    def test_pack_safety_refusals_and_lowercase_accepted(self):
        unsafe = [
            "", "   ", "#Pack", " #Pack", "\t#Pack",
            "BEST of 2020", "WORST", "GRADEBEST x", "GRADEWORST",
            "Pack;Name", "Pack:Name", "Pack//Name", "Pack\nName",
            "Pack\\", "Pack/Name", "Pack\\Name",
            # Leading whitespace is stripped by this builder's
            # field reader on reopening, Unicode spaces
            # included: "\u3000WORST/*" would reopen as the
            # ranked pick WORST/*.
            " BEST Mix", "\tPack", "\u3000WORST", "\u00a0X",
            "\u2003Pack",
        ]
        for pack in unsafe:
            with self.subTest(pack=pack):
                self.assertIsNotNone(data.special_pack_error(pack))
                with self.assertRaises(ValueError):
                    self.row("pack-random", pack=pack)
        self.assertIsNone(data.special_pack_error("best of 2020"))
        row = self.row("pack-random", pack="best of 2020")
        self.assertEqual(row["Course path"], "best of 2020/*")
        # The refusal names the builder, not the game: the game
        # does not trim the selector.
        error = data.special_pack_error(" BEST Mix")
        self.assertIn("this builder would lose", error)
        self.assertNotIn("game trims", error)
        # A trailing space or tab survives inside the selector,
        # before "/*", in both readers, so it is allowed.
        for pack in ("Pack ", "Pack\t", "Pack\u3000"):
            with self.subTest(pack=pack):
                self.assertIsNone(data.special_pack_error(pack))
                row = self.row("pack-random", pack=pack)
                self.assertEqual(row["Course path"], pack + "/*")

    def test_ranked_difficulty_restriction(self):
        for difficulty in ("Edit", "9", "3..6", "medium"):
            with self.subTest(difficulty=difficulty):
                with self.assertRaises(ValueError):
                    self.row("best-grades", difficulty, rank=1)
        for difficulty in ("Edit", "9", "3..6"):
            row = self.row("random", difficulty)
            self.assertEqual(row["Difficulty"], difficulty)

    def test_meter_text_and_reversed_range(self):
        self.assertEqual(data.special_meter_text("9", "9"), ("9", None))
        self.assertEqual(
            data.special_meter_text("0" * 5000 + "1", "9"),
            ("1..9", None))
        self.assertEqual(
            data.special_meter_text("3", "6"), ("3..6", None))
        for low, high in (("6", "3"), ("0", "9"), ("9", "100"),
                          ("x", "9"), ("9" * 5000, "9")):
            with self.subTest(low=low, high=high):
                text, error = data.special_meter_text(low, high)
                self.assertIsNone(text)
                self.assertIsNotNone(error)
        with self.assertRaises(ValueError):
            self.row("random", "6..3")

    def test_backstop_blocks_failed_markers(self):
        # Each hand-built row is a blocking unsafe issue in the
        # preview, and validate_course_fields (the save-time
        # seam) refuses it — not merely an exemption withheld.
        cases = []
        row = self.row("most-played", rank=1)
        row["Course path"] = "BEST2"
        cases.append(row)
        cases.append({
            "Pack": "", "Title": "x", "Type": "",
            "Difficulty": "Medium", "Meter": "", "Time": "",
            "Course path": "BEST of 2020/*",
            "_special_entry": data.SpecialEntry(
                "pack-random", pack="BEST of 2020")})
        cases.append({
            "Pack": "", "Title": "x", "Type": "",
            "Difficulty": "Medium", "Meter": "", "Time": "",
            "Course path": "#Pack/*",
            "_special_entry": data.SpecialEntry(
                "pack-random", pack="#Pack")})
        cases.append({
            "Pack": "", "Title": "x", "Type": "",
            "Difficulty": "Medium", "Meter": "", "Time": "",
            "Course path": "/*",
            "_special_entry": data.SpecialEntry(
                "pack-random", pack="")})
        row = self.row("most-played", rank=1)
        row["Difficulty"] = "9"
        cases.append(row)
        row = self.row("random", "9")
        row["Difficulty"] = "9" * 5000
        cases.append(row)
        for rank in (0, 502, True, 1.5):
            cases.append({
                "Pack": "", "Title": "x", "Type": "",
                "Difficulty": "Medium", "Meter": "", "Time": "",
                "Course path": f"BEST{rank}",
                "_special_entry": data.SpecialEntry(
                    "most-played", rank=rank)})
        cases.append({
            "Pack": "", "Title": "x", "Type": "",
            "Difficulty": "Medium", "Meter": "", "Time": "",
            "Course path": "*",
            "_special_entry": "random"})
        for row in cases:
            with self.subTest(row=row):
                self.assertIn(("unsafe", "blocking"),
                              self.kinds([row]))
                self.assertIsNotNone(
                    data.validate_course_fields([row]))

    def test_exempt_from_ambiguous_and_stale_counted_as_pick(self):
        library = _library() + [
            {**_library()[0], "Type": "dance-double"}]
        rows = [self.row("random"),
                self.row("pack-random", pack="Pack")]
        issues = data.validate_queue(rows, library)
        self.assertEqual(
            [(i.kind, i.severity) for i in issues],
            [("random-pick", "note")])
        self.assertIn("2 entries are random picks", issues[0].message)

    def test_pack_vanished_note_promotion_and_quiet_cases(self):
        created = self.row("pack-random", pack="Gone")
        stale = chart("Pack", "Missing")
        duplicate = self.row("random")
        issues = data.validate_queue(
            [created, stale, duplicate, dict(duplicate)],
            _library())
        kinds = [issue.kind for issue in issues]
        self.assertLess(kinds.index("pack-vanished"),
                        kinds.index("stale"))
        self.assertLess(kinds.index("pack-vanished"),
                        kinds.index("random-pick"))
        vanished = issues[kinds.index("pack-vanished")]
        self.assertIn("1 entry picks from a pack not in the library",
                      vanished.message)
        # Clears when the pack is present, quiet with no
        # library loaded, and quiet for an opened pack random.
        present = self.row("pack-random", pack="Pack")
        self.assertNotIn(
            "pack-vanished",
            [i.kind for i in data.validate_queue([present], _library())])
        self.assertNotIn(
            "pack-vanished",
            [i.kind for i in data.validate_queue([created], [])])
        _doc, opened = _open(
            b"#COURSE:T;\n#SONG:Gone/*:Medium:;\n")
        self.assertNotIn(
            "pack-vanished",
            [i.kind for i in data.validate_queue(opened, _library())])

    def test_duplicate_created_created_and_third_field(self):
        one = self.row("random")
        self.assertIn(("duplicates", "note"),
                      self.kinds([one, dict(one)]))
        shown = dict(one)
        shown["_entry_settings"] = data.EntrySettings(secret="show")
        self.assertNotIn(("duplicates", "note"),
                         self.kinds([one, shown]))

    def test_duplicate_created_opened_selector_meaning(self):
        created_one = self.row("most-played", rank=1)
        for selector in ("BEST", "BESTfoo", "BEST1foo", "BEST0",
                         "BEST9999999999"):
            with self.subTest(selector=selector):
                _doc, opened = _open(
                    f"#COURSE:T;\n#SONG:{selector}:Medium:;\n"
                    .encode())
                self.assertIn(
                    ("duplicates", "note"),
                    self.kinds([created_one, opened[0]]))
        # BEST2foo separates the numeric-prefix parse from a
        # whole-suffix rank-1 fallback: two separate queues,
        # since a count-only test in one queue passes either way.
        _doc, opened = _open(
            b"#COURSE:T;\n#SONG:BEST2foo:Medium:;\n")
        created_two = self.row("most-played", rank=2)
        self.assertIn(("duplicates", "note"),
                      self.kinds([created_two, opened[0]]))
        self.assertNotIn(("duplicates", "note"),
                         self.kinds([created_one, opened[0]]))
        _doc, opened = _open(
            b"#COURSE:T;\n#SONG:BEST502:Medium:;\n")
        created_max = self.row("most-played", rank=501)
        self.assertIn(("duplicates", "note"),
                      self.kinds([created_max, opened[0]]))
        # A zero-padded ranked selector keys by its rank
        # without hitting Python's int digit limit on open.
        _doc, opened = _open(
            ("#COURSE:T;\n#SONG:BEST" + "0" * 5000
             + "2:Medium:;\n").encode())
        self.assertIn(("duplicates", "note"),
                      self.kinds([created_two, opened[0]]))
        created_pack = self.row("pack-random", pack="Pack")
        for selector in ("Pack/foo*", "Pack\\foo*",
                         "/Pack/*", "/Pack/foo*",
                         "\\Pack\\*"):
            with self.subTest(selector=selector):
                _doc, opened = _open(
                    f"#COURSE:T;\n#SONG:{selector}:Medium:;\n"
                    .encode())
                self.assertIn(
                    ("duplicates", "note"),
                    self.kinds([created_pack, opened[0]]))
        _doc, opened = _open(
            b"#COURSE:T;\n#SONG:pack/*:Medium:;\n")
        self.assertNotIn(("duplicates", "note"),
                         self.kinds([created_pack, opened[0]]))

    def test_duplicate_difficulty_meaning(self):
        created = self.row("random", "9")
        for difficulty in ("9..9", "9..3"):
            with self.subTest(difficulty=difficulty):
                _doc, opened = _open(
                    f"#COURSE:T;\n#SONG:*:{difficulty}:;\n".encode())
                self.assertIn(("duplicates", "note"),
                              self.kinds([created, opened[0]]))
        created = self.row("random", "Medium")
        _doc, opened = _open(b"#COURSE:T;\n#SONG:*:medium:;\n")
        self.assertIn(("duplicates", "note"),
                      self.kinds([created, opened[0]]))

    def test_duplicate_preserved_attacks_in_file_order(self):
        raw = (b"#COURSE:T;\n"
               b"#MODS:TIME=1:LEN=1:MODS=1x=foo;\n"
               b"#MODS:TIME=2:LEN=1:MODS=2x;\n"
               b"#MODS:TIME=3:LEN=1:MODS=3x=foo;\n"
               b"#SONG:*:Medium:;\n")
        _doc, opened = _open(raw)
        node = opened[0]["_course_entry"]
        self.assertEqual(len(node.preserved_attacks), 2)
        plain = self.row("random")
        self.assertNotIn(("duplicates", "note"),
                         self.kinds([plain, opened[0]]))
        attacks = (
            data.TimedAttack(1.0, 1.0, "1x"),
            data.TimedAttack(2.0, 1.0, "2x"),
            data.TimedAttack(3.0, 1.0, "3x"))
        matching = dict(plain)
        matching["_entry_settings"] = data.EntrySettings(
            attacks=attacks)
        self.assertIn(("duplicates", "note"),
                      self.kinds([matching, opened[0]]))
        reordered = dict(plain)
        reordered["_entry_settings"] = data.EntrySettings(
            attacks=(attacks[1], attacks[0], attacks[2]))
        self.assertNotIn(("duplicates", "note"),
                         self.kinds([reordered, opened[0]]))

    def test_duplicate_keys_on_effective_inherited_gain(self):
        # Two * picks separated by a #GAINSECONDS entry play
        # under different bonuses although neither carries its
        # own override, so they are not duplicates.
        _doc, opened = _open(
            b"#COURSE:T;\n#SONG:*:Medium:;\n"
            b"#GAINSECONDS:30;\n#SONG:Pack/Alpha:Hard:;\n"
            b"#SONG:*:Medium:;\n")
        self.assertNotIn(("duplicates", "note"),
                         self.kinds(opened))
        # Both after the directive: same effective bonus.
        _doc, opened = _open(
            b"#COURSE:T;\n#GAINSECONDS:30;\n"
            b"#SONG:Pack/Alpha:Hard:;\n"
            b"#SONG:*:Medium:;\n#SONG:*:Medium:;\n")
        self.assertIn(("duplicates", "note"),
                      self.kinds(opened))
        # Zero-padded numbers elsewhere on the open path do
        # not hit the int digit limit either.
        self.assertEqual(
            data.engine_string_to_int("0" * 5000 + "7"), 7)
        _doc, opened = _open(
            ("#COURSE:T;\n#SONG:Pack/Alpha:"
             + "0" * 5000 + "9:;\n").encode())
        self.assertIn(
            opened[0]["_course_entry"].classification,
            ("resolved", "unresolved"))
        # An explicit 0 is not the unknown course bonus a
        # plain pick inherits.
        plain = self.row("random")
        zero = dict(plain)
        zero["_entry_settings"] = data.EntrySettings(gain=0.0)
        self.assertNotIn(("duplicates", "note"),
                         self.kinds([plain, zero]))

    def test_pack_names_first_seen_exact_case_blank_excluded(self):
        rows = [chart("Pack", "A"), chart("pack", "B"),
                chart("Pack", "C"), chart("", "D"),
                chart("Other", "E")]
        self.assertEqual(data.special_pack_names(rows),
                         ["Pack", "pack", "Other"])

    def test_rank_hint_distinct_songs_and_wording(self):
        library = [chart("P", "A", "Hard"), chart("P", "A", "Easy"),
                   chart("P", "B", "Hard")]
        # Two distinct songs: rank 2 quiet, rank 3 loads but
        # cannot resolve, rank 4 Most played is dropped at load.
        self.assertIsNone(data.special_rank_hint(
            data.SpecialEntry("most-played", rank=2), library))
        hint = data.special_rank_hint(
            data.SpecialEntry("most-played", rank=3), library)
        self.assertIn("loads but cannot resolve", hint)
        hint = data.special_rank_hint(
            data.SpecialEntry("most-played", rank=4), library)
        self.assertIn("leaves this pick out", hint)
        self.assertIn("course cache", hint)
        hint = data.special_rank_hint(
            data.SpecialEntry("best-grades", rank=4), library)
        self.assertIn("loads but cannot resolve", hint)
        self.assertIsNone(data.special_rank_hint(
            data.SpecialEntry("most-played", rank=2), []))

    def test_serialization_settings_and_reopen(self):
        row = self.row("random")
        row["_entry_settings"] = data.EntrySettings(
            secret="show", gain=30.0,
            attacks=(data.TimedAttack(5.0, 3.0, "wave"),))
        self.assertEqual(data.course_song_lines([row]), [
            "#GAINSECONDS:30;",
            "#MODS:TIME=5:LEN=3:MODS=wave;",
            "#SONG:*:Medium:showcourse;"])
        ranked = self.row("most-played", rank=1)
        ranked["_entry_settings"] = data.EntrySettings(secret="hide")
        self.assertEqual(data.course_song_lines([ranked]),
                         ["#SONG:BEST1:Medium:noshowcourse;"])
        # Every kind saves and reopens as the same pick.
        for kind, fields in [
                ("random", {}),
                ("pack-random", {"pack": "Pack"}),
                ("most-played", {"rank": 1}),
                ("least-played", {"rank": 2}),
                ("best-grades", {"rank": 3}),
                ("worst-grades", {"rank": 4})]:
            with self.subTest(kind=kind):
                created = self.row(kind, **fields)
                body = data.format_new_course(
                    "T", data.course_song_lines([created]))
                _doc, opened = _open(body.encode())
                self.assertEqual(
                    opened[0]["_course_entry"].classification,
                    "random-pick")
                self.assertEqual(
                    opened[0]["Title"],
                    "Random pick \u2014 " + created["Course path"])
                self.assertEqual(opened[0]["Difficulty"], "Medium")

    def test_under_open_document_slots_and_append_lines(self):
        document, rows = _open(
            b"#COURSE:T;\n#SONG:Pack/Alpha:Hard:;\n"
            b"#SONG:Pack/Beta:Medium:;\n")
        special = self.row("most-played", rank=1)
        concrete = [b"#SONG:Pack/Alpha:Hard:;",
                    b"#SONG:Pack/Beta:Medium:;"]
        for index in (0, 1, 2):
            with self.subTest(index=index):
                queue = list(rows)
                queue.insert(index, special)
                out = data.serialize_course_document(
                    document, queue, document.title)
                # Position, not mere presence: a serializer that
                # always appended (or prepended) the special
                # line would fail two of the three slots.
                expected = list(concrete)
                expected.insert(index, b"#SONG:BEST1:Medium:;")
                self.assertEqual(
                    [line for line in out.splitlines()
                     if line.startswith(b"#SONG:")],
                    expected)
        mixed = [chart("Pack", "Alpha"), special]
        self.assertEqual(data.course_song_lines(mixed), [
            "#SONG:Pack/Alpha:Hard:;", "#SONG:BEST1:Medium:;"])


class QueuePersistenceRecordTests(unittest.TestCase):
    """Proposal 0042 section 6: the pure record helpers."""

    def row(self, pack="Pack", title="Song", difficulty="Challenge",
            chart_type="dance-single", chart_name="", meter=13,
            time=121.5):
        return {"Pack": pack, "Title": title, "Type": chart_type,
                "Difficulty": difficulty, "Meter": meter,
                "Time": time, "Chart": chart_name,
                "Course path": f"{pack}/{title}"}

    def settings(self):
        return data.EntrySettings(
            award=0, gain=0.0,
            attacks=(data.TimedAttack(10.0, 5.0, "1.5x"),
                     data.TimedAttack(30.0, 2.5, "wave")))

    def test_record_schema_and_round_trip(self):
        row = self.row()
        row["_entry_settings"] = self.settings()
        special = data.special_entry_row(
            data.SpecialEntry("most-played", rank=2), "Hard")
        details = data.CourseDetails(meter=0, gain=0.0)
        record = data.course_queue_record(
            "Friday stamina ", details, [row, special])
        self.assertEqual(record, {
            "version": 1,
            "kind": "fresh",
            "title": "Friday stamina ",
            "details": {"translit": "", "scripter": "",
                        "description": "", "banner": "",
                        "background": "", "lives": 0,
                        "repeat": False, "meter": 0, "gain": 0.0},
            "entries": [
                {"kind": "chart", "course_path": "Pack/Song",
                 "type": "dance-single", "difficulty": "Challenge",
                 "chart": "", "pack": "Pack", "title": "Song",
                 "meter": 13, "time": 121.5,
                 "settings": {
                     "secret": None, "no_difficult": False,
                     "award": 0, "mods": "", "gain": 0.0,
                     "attacks": [
                         {"start": 10.0, "length": 5.0,
                          "mods": "1.5x"},
                         {"start": 30.0, "length": 2.5,
                          "mods": "wave"}]}},
                {"kind": "special",
                 "special": {"kind": "most-played", "rank": 2},
                 "difficulty": "Hard"}],
        })
        title, restored_details, entries, status, count = \
            data.decode_course_queue(record, [self.row()])
        self.assertEqual(
            (title, status, count), ("Friday stamina ", "restored", 0))
        # Explicit details meter 0 and entry award 0 / gain 0.0
        # survive; attacks keep their order.
        self.assertEqual(restored_details, details)
        self.assertEqual(entries[0]["Course path"], "Pack/Song")
        self.assertEqual(
            entries[0]["_entry_settings"], self.settings())
        self.assertNotIn("_restored_placeholder", entries[0])
        self.assertEqual(
            entries[1]["_special_entry"],
            data.SpecialEntry("most-played", rank=2))
        self.assertEqual(entries[1]["Difficulty"], "Hard")
        # Re-encoding the restored queue reproduces the record.
        self.assertEqual(
            data.course_queue_record(title, restored_details, entries),
            record)

    def test_all_six_special_kinds_round_trip(self):
        cases = [
            (data.SpecialEntry("random"), "13"),
            (data.SpecialEntry("pack-random", pack="Pack"), "Edit"),
            (data.SpecialEntry("most-played", rank=1), "Hard"),
            (data.SpecialEntry("least-played", rank=501), "Easy"),
            (data.SpecialEntry("best-grades", rank=3), "Medium"),
            (data.SpecialEntry("worst-grades", rank=4), "Beginner"),
        ]
        rows = []
        for special, difficulty in cases:
            row = data.special_entry_row(special, difficulty)
            row["_entry_settings"] = data.EntrySettings(award=0)
            rows.append(row)
        record = data.course_queue_record(
            "", data.CourseDetails(), rows)
        # The marker is stored explicitly, never as selector
        # plus difficulty alone; pack/rank appear only where
        # the kind carries them.
        self.assertEqual(
            [entry["special"] for entry in record["entries"]],
            [{"kind": "random"},
             {"kind": "pack-random", "pack": "Pack"},
             {"kind": "most-played", "rank": 1},
             {"kind": "least-played", "rank": 501},
             {"kind": "best-grades", "rank": 3},
             {"kind": "worst-grades", "rank": 4}])
        _title, _details, entries, status, count = \
            data.decode_course_queue(record, [])
        self.assertEqual((status, count), ("restored", 0))
        self.assertEqual(
            [entry["_special_entry"] for entry in entries],
            [special for special, _difficulty in cases])
        self.assertEqual(
            [entry["Difficulty"] for entry in entries],
            [difficulty for _special, difficulty in cases])
        for entry in entries:
            self.assertEqual(
                entry["_entry_settings"],
                data.EntrySettings(award=0))

    def test_title_only_details_only_and_wholly_empty(self):
        self.assertIsNone(data.course_queue_record(
            "", data.CourseDetails(), []))
        self.assertIsNone(data.course_queue_record(
            None, None, None))
        title_only = data.course_queue_record(
            "Only a title", data.CourseDetails(), [])
        self.assertIsNotNone(title_only)
        self.assertEqual(
            data.decode_course_queue(title_only, []),
            ("Only a title", data.CourseDetails(), [],
             "restored", 0))
        details = data.CourseDetails(scripter="Me", lives=3,
                                     repeat=True, gain=15.0)
        details_only = data.course_queue_record("", details, [])
        self.assertEqual(
            data.decode_course_queue(details_only, []),
            ("", details, [], "restored", 0))

    def test_duplicates_order_and_count_preserved(self):
        one, two = self.row(title="One"), self.row(title="Two")
        record = data.course_queue_record(
            "", data.CourseDetails(), [one, two, one, one])
        _title, _details, entries, status, _count = \
            data.decode_course_queue(record, [one, two])
        self.assertEqual(status, "restored")
        self.assertEqual(
            [entry["Course path"] for entry in entries],
            ["Pack/One", "Pack/Two", "Pack/One", "Pack/One"])

    def test_encoder_refuses_node_and_invalid_special_rows(self):
        node_row = self.row()
        node_row["_course_entry"] = object()
        with self.assertRaises(ValueError):
            data.course_queue_record(
                "", data.CourseDetails(), [node_row])
        invalid = data.special_entry_row(
            data.SpecialEntry("random"), "Hard")
        invalid["_special_entry"] = data.SpecialEntry(
            "most-played", rank=0)
        with self.assertRaises(ValueError):
            data.course_queue_record(
                "", data.CourseDetails(), [invalid])
        mismatched = data.special_entry_row(
            data.SpecialEntry("random"), "Hard")
        mismatched["Course path"] = "Pack/Song"
        with self.assertRaises(ValueError):
            data.course_queue_record(
                "", data.CourseDetails(), [mismatched])

    def test_encoder_invariant_damaged_row_decodes_whole(self):
        damaged = self.row(title="Damaged", meter=float("nan"),
                           time=float("inf"))
        damaged["Course path"] = ""
        huge = self.row(title="Huge", meter=1e300, time=1e300)
        odd = self.row(title="Odd", meter="13", time=True)
        odd["Pack"] = None
        odd["Chart"] = 7
        neighbour = self.row(title="Fine")
        record = data.course_queue_record(
            "T", data.CourseDetails(),
            [damaged, huge, odd, neighbour])
        entries = record["entries"]
        self.assertEqual(
            (entries[0]["course_path"], entries[0]["meter"],
             entries[0]["time"]), ("", "", ""))
        self.assertEqual(
            (entries[1]["meter"], entries[1]["time"]),
            (1e300, 1e300))
        # A string meter and a bool time are not numbers the
        # shared rule accepts; display text fields stringify.
        self.assertEqual(
            (entries[2]["meter"], entries[2]["time"],
             entries[2]["pack"], entries[2]["chart"]),
            ("", "", "", "7"))
        _title, _details, restored, status, count = \
            data.decode_course_queue(record, [neighbour])
        self.assertEqual((status, count), ("restored", 3))
        self.assertEqual(len(restored), 4)
        # The damaged row is an invalid placeholder the
        # preview blocks; its neighbours restore untouched.
        self.assertTrue(restored[0]["_restored_placeholder"])
        self.assertEqual(restored[0]["Course path"], "")
        kinds = [issue.kind for issue in
                 data.validate_queue(restored, [neighbour])]
        self.assertIn("unsafe", kinds)
        self.assertEqual(
            (restored[1]["Meter"], restored[1]["Time"]),
            (1e300, 1e300))
        self.assertEqual(restored[3]["Course path"], "Pack/Fine")
        self.assertNotIn("_restored_placeholder", restored[3])

    def test_scalar_identity_fields_encode_safe_and_heal(self):
        # A hand-edited snapshot's scalar selector fields must
        # not str() into a selector validation accepts; a
        # scalar Chart name is identity text and still heals
        # against the same scalar library row (PR #427 panel).
        scalar = self.row()
        scalar["Course path"] = 0
        scalar["Difficulty"] = False
        scalar["Type"] = 0
        charted = self.row(title="Charted", chart_name=7)
        record = data.course_queue_record(
            "", data.CourseDetails(), [scalar, charted])
        self.assertEqual(
            (record["entries"][0]["course_path"],
             record["entries"][0]["difficulty"],
             record["entries"][0]["type"]), ("", "", ""))
        self.assertEqual(record["entries"][1]["chart"], "7")
        # Even against its own damaged library row, the
        # scalar entry stays an invalid placeholder.
        _t, _d, restored, status, count = \
            data.decode_course_queue(record, [scalar, charted])
        self.assertEqual((status, count), ("restored", 1))
        self.assertTrue(restored[0]["_restored_placeholder"])
        kinds = [issue.kind for issue in
                 data.validate_queue(restored, [charted])]
        self.assertIn("unsafe", kinds)
        self.assertNotIn("_restored_placeholder", restored[1])
        self.assertEqual(restored[1]["Chart"], 7)
        # None/falsy variants likewise never heal back.
        for field, value in (("Course path", None),
                             ("Difficulty", None),
                             ("Difficulty", 0),
                             ("Type", None)):
            with self.subTest(field=field, value=value):
                damaged = self.row()
                damaged[field] = value
                record = data.course_queue_record(
                    "", data.CourseDetails(), [damaged])
                _t, _d, restored, _status, count = \
                    data.decode_course_queue(record, [damaged])
                self.assertEqual(count, 1)
                self.assertTrue(
                    restored[0]["_restored_placeholder"])

    def test_decode_heals_exact_before_case_variant(self):
        exact = self.row()
        variant = self.row(pack="pack", title="song")
        record = data.course_queue_record(
            "", data.CourseDetails(), [self.row()])
        _t, _d, entries, status, count = data.decode_course_queue(
            record, [variant, exact])
        self.assertEqual((status, count), ("restored", 0))
        self.assertEqual(entries[0]["Course path"], "Pack/Song")
        self.assertEqual(entries[0]["Title"], "Song")

    def test_decode_heals_unique_folded_fallback(self):
        stored = self.row(pack="Pack", title="SONG")
        library = [self.row(pack="Pack", title="Song",
                            difficulty="challenge",
                            chart_type="DANCE-SINGLE")]
        record = data.course_queue_record(
            "", data.CourseDetails(), [stored])
        _t, _d, entries, _status, count = \
            data.decode_course_queue(record, library)
        self.assertEqual(count, 0)
        # The library spelling is adopted whole.
        self.assertEqual(entries[0]["Course path"], "Pack/Song")
        self.assertEqual(entries[0]["Difficulty"], "challenge")
        # A backslash-separated stored path folds the same way.
        stored["Course path"] = "Pack\\SONG"
        record = data.course_queue_record(
            "", data.CourseDetails(), [stored])
        _t, _d, entries, _status, count = \
            data.decode_course_queue(record, library)
        self.assertEqual(count, 0)
        self.assertEqual(entries[0]["Course path"], "Pack/Song")

    def test_decode_folded_collision_stays_placeholder(self):
        stored = self.row(pack="Pack", title="SONG")
        stored["_entry_settings"] = self.settings()
        library = [self.row(pack="Pack", title="song"),
                   self.row(pack="Pack", title="Song")]
        record = data.course_queue_record(
            "", data.CourseDetails(), [stored])
        _t, _d, entries, status, count = \
            data.decode_course_queue(record, library)
        self.assertEqual((status, count), ("restored", 1))
        placeholder = entries[0]
        self.assertTrue(placeholder["_restored_placeholder"])
        self.assertEqual(placeholder["Course path"], "Pack/SONG")
        self.assertEqual(placeholder["Pack"], "Pack")
        self.assertEqual(placeholder["Title"], "SONG")
        self.assertEqual(placeholder["Meter"], 13)
        self.assertEqual(placeholder["Time"], 121.5)
        self.assertEqual(
            placeholder["_entry_settings"], self.settings())
        # Its save line is the stored identity's line.
        self.assertEqual(
            data.course_song_lines([placeholder])[-1],
            "#SONG:Pack/SONG:Challenge:award0;")

    def test_decode_missing_and_first_identical_duplicate(self):
        record = data.course_queue_record(
            "", data.CourseDetails(), [self.row()])
        _t, _d, entries, _status, count = \
            data.decode_course_queue(record, [])
        self.assertEqual(count, 1)
        self.assertTrue(entries[0]["_restored_placeholder"])
        first = self.row(meter=9)
        second = self.row(meter=10)
        _t, _d, entries, _status, count = \
            data.decode_course_queue(record, [first, second])
        self.assertEqual(count, 0)
        self.assertEqual(entries[0]["Meter"], 9)

    def test_heal_helper_carries_settings_and_queue_id(self):
        library_row = self.row()
        library_row["_entry_settings"] = data.EntrySettings(
            award=5)
        placeholder = self.row()
        placeholder["_restored_placeholder"] = True
        placeholder["_entry_settings"] = self.settings()
        placeholder["_queue_id"] = 42
        ordinary = self.row(title="Other")
        missing = self.row(title="Missing")
        missing["_restored_placeholder"] = True
        healed = data.heal_queue_placeholders(
            [ordinary, placeholder, missing], [library_row])
        self.assertIs(healed[0], ordinary)
        self.assertIs(healed[2], missing)
        self.assertIsNot(healed[1], library_row)
        self.assertNotIn("_restored_placeholder", healed[1])
        self.assertEqual(
            healed[1]["_entry_settings"], self.settings())
        self.assertEqual(healed[1]["_queue_id"], 42)
        # The library row itself was not mutated.
        self.assertEqual(
            library_row["_entry_settings"],
            data.EntrySettings(award=5))
        self.assertNotIn("_queue_id", library_row)
        # A placeholder with default settings heals without
        # inheriting a stale settings key from the copy.
        bare = self.row()
        bare["_restored_placeholder"] = True
        healed = data.heal_queue_placeholders([bare], [library_row])
        self.assertNotIn("_entry_settings", healed[0])

    def base_record(self):
        row = self.row()
        row["_entry_settings"] = self.settings()
        special = data.special_entry_row(
            data.SpecialEntry("most-played", rank=2), "Hard")
        return data.course_queue_record(
            "T", data.CourseDetails(meter=0), [row, special])

    def assert_malformed(self, value):
        self.assertEqual(
            data.decode_course_queue(value, [self.row()]),
            ("", data.CourseDetails(), [], "malformed", 0))

    def test_absent_and_future_classification(self):
        self.assertEqual(
            data.decode_course_queue(None, []),
            ("", data.CourseDetails(), [], "absent", 0))
        future = ("", data.CourseDetails(), [], "future", 0)
        # Future is decided by the discriminator alone, even
        # when the rest of the record is garbage.
        for value in (
                {"version": 2, "kind": "fresh",
                 "entries": "garbage"},
                {"version": 99},
                {"version": 1, "kind": "document",
                 "entries": "garbage"},
                {"version": "x", "kind": "document"},
                {"kind": "fresh-ish"}):
            with self.subTest(value=value):
                self.assertEqual(
                    data.decode_course_queue(value, []), future)

    def test_malformed_discriminator_and_shape(self):
        for value in ("x", 5, [], True, 1.5):
            with self.subTest(value=value):
                self.assert_malformed(value)
        for mutate in (
                lambda r: r.pop("version"),
                lambda r: r.update(version=True),
                lambda r: r.update(version="1"),
                lambda r: r.update(version=1.0),
                lambda r: r.update(version=0),
                lambda r: r.update(version=-1),
                lambda r: r.pop("kind"),
                lambda r: r.update(kind=5),
                lambda r: r.update(kind=None),
                lambda r: r.update(title=5),
                lambda r: r.update(details="x"),
                lambda r: r.update(entries={}),
                lambda r: r.update(entries=["x"]),
                lambda r: r["entries"][0].pop("kind"),
                lambda r: r["entries"][0].update(kind="criteria"),
                lambda r: r["entries"][0].update(kind=5),
        ):
            record = self.base_record()
            mutate(record)
            with self.subTest(record=record):
                self.assert_malformed(record)

    def test_malformed_chart_and_special_entries(self):
        huge = 10 ** 400
        mutations = [
            lambda e: e.pop("course_path"),
            lambda e: e.pop("type"),
            lambda e: e.pop("difficulty"),
            lambda e: e.pop("chart"),
            lambda e: e.update(course_path=5),
            lambda e: e.update(pack=5),
            lambda e: e.update(title=None),
            lambda e: e.update(meter="13"),
            lambda e: e.update(meter=True),
            lambda e: e.update(meter=float("nan")),
            lambda e: e.update(time=float("inf")),
            lambda e: e.update(meter=huge),
            lambda e: e.update(time=-huge),
        ]
        for mutate in mutations:
            record = self.base_record()
            mutate(record["entries"][0])
            with self.subTest(record=record):
                self.assert_malformed(record)
        special_mutations = [
            lambda e: e.pop("special"),
            lambda e: e.update(special="most-played"),
            lambda e: e["special"].pop("kind"),
            lambda e: e["special"].update(kind=5),
            lambda e: e["special"].update(kind="newest"),
            lambda e: e["special"].update(rank=True),
            lambda e: e["special"].update(rank=0),
            lambda e: e["special"].update(rank=502),
            lambda e: e["special"].update(rank="2"),
            lambda e: e["special"].update(rank=huge),
            lambda e: e["special"].update(pack="Pack"),
            lambda e: e.pop("difficulty"),
            lambda e: e.update(difficulty=5),
            lambda e: e.update(difficulty="13"),
            lambda e: e.update(difficulty="Edit"),
            lambda e: e["special"].update(
                kind="pack-random", pack="A/B"),
            lambda e: e["special"].update(
                kind="pack-random", pack=""),
            lambda e: e["special"].update(kind="random"),
            lambda e: e["special"].update(
                kind="pack-random", pack="Pack"),
        ]
        for mutate in special_mutations:
            record = self.base_record()
            mutate(record["entries"][1])
            with self.subTest(record=record):
                self.assert_malformed(record)
        # One bad entry among good ones discards the whole
        # record, never just that entry.
        record = self.base_record()
        record["entries"].append({"kind": "chart"})
        self.assert_malformed(record)

    def test_malformed_settings_and_details(self):
        huge = 10 ** 400
        settings_mutations = [
            lambda s: s.update(secret="shown"),
            lambda s: s.update(no_difficult=1),
            lambda s: s.update(award=True),
            lambda s: s.update(award=-1),
            lambda s: s.update(award=2147483648),
            lambda s: s.update(award=1.5),
            lambda s: s.update(mods="a;b"),
            lambda s: s.update(mods="showcourse"),
            lambda s: s.update(mods=5),
            lambda s: s.update(gain=-1),
            lambda s: s.update(gain=float("inf")),
            lambda s: s.update(gain=float("nan")),
            lambda s: s.update(gain=3.5e38),
            lambda s: s.update(gain=huge),
            lambda s: s.update(gain="5"),
            lambda s: s.update(attacks={}),
            lambda s: s.update(attacks=["x"]),
            lambda s: s["attacks"][0].pop("length"),
            lambda s: s["attacks"][0].update(length=0),
            lambda s: s["attacks"][0].update(length=-1),
            lambda s: s["attacks"][0].update(start=-1),
            lambda s: s["attacks"][0].update(start=huge),
            lambda s: s["attacks"][0].update(mods=""),
            lambda s: s["attacks"][0].update(mods="a=b"),
            lambda s: s["attacks"][0].update(mods=5),
        ]
        for mutate in settings_mutations:
            record = self.base_record()
            mutate(record["entries"][0]["settings"])
            with self.subTest(record=record):
                self.assert_malformed(record)
        record = self.base_record()
        record["entries"][0]["settings"] = "x"
        self.assert_malformed(record)
        details_mutations = [
            lambda d: d.update(scripter="a;b"),
            lambda d: d.update(scripter="a:b"),
            lambda d: d.update(banner="a//b"),
            lambda d: d.update(background="a\\"),
            lambda d: d.update(description=5),
            lambda d: d.update(lives=None),
            lambda d: d.update(lives=True),
            lambda d: d.update(lives=-1),
            lambda d: d.update(lives=2147483648),
            lambda d: d.update(meter=True),
            lambda d: d.update(meter=-1),
            lambda d: d.update(meter=huge),
            lambda d: d.update(repeat=1),
            lambda d: d.update(repeat="yes"),
            lambda d: d.update(gain=None),
            lambda d: d.update(gain=-0.5),
            lambda d: d.update(gain=float("inf")),
            lambda d: d.update(gain=huge),
        ]
        for mutate in details_mutations:
            record = self.base_record()
            mutate(record["details"])
            with self.subTest(record=record):
                self.assert_malformed(record)

    def test_unknown_keys_ignored_and_defaults_fill(self):
        record = self.base_record()
        record["future_field"] = {"anything": True}
        record["details"]["extra"] = 1
        record["entries"][0]["extra"] = 1
        record["entries"][0]["settings"]["extra"] = 1
        record["entries"][0]["settings"]["attacks"][0]["x"] = 1
        record["entries"][1]["special"]["extra"] = 1
        title, details, entries, status, count = \
            data.decode_course_queue(record, [self.row()])
        self.assertEqual((title, status, count),
                         ("T", "restored", 0))
        # Unknown keys are lost on the next write.
        self.assertEqual(
            data.course_queue_record(title, details, entries),
            self.base_record())
        # Missing optional fields take their defaults.
        self.assertEqual(
            data.decode_course_queue(
                {"version": 1, "kind": "fresh"}, []),
            ("", data.CourseDetails(), [], "restored", 0))
        minimal = {"version": 1, "kind": "fresh", "entries": [
            {"kind": "chart", "course_path": "Pack/Song",
             "type": "dance-single", "difficulty": "Hard",
             "chart": "", "settings": {}},
            {"kind": "special", "special": {"kind": "random"},
             "difficulty": "Hard"}]}
        _t, _d, entries, status, count = \
            data.decode_course_queue(minimal, [])
        self.assertEqual((status, count), ("restored", 1))
        self.assertEqual(
            (entries[0]["Pack"], entries[0]["Title"],
             entries[0]["Meter"], entries[0]["Time"]),
            ("", "", "", ""))
        self.assertNotIn("_entry_settings", entries[0])
        self.assertEqual(
            entries[1]["_special_entry"],
            data.SpecialEntry("random"))

    def test_decode_normalizes_mods_and_gains(self):
        record = self.base_record()
        settings = record["entries"][0]["settings"]
        settings["mods"] = "wave,  1.5x ,"
        settings["gain"] = 0.1
        settings["attacks"][0]["mods"] = " wave ,"
        record["details"]["gain"] = 5
        _t, details, entries, status, _count = \
            data.decode_course_queue(record, [self.row()])
        self.assertEqual(status, "restored")
        restored = entries[0]["_entry_settings"]
        self.assertEqual(restored.mods, "wave, 1.5x")
        self.assertEqual(restored.attacks[0].mods, "wave")
        # Gains are float32-normalized as the dialogs store
        # them; an integer gain reads back as a float.
        self.assertNotEqual(restored.gain, 0.1)
        self.assertEqual(details.gain, 5.0)

    def test_validate_queue_stale_note_library_loaded(self):
        stale_row = self.row()
        kinds = [issue.kind for issue in data.validate_queue(
            [stale_row], [], library_loaded=False)]
        self.assertNotIn("stale", kinds)
        # A completed load that found zero charts still
        # counts the row stale, as does the default.
        for kwargs in ({"library_loaded": True}, {}):
            kinds = [issue.kind for issue in data.validate_queue(
                [stale_row], [], **kwargs)]
            self.assertIn("stale", kinds)
        # Only the stale note quiets; other notes still fire.
        kinds = [issue.kind for issue in data.validate_queue(
            [stale_row, stale_row], [], library_loaded=False)]
        self.assertIn("duplicates", kinds)
        self.assertNotIn("stale", kinds)

    def test_new_public_names_in_all(self):
        for name in ("course_queue_record", "decode_course_queue",
                     "heal_queue_placeholders"):
            self.assertIn(name, data.__all__)


class ScannerFidelityStage1Tests(unittest.TestCase):
    """Proposal 0043 stage 1: field-blank recovery, empty
    selectors, save-side boundary repair and backstop."""

    def open(self, raw, library=()):
        document, nodes = data.parse_course_document(raw)
        return document, data.resolve_course_entries(
            nodes, list(library))

    def classes(self, rows):
        return [row["_course_entry"].classification
                for row in rows]

    def serialize(self, document, rows, title=None, details=None):
        return data.serialize_course_document(
            document, rows,
            document.title if title is None else title,
            document.details if details is None else details)

    def verify(self, document, rows, title=None, details=None):
        title = document.title if title is None else title
        details = document.details if details is None else details
        out = self.serialize(document, rows, title, details)
        return out, data.verify_course_write(
            out, document, rows, title, details)

    def assert_round_trip(self, raw):
        document, rows = self.open(raw)
        self.assertEqual(self.serialize(document, rows), raw)
        # Partition reassembly: anchored segments, prefix
        # chunks, raw, and suffix concatenate to the exact
        # input byte sequence, in file order.
        self.assertEqual(
            _partition_text(
                document,
                [row["_course_entry"] for row in rows]),
            raw.decode("utf-8").removeprefix("\ufeff"))
        return document, rows

    def test_five_shapes_read_as_the_game_reads(self):
        # Backslash before the line break: both entries load;
        # the first difficulty is Medium\ and reads
        # unresolved here (the named interpretation bound),
        # with its effect attribution asserted, not just
        # the entry count.
        document, rows = self.assert_round_trip(
            b"#COURSE:T;\n#SONG:Pack/Alpha:Medium\\\n"
            b"#SONG:Pack/Beta:Hard:;\n")
        self.assertEqual(
            [row["_course_entry"].path for row in rows],
            ["Pack/Alpha", "Pack/Beta"])
        self.assertEqual(
            rows[0]["_course_entry"].difficulty, "Medium\\")
        self.assertEqual(self.classes(rows)[0], "unresolved")
        snapshot, _type = data.effect_snapshot(document, rows)
        self.assertIn(("entry", 1), snapshot)
        # Mid-line '#' after a colon: title and song both.
        document, rows = self.assert_round_trip(
            b"#COURSE:X:#SONG:Pack/Alpha:Hard:;\n")
        self.assertEqual(document.title, "X")
        self.assertEqual(len(rows), 1)
        # Doubled tag: the empty first #SONG is malformed,
        # the song it hid loads.
        _document, rows = self.assert_round_trip(
            b"#COURSE:T;\n#SONG:#SONG:Pack/Alpha:Hard:;\n")
        self.assertEqual(
            self.classes(rows), ["invalid-entry", "unresolved"])
        # Next-line '#': empty #SONG malformed, the unknown
        # #Pack directive preserved, no blank unresolved row.
        _document, rows = self.assert_round_trip(
            b"#COURSE:T;\n#SONG:\n#Pack/Alpha:Hard:;\n")
        self.assertEqual(self.classes(rows), ["invalid-entry"])
        # The #424 shape under recovery: exact-empty.
        _document, rows = self.assert_round_trip(
            b"#COURSE:T;\n#SONG:#Pack/Alpha:Hard:;\n")
        self.assertEqual(self.classes(rows), ["invalid-entry"])

    def test_generalising_recovery_shapes(self):
        # A hidden gain decides the course type; a hidden
        # timed #MODS reaches the following song; unknown
        # and course-level tags reveal into their slots.
        document, rows = self.assert_round_trip(
            b"#COURSE:T;\n#SONG:Pack/Alpha:Hard:"
            b"#GAINSECONDS:30;\n#SONG:Pack/Beta:Medium:;\n")
        snapshot, course_type = data.effect_snapshot(
            document, rows)
        self.assertEqual(snapshot[("entry", 1)][0], 30.0)
        self.assertEqual(
            [(row["_course_entry"].path,
              row["_course_entry"].difficulty)
             for row in rows],
            [("Pack/Alpha", "Hard"), ("Pack/Beta", "Medium")])
        self.assertEqual(
            self.classes(rows), ["unresolved", "unresolved"])
        document, rows = self.assert_round_trip(
            b"#COURSE:T;\n#FOO:#SONG:Pack/Alpha:Hard:;\n")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["_course_entry"].path,
                         "Pack/Alpha")
        self.assertEqual(rows[0]["_course_entry"].difficulty,
                         "Hard")
        self.assertEqual(self.classes(rows), ["unresolved"])
        document, rows = self.assert_round_trip(
            b"#COURSE:T;\n#LIVES:3:#SONG:Pack/Alpha:Hard:;\n")
        self.assertEqual(document.details.lives, 3)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["_course_entry"].path,
                         "Pack/Alpha")
        self.assertEqual(rows[0]["_course_entry"].difficulty,
                         "Hard")
        self.assertEqual(self.classes(rows), ["unresolved"])
        _snapshot, course_type = data.effect_snapshot(
            document, rows)
        self.assertEqual(course_type, "Oni")
        document, rows = self.assert_round_trip(
            b"#COURSE:T;\n#SONG:Pack/Alpha:Hard:;\n"
            b"#GAINSECONDS:#MODS:TIME=1:LEN=2:MODS=x;\n"
            b"#SONG:Pack/Beta:Medium:;\n")
        snapshot, _type = data.effect_snapshot(document, rows)
        self.assertNotEqual(snapshot[("entry", 1)][1], ())
        self.assertEqual(
            [(row["_course_entry"].path,
              row["_course_entry"].difficulty)
             for row in rows],
            [("Pack/Alpha", "Hard"), ("Pack/Beta", "Medium")])
        self.assertEqual(
            self.classes(rows), ["unresolved", "unresolved"])
        # Hidden gain before the first song is Survival.
        document, rows = self.open(
            b"#COURSE:T;\n#SONG:#GAINSECONDS:30;\n"
            b"#SONG:Pack/Alpha:Hard:;\n", _library())
        _snapshot, course_type = data.effect_snapshot(
            document, rows)
        self.assertEqual(course_type, "Survival")
        self.assertEqual(
            self.classes(rows), ["invalid-entry", "resolved"])
        self.assertEqual(rows[1]["_course_entry"].path,
                         "Pack/Alpha")
        self.assertEqual(rows[1]["_course_entry"].difficulty,
                         "Hard")

    def test_recovery_near_misses_do_not_change(self):
        cases = [
            # A '#' in a non-blank field is literal.
            (b"#COURSE:T;\n#SONG:Pack/#Alpha:Hard:;\n", 1),
            (b"#COURSE:T;\n#SONG:\\#Pack/Alpha:Hard:;\n", 1),
            # An escaped colon does not reset the field, so
            # the '#' after it does not recover.
            (b"#COURSE:T;\n#SONG:Pack/Alpha\\:#Beta:Hard:;\n", 1),
            # A colon inside a comment does not reset it;
            # the comment's newline does, so this recovers.
            (b"#COURSE:T;\n#SONG:Pack//note: x\n"
             b"#SONG:Pack/Beta:Medium:;\n", 2),
            # Non-blank field before a same-line '#': no
            # recovery, the gain stays inside the entry.
            (b"#COURSE:T;\n#SONG:Pack/Alpha:Hard "
             b"#GAINSECONDS:30;\n", 1),
            # No-break space and vertical tab are field
            # content, not blanks.
            ("#COURSE:T;\n#SONG:\u00a0#Pack/Alpha:Hard:;\n"
             .encode(), 1),
            (b"#COURSE:T;\n#SONG:\x0b#Pack/Alpha:Hard:;\n", 1),
            # Spaces after a colon still recover.
            (b"#COURSE:T;\n#LIVES:   #SONG:Pack/Alpha:Hard:;\n",
             1),
            # A comment after a colon recovers at its
            # terminating newline.
            (b"#COURSE:T;\n#LIVES://note\n"
             b"#SONG:Pack/Alpha:Hard:;\n", 1),
            # '#SONG :...' stays plain text.
            (b"#COURSE:T;\n#SONG :Pack/Alpha:Hard:;\n"
             b"#SONG:Pack/Beta:Medium:;\n", 1),
            # A CR-only comment swallows the rest.
            (b"#COURSE:T;\r#SONG:Pack/Alpha:Hard // note\r"
             b"#SONG:Pack/Beta:Medium:;\r", 1),
        ]
        for raw, entries in cases:
            with self.subTest(raw=raw):
                _document, rows = self.assert_round_trip(raw)
                self.assertEqual(len(rows), entries)
        # The escaped-colon selector stays one field.
        _document, rows = self.open(
            b"#COURSE:T;\n#SONG:Pack/Alpha\\:#Beta:Hard:;\n")
        self.assertEqual(rows[0]["_course_entry"].path,
                         "Pack/Alpha\\:#Beta")
        self.assertEqual(rows[0]["_course_entry"].difficulty,
                         "Hard")
        # Escaped CR recovers: the processed parameter ends
        # with that CR, so the '#' after it starts a value.
        _document, rows = self.assert_round_trip(
            b"#COURSE:T;\n#SONG:Pack/Alpha:Hard\\\r"
            b"#SONG:Pack/Beta:Medium:;\n")
        self.assertEqual(len(rows), 2)
        self.assertEqual(
            rows[0]["_course_entry"].exact_difficulty, "Hard\\")

    def test_empty_selector_exactness(self):
        cases = [
            (b"#SONG:;", "invalid-entry"),
            (b"#SONG;", "invalid-entry"),
            (b"#SONG::Medium:;", "invalid-entry"),
            (b"#SONG:", "invalid-entry"),  # at end of file
            (b"#SONG: #Pack/Alpha:Hard:;", "invalid-entry"),
            (b"#SONG:   ;", "unresolved"),
            ("#SONG:\u00a0;".encode(), "unresolved"),
            (b"#SONG:\\ ;", "unresolved"),
            (b"#SONG:Pack/Missing:Hard:;", "unresolved"),
        ]
        for line, classification in cases:
            with self.subTest(line=line):
                raw = b"#COURSE:T;\n" + line
                if line != b"#SONG:":
                    raw += b"\n"
                _document, rows = self.assert_round_trip(raw)
                self.assertEqual(
                    self.classes(rows)[0], classification)
        # Comment-only selectors pin their exact parameters:
        # terminated leaves '\n' (unresolved), recovery
        # trims it to exactly empty (invalid-entry), and a
        # comment to end of file leaves exactly empty.
        _doc, rows = self.open(
            b"#COURSE:T;\n#SONG://note\n;\n")
        self.assertEqual(self.classes(rows), ["unresolved"])
        self.assertEqual(rows[0]["_course_entry"].exact_path, "\n")
        _doc, rows = self.open(
            b"#COURSE:T;\n#SONG://note\n"
            b"#SONG:Pack/Alpha:Hard:;\n")
        self.assertEqual(
            self.classes(rows), ["invalid-entry", "unresolved"])
        self.assertEqual(rows[0]["_course_entry"].exact_path, "")
        _doc, rows = self.open(b"#COURSE:T;\n#SONG://note")
        self.assertEqual(self.classes(rows), ["invalid-entry"])
        self.assertEqual(rows[0]["_course_entry"].exact_path, "")

    def test_empty_entry_effect_and_notes(self):
        document, rows = self.open(
            b"#COURSE:T;\n#GAINSECONDS:30;\n"
            b"#MODS:TIME=10:LEN=5:MODS=reverse;\n"
            b"#SONG:#SONG:Pack/Alpha:Hard:;\n", _library())
        snapshot, course_type = data.effect_snapshot(
            document, rows)
        self.assertEqual(course_type, "Survival")
        self.assertNotIn(("entry", 0), snapshot)
        self.assertEqual(snapshot[("entry", 1)][0], 30.0)
        self.assertNotEqual(snapshot[("entry", 1)][1], ())
        issues = data.validate_queue(rows, [])
        self.assertEqual(issues[0].kind, "malformed-entries")

    def test_rewrite_repairs_keep_following_song(self):
        # Edited lives over a same-line recovery boundary.
        document, rows = self.open(
            b"#COURSE:T;\n#LIVES:#SONG:Pack/Alpha:Hard:;\n")
        out, refusal = self.verify(
            document, rows, details=data.CourseDetails(lives=3))
        self.assertIsNone(refusal)
        self.assertIn(b"#LIVES:3;#SONG:Pack/Alpha", out)
        # Edited title over a hidden song.
        document, rows = self.open(
            b"#COURSE:#SONG:Pack/Alpha:Hard:;\n")
        out, refusal = self.verify(document, rows, title="New")
        self.assertIsNone(refusal)
        self.assertIn(b"#COURSE:New;#SONG:Pack/Alpha", out)
        # Anchored gain rewrite.
        document, rows = self.open(
            b"#COURSE:T;\n#GAINSECONDS:#SONG:Pack/Alpha:Hard:;\n")
        out, refusal = self.verify(
            document, rows, details=data.CourseDetails(gain=30.0))
        self.assertIsNone(refusal)
        self.assertIn(b"#GAINSECONDS:30;#SONG:Pack/Alpha", out)
        # Prefix gain rewrite, with a #MODS following in
        # the same chunk: the ';' lands after the gain
        # value, before the mods, destroying neither.
        document, rows = self.open(
            b"#COURSE:T;\n#SONG:Pack/Alpha:Hard:;\n"
            b"#GAINSECONDS:#MODS:TIME=1:LEN=2:MODS=x;\n"
            b"#SONG:Pack/Beta:Medium:;\n")
        rows[1]["_entry_settings"] = dataclasses.replace(
            rows[1]["_entry_settings"], gain=30.0)
        out, refusal = self.verify(document, rows)
        self.assertIsNone(refusal)
        self.assertIn(
            b"#GAINSECONDS:30;#MODS:TIME=1:LEN=2:MODS=x;", out)
        # Trailer lives rewrite terminates.
        document, rows = self.open(
            b"#COURSE:T;\n#SONG:Pack/Alpha:Hard:;\n#LIVES:")
        out, refusal = self.verify(
            document, rows, details=data.CourseDetails(lives=3))
        self.assertIsNone(refusal)
        self.assertTrue(out.endswith(b"#LIVES:3;"))

    def test_leading_hash_title_and_details_refused(self):
        for title in ("#1 Hits", "#SONG", "  #1 Hits"):
            with self.subTest(title=title):
                error = data.validate_course_title(title)
                self.assertIsNotNone(error)
                self.assertIn("start with '#'", error)
        self.assertIsNone(data.validate_course_title("1 Hits #1"))
        # The backstop refuses a constructed fresh write
        # even where validation was bypassed.
        rows = [{"Course path": "Pack/Alpha",
                 "Difficulty": "Hard"}]
        body = data.format_new_course(
            "#1 Hits", data.course_song_lines(rows))
        refusal = data.verify_course_write(
            body.encode(), None, rows, "#1 Hits")
        self.assertIsNotNone(refusal)
        self.assertIn("Edit the course title", refusal)
        details = data.CourseDetails(description="#foo")
        body = data.format_new_course(
            "T", data.course_song_lines(rows), details=details)
        refusal = data.verify_course_write(
            body.encode(), None, rows, "T", details)
        self.assertIsNotNone(refusal)
        self.assertIn("Course details", refusal)

    def test_trailing_parameter_repairs_exact(self):
        # Medium<LF> and Medium //c at end of file, reordered
        # before another entry: the ';' lands after the line
        # break the directive already carries (before the
        # open comment), so the exact opened parameter --
        # line break, or space before the comment -- stands
        # instead of recovery trimming it (Revision 2).
        for tail, exact in ((b"Medium\n", "Medium\n"),
                            (b"Medium //c", "Medium ")):
            raw = (b"#COURSE:T;\n#SONG:Pack/Beta:Medium:;\n"
                   b"#SONG:Pack/Alpha:" + tail)
            document, rows = self.open(raw)
            out, refusal = self.verify(
                document, list(reversed(rows)))
            self.assertIsNone(refusal, tail)
            reparsed, nodes = data.parse_course_document(out)
            alpha = [node for node in nodes
                     if node.path == "Pack/Alpha"][0]
            self.assertEqual(alpha.exact_difficulty, exact)
        # The backslash shape reordered before another
        # entry inserts no ';' and preserves Medium\ by
        # recovery; boundary-lost transitions repair after
        # the escaped line break to Medium\<LF>, passing
        # only under the difficulty-fallback equivalence.
        raw = (b"#COURSE:T;\n#SONG:Pack/Alpha:Medium\\\n"
               b"#SONG:Pack/Beta:Hard:;\n"
               b"#SONG:Pack/Gamma:Hard:;\n")
        document, rows = self.open(raw)
        moved = [rows[1], rows[0], rows[2]]
        out, refusal = self.verify(document, moved)
        self.assertIsNone(refusal)
        self.assertIn(b"Medium\\\n#SONG:Pack/Gamma", out)
        for edited in (rows[:1], list(reversed(rows))):
            out, refusal = self.verify(document, edited)
            self.assertIsNone(refusal)
            self.assertIn(b"Medium\\\n;", out)
        # Escaped CR and escaped space pin exact parameters.
        document, rows = self.open(
            b"#COURSE:T;\n#SONG:Pack/Alpha:Medium\\\r"
            b"#SONG:Pack/Beta:Hard:;\n")
        out, refusal = self.verify(document, rows[:1])
        self.assertIsNone(refusal)
        self.assertIn(b"Medium\\\r;", out)
        document, rows = self.open(
            b"#COURSE:T;\n#SONG:Pack/Alpha:Medium\\ \n"
            b"#SONG:Pack/Beta:Hard:;\n")
        out, refusal = self.verify(document, rows[:1])
        self.assertIsNone(refusal)
        # The ';' sits after the escaped space, before the
        # line break: the parameter is Medium\<space>.
        self.assertIn(b"Medium\\ ;\n", out)

    def test_lone_backslash_at_eof_repairs(self):
        # Reordered before another entry: a line break and
        # no ';', exact Medium\ by recovery, both songs.
        document, rows = self.open(
            b"#COURSE:T;\n#SONG:Pack/Beta:Hard:;\n"
            b"#SONG:Pack/Alpha:Medium\\")
        out, refusal = self.verify(
            document, list(reversed(rows)))
        self.assertIsNone(refusal)
        self.assertIn(b"Medium\\\n#SONG:Pack/Beta", out)
        # Remaining last in a changed document: byte-
        # identical piece, no terminator.
        out, refusal = self.verify(document, rows[1:])
        self.assertIsNone(refusal)
        self.assertTrue(out.endswith(b"Medium\\"))
        # Non-difficulty cases at the builder surface: a
        # trailing title and a songless trailing gain, each
        # with a chart added, save without refusal reading
        # exactly T\ and 30\.
        added = {"Course path": "Pack/Alpha",
                 "Difficulty": "Hard", "Pack": "Pack",
                 "Title": "Alpha", "Type": "", "Meter": "",
                 "Time": ""}
        document, _rows = self.open(b"#COURSE:T\\")
        out, refusal = self.verify(document, [added])
        self.assertIsNone(refusal)
        self.assertIn(b"#COURSE:T\\\n#SONG:Pack/Alpha", out)
        document, _rows = self.open(
            b"#COURSE:T;\n#GAINSECONDS:30\\")
        out, refusal = self.verify(document, [added])
        self.assertIsNone(refusal)
        self.assertIn(b"#GAINSECONDS:30\\\n#SONG:Pack/Alpha", out)
        # Following plain text keeps the terminator case:
        # line break plus ';', parameter Medium\<LF> under
        # the difficulty-fallback equivalence.
        document, rows = self.open(
            b"#COURSE:T;\n#SONG:Pack/Beta:Hard:;\n"
            b"#SONG:Pack/Alpha:Medium\\")
        out = data.serialize_course_document(
            document, list(reversed(rows)), document.title)
        self.assertNotIn(b"Medium\\;", out)

    def test_backstop_false_positives_pass(self):
        # Alias and meter-range difficulties save untouched:
        # intended difficulty comes from the stored node,
        # never the display row.
        for difficulty in (b"expert", b"another", b"3..6"):
            raw = (b"#COURSE:T;\n#SONG:Pack/Alpha:"
                   + difficulty + b":;\n")
            document, rows = self.open(raw, _library())
            _out, refusal = self.verify(document, rows)
            self.assertIsNone(refusal, difficulty)
        # An alias difficulty whose boundary is lost to a
        # delete: intended difficulty is the stored node's
        # expert, never the display row's Hard.
        document, rows = self.open(
            b"#COURSE:T;\n#SONG:Pack/Alpha:expert\n"
            b"#SONG:Pack/Beta:Medium:;\n", _library())
        out = data.serialize_course_document(
            document, rows[:1], "T")
        display = [dict(rows[0], Difficulty="Hard")]
        self.assertIsNone(data.verify_course_write(
            out, document, display, "T"))
        # Created specials, criteria, invalid and
        # unresolved rows, and deliberate details changes.
        document, rows = self.open(
            b"#COURSE:T;\n#SONGSELECT:METER=10;\n"
            b"#SONG:#SONG:Pack/Missing:Hard:;\n")
        special = data.special_entry_row(
            data.SpecialEntry("most-played", rank=1), "Medium")
        _out, refusal = self.verify(
            document, rows + [special],
            details=data.CourseDetails(
                lives=3, description="Deliberate"))
        self.assertIsNone(refusal)
        # A restored placeholder states its stored identity.
        placeholder = {
            "Course path": "Pack/Gone", "Difficulty": "Hard",
            "Pack": "Pack", "Title": "Gone", "Type": "",
            "Meter": "", "Time": "",
            "_restored_placeholder": True}
        body = data.format_new_course(
            "T", data.course_song_lines([placeholder]))
        self.assertIsNone(data.verify_course_write(
            body.encode(), None, [placeholder], "T"))

    def test_backstop_refuses_free_text_and_selector(self):
        # A title ending Title\<LF> whose following song is
        # deleted refuses, naming the edit-the-field remedy;
        # a selector likewise, naming remove-and-re-add.
        document, rows = self.open(
            b"#SONG:Pack/Alpha:Hard:;\n#COURSE:Title\\\n"
            b"#SONG:Pack/Beta:Medium:;\n")
        _out, refusal = self.verify(document, rows[:1])
        self.assertIsNotNone(refusal)
        self.assertIn("Edit the course title", refusal)
        document, rows = self.open(
            b"#COURSE:T;\n#SONG:Pack/Song\\\n"
            b"#SONG:Pack/Beta:Medium:;\n")
        _out, refusal = self.verify(document, rows[:1])
        self.assertIsNotNone(refusal)
        self.assertIn("Remove and re-add that chart", refusal)
        # A constructed write whose re-read entries differ
        # from the shown queue refuses.
        document, rows = self.open(
            b"#COURSE:T;\n#LIVES:#SONG:Pack/Alpha:Hard:;\n")
        refusal = data.verify_course_write(
            b"#COURSE:T;\n#LIVES:3#SONG:Pack/Alpha:Hard:;\n",
            document, rows, document.title,
            data.CourseDetails(lives=3))
        self.assertIsNotNone(refusal)

    def test_reorder_delete_duplicate_empty_and_gain(self):
        document, rows = self.open(
            b"#COURSE:T;\n#SONG:#GAINSECONDS:30;\n"
            b"#SONG:Pack/Alpha:Hard:;\n"
            b"#SONG:Pack/Beta:Medium:;\n", _library())
        # Reorder and delete pins assert the repaired
        # output bytes exactly, not just that the backstop
        # passes: the empty entry moved last is terminated
        # where it stands, and deleting it leaves the gain
        # anchored before Alpha.
        copy = dict(rows[0])
        copy["_course_entry"] = dataclasses.replace(
            rows[0]["_course_entry"], entry_id=99,
            following_hash=None, generated=True)
        for edited, expected in (
                (list(reversed(rows)),
                 b"#COURSE:T;\n#SONG:Pack/Beta:Medium:;\n"
                 b"#GAINSECONDS:30;\n"
                 b"#SONG:Pack/Alpha:Hard:;\n#SONG:;"),
                (rows[1:],
                 b"#COURSE:T;\n#GAINSECONDS:30;\n"
                 b"#SONG:Pack/Alpha:Hard:;\n"
                 b"#SONG:Pack/Beta:Medium:;\n"),
                (rows[:2],
                 b"#COURSE:T;\n#SONG:#GAINSECONDS:30;\n"
                 b"#SONG:Pack/Alpha:Hard:;\n"),
                ([rows[0], copy] + rows[1:],
                 b"#COURSE:T;\n#SONG:\n"
                 b"#SONG:#GAINSECONDS:30;\n"
                 b"#SONG:Pack/Alpha:Hard:;\n"
                 b"#SONG:Pack/Beta:Medium:;\n")):
            out, refusal = self.verify(document, edited)
            self.assertIsNone(refusal)
            self.assertEqual(out, expected)
        self.assertEqual(
            self.serialize(document, rows),
            b"#COURSE:T;\n#SONG:#GAINSECONDS:30;\n"
            b"#SONG:Pack/Alpha:Hard:;\n"
            b"#SONG:Pack/Beta:Medium:;\n")
        snapshot, course_type = data.effect_snapshot(
            document, rows)
        self.assertEqual(course_type, "Survival")
        self.assertEqual(snapshot[("entry", 1)][0], 30.0)

    def test_append_backstop_trailing_backslash(self):
        rows = [{"Course path": "Pack/Alpha",
                 "Difficulty": "Hard"}]
        for existing in (
                b"#COURSE:T;\n#SONG:Pack/Beta:Medium\\",
                b"#COURSE:T;\n#SONG:Pack/Beta:Medium\\\n"):
            addition = data.course_append_bytes(
                existing, data.course_song_lines(rows))
            self.assertIsNone(data.verify_course_append(
                existing, addition, rows), existing)

    def test_padded_header_edits_and_stable_boundary(self):
        # A rewrite replaces only the trimmed span, so the
        # padding around it stays in the parameter the game
        # reads; the backstop expects that padding rather
        # than refusing the rename (PR #434 panel).
        document, rows = self.open(
            b"#COURSE: Old ;\n#SONG:Pack/Alpha:Hard:;\n")
        out, refusal = self.verify(document, rows, title="New")
        self.assertIsNone(refusal)
        self.assertEqual(
            out, b"#COURSE: New ;\n#SONG:Pack/Alpha:Hard:;\n")
        document, rows = self.open(
            b"#COURSE:T;\n#DESCRIPTION: Old ;\n"
            b"#SONG:Pack/Alpha:Hard:;\n")
        out, refusal = self.verify(
            document, rows,
            details=dataclasses.replace(
                document.details, description="New"))
        self.assertIsNone(refusal)
        self.assertIn(b"#DESCRIPTION: New ;", out)
        out, refusal = self.verify(
            document, rows,
            details=dataclasses.replace(
                document.details, description=""))
        self.assertIsNone(refusal)
        self.assertIn(b"#DESCRIPTION:  ;", out)
        # An all-padding field takes the new value after
        # its padding.
        document, rows = self.open(
            b"#COURSE:   ;\n#SONG:Pack/Alpha:Hard:;\n")
        out, refusal = self.verify(document, rows, title="New")
        self.assertIsNone(refusal)
        self.assertEqual(
            out, b"#COURSE:   New;\n#SONG:Pack/Alpha:Hard:;\n")
        # Stability is judged by what closes the directive,
        # not by the whole suffix after it: adding a chart
        # after the song that recovery-closes an untouched
        # padded title (or a difficulty written "Hard "
        # before its third field) changes the suffix hash
        # but not the exact parameter, and saves.
        added = {"Course path": "Pack/New",
                 "Difficulty": "Hard", "Pack": "Pack",
                 "Title": "New", "Type": "", "Meter": "",
                 "Time": ""}
        document, rows = self.open(
            b"#COURSE: T\n#SONG:Pack/Alpha:Hard:;\n")
        out, refusal = self.verify(document, rows + [added])
        self.assertIsNone(refusal)
        self.assertEqual(
            out,
            b"#COURSE: T\n#SONG:Pack/Alpha:Hard:;\n"
            b"#SONG:Pack/New:Hard:;\n")
        document, rows = self.open(
            b"#COURSE:T;\n#SONG:Pack/Alpha:Hard :\n"
            b"#SONG:Pack/Beta:Medium:;\n")
        self.assertEqual(
            rows[0]["_course_entry"].exact_difficulty, "Hard ")
        out, refusal = self.verify(document, rows + [added])
        self.assertIsNone(refusal)
        self.assertTrue(out.endswith(b"#SONG:Pack/New:Hard:;\n"))

    def test_selector_and_criteria_held_exact(self):
        # A selector ending in a backslash and line break
        # is dropped by the game as opened. Adding a chart
        # after it terminates it after that line break, so
        # the exact selector stands and the entry stays
        # dropped -- recovery trimming alone would have
        # switched it on, and the stored node's stripped
        # path must not mask either reading (Revision 2).
        added = {"Course path": "Pack/New",
                 "Difficulty": "Hard", "Pack": "Pack",
                 "Title": "New", "Type": "", "Meter": "",
                 "Time": ""}
        document, rows = self.open(
            b"#COURSE:T;\n#SONG:Pack/Beta:Hard:;\n"
            b"#SONG:P/s0\\\n")
        self.assertEqual(
            rows[1]["_course_entry"].exact_path, "P/s0\\\n")
        out, refusal = self.verify(document, rows + [added])
        self.assertIsNone(refusal)
        self.assertIn(b"#SONG:P/s0\\\n;#SONG:Pack/New", out)
        _out, refusal = self.verify(document, rows)
        self.assertIsNone(refusal)
        # A lone-space selector is unresolved as opened and
        # exact-empty (invalid-entry) once recovery trims
        # it: adding after it, moving it first, and
        # duplicating it all terminate it at its exact end
        # instead, and untouched it saves byte-identical.
        document, rows = self.open(
            b"#COURSE:T;\n#SONG:Pack/Alpha:Hard:;\n#SONG: ")
        self.assertEqual(self.classes(rows)[1], "unresolved")
        for edited in (rows + [added], list(reversed(rows))):
            out, refusal = self.verify(document, edited)
            self.assertIsNone(refusal)
            self.assertIn(b"#SONG: ;", out)
        copy = dict(rows[1])
        copy["_course_entry"] = dataclasses.replace(
            rows[1]["_course_entry"], entry_id=99,
            following_hash=None, generated=True)
        out, refusal = self.verify(document, rows + [copy])
        self.assertIsNone(refusal)
        self.assertEqual(
            out,
            b"#COURSE:T;\n#SONG:Pack/Alpha:Hard:;\n"
            b"#SONG: ;\n#SONG: ")
        _out, refusal = self.verify(document, rows)
        self.assertIsNone(refusal)
        existing = (b"#COURSE:T;\n#SONG:Pack/Alpha:Hard:;\n"
                    b"#SONG: ")
        addition = data.course_append_bytes(
            existing, data.course_song_lines([added]))
        self.assertEqual(
            addition, b";\n#SONG:Pack/New:Hard:;\n")
        self.assertIsNone(data.verify_course_append(
            existing, addition, [added]))
        # A criteria parameter's trailing line break is
        # load-bearing the same way: SORT=BEST,1,<LF> is
        # dropped as opened and loadable once trimmed, so
        # appending and adding a chart terminate it after
        # the line break and it stays dropped, while the
        # untouched file saves byte-identical.
        existing = (b"#COURSE:T;\n#SONG:Pack/Alpha:Hard:;\n"
                    b"#SONGSELECT:SORT=BEST,1,\n")
        addition = data.course_append_bytes(
            existing, data.course_song_lines([added]))
        self.assertEqual(
            addition, b";\n#SONG:Pack/New:Hard:;\n")
        self.assertIsNone(data.verify_course_append(
            existing, addition, [added]))
        document, rows = self.open(existing)
        self.assertEqual(
            self.classes(rows), ["unresolved", "invalid-criteria"])
        out, refusal = self.verify(document, rows + [added])
        self.assertIsNone(refusal)
        self.assertIn(
            b"#SONGSELECT:SORT=BEST,1,\n;#SONG:Pack/New", out)
        _reparsed, nodes = data.parse_course_document(out)
        self.assertEqual(
            data.resolve_course_entries(nodes, [])[1]
            ["_course_entry"].classification,
            "invalid-criteria")
        out, refusal = self.verify(document, rows)
        self.assertIsNone(refusal)
        self.assertEqual(out, existing)

    def test_eof_unterminated_last_line_repairs_after_break(self):
        # Revision 2 (Claude's Revision 1 lane): a last line
        # with no ';' refused ordinary add, duplicate,
        # reorder, and append, because recovery trimmed the
        # trailing line break out of the parameter -- a
        # protective refusal where trimming would switch a
        # dropped entry on, an unnecessary one where the
        # game reads both spellings alike. Terminating
        # after the line break preserves the exact
        # parameter, so every route saves and nothing
        # switches on or off.
        added = {"Course path": "Pack/New",
                 "Difficulty": "Hard", "Pack": "Pack",
                 "Title": "New", "Type": "", "Meter": "",
                 "Time": ""}
        tails = (
            b"#SONG:P/a\n", b"#SONG:P/*\n", b"#SONG:BEST1\n",
            b"#SONGSELECT:METER=10\n",
            b"#SONGSELECT:GROUP=P:DIFFICULTY=Hard\n",
            b"#SONG:P/a \n", b"#SONG:P/a:Hard\n",
            b"#SONG:P/a", b"#SONG:P/a ",
            b"#SONG:P/a\r\n", b"#SONG:P/a\r",
            b"#SONG:P/a\n\n  ")
        for tail in tails:
            with self.subTest(tail=tail):
                raw = b"#COURSE:T;\n" + tail
                document, rows = self.open(raw)
                out, refusal = self.verify(document, rows)
                self.assertIsNone(refusal)
                self.assertEqual(out, raw)
                out, refusal = self.verify(
                    document, rows + [added])
                self.assertIsNone(refusal)
                self.assertTrue(
                    out.startswith(raw + b";"), out)
                copy = dict(rows[0])
                copy["_course_entry"] = dataclasses.replace(
                    rows[0]["_course_entry"], entry_id=99,
                    following_hash=None, generated=True)
                out, refusal = self.verify(
                    document, [rows[0], copy])
                self.assertIsNone(refusal)
                self.assertTrue(
                    out.startswith(raw + b";"), out)
                addition = data.course_append_bytes(
                    raw, data.course_song_lines([added]))
                self.assertTrue(
                    addition.startswith(b";"), addition)
                self.assertIsNone(data.verify_course_append(
                    raw, addition, [added]))
        # Reorder: the end-of-file entry moved before a
        # terminated one keeps its exact parameter.
        document, rows = self.open(
            b"#COURSE:T;\n#SONG:Pack/Alpha:Hard:;\n"
            b"#SONG:P/a\n")
        out, refusal = self.verify(
            document, list(reversed(rows)))
        self.assertIsNone(refusal)
        self.assertEqual(
            out,
            b"#COURSE:T;\n#SONG:P/a\n;"
            b"#SONG:Pack/Alpha:Hard:;\n")
        # A directive ending inside an open comment is
        # terminated before the comment on save; appended
        # bytes cannot reach there, so append refuses with
        # the remedy that exists on that route.
        raw = b"#COURSE:T;\n#SONG:P/a //note"
        document, rows = self.open(raw)
        out, refusal = self.verify(document, rows + [added])
        self.assertIsNone(refusal)
        self.assertIn(b"#SONG:P/a ;//note\n#SONG:Pack/New", out)
        addition = data.course_append_bytes(
            raw, data.course_song_lines([added]))
        refusal = data.verify_course_append(
            raw, addition, [added])
        self.assertIsNotNone(refusal)
        self.assertIn("Appending would change", refusal)
        self.assertIn(
            "Add the missing ';' after that directive "
            "in the course file", refusal)
        self.assertNotIn("save again", refusal)
        self.assertNotIn("keep another entry", refusal)
        # The same shape with a difficulty before the
        # comment (Revision 3): the game does not trim
        # "Hard " before lookup, so it falls back to a
        # meter range where "Hard" selects the Hard
        # chart. Save terminates before the comment and
        # keeps the exact parameter; append cannot reach
        # there and must refuse rather than let recovery
        # trim the difficulty into a different chart.
        raw = b"#COURSE:T;\n#SONG:P/a:Hard // warmup"
        document, rows = self.open(raw)
        out, refusal = self.verify(document, rows + [added])
        self.assertIsNone(refusal)
        self.assertIn(
            b"#SONG:P/a:Hard ;// warmup\n#SONG:Pack/New", out)
        addition = data.course_append_bytes(
            raw, data.course_song_lines([added]))
        refusal = data.verify_course_append(
            raw, addition, [added])
        self.assertIsNotNone(refusal)
        self.assertIn("Appending would change", refusal)
        self.assertIn("'Hard' instead of 'Hard '", refusal)
        self.assertIn(
            "Add the missing ';' after that directive "
            "in the course file", refusal)
        self.assertNotIn("save again", refusal)
        # The comment itself ending in a backslash does
        # not make the value end in one: save still
        # terminates before the comment and keeps
        # "Hard " exact, rather than taking the
        # lone-backslash branch and trimming it.
        raw = (b"#COURSE:T;\n"
               b"#SONG:P/a:Hard // see C:\\songs\\")
        document, rows = self.open(raw)
        out, refusal = self.verify(document, rows + [added])
        self.assertIsNone(refusal)
        self.assertIn(
            b"#SONG:P/a:Hard ;// see C:\\songs\\\n"
            b"#SONG:Pack/New", out)
        addition = data.course_append_bytes(
            raw, data.course_song_lines([added]))
        refusal = data.verify_course_append(
            raw, addition, [added])
        self.assertIsNotNone(refusal)
        self.assertIn("'Hard' instead of 'Hard '", refusal)

    def test_spanning_directive_untouched_round_trip(self):
        # A directive whose value runs past its piece --
        # the title above the comment lines over the first
        # song, a gain above a blank line over a criteria
        # entry -- is not a rewrite of its shortened
        # emitted slice: untouched, no ';' is inserted.
        for raw in (
                b"#COURSE:T\n// note\n"
                b"#SONG:Pack/Alpha:Hard:;\n",
                b"#COURSE:T;\n#GAINSECONDS:30 \n\r"
                b"#SONGSELECT:METER=10;"):
            with self.subTest(raw=raw):
                document, rows = self.assert_round_trip(raw)
                out, refusal = self.verify(document, rows)
                self.assertIsNone(refusal)
                self.assertEqual(out, raw)
        # Editing or deleting around the spanning directive
        # still repairs its boundary in the emitted piece.
        document, rows = self.open(
            b"#COURSE:T\n// note\n#SONG:Pack/Alpha:Hard:;\n"
            b"plain\n#SONG:Pack/Beta:Medium:;\n")
        out, refusal = self.verify(document, rows, title="New")
        self.assertIsNone(refusal)
        self.assertTrue(out.startswith(
            b"#COURSE:New;\n// note\n"))
        out, refusal = self.verify(document, rows[1:])
        self.assertIsNone(refusal)
        self.assertEqual(
            out,
            b"#COURSE:T;\nplain\n#SONG:Pack/Beta:Medium:;\n")
        document, rows = self.open(
            b"#COURSE:T;\n#GAINSECONDS:30 \n\r"
            b"#SONGSELECT:METER=10;")
        out, refusal = self.verify(
            document, rows,
            details=dataclasses.replace(
                document.details, gain=10.0))
        self.assertIsNone(refusal)
        self.assertEqual(
            out,
            b"#COURSE:T;\n#GAINSECONDS:10; \n\r"
            b"#SONGSELECT:METER=10;")

    def test_effect_snapshot_scans_repaired_bytes(self):
        # Editing the gain in #GAINSECONDS:#MODS:...;
        # rewrites the chunk to #GAINSECONDS:30#MODS:...;
        # before repair; the snapshot scans the repaired
        # prospective bytes, so the mods the game will
        # read are still attributed and no false timed-mods
        # warning fires beside the deliberate gain change.
        document, rows = self.open(
            b"#COURSE:T;\n#SONG:Pack/Alpha:Hard:;\n"
            b"#GAINSECONDS:#MODS:TIME=1:LEN=2:MODS=x;\n"
            b"#SONG:Pack/Beta:Medium:;\n", _library())
        baseline = data.effect_snapshot(document, rows)
        self.assertNotEqual(baseline[0][("entry", 1)][1], ())
        edited = [dict(row) for row in rows]
        edited[1]["_entry_settings"] = dataclasses.replace(
            edited[1]["_entry_settings"], gain=30.0)
        snapshot = data.effect_snapshot(document, edited)
        self.assertEqual(snapshot[0][("entry", 1)][0], 30.0)
        self.assertEqual(
            snapshot[0][("entry", 1)][1],
            baseline[0][("entry", 1)][1])
        warning = data.effect_warning(document, edited, baseline)
        self.assertIsNotNone(warning)
        self.assertIn("Time bonus changed", warning.message)
        self.assertNotIn("timed mods", warning.message)
        # The missed-warning direction: re-baselining the
        # deliberate gain edit must not absorb the mods, so
        # clearing them afterwards still warns.
        adjusted = data.adjust_entry_effect_baseline(
            baseline, baseline, snapshot)
        cleared = [dict(row) for row in edited]
        cleared[1]["_entry_settings"] = dataclasses.replace(
            cleared[1]["_entry_settings"], attacks=())
        warning = data.effect_warning(
            document, cleared, adjusted)
        self.assertIsNotNone(warning)
        self.assertIn("timed mods changed", warning.message)

    def test_nbsp_leading_hash_refused(self):
        # Serialization strips a leading no-break space, so
        # validation judges the normalized value and the
        # fresh-write backstop states the intended details
        # from the stored value, not the written line.
        error = data.validate_course_title("\u00a0#1 Hits")
        self.assertIsNotNone(error)
        self.assertIn("start with '#'", error)
        rows = [{"Course path": "Pack/Alpha",
                 "Difficulty": "Hard"}]
        details = data.CourseDetails(
            description="\u00a0#1 Hits")
        body = data.format_new_course(
            "T", data.course_song_lines(rows), details=details)
        self.assertIn("#DESCRIPTION:#1 Hits;", body)
        refusal = data.verify_course_write(
            body.encode(), None, rows, "T", details)
        self.assertIsNotNone(refusal)
        self.assertIn("Course details", refusal)

    def test_directive_soup_against_readbuf_transcription(self):
        # A transcription of v1.3.0 MsdFile::ReadBuf's
        # parameter model (bUnescape=false, comment removal
        # keeping the terminating newline, recovery
        # trimming the last parameter), kept in the test so
        # the targeted scanner's fidelity claim is measured
        # rather than asserted. Agreement corpus first;
        # the section 4.4 bound family is enumerated as
        # asserted divergences with its exact shapes;
        # stage 2's colon-less shapes are in the agreement
        # corpus.
        def engine(text):
            values = []
            index = 0
            length = len(text)
            while index < length:
                char = text[index]
                if char == "/" and text[index + 1:index + 2] == "/":
                    while index < length and text[index] != "\n":
                        index += 1
                    continue
                if char == "\\":
                    index += 1
                    continue
                if char != "#":
                    index += 1
                    continue
                index += 1
                params = []
                current = ""
                # The opening '#' adds nothing to the
                # buffer, so the field starts blank and a
                # second '#' there starts a new value
                # ('##COURSE', PR #437 Revision 1 panel).
                field_blank = True
                in_comment = False
                while index < length:
                    char = text[index]
                    if in_comment:
                        if char == "\n":
                            in_comment = False
                            current += char
                            field_blank = True
                        index += 1
                        continue
                    if char == "\\" and index + 1 < length:
                        current += text[index:index + 2]
                        field_blank = text[index + 1] in "\r\n"
                        index += 2
                        continue
                    if char == "/" and \
                            text[index + 1:index + 2] == "/":
                        in_comment = True
                        index += 2
                        continue
                    if char == ":":
                        params.append(current)
                        current = ""
                        field_blank = True
                        index += 1
                        continue
                    if char == ";":
                        params.append(current)
                        index += 1
                        break
                    if char == "#" and field_blank:
                        params.append(
                            current.rstrip(" \t\r\n"))
                        break
                    current += char
                    if char in "\r\n":
                        field_blank = True
                    elif char not in " \t":
                        field_blank = False
                    index += 1
                else:
                    params.append(current)
                if params:
                    values.append(
                        (params[0].upper(), tuple(params[1:])))
            return values

        def scanned(text):
            return [
                (directive.name, tuple(
                    data._directive_parameters(
                        text, directive,
                        closed_by_hash=data._closed_by_hash(
                            text, directive))))
                for directive in data._scan_directives(text)]

        agreement = []
        for name in ("SONG", "COURSE", "LIVES",
                     "GAINSECONDS", "MODS", "FOO"):
            for field in ("", " ", "x", "Pack/Alpha", "3",
                          "\\#x", "x//note\n", "x\\", "\n",
                          " \t", "Medium\\ \n"):
                agreement.append(
                    f"#{name}:{field};\n#SONG:Pack/Beta:Hard:;\n")
                agreement.append(
                    f"#{name}:{field}#SONG:Pack/Beta:Hard:;\n")
                agreement.append(
                    f"#{name}:{field}:Hard:;\n")
            agreement.append(f"#{name};\n#SONG:Pack/Beta:Hard:;\n")
            agreement.append(f"#{name}:a:b:c;\n")
        # Colon-less shapes (stage 2): recovery, bare EOF,
        # and comment-to-EOF agree, for unknown names too,
        # where the name starts at a clean boundary -- the
        # game is not already inside an unknown value.
        # Inside one, the name is part of that value and
        # neither reader sees it (PR #437 panel), pinned
        # below on the recognised names, since the
        # transcription also keeps the unknown directive
        # itself where the scanner drops it.
        for name in ("SONG", "SONGSELECT", "COURSE", "LIVES",
                     "GAINSECONDS", "MODS", "FOO"):
            agreement.append(
                f"#{name}\n#SONG:Pack/Beta:Hard:;\n")
            agreement.append(
                f"#{name} \t\r\n//note\n\n"
                "#SONG:Pack/Beta:Hard:;\n")
            agreement.append(f"#{name}")
            agreement.append(f"#{name}//note")
            agreement.append(
                f"#{name}//note\n#SONG:Pack/Beta:Hard:;\n")
        for text in agreement:
            with self.subTest(text=text):
                self.assertEqual(scanned(text), engine(text))
        recognised = {"SONG", "SONGSELECT", "COURSE",
                      "LIVES"}
        # A doubled '#': the first opens a value with an
        # empty name parameter, which the scanner drops
        # as it drops every unknown directive, and the
        # second starts the real directive -- colon-less
        # recovery included. Inside a non-blank unknown
        # field the second '#' is field text and the
        # name stays hidden, in both readers.
        for text in (
                "##COURSE\n#SONG:Pack/Beta:Hard:;\n",
                "#COURSE:T;\n##COURSE\n"
                "#SONG:Pack/Beta:Hard:;\n",
                "# #LIVES\n#SONG:Pack/Beta:Hard:;\n",
                "x##MODS\n#SONG:Pack/Beta:Hard:;\n",
                ":##SONG\n#SONG:Pack/Beta:Hard:;\n",
                "###LIVES:4;\n#SONG:Pack/Beta:Hard:;\n",
                "#NOTE old ##COURSE\n"
                "#SONG:Pack/Beta:Hard:;\n",
                "#NOTE old\n##COURSE\n"
                "#SONG:Pack/Beta:Hard:;\n"):
            with self.subTest(text=text):
                self.assertEqual(
                    scanned(text),
                    [value for value in engine(text)
                     if value[0] in recognised
                     or value[0] == "MODS"])
        # A colon-less name inside an earlier unrecognised
        # '#...' field is part of that unknown value in
        # both readers; a line break or ':' before it
        # recovery-closes the unknown value and both
        # recognise it.
        for text in (
                "#NOTE old #COURSE\n"
                "#SONG:Pack/Beta:Hard:;\n",
                "#NOTE no #LIVES\n"
                "#SONG:Pack/Beta:Hard:;\n",
                "#NOTE x #SONGSELECT",
                "#NOTE old\n#COURSE\n"
                "#SONG:Pack/Beta:Hard:;\n",
                "#NOTE old: #COURSE\n"
                "#SONG:Pack/Beta:Hard:;\n"):
            with self.subTest(text=text):
                self.assertEqual(
                    scanned(text),
                    [value for value in engine(text)
                     if value[0] in recognised])
        # Asserted divergences: the outside-value bound
        # family. The four colon-less near-misses differ
        # only in that the transcription keeps the unknown
        # directive the untrimmed name parameter reads as,
        # where the scanner drops it -- the trailing-space
        # and trailing-break shapes swallow nothing, as
        # nothing follows them; the other two swallow the
        # song in the game and load it here.
        divergences = [
            "#SONGSELECT foo\n#SONG:Pack/Beta:Hard:;\n",
            "#SONGSELECT ",
            "#SONGSELECT\n",
            "#SONGSELECT\\\n#SONG:Pack/Beta:Hard:;\n",
            # Outside a value: no unescaping there.
            "\\#SONG:Pack/Beta:Hard:;\n",
            "#SONG#SONG:Pack/Beta:Hard:;\n",
            "#SONGSELECT #SONG:Pack/Beta:Hard:;\n",
            "#FOO-BAR:xyz #SONG:Pack/Beta:Hard:;\n",
            "\\// #SONG:Pack/Beta:Hard:;\n",
        ]
        for text in divergences:
            with self.subTest(text=text):
                self.assertNotEqual(scanned(text), engine(text))


class ScannerFidelityStage2Tests(unittest.TestCase):
    """Proposal 0043 stage 2: general colon-less recovery
    and its rescanning, snapshot, warning, and append
    consumers."""

    def open(self, raw, library=()):
        document, nodes = data.parse_course_document(raw)
        return document, data.resolve_course_entries(
            nodes, list(library))

    def classes(self, rows):
        return [row["_course_entry"].classification
                for row in rows]

    def serialize(self, document, rows, title=None, details=None):
        return data.serialize_course_document(
            document, rows,
            document.title if title is None else title,
            document.details if details is None else details)

    def verify(self, document, rows, title=None, details=None,
               confirmed=()):
        title = document.title if title is None else title
        details = document.details if details is None else details
        out = self.serialize(document, rows, title, details)
        return out, data.verify_course_write(
            out, document, rows, title, details,
            confirmed=confirmed)

    def assert_round_trip(self, raw, library=()):
        document, rows = self.open(raw, library)
        self.assertEqual(self.serialize(document, rows), raw)
        self.assertEqual(
            _partition_text(
                document,
                [row["_course_entry"] for row in rows]),
            raw.decode("utf-8").removeprefix("\ufeff"))
        return document, rows

    def test_colon_less_fixture_table(self):
        # Recovery shapes: spaces, tabs, comment, CR, CRLF,
        # comment-terminating newline, blank lines and
        # multiple comments, unrecognised following '#'.
        recoveries = [
            b"#SONGSELECT\n#SONG:Pack/Alpha:Hard:;\n",
            b"#SONGSELECT \t \n#SONG:Pack/Alpha:Hard:;\n",
            b"#SONGSELECT //note\n#SONG:Pack/Alpha:Hard:;\n",
            b"#SONGSELECT//note\n#SONG:Pack/Alpha:Hard:;\n",
            b"#SONGSELECT\r#SONG:Pack/Alpha:Hard:;\n",
            b"#SONGSELECT\r\n#SONG:Pack/Alpha:Hard:;\n",
            b"#SONGSELECT\n\n//one\n//two\n"
            b"#SONG:Pack/Alpha:Hard:;\n",
            b"#SONGSELECT\n#foo bar\n"
            b"#SONG:Pack/Alpha:Hard:;\n",
        ]
        for tail in recoveries:
            with self.subTest(tail=tail):
                _document, rows = self.assert_round_trip(
                    b"#COURSE:T;\n" + tail)
                self.assertEqual(self.classes(rows)[0], "criteria")
                self.assertEqual(
                    rows[-1]["_course_entry"].path, "Pack/Alpha")
        # Bare EOF and comment-to-EOF load; the terminated
        # shape is unchanged.
        for tail in (b"#SONGSELECT", b"#SONGSELECT//note",
                     b"#SONGSELECT;\n"):
            with self.subTest(tail=tail):
                _document, rows = self.assert_round_trip(
                    b"#COURSE:T;\n#SONG:Pack/Alpha:Hard:;\n"
                    + tail)
                self.assertEqual(
                    self.classes(rows), ["unresolved", "criteria"])
        # Near-misses do not load, as in the game.
        near_misses = [
            # Name parameter untrimmed in the middle.
            (b"#SONGSELECT foo\n#SONG:Pack/Alpha:Hard:;\n", 1),
            # One line: no line break, no recovery; the song
            # still loads here (the outside-value bound).
            (b"#SONGSELECT #SONG:Pack/Alpha:Hard:;\n", 1),
            # Escaped line break leaves a backslash in the
            # trimmed name.
            (b"#SONGSELECT\\\n#SONG:Pack/Alpha:Hard:;\n", 1),
            (b"#SONG :Pack/Alpha:Hard:;\n"
             b"#SONG:Pack/Beta:Medium:;\n", 1),
        ]
        for tail, entries in near_misses:
            with self.subTest(tail=tail):
                _document, rows = self.assert_round_trip(
                    b"#COURSE:T;\n" + tail)
                self.assertEqual(len(rows), entries)
                self.assertNotIn("criteria", self.classes(rows))
        # Trailing space or line break at EOF does not load:
        # nothing trims the name parameter there.
        for tail in (b"#SONGSELECT ", b"#SONGSELECT\n",
                     b"#SONGSELECT //note"):
            with self.subTest(tail=tail):
                _document, rows = self.assert_round_trip(
                    b"#COURSE:T;\n#SONG:Pack/Alpha:Hard:;\n"
                    + tail)
                self.assertEqual(self.classes(rows), ["unresolved"])

    def test_colon_less_consumers_general(self):
        # Q2 general: lives/title/gain/description
        # occurrences, rewrite inserting the colon directly
        # after the name; colon-less #METER still ignored;
        # colon-less #SONG is invalid-entry, no special case.
        document, rows = self.assert_round_trip(
            b"#COURSE:T;\n#LIVES //note\n"
            b"#SONG:Pack/Alpha:Hard:;\n")
        self.assertEqual(document.details.lives, 0)
        out, refusal = self.verify(
            document, rows,
            details=dataclasses.replace(
                document.details, lives=3))
        self.assertIsNone(refusal)
        self.assertIn(b"#LIVES:3; //note\n", out)
        document, rows = self.assert_round_trip(
            b"#COURSE:T;\n#SONG:Pack/Alpha:Hard:;\n"
            b"#LIVES//note:")
        out, refusal = self.verify(
            document, rows,
            details=dataclasses.replace(
                document.details, lives=3))
        self.assertIsNone(refusal)
        self.assertTrue(out.endswith(b"#LIVES:3;//note:"))
        document, rows = self.assert_round_trip(
            b"#COURSE //note\n#SONG:Pack/Alpha:Hard:;\n")
        self.assertEqual(document.title, "")
        out, refusal = self.verify(document, rows, title="New")
        self.assertIsNone(refusal)
        self.assertEqual(
            out, b"#COURSE:New; //note\n"
                 b"#SONG:Pack/Alpha:Hard:;\n")
        document, rows = self.assert_round_trip(
            b"#COURSE:T;\n#GAINSECONDS\n"
            b"#SONG:Pack/Alpha:Hard:;\n")
        self.assertEqual(document.details.gain, 0.0)
        self.assertTrue(data.document_has_anchored_gain(
            document, rows, document.title, document.details))
        out, refusal = self.verify(
            document, rows,
            details=dataclasses.replace(
                document.details, gain=30.0))
        self.assertIsNone(refusal)
        self.assertIn(b"#GAINSECONDS:30;\n", out)
        document, rows = self.assert_round_trip(
            b"#COURSE:T;\n#DESCRIPTION\n"
            b"#SONG:Pack/Alpha:Hard:;\n")
        out, refusal = self.verify(
            document, rows,
            details=dataclasses.replace(
                document.details, description="Hi"))
        self.assertIsNone(refusal)
        self.assertIn(b"#DESCRIPTION:Hi;\n", out)
        document, _rows = self.assert_round_trip(
            b"#COURSE:T;\n#METER\n#SONG:Pack/Alpha:Hard:;\n")
        self.assertIsNone(document.details.meter)
        self.assertEqual(document.occurrences, ())
        _document, rows = self.assert_round_trip(
            b"#COURSE:T;\n#SONG //note: x\n"
            b"#SONG:Pack/Alpha:Hard:;\n")
        self.assertEqual(
            self.classes(rows), ["invalid-entry", "unresolved"])

    def test_criteria_recovery_parse_resolve_duplicate(self):
        document, rows = self.assert_round_trip(
            b"#COURSE:T;\n#SONGSELECT //note\n"
            b"#SONG:Pack/Alpha:Hard:;\n")
        self.assertEqual(self.classes(rows)[0], "criteria")
        copy = dict(rows[0])
        copy["_course_entry"] = dataclasses.replace(
            rows[0]["_course_entry"], entry_id=99,
            following_hash=None, generated=True,
            classification=data.criteria_classification(
                rows[0]["_course_entry"].raw,
                closed_by_hash=True),
            closed_by_hash=True)
        self.assertEqual(
            copy["_course_entry"].classification, "criteria")
        edited = [rows[0], copy] + rows[1:]
        out, refusal = self.verify(document, edited)
        self.assertIsNone(refusal)
        self.assertEqual(
            out,
            b"#COURSE:T;\n#SONGSELECT //note\n"
            b"#SONGSELECT //note\n#SONG:Pack/Alpha:Hard:;\n")

    def test_snapshot_colon_less_and_mods(self):
        # Colon-less lives/gain reset a prior value in the
        # joined-output snapshot.
        document, rows = self.open(
            b"#COURSE:T;\n#LIVES:4;\n#SONG:Pack/Alpha:Hard:;\n"
            b"#LIVES\n#SONG:Pack/Beta:Medium:;\n", _library())
        _snapshot, course_type = data.effect_snapshot(
            document, rows)
        self.assertEqual(course_type, "Nonstop")
        document, rows = self.open(
            b"#COURSE:T;\n#GAINSECONDS:30;\n"
            b"#SONG:Pack/Alpha:Hard:;\n#GAINSECONDS\n"
            b"#SONG:Pack/Beta:Medium:;\n", _library())
        snapshot, course_type = data.effect_snapshot(
            document, rows)
        self.assertEqual(snapshot[("entry", 0)][0], 30.0)
        self.assertEqual(snapshot[("entry", 1)][0], 0.0)
        self.assertEqual(course_type, "Survival")
        # Pending mods are consumed by a criteria entry and
        # pass through invalid and unresolved entries.
        document, rows = self.open(
            b"#COURSE:T;\n#MODS:TIME=1:LEN=2:MODS=x;\n"
            b"#SONGSELECT\n#SONG:Pack/Alpha:Hard:;\n",
            _library())
        snapshot, _type = data.effect_snapshot(document, rows)
        self.assertNotEqual(snapshot[("entry", 0)][1], ())
        self.assertEqual(snapshot[("entry", 1)][1], ())
        document, rows = self.open(
            b"#COURSE:T;\n#MODS:TIME=1:LEN=2:MODS=x;\n"
            b"#SONG\n#SONG:Pack/Missing:Hard:;\n"
            b"#SONG:Pack/Alpha:Hard:;\n", _library())
        snapshot, _type = data.effect_snapshot(document, rows)
        self.assertNotEqual(snapshot[("entry", 2)][1], ())
        # Every all-empty #MODS shape contributes no pending
        # attack and no effect difference on reorder, while
        # staying preserved text.
        for mods in (b"#MODS\n", b"#MODS;\n", b"#MODS:;\n",
                     b"#MODS::;\n"):
            with self.subTest(mods=mods):
                document, rows = self.assert_round_trip(
                    b"#COURSE:T;\n" + mods
                    + b"#SONG:Pack/Alpha:Hard:;\n"
                      b"#SONG:Pack/Beta:Medium:;\n")
                baseline = data.effect_snapshot(document, rows)
                edited = list(reversed(rows))
                self.assertEqual(
                    data.effect_snapshot(document, edited)[0]
                    [("entry", 0)][1], ())
                self.assertIsNone(data.effect_warning(
                    document, edited, baseline))
                self.assertIn(mods, self.serialize(
                    document, edited))

    def test_delete_after_bare_directive_repairs(self):
        # Deleting the song after a bare #LIVES: the repair
        # terminates it after its name, lives/course type
        # are preserved, and no warning fires.
        document, rows = self.open(
            b"#COURSE:T;\n#LIVES:4;\n#SONG:Pack/Alpha:Hard:;\n"
            b"#LIVES\n#SONG:Pack/Beta:Medium:;\n", _library())
        baseline = data.effect_snapshot(document, rows)
        edited = rows[:1]
        out, refusal = self.verify(document, edited)
        self.assertIsNone(refusal)
        self.assertTrue(out.endswith(b"#LIVES;\n"))
        self.assertEqual(
            data.effect_snapshot(document, edited)[1],
            baseline[1])
        self.assertIsNone(data.effect_warning(
            document, edited, baseline))
        # Deleting either song around a bare #COURSE
        # reopens as a readable empty title.
        document, rows = self.open(
            b"#SONG:Pack/Alpha:Hard:;\n#COURSE\n"
            b"#SONG:Pack/Beta:Medium:;\n")
        for edited in (rows[:1], rows[1:]):
            out, refusal = self.verify(document, edited)
            self.assertIsNone(refusal)
            reparsed, _nodes = data.parse_course_document(out)
            self.assertEqual(reparsed.title, "")
            self.assertIn(b"#COURSE;\n", out)

    def test_reorder_activation_warning_and_confirmation(self):
        # An inert trailing #SONGSELECT in an entry's suffix
        # activates on reorder: the joined snapshot shows
        # the extra record, the warning names it against
        # the intended reading, confirming authorises
        # exactly it at the backstop.
        document, rows = self.open(
            b"#COURSE:T;\n#SONG:Pack/Alpha:Hard:;\n"
            b"#SONG:Pack/Beta:Medium:; #SONGSELECT\n",
            _library())
        baseline = data.effect_snapshot(document, rows)
        edited = list(reversed(rows))
        snapshot, _type = data.effect_snapshot(document, edited)
        self.assertTrue(any(
            identity[0] == "extra" for identity in snapshot))
        warning = data.effect_warning(document, edited, baseline)
        self.assertIsNotNone(warning)
        self.assertIn(
            "An extra criteria entry would appear",
            warning.message)
        _out, refusal = self.verify(document, edited)
        self.assertIsNotNone(refusal)
        _out, refusal = self.verify(
            document, edited, confirmed=warning.confirmed)
        self.assertIsNone(refusal)
        # An unlisted difference still refuses: confirming
        # the extra entry does not authorise a changed
        # title value in the same write.
        out = self.serialize(document, edited, title="New")
        refusal = data.verify_course_write(
            out.replace(b"#COURSE:New;", b"#COURSE:Other;"),
            document, edited, "New", document.details,
            confirmed=warning.confirmed)
        self.assertIsNotNone(refusal)
        # Inert #LIVES activation names the reset and the
        # course-type change.
        document, rows = self.open(
            b"#COURSE:T;\n#LIVES:4;\n#SONG:Pack/Alpha:Hard:;\n"
            b"#SONG:Pack/Beta:Medium:; #LIVES\n", _library())
        baseline = data.effect_snapshot(document, rows)
        warning = data.effect_warning(
            document, list(reversed(rows)), baseline)
        self.assertIn("reset lives to 0", warning.message)
        self.assertIn(
            "Course type changed from Oni to Nonstop",
            warning.message)

    def test_deliberate_edits_raise_no_new_warning(self):
        document, rows = self.open(
            b"#COURSE:T;\n#LIVES:4;\n#SONG:Pack/Alpha:Hard:;\n"
            b"#SONG:Pack/Beta:Medium:;\n", _library())
        baseline = data.effect_snapshot(document, rows)
        added = {"Course path": "Pack/Gamma",
                 "Difficulty": "Hard", "Pack": "Pack",
                 "Title": "Gamma", "Type": "", "Meter": "",
                 "Time": ""}
        self.assertIsNone(data.effect_warning(
            document, rows + [added], baseline))
        self.assertIsNone(data.effect_warning(
            document, rows[:1], baseline))
        self.assertIsNone(data.effect_warning(
            document, rows, baseline, title="New"))
        self.assertIsNone(data.effect_warning(
            document, rows, baseline,
            dataclasses.replace(document.details, lives=3)))
        # A delete that changes gain/course type still
        # fires the retained baseline warning.
        document, rows = self.open(
            b"#COURSE:T;\n#GAINSECONDS:30;\n"
            b"#SONG:Pack/Alpha:Hard:;\n"
            b"#GAINSECONDS:0;\n#SONG:Pack/Beta:Medium:;\n",
            _library())
        baseline = data.effect_snapshot(document, rows)
        warning = data.effect_warning(
            document, list(reversed(rows)), baseline)
        self.assertIsNotNone(warning)
        self.assertIn("Time bonus changed", warning.message)

    def test_free_text_difference_is_confirmable(self):
        # Stage 1 refused this at the backstop; stage 2
        # surfaces it for confirmation on the exact list.
        document, rows = self.open(
            b"#SONG:Pack/Alpha:Hard:;\n#COURSE:Title\\\n"
            b"#SONG:Pack/Beta:Medium:;\n")
        baseline = data.effect_snapshot(document, rows)
        edited = rows[:1]
        warning = data.effect_warning(document, edited, baseline)
        self.assertIsNotNone(warning)
        self.assertIn("course title (#COURSE)", warning.message)
        _out, refusal = self.verify(document, edited)
        self.assertIsNotNone(refusal)
        _out, refusal = self.verify(
            document, edited, confirmed=warning.confirmed)
        self.assertIsNone(refusal)

    def test_third_field_bare_song_preserves_comment(self):
        document, rows = self.open(
            b"#COURSE:T;\n#SONG //keep me\n"
            b"#SONG:Pack/Alpha:Hard:;\n")
        node = rows[0]["_course_entry"]
        settings = dataclasses.replace(
            node.parsed_settings, secret="show")
        result = data._rewrite_third_field(node, settings)
        self.assertIn("//keep me", result)
        self.assertTrue(
            data._third_field_matches(
                result, settings, ("//keep me",)))
        self.assertFalse(
            data._third_field_matches(
                "#SONG:::showcourse;", settings,
                ("//keep me",)))
        edited = [dict(rows[0], _entry_settings=settings),
                  rows[1]]
        _out, refusal = self.verify(document, edited)
        self.assertIsNone(refusal)

    def test_append_activation_confirmation(self):
        added = [{"Course path": "Pack/Gamma",
                  "Difficulty": "Hard"}]
        existing = (b"#COURSE:T;\n#LIVES:4;\n"
                    b"#SONG:Pack/Alpha:Hard:;\n#LIVES\n")
        candidate = data.course_append_candidate(existing, added)
        self.assertEqual(
            candidate.confirmation,
            "Appending would change how the game reads the "
            "existing course: a trailing #LIVES directive "
            "would become active and reset lives to 0. "
            "Course type would change from Oni to Nonstop.")
        self.assertEqual(
            candidate.candidate, existing + candidate.addition)
        self.assertIsNone(data.verify_course_append(
            existing, candidate.addition, added,
            confirmed=candidate.confirmed))
        self.assertIsNotNone(data.verify_course_append(
            existing, candidate.addition, added))
        # A trailing bare #DESCRIPTION clearing a real
        # description activates on the same terms; a bare
        # #REPEAT (no yes), a bare #DESCRIPTION with
        # nothing to clear, a bare #METER the game
        # ignores, and a bare #MODS with no attacks change
        # nothing and prompt for nothing (PR #437 panel).
        candidate = data.course_append_candidate(
            b"#COURSE:T;\n#DESCRIPTION:Keep;\n"
            b"#SONG:Pack/Alpha:Hard:;\n#DESCRIPTION\n",
            added)
        self.assertIn(
            "clear the description", candidate.confirmation)
        for tail in (b"#DESCRIPTION\n", b"#REPEAT\n",
                     b"#METER\n", b"#MODS\n",
                     b"#GAINSECONDS\n"):
            candidate = data.course_append_candidate(
                b"#COURSE:T;\n#SONG:Pack/Alpha:Hard:;\n" + tail,
                added)
            self.assertIsNone(candidate.confirmation)
        # The trailing colon-form risk refusal keeps
        # precedence over activation confirmation.
        with self.assertRaisesRegex(ValueError, "ends with"):
            data.course_append_candidate(
                b"#COURSE:T;\n#SONG:Pack/Alpha:Hard:;\n"
                b"#GAINSECONDS:30;\n#LIVES\n", added)

    def test_append_eligibility_judged_pre_append(self):
        added = [{"Course path": "Pack/Gamma",
                  "Difficulty": "Hard"}]
        # Ineligible before the append stays refused, even
        # though the appended text would activate the bare
        # trailing directive into eligibility.
        for existing in (
                b"#SONG:Pack/Alpha:Hard:;\n#COURSE\n",
                b"#COURSE:T;\n#SONG\n",
                b"#COURSE:T;\n#SONGSELECT\n"):
            with self.subTest(existing=existing):
                with self.assertRaisesRegex(
                        ValueError, "#COURSE"):
                    data.course_append_candidate(existing, added)
        # Eligible through recognised colon-less directives:
        # the append asks about the trailing activation,
        # and confirming writes the confirmed candidate.
        existing = (b"#COURSE\n#LIVES:4;\n"
                    b"#SONG:Pack/Alpha:Hard:;\n#LIVES\n")
        candidate = data.course_append_candidate(existing, added)
        self.assertIn("reset lives to 0", candidate.confirmation)
        self.assertEqual(
            candidate.candidate,
            existing + b"#SONG:Pack/Gamma:Hard:;\n")
        existing = (b"#COURSE:T;\n#SONGSELECT\n"
                    b"#SONG:Pack/Alpha:Hard:;\n")
        candidate = data.course_append_candidate(existing, added)
        self.assertIsNone(candidate.confirmation)
        # A bare-EOF criteria entry counts as an entry and
        # is terminated exactly as opened.
        existing = b"#COURSE:T;\n#SONGSELECT"
        candidate = data.course_append_candidate(existing, added)
        self.assertIsNone(candidate.confirmation)
        self.assertTrue(
            candidate.candidate.startswith(
                b"#COURSE:T;\n#SONGSELECT;\n"))

    def test_append_trailing_risk_skips_dropped_entries(self):
        # PR #437 panel: a colon-form #MODS or
        # #GAINSECONDS before a dropped entry (bare #SONG,
        # #SONG:;, #SONGSELECT:;) is still trailing -- the
        # game drops that entry, so the appended chart
        # would inherit the timed mods or time bonus
        # silently if the dropped entry counted as last.
        added = [{"Course path": "Pack/Gamma",
                  "Difficulty": "Hard"}]
        for mid in (b"#MODS:TIME=0:LEN=10:MODS=reverse;\n",
                    b"#GAINSECONDS:30;\n"):
            for tail in (b"#SONG", b"#SONG;\n", b"#SONG:;\n",
                         b"#SONGSELECT:;\n"):
                existing = (b"#COURSE:T;\n"
                            b"#SONG:Pack/Alpha:Hard:;\n"
                            + mid + tail)
                with self.subTest(mid=mid, tail=tail):
                    with self.assertRaisesRegex(
                            ValueError, "ends with"):
                        data.course_append_candidate(
                            existing, added)
        # A loadable criteria entry after the colon form
        # consumes it: no trailing risk.
        candidate = data.course_append_candidate(
            b"#COURSE:T;\n#SONG:Pack/Alpha:Hard:;\n"
            b"#MODS:TIME=0:LEN=10:MODS=reverse;\n"
            b"#SONGSELECT", added)
        self.assertIsNone(candidate.confirmation)

    def test_colon_less_inside_unknown_value_not_recognised(self):
        # PR #437 panel: '#NOTE old #COURSE' is one unknown
        # value to the game; the app must not read a title,
        # lives, or criteria entry out of it, and editing
        # the real title must not write into it.
        document, rows = self.assert_round_trip(
            b"#COURSE:Real;\n#NOTE old #COURSE\n"
            b"#SONG:Pack/Alpha:Hard:;\n")
        self.assertEqual(document.title, "Real")
        out = self.serialize(document, rows, title="New")
        self.assertIn(b"#COURSE:New;", out)
        self.assertIn(b"#NOTE old #COURSE\n", out)
        self.assertNotIn(b"#COURSE:New", out.split(
            b"#NOTE old ", 1)[1])
        document, _rows = self.assert_round_trip(
            b"#COURSE:T;\n#LIVES:4;\n#NOTE no #LIVES\n"
            b"#SONG:Pack/Alpha:Hard:;\n")
        self.assertEqual(document.details.lives, 4)
        _document, rows = self.assert_round_trip(
            b"#COURSE:T;\n#SONG:Pack/Alpha:Hard:;\n"
            b"#NOTE x #SONGSELECT")
        self.assertEqual(len(rows), 1)
        # A line break or ':' before the name
        # recovery-closes the unknown value, and the
        # colon-less name is recognised, as in the game.
        for raw in (b"#COURSE:Real;\n#NOTE old\n#COURSE\n"
                    b"#SONG:Pack/Alpha:Hard:;\n",
                    b"#COURSE:Real;\n#NOTE old: #COURSE\n"
                    b"#SONG:Pack/Alpha:Hard:;\n"):
            document, _rows = self.assert_round_trip(raw)
            self.assertEqual(document.title, "")

    def test_delete_bare_entry_keeps_comments_under_it(self):
        # PR #437 panel: blank and comment lines under a
        # bare entry are text between entries and travel
        # with the following entry, as after the
        # terminated shape; deleting the bare entry keeps
        # them, and a reorder moves them with the
        # following song, not with the bare entry.
        document, rows = self.assert_round_trip(
            b"#COURSE:T;\n#SONG:Pack/Alpha:Hard:;\n"
            b"#SONGSELECT\n// keep me\n\n"
            b"#SONG:Pack/Beta:Medium:;\n", _library())
        kept = [rows[0], rows[2]]
        self.assertEqual(
            self.serialize(document, kept),
            b"#COURSE:T;\n#SONG:Pack/Alpha:Hard:;\n"
            b"// keep me\n\n#SONG:Pack/Beta:Medium:;\n")
        moved = [rows[2], rows[1], rows[0]]
        out = self.serialize(document, moved)
        self.assertLess(
            out.index(b"// keep me"),
            out.index(b"#SONG:Pack/Beta"))
        self.assertLess(
            out.index(b"#SONG:Pack/Beta"),
            out.index(b"#SONGSELECT"))
        _out, refusal = self.verify(document, moved)
        self.assertIsNone(refusal)

    def test_confirmation_messages_name_real_change(self):
        # PR #437 panel: the open-comment difficulty trim
        # names the song, the chart consequence, and the
        # ';'-before-the-comment remedy; a numeric
        # criteria trim that changes nothing prompts for
        # nothing; an activated bare #COURSE a later
        # #COURSE:Final; overrides does not claim to
        # clear the title.
        added = [{"Course path": "Pack/Gamma",
                  "Difficulty": "Hard"}]
        candidate = data.course_append_candidate(
            b"#COURSE:T;\n#SONG:Pack/Alpha:Hard //note",
            added)
        self.assertIn(
            "difficulty for 'Pack/Alpha'",
            candidate.confirmation)
        self.assertIn(
            "falling back to a meter range",
            candidate.confirmation)
        self.assertIn(
            "adding ';' before the comment",
            candidate.confirmation)
        candidate = data.course_append_candidate(
            b"#COURSE:T;\n#SONGSELECT:METER=9 //note",
            added)
        self.assertIsNone(candidate.confirmation)
        intended = [
            data._intended_directive("COURSE", ["Src"]),
            data._intended_directive(
                "SONG", ["Pack/Alpha", "Hard", ""]),
            data._intended_directive("COURSE", ["Final"]),
        ]
        differences = data._reading_differences(
            intended,
            "#COURSE:Src;\n#SONG:Pack/Alpha:Hard:;\n"
            "#COURSE\n#COURSE:Final;\n")
        self.assertEqual(differences, [])

    def test_incomplete_confirmed_list_still_refuses(self):
        # The confirmed list authorises exactly the
        # differences it names: a prospective list that
        # omits a difference the backstop sees -- here the
        # write carries an entry the warning never saw,
        # as a queue mutated during confirmation would
        # produce -- refuses on the unlisted difference.
        document, rows = self.open(
            b"#COURSE:T;\n#SONG:Pack/Alpha:Hard:;\n"
            b"#SONG:Pack/Beta:Medium:; #SONGSELECT\n",
            _library())
        baseline = data.effect_snapshot(document, rows)
        edited = list(reversed(rows))
        warning = data.effect_warning(
            document, edited, baseline)
        self.assertTrue(warning.confirmed)
        added = {"Course path": "Pack/Gamma",
                 "Difficulty": "Hard", "Pack": "Pack",
                 "Title": "Gamma", "Type": "", "Meter": "",
                 "Time": ""}
        out = self.serialize(document, edited + [added])
        refusal = data.verify_course_write(
            out, document, edited, document.title,
            document.details, confirmed=warning.confirmed)
        self.assertIsNotNone(refusal)
        # And dropping the one listed difference from the
        # confirmed list refuses the same write.
        out, refusal = self.verify(
            document, edited, confirmed=())
        self.assertIsNotNone(refusal)

    def test_doubled_hash_recognises_second_directive(self):
        # PR #437 Revision 1 panel: ReadBuf's first '#'
        # only opens a value and adds nothing to its
        # buffer, so a second '#' while the field is
        # still blank starts the real directive. The
        # title the game reads from '##COURSE' is the
        # empty one, and renaming writes into that
        # directive, not the earlier #COURSE:T;.
        document, rows = self.assert_round_trip(
            b"#COURSE:T;\n##COURSE\n"
            b"#SONG:Pack/Alpha:Hard:;\n")
        self.assertEqual(document.title, "")
        out, refusal = self.verify(document, rows, title="New")
        self.assertIsNone(refusal)
        self.assertEqual(
            out,
            b"#COURSE:T;\n##COURSE:New;\n"
            b"#SONG:Pack/Alpha:Hard:;\n")
        for raw, title, lives, entries in (
                (b"##COURSE\n#SONG:Pack/Alpha:Hard:;\n",
                 "", 0, 1),
                (b"#COURSE:T;\n# #LIVES\n"
                 b"#SONG:Pack/Alpha:Hard:;\n", "T", 0, 1),
                (b"#COURSE:T;\nx##MODS\n"
                 b"#SONG:Pack/Alpha:Hard:;\n", "T", 0, 1),
                (b"#COURSE:T;\n:##SONG\n"
                 b"#SONG:Pack/Alpha:Hard:;\n", "T", 0, 2),
                (b"#COURSE:T;\n###LIVES:4;\n"
                 b"#SONG:Pack/Alpha:Hard:;\n", "T", 4, 1)):
            with self.subTest(raw=raw):
                document, rows = self.assert_round_trip(raw)
                self.assertEqual(document.title, title)
                self.assertEqual(document.details.lives, lives)
                self.assertEqual(len(rows), entries)
        # Inside a non-blank unknown field the second
        # '#' is field text: the name stays hidden, as
        # the single-'#' shape does (Revision 1).
        document, _rows = self.assert_round_trip(
            b"#COURSE:Real;\n#NOTE old ##COURSE\n"
            b"#SONG:Pack/Alpha:Hard:;\n")
        self.assertEqual(document.title, "Real")

    def test_criteria_numeric_trim_load_drop_shapes(self):
        # PR #437 Revision 1 panel: a space is not an
        # empty split piece, so trimming it can switch
        # a criteria entry on or off. Those appends ask;
        # a trim that keeps the classification and the
        # parsed numbers ('METER=9 ', 'METER=0- ',
        # 'GAINSECONDS=30 ') still prompts for nothing.
        added = [{"Course path": "Pack/Gamma",
                  "Difficulty": "Hard"}]
        for tail in (b"#SONGSELECT:GAINSECONDS= //note",
                     b"#SONGSELECT:METER= //note",
                     b"#SONGSELECT:BPMRANGE= //note",
                     b"#SONGSELECT:DURATION= //note",
                     b"#SONGSELECT:METER=1- //note",
                     b"#SONGSELECT:METER=9- //note"):
            existing = (b"#COURSE:T;\n"
                        b"#SONG:Pack/Alpha:Hard:;\n" + tail)
            with self.subTest(tail=tail):
                candidate = data.course_append_candidate(
                    existing, added)
                self.assertIsNotNone(candidate.confirmation)
                self.assertIn(
                    "#SONGSELECT value",
                    candidate.confirmation)
                self.assertIsNone(data.verify_course_append(
                    existing, candidate.addition, added,
                    confirmed=candidate.confirmed))
                self.assertIsNotNone(
                    data.verify_course_append(
                        existing, candidate.addition, added))
        # Both guards are required: where another field
        # already drops the entry, the classification is
        # the same before and after, but the parsed
        # numbers differ and the trim is not suppressed.
        item = data._intended_directive(
            "SONGSELECT", ["SORT=BAD,1", "METER=1- "])
        self.assertFalse(data._criteria_numeric_trim_inert(
            1, "METER=1- ", "METER=1-", item))
        for tail in (b"#SONGSELECT:METER=9 //note",
                     b"#SONGSELECT:METER=0- //note",
                     b"#SONGSELECT:GAINSECONDS=30 //note",
                     b"#SONGSELECT:BPMRANGE=120-180 //note"):
            existing = (b"#COURSE:T;\n"
                        b"#SONG:Pack/Alpha:Hard:;\n" + tail)
            with self.subTest(tail=tail):
                candidate = data.course_append_candidate(
                    existing, added)
                self.assertIsNone(candidate.confirmation)

    def test_append_no_loadable_entry_trailing_risk(self):
        # PR #437 Revision 1 panel: with no loadable
        # entry, a colon-form #MODS or #GAINSECONDS
        # before the last dropped entry is still pending
        # and the appended chart would become the first
        # loaded entry and inherit it, so the append
        # refuses wherever the directive sits. A loadable
        # entry after it consumes it as before.
        added = [{"Course path": "Pack/Gamma",
                  "Difficulty": "Hard"}]
        for mid in (b"#MODS:TIME=0:LEN=10:MODS=reverse;\n",
                    b"#GAINSECONDS:30;\n"):
            for tail in (b"#SONG", b"#SONG;\n", b"#SONG:;\n",
                         b"#SONGSELECT:;\n"):
                existing = b"#COURSE:T;\n" + mid + tail
                with self.subTest(mid=mid, tail=tail):
                    with self.assertRaisesRegex(
                            ValueError, "ends with"):
                        data.course_append_candidate(
                            existing, added)
        candidate = data.course_append_candidate(
            b"#COURSE:T;\n"
            b"#MODS:TIME=0:LEN=10:MODS=reverse;\n"
            b"#SONG\n#SONG:Pack/Alpha:Hard:;\n", added)
        self.assertIsNone(candidate.confirmation)

    def test_meter_other_difficulty_slots_are_real(self):
        # PR #437 Revision 1 panel: the game applies
        # every #METER slot, not only the Regular one
        # the dialog displays, so gaining or losing a
        # Beginner/Easy/Difficult/Challenge/Edit meter
        # is named, while an untrimmed-name or unknown
        # shape the game ignores stays inert.
        intended = [
            data._intended_directive("COURSE", ["T"]),
            data._intended_directive(
                "SONG", ["Pack/Alpha", "Hard", ""]),
            data._intended_directive(
                "SONG", ["Pack/Beta", "Medium", ""]),
        ]
        for slot in ("Beginner", "Easy", "Difficult",
                     "Challenge", "Edit"):
            text = ("#COURSE:T;\n"
                    "#SONG:Pack/Alpha:Hard:;\n"
                    f"#METER:{slot}:14\n"
                    "#SONG:Pack/Beta:Medium:;\n")
            with self.subTest(slot=slot):
                differences = data._reading_differences(
                    intended, text)
                self.assertEqual(len(differences), 1)
                self.assertIn(
                    f"{slot} custom meter to 14",
                    differences[0].description)
        for shape in ("#METER: Regular:5\n",
                      "#METER:Banana:5\n",
                      "#METER:Difficult:14:x\n"):
            text = ("#COURSE:T;\n"
                    "#SONG:Pack/Alpha:Hard:;\n" + shape
                    + "#SONG:Pack/Beta:Medium:;\n")
            with self.subTest(shape=shape):
                self.assertEqual(
                    data._reading_differences(intended, text),
                    [])
        # A later copy overrides only its own slot.
        intended = [
            data._intended_directive("COURSE", ["T"]),
            data._intended_directive(
                "METER", ["Difficult", "14"]),
            data._intended_directive("METER", ["9"]),
            data._intended_directive(
                "SONG", ["Pack/Alpha", "Hard", ""]),
        ]
        differences = data._reading_differences(
            intended,
            "#COURSE:T;\n#METER:9;\n"
            "#SONG:Pack/Alpha:Hard:;\n")
        self.assertEqual(len(differences), 1)
        self.assertIn("would be lost",
                      differences[0].description)
        # The value-difference level: trimming the slot
        # name's trailing space switches the slot on,
        # though both spellings read as the integer 0;
        # trimming the value's does not.
        item = data._intended_directive(
            "METER", ["Difficult ", "14"])
        self.assertIsNotNone(
            data._value_difference_description(
                "METER", 0, "Difficult ", "Difficult", item))
        item = data._intended_directive(
            "METER", ["Difficult", "14 "])
        self.assertIsNone(
            data._value_difference_description(
                "METER", 1, "14 ", "14", item))
