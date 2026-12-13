import copy
import unittest
from collections import namedtuple

from itgmania_library import library_course as data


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
